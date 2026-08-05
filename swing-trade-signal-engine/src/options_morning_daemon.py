#!/usr/bin/env python3
"""
Options Morning Trading Daemon (Autonomous options scalper/swing).
Runs every morning at 9:30 AM ET:
1. Safety Preflight checks (kill switch, daily drawdown, consecutive loss breaker, buy cap).
2. Trend classification (daily SMA-20/50, VIX, intraday RSI).
3. Option contract selection (Long Call if bullish, Long Put if bearish).
4. Real-time position tracking (TP/SL checks, time exit at 1 DTE).
5. Logging in state/options_journal.jsonl and state/options_ledger.jsonl.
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
import pandas as pd
import pytz
import yfinance as yf
import logging
logging.getLogger('yfinance').setLevel(logging.CRITICAL)

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
# Hardcoded rather than derived from __file__: deploy-skills.sh copies this exact
# file to ~/.claude/skills/options-morning-agent/scripts/ for the scheduled task
# to run, at a different directory depth in a completely separate tree — relative
# dirname-climbing math that's correct here breaks there. A previous version of
# this bug (in the already-deployed copy) made the accounting/gate imports below
# fail unconditionally.
REPO_DIR = "/Users/nate/Desktop/TradingAgent/tradingAgent"
sys.path.append(REPO_DIR)
sys.path.append(os.path.join(REPO_DIR, "src"))
sys.path.append(os.path.join(REPO_DIR, "swing-trade-signal-engine", "src"))

from accounting.database import insert_execution
from accounting.events import log_position_closed

from data.robinhood_mcp_client import RobinhoodMCPClient
from gate.engine import pre_trade_gate, _get_paths
from gate.rules_schema import TradeSignal, AccountState, OpenPosition
from gate.counterfactual import update_counterfactuals, reconcile_pending_on_startup
from gate.pdt_tracker import get_rolling_day_trade_count, record_day_trade
from gate.governor import get_realized_pnl_from_ledger, LIMITS
from zoneinfo import ZoneInfo
from universe_generator import generate_dynamic_watchlist, fetch_bulk_history, DYNAMIC_WATCHLIST_PATH

# Determine state directory (global Claude skill directory, fallback to local workspace)
STATE_DIR = os.path.join(os.path.expanduser("~"), ".claude", "skills", "options-morning-agent", "state")
if not os.path.exists(STATE_DIR):
    STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills", "options-morning-agent", "state")
os.makedirs(STATE_DIR, exist_ok=True)

# --- ARAAI MACHINE LEARNING INTEGRATION ---
sys.path.insert(0, "/Users/nate/Desktop/TradingAgent/AraAI")
try:
    from meridianalgo.unified_ml import UnifiedStockML
    from huggingface_hub import hf_hub_download
    ARAAI_AVAILABLE = True
except ImportError:
    ARAAI_AVAILABLE = False

ara_cached_magnitudes = {}
ara_cached_directions = {}
ara_ml = None

def load_ara_predictions(tickers: List[str]) -> None:
    global ara_cached_magnitudes, ara_cached_directions, ara_ml
    if not ARAAI_AVAILABLE:
        print("[AraAI Info] AraAI package not found or unavailable.")
        return
    if ara_ml is None:
        try:
            print("\n=== Initializing AraAI Predictor ===")
            model_path = hf_hub_download(repo_id="meridianal/ARA.AI", filename="models/Meridian.AI_Stocks.pt")
            ara_ml = UnifiedStockML(model_path=model_path)
            print("  AraAI model loaded successfully.")
        except Exception as e:
            print(f"  [AraAI Error] Failed to load checkpoint: {e}", file=sys.stderr)
            return
            
    print("\n=== Pre-loading AraAI Volatility Forecasts for Watchlist ===")
    for symbol in tickers:
        try:
            # predict_ultimate downloads yfinance data internally
            res = ara_ml.predict_ultimate(symbol, days=1)
            if res and "predictions" in res and res["predictions"]:
                pred_return = res["predictions"][0]["predicted_return"]
                expected_move_pct = abs(pred_return) * 100
                ara_cached_magnitudes[symbol] = expected_move_pct
                ara_cached_directions[symbol] = "bullish" if pred_return > 0 else "bearish"
                print(f"  [AraAI Load] {symbol}: Expected 1-day move = {expected_move_pct:.3f}% ({ara_cached_directions[symbol].upper()})")
        except Exception as e:
            print(f"  [AraAI Load Error] Failed to forecast {symbol}: {e}", file=sys.stderr)

CONTROL_PATH = os.path.join(STATE_DIR, "control.json")
NAV_PATH = os.path.join(STATE_DIR, "nav_baseline.json")
LEDGER_PATH = os.path.join(STATE_DIR, "ledger.jsonl")
BUYS_PATH = os.path.join(STATE_DIR, "buys_today.json")
JOURNAL_PATH = os.path.join(STATE_DIR, "journal.jsonl")
ACTIVE_POSITIONS_PATH = os.path.join(STATE_DIR, "active_positions.json")

# Paper-trading mode: orders are simulated, positions are tracked locally and
# priced off live quotes through the same exit ladder, and every artifact goes
# to *_paper files so real ledgers, PDT counts, and halt math stay untouched.
PAPER_MODE = False
CENTRAL_LEDGER_FILENAME = "ledger.jsonl"


PAPER_STARTING_NAV = 1000.0


def enable_paper_mode() -> None:
    global PAPER_MODE, CENTRAL_LEDGER_FILENAME
    global LEDGER_PATH, BUYS_PATH, JOURNAL_PATH, ACTIVE_POSITIONS_PATH, PENDING_SIGNALS_PATH, NAV_PATH
    PAPER_MODE = True
    CENTRAL_LEDGER_FILENAME = "ledger_paper.jsonl"
    LEDGER_PATH = os.path.join(STATE_DIR, "ledger_paper.jsonl")
    BUYS_PATH = os.path.join(STATE_DIR, "buys_today_paper.json")
    JOURNAL_PATH = os.path.join(STATE_DIR, "journal_paper.jsonl")
    ACTIVE_POSITIONS_PATH = os.path.join(STATE_DIR, "active_positions_paper.json")
    PENDING_SIGNALS_PATH = os.path.join(STATE_DIR, "pending_signals_paper.json")
    NAV_PATH = os.path.join(STATE_DIR, "nav_baseline_paper.json")


def enable_live_mode() -> None:
    global PAPER_MODE, CENTRAL_LEDGER_FILENAME
    global LEDGER_PATH, BUYS_PATH, JOURNAL_PATH, ACTIVE_POSITIONS_PATH, PENDING_SIGNALS_PATH, NAV_PATH
    PAPER_MODE = False
    CENTRAL_LEDGER_FILENAME = "ledger.jsonl"
    LEDGER_PATH = os.path.join(STATE_DIR, "ledger.jsonl")
    BUYS_PATH = os.path.join(STATE_DIR, "buys_today.json")
    JOURNAL_PATH = os.path.join(STATE_DIR, "journal.jsonl")
    ACTIVE_POSITIONS_PATH = os.path.join(STATE_DIR, "active_positions.json")
    PENDING_SIGNALS_PATH = os.path.join(STATE_DIR, "pending_signals.json")
    NAV_PATH = os.path.join(STATE_DIR, "nav_baseline.json")


def _central_paper_ledger_path() -> str:
    repo_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(repo_dir, "state", "ledger_paper.jsonl")


def get_paper_nav() -> float:
    """
    Simulated bankroll: a baseline equity figure (nav_baseline_paper.json,
    {date, baseline}) plus realized paper P&L dated after that baseline —
    same pattern as the live NAV baseline files elsewhere in this codebase.
    Previously this used a hardcoded PAPER_STARTING_NAV=1000.0 fictional seed
    plus ALL historical paper P&L regardless of date, which drifted to a
    number (~$669) disconnected from real account equity. nav_baseline_paper.json
    existed but was never actually read. Recalibrated 2026-07-23 to real
    account equity ($435.05) so paper sizing reflects real deployable capital.
    """
    baseline_data = load_json(NAV_PATH, {})
    baseline = baseline_data.get("baseline")
    baseline_date = baseline_data.get("date")
    if baseline is None or baseline_date is None:
        # No baseline written yet: fall back to the old fixed-seed behavior
        # rather than crashing.
        baseline, baseline_date = PAPER_STARTING_NAV, "1970-01-01"

    total = 0.0
    path = _central_paper_ledger_path()
    if os.path.exists(path):
        try:
            with open(path) as f:
                for line in f:
                    if not line.strip():
                        continue
                    entry = json.loads(line)
                    ts = entry.get("ts") or entry.get("timestamp") or ""
                    if ts.split("T")[0] > baseline_date:
                        total += float(entry.get("realized_pl") or 0.0)
        except Exception:
            pass
    return baseline + total


def get_paper_realized_pnl() -> Tuple[float, float]:
    """(today, this week) realized P&L from the paper ledger — keeps the governor
    and preflight judging paper trading by paper results, not the real account."""
    path = _central_paper_ledger_path()
    if not os.path.exists(path):
        return 0.0, 0.0
    ny_tz = ZoneInfo("America/New_York")
    now = datetime.datetime.now(ny_tz)
    today_date = now.date()
    start_of_week = (now - datetime.timedelta(days=now.weekday())).date()
    today_pnl = 0.0
    week_pnl = 0.0
    try:
        with open(path) as f:
            for line in f:
                if not line.strip():
                    continue
                trade = json.loads(line)
                ts = trade.get("ts")
                if not ts:
                    continue
                trade_date = datetime.datetime.fromisoformat(ts).astimezone(ny_tz).date()
                pl = float(trade.get("realized_pl") or 0.0)
                if trade_date == today_date:
                    today_pnl += pl
                if trade_date >= start_of_week:
                    week_pnl += pl
    except Exception:
        pass
    return today_pnl, week_pnl


def paper_positions_from_state() -> list:
    """Synthesizes broker-position dicts from the local paper position store so
    the monitoring loop can price and manage simulated positions identically."""
    return [
        {
            "option_id": oid,
            "chain_symbol": p["symbol"],
            "quantity": str(p["qty"]),
            "average_price": p["entry_price"] * 100.0,
        }
        for oid, p in load_active_positions().items()
    ]

# Cache to avoid calling get_option_instruments repeatedly for same UUID
INSTRUMENT_CACHE = {}

# Profit-run exit parameters (percent points of contract P&L):
# once P&L has touched +RATCHET_ARM_PCT, the stop ratchets to breakeven; after the
# half scale-out at TP, the runner trails TRAIL_PTS below its high-water mark.
RATCHET_ARM_PCT = 15.0
TRAIL_PTS = 15.0
# Hard hold cap once a position has earned the right to run (vs 30 min default)
RUNNER_TIME_CAP_MIN = 90.0


def get_market_time() -> Tuple[datetime.datetime, bool, bool, bool]:
    """
    Get current Eastern time, check if weekday, golden hour (9:30 AM - 10:30 AM ET),
    and regular trading hours (9:30 AM - 4:00 PM ET).
    """
    est = pytz.timezone("US/Eastern")
    now_est = datetime.datetime.now(est)
    is_weekday = now_est.weekday() < 5
    
    start_golden = now_est.replace(hour=9, minute=30, second=0, microsecond=0)
    end_golden = now_est.replace(hour=10, minute=30, second=0, microsecond=0)
    in_golden_hour = start_golden <= now_est <= end_golden
    
    start_regular = now_est.replace(hour=9, minute=30, second=0, microsecond=0)
    end_regular = now_est.replace(hour=16, minute=0, second=0, microsecond=0)
    in_regular_hours = start_regular <= now_est <= end_regular
    
    return now_est, is_weekday, in_golden_hour, in_regular_hours


def get_today_str() -> str:
    est = pytz.timezone("US/Eastern")
    return datetime.datetime.now(est).strftime("%Y-%m-%d")


def get_spy_macro_bias() -> str:
    """
    Fetch SPY 15-minute bars and determine macro trend bias.
    Returns 'bullish', 'bearish', or 'neutral'.
    Gate rule: only take CALLs in bullish, only PUTs in bearish, no trades in neutral.

    VWAP is anchored to today's session only (not a rolling multi-day window)
    so a strong green open correctly reads as BULLISH.
    """
    try:
        spy = yf.Ticker("SPY")
        df = spy.history(interval="15m", period="2d")
        if df is None or len(df) < 10:
            print("  [SPY Gate] Insufficient data — defaulting to NEUTRAL (no trades).")
            return "neutral"

        # --- TODAY-ONLY SESSION VWAP ---
        # Filter to today's date so yesterday's bars don't pollute the anchor.
        ny_tz = ZoneInfo("America/New_York")
        today_date = datetime.datetime.now(ny_tz).date()
        df_today = df[df.index.date == today_date].copy()

        # Fallback: if fewer than 2 bars so far (very early), use last 8 bars
        if len(df_today) < 2:
            df_today = df.tail(8).copy()

        df_today["typical"] = (df_today["High"] + df_today["Low"] + df_today["Close"]) / 3
        df_today["vwap"] = (
            (df_today["typical"] * df_today["Volume"]).cumsum()
            / df_today["Volume"].cumsum()
        )

        close = float(df_today["Close"].iloc[-1])
        vwap  = float(df_today["vwap"].iloc[-1])

        # 15-min RSI(14) — use full 2-day df for enough history, take last value
        delta = df["Close"].diff()
        gain  = delta.clip(lower=0).rolling(14).mean()
        loss  = (-delta.clip(upper=0)).rolling(14).mean()
        rs    = gain / loss.replace(0, 1e-9)
        rsi   = float((100 - 100 / (1 + rs)).iloc[-1])

        # Require price to be at least 0.08% away from session VWAP to qualify as trending
        vwap_dist = (close - vwap) / vwap
        above_vwap = close > vwap
        bias = "neutral"
        
        # Bullish: price above VWAP by at least 0.08% and RSI >= 55 (momentum)
        if above_vwap and vwap_dist >= 0.0008 and rsi >= 55:
            bias = "bullish"
        # Bearish: price below VWAP by at least 0.08% and RSI <= 45 (downside momentum)
        elif not above_vwap and vwap_dist <= -0.0008 and rsi <= 45:
            bias = "bearish"

        direction = "above" if above_vwap else "below"
        print(f"  [SPY Gate] Price=${close:.2f} | Session VWAP=${vwap:.2f} ({direction}) | RSI(15m)={rsi:.1f} → Macro: {bias.upper()}")
        return bias
    except Exception as e:
        print(f"  [SPY Gate] Error fetching SPY data: {e} — defaulting to NEUTRAL.")
        return "neutral"


def load_json(path: str, default: dict) -> dict:
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path: str, data: dict) -> None:
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


def log_journal(entry: dict) -> None:
    entry["timestamp"] = datetime.datetime.now().isoformat()
    try:
        with open(JOURNAL_PATH, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception as e:
        print(f"[Journal Error] Failed to write journal: {e}", file=sys.stderr)


# --- SAFETY ACTIVE POSITIONS STATE HELPERS ---

def load_active_positions() -> dict:
    if os.path.exists(ACTIVE_POSITIONS_PATH):
        try:
            with open(ACTIVE_POSITIONS_PATH, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_active_position(option_id: str, symbol: str, entry_price: float, qty: int, max_loss_usd: float, rsi: Optional[float], vwap_distance_pct: Optional[float], gap_pct: Optional[float], tp_order_id: Optional[str] = None, signal_id: Optional[str] = None, spread_pct: Optional[float] = None, initial_qty: Optional[int] = None, position_type: str = "long"):
    data = load_active_positions()
    ny_tz = ZoneInfo("America/New_York")
    data[option_id] = {
        "option_id": option_id,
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
        "signal_id": signal_id,
        "spread_pct": spread_pct,
        "initial_qty": initial_qty if initial_qty is not None else qty,
        "position_type": position_type
    }
    try:
        with open(ACTIVE_POSITIONS_PATH, "w") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"Error saving active positions tracker state: {e}", file=sys.stderr)


def update_active_position_excursion(option_id: str, current_pnl_pct: float):
    data = load_active_positions()
    if option_id in data:
        pnl_pct_val = current_pnl_pct * 100.0
        if pnl_pct_val < data[option_id]["mae_pct"]:
            data[option_id]["mae_pct"] = round(pnl_pct_val, 2)
        if pnl_pct_val > data[option_id]["mfe_pct"]:
            data[option_id]["mfe_pct"] = round(pnl_pct_val, 2)
        try:
            with open(ACTIVE_POSITIONS_PATH, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass


def remove_active_position(option_id: str) -> Optional[dict]:
    data = load_active_positions()
    pos_data = data.pop(option_id, None)
    if pos_data:
        try:
            with open(ACTIVE_POSITIONS_PATH, "w") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass
    return pos_data


# Signal metadata written at order placement, consumed when the fill shows up in
# broker positions and gets registered by the auto-heal sync. Without this handoff
# the ledger loses signal_id/spread/rsi context (positions are only registered
# after the fill appears, which happens on a later loop iteration).
PENDING_SIGNALS_PATH = os.path.join(STATE_DIR, "pending_signals.json")


def save_pending_signal(option_id: str, meta: dict) -> None:
    data = load_json(PENDING_SIGNALS_PATH, {})
    # Prune stale entries (orders that never filled) older than 1 day
    cutoff = datetime.datetime.now(ZoneInfo("America/New_York")) - datetime.timedelta(days=1)
    for opt_id in list(data.keys()):
        try:
            if datetime.datetime.fromisoformat(data[opt_id].get("ts", "")) < cutoff:
                del data[opt_id]
        except Exception:
            del data[opt_id]
    data[option_id] = meta
    try:
        save_json(PENDING_SIGNALS_PATH, data)
    except Exception as e:
        print(f"Error saving pending signal metadata: {e}", file=sys.stderr)


def pop_pending_signal(option_id: str) -> dict:
    data = load_json(PENDING_SIGNALS_PATH, {})
    meta = data.pop(option_id, None)
    if meta is not None:
        try:
            save_json(PENDING_SIGNALS_PATH, data)
        except Exception:
            pass
    return meta or {}


def diagnose_lesson(realized_pl: float, realized_pct: float, info: dict) -> str:
    """Classify completed trade into a lesson category based on lessons_spec.md rules."""
    if realized_pl >= 0:
        return "none"
        
    spread_pct = info.get("spread_pct") or 0.0
    if spread_pct >= 0.08:
        return "slippage"
        
    ts_str = info.get("ts_entry")
    if ts_str:
        try:
            ts_dt = datetime.datetime.fromisoformat(ts_str).astimezone(ZoneInfo("America/New_York"))
            entry_time = ts_dt.time()
            if datetime.time(11, 30) <= entry_time <= datetime.time(14, 0):
                return "midday_lull"
        except Exception:
            pass
            
    rsi = info.get("rsi")
    opt_type = info.get("type", "call")
    if rsi is not None:
        if opt_type == "call" and rsi >= 70.0:
            return "overbought_entry"
        elif opt_type == "put" and rsi <= 35.0:
            return "oversold_entry"
            
    symbol = info.get("symbol", "")
    if symbol in ["KO", "PG"]:
        return "low_volatility_staple"
        
    return "other"


# --- SAFETY CORE LOGIC ---

def get_control() -> dict:
    default = {"halted": False, "halt_reason": "", "live": False, "rules_degraded": False}
    return load_json(CONTROL_PATH, default)


def trigger_quote_integrity_halt(reason: str):
    print(f"!!! QUOTE INTEGRITY HALT TRIGGERED !!! Reason: {reason}")
    try:
        control = get_control()
        control["halted"] = True
        control["halt_reason"] = f"Quote integrity halt: {reason}"
        save_json(CONTROL_PATH, control)
    except Exception as ex:
        print(f"Error updating control.json for quote integrity halt: {ex}")


def check_consecutive_losses() -> bool:
    """
    Parses ledger.jsonl and checks if 2 of the last 3 closed option trades are losses.
    """
    # The ledger filename is options-morning specific in paper vs live mode
    ledger_file = "ledger_paper.jsonl" if PAPER_MODE else "ledger.jsonl"
    ledger_path = os.path.join(STATE_DIR, ledger_file)
    if not os.path.exists(ledger_path):
        return False
        
    option_trades = []
    try:
        with open(ledger_path, "r") as f:
            for line in f:
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    entry = json.loads(line_str)
                    if entry.get("daemon") == "options_morning":
                        option_trades.append(entry)
                except Exception:
                    pass
    except Exception as e:
        print(f"Error parsing ledger for consecutive losses: {e}", file=sys.stderr)
        return False
        
    # Take the last 3 closed option trades
    last_3 = option_trades[-3:]
    if len(last_3) < 2:
        return False
        
    losses = sum(1 for t in last_3 if float(t.get("realized_pl") or 0) < 0)
    # If 2 or more of the last 3 are losses, streak is tripped
    return losses >= 2


def check_preflight_safety(nav: float, max_trades: int, disable_drawdown_limit: bool = False, buying_power: float = None) -> dict:
    control = get_control()
    today_str = get_today_str()
    buys = get_buys_today(today_str)
    realized_today, _ = get_paper_realized_pnl() if PAPER_MODE else get_realized_pnl_from_ledger()
    
    streak_tripped = check_consecutive_losses()
    
    strat_halted = control.get("strategies", {}).get("options_morning", {}).get("halted", False)
    strat_live = control.get("strategies", {}).get("options_morning", {}).get("live", False)

    verdict = {
        "new_buys_allowed": True,
        "live": control.get("live", False) or strat_live,
        "durable_kill_switch_tripped": control.get("halted", False) or strat_halted,
        "kill_switch_reason": control.get("halt_reason", ""),
        "daily_loss_limit_tripped": False,
        "buy_cap_reached": False,
        "buys_today": buys.get("count", 0),
        "drawdown_pct": 0.0,
        "streak_tripped": streak_tripped
    }
    
    # 1. Kill Switch & Consecutive Loss Check
    if verdict["durable_kill_switch_tripped"]:
        verdict["new_buys_allowed"] = False
        if strat_halted and not control.get("halted", False):
            verdict["kill_switch_reason"] = "Halted from dashboard status controls"
    elif streak_tripped and not control.get("losses_acknowledged", True):
        verdict["new_buys_allowed"] = False
        verdict["kill_switch_reason"] = "Consecutive loss breaker active (losses unacknowledged)"
        
    # 2. Daily Loss Limit (Halt on realized drawdown from baseline)
    nav_data = load_json(NAV_PATH, {})
    if nav_data.get("date") == today_str and nav_data.get("baseline"):
        baseline = nav_data["baseline"]
        drawdown = ((realized_today) / baseline) * 100
        verdict["drawdown_pct"] = round(drawdown, 2)
        if drawdown <= -3.0: # 3% daily drawdown halt
            verdict["daily_loss_limit_tripped"] = True
            if not disable_drawdown_limit:
                verdict["new_buys_allowed"] = False
    else:
        # Only write baseline when nav is real equity, not just buying power fallback
        nav_is_reliable = buying_power is None or nav > buying_power
        if nav_is_reliable:
            save_json(NAV_PATH, {"date": today_str, "baseline": nav})
        
    # 3. Daily Buy Cap
    if buys.get("count", 0) >= max_trades:
        verdict["buy_cap_reached"] = True
        verdict["new_buys_allowed"] = False
        
    return verdict


def get_buys_today(today_str: str) -> dict:
    default = {"date": today_str, "count": 0, "symbols": []}
    current = load_json(BUYS_PATH, default)
    if current.get("date") != today_str:
        current = {"date": today_str, "count": 0, "symbols": []}
    return current


def record_buy(symbol: str) -> None:
    today_str = get_today_str()
    buys = get_buys_today(today_str)
    buys["count"] += 1
    buys["symbols"].append(symbol.upper())
    save_json(BUYS_PATH, buys)


# --- TECHNICAL ANALYSIS LAYER ---

def calculate_rsi(prices: pd.Series, period: int = 14) -> Optional[float]:
    if len(prices) < period + 1:
        return None
    delta = prices.diff()
    gain = (delta.where(delta > 0, 0)).rolling(window=period).mean()
    loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
    rs = gain / loss
    rsi = 100 - (100 / (1 + rs))
    return float(rsi.iloc[-1])


def analyze_trend(ticker: str, df_daily: Optional[pd.DataFrame] = None, df_5m: Optional[pd.DataFrame] = None) -> dict:
    """Analyze the ticker's daily trend and intraday momentum to determine trading bias."""
    try:
        # Load or fallback to download
        if df_daily is None or df_daily.empty:
            stock = yf.Ticker(ticker)
            df_daily = stock.history(period="6mo", actions=False)
            
        if len(df_daily) < 50:
            return {"bias": "neutral", "reason": "Insufficient daily stock history."}
            
        latest_close = df_daily["Close"].iloc[-1]
        sma_20 = df_daily["Close"].rolling(window=20).mean().iloc[-1]
        sma_50 = df_daily["Close"].rolling(window=50).mean().iloc[-1]
        
        if df_5m is None or df_5m.empty:
            if 'stock' not in locals():
                stock = yf.Ticker(ticker)
            df_5m = stock.history(period="3d", interval="5m", actions=False)
            
        rsi_5m = calculate_rsi(df_5m["Close"], 14)
        
        is_above_sma20 = latest_close > sma_20
        is_above_sma50 = latest_close > sma_50
        
        bias = "neutral"
        rsi_str = f"{rsi_5m:.1f}" if rsi_5m is not None else "N/A"
        reason = f"Price ${latest_close:.2f} is neutral. SMA20=${sma_20:.2f}, SMA50=${sma_50:.2f}. RSI_5m={rsi_str}"
        
        # Intraday momentum-based Call/Put bias
        if rsi_5m is not None:
            if 40.0 <= rsi_5m <= 75.0:
                bias = "bullish"
                reason = f"Bullish Intraday: RSI_5m={rsi_str} (between 40 and 75)."
            elif 25.0 <= rsi_5m <= 60.0:
                bias = "bearish"
                reason = f"Bearish Intraday: RSI_5m={rsi_str} (between 25 and 60)."
        else:
            bias = "neutral"
            reason = "RSI_5m is unavailable."
            
        # Calculate VWAP distance
        ny_tz = ZoneInfo("America/New_York")
        now = datetime.datetime.now(ny_tz)
        today_date = now.date()
        
        df_today = df_5m[df_5m.index.date == today_date]
        if len(df_today) > 0 and df_today["Volume"].sum() > 0:
            avg_price = (df_today["High"] + df_today["Low"] + df_today["Close"]) / 3.0
            vwap = (df_today["Volume"] * avg_price).sum() / df_today["Volume"].sum()
            vwap_dist = (latest_close - vwap) / vwap
        else:
            if len(df_5m) > 0 and df_5m["Volume"].sum() > 0:
                avg_price = (df_5m["High"] + df_5m["Low"] + df_5m["Close"]) / 3.0
                vwap = (df_5m["Volume"] * avg_price).sum() / df_5m["Volume"].sum()
                vwap_dist = (latest_close - vwap) / vwap
            else:
                vwap_dist = 0.0

        # Calculate gap_pct
        if len(df_daily) >= 2:
            prev_close = df_daily["Close"].iloc[-2]
            today_open = df_daily["Open"].iloc[-1]
            gap_pct = (today_open - prev_close) / prev_close
        else:
            gap_pct = 0.0

        # Opening range: first 3 bars of 5-min data = 9:30–9:45 AM (15-min OR).
        # We require >=4 bars so the 15-min window is fully closed before trusting it.
        or_high = None
        or_low = None
        orb_break = None
        if len(df_today) >= 4:
            or_high = float(df_today["High"].iloc[:3].max())   # high of first 3 bars
            or_low  = float(df_today["Low"].iloc[:3].min())    # low of first 3 bars
            if latest_close > or_high:
                orb_break = "up"
            elif latest_close < or_low:
                orb_break = "down"

        return {
            "bias": bias,
            "reason": reason,
            "close": latest_close,
            "rsi": rsi_5m,
            "vwap_distance_pct": vwap_dist,
            "gap_pct": gap_pct,
            "or_high": or_high,
            "or_low": or_low,
            "orb_break": orb_break,
            "is_above_sma20": is_above_sma20,
            "is_above_sma50": is_above_sma50
        }
    except Exception as e:
        print(f"[Trend Error] Failed to analyze trend for {ticker}: {e}", file=sys.stderr)
        return {"bias": "neutral", "reason": f"Error: {e}"}


