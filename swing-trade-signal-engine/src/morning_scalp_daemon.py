"""
Strategy B: Automated Morning Scalp Daemon (TQQQ / SOXL)

This script runs continuously:
1. Low-power mode outside trading hours (9:45 AM - 10:30 AM ET).
2. T+1 Settlement Guard: Automatically restricts daily risk to 50% of total equity.
3. Evaluates 5-minute VWAP support and RSI oversold conditions.
4. Gated entries checked via central rule engine pre_trade_gate().
5. Exit logic: 0.8% Take Profit, 0.5% Stop Loss, 30-minute Time Stop.
6. Logging to state/ledger.jsonl for central analytics.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import sys
import time
import uuid
from typing import Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
import pytz
import yfinance as yf
import logging
logging.getLogger('yfinance').setLevel(logging.CRITICAL)

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
# Add parent and grandparent paths for central gate engine imports
REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.append(REPO_DIR)
sys.path.append(os.path.join(REPO_DIR, "src"))

from accounting.database import insert_execution
from accounting.events import log_position_closed, log_order_acknowledged, log_order_submitted

from agents.head_agent import TradePlan, TradeBias
from data.robinhood_mcp_client import RobinhoodMCPClient
from etf_scalper import calculate_rsi, calculate_daily_vwap, calculate_bollinger_bands
from regime_classifier import TradingRegime, classify_regime, get_trading_config
from synthetic_wheel import run_wheel_strategy

from gate.engine import pre_trade_gate, _get_paths
from gate.rules_schema import TradeSignal, AccountState, OpenPosition
from gate.counterfactual import update_counterfactuals
from gate.pdt_tracker import get_rolling_day_trade_count, record_day_trade
from gate.governor import get_realized_pnl_from_ledger
from zoneinfo import ZoneInfo
from universe_generator import generate_dynamic_watchlist, fetch_bulk_history, DYNAMIC_WATCHLIST_PATH

# State paths
STATE_DIR = os.path.join(os.path.expanduser("~"), ".claude", "skills", "options-morning-agent", "state")
if not os.path.exists(STATE_DIR):
    STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills", "options-morning-agent", "state")
os.makedirs(STATE_DIR, exist_ok=True)

ACTIVE_SCALPS_PATH = os.path.join(STATE_DIR, "active_scalps.json")
CONTROL_PATH = os.path.join(STATE_DIR, "control.json")


def load_json(path: str, default: dict) -> dict:
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return default


def get_control() -> dict:
    default = {"halted": False, "halt_reason": "", "live": False, "rules_degraded": False}
    return load_json(CONTROL_PATH, default)


def get_market_time() -> Tuple[datetime.datetime, bool, bool]:
    """
    Get current Eastern time and verify if market is open and in the golden hour.
    """
    est = pytz.timezone("US/Eastern")
    now_est = datetime.datetime.now(est)
    is_weekday = now_est.weekday() < 5
    
    # Golden Hour: 9:45 AM to 10:30 AM ET
    start_time = now_est.replace(hour=9, minute=45, second=0, microsecond=0)
    end_time = now_est.replace(hour=10, minute=30, second=0, microsecond=0)
    in_golden_hour = start_time <= now_est <= end_time
    
    return now_est, is_weekday, in_golden_hour


async def get_active_scalp_position(client: RobinhoodMCPClient, tickers: List[str], dry_run: bool = False) -> Optional[Dict[str, any]]:
    """Fetch position if we currently own any of the target tickers."""
    if dry_run:
        scalps = load_active_scalps()
        for sym, scalp in scalps.items():
            if sym in tickers:
                return {
                    "symbol": sym,
                    "total_shares": scalp.get("qty", 1),
                    "available_shares": scalp.get("qty", 1),
                    "avg_price": scalp.get("entry_price", 0.0),
                }
        return None

    try:
        positions_res = await client.session.call_tool(
            "get_equity_positions", {"account_number": client.account_number}
        )
        positions_data = json.loads(positions_res.content[0].text)
        positions_list = positions_data.get("data", {}).get("positions", [])
        
        for pos in positions_list:
            symbol = pos.get("symbol")
            total_qty = float(pos.get("quantity") or 0.0)
            available_qty = float(pos.get("shares_available_for_sells") or 0.0)
            avg_price = float(pos.get("average_buy_price") or 0.0)
            if total_qty > 0 and symbol in tickers:
                return {
                    "symbol": symbol,
                    "total_shares": total_qty,
                    "available_shares": available_qty,
                    "avg_price": avg_price,
                }
    except Exception as e:
        print(f"[Daemon Error] Error fetching positions: {e}", file=sys.stderr)
    return None


async def get_active_orders(client: RobinhoodMCPClient, tickers: List[str]) -> Tuple[Dict[str, dict], Dict[str, dict]]:
    """Fetch active buy and sell orders for the target tickers."""
    buys = {}
    sells = {}
    try:
        orders_res = await client.session.call_tool(
            "get_equity_orders", {"account_number": client.account_number}
        )
        orders_data = json.loads(orders_res.content[0].text)
        orders_list = orders_data.get("data", {}).get("orders", [])
        
        for order in orders_list:
            state = order.get("state")
            if state in ["filled", "cancelled", "rejected", "failed", "partially_filled_cancelled"]:
                continue
                
            symbol = order.get("symbol")
            side = order.get("side")
            qty = float(order.get("quantity") or 0.0)
            price = float(order.get("price") or 0.0)
            order_id = order.get("id")
            
            if symbol in tickers:
                order_info = {"id": order_id, "quantity": qty, "price": price}
                if side == "buy":
                    buys[symbol] = order_info
                elif side == "sell":
                    sells[symbol] = order_info
    except Exception as e:
        print(f"[Daemon Error] Error fetching orders: {e}", file=sys.stderr)
    return buys, sells


# --- SAFETY ACTIVE SCALPS STATE HELPERS ---

def load_active_scalps() -> dict:
    if os.path.exists(ACTIVE_SCALPS_PATH):
        try:
            with open(ACTIVE_SCALPS_PATH, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_active_scalp(symbol: str, entry_price: float, qty: int, max_loss_usd: float, rsi: Optional[float], vwap_distance_pct: Optional[float], gap_pct: Optional[float], tp_order_id: Optional[str] = None, signal_id: Optional[str] = None):
    data = load_active_scalps()
    ny_tz = ZoneInfo("America/New_York")
    data[symbol.upper()] = {
        "symbol": symbol.upper(),
        "ts_entry": datetime.datetime.now(ny_tz).isoformat(),
        "entry_price": entry_price,
        "qty": qty,
        "max_loss_usd": max_loss_usd,
        "rsi": rsi,
        "vwap_distance_pct": vwap_distance_pct,
        "gap_pct": gap_pct,
        "mae_pct": 0.0,
        "mfe_pct": 0.0,
        "tp_order_id": tp_order_id,
        "signal_id": signal_id
    }
    try:
        with open(ACTIVE_SCALPS_PATH, "w") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"Error saving active stock scalp state: {e}", file=sys.stderr)


# Signal metadata written at buy-order placement, consumed when the fill shows up
# in broker positions and the scalp gets registered by the state-cache sync.
PENDING_SCALP_SIGNALS_PATH = os.path.join(STATE_DIR, "pending_scalp_signals.json")


def save_pending_scalp_signal(symbol: str, meta: dict) -> None:
    data = load_json(PENDING_SCALP_SIGNALS_PATH, {})
    data[symbol.upper()] = meta
    try:
        with open(PENDING_SCALP_SIGNALS_PATH, "w") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"Error saving pending scalp signal metadata: {e}", file=sys.stderr)


def pop_pending_scalp_signal(symbol: str) -> dict:
    data = load_json(PENDING_SCALP_SIGNALS_PATH, {})
    meta = data.pop(symbol.upper(), None)
    if meta is not None:
        try:
            with open(PENDING_SCALP_SIGNALS_PATH, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass
    return meta or {}


def update_active_scalp_excursion(symbol: str, current_pnl_pct: float):
    data = load_active_scalps()
    symbol_upper = symbol.upper()
    if symbol_upper in data:
        pnl_pct_val = current_pnl_pct * 100.0
        if pnl_pct_val < data[symbol_upper]["mae_pct"]:
            data[symbol_upper]["mae_pct"] = round(pnl_pct_val, 2)
        if pnl_pct_val > data[symbol_upper]["mfe_pct"]:
            data[symbol_upper]["mfe_pct"] = round(pnl_pct_val, 2)
        try:
            with open(ACTIVE_SCALPS_PATH, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass


def remove_active_scalp(symbol: str) -> Optional[dict]:
    data = load_active_scalps()
    pos_data = data.pop(symbol.upper(), None)
    if pos_data:
        try:
            with open(ACTIVE_SCALPS_PATH, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass
    return pos_data


def diagnose_scalp_lesson(realized_pl: float, realized_pct: float, info: dict) -> str:
    if realized_pl >= 0:
        return "none"
        
    ts_str = info.get("ts_entry")
    if ts_str:
        try:
            ts_dt = datetime.datetime.fromisoformat(ts_str).astimezone(ZoneInfo("America/New_York"))
            entry_time = ts_dt.time()
            if datetime.time(11, 30) <= entry_time <= datetime.time(14, 0):
                return "midday_lull"
        except Exception:
            pass
            
    return "other"


async def execute_stop_loss(client: RobinhoodMCPClient, symbol: str, shares: int, current_price: float, sells_by_symbol: dict) -> bool:
    """Execute programmatic stop loss by cancelling the target sell order and selling at market."""
    print(f"!!! STOP-LOSS BREACHED for {symbol} at ${current_price:.2f} !!!")
    
    # 1. Cancel open limit sell order
    if symbol in sells_by_symbol:
        order_id = sells_by_symbol[symbol]["id"]
        print(f"  -> Cancelling target sell order {order_id}...")
        try:
            await client.session.call_tool("cancel_equity_order", {
                "account_number": client.account_number,
                "order_id": order_id
            })
            await asyncio.sleep(2) # propagation buffer
        except Exception as e:
            print(f"  -> Error cancelling: {e}", file=sys.stderr)
            
    # 2. Place marketable exit (priced 5% below bid to cross immediately)
    exit_price = round(current_price * 0.95, 2)
    try:
        res = await client.execute_equity_order(
            symbol=symbol,
            side="sell",
            quantity=shares,
            price=exit_price
        )
        if res.get("status") == "success":
            print(f"SUCCESS: Stop-loss executed. Sold {shares} shares of {symbol} at ${exit_price:.2f}")
            return True
        else:
            print(f"FAILED to place exit order: {res.get('error')}")
    except Exception as e:
        print(f"Exception placing stop-loss exit: {e}", file=sys.stderr)
    return False


async def execute_take_profit(client: RobinhoodMCPClient, symbol: str, shares: int, target_price: float) -> Optional[str]:
    """Place the GTC take-profit limit sell order and returns order ID."""
    print(f" -> {symbol}: No active sell order. Placing take-profit limit sell at ${target_price:.2f}...")
    try:
        res = await client.execute_equity_order(
            symbol=symbol,
            side="sell",
            quantity=shares,
            price=target_price
        )
        if res.get("status") == "success":
            print(f"SUCCESS: Placed GTC TP sell limit order at ${target_price:.2f}")
            try:
                resp_json = json.loads(res["response"])
                return resp_json.get("data", {}).get("order", {}).get("id")
            except Exception:
                pass
    except Exception as e:
        print(f"Exception placing take-profit exit order: {e}", file=sys.stderr)
    return None


async def log_scalp_exit(symbol: str, pos_info: dict, exit_price: float, reason: str):
    qty = pos_info["qty"]
    entry_price = pos_info["entry_price"]
    
    realized_pl = round((exit_price - entry_price) * qty, 2)
    realized_pct = round(((exit_price - entry_price) / entry_price) * 100.0, 2)
    
    time_in_trade = (datetime.datetime.now(ZoneInfo("America/New_York")) - datetime.datetime.fromisoformat(pos_info["ts_entry"])).total_seconds()
    r_mult = realized_pl / pos_info["max_loss_usd"] if pos_info["max_loss_usd"] > 0 else 0.0
    lesson = diagnose_scalp_lesson(realized_pl, realized_pct, pos_info)
    
    rules_path, _, _ = _get_paths()
    gate_ver = 1
    if os.path.exists(rules_path):
        try:
            with open(rules_path, "r") as f:
                gate_ver = json.load(f).get("version", 1)
        except Exception:
            pass
            
    trade_record = {
        "ts": datetime.datetime.now(ZoneInfo("America/New_York")).isoformat(),
        "daemon": "morning_scalp",
        "signal_id": pos_info.get("signal_id"),
        "symbol": symbol.upper(),
        "qty": qty,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "realized_pl": realized_pl,
        "realized_pct": realized_pct,
        "setup": reason,
        "risk_at_entry_usd": pos_info["max_loss_usd"],
        "r_multiple": round(r_mult, 2),
        "spread_at_entry_pct": pos_info.get("spread_pct", 0.0),
        "slippage_entry_usd": 0.0,
        "slippage_exit_usd": 0.0,
        "mae_pct": pos_info.get("mae_pct", 0.0),
        "mfe_pct": pos_info.get("mfe_pct", 0.0),
        "time_in_trade_sec": int(time_in_trade),
        "lesson_category": lesson,
        "gate_version": gate_ver
    }
    
    # Write to central ledger
    repo_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    central_ledger = os.path.join(repo_dir, "state", "ledger.jsonl")
    try:
        with open(central_ledger, "a") as f:
            f.write(json.dumps(trade_record) + "\n")
        print(f"Logged completed scalp exit to central ledger for {symbol}.")
    except Exception as e:
        print(f"Error appending central scalp ledger: {e}", file=sys.stderr)
        
    # Day trade check
    entry_date = datetime.datetime.fromisoformat(pos_info["ts_entry"]).astimezone(ZoneInfo("America/New_York")).date()
    if entry_date == datetime.datetime.now(ZoneInfo("America/New_York")).date():
        record_day_trade(symbol)
        
    remove_active_scalp(symbol)


async def run_stock_scalp_agent(
    tickers: List[str],
    strategy: str,
    profit_target: float,
    stop_loss: float,
    entry_discount: float,
    trend_filter: bool,
    allocation_fraction: float,
    max_trades_per_day: int,
    live: bool,
    test_mode: bool,
    ignore_time_restriction: bool,
    max_alloc_per_ticker: float,
    dynamic_universe: bool = False,
    watchlist_name: Optional[str] = None
) -> None:
    dry_run = not live
    print("=" * 80)
    print("STARTING AUTONOMOUS MORNING STOCK SCALP AGENT")
    print(f"Tickers: {tickers} | Strategy: {strategy.upper()}")
    print(f"Profit Target: {'regime-driven' if profit_target is None else f'+{profit_target}%'} | "
          f"Stop Loss: {'regime-driven' if stop_loss is None else f'-{stop_loss}%'}")
    print(f"Allocation Fraction: {'regime-driven' if allocation_fraction is None else f'{allocation_fraction*100:.1f}%'}")
    print(f"Modes: Live = {live} | Test Mode = {test_mode} | Ignore Time = {ignore_time_restriction}")
    print("=" * 80)

    trades_completed_today = 0
    current_trade_date = None
    had_active_position = False
    
    # Cache exit targets
    exit_targets = {}
    simulated_exited_positions = set()
    closing_pending = {}
    cooldown_until = {}

    async with RobinhoodMCPClient() as client:
        if not client.account_number:
            print("[Critical Error] No account number available. Exiting...", file=sys.stderr)
            return

        # Resolve watchlist/universe initially
        if watchlist_name:
            print(f"Resolving tickers from Robinhood watchlist '{watchlist_name}'...")
            wl_tickers = await client.get_watchlist_tickers(watchlist_name)
            if wl_tickers:
                tickers = wl_tickers
                print(f"Watchlist tickers loaded: {tickers}")
        elif dynamic_universe:
            print("Resolving dynamic universe watchlist...")
            tickers = await generate_dynamic_watchlist(client)
        elif os.path.exists(DYNAMIC_WATCHLIST_PATH) and strategy == "morning_scalp":
            try:
                with open(DYNAMIC_WATCHLIST_PATH) as f:
                    tickers = json.load(f)
                    print(f"Loaded dynamic watchlist from file: {tickers}")
            except Exception:
                pass

        while True:
            try:
                now, is_weekday, is_golden_hour = get_market_time()
                today_str = now.strftime("%Y-%m-%d")
                
                # Testing overrides
                if test_mode:
                    is_weekday = True
                    is_golden_hour = True
                    
                if ignore_time_restriction:
                    if is_weekday:
                        is_golden_hour = True
                        
                # Reset trade counts
                if today_str != current_trade_date:
                    current_trade_date = today_str
                    trades_completed_today = 0
                    simulated_exited_positions.clear()
                    print(f"\n[{now.strftime('%H:%M:%S')}] Started new stock scalp session for {today_str}.")
                    if watchlist_name:
                        wl_tickers = await client.get_watchlist_tickers(watchlist_name)
                        if wl_tickers:
                            tickers = wl_tickers
                            print(f"Dynamic watchlist updated: {tickers}")
                    elif dynamic_universe:
                        print("Regenerating dynamic watchlist...")
                        tickers = await generate_dynamic_watchlist(client)

                # 1. Evaluate Session parameters config
                regime_info = classify_regime()
                session_config = get_trading_config(regime_info)
                print(f"[{now.strftime('%H:%M:%S')}] Regime: {regime_info['regime'].value} — {regime_info['reason']}")

                # `strategy` is intentionally always CLI-controlled, not regime-controlled:
                # each run-*.sh watchdog is a dedicated process locked to one strategy
                # (bb_scalper / synthetic_wheel / morning_scalp), and letting regime silently
                # swap which strategy a given process runs would fight that design. Regime's
                # own "strategy" suggestion (e.g. LOW_VOL_CHOP -> bb_scalper) is discarded here.
                session_config["strategy"] = strategy
                # `tickers` is also always CLI-controlled — the operator's curated per-daemon
                # watchlist (e.g. 11 names for bb_scalper) is more deliberate than regime's
                # narrow 2-ticker suggestion, except the BEARISH_TREND inverse-ETF swap below.
                session_config["tickers"] = tickers

                # Everything else here previously stomped the regime classifier's output
                # unconditionally with CLI defaults every loop iteration, which is what
                # neutered regime-based sizing entirely (see 2026-07 audit). Now an explicit
                # CLI flag still wins (operator override), but omitting the flag lets the
                # regime-derived value from get_trading_config() flow through untouched.
                if profit_target is not None:
                    session_config["profit_target"] = profit_target
                if stop_loss is not None:
                    session_config["stop_loss"] = stop_loss
                if entry_discount is not None:
                    session_config["entry_discount"] = entry_discount
                if trend_filter is not None:
                    session_config["trend_filter"] = trend_filter
                if allocation_fraction is not None:
                    session_config["allocation_fraction"] = allocation_fraction

                # BEARISH_TREND regime swaps to inverse ETFs (SQQQ/SOXS) in get_trading_config —
                # honor that swap for the default TQQQ/SOXL watchlist rather than discarding it,
                # since fighting a confirmed bearish trend with long leveraged ETFs is exactly
                # the kind of thing regime detection exists to prevent.
                if regime_info["regime"] == TradingRegime.BEARISH_TREND and set(tickers) == {"TQQQ", "SOXL"}:
                    session_config["tickers"] = ["SQQQ", "SOXS"]
                
                # Resolve live/dry_run mode dynamically from control.json
                try:
                    control = get_control()
                    strategy_name = session_config.get("strategy", "morning_scalp")
                    strat_live = control.get("strategies", {}).get(strategy_name, {}).get("live", False)
                    live = strat_live
                    dry_run = not live
                except Exception as e:
                    print(f"Error dynamically resolving live mode: {e}")

                # Strategy A: Wheel Strategy
                if session_config["strategy"] == "synthetic_wheel":
                    skip_buys = not is_golden_hour
                    print(f"[{now.strftime('%H:%M:%S')}] Executing Wheel Strategy Cycle (skip_buys={skip_buys})...")
                    stop_loss_val = session_config["stop_loss"] if session_config["stop_loss"] > 0 else None
                    await run_wheel_strategy(
                        tickers=session_config["tickers"],
                        profit_target_percent=session_config["profit_target"],
                        entry_discount_percent=session_config["entry_discount"],
                        stop_loss_percent=stop_loss_val,
                        trend_filter=session_config["trend_filter"],
                        max_allocation=max_alloc_per_ticker,
                        skip_buys=skip_buys,
                        dry_run=dry_run
                    )
                    if test_mode:
                        break
                    await asyncio.sleep(60)
                    continue

                # Strategy B: Golden Hour Scalper
                active_tickers = session_config["tickers"]
                active_profit_target = session_config["profit_target"]
                active_stop_loss = session_config["stop_loss"]
                active_allocation_fraction = session_config["allocation_fraction"]
                active_rsi_range = session_config.get("rsi_range", (35.0, 45.0))
                active_rsi_oversold = session_config.get("rsi_oversold_threshold", 30.0)
                active_std_dev = session_config.get("bollinger_std_dev", 2.0)
                active_vwap_zone = session_config.get("vwap_zone", (-0.3, 0.3))

                # Fetch position and orders
                position = await get_active_scalp_position(client, active_tickers, dry_run=dry_run)
                if position and dry_run and position["symbol"] in simulated_exited_positions:
                    position = None
                    
                buys, sells = await get_active_orders(client, active_tickers)

                # Track completed trades metrics
                if position:
                    had_active_position = True
                elif had_active_position:
                    trades_completed_today += 1
                    print(f"[{now.strftime('%H:%M:%S')}] Trade resolved/closed. Completed trades today: {trades_completed_today}/{max_trades_per_day}")
                    had_active_position = False
                    exit_targets.clear()

                # A. Monitor Open Positions
                if position:
                    symbol = position["symbol"]
                    total_shares = int(position["total_shares"])
                    available_shares = int(position["available_shares"])
                    avg_price = position["avg_price"]

                    quotes = await client.get_snapshots([symbol])
                    current_price = quotes[0].current_price if quotes else avg_price

                    stop_price = round(avg_price * (1 - active_stop_loss / 100), 2)
                    
                    if session_config["strategy"] == "bb_scalper":
                        if symbol not in exit_targets:
                            try:
                                df_exit = yf.Ticker(symbol).history(interval="2m", period="5d")
                                _, middle_band, _ = calculate_bollinger_bands(df_exit, period=20, num_std_dev=active_std_dev)
                                if middle_band is not None:
                                    exit_targets[symbol] = max(round(middle_band, 2), round(avg_price * (1 + active_profit_target / 100), 2))
                                else:
                                    exit_targets[symbol] = round(avg_price * (1 + active_profit_target / 100), 2)
                            except Exception:
                                exit_targets[symbol] = round(avg_price * (1 + active_profit_target / 100), 2)
                        target_price = exit_targets[symbol]
                    else:
                        target_price = round(avg_price * (1 + active_profit_target / 100), 2)

                    pnl_pct = (current_price - avg_price) / avg_price
                    pnl_pct_val = pnl_pct * 100.0

                    print(f"[{now.strftime('%H:%M:%S')}] MONITORING {symbol}: Price=${current_price:.2f} | Cost=${avg_price:.2f} | PnL={pnl_pct_val:+.2f}% | Stop=${stop_price:.2f} | Target=${target_price:.2f}")

                    # Setup state cache if missing
                    active_scalps = load_active_scalps()
                    if symbol not in active_scalps:
                        max_loss_usd = avg_price * total_shares * (active_stop_loss / 100.0)
                        signal_meta = pop_pending_scalp_signal(symbol)
                        save_active_scalp(
                            symbol=symbol,
                            entry_price=avg_price,
                            qty=total_shares,
                            max_loss_usd=max_loss_usd,
                            rsi=signal_meta.get("rsi"),
                            vwap_distance_pct=signal_meta.get("vwap_distance_pct"),
                            gap_pct=signal_meta.get("gap_pct"),
                            signal_id=signal_meta.get("signal_id")
                        )
                        if not dry_run:
                            # Reconcile buy executions in SQLite
                            try:
                                orders_res = await client.session.call_tool("get_equity_orders", {"account_number": client.account_number})
                                orders_data = json.loads(orders_res.content[0].text)
                                orders_list = orders_data.get("data", {}).get("orders", [])
                                for order in orders_list:
                                    if order.get("state") == "filled" and order.get("symbol") == symbol.upper() and order.get("side") == "buy":
                                        # Insert all executions for this buy order
                                        executions = order.get("executions", [])
                                        if executions:
                                            for exec_item in executions:
                                                exec_data = {
                                                    "broker_execution_id": exec_item.get("id"),
                                                    "broker_order_id": order.get("id"),
                                                    "symbol": symbol,
                                                    "side": "buy",
                                                    "quantity": float(exec_item.get("quantity")),
                                                    "fill_price": float(exec_item.get("price")),
                                                    "executed_at": exec_item.get("timestamp") or order.get("updated_at")
                                                }
                                                insert_execution(exec_data)
                                        else:
                                            # Fallback to order ID
                                            exec_data = {
                                                "broker_execution_id": f"order-{order.get('id')}",
                                                "broker_order_id": order.get("id"),
                                                "symbol": symbol,
                                                "side": "buy",
                                                "quantity": float(order.get("quantity") or total_shares),
                                                "fill_price": float(order.get("price") or avg_price),
                                                "executed_at": order.get("updated_at") or datetime.datetime.now().isoformat()
                                            }
                                            insert_execution(exec_data)
                                        break
                            except Exception as e:
                                print(f"Error fetching buy fill executions for {symbol}: {e}")
                        active_scalps = load_active_scalps()
                        
                    pos_info = active_scalps[symbol]
                    update_active_scalp_excursion(symbol, pnl_pct)

                    # Check exits
                    ts_entry = datetime.datetime.fromisoformat(pos_info["ts_entry"]).astimezone(ZoneInfo("America/New_York"))
                    elapsed_min = (datetime.datetime.now(ZoneInfo("America/New_York")) - ts_entry).total_seconds() / 60.0

                    # 1. Stop Loss Exit
                    if current_price <= stop_price:
                        if dry_run:
                            print(f"[DRY RUN] Would execute stop-loss exit for {total_shares} shares of {symbol}.")
                            simulated_exited_positions.add(symbol.upper())
                            await log_scalp_exit(symbol, pos_info, current_price, f"Stop-Loss hit ({pnl_pct_val:.2f}% <= -{active_stop_loss:.2f}%)")
                        else:
                            success = await execute_stop_loss(client, symbol, total_shares, current_price, sells)
                            if success:
                                closing_pending[symbol.upper()] = time.time()
                                print(f"[{now.strftime('%H:%M:%S')}] Stop-Loss submitted. Marked {symbol} as CLOSING_PENDING.")
                                
                    # 2. Time Stop Exit (30-minute hold cap)
                    elif elapsed_min >= 30.0:
                        exit_price = round(current_price * 0.95, 2)
                        if dry_run:
                            print(f"[DRY RUN] Would execute 30-minute time-stop exit for {total_shares} shares of {symbol}.")
                            simulated_exited_positions.add(symbol.upper())
                            await log_scalp_exit(symbol, pos_info, current_price, "Time stop hit (30-minute hold cap exceeded)")
                        else:
                            success = await execute_stop_loss(client, symbol, total_shares, current_price, sells)
                            if success:
                                closing_pending[symbol.upper()] = time.time()
                                print(f"[{now.strftime('%H:%M:%S')}] Time Stop exit submitted. Marked {symbol} as CLOSING_PENDING.")
                                
                    # 3. Placement/check GTC Take Profit Limit
                    elif available_shares > 0:
                        if dry_run:
                            print(f"[DRY RUN] Would place GTC take-profit limit sell order for {available_shares} shares at ${target_price:.2f}.")
                        else:
                            tp_order_id = await execute_take_profit(client, symbol, available_shares, target_price)
                            if tp_order_id and not pos_info.get("tp_order_id"):
                                pos_info["tp_order_id"] = tp_order_id
                                save_active_scalp(
                                    symbol=symbol,
                                    entry_price=pos_info["entry_price"],
                                    qty=pos_info["qty"],
                                    max_loss_usd=pos_info["max_loss_usd"],
                                    rsi=pos_info["rsi"],
                                    vwap_distance_pct=pos_info["vwap_distance_pct"],
                                    gap_pct=pos_info["gap_pct"],
                                    tp_order_id=tp_order_id,
                                    signal_id=pos_info.get("signal_id")
                                )

                    # Loop check interval (5s when holding position)
                    if test_mode:
                        break
                    await asyncio.sleep(5)
                    continue

                # Check if position resolved (TP filled or manually exited)
                active_scalps = load_active_scalps()
                if active_scalps:
                    # Fetch all active broker positions to build held_symbols
                    held_symbols = set()
                    try:
                        positions_res = await client.session.call_tool("get_equity_positions", {"account_number": client.account_number})
                        positions_data = json.loads(positions_res.content[0].text)
                        positions_list = positions_data.get("data", {}).get("positions", [])
                        for p in positions_list:
                            qty = float(p.get("quantity") or 0.0)
                            if qty > 0:
                                held_symbols.add(p.get("symbol").upper())
                    except Exception as e:
                        print(f"Error fetching open positions list for reconciliation: {e}")

                    for sym, pos_info in list(active_scalps.items()):
                        sym_upper = sym.upper()
                        # If not held on broker, or if dry run and symbol in simulated_exited_positions
                        is_held = (sym_upper in held_symbols)
                        if dry_run and sym_upper in simulated_exited_positions:
                            is_held = False
                            
                        if not is_held:
                            print(f"  Scalp position {sym} is no longer active on Robinhood. Reconciling close...")
                            exit_price = pos_info["entry_price"] * (1.0 + active_profit_target / 100.0) # default
                            reconciled = False
                            
                            if dry_run:
                                reconciled = True
                            else:
                                try:
                                    orders_res = await client.session.call_tool("get_equity_orders", {"account_number": client.account_number})
                                    orders_data = json.loads(orders_res.content[0].text)
                                    orders_list = orders_data.get("data", {}).get("orders", [])
                                    for order in orders_list:
                                        if order.get("state") == "filled" and order.get("symbol") == sym_upper and order.get("side") == "sell":
                                            # Reconcile executions
                                            executions = order.get("executions", [])
                                            if executions:
                                                for exec_item in executions:
                                                    exec_id = exec_item.get("id")
                                                    exec_data = {
                                                        "broker_execution_id": exec_id,
                                                        "broker_order_id": order.get("id"),
                                                        "symbol": sym,
                                                        "side": "sell",
                                                        "quantity": float(exec_item.get("quantity")),
                                                        "fill_price": float(exec_item.get("price")),
                                                        "executed_at": exec_item.get("timestamp") or order.get("updated_at")
                                                    }
                                                    inserted = insert_execution(exec_data)
                                                    if inserted:
                                                        exit_price = float(exec_item.get("price"))
                                                        reconciled = True
                                                        print(f"Recorded new execution {exec_id} for exit of {sym} at ${exit_price:.2f}.")
                                            else:
                                                # Fallback to order ID
                                                fallback_id = f"order-{order.get('id')}"
                                                exec_data = {
                                                    "broker_execution_id": fallback_id,
                                                    "broker_order_id": order.get("id"),
                                                    "symbol": sym,
                                                    "side": "sell",
                                                    "quantity": float(order.get("quantity") or pos_info["qty"]),
                                                    "fill_price": float(order.get("price") or exit_price),
                                                    "executed_at": order.get("updated_at") or datetime.datetime.now().isoformat()
                                                }
                                                inserted = insert_execution(exec_data)
                                                if inserted:
                                                    exit_price = float(order.get("price") or exit_price)
                                                    reconciled = True
                                                    print(f"Recorded fallback order-level execution {fallback_id} for exit of {sym} at ${exit_price:.2f}.")
                                            break
                                except Exception as e:
                                    print(f"Error fetching sell fill price for {sym}: {e}")

                            # If this is a new execution or fallback manual exit, log exit
                            if reconciled:
                                closing_pending.pop(sym_upper, None)
                                cooldown_until[sym_upper] = time.time() + 300
                                await log_scalp_exit(sym, pos_info, exit_price, "Target TP filled or manual exit")
                            else:
                                # Already reconciled previously, just clean local state files
                                print(f"Scalp position {sym} was already reconciled. Cleaning up active scalp reference.")
                                remove_active_scalp(sym)
                                closing_pending.pop(sym_upper, None)

                # B. Active Buy Order Pending Fill
                if buys:
                    print(f"[{now.strftime('%H:%M:%S')}] Active buy order is pending fill for: {list(buys.keys())}. Polling in 5s...")
                    if test_mode:
                        break
                    await asyncio.sleep(5)
                    continue

                # C. Idle Checks
                if not is_golden_hour or not is_weekday:
                    if ignore_time_restriction:
                        print(f"[{now.strftime('%H:%M:%S')}] Idle. Waiting for market session...")
                    else:
                        print(f"[{now.strftime('%H:%M:%S')}] Idle. Waiting for market golden hour (9:45 AM - 10:30 AM ET)...")
                    await asyncio.sleep(60)
                    continue

                # D. Entry Scanning (Golden Hour only)
                if trades_completed_today >= max_trades_per_day:
                    print(f"[{now.strftime('%H:%M:%S')}] Already completed {trades_completed_today} trade(s) today. Standing down.")
                    await asyncio.sleep(60)
                    continue

                print(f"[{now.strftime('%H:%M:%S')}] Scanning for entry setups during golden hour (Trades completed: {trades_completed_today}/{max_trades_per_day})...")
                
                # SPY Filter Check
                try:
                    spy_df = yf.Ticker("SPY").history(interval="5m", period="5d")
                    if session_config["strategy"] == "bb_scalper":
                        spy_rsi = calculate_rsi(spy_df)
                        spy_passed = spy_rsi is None or spy_rsi >= 25.0
                        spy_details = f"RSI={spy_rsi:.1f if spy_rsi else 'N/A'}"
                    else:
                        spy_sma_20 = spy_df["Close"].rolling(window=20).mean().iloc[-1]
                        spy_current = spy_df["Close"].iloc[-1]
                        spy_passed = spy_current >= spy_sma_20
                        spy_details = f"Price=${spy_current:.2f} vs SMA ${spy_sma_20:.2f}"
                except Exception as e:
                    spy_passed = True
                    spy_details = f"Filter error: {e}"

                if not spy_passed:
                    print(f" -> SPY market filter stands down ({spy_details}). Skipping entries.")
                    await asyncio.sleep(10)
                    continue

                total_equity = await client.get_buying_power()
                try:
                    port_res = await client.session.call_tool("get_portfolio", {"account_number": client.account_number})
                    port_data = json.loads(port_res.content[0].text)
                    data_dict = port_data.get("data", {})
                    total_equity = float(data_dict.get("total_value") or data_dict.get("equity") or data_dict.get("equity_value") or total_equity)
                except Exception:
                    pass
                
                # Check Daily Loss Halt Kill Switch
                control = get_control()
                strategy_name = session_config.get("strategy", "morning_scalp")
                strat_halt = control.get("strategies", {}).get(strategy_name, {}).get("halted", False)
                if strat_halt:
                    print(f" -> [HALTED] Kill switch tripped in control.json for strategy '{strategy_name}'. skipping entries.")
                    await asyncio.sleep(30)
                    continue
                    
                # Dynamic Sizing Limit (T+1 Compliance)
                daily_risk_limit = total_equity * active_allocation_fraction
                buying_power = await client.get_buying_power()
                allocation = min(buying_power, daily_risk_limit)

                print(f" -> Account Equity: ${total_equity:.2f} | Daily Risk Cap: ${daily_risk_limit:.2f} | Buying Power: ${buying_power:.2f} | Scalp Allocation: ${allocation:.2f}")

                # Bulk download historical bars for active_tickers
                bar_interval = "2m" if session_config["strategy"] == "bb_scalper" else "5m"
                print(f"Bulk downloading historical data ({bar_interval}) for: {active_tickers}...")
                bulk_bars = fetch_bulk_history(active_tickers, period="5d", interval=bar_interval)
                
                print(f"Bulk downloading daily data for gap calculation...")
                bulk_daily = fetch_bulk_history(active_tickers, period="5d", interval="1d")

                for symbol in active_tickers:
                    symbol_upper = symbol.upper()
                    if symbol_upper in closing_pending:
                        print(f"  - {symbol}: skipping entry checks (CLOSING_PENDING).")
                        continue
                    if time.time() < cooldown_until.get(symbol_upper, 0.0):
                        rem_cd = int(cooldown_until[symbol_upper] - time.time())
                        print(f"  - {symbol}: skipping entry checks (COOLDOWN: {rem_cd}s remaining).")
                        continue
                    try:
                        df = bulk_bars.get(symbol)
                        if df is None or len(df) < 20:
                            # Fallback
                            df = yf.Ticker(symbol).history(interval=bar_interval, period="5d")
                            if len(df) < 20:
                                continue
                            
                        rsi = calculate_rsi(df)
                        current_price = float(df["Close"].iloc[-1])
                        
                        if rsi is None:
                            continue

                        # Gap pct calculation
                        try:
                            df_daily = bulk_daily.get(symbol)
                            if df_daily is None or df_daily.empty:
                                df_daily = yf.Ticker(symbol).history(period="5d")
                            if len(df_daily) >= 2:
                                prev_close = df_daily["Close"].iloc[-2]
                                today_open = df_daily["Open"].iloc[-1]
                                gap_pct = (today_open - prev_close) / prev_close
                            else:
                                gap_pct = 0.0
                        except Exception:
                            gap_pct = 0.0

                        if session_config["strategy"] == "bb_scalper":
                            upper, middle, lower = calculate_bollinger_bands(df, period=20, num_std_dev=active_std_dev)
                            if lower is None:
                                continue
                            passed_indicators = current_price <= lower and rsi <= active_rsi_oversold
                            indicator_details = f"Price=${current_price:.2f} | Lower Band=${lower:.2f} | RSI={rsi:.1f}"
                            vwap_dist = 0.0
                        else:
                            vwap = calculate_daily_vwap(df)
                            if vwap is None:
                                continue
                            distance_to_vwap = ((current_price - vwap) / vwap) * 100
                            vwap_dist = distance_to_vwap / 100.0
                            passed_indicators = active_vwap_zone[0] <= distance_to_vwap <= active_vwap_zone[1] and active_rsi_range[0] <= rsi <= active_rsi_range[1]
                            indicator_details = f"Price=${current_price:.2f} | VWAP=${vwap:.2f} (Dist={distance_to_vwap:+.2f}%) | RSI={rsi:.1f}"

                        print(f"  - {symbol}: {indicator_details}")

                        if passed_indicators:
                            buy_price = round(current_price, 2)
                            
                            # Risk-based sizing: 1.5% max equity risk
                            max_risk_allowed = total_equity * 0.015
                            risk_per_share = buy_price * (active_stop_loss / 100.0)
                            shares = int(max_risk_allowed // risk_per_share)
                            
                            # Bound notional limit: Max position size allocation
                            max_shares_by_notional = int(min(allocation, total_equity * 0.20) // buy_price)
                            shares = min(shares, max_shares_by_notional)
                            
                            if shares <= 0:
                                print(f"    [SKIP] Allocation insufficient to buy 1 share of {symbol}.")
                                continue

                            print(f"  *** BUY SIGNAL PASSED for {symbol} ***")
                            
                            # Gather AccountState details
                            open_positions_schema = []
                            # Re-query open positions
                            res_pos_check = await client.session.call_tool("get_equity_positions", {"account_number": client.account_number})
                            pos_data_check = json.loads(res_pos_check.content[0].text)
                            pos_list_check = pos_data_check.get("data", {}).get("positions", [])
                            
                            tot_open_risk = 0.0
                            tot_open_notional = 0.0
                            
                            for p in pos_list_check:
                                p_sym = p.get("symbol")
                                p_qty = float(p.get("quantity") or 0.0)
                                p_avg = float(p.get("average_buy_price") or 0.0)
                                if p_qty > 0:
                                    p_notional = p_qty * p_avg
                                    p_risk = p_notional * (active_stop_loss / 100.0)
                                    open_positions_schema.append(OpenPosition(
                                        symbol=p_sym,
                                        instrument="equity",
                                        qty=p_qty,
                                        notional_usd=p_notional,
                                        max_loss_usd=p_risk
                                    ))
                                    tot_open_risk += p_risk
                                    tot_open_notional += p_notional
                                    
                            realized_today, realized_week = get_realized_pnl_from_ledger()
                            rolling_pdt = get_rolling_day_trade_count()
                            
                            account_state = AccountState(
                                equity_usd=total_equity,
                                open_positions=open_positions_schema,
                                total_open_risk_usd=tot_open_risk,
                                total_open_notional_usd=tot_open_notional,
                                day_trades_rolling5=rolling_pdt,
                                realized_pnl_today_usd=realized_today,
                                realized_pnl_week_usd=realized_week
                            )
                            
                            # Create TradeSignal model
                            signal_id = str(uuid.uuid4())
                            minutes_since_open = max(0.0, (datetime.datetime.now(ZoneInfo("America/New_York")) - datetime.datetime.now(ZoneInfo("America/New_York")).replace(hour=9, minute=30, second=0, microsecond=0)).total_seconds() / 60.0)
                            
                            signal_obj = TradeSignal(
                                signal_id=signal_id,
                                daemon="morning_scalp",
                                symbol=symbol,
                                instrument="equity",
                                side="buy_shares",
                                ts=datetime.datetime.now(ZoneInfo("America/New_York")),
                                bid=buy_price,
                                ask=buy_price,
                                mid=buy_price,
                                spread_pct=0.001, # small default for equities
                                qty=shares,
                                notional_usd=shares * buy_price,
                                max_loss_usd=shares * risk_per_share,
                                rsi=rsi,
                                vwap_distance_pct=vwap_dist,
                                gap_pct=gap_pct,
                                iv=None,
                                minutes_since_open=minutes_since_open,
                                opening_range_break=False
                            )
                            
                            # Route through Pre-trade Gate
                            gate_res = pre_trade_gate(signal_obj, account_state)
                            if not gate_res.allowed:
                                print(f"  [GATE BLOCKED] Trade signal blocked by {gate_res.blocked_by}! Reason: {gate_res.governor_verdict.reason or 'Rules condition match'}")
                                continue

                            if dry_run:
                                print(f"  [DRY RUN] Simulating Paper Buy of {shares} shares of {symbol} at ${buy_price:.2f}")
                                save_active_scalp(
                                    symbol=symbol,
                                    entry_price=buy_price,
                                    qty=shares,
                                    max_loss_usd=signal_obj.max_loss_usd,
                                    rsi=signal_obj.rsi,
                                    vwap_distance_pct=signal_obj.vwap_distance_pct,
                                    gap_pct=signal_obj.gap_pct
                                )
                                record_day_trade(symbol)
                                break
                            else:
                                res = await client.execute_equity_order(
                                    symbol=symbol,
                                    side="buy",
                                    quantity=shares,
                                    price=buy_price,
                                    ref_id=signal_id
                                )
                                if res.get("status") == "success":
                                    print(f"SUCCESS: Placed scalp buy order for {shares} shares of {symbol} at ${buy_price:.2f}")
                                    # Sizing / active map saved once fills appear in get_active_scalp_position
                                    save_pending_scalp_signal(symbol, {
                                        "signal_id": signal_id,
                                        "rsi": signal_obj.rsi,
                                        "vwap_distance_pct": signal_obj.vwap_distance_pct,
                                        "gap_pct": signal_obj.gap_pct,
                                        "ts": signal_obj.ts.isoformat()
                                    })
                                    break
                    except Exception as e:
                        print(f" -> Error checking {symbol}: {e}", file=sys.stderr)

                if test_mode:
                    print("\n[TEST MODE] Single scan completed. Exiting daemon.")
                    break
                await asyncio.sleep(10)

            except Exception as e:
                print(f"[Daemon Critical Error] Loop crashed: {e}. Restarting loop in 10s...", file=sys.stderr)
                if test_mode:
                    raise e
                await asyncio.sleep(10)


def main() -> None:
    parser = argparse.ArgumentParser(description="Autonomous Stock Morning Scalp Agent")
    parser.add_argument(
        "--tickers",
        type=str,
        default="TQQQ,SOXL",
        help="Watchlist tickers to monitor (default: TQQQ,SOXL)"
    )
    parser.add_argument(
        "--strategy",
        type=str,
        default="morning_scalp",
        choices=["morning_scalp", "bb_scalper", "synthetic_wheel"],
        help="Strategy to run (default: morning_scalp)"
    )
    parser.add_argument(
        "--profit-target",
        type=float,
        default=None,
        help="Take profit target percent. Omit to let the regime classifier set this per day."
    )
    parser.add_argument(
        "--stop-loss",
        type=float,
        default=None,
        help="Stop loss target percent. Omit to let the regime classifier set this per day."
    )
    parser.add_argument(
        "--entry-discount",
        type=float,
        default=None,
        help="Entry discount percent for wheel. Omit to let the regime classifier set this per day."
    )
    parser.add_argument(
        "--trend-filter",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Filter wheel entries by daily trend filter. Omit to let the regime classifier set this per day."
    )
    parser.add_argument(
        "--allocation-fraction",
        type=float,
        default=None,
        help="Max equity allocation fraction. Omit to let the regime classifier set this per day."
    )
    parser.add_argument(
        "--max-trades-per-day",
        type=int,
        default=10,
        help="Max completed trades per day (default: 10)"
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Bypass dry-run and place live orders with real money"
    )
    parser.add_argument(
        "--test-mode",
        action="store_true",
        help="Run one scan iteration and exit immediately"
    )
    parser.add_argument(
        "--ignore-time-restriction",
        action="store_true",
        help="Bypass golden hours limits"
    )
    parser.add_argument(
        "--max-alloc-per-ticker",
        type=float,
        default=500.0,
        help="Absolute limit allocated per position (default: $500.00)"
    )
    parser.add_argument(
        "--dynamic-universe",
        action="store_true",
        help="Build dynamic watchlist every morning using pre-market scanning"
    )
    parser.add_argument(
        "--watchlist",
        type=str,
        default=None,
        help="Name of Robinhood watchlist to dynamically query tickers from"
    )

    args = parser.parse_args()
    ticker_list = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]

    try:
        asyncio.run(run_stock_scalp_agent(
            tickers=ticker_list,
            strategy=args.strategy,
            profit_target=args.profit_target,
            stop_loss=args.stop_loss,
            entry_discount=args.entry_discount,
            trend_filter=args.trend_filter,
            allocation_fraction=args.allocation_fraction,
            max_trades_per_day=args.max_trades_per_day,
            live=args.live,
            test_mode=args.test_mode,
            ignore_time_restriction=args.ignore_time_restriction,
            max_alloc_per_ticker=args.max_alloc_per_ticker,
            dynamic_universe=args.dynamic_universe,
            watchlist_name=args.watchlist
        ))
    except KeyboardInterrupt:
        print("\nStock scalp daemon stopped by user.")
    except Exception as e:
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
