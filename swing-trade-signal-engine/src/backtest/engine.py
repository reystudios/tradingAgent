"""
Day-by-day walk-forward backtest loop.

Reuses HeadAgent.build_watchlist() directly (rather than re-implementing the
filter/scoring/sizing chain) so any future change inside head_agent.py is
automatically reflected here with zero maintenance drift.

Never imports OrderGateway or RobinhoodMCPClient — structurally impossible for
a backtest run to touch the live client or place a real order.
"""

from __future__ import annotations

import datetime
import os
import sys
from typing import Dict, List, Optional

import pandas as pd

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import AccountConfig, HeadAgent, MarketSnapshot, ScreenerConfig
from indicators.calculations import calculate_indicators, calculate_relative_strength, is_market_in_uptrend

from . import data_loader
from .fills import SimulatedTrade, simulate_trade

# sma_200 needs 200 trading days of lookback before a snapshot is meaningful.
MIN_LOOKBACK_ROWS = 200


def run_walk_forward(
    tickers: List[str],
    start: datetime.date,
    end: datetime.date,
    account_config: AccountConfig,
    screener_config: ScreenerConfig,
    macro_context: Optional[str] = None,
    price_data: Optional[Dict[str, pd.DataFrame]] = None,
) -> List[SimulatedTrade]:
    """
    Walk forward day-by-day per ticker (independently — no cross-ticker
    portfolio/concurrency modeling), generating a candidate via
    HeadAgent.build_watchlist on each day with no open position, and
    resolving it against the real subsequent price action.

    `price_data`, if provided, bypasses data_loader entirely (used to test the
    loop offline against synthetic OHLC data without any network call).
    """
    if price_data is None:
        price_data = data_loader.fetch_universe(tickers, start, end)

    spy_df = price_data.get("SPY")
    if spy_df is None or spy_df.empty:
        return []

    agent = HeadAgent(account_config=account_config, screener_config=screener_config)
    trades: List[SimulatedTrade] = []
    # SPY's regime state depends only on the day, not the ticker being walked —
    # shared across every ticker's loop below so it's computed once per day
    # rather than once per (ticker, day) pair.
    regime_cache: Dict[pd.Timestamp, bool] = {}

    for ticker in tickers:
        df = price_data.get(ticker)
        if df is None or df.empty:
            continue
        trades.extend(_walk_ticker(agent, ticker, df, spy_df, start, end, macro_context, regime_cache))

    return trades


def _walk_ticker(
    agent: HeadAgent,
    ticker: str,
    df: pd.DataFrame,
    spy_df: pd.DataFrame,
    start: datetime.date,
    end: datetime.date,
    macro_context: Optional[str],
    regime_cache: Dict[pd.Timestamp, bool],
) -> List[SimulatedTrade]:
    trades: List[SimulatedTrade] = []
    start_ts = _as_index_timestamp(start, df)
    end_ts = _as_index_timestamp(end, df)
    sim_dates = df.index[(df.index >= start_ts) & (df.index <= end_ts)]

    position_open_until: Optional[pd.Timestamp] = None

    for day in sim_dates:
        if position_open_until is not None and day <= position_open_until:
            continue  # one open position per ticker at a time

        day_idx = _position_of(df, day)
        if day not in spy_df.index:
            continue
        spy_window = spy_df.iloc[: _position_of(spy_df, day) + 1]

        snapshot = _build_snapshot(ticker, df, spy_window, day_idx)
        if snapshot is None:
            continue

        if day not in regime_cache:
            regime_cache[day] = is_market_in_uptrend(spy_window)
        market_in_uptrend = regime_cache[day]

        watchlist = agent.build_watchlist(
            [snapshot], macro_context=macro_context, market_in_uptrend=market_in_uptrend, limit=1
        )
        if not watchlist:
            continue

        plan = watchlist[0]
        future_bars = df.iloc[day_idx + 1 :]
        trade = simulate_trade(plan, future_bars)
        if trade is None:
            continue

        trades.append(trade)
        position_open_until = trade.exit_date

    return trades


def _as_index_timestamp(value: datetime.date, df: pd.DataFrame) -> pd.Timestamp:
    """Convert a plain date into a Timestamp comparable against `df.index`, matching its tz (if any)."""
    ts = pd.Timestamp(value)
    tz = getattr(df.index, "tz", None)
    if tz is not None:
        ts = ts.tz_localize(tz)
    return ts


def _position_of(df: pd.DataFrame, day: pd.Timestamp) -> int:
    """Integer row position of `day` in `df.index` (always a plain int for our unique, sorted DatetimeIndex)."""
    return int(df.index.get_indexer(pd.Index([day]))[0])


def _build_snapshot(
    ticker: str, df: pd.DataFrame, spy_window: pd.DataFrame, day_idx: int
) -> Optional[MarketSnapshot]:
    window = df.iloc[: day_idx + 1]
    if len(window) < MIN_LOOKBACK_ROWS:
        return None  # not enough history yet for sma_200 to be meaningful

    indicators = calculate_indicators(window)
    if indicators["atr_percent"] is None:
        return None

    relative_strength = calculate_relative_strength(window, spy_window)

    return MarketSnapshot(
        ticker=ticker,
        current_price=float(window["Close"].iloc[-1]),
        average_volume=int(indicators["average_volume"] or 0),
        atr_percent=indicators["atr_percent"],
        sma_20=indicators["sma_20"],
        sma_50=indicators["sma_50"],
        sma_200=indicators["sma_200"],
        rsi=indicators["rsi"],
        relative_strength_vs_spy=relative_strength,
        latest_volume=int(window["Volume"].iloc[-1]),
    )