def calculate_conviction_score(
    trend: dict,
    ara_magnitude: Optional[float],
    has_orb_break: bool,
    near_break: bool
) -> float:
    """
    Composite 0-100 conviction score for a candidate that has already cleared
    every pass/fail gate (trend bias, AraAI direction agreement, ORB
    proximity). Used only to rank multiple qualifying tickers in the same
    scan cycle against each other — it does not affect position sizing,
    which stays governed by gate/governor.py's fixed per-trade risk cap.

    Weighted toward AraAI's expected-move magnitude, since it's been the more
    reliable signal in practice. Components:
      - AraAI expected move magnitude (0-50 pts): bigger predicted move = more
        conviction. Uncapped input clipped at 2.0% to avoid one outlier
        dominating the score.
      - Daily trend structure (0-25 pts): price above both SMA20 and SMA50
        confirms the intraday bias with the daily trend; above only one is
        weaker; below both contradicts a "bullish" intraday reading entirely.
      - RSI centeredness (0-15 pts): how close the 5m RSI sits to the middle
        of its own bias band, rather than near the edge where the next tick
        could flip the bias.
      - ORB break cleanliness (0-10 pts): a confirmed break scores higher
        than a "near break" (approaching but not through the level yet).
    """
    score = 0.0

    # AraAI magnitude — heaviest weight.
    if ara_magnitude is not None:
        score += min(ara_magnitude, 2.0) / 2.0 * 50.0

    # Daily trend structure (SMA20/50 alignment with the intraday bias).
    is_bullish = trend["bias"] == "bullish"
    above_20, above_50 = trend.get("is_above_sma20"), trend.get("is_above_sma50")
    aligned = (is_bullish and above_20 and above_50) or (not is_bullish and not above_20 and not above_50)
    partially_aligned = (above_20 or above_50) if is_bullish else (not above_20 or not above_50)
    if aligned:
        score += 25.0
    elif partially_aligned:
        score += 12.5

    # RSI centeredness within its bias band.
    rsi = trend.get("rsi")
    if rsi is not None:
        band_center = 57.5 if is_bullish else 42.5  # midpoint of the 40-75 / 25-60 bands
        band_half_width = 17.5
        distance = abs(rsi - band_center)
        score += max(0.0, 1.0 - distance / band_half_width) * 15.0

    # ORB break cleanliness.
    if has_orb_break:
        score += 10.0
    elif near_break:
        score += 5.0

    return round(score, 1)


