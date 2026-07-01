"""
Quant Agent — the mandatory anchor signal.

Polls a real, continuously-quoted price per tracked item and computes momentum/trend,
publishing direction + strength. This is the one signal every edge combination must
include; if it can't produce a fresh reading for an item, the master agent generates no
edge for that item.

Written fresh (the reference repo had no price/momentum agent) but the daemon loop reuses
shared/daemon.py's backoff shape, itself ported from news_stream.py.

Data sources (keyless):
  - crypto (BTC): Coinbase Exchange candles  — free, no key
  - commodities/equities: yfinance             — free, unofficial (can break)
"""
from __future__ import annotations

import logging

import config
from shared import http
from shared.models import Signal, TrackedItem

log = logging.getLogger(__name__)

AGENT = "quant"
COINBASE_CANDLES = "https://api.exchange.coinbase.com/products/{sym}/candles"


def _coinbase_closes(symbol: str, granularity: int = 3600) -> list[float]:
    """Return recent close prices (oldest->newest) from Coinbase Exchange."""
    resp = http.get(
        COINBASE_CANDLES.format(sym=symbol),
        params={"granularity": granularity},
        headers={"User-Agent": "polymarket-macro-agent/0.1"},
    )
    resp.raise_for_status()
    # Each row: [time, low, high, open, close, volume], newest first.
    rows = resp.json()
    rows = sorted(rows, key=lambda r: r[0])
    return [float(r[4]) for r in rows]


def _yfinance_closes(symbol: str) -> list[float]:
    import yfinance as yf  # imported lazily so the module loads without it installed

    session = http.yfinance_session()
    ticker = yf.Ticker(symbol, session=session) if session else yf.Ticker(symbol)
    hist = ticker.history(period="5d", interval="1h")
    closes = [float(c) for c in hist["Close"].dropna().tolist()]
    if len(closes) < 3:  # fall back to daily bars for thin/24h-closed markets
        hist = ticker.history(period="3mo", interval="1d")
        closes = [float(c) for c in hist["Close"].dropna().tolist()]
    return closes


def _closes_for(item: TrackedItem) -> list[float]:
    if item.quant_source == "coinbase":
        return _coinbase_closes(item.quant_symbol)
    return _yfinance_closes(item.quant_symbol)


def compute_momentum(closes: list[float], lookback: int) -> tuple[str, float, float]:
    """Return (direction, confidence, pct_change) from a close-price series."""
    if len(closes) < 3:
        return "neutral", 0.0, 0.0
    lb = min(lookback, len(closes) - 1)
    past, now = closes[-lb - 1], closes[-1]
    if past == 0:
        return "neutral", 0.0, 0.0
    pct = (now - past) / past * 100.0

    if pct >= config.QUANT_MOMENTUM_MIN_PCT:
        direction = "bullish"
    elif pct <= -config.QUANT_MOMENTUM_MIN_PCT:
        direction = "bearish"
    else:
        direction = "neutral"

    # Confidence: magnitude scaled so ~5% move ≈ full confidence, capped [0,1].
    confidence = min(abs(pct) / 5.0, 1.0)
    return direction, round(confidence, 3), round(pct, 3)


def read_quant(item: TrackedItem) -> Signal | None:
    """One quant reading for an item. None on a data-fetch failure."""
    try:
        closes = _closes_for(item)
    except Exception as e:  # noqa: BLE001
        log.warning("[quant] %s fetch failed: %s", item.key, e)
        return None
    if not closes:
        return None

    direction, confidence, pct = compute_momentum(closes, config.QUANT_MOMENTUM_LOOKBACK)
    detail = f"{item.quant_symbol} {pct:+.2f}% over {config.QUANT_MOMENTUM_LOOKBACK} bars (last {closes[-1]:.2f})"
    return Signal(item.key, AGENT, direction, confidence, detail)


async def run(items: list[TrackedItem], interval: int | None = None):
    from shared.daemon import run_periodic
    await run_periodic(AGENT, items, read_quant, interval or config.QUANT_INTERVAL)
