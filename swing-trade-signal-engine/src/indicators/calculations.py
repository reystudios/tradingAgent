"""
Technical Indicator Calculations for Swing Trade Signal Engine.

This module provides functions to calculate SMAs, ATR, RSI, and relative
strength based on historical daily market data from Yahoo Finance.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def calculate_indicators(df: pd.DataFrame) -> dict[str, float | None]:
    """
    Calculate technical indicators for a single ticker's daily historical data.
    
    Required columns: 'Open', 'High', 'Low', 'Close', 'Volume'
    """
    if len(df) < 14:
        return {
            "sma_20": None,
            "sma_50": None,
            "sma_200": None,
            "rsi": None,
            "atr_percent": None,
            "average_volume": None,
        }

    # 1. Simple Moving Averages (SMA)
    close_series = df["Close"]
    sma_20 = float(close_series.rolling(window=20).mean().iloc[-1]) if len(df) >= 20 else None
    sma_50 = float(close_series.rolling(window=50).mean().iloc[-1]) if len(df) >= 50 else None
    sma_200 = float(close_series.rolling(window=200).mean().iloc[-1]) if len(df) >= 200 else None

    # 2. Average Daily Volume (20-day)
    vol_series = df["Volume"]
    average_volume = int(vol_series.rolling(window=20).mean().iloc[-1]) if len(df) >= 20 else int(vol_series.mean())

    # 3. Relative Strength Index (RSI - 14-day Wilder's style)
    delta = close_series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    # Calculate initial average gain/loss
    avg_gain = gain.rolling(window=14, min_periods=14).mean()
    avg_loss = loss.rolling(window=14, min_periods=14).mean()

    # Wilder's smoothing logic:
    # We loop through from the 15th row to apply the exponential-style smoothing
    avg_gain_values = avg_gain.to_numpy(dtype=float, copy=True)
    avg_loss_values = avg_loss.to_numpy(dtype=float, copy=True)
    gain_values = gain.to_numpy(dtype=float)
    loss_values = loss.to_numpy(dtype=float)

    for i in range(14, len(df)):
        if not np.isnan(avg_gain_values[i - 1]):
            avg_gain_values[i] = (avg_gain_values[i - 1] * 13 + gain_values[i]) / 14
            avg_loss_values[i] = (avg_loss_values[i - 1] * 13 + loss_values[i]) / 14

    # Compute RSI
    rs = np.where(avg_loss_values > 0, avg_gain_values / avg_loss_values, np.nan)
    rsi_series = 100 - (100 / (1 + rs))
    rsi = float(rsi_series[-1]) if not np.isnan(rsi_series[-1]) else None

    # 4. Average True Range (ATR - 14-day) and ATR%
    high = df["High"].values
    low = df["Low"].values
    close = df["Close"].values

    # TR = max(high - low, abs(high - prev_close), abs(low - prev_close))
    tr = np.zeros(len(df))
    tr[0] = high[0] - low[0]
    for i in range(1, len(df)):
        tr[i] = max(
            high[i] - low[i],
            abs(high[i] - close[i - 1]),
            abs(low[i] - close[i - 1])
        )

    # Wilder's smoothing for ATR:
    atr_values = np.zeros(len(df))
    atr_values[13] = np.mean(tr[:14])
    for i in range(14, len(df)):
        atr_values[i] = (atr_values[i - 1] * 13 + tr[i]) / 14

    atr_14 = atr_values[-1]
    current_price = float(close[-1])
    atr_percent = float((atr_14 / current_price) * 100) if current_price > 0 else 0.0

    return {
        "sma_20": sma_20,
        "sma_50": sma_50,
        "sma_200": sma_200,
        "rsi": rsi,
        "atr_percent": atr_percent,
        "average_volume": average_volume,
    }


def is_market_in_uptrend(spy_df: pd.DataFrame) -> bool:
    """
    Real market-regime gate: SPY's own close above its 50-day average, which is
    itself above its 200-day average — a two-part trend confirmation (price
    above the intermediate trend, intermediate trend above the long-term
    trend), avoiding both "just above SMA50" whipsaw and "above SMA200 but
    SMA50 still falling" false positives.

    Fails closed (returns False) if there isn't enough history for sma_50/
    sma_200 to be non-None — never fabricate a bullish signal from insufficient
    data.
    """
    indicators = calculate_indicators(spy_df)
    sma_50 = indicators["sma_50"]
    sma_200 = indicators["sma_200"]
    if sma_50 is None or sma_200 is None:
        return False

    current_close = float(spy_df["Close"].iloc[-1])
    return current_close > sma_50 > sma_200


def calculate_relative_strength(ticker_df: pd.DataFrame, spy_df: pd.DataFrame) -> float:
    """
    Calculate 3-month performance difference between the ticker and SPY.
    
    Returns the difference in percentage performance (e.g. +5.2% means ticker out-performed SPY by 5.2%).
    """
    # Define period: 3 months of trading days is approximately 63 days
    lookback = min(63, len(ticker_df), len(spy_df))
    if lookback < 5:
        return 0.0

    ticker_current = float(ticker_df["Close"].iloc[-1])
    ticker_start = float(ticker_df["Close"].iloc[-lookback])
    ticker_return = (ticker_current - ticker_start) / ticker_start if ticker_start > 0 else 0.0

    spy_current = float(spy_df["Close"].iloc[-1])
    spy_start = float(spy_df["Close"].iloc[-lookback])
    spy_return = (spy_current - spy_start) / spy_start if spy_start > 0 else 0.0

    # Return the difference as a percentage
    return (ticker_return - spy_return) * 100
