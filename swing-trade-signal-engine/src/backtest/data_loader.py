"""
Historical OHLCV fetching for the backtest engine — the only module in
src/backtest/ that touches the network.

Nothing else in this repo pulls a yfinance start=/end= date range (every
existing call uses period="1y"/"5d"/"1d"); this is what makes walking forward
through an arbitrary historical window possible.
"""

from __future__ import annotations

import datetime
from typing import Dict, List

import pandas as pd
import yfinance as yf

from .fills import MAX_HOLDING_DAYS, MAX_PENDING_ENTRY_DAYS

# Calendar days of history to fetch before the requested start date, so
# indicators (sma_200 needs 200 trading days) are already warmed up on day one
# of the simulated window instead of ramping up from nothing.
DEFAULT_BUFFER_DAYS = 400

# A signal generated on the last simulated day still needs up to
# MAX_PENDING_ENTRY_DAYS to fill plus MAX_HOLDING_DAYS to resolve — in trading
# days. Converted to calendar days (~7/5 for weekends) plus a margin for
# holidays, so trades near --end aren't silently dropped for lack of trailing
# data (they're still capped by however much real market data actually exists
# past --end, e.g. when --end is close to today).
_TRADING_DAYS_NEEDED_PAST_END = MAX_PENDING_ENTRY_DAYS + MAX_HOLDING_DAYS
POST_END_BUFFER_DAYS = int(_TRADING_DAYS_NEEDED_PAST_END * 1.6) + 10


def fetch_history(
    ticker: str,
    start: datetime.date,
    end: datetime.date,
    buffer_days: int = DEFAULT_BUFFER_DAYS,
) -> pd.DataFrame:
    """Daily OHLCV bars for `ticker` from (start - buffer_days) through
    (end + POST_END_BUFFER_DAYS), inclusive of `end` itself."""
    fetch_start = start - datetime.timedelta(days=buffer_days)
    # yfinance's end= is exclusive — the +1 day margin ensures `end` itself is
    # included; POST_END_BUFFER_DAYS on top of that gives fills.py enough
    # trailing bars to resolve trades signaled near the end of the window.
    fetch_end = end + datetime.timedelta(days=POST_END_BUFFER_DAYS + 1)
    return yf.Ticker(ticker).history(start=fetch_start.isoformat(), end=fetch_end.isoformat())


def fetch_universe(
    tickers: List[str],
    start: datetime.date,
    end: datetime.date,
    buffer_days: int = DEFAULT_BUFFER_DAYS,
) -> Dict[str, pd.DataFrame]:
    """One history fetch per ticker, plus a shared SPY fetch for relative strength."""
    data = {ticker: fetch_history(ticker, start, end, buffer_days) for ticker in tickers}
    data["SPY"] = fetch_history("SPY", start, end, buffer_days)
    return data
