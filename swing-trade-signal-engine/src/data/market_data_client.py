from __future__ import annotations

import os
import sys
from typing import Iterable, List

import yfinance as yf

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import MarketSnapshot
from indicators.calculations import calculate_indicators, calculate_relative_strength


class MarketDataClient:
    """
    Standalone market data client using Yahoo Finance.
    No brokerage auth required — use this for dry-run / research mode.
    """

    async def get_snapshots(self, tickers: Iterable[str]) -> List[MarketSnapshot]:
        ticker_list = list(tickers)
        print("Fetching SPY history for relative strength baseline...")
        spy_df = yf.Ticker("SPY").history(period="1y")

        snapshots: List[MarketSnapshot] = []
        for ticker in ticker_list:
            print(f"Fetching {ticker}...")
            df = yf.Ticker(ticker).history(period="1y")
            if len(df) < 14:
                print(f"  Skipping {ticker} — insufficient history.")
                continue

            indicators = calculate_indicators(df)
            rel_strength = calculate_relative_strength(df, spy_df)
            current_price = float(df["Close"].iloc[-1])
            latest_volume = int(df["Volume"].iloc[-1])

            snapshots.append(MarketSnapshot(
                ticker=ticker,
                current_price=current_price,
                average_volume=int(indicators["average_volume"] or 1_000_000),
                atr_percent=indicators["atr_percent"] or 4.5,
                sma_20=indicators["sma_20"],
                sma_50=indicators["sma_50"],
                sma_200=indicators["sma_200"],
                rsi=indicators["rsi"],
                relative_strength_vs_spy=rel_strength,
                latest_volume=latest_volume,
                catalyst_note="Yahoo Finance — dry-run mode.",
            ))

        return snapshots
