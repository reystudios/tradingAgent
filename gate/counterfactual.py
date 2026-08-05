import os
import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Dict, Any, List
from gate.rules_schema import TradeSignal

logger = logging.getLogger("gate.counterfactual")

def _get_cf_paths() -> tuple[str, str]:
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    state_dir = os.path.join(repo_dir, "state")
    os.makedirs(state_dir, exist_ok=True)
    
    pending_path = os.path.join(state_dir, "cf_pending.json")
    log_path = os.path.join(state_dir, "counterfactuals.jsonl")
    return pending_path, log_path

def register_counterfactual(signal: TradeSignal, rule_id: str):
    """
    Registers a new blocked trade for counterfactual simulation.
    Limits pending simulations to a maximum of 20.
    """
    pending_path, _ = _get_cf_paths()
    
    # Load existing pending simulations
    pending = []
    if os.path.exists(pending_path):
        try:
            with open(pending_path, "r") as f:
                pending = json.load(f)
        except Exception as e:
            logger.error(f"Failed to read pending counterfactuals: {e}")
            
    # Check limit capacity
    if len(pending) >= 20:
        logger.warning(
            f"[Counterfactual Warning] Max capacity of 20 reached. Skipping tracking for signal {signal.signal_id} blocked by '{rule_id}'."
        )
        return
        
    # Calculate TP and SL prices
    sim_entry = signal.ask
    
    if signal.instrument == "option":
        tp_pct = 0.30
        sl_pct = 0.20
        multiplier = 100.0
    else: # equity
        tp_pct = 0.008
        sl_pct = 0.005
        multiplier = 1.0
        
    sim_tp = round(sim_entry * (1.0 + tp_pct), 4)
    sim_sl = round(sim_entry * (1.0 - sl_pct), 4)
    
    new_cf = {
        "signal_id": signal.signal_id,
        "rule_id": rule_id,
        "symbol": signal.symbol,
        "instrument": signal.instrument,
        "side": signal.side,
        "daemon": signal.daemon,
        "qty": signal.qty,
        "multiplier": multiplier,
        "ts_entry": signal.ts.isoformat(),
        "sim_entry": sim_entry,
        "sim_tp": sim_tp,
        "sim_sl": sim_sl,
        "resolved": False,
        "option_id": signal.option_id
    }
    
    pending.append(new_cf)
    
    try:
        with open(pending_path, "w") as f:
            json.dump(pending, f, indent=2)
        logger.info(f"Registered counterfactual for {signal.symbol} blocked by '{rule_id}'. Entry={sim_entry}, TP={sim_tp}, SL={sim_sl}")
    except Exception as e:
        logger.error(f"Failed to save pending counterfactuals: {e}")