FORCED_CALL_SYMBOLS_PATH = os.path.join(
    os.path.expanduser("~"), ".claude", "skills", "options-morning-agent", "state", "forced_call_symbols.json"
)


def get_forced_call_symbols() -> set:
    """
    Manual directional override, requested explicitly by the account owner
    2026-07-23 for MU and SNDK against AraAI's own bearish forecast on both.
    Bypasses the trend/AraAI-direction/ORB confirmation gates for symbols
    listed in this file — but NOT the governor's per-trade risk cap or
    pre_trade_gate, which still apply at full strength. Edit or empty this
    file to remove a symbol from the override.
    """
    data = load_json(FORCED_CALL_SYMBOLS_PATH, {"symbols": []})
    return set(data.get("symbols", []))


FORCED_PUT_SYMBOLS_PATH = os.path.join(
    os.path.expanduser("~"), ".claude", "skills", "options-morning-agent", "state", "forced_put_symbols.json"
)


def get_forced_put_symbols() -> set:
    data = load_json(FORCED_PUT_SYMBOLS_PATH, {"symbols": []})
    return set(data.get("symbols", []))


def check_earnings_event(symbol: str) -> bool:
    """Returns True if earnings is scheduled within 5 trading days."""
    try:
        stock = yf.Ticker(symbol)
        calendar = stock.calendar
        if calendar is not None and not calendar.empty:
            earnings_dates = calendar.index.tolist()
            if earnings_dates:
                next_date = earnings_dates[0]
                if isinstance(next_date, datetime.datetime):
                    next_date = next_date.date()
                today = datetime.datetime.now().date()
                days_diff = (next_date - today).days
                if 0 <= days_diff <= 7:
                    return True
    except Exception:
        pass
    return False


# --- OPTIONS FINDING LAYER ---

async def get_instrument_details(client: RobinhoodMCPClient, option_id: str) -> dict:
    """Fetch option contract specifications, caching results locally to save calls."""
    if option_id in INSTRUMENT_CACHE:
        return INSTRUMENT_CACHE[option_id]
        
    try:
        res = await client.session.call_tool("get_option_instruments", {"ids": option_id})
        data = json.loads(res.content[0].text)
        instruments = data.get("data", {}).get("instruments", [])
        if instruments:
            INSTRUMENT_CACHE[option_id] = instruments[0]
            return instruments[0]
    except Exception as e:
        print(f"[Option Cache Error] Failed to fetch instrument details for option {option_id}: {e}", file=sys.stderr)
    return {}


