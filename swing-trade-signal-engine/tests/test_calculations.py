import numpy as np
import pandas as pd

from indicators.calculations import is_market_in_uptrend


def _synthetic_ohlcv(closes: list[float]) -> pd.DataFrame:
    dates = pd.date_range("2020-01-01", periods=len(closes), freq="B")
    closes_arr = np.array(closes, dtype=float)
    return pd.DataFrame(
        {
            "Open": closes_arr,
            "High": closes_arr,
            "Low": closes_arr,
            "Close": closes_arr,
            "Volume": [10_000_000] * len(closes),
        },
        index=dates,
    )


def test_uptrend_when_close_above_rising_sma50_above_sma200():
    # Steady uptrend for 250 days: close ends well above both SMAs, and the
    # 50-day average is itself above the 200-day average.
    closes = list(np.linspace(50, 150, 250))
    spy_df = _synthetic_ohlcv(closes)
    assert is_market_in_uptrend(spy_df) is True


def test_downtrend_when_close_below_falling_sma50():
    # Steady downtrend for 250 days: close ends below both SMAs.
    closes = list(np.linspace(150, 50, 250))
    spy_df = _synthetic_ohlcv(closes)
    assert is_market_in_uptrend(spy_df) is False


def test_fails_closed_with_insufficient_history_for_sma_200():
    # Only 100 rows -- sma_200 can never be computed, must fail closed (False),
    # never fabricate a bullish signal from insufficient data.
    closes = list(np.linspace(50, 150, 100))
    spy_df = _synthetic_ohlcv(closes)
    assert is_market_in_uptrend(spy_df) is False


def test_downtrend_when_recent_dip_breaks_below_sma50_despite_higher_sma200():
    # 250 days of uptrend, then a sharp recent selloff: sma_200 (long lookback)
    # is still well below current close level's historical average, but the
    # sharp recent drop pulls the current close below sma_50 -- must be False,
    # not just "above the very long-term average."
    uptrend = list(np.linspace(50, 150, 230))
    selloff = list(np.linspace(150, 90, 20))
    spy_df = _synthetic_ohlcv(uptrend + selloff)
    assert is_market_in_uptrend(spy_df) is False