async def update_counterfactuals(client):
    """
    Called periodically inside the daemon loops to check prices of pending counterfactuals
    and resolve them upon target/time stop breaches.
    """
    pending_path, log_path = _get_cf_paths()
    if not os.path.exists(pending_path):
        return
        
    try:
        with open(pending_path, "r") as f:
            pending = json.load(f)
    except Exception as e:
        logger.error(f"Failed to read pending counterfactuals for update: {e}")
        return
        
    if not pending:
        return
        
    unresolved = []
    ny_tz = ZoneInfo("America/New_York")
    now = datetime.now(ny_tz)
    
    # Check if market has closed today (16:00 ET)
    market_close_time = now.replace(hour=16, minute=0, second=0, microsecond=0)
    market_is_closed = now >= market_close_time
    
    # Process each pending simulation
    for cf in pending:
        symbol = cf["symbol"]
        instrument = cf["instrument"]
        ts_entry = datetime.fromisoformat(cf["ts_entry"]).astimezone(ny_tz)
        elapsed_minutes = (now - ts_entry).total_seconds() / 60.0
        
        # Check standard limits:
        # Time stop (30 min)
        if elapsed_minutes >= 30.0:
            await _resolve_cf(cf, log_path, "time", now, client)
            continue
            
        # End of day close
        if market_is_closed:
            await _resolve_cf(cf, log_path, "eod", now, client)
            continue
            
        # Fetch current quote
        try:
            if instrument == "option":
                # We need to find the option instrument ID or use the quotes directly.
                # Since we don't store option instrument ID inside the simplified TradeSignal,
                # we query the option quotes for symbol or similar.
                # Actually, wait! In counterfactuals, if we only have the symbol, how do we query the option quote?
                # Ah! In the Robinhood client, we query quotes by instrument_id or option chain.
                # But wait! A simpler way is to save the option_id or quote instrument ID inside the counterfactual when enqueuing!
                # Wait, does TradeSignal have the option contract info?
                # TradeSignal in the spec does not have option_id. But wait!
                # If we modify TradeSignal to include `option_id` (e.g. `option_id: str | None`), it will be trivial to fetch the quote!
                # Yes! Let's check: Pydantic allows adding optional fields. Let's add `option_id: Optional[str] = None` to TradeSignal!
                # That is a perfect and necessary addition to rules_schema.py to let us fetch the correct option quote!
                pass
        except Exception as e:
            logger.error(f"Error fetching counterfactual quote for {symbol}: {e}")
            
        # Fetch current pricing
        price_data = await _get_current_pricing(cf, client)
        if not price_data:
            unresolved.append(cf)
            continue
            
        mark = price_data["mark"]
        bid = price_data["bid"]
        
        # Check triggers
        if mark >= cf["sim_tp"]:
            cf["resolved_exit"] = cf["sim_tp"]
            await _resolve_cf(cf, log_path, "tp", now, client, fixed_exit=cf["sim_tp"])
        elif mark <= cf["sim_sl"]:
            await _resolve_cf(cf, log_path, "stop", now, client, fixed_exit=bid)
        else:
            unresolved.append(cf)
            
    # Save back any remaining unresolved simulations
    try:
        with open(pending_path, "w") as f:
            json.dump(unresolved, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to save unresolved counterfactuals: {e}")

async def _get_current_pricing(cf: dict, client) -> Optional[Dict[str, float]]:
    try:
        symbol = cf["symbol"]
        instrument = cf["instrument"]
        
        if instrument == "equity":
            # Call get_equity_quotes
            res = await client.session.call_tool("get_equity_quotes", {"symbols": [symbol]})
            data = json.loads(res.content[0].text)
            quotes = data.get("data", {}).get("results", [])
            if quotes:
                quote = quotes[0]
                quote_dict = quote.get("quote", {}) if "quote" in quote else quote
                bid = float(quote_dict.get("bid_price", 0) or 0)
                last_trade = float(quote_dict.get("last_trade_price", 0) or quote_dict.get("price", 0) or 0)
                return {"mark": last_trade, "bid": bid}
        else: # option
            option_id = cf.get("option_id")
            if option_id:
                quotes = await client.get_option_quotes([option_id])
                if quotes:
                    quote = quotes[0]
                    bid = float(quote.get("bid_price", 0) or 0)
                    mark = float(quote.get("mark_price", 0) or quote.get("adjusted_mark_price", 0) or 0)
                    return {"mark": mark, "bid": bid}
    except Exception as e:
        logger.debug(f"Failed to get pricing for counterfactual {cf.get('symbol')}: {e}")
    return None

async def _resolve_cf(cf: dict, log_path: str, reason: str, now: datetime, client, fixed_exit: Optional[float] = None):
    symbol = cf["symbol"]
    qty = cf["qty"]
    multiplier = cf["multiplier"]
    sim_entry = cf["sim_entry"]
    
    # Determine exit price
    exit_price = fixed_exit
    if exit_price is None:
        price_data = await _get_current_pricing(cf, client)
        if price_data:
            exit_price = price_data["bid"]  # Default to bid (realistic market exit)
        else:
            exit_price = cf["sim_sl"] if reason == "stop" else (cf["sim_tp"] if reason == "tp" else sim_entry)
            
    sim_pnl = round((exit_price - sim_entry) * qty * multiplier, 2)
    
    resolved_entry = {
        "signal_id": cf["signal_id"],
        "rule_id": cf["rule_id"],
        "sim_entry": sim_entry,
        "sim_exit": exit_price,
        "sim_exit_reason": reason,
        "sim_pnl_usd": sim_pnl,
        "resolved_at": now.isoformat(),
        "assumptions": "entry at ask, exit at bid (except tp exit at limit), tp/sl per daemon config"
    }
    
    try:
        with open(log_path, "a") as f:
            f.write(json.dumps(resolved_entry) + "\n")
        logger.info(f"[Counterfactual Resolved] {symbol} resolved as '{reason}'. Exit={exit_price}, P&L=${sim_pnl:.2f}")
    except Exception as e:
        logger.error(f"Failed to write resolved counterfactual to log: {e}")

async def reconcile_pending_on_startup(client):
    """
    Called upon daemon startup. Checks if any pending counterfactuals from previous days are unresolved,
    resolving them as 'eod' or 'unresolved' if quotes are inaccessible.
    """
    pending_path, log_path = _get_cf_paths()
    if not os.path.exists(pending_path):
        return
        
    try:
        with open(pending_path, "r") as f:
            pending = json.load(f)
    except Exception as e:
        logger.error(f"Failed to read pending counterfactuals on startup: {e}")
        return
        
    if not pending:
        return
        
    unresolved = []
    ny_tz = ZoneInfo("America/New_York")
    now = datetime.now(ny_tz)
    
    for cf in pending:
        ts_entry = datetime.fromisoformat(cf["ts_entry"]).astimezone(ny_tz)
        
        # If the entry was on a previous calendar day, resolve as EOD or EOD time stop
        if ts_entry.date() < now.date():
            # Resolve EOD time (16:00 ET of entry day)
            eod_time = ts_entry.replace(hour=16, minute=0, second=0, microsecond=0)
            await _resolve_cf(cf, log_path, "eod", eod_time, client)
        else:
            unresolved.append(cf)
            
    # Save back remaining active counterfactuals
    try:
        with open(pending_path, "w") as f:
            json.dump(unresolved, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to save unresolved counterfactuals on startup: {e}")