async def find_best_option_contract(
    client: RobinhoodMCPClient,
    symbol: str,
    is_call: bool,
    min_dte: int,
    max_dte: int,
    stock_price: float,
    min_premium: float,
    max_premium: float
) -> Optional[dict]:
    """Find the optimal option contract matching the strike selection rules."""
    # 1. Fetch Option Chains
    chains_data = await client.get_option_chains(symbol)
    chains = chains_data.get("data", {}).get("chains", [])
    if not chains:
        print(f"[Screener Warning] No option chains found for {symbol}.")
        return None
        
    chain = chains[0]
    expirations = chain["expiration_dates"]
    
    # 2. Filter Expirations by DTE
    today = datetime.datetime.now().date()
    eligible_expirations = []
    for exp_str in expirations:
        try:
            exp_date = datetime.datetime.strptime(exp_str, "%Y-%m-%d").date()
            dte = (exp_date - today).days
            if min_dte <= dte <= max_dte:
                eligible_expirations.append((exp_str, dte))
        except Exception:
            continue
            
    if not eligible_expirations:
        print(f"[Screener Warning] No expirations found in DTE window {min_dte}-{max_dte} for {symbol}.")
        return None
        
    eligible_expirations.sort(key=lambda x: x[1])
    target_exp_str, target_dte = eligible_expirations[0]
    print(f"Selected Expiration: {target_exp_str} ({target_dte} DTE)")
    
    # 3. Fetch all active option contracts for this expiration
    instruments = await client.get_option_instruments(
        symbol=symbol,
        expiration_date=target_exp_str,
        option_type="call" if is_call else "put"
    )
    if not instruments:
        print(f"[Screener Warning] No {symbol} contracts found for expiration {target_exp_str}.")
        return None
        
    valid_contracts = []
    for inst in instruments:
        try:
            strike = float(inst["strike_price"])
            valid_contracts.append((inst, strike))
        except ValueError:
            continue
            
    if not valid_contracts:
        return None
        
    valid_contracts.sort(key=lambda x: x[1])
    
    # 4. Filter Candidate Strikes (closest OTM to furthest OTM)
    if is_call:
        otm_contracts = [c for c in valid_contracts if c[1] >= stock_price]
        candidates = otm_contracts[:8] # check closest 8 Call strikes
    else:
        otm_contracts = [c for c in valid_contracts if c[1] <= stock_price]
        candidates = list(reversed(otm_contracts[-8:])) # check closest 8 Put strikes

    # If no OTM, fallback to closest available ITM/last contract
    if not candidates:
        if valid_contracts:
            candidates = [valid_contracts[-1] if is_call else valid_contracts[0]]
        else:
            return None

    # 5. Fetch option quotes for candidates to find one within premium/spread bounds
    for inst, strike in candidates:
        opt_id = inst["id"]
        quotes = await client.get_option_quotes([opt_id])
        if not quotes or not quotes[0].get("quote"):
            continue
            
        quote_details = quotes[0]["quote"]
        ask = float(quote_details.get("ask_price") or 0.0)
        bid = float(quote_details.get("bid_price") or 0.0)
        mark = float(quote_details.get("mark_price") or quote_details.get("adjusted_mark_price") or 0.0)
        
        if mark <= 0.0:
            continue
            
        if not (min_premium <= mark <= max_premium):
            continue
            
        spread = ask - bid
        spread_pct = (spread / mark) * 100 if mark > 0 else 0.0
        if spread_pct > 40.0:
            continue
            
        # Found a valid option contract within premium bounds!
        return {
            "option_id": opt_id,
            "symbol": inst["chain_symbol"],
            "strike": strike,
            "expiration": target_exp_str,
            "dte": target_dte,
            "type": "call" if is_call else "put",
            "bid": bid,
            "ask": ask,
            "mark": mark,
            "spread_pct": spread_pct,
            "delta": float(quote_details.get("delta") or 0.0)
        }
        
    print(f"[Screener Warning] No contract for {symbol} found matching premium bounds {min_premium}-{max_premium}.")
    return None


async def execute_live_exit(client, opt_id: str, pos_info: dict, exit_price: float, reason: str, dry_run: bool, closing_pending: dict = None) -> bool:
    """Executes programmatic option sell, cancels TP limit resting orders, and updates ledgers."""
    qty = pos_info["qty"]
    symbol = pos_info["symbol"]
    position_type = pos_info.get("position_type", "long")

    print(f"  [EXIT TRIGGERED] {reason} for {symbol} options ({position_type.upper()}).")
    
    exit_side = "buy" if position_type == "short" else "sell"
    
    if dry_run:
        print(f"  [DRY RUN] Would place {exit_side} order to close {qty} option contracts at ${exit_price:.2f}.")
        log_exit_records(pos_info, opt_id, qty, exit_price, reason)
        remove_active_position(opt_id)
        return True
    else:
        # 1. Cancel resting TP order if we have a tp_order_id
        tp_order_id = pos_info.get("tp_order_id")
        if tp_order_id:
            print(f"  Cancelling resting TP order: {tp_order_id}...")
            await client.cancel_option_order(tp_order_id)
            await asyncio.sleep(2) # propagation buffer
            
        # 2. Place marketable stop sell/buy order
        res = await client.execute_option_order(
            option_id=opt_id,
            side=exit_side,
            quantity=qty,
            price=exit_price,
            position_effect="close",
            time_in_force="gtc"
        )
        if res.get("status") != "success":
            print(f"  [EXIT FAILED] Could not place exit order: {res.get('error')}")
            return False
        print(f"  [EXIT SUCCESS] Placed exit {exit_side} order for {qty} option contracts at ${exit_price:.2f}")
        
        if closing_pending is not None:
            closing_pending[opt_id] = time.time()
            print(f"  [EXIT PENDING] Marked option {opt_id} as closing pending.")
            return True
            
        log_exit_records(pos_info, opt_id, qty, exit_price, reason)
        remove_active_position(opt_id)
        return True


def log_exit_records(pos_info: dict, opt_id: str, qty: int, exit_price: float, reason: str) -> None:
    """
    Writes central ledger, local ledger, exit journal, and day-trade records for a
    full or partial close of `qty` contracts. Does not touch broker orders or the
    active-positions file — callers handle those.
    """
    symbol = pos_info["symbol"]
    entry_price = pos_info["entry_price"]
    position_type = pos_info.get("position_type", "long")

    if position_type == "short":
        realized_pl = (entry_price - exit_price) * qty * 100.0
        realized_pct = ((entry_price - exit_price) / entry_price) * 100.0
    else:
        realized_pl = (exit_price - entry_price) * qty * 100.0
        realized_pct = ((exit_price - entry_price) / entry_price) * 100.0

    time_in_trade = (datetime.datetime.now(ZoneInfo("America/New_York")) - datetime.datetime.fromisoformat(pos_info["ts_entry"])).total_seconds()
    r_mult = realized_pl / pos_info["max_loss_usd"] if pos_info["max_loss_usd"] > 0 else 0.0

    # Lesson category diagnosis
    lesson = diagnose_lesson(realized_pl, realized_pct, pos_info)

    # Gate version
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
        "daemon": "options_morning",
        "mode": "paper" if PAPER_MODE else "live",
        "signal_id": pos_info.get("signal_id"),
        "symbol": symbol,
        "qty": qty,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "realized_pl": realized_pl,
        "realized_pct": realized_pct,
        "setup": reason,
        "risk_at_entry_usd": pos_info["max_loss_usd"],
        "r_multiple": round(r_mult, 2),
        "spread_at_entry_pct": pos_info.get("spread_pct") or 0.0,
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
    central_ledger = os.path.join(repo_dir, "state", CENTRAL_LEDGER_FILENAME)
    try:
        with open(central_ledger, "a") as f:
            f.write(json.dumps(trade_record) + "\n")
    except Exception as e:
        print(f"Error appending to central ledger: {e}")

    # Check for consecutive loss breaker trip
    if realized_pl < 0:
        if check_consecutive_losses():
            print(f"!!! CONSECUTIVE LOSS BREAKER TRIPPED !!! Realized PL: ${realized_pl:.2f}. Halting trading agent.")
            try:
                control = get_control()
                control["halted"] = True
                control["halt_reason"] = "Consecutive loss breaker tripped (2 of last 3 options trades were losses)"
                control["losses_acknowledged"] = False
                save_json(CONTROL_PATH, control)
            except Exception as ex:
                print(f"Error updating control.json for loss breaker: {ex}")

    # Write to local ledger
    try:
        with open(LEDGER_PATH, "a") as f:
            f.write(json.dumps({
                "symbol": symbol,
                "realized_pl": realized_pl,
                "realized_pct": realized_pct,
                "entry_price": entry_price,
                "exit_price": exit_price,
                "contracts": qty,
                "setup": reason,
                "timestamp": datetime.datetime.now().isoformat()
            }) + "\n")
    except Exception:
        pass

    # Exit journal entry (paired with options_buy by the dashboard trades table)
    log_journal({
        "action": "options_exit",
        "symbol": symbol,
        "option_id": opt_id,
        "qty": qty,
        "entry": entry_price,
        "exit": exit_price,
        "pnl_usd": realized_pl,
        "pnl_pct": realized_pct,
        "reason": reason
    })

    # Day trade check (real PDT ledger only — paper round trips don't count)
    if not PAPER_MODE:
        entry_date = datetime.datetime.fromisoformat(pos_info["ts_entry"]).astimezone(ZoneInfo("America/New_York")).date()
        if entry_date == datetime.datetime.now(ZoneInfo("America/New_York")).date():
            record_day_trade(symbol)


# --- THE MAIN STRATEGY ORCHESTRATOR ---

