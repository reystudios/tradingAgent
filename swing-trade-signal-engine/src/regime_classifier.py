"""
Market Regime Classifier

This module analyzes pre-market and early market open indicators (VIX, SPY daily SMA-20,
opening gaps, 14-day daily ATR%) to determine the optimal trading strategy and parameters
for the day.
"""

from __future__ import annotations

import sys
import os
from enum import Enum
import pandas as pd
import yfinance as yf

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))


class TradingRegime(str, Enum):
    BULLISH_TREND = "bullish_trend"
    BEARISH_TREND = "bearish_trend"
    HIGH_VOL_CHOP = "high_vol_chop"
    LOW_VOL_CHOP = "low_vol_chop"
    NORMAL = "normal"


def calculate_daily_atr_pct(df: pd.DataFrame, period: int = 14) -> float:
    """Calculate 14-day ATR as a percentage of the latest close price."""
    high = df['High']
    low = df['Low']
    close = df['Close']
    
    # Calculate True Range (TR)
    tr1 = high - low
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    
    # ATR is the rolling average of TR
    atr = tr.rolling(window=period).mean()
    latest_close = close.iloc[-1]
    latest_atr = atr.iloc[-1]
    
    return float(latest_atr / latest_close * 100)


def classify_regime() -> dict:
    """
    Fetch market data and classify the current day's trading regime.
    Returns a dictionary with metrics and the selected regime.
    """
    try:
        # 1. Fetch SPY history for SMA and ATR
        spy = yf.Ticker("SPY")
        spy_df = spy.history(period="3mo", interval="1d")
        if len(spy_df) < 25:
            raise ValueError("Insufficient SPY history data.")
        
        # Latest daily row
        latest_row = spy_df.iloc[-1]
        prev_row = spy_df.iloc[-2]
        
        # Calculate SPY Open Gap %
        spy_open = float(latest_row['Open'])
        spy_prev_close = float(prev_row['Close'])
        spy_gap_pct = ((spy_open - spy_prev_close) / spy_prev_close) * 100
        
        # Calculate daily SMA-20
        spy_df['SMA_20'] = spy_df['Close'].rolling(window=20).mean()
        spy_sma_20 = float(spy_df['SMA_20'].iloc[-1])
        spy_current = float(latest_row['Close'])
        spy_above_sma = spy_current >= spy_sma_20
        
        # Calculate ATR%
        spy_atr_pct = calculate_daily_atr_pct(spy_df, period=14)
        
        # 2. Fetch QQQ Gap for tech cross-check
        qqq = yf.Ticker("QQQ")
        qqq_df = qqq.history(period="5d", interval="1d")
        if len(qqq_df) >= 2:
            qqq_open = float(qqq_df['Open'].iloc[-1])
            qqq_prev_close = float(qqq_df['Close'].iloc[-2])
            qqq_gap_pct = ((qqq_open - qqq_prev_close) / qqq_prev_close) * 100
        else:
            qqq_gap_pct = spy_gap_pct
        
        # 3. Fetch VIX Price
        vix = yf.Ticker("^VIX")
        vix_df = vix.history(period="1d")
        if not vix_df.empty:
            vix_current = float(vix_df['Close'].iloc[-1])
        else:
            vix_current = 18.0 # fallback
            
    except Exception as e:
        print(f"[Regime Classifier Error] Failed to fetch metrics: {e}", file=sys.stderr)
        # Safe fallback metrics
        vix_current = 18.0
        spy_gap_pct = 0.0
        qqq_gap_pct = 0.0
        spy_above_sma = True
        spy_atr_pct = 1.2
        spy_current = 0.0
        spy_sma_20 = 0.0

    # Classification logic
    regime = TradingRegime.NORMAL
    reason = "Market indices within normal bounds."

    # If VIX is extremely high, we classify as High Vol Chop
    if vix_current >= 22.0:
        regime = TradingRegime.HIGH_VOL_CHOP
        reason = f"Volatility index is elevated (VIX={vix_current:.2f} >= 22)."
    
    # If VIX is low and gap is flat, we classify as Low Vol Chop (Mean Reverting)
    elif vix_current < 16.0 and abs(spy_gap_pct) <= 0.25:
        regime = TradingRegime.LOW_VOL_CHOP
        reason = f"Volatility is low (VIX={vix_current:.2f}) and opening gap is flat (SPY={spy_gap_pct:+.2f}%)."
        
    # If SPY is trending up and gaps up, and VIX is stable -> Bullish Trend
    elif spy_above_sma and spy_gap_pct > 0.25:
        regime = TradingRegime.BULLISH_TREND
        reason = f"SPY is above its daily 20-SMA and gapping up (SPY={spy_gap_pct:+.2f}%, QQQ={qqq_gap_pct:+.2f}%)."
        
    # If SPY is below daily SMA and gapping down -> Bearish Trend
    elif not spy_above_sma and spy_gap_pct < -0.30:
        regime = TradingRegime.BEARISH_TREND
        reason = f"SPY is below its daily 20-SMA and gapping down (SPY={spy_gap_pct:+.2f}%, QQQ={qqq_gap_pct:+.2f}%)."

    return {
        "regime": regime,
        "vix": vix_current,
        "spy_gap_pct": spy_gap_pct,
        "qqq_gap_pct": qqq_gap_pct,
        "spy_current": spy_current,
        "spy_sma_20": spy_sma_20,
        "spy_above_sma": spy_above_sma,
        "spy_atr_pct": spy_atr_pct,
        "reason": reason
    }


