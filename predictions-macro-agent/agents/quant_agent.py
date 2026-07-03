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
        headers={"User-Agent": "kalshi-macro-agent/0.1"},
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
    hist = ticker.history(period="10d", interval="1h")
    closes = [float(c) for c in hist["Close"].dropna().tolist()]
    if len(closes) < config.QUANT_MOMENTUM_LOOKBACK_LONG:  # need enough bars for the long lookback
        hist = ticker.history(period="4mo", interval="1d")
        closes = [float(c) for c in hist["Close"].dropna().tolist()]
    return closes


def _twelvedata_closes(symbol: str, interval: str = "1h", outputsize: int = 120) -> list[float]:
    """TwelveData time series (oldest->newest). Reliable backup for yfinance's flakiness."""
    if not config.TWELVEDATA_API_KEY:
        return []
    resp = http.get("https://api.twelvedata.com/time_series",
                    params={"symbol": symbol, "interval": interval,
                            "outputsize": outputsize, "apikey": config.TWELVEDATA_API_KEY},
                    timeout=20)
    resp.raise_for_status()
    data = resp.json()
    vals = data.get("values") if isinstance(data, dict) else None
    if not vals:                                       # error / paid-only symbol -> let caller fall back
        return []
    return [float(v["close"]) for v in reversed(vals) if v.get("close")]


def _closes_for(item: TrackedItem) -> list[float]:
    """Try price sources in reliability order, returning the first usable series. Coinbase for
    crypto (with TwelveData backup); TwelveData-then-yfinance for everything else (TwelveData is
    steadier than yfinance for the symbols it supports on the plan)."""
    sources = []
    if item.quant_source == "coinbase":
        sources.append(lambda: _coinbase_closes(item.quant_symbol))
        if item.twelvedata_symbol:
            sources.append(lambda: _twelvedata_closes(item.twelvedata_symbol))
    else:
        if item.twelvedata_symbol:
            sources.append(lambda: _twelvedata_closes(item.twelvedata_symbol))
        sources.append(lambda: _yfinance_closes(item.quant_symbol))
    for src in sources:
        try:
            closes = src()
        except Exception as e:  # noqa: BLE001
            log.info("[quant] %s source error: %s", item.key, e)
            continue
        if closes and len(closes) >= 3:
            return closes
    return []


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


def _combine_timeframes(short: tuple, long: tuple) -> tuple[str, float]:
    """Fuse the short- and long-lookback momentum into one (direction, confidence). Agreement
    confirms (boost); one-sided reads are dampened; conflicting timeframes -> neutral."""
    sd, sc, _ = short
    ld, lc, _ = long
    if sd == ld and sd != "neutral":
        return sd, round(min(1.0, (sc + lc) / 2 + 0.15), 3)      # confirmed both timeframes
    if sd != "neutral" and ld == "neutral":
        return sd, round(sc * 0.7, 3)                            # short-only -> dampened
    if ld != "neutral" and sd == "neutral":
        return ld, round(lc * 0.7, 3)                            # long-only -> dampened
    return "neutral", 0.0                                        # conflict or both flat


def read_quant(item: TrackedItem) -> Signal | None:
    """One quant reading for an item, fused across a short and long momentum lookback. None on
    a data-fetch failure."""
    try:
        closes = _closes_for(item)
    except Exception as e:  # noqa: BLE001
        log.warning("[quant] %s fetch failed: %s", item.key, e)
        return None
    if not closes:
        return None

    short = compute_momentum(closes, config.QUANT_MOMENTUM_LOOKBACK)
    long = compute_momentum(closes, config.QUANT_MOMENTUM_LOOKBACK_LONG)
    direction, confidence = _combine_timeframes(short, long)
    detail = (f"{item.quant_symbol} short {short[2]:+.2f}% / long {long[2]:+.2f}% "
              f"({config.QUANT_MOMENTUM_LOOKBACK}/{config.QUANT_MOMENTUM_LOOKBACK_LONG} bars, "
              f"last {closes[-1]:.2f})")
    return Signal(item.key, AGENT, direction, confidence, detail)


async def run(items: list[TrackedItem], interval: int | None = None):
    from shared.daemon import run_periodic
    await run_periodic(AGENT, items, read_quant, interval or config.QUANT_INTERVAL)
