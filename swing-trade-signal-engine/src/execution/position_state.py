"""
Persisted state for automated exit management: which real Robinhood positions
this system opened, and what their original stop/target were, so a later
scheduled run can decide whether to exit -- without recomputing a new stop off
Robinhood's own average_buy_price the way synthetic_wheel.py does (that would
discard the ATR-scaled, sweep-validated stop/target math this system's
expectancy numbers are actually based on).

decide_exit mirrors backtest/fills.py's simulated exit rules exactly (same
stop/target_1/time_stop precedence, same MAX_HOLDING_DAYS), so live behavior
matches the backtested numbers instead of inventing new, unvalidated rules.
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass, replace
from typing import Dict, Optional

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import TradeBias, TradePlan
from backtest.fills import MAX_HOLDING_DAYS, MAX_PENDING_ENTRY_DAYS
from execution.atomic_json import atomic_write_json, read_json_or_default

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# A relative override is resolved against _REPO_ROOT, not cwd -- every scheduled
# job runs with cwd=src/, so a bare relative env value would silently check
# src/output/ instead of the repo's real output/ dir (see config.py's
# PAPER_PORTFOLIO_PATH/KILL_SWITCH_PATH for the same fix and why it matters).
DEFAULT_STATE_PATH = os.path.join(
    _REPO_ROOT, os.getenv("POSITIONS_STATE_PATH", os.path.join("output", "positions_state.json"))
)


@dataclass(frozen=True)
class PositionState:
    ticker: str
    bias: str  # TradeBias.value
    entry_trigger: float
    stop_loss: float
    target_1: float
    shares: int
    opened_date: str  # ISO date string the entry order was placed -- used only for MAX_PENDING_ENTRY_DAYS staleness
    order_id: str  # the entry order's id, for cancelling it if still pending
    # ISO date the entry was first confirmed actually held (set once, the first
    # run that observes it in Robinhood's positions). MAX_HOLDING_DAYS is
    # measured from here, not opened_date -- a GTC limit entry can take days to
    # fill, and backtest/fills.py's holding window starts at the fill bar, not
    # the order-placement day, so anchoring to opened_date would let the live
    # time-stop fire earlier than what the backtest actually validated.
    fill_confirmed_date: Optional[str] = None
    # ISO date this ticker was FIRST observed absent from live holdings/pending
    # orders (real-mode only). A single absent observation isn't trusted on its
    # own -- a transient API glitch (thin/empty get_equity_positions response)
    # would otherwise permanently wipe tracking for a position that's still
    # genuinely held. Cleared the moment the ticker is seen held/pending again;
    # tracking is only actually removed once this has been set on one run and
    # the ticker is STILL absent on a later run (two independent observations).
    pending_removal_since: Optional[str] = None


def load_positions(path: str = DEFAULT_STATE_PATH) -> Dict[str, PositionState]:
    data = read_json_or_default(path, {})
    return {ticker: PositionState(**fields) for ticker, fields in data.items()}


def save_positions(positions: Dict[str, PositionState], path: str = DEFAULT_STATE_PATH) -> None:
    atomic_write_json(path, {ticker: asdict(state) for ticker, state in positions.items()})


def record_position(
    ticker: str, plan: TradePlan, order_id: str, opened_date: str, path: str = DEFAULT_STATE_PATH,
    fill_confirmed_date: Optional[str] = None,
) -> None:
    """
    fill_confirmed_date is left None (the default) for real entries -- a real
    GTC limit order may sit pending, so confirm_fill() sets it later once
    Robinhood actually confirms the fill. Paper fills are immediate (no
    pending state at all), so paper callers pass fill_confirmed_date=opened_date
    directly here instead of ever calling confirm_fill().
    """
    positions = load_positions(path)
    positions[ticker] = PositionState(
        ticker=ticker,
        bias=plan.bias.value,
        entry_trigger=plan.entry_trigger,
        stop_loss=plan.stop_loss,
        target_1=plan.target_1,
        shares=plan.shares,
        opened_date=opened_date,
        order_id=order_id,
        fill_confirmed_date=fill_confirmed_date,
    )
    save_positions(positions, path)


def remove_position(ticker: str, path: str = DEFAULT_STATE_PATH) -> None:
    positions = load_positions(path)
    if ticker in positions:
        del positions[ticker]
        save_positions(positions, path)


def confirm_fill(ticker: str, confirmed_date: str, path: str = DEFAULT_STATE_PATH) -> None:
    """
    Records the date a tracked entry was first observed actually held. A no-op
    if already set (only the first observation counts) or if ticker isn't
    tracked at all.
    """
    positions = load_positions(path)
    state = positions.get(ticker)
    if state is None or state.fill_confirmed_date is not None:
        return

    positions[ticker] = replace(state, fill_confirmed_date=confirmed_date)
    save_positions(positions, path)


def mark_pending_removal(ticker: str, observed_date: str, path: str = DEFAULT_STATE_PATH) -> bool:
    """
    Records that `ticker` was observed absent from live holdings/pending
    orders on `observed_date`. Returns True if this is a CONFIRMED second
    consecutive absence (pending_removal_since was already set from an
    earlier run) -- the caller should actually remove_position() now. Returns
    False on the first observation (just flags it, does not remove anything
    yet) or if the ticker isn't tracked at all.
    """
    positions = load_positions(path)
    state = positions.get(ticker)
    if state is None:
        return False
    if state.pending_removal_since is not None:
        return True

    positions[ticker] = replace(state, pending_removal_since=observed_date)
    save_positions(positions, path)
    return False


def clear_pending_removal(ticker: str, path: str = DEFAULT_STATE_PATH) -> None:
    """Called when a previously-flagged ticker is observed held/pending again."""
    positions = load_positions(path)
    state = positions.get(ticker)
    if state is not None and state.pending_removal_since is not None:
        positions[ticker] = replace(state, pending_removal_since=None)
        save_positions(positions, path)


def decide_exit(position: PositionState, current_price: float, holding_days: int) -> Optional[str]:
    """
    Pure function, no I/O. Mirrors backtest/fills.py's _resolve_exit precedence
    exactly: stop wins over target if both would be true (can't happen at a
    single current price the way it can across an OHLC bar, but kept for
    parity), then target, then a time-stop past MAX_HOLDING_DAYS. Bias-aware:
    correct for SHORT even though real equity SHORT entries never occur today
    (ALLOW_SHORT_SELLING=false) -- for correctness/future-proofing.
    """
    is_long = position.bias == TradeBias.LONG.value

    hit_stop = current_price <= position.stop_loss if is_long else current_price >= position.stop_loss
    hit_target = current_price >= position.target_1 if is_long else current_price <= position.target_1

    if hit_stop:
        return "stop"
    if hit_target:
        return "target"
    if holding_days >= MAX_HOLDING_DAYS:
        return "time_stop"
    return None


__all__ = [
    "DEFAULT_STATE_PATH",
    "MAX_HOLDING_DAYS",
    "MAX_PENDING_ENTRY_DAYS",
    "PositionState",
    "clear_pending_removal",
    "confirm_fill",
    "decide_exit",
    "load_positions",
    "mark_pending_removal",
    "record_position",
    "remove_position",
    "save_positions",
]
