"""
Pure fill/exit simulation for the backtest engine.

Given a TradePlan (produced by HeadAgent.build_watchlist for a single simulated
day) and the sequence of daily OHLC bars that follow it, decide whether/when the
entry would have filled, and whether/when it would have exited — using only
daily High/Low/Close, since no intraday data is available.

No pandas-specific logic beyond simple row access, no network dependency —
testable against small hand-built DataFrames.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Optional

import pandas as pd

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import TradeBias, TradePlan

# A resting entry trigger that never fills within this many trading days is
# discarded — the setup that produced it is considered stale.
MAX_PENDING_ENTRY_DAYS = 5
# Force-close (as a "time_stop") if neither the stop nor target_1 is hit within
# this many trading days of the fill.
MAX_HOLDING_DAYS = 20


@dataclass(frozen=True)
class SimulatedTrade:
    """A fully resolved (filled and exited) backtest trade."""

    ticker: str
    bias: TradeBias
    entry_trigger: float
    stop_loss: float
    target_1: float
    risk_per_share: float
    fill_date: pd.Timestamp
    fill_price: float
    exit_date: pd.Timestamp
    exit_price: float
    exit_reason: str  # "stop" | "target" | "time_stop"
    realized_r: float
    holding_days: int


def simulate_trade(plan: TradePlan, future_bars: pd.DataFrame) -> Optional[SimulatedTrade]:
    """
    Simulate one trade plan against the daily bars that follow its signal day.

    `future_bars` must be OHLC rows (columns: High, Low, Close) strictly after
    the day the plan was generated, in chronological order. Returns None only
    if the entry never fills within MAX_PENDING_ENTRY_DAYS — once filled, a
    trade always resolves (at worst as a same-day time_stop against the fill
    bar's own close, if no further bars are available).
    """
    is_long = plan.bias == TradeBias.LONG

    fill_idx = _find_fill_index(plan, future_bars, is_long)
    if fill_idx is None:
        return None

    fill_date = future_bars.index[fill_idx]
    fill_price = plan.entry_trigger

    # Includes the fill bar itself (index 0 of this window) — a stop can be hit
    # the same day it's filled (e.g. a wide-range reversal day), and since we
    # only have daily OHLC there's no way to know the fill happened before a
    # same-day stop touch, so it's checked using the same conservative
    # stop-wins-ties rule as every other bar. This also means a fill on the
    # very last available bar always resolves (at worst as a same-day
    # time_stop at that day's close) rather than being silently dropped.
    holding_window = future_bars.iloc[fill_idx : fill_idx + 1 + MAX_HOLDING_DAYS]
    exit_date, exit_price, exit_reason, holding_days = _resolve_exit(plan, holding_window, is_long)

    if is_long:
        realized_r = (exit_price - fill_price) / plan.risk_per_share
    else:
        realized_r = (fill_price - exit_price) / plan.risk_per_share

    return SimulatedTrade(
        ticker=plan.ticker,
        bias=plan.bias,
        entry_trigger=plan.entry_trigger,
        stop_loss=plan.stop_loss,
        target_1=plan.target_1,
        risk_per_share=plan.risk_per_share,
        fill_date=fill_date,
        fill_price=fill_price,
        exit_date=exit_date,
        exit_price=exit_price,
        exit_reason=exit_reason,
        realized_r=realized_r,
        holding_days=holding_days,
    )


def _find_fill_index(plan: TradePlan, future_bars: pd.DataFrame, is_long: bool) -> Optional[int]:
    window = future_bars.iloc[:MAX_PENDING_ENTRY_DAYS]
    for i in range(len(window)):
        row = window.iloc[i]
        if is_long and row["High"] >= plan.entry_trigger:
            return i
        if not is_long and row["Low"] <= plan.entry_trigger:
            return i
    return None


def _resolve_exit(plan: TradePlan, holding_window: pd.DataFrame, is_long: bool):
    """
    `holding_window` starts at the fill bar itself (position 0 = the fill day,
    so holding_days = i directly measures trading days elapsed since fill —
    0 for a same-day exit, 1 for next-day, etc).
    """
    for i in range(len(holding_window)):
        row = holding_window.iloc[i]
        hit_stop = row["Low"] <= plan.stop_loss if is_long else row["High"] >= plan.stop_loss
        hit_target = row["High"] >= plan.target_1 if is_long else row["Low"] <= plan.target_1

        # Both touched on the same bar: assume the stop hit first (the
        # conservative, standard daily-bar-backtest convention — can't be
        # disproven from OHLC alone, and it's the worst case for the trader).
        if hit_stop:
            return holding_window.index[i], plan.stop_loss, "stop", i
        if hit_target:
            return holding_window.index[i], plan.target_1, "target", i

    last_idx = len(holding_window) - 1
    return holding_window.index[last_idx], float(holding_window.iloc[last_idx]["Close"]), "time_stop", last_idx