def get_trading_config(regime_info: dict) -> dict:
    """Translate the regime metrics dictionary into a specific strategy config."""
    regime = regime_info["regime"]
    
    # Default Configuration (NORMAL / BULLISH_TREND)
    config = {
        "strategy": "scalper",
        "tickers": ["TQQQ", "SOXL"],
        "allocation_fraction": 0.50, # standard T+1 limit
        "profit_target": 0.8,
        "stop_loss": 0.5,
        "rsi_range": (35.0, 45.0),
        "rsi_oversold_threshold": 30.0,
        "bollinger_std_dev": 2.0,
        "vwap_zone": (-0.3, 0.3),
        "trend_filter": True
    }
    
    if regime == TradingRegime.BEARISH_TREND:
        # Active Bearish Strategy using Inverse ETFs!
        config.update({
            "strategy": "scalper",
            "tickers": ["SQQQ", "SOXS"], # Inverse counterparts
            "allocation_fraction": 0.50,
            "profit_target": 0.8,
            "stop_loss": 0.5,
            "rsi_range": (35.0, 45.0),
            "vwap_zone": (-0.3, 0.3),
            "trend_filter": True
        })
        
    elif regime == TradingRegime.HIGH_VOL_CHOP:
        # Scalper but with wider exits and smaller size to protect capital
        config.update({
            "strategy": "scalper",
            "tickers": ["TQQQ", "SOXL"],
            "allocation_fraction": 0.25, # Sized down
            "profit_target": 1.2,        # Wider target
            "stop_loss": 0.8,            # Wider stop
            "rsi_range": (30.0, 42.0),   # Deeper pullbacks
            "vwap_zone": (-0.5, 0.5),    # Wider zone
            "trend_filter": True
        })
        
    elif regime == TradingRegime.LOW_VOL_CHOP:
        # Switch to Bollinger Band Mean Reversion Scalper
        config.update({
            "strategy": "bb_scalper",
            "tickers": ["TQQQ", "SOXL"],
            "allocation_fraction": 0.50,
            "rsi_oversold_threshold": 30.0,
            "bollinger_std_dev": 2.0,
            "profit_target": 0.8,
            "stop_loss": 0.5,
            "trend_filter": False
        })
        
    return config
