"""
Shared market-regime check — whether SPY itself is in an uptrend right now.

Extracted from main.py so other entrypoints (e.g. discover_and_evaluate.py)
can apply the same regime gate the swing engine uses, without duplicating
the fetch-and-interpret logic a second time.
"""

from __future__ import annotations


def check_market_regime() -> bool | None:
    """
    Whether SPY itself is in an uptrend right now — see
    indicators.calculations.is_market_in_uptrend. Returns None (unknown, never
    blocks anything) if the SPY fetch itself fails, so a transient network/API
    hiccup on this one independent check can't take down the whole scan.
    """
    import yfinance as yf

    from indicators.calculations import is_market_in_uptrend

    try:
        spy_df = yf.Ticker("SPY").history(period="1y")
        if spy_df.empty:
            return None
        return is_market_in_uptrend(spy_df)
    except Exception as e:
        print(f"[regime] Could not fetch SPY for market-regime check: {e}")
        return None