async def run_options_trading_agent(
    tickers: List[str],
    allocation_fraction: float,
    max_allocation: float,
    min_dte: int,
    max_dte: int,
    tp_percent: float,
    sl_percent: float,
    max_trades: int,
    dry_run: bool,
    test_mode: bool,
    ignore_time_restriction: bool,
    min_premium: float,
    max_premium: float,
    disable_drawdown_limit: bool,
    max_active_positions: int,
    dynamic_universe: bool = False,
    watchlist_name: Optional[str] = None,
    disable_spy_gate: bool = False
) -> None:
    print("=" * 80)
    print("STARTING AUTONOMOUS MORNING OPTIONS TRADING AGENT")
    print(f"Watchlist: {tickers}")
    print(f"Max Allocation Per Position: ${max_allocation:.2f}")
    print(f"Target Expirations: {min_dte}-{max_dte} DTE")
    print(f"Exits: Take-Profit = +{tp_percent*100:.1f}%, Stop-Loss = -{sl_percent*100:.1f}%")
    print(f"Modes: Dry Run = {dry_run} | Test Mode = {test_mode}")
    print("=" * 80)
    
    current_trade_date = None
    closing_pending = {}
    
    async with RobinhoodMCPClient() as client:
        if not client.account_number:
            print("[Critical Error] No client account selection available. Exiting...")
            return
            
        # Reconcile pending counterfactuals on startup
        print("Reconciling pending counterfactuals on startup...")
        await reconcile_pending_on_startup(client)
        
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
        # Dynamic watchlist is only resolved if watchlist_name or dynamic_universe is set.
        # Otherwise, the tickers list passed via --tickers command line argument is used.

        while True:
            try:
                now, is_weekday, is_golden_hour, is_regular_hours = get_market_time()
                today_str = get_today_str()
                
                # Resolve live/paper mode dynamically from control.json
                try:
                    control = get_control()
                    strat_live = control.get("strategies", {}).get("options_morning", {}).get("live", False)
                    if strat_live:
                        enable_live_mode()
                        dry_run = False
                    else:
                        enable_paper_mode()
                        dry_run = True
                except Exception as e:
                    print(f"Error dynamically resolving live mode: {e}")

                if test_mode:
                    is_weekday = True
                    is_golden_hour = True
                    is_regular_hours = True
                    
                if ignore_time_restriction:
                    if is_weekday and is_regular_hours:
                        is_golden_hour = True
                        
                if today_str != current_trade_date:
                    current_trade_date = today_str
                    print(f"\n[{now.strftime('%H:%M:%S')}] Started new trading session for {today_str}.")
                    if watchlist_name:
                        wl_tickers = await client.get_watchlist_tickers(watchlist_name)
                        if wl_tickers:
                            tickers = wl_tickers
                            print(f"Dynamic watchlist updated: {tickers}")
                    elif dynamic_universe:
                        print("Regenerating dynamic universe watchlist...")
                        tickers = await generate_dynamic_watchlist(client)
                    
                    # Refresh AraAI predictions for the new session
                    load_ara_predictions(tickers)
                    
                # Periodic updates of active counterfactual rules simulations
                await update_counterfactuals(client)

                # 1. Fetch Positions & Check Exits
                positions = []
                if is_regular_hours:
                    print(f"\n[{now.strftime('%H:%M:%S')}] Checking open options positions...")
                    positions = paper_positions_from_state() if dry_run else await client.get_option_positions(nonzero=True)
                    active_map = load_active_positions()
                    current_option_ids = set()
                    if positions:
                        opt_ids = [p["option_id"] for p in positions]
                        quotes_list = await client.get_option_quotes(opt_ids)
                        
                        quotes_by_id = {}
                        for q in quotes_list:
                            q_quote = q.get("quote")
                            if q_quote:
                                quotes_by_id[q_quote["instrument_id"]] = q_quote
                                
                        current_option_ids = {pos["option_id"] for pos in positions}
                        
                        for pos in positions:
                            opt_id = pos["option_id"]
                            symbol = pos.get("chain_symbol")
                            qty = int(float(pos.get("quantity", "0")))
                            entry_price = float(pos.get("average_price") or 0.0) / 100.0
                            if entry_price > 100.0:
                                entry_price = entry_price / 100.0
                            elif entry_price <= 0.0:
                                continue
                                
                            quote = quotes_by_id.get(opt_id)
                            if not quote:
                                continue
                                
                            mark = float(quote.get("mark_price") or quote.get("adjusted_mark_price") or 0.0)
                            bid = float(quote.get("bid_price") or 0.0)
                            ask = float(quote.get("ask_price") or 0.0)
                            
                            # Quote integrity checks
                            if bid is None or bid <= 0:
                                pos_info = active_map.get(opt_id, {
                                    "symbol": symbol,
                                    "qty": qty,
                                    "entry_price": entry_price,
                                    "ts_entry": datetime.datetime.now(ZoneInfo("America/New_York")).isoformat()
                                })
                                trigger_quote_integrity_halt(f"Invalid or missing bid price ({bid}) for active option {opt_id}")
                                # Emergency exit at a conservative fallback (e.g. entry_price * 0.5 or 0.01)
                                emergency_exit_price = max(0.01, mark * 0.8)
                                await execute_live_exit(client, opt_id, pos_info, emergency_exit_price, "Quote integrity emergency recovery exit", dry_run, closing_pending)
                                continue

                            if mark <= 0:
                                continue
                                
                            # Find out position type from db or live position
                            pos_type = active_map.get(opt_id, {}).get("position_type") or pos.get("type", "long")
                            
                            if pos_type == "short":
                                pnl_pct = (entry_price - mark) / entry_price
                                pnl_val = (entry_price - mark) * 100.0 * qty
                            else:
                                pnl_pct = (mark - entry_price) / entry_price
                                pnl_val = (mark - entry_price) * 100.0 * qty
                            
                            # Update Excursion MAE/MFE logs
                            update_active_position_excursion(opt_id, pnl_pct)
                            
                            # Setup TP resting order if missing.
                            # For multi-contract positions the resting TP covers only HALF the
                            # size (broker-guaranteed scale-out at +tp%); the remaining runner is
                            # managed programmatically with a trailing stop.
                            if opt_id not in active_map:
                                if pos_type == "short":
                                    sim_tp = round(entry_price * (1.0 - tp_percent), 2)
                                    tp_side = "buy"
                                else:
                                    sim_tp = round(entry_price * (1.0 + tp_percent), 2)
                                    tp_side = "sell"
                                    
                                tp_qty = qty // 2 if qty >= 2 else qty
                                print(f"  Position {symbol} ({pos_type.upper()}) is not tracked. Placing resting TP order for {tp_qty}/{qty} contracts at ${sim_tp:.2f}...")
                                tp_order_id = None
                                if not dry_run:
                                    tp_res = await client.execute_option_order(
                                        option_id=opt_id,
                                        side=tp_side,
                                        quantity=tp_qty,
                                        price=sim_tp,
                                        position_effect="close",
                                        time_in_force="gtc"
                                    )
                                    if tp_res.get("status") == "success":
                                        try:
                                            resp_body = json.loads(tp_res["response"])
                                            tp_order_id = resp_body.get("data", {}).get("order", {}).get("id")
                                        except Exception:
                                            pass
                                
                                max_loss_usd = entry_price * qty * 100.0 * sl_percent
                                signal_meta = pop_pending_signal(opt_id)
                                save_active_position(
                                    option_id=opt_id,
                                    symbol=symbol,
                                    entry_price=entry_price,
                                    qty=qty,
                                    max_loss_usd=max_loss_usd,
                                    rsi=signal_meta.get("rsi"),
                                    vwap_distance_pct=signal_meta.get("vwap_distance_pct"),
                                    gap_pct=signal_meta.get("gap_pct"),
                                    tp_order_id=tp_order_id,
                                    signal_id=signal_meta.get("signal_id"),
                                    spread_pct=signal_meta.get("spread_pct"),
                                    position_type=pos_type
                                )
                                active_map = load_active_positions()
                                
                            # Fetch tracking detail
                            pos_info = active_map[opt_id]
                            
                            # Sync database position with live broker position if they differ.
                            # Done in place (not via save_active_position) so ts_entry, MAE/MFE
                            # high-water, and initial_qty survive — the ratchet/trailing exits
                            # depend on them.
                            if qty != pos_info.get("qty") or abs(entry_price - pos_info.get("entry_price", 0.0)) > 0.01:
                                prev_qty = int(pos_info.get("qty") or 0)
                                if 0 < qty < prev_qty:
                                    # Quantity dropped: the resting half-TP filled. Book the
                                    # banked half, keep the runner.
                                    sold = prev_qty - qty
                                    if pos_type == "short":
                                        tp_fill_price = round(pos_info["entry_price"] * (1.0 - tp_percent), 2)
                                    else:
                                        tp_fill_price = round(pos_info["entry_price"] * (1.0 + tp_percent), 2)
                                    print(f"  [SCALE-OUT] Resting TP filled {sold}x {symbol} at ~${tp_fill_price:.2f}. Runner of {qty} continues on trailing stop.")
                                    log_exit_records(pos_info, opt_id, sold, tp_fill_price, f"Scale-out: resting TP filled {sold}/{prev_qty} (+{tp_percent*100:.0f}%)")
                                    pos_info["tp_order_id"] = None
                                else:
                                    print(f"  [Syncing] Live position differs from DB. Syncing {symbol} qty: {prev_qty} -> {qty}, entry: {pos_info.get('entry_price')} -> {entry_price:.2f}")
                                pos_info["qty"] = qty
                                pos_info["entry_price"] = entry_price
                                pos_info["max_loss_usd"] = entry_price * qty * 100.0 * sl_percent
                                pos_info["position_type"] = pos_type
                                all_positions = load_active_positions()
                                all_positions[opt_id] = pos_info
                                try:
                                    with open(ACTIVE_POSITIONS_PATH, "w") as f:
                                        json.dump(all_positions, f, indent=2)
                                except Exception as e:
                                    print(f"Error syncing active position state: {e}", file=sys.stderr)
                                # Reload active_map and pos_info
                                active_map = load_active_positions()
                                pos_info = active_map[opt_id]
                            
                            inst_details = await get_instrument_details(client, opt_id)
                            exp_str = inst_details.get("expiration_date")
                            opt_type = inst_details.get("type", "call")
                            strike = float(inst_details.get("strike_price") or 0.0)
                            
                            dte = 999
                            if exp_str:
                                try:
                                    exp_date = datetime.datetime.strptime(exp_str, "%Y-%m-%d").date()
                                    dte = (exp_date - now.date()).days
                                except Exception:
                                    pass
                                    
                            status_msg = f"  - Position {qty}x {symbol} {exp_str} ${strike} {opt_type.upper()} ({pos_type.upper()}): Entry=${entry_price:.2f} | Current=${mark:.2f} | P&L={pnl_pct*100:+.2f}% (${pnl_val:+.2f}) | {dte} DTE"
                            print(status_msg)
                            
                            # Check exits — ratchet/scale-out/trail ladder.
                            # mfe_pct is the position's high-water P&L; initial_qty vs current
                            # qty tells us whether the resting half-TP has already banked.
                            ts_entry = datetime.datetime.fromisoformat(pos_info["ts_entry"]).astimezone(ZoneInfo("America/New_York"))
                            elapsed_min = (datetime.datetime.now(ZoneInfo("America/New_York")) - ts_entry).total_seconds() / 60.0

                            # Check momentum pump of the underlying stock
                            is_pumping = False
                            try:
                                import yfinance as yf
                                ticker_obj = yf.Ticker(symbol)
                                df_5m = ticker_obj.history(interval="5m", period="1d")
                                if not df_5m.empty and len(df_5m) >= 3:
                                    last_close = df_5m['Close'].iloc[-1]
                                    prev_close = df_5m['Close'].iloc[-2]
                                    prev2_close = df_5m['Close'].iloc[-3]
                                    last_open = df_5m['Open'].iloc[-1]
                                    
                                    # For CALL options, pumping means successive green bars moving up
                                    if opt_type.lower() == "call":
                                        if last_close > last_open and last_close > prev_close and prev_close > prev2_close:
                                            is_pumping = True
                                            print(f"  [Momentum Check] {symbol} is pumping up (Close: ${last_close:.2f} > Open: ${last_open:.2f} > Prev Close: ${prev_close:.2f}). Holding position.")
                                    # For PUT options, pumping means successive red bars moving down
                                    elif opt_type.lower() == "put":
                                        if last_close < last_open and last_close < prev_close and prev_close < prev2_close:
                                            is_pumping = True
                                            print(f"  [Momentum Check] {symbol} is pumping down (Close: ${last_close:.2f} < Open: ${last_open:.2f} < Prev Close: ${prev_close:.2f}). Holding position.")
                            except Exception as e:
                                print(f"  [Momentum Check] Error checking pump for {symbol}: {e}", file=sys.stderr)

                            mfe_pts = float(pos_info.get("mfe_pct") or 0.0)
                            pos_initial_qty = int(pos_info.get("initial_qty") or qty)
                            is_runner = qty < pos_initial_qty
                            ratchet_armed = mfe_pts >= RATCHET_ARM_PCT
                            spread = ask - bid
                            estimated_exit_slippage = max(0.01, spread * 0.25)
                            
                            if pos_type == "short":
                                exit_price = round(ask + estimated_exit_slippage, 2)
                            else:
                                exit_price = max(0.01, round(bid - estimated_exit_slippage, 2))

                            # A. Hard Stop Loss (until the breakeven ratchet arms)
                            if not ratchet_armed and pnl_pct <= -sl_percent:
                                await execute_live_exit(client, opt_id, pos_info, exit_price, f"Stop-Loss hit ({pnl_pct*100:.1f}% <= -{sl_percent*100:.1f}%)", dry_run, closing_pending)

                            # B. Breakeven ratchet: once P&L has touched +{RATCHET_ARM_PCT}%,
                            # never let the trade go red again.
                            elif ratchet_armed and not is_runner and pnl_pct <= 0.0:
                                await execute_live_exit(client, opt_id, pos_info, exit_price, f"Breakeven ratchet stop (peaked +{mfe_pts:.1f}%, returned to flat)", dry_run, closing_pending)

                            # C. Trailing stop on the runner after the half scale-out
                            elif is_runner and (pnl_pct * 100.0) <= (mfe_pts - TRAIL_PTS):
                                await execute_live_exit(client, opt_id, pos_info, exit_price, f"Trailing stop on runner ({pnl_pct*100:+.1f}% vs high-water +{mfe_pts:.1f}%)", dry_run, closing_pending)

                            # C2 (paper only): simulate the resting half-TP fill — no broker
                            # order exists in paper mode, so bank half here and keep the runner
                            elif dry_run and not is_runner and pnl_pct >= tp_percent and qty >= 2:
                                sold = qty // 2
                                if pos_type == "short":
                                    tp_price = round(pos_info["entry_price"] * (1.0 - tp_percent), 2)
                                else:
                                    tp_price = round(pos_info["entry_price"] * (1.0 + tp_percent), 2)
                                print(f"  [PAPER SCALE-OUT] Simulated TP fill: {sold}/{qty} {symbol} at ${tp_price:.2f}. Runner of {qty - sold} continues on trailing stop.")
                                log_exit_records(pos_info, opt_id, sold, tp_price, f"Scale-out: simulated TP fill {sold}/{qty} (+{tp_percent*100:.0f}%)")
                                all_positions = load_active_positions()
                                if opt_id in all_positions:
                                    all_positions[opt_id]["qty"] = qty - sold
                                    try:
                                        with open(ACTIVE_POSITIONS_PATH, "w") as f:
                                            json.dump(all_positions, f, indent=2)
                                    except Exception as e:
                                        print(f"Error saving paper scale-out state: {e}", file=sys.stderr)

                            # D. Full take-profit fallback: single contract (can't split), or the
                            # resting half-TP failed to place
                            elif not is_runner and pnl_pct >= tp_percent and (qty == 1 or not pos_info.get("tp_order_id")):
                                await execute_live_exit(client, opt_id, pos_info, exit_price, f"Programmatic Take-Profit triggered ({pnl_pct*100:.1f}% >= {tp_percent*100:.1f}%)", dry_run, closing_pending)

                            # E. Time stop: 30-min baseline; extended once the trade has earned
                            # the right to run (ratchet armed or runner active)
                            elif elapsed_min >= (RUNNER_TIME_CAP_MIN if (ratchet_armed or is_runner) else 30.0):
                                await execute_live_exit(client, opt_id, pos_info, exit_price, f"Time stop hit ({elapsed_min:.0f} min hold cap)", dry_run, closing_pending)

                            # F. Expiration/assignment prevention: only force-exit near the close.
                            # A bare dte<=1 check would instantly sell 0DTE positions right after
                            # entry; the time stops bound normal holding, so this only matters if
                            # a position somehow survives to late afternoon.
                            elif dte <= 1 and datetime.datetime.now(ZoneInfo("America/New_York")).time() >= datetime.time(15, 0):
                                await execute_live_exit(client, opt_id, pos_info, exit_price, f"DTE exit triggered ({dte} DTE, 3:00 PM ET assignment-prevention window)", dry_run, closing_pending)
                               # Check for gone positions (TP filled or manually closed)
                    for opt_id, pos_info in list(active_map.items()):
                        if opt_id not in current_option_ids:
                            print(f"  Position {pos_info['symbol']} is no longer active on Robinhood. Reconciling close...")
                            
                            exit_price = pos_info["entry_price"] * (1.0 + tp_percent) # default fallback
                            reconciled = False
                            
                            if dry_run:
                                reconciled = True
                            else:
                                try:
                                    orders_res = await client.session.call_tool("get_option_orders", {"account_number": client.account_number})
                                    orders_data = json.loads(orders_res.content[0].text)
                                    orders_list = orders_data.get("data", {}).get("orders", [])
                                    
                                    # Short options close with a buy order, long options close with a sell order
                                    expected_exit_side = "buy" if pos_info.get("position_type") == "short" else "sell"
                                    
                                    for order in orders_list:
                                        if order.get("state") == "filled":
                                            matched_leg = False
                                            for leg in order.get("legs", []):
                                                if leg.get("option_id") == opt_id and leg.get("side") == expected_exit_side:
                                                    matched_leg = True
                                                    break
                                            if matched_leg:
                                                # Reconcile executions in SQLite
                                                executions = order.get("executions", [])
                                                if executions:
                                                    for exec_item in executions:
                                                        exec_id = exec_item.get("id")
                                                        exec_data = {
                                                            "broker_execution_id": exec_id,
                                                            "broker_order_id": order.get("id"),
                                                            "symbol": pos_info["symbol"],
                                                            "side": expected_exit_side,
                                                            "quantity": float(exec_item.get("quantity")),
                                                            "fill_price": float(exec_item.get("price")),
                                                            "executed_at": exec_item.get("timestamp") or order.get("updated_at")
                                                        }
                                                        inserted = insert_execution(exec_data)
                                                        if inserted:
                                                            exit_price = float(exec_item.get("price"))
                                                            reconciled = True
                                                            print(f"Recorded new options execution {exec_id} for exit of {pos_info['symbol']} at ${exit_price:.2f}.")
                                                else:
                                                    # Fallback to order ID
                                                    fallback_id = f"order-{order.get('id')}"
                                                    exec_data = {
                                                        "broker_execution_id": fallback_id,
                                                        "broker_order_id": order.get("id"),
                                                        "symbol": pos_info["symbol"],
                                                        "side": expected_exit_side,
                                                        "quantity": float(order.get("quantity") or pos_info["qty"]),
                                                        "fill_price": float(order.get("price") or exit_price),
                                                        "executed_at": order.get("updated_at") or datetime.datetime.now().isoformat()
                                                    }
                                                    inserted = insert_execution(exec_data)
                                                    if inserted:
                                                        exit_price = float(order.get("price") or exit_price)
                                                        reconciled = True
                                                        print(f"Recorded fallback options order-level execution {fallback_id} for exit of {pos_info['symbol']} at ${exit_price:.2f}.")
                                                break
                                except Exception as e:
                                    print(f"Error fetching sell order fill price: {e}")
                                    
                            # If we already processed this execution, we clean up the active map without duplicate ledger logs
                            if not reconciled:
                                print(f"Option position {opt_id} was already reconciled. Cleaning up active position reference.")
                                remove_active_position(opt_id)
                                closing_pending.pop(opt_id, None)
                                continue
                                
                            # Calculate realized P&L to diagnose reason string
                            entry_price = pos_info["entry_price"]
                            if pos_info.get("position_type") == "short":
                                realized_pl = (entry_price - exit_price) * pos_info["qty"] * 100.0
                            else:
                                realized_pl = (exit_price - entry_price) * pos_info["qty"] * 100.0
                                
                            setup_reason = "Target TP filled or manual exit" if realized_pl >= 0 else "Manual exit"
                            log_exit_records(pos_info, opt_id, pos_info["qty"], exit_price, setup_reason)
                            
                            remove_active_position(opt_id)
                            closing_pending.pop(opt_id, None)
                            
                    if not positions:
                        print("  No open options positions held.")
                        
                # 2. Daily Safety Preflight
                bp = await client.get_buying_power()
                nav = bp
                try:
                    port_res = await client.session.call_tool("get_portfolio", {"account_number": client.account_number})
                    port_data = json.loads(port_res.content[0].text)
                    data_dict = port_data.get("data", {})
                    equity = float(data_dict.get("total_value") or data_dict.get("equity") or data_dict.get("equity_value") or 0)
                    if equity > bp:
                        nav = equity
                    # Persist a fresh equity snapshot for the dashboard every cycle —
                    # previously this only saved when equity > bp, which is essentially
                    # never true in a cash account where they're normally equal, so the
                    # file silently froze at a stale value instead of reflecting reality.
                    save_json(os.path.join(STATE_DIR, "nav_snapshot.json"), {
                        "equity": nav,
                        "buying_power": bp,
                        "ts": now.isoformat()
                    })
                except Exception:
                    pass

                if dry_run:
                    # Paper bankroll: fixed starting NAV compounded by paper results,
                    # decoupled from real account equity and settlement state
                    nav = get_paper_nav()
                    bp = nav

                safety_verdict = check_preflight_safety(nav, max_trades, disable_drawdown_limit, buying_power=bp)
                
                # Output Safety Log
                print(f"\nSafety Status: NAV=${nav:.2f} | Daily P&L = ${safety_verdict['drawdown_pct']}%")
                print(f"Kill Switch Tripped: {safety_verdict['durable_kill_switch_tripped']} | streak_tripped: {safety_verdict.get('streak_tripped', False)}")
                print(f"Daily Buy Count: {safety_verdict['buys_today']}/{max_trades}")
                
                # 3. Buy Scan: wait for 15-min opening range (9:30–9:45 AM) then trade all day until 3:30 PM
                is_after_opening_buffer = now.time() >= datetime.time(9, 45) or test_mode or ignore_time_restriction
                is_before_close_cutoff  = now.time() <= datetime.time(15, 30) or test_mode or ignore_time_restriction
                in_trading_window = is_after_opening_buffer and is_before_close_cutoff

                if in_trading_window and safety_verdict["new_buys_allowed"]:
                    active_positions = paper_positions_from_state() if dry_run else await client.get_option_positions(nonzero=True)
                    if len(active_positions) >= max_active_positions:
                        print(f"[{now.strftime('%H:%M:%S')}] Already holding {len(active_positions)} active options positions (max limit: {max_active_positions}). Skipping buy scans.")
                    else:
                        print(f"\n[{now.strftime('%H:%M:%S')}] Scanning watchlist for new options setups...")
                        
                        # Gather components for AccountState
                        open_positions_schema = []
                        total_open_risk = 0.0
                        total_open_notional = 0.0
                        active_map = load_active_positions()
                        
                        for p in active_positions:
                            p_opt_id = p["option_id"]
                            p_qty = float(p.get("quantity", 0.0))
                            p_avg = float(p.get("average_price", 0.0)) / 100.0
                            if p_avg > 100.0:
                                p_avg /= 100.0
                            p_notional = p_qty * p_avg * 100.0
                            p_risk = p_notional * 0.20
                            
                            open_positions_schema.append(OpenPosition(
                                symbol=p.get("chain_symbol", ""),
                                instrument="option",
                                qty=p_qty,
                                notional_usd=p_notional,
                                max_loss_usd=p_risk
                            ))
                            total_open_risk += p_risk
                            total_open_notional += p_notional
                            
                        realized_today, realized_week = get_paper_realized_pnl() if dry_run else get_realized_pnl_from_ledger()
                        rolling_pdt = 0 if dry_run else get_rolling_day_trade_count()
                        
                        account_state = AccountState(
                            equity_usd=nav,
                            open_positions=open_positions_schema,
                            total_open_risk_usd=total_open_risk,
                            total_open_notional_usd=total_open_notional,
                            day_trades_rolling5=rolling_pdt,
                            realized_pnl_today_usd=realized_today,
                            realized_pnl_week_usd=realized_week
                        )
                        
                        # Symbols we must not re-enter: live broker positions (fresh fetch), locally
                        # tracked positions, and anything already bought today. buys_today is written
                        # synchronously at order placement, so it also covers the window where a limit
                        # order is placed but not yet filled — broker positions lag fills and allowed
                        # the same contract to be bought twice seconds apart (AAPL/KO on Jul 7, F on Jul 8).
                        held_symbols = {p.get("chain_symbol") for p in active_positions if p.get("chain_symbol")}
                        held_symbols |= {v.get("symbol") for v in active_map.values() if v.get("symbol")}
                        bought_today_symbols = set(get_buys_today(get_today_str()).get("symbols", []))

                        # --- SPY MACRO GATE ---
                        # Only take CALLs when SPY is in bullish macro bias,
                        # only PUTs when bearish. Block all entries when neutral.
                        spy_bias = get_spy_macro_bias()
                        if spy_bias == "neutral":
                            if not disable_spy_gate:
                                print("  [SPY Gate] Macro is NEUTRAL — skipping all buy scans this cycle.")
                            else:
                                print("  [SPY Gate] Macro is NEUTRAL (Bypassed via --disable-spy-gate) — evaluating individual ticker trends.")
                        else:
                            print(f"  [SPY Gate] Macro is {spy_bias.upper()} — only taking {('CALLs' if spy_bias == 'bullish' else 'PUTs')} this cycle.")

                        print(f"Bulk downloading historical data for watchlist: {tickers}...")
                        bulk_daily = fetch_bulk_history(tickers, period="6mo", interval="1d")
                        bulk_5m = fetch_bulk_history(tickers, period="3d", interval="5m")

                        candidates = []
                        forced_call_symbols = get_forced_call_symbols()
                        forced_put_symbols = get_forced_put_symbols()
                        for symbol in tickers:
                            if symbol in held_symbols:
                                print(f"  - {symbol}: Skipping buy scan (already holding active position).")
                                continue
                            if symbol in bought_today_symbols:
                                print(f"  - {symbol}: Skipping buy scan (already entered today; one entry per symbol per day).")
                                continue

                            if check_earnings_event(symbol):
                                print(f"  - {symbol}: Skipping buy scan (upcoming earnings within 5 trading days).")
                                continue

                            is_forced_call = symbol in forced_call_symbols
                            is_forced_put = symbol in forced_put_symbols

                            # --- AraAI Machine Learning Volatility Filter (Aggressive Paper Mode) ---
                            ara_magnitude = ara_cached_magnitudes.get(symbol)
                            if not is_forced_call and not is_forced_put and ara_magnitude is not None and ara_magnitude < 0.25:
                                print(f"  - {symbol}: Skipping buy scan (AraAI expected move {ara_magnitude:.3f}% is below paper threshold 0.25%).")
                                continue

                            trend = analyze_trend(symbol, df_daily=bulk_daily.get(symbol), df_5m=bulk_5m.get(symbol))
                            print(f"  - {symbol}: Trend bias is {trend['bias'].upper()} ({trend['reason']})")

                            if is_forced_call:
                                print(f"  - {symbol}: [MANUAL OVERRIDE] Forcing CALL bias regardless of trend/AraAI/ORB "
                                      f"(requested explicitly against AraAI's own forecast). Risk cap and pre_trade_gate still apply.")
                                trend["bias"] = "bullish"
                                has_orb_break, near_break = False, False
                            elif is_forced_put:
                                print(f"  - {symbol}: [MANUAL OVERRIDE] Forcing PUT bias regardless of trend/AraAI/ORB "
                                      f"(requested explicitly). Risk cap and pre_trade_gate still apply.")
                                trend["bias"] = "bearish"
                                has_orb_break, near_break = False, False
                            else:
                                if trend["bias"] == "neutral":
                                    continue

                                # --- SPY macro/AraAI direction gate: skip if conflicts ---
                                symbol_bias = spy_bias
                                if disable_spy_gate and symbol_bias == "neutral":
                                    symbol_bias = trend["bias"]
                                is_override = False
                                if ara_magnitude is not None and ara_magnitude >= 0.40:
                                    symbol_bias = ara_cached_directions[symbol]
                                    is_override = True

                                if symbol_bias == "neutral":
                                    if is_override:
                                        print(f"  - {symbol}: Skipping (AraAI direction bias is NEUTRAL).")
                                    continue
                                if symbol_bias == "bullish" and trend["bias"] != "bullish":
                                    reason_prefix = "AraAI forecast" if is_override else "SPY macro"
                                    print(f"  - {symbol}: Skipping ({reason_prefix} is BULLISH — not taking bearish PUT bets).")
                                    continue
                                if symbol_bias == "bearish" and trend["bias"] != "bearish":
                                    reason_prefix = "AraAI forecast" if is_override else "SPY macro"
                                    print(f"  - {symbol}: Skipping ({reason_prefix} is BEARISH — not taking bullish CALL bets).")
                                    continue

                                # Opening-range-break confirmation: calls need a break above the OR high,
                                # puts need a break below the OR low — OR price within 0.4% of the boundary
                                # (approaching the level counts as an actionable setup).
                                orb_break = trend.get("orb_break")
                                required_break = "up" if trend["bias"] == "bullish" else "down"
                                or_h, or_l = trend.get("or_high"), trend.get("or_low")
                                last_price = trend["close"]

                                # Check if price is within 0.4% of the relevant OR boundary (near-break)
                                near_break = False
                                if or_h is not None and or_l is not None:
                                    if required_break == "up":
                                        near_break = last_price >= or_h * 0.996  # within 0.4% below OR high
                                    else:
                                        near_break = last_price <= or_l * 1.004  # within 0.4% above OR low

                                has_orb_break = orb_break == required_break
                                if not has_orb_break and not near_break:
                                    rng = f"OR {or_l:.2f}-{or_h:.2f}" if or_h is not None else "OR unavailable"
                                    print(f"  - {symbol}: Skipping ({trend['bias']} bias, no ORB break and not near boundary; {rng}, last {last_price:.2f}).")
                                    continue
                                elif not has_orb_break and near_break:
                                    rng = f"OR {or_l:.2f}-{or_h:.2f}" if or_h is not None else "OR unavailable"
                                    print(f"  - {symbol}: ✅ Near-ORB entry ({trend['bias']} bias, price {last_price:.2f} approaching {required_break} boundary; {rng}).")

                            score = calculate_conviction_score(trend, ara_magnitude, has_orb_break, near_break)
                            print(f"  - {symbol}: Conviction score = {score:.1f}/100")
                            candidates.append({"symbol": symbol, "trend": trend, "score": score})

                        # Act on the highest-conviction qualifying candidate first, not just
                        # whichever ticker happened to come first in the watchlist order.
                        candidates.sort(key=lambda c: c["score"], reverse=True)
                        if candidates:
                            ranked = ", ".join(f"{c['symbol']} ({c['score']:.1f})" for c in candidates)
                            print(f"  [Conviction Ranking] {ranked}")

                        for candidate in candidates:
                            symbol = candidate["symbol"]
                            trend = candidate["trend"]

                            stock_price = trend["close"]
                            # Pivot A / Pivot B mode detection
                            # Tickers with stock price < $6.00 are traded in SELL mode (CSPs), others in BUY mode
                            trade_mode = "SELL" if stock_price < 6.00 else "BUY"
                            
                            if trade_mode == "SELL":
                                # We only sell puts (CSPs) on bullish trend/macro bias.
                                # Bearish puts selling has unlimited risk (naked calls) and is skipped.
                                if trend["bias"] != "bullish":
                                    print(f"  - {symbol}: Skipping bear scan in SELL mode (cannot sell naked calls, only selling cash-secured puts).")
                                    continue
                                is_call = False # For selling CSPs, we want to find a Put option
                            else:
                                is_call = (trend["bias"] == "bullish")

                            contract = await find_best_option_contract(
                                client=client,
                                symbol=symbol,
                                is_call=is_call,
                                min_dte=min_dte,
                                max_dte=max_dte,
                                stock_price=stock_price,
                                min_premium=min_premium,
                                max_premium=min(max_premium, bp / 100.0)
                            )
                            
                            if not contract:
                                continue
                                
                            mark_price = contract["mark"]
                            opt_id = contract["option_id"]
                            
                            # Risk-based sizing, capped to the governor's actual per-trade risk
                            # limit (gate/governor.py, config/risk.json) rather than a hardcoded
                            # figure — sizing to a looser number than the gate enforces just means
                            # the signal gets computed here and then rejected at pre_trade_gate().
                            per_trade_risk_pct = LIMITS["max_allowed_risk_per_trade_pct"]
                            max_risk_usd = nav * per_trade_risk_pct
                            if trade_mode == "SELL":
                                # For CSPs, cost/collateral per contract is strike * 100.
                                # Risk per contract is (strike - mark) * 100.
                                cost_per_contract = mark_price * 100.0 # premium received
                                collateral_per_contract = contract["strike"] * 100.0
                                risk_per_contract = (contract["strike"] - mark_price) * 100.0
                                contracts_to_buy = int(max_risk_usd // risk_per_contract)
                            else:
                                cost_per_contract = mark_price * 100.0
                                risk_per_contract = cost_per_contract * sl_percent
                                contracts_to_buy = int(max_risk_usd // risk_per_contract)

                            if contracts_to_buy <= 0 and risk_per_contract <= max_risk_usd:
                                contracts_to_buy = 1
                            
                            # Bound notional limit: max allocation premium/collateral cap based on allocation_fraction
                            if trade_mode == "SELL":
                                max_contracts_by_notional = int(min(max_allocation, nav * allocation_fraction) // collateral_per_contract)
                                # Scale down contracts to what our available buying power can afford
                                max_by_buying_power = int(bp // collateral_per_contract)
                            else:
                                max_contracts_by_notional = int(min(max_allocation, nav * allocation_fraction) // cost_per_contract)
                                max_by_buying_power = int(bp // cost_per_contract)
                                
                            contracts_to_buy = min(contracts_to_buy, max_contracts_by_notional, max_by_buying_power)
                            
                            # Fallback: allow 1 contract if allocation constraints scale it to 0
                            # but buying power is sufficient and risk is within the governor's
                            # per-trade limit
                            if contracts_to_buy <= 0 and max_by_buying_power >= 1:
                                if risk_per_contract <= max_risk_usd:
                                    contracts_to_buy = 1
                                    print(f"  [Allocation Info] Small account fallback: enabled 1 contract (Premium=${cost_per_contract:.2f}, Risk=${risk_per_contract:.2f} <= {per_trade_risk_pct*100:.0f}% of NAV).")
                             
                            if contracts_to_buy <= 0:
                                alloc_type = "collateral" if trade_mode == "SELL" else "premium"
                                alloc_cost = collateral_per_contract if trade_mode == "SELL" else cost_per_contract
                                print(f"  [Allocation Alert] Target allocation or available buying power insufficient to trade 1 contract of {symbol} at ${mark_price:.2f} ({alloc_type}=${alloc_cost:.2f}, BP=${bp:.2f}).")
                                continue
                                
                            cost_basis = contracts_to_buy * cost_per_contract
                            if trade_mode == "SELL":
                                notional_val = contracts_to_buy * collateral_per_contract
                            else:
                                notional_val = cost_basis
                                
                            trade_type_label = "SHORT CSP" if trade_mode == "SELL" else "LONG"
                            cost_label = f"Est. Credit = ${cost_basis:.2f} (Collateral = ${contracts_to_buy * collateral_per_contract:.2f})" if trade_mode == "SELL" else f"Est. Cost = ${cost_basis:.2f}"
                            print(f"\n  *** ENTRY SIGNAL DETECTED ({trade_type_label}) ***")
                            print(f"  Ticker: {symbol} | Trend: {trend['bias'].upper()} (Price ${stock_price:.2f})")
                            print(f"  Option: {contract['symbol']} (Strike ${contract['strike']} | Exp {contract['expiration']} | {contract['dte']} DTE | Delta={contract['delta']:.2f})")
                            print(f"  Bid=${contract['bid']:.2f} | Ask=${contract['ask']:.2f} | Mark=${mark_price:.2f} (Spread={contract['spread_pct']:.1f}%)")
                            print(f"  Sizing: {contracts_to_buy} contracts @ limit ${mark_price:.2f} ({cost_label})")
                            
                            # Create TradeSignal object for pre_trade_gate
                            signal_id = str(uuid.uuid4())
                            minutes_since_open = max(0.0, (datetime.datetime.now(ZoneInfo("America/New_York")) - datetime.datetime.now(ZoneInfo("America/New_York")).replace(hour=9, minute=30, second=0, microsecond=0)).total_seconds() / 60.0)
                            
                            signal_obj = TradeSignal(
                                signal_id=signal_id,
                                daemon="options_morning",
                                symbol=symbol,
                                instrument="option",
                                side="buy_call" if (trade_mode == "BUY" and is_call) else "buy_put", # Map to valid literal
                                ts=datetime.datetime.now(ZoneInfo("America/New_York")),
                                bid=contract["bid"],
                                ask=contract["ask"],
                                mid=mark_price,
                                spread_pct=contract["spread_pct"] / 100.0,
                                qty=contracts_to_buy,
                                notional_usd=notional_val,
                                max_loss_usd=contracts_to_buy * risk_per_contract,
                                rsi=trend.get("rsi"),
                                vwap_distance_pct=trend.get("vwap_distance_pct"),
                                gap_pct=trend.get("gap_pct"),
                                iv=contract.get("iv"),
                                minutes_since_open=minutes_since_open,
                                opening_range_break=True,
                                option_id=opt_id
                            )
                            
                            # Call Pre-trade Gate (enforces governor & rules engine checks)
                            gate_res = pre_trade_gate(signal_obj, account_state)
                            if not gate_res.allowed:
                                print(f"  [GATE BLOCKED] Trade signal blocked by {gate_res.blocked_by}! Reason: {gate_res.governor_verdict.reason or 'Rules condition filter match'}")
                                continue
                                
                            # Order placement with ref_id = signal_id for idempotency
                            if dry_run:
                                print(f"  [DRY RUN SUCCESS] Paper entry simulated for {contracts_to_buy} contracts of {symbol} at ${mark_price:.2f} ({trade_mode})")
                                save_active_position(
                                    option_id=opt_id,
                                    symbol=symbol,
                                    entry_price=mark_price,
                                    qty=contracts_to_buy,
                                    max_loss_usd=signal_obj.max_loss_usd,
                                    rsi=signal_obj.rsi,
                                    vwap_distance_pct=signal_obj.vwap_distance_pct,
                                    gap_pct=signal_obj.gap_pct,
                                    signal_id=signal_id,
                                    spread_pct=signal_obj.spread_pct,
                                    position_type="short" if trade_mode == "SELL" else "long"
                                )
                                record_buy(symbol)
                                log_journal({
                                    "action": "options_sell" if trade_mode == "SELL" else "options_buy",
                                    "symbol": symbol,
                                    "option_id": opt_id,
                                    "qty": contracts_to_buy,
                                    "price": mark_price,
                                    "dte": contract["dte"],
                                    "type": contract["type"],
                                    "strike": contract["strike"],
                                    "reason": f"Paper Entry ({trade_mode}): {trend['reason']}"
                                })
                                break
                            else:
                                entry_side = "sell" if trade_mode == "SELL" else "buy"
                                res = await client.execute_option_order(
                                    option_id=opt_id,
                                    side=entry_side,
                                    quantity=contracts_to_buy,
                                    price=mark_price,
                                    order_type="limit",
                                    position_effect="open",
                                    ref_id=signal_id
                                )
                                if res.get("status") == "success":
                                    print(f"  [LIVE ORDER SUCCESS] Placed limit {entry_side} order for {contracts_to_buy} contracts at ${mark_price:.2f}")
                                    record_buy(symbol)
                                    save_pending_signal(opt_id, {
                                        "signal_id": signal_id,
                                        "spread_pct": signal_obj.spread_pct,
                                        "rsi": signal_obj.rsi,
                                        "vwap_distance_pct": signal_obj.vwap_distance_pct,
                                        "gap_pct": signal_obj.gap_pct,
                                        "ts": signal_obj.ts.isoformat(),
                                        "position_type": "short" if trade_mode == "SELL" else "long"
                                    })
                                    log_journal({
                                        "action": "options_sell" if trade_mode == "SELL" else "options_buy",
                                        "symbol": symbol,
                                        "option_id": opt_id,
                                        "qty": contracts_to_buy,
                                        "price": mark_price,
                                        "dte": contract["dte"],
                                        "type": contract["type"],
                                        "strike": contract["strike"],
                                        "reason": f"Live Entry ({trade_mode}): {trend['reason']}"
                                    })
                                    break
                                else:
                                    print(f"  [LIVE ORDER FAILED] Order placement rejected: {res.get('error')}")
                elif is_golden_hour and not is_after_opening_buffer:
                    print(f"[{now.strftime('%H:%M:%S')}] Within 5-minute opening buffer. Waiting until 9:35 AM ET for option chains to stabilize...")
                
                if test_mode:
                    print("\n[Test Mode] Single scan loop execution finished. Exiting daemon.")
                    break
                    
                if is_regular_hours:
                    positions = paper_positions_from_state() if dry_run else await client.get_option_positions(nonzero=True)
                    sleep_time = 10 if positions else 30
                    await asyncio.sleep(sleep_time)
                else:
                    print(f"[{now.strftime('%H:%M:%S')}] Outside market regular hours. Sleeping 60s...")
                    await asyncio.sleep(60)
                    
            except Exception as e:
                print(f"[Daemon Critical Crash] Error: {e}. Restarting loop in 10s...", file=sys.stderr)
                if test_mode:
                    raise e
                await asyncio.sleep(10)


def main() -> None:
    parser = argparse.ArgumentParser(description="Autonomous Morning Options Trading Agent")
    parser.add_argument(
        "--tickers",
        type=str,
        default="SPY,QQQ,AAPL,NVDA,TSLA,MSFT",
        help="Watchlist tickers to monitor for option setups"
    )
    parser.add_argument(
        "--allocation-fraction",
        type=float,
        default=0.10,
        help="Max portfolio equity fraction allocated per position (default: 0.10)"
    )
    parser.add_argument(
        "--max-allocation",
        type=float,
        default=200.0,
        help="Hard dollar limit per option position premium cost (default: $200.00)"
    )
    parser.add_argument(
        "--min-dte",
        type=int,
        default=3,
        help="Minimum days to expiration for selected contract (default: 3)"
    )
    parser.add_argument(
        "--max-dte",
        type=int,
        default=10,
        help="Maximum days to expiration for selected contract (default: 10)"
    )
    parser.add_argument(
        "--tp",
        type=float,
        default=0.30,
        help="Take profit threshold as decimal (default: 0.30 for +30%%)"
    )
    parser.add_argument(
        "--sl",
        type=float,
        default=0.20,
        help="Stop loss threshold as decimal (default: 0.20 for -20%%)"
    )
    parser.add_argument(
        "--max-trades",
        type=int,
        default=2,
        help="Max option buy orders placed per day (default: 2)"
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Disable paper mode and place live orders with real money"
    )
    parser.add_argument(
        "--test-mode",
        action="store_true",
        help="Bypass golden hours, execute a single scan iteration, and exit immediately"
    )
    parser.add_argument(
        "--ignore-time-restriction",
        action="store_true",
        help="Allow entries/buys during all regular market hours (9:30a - 4:00p), not just golden hour"
    )
    parser.add_argument(
        "--min-premium",
        type=float,
        default=0.20,
        help="Min option premium value in dollars (default: $0.20)"
    )
    parser.add_argument(
        "--max-premium",
        type=float,
        default=4.00,
        help="Max option premium value in dollars (default: $4.00)"
    )

    parser.add_argument(
        "--disable-drawdown-limit",
        action="store_true",
        help="Bypass daily drawdown safety checks (useful for small accounts)"
    )
    parser.add_argument(
        "--max-active-positions",
        type=int,
        default=1,
        help="Maximum number of active options positions allowed concurrently (default: 1)"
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
    parser.add_argument(
        "--disable-spy-gate",
        action="store_true",
        help="Bypass global SPY macro filters and trade setups based on individual ticker trends"
    )

    args = parser.parse_args()
    
    ticker_list = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    dry_run = not args.live
    if dry_run:
        enable_paper_mode()
        print("=" * 60)
        print("PAPER MODE: simulated fills, live market data, separate")
        print("*_paper ledgers/journals. No real orders will be placed.")
        print("=" * 60)

    try:
        asyncio.run(run_options_trading_agent(
            tickers=ticker_list,
            allocation_fraction=args.allocation_fraction,
            max_allocation=args.max_allocation,
            min_dte=args.min_dte,
            max_dte=args.max_dte,
            tp_percent=args.tp,
            sl_percent=args.sl,
            max_trades=args.max_trades,
            dry_run=dry_run,
            test_mode=args.test_mode,
            ignore_time_restriction=args.ignore_time_restriction,
            min_premium=args.min_premium,
            max_premium=args.max_premium,
            disable_drawdown_limit=args.disable_drawdown_limit,
            max_active_positions=args.max_active_positions,
            dynamic_universe=args.dynamic_universe,
            watchlist_name=args.watchlist,
            disable_spy_gate=args.disable_spy_gate
        ))
    except KeyboardInterrupt:
        print("\nOptions trading daemon stopped by user request.")
    except Exception as e:
        print(f"\nOptions trading daemon failed: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
