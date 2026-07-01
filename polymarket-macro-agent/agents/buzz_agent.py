"""
Buzz Agent — quantifiable social buzz as a TREND vs. the item's own recent baseline.

Purpose is hidden-edge detection: catching an acceleration (e.g. a brand's social presence
turning around) before it shows up in headlines. This is explicitly the lowest-weighted,
most supplementary of the four signals — its confidence is capped (BUZZ_MAX_CONFIDENCE) so
even a viral spike can't dominate a combination, on top of its small fusion weight.

Sources (keyless, free):
  - Google Trends (pytrends): interest-over-time -> latest vs baseline = the trend metric
  - StockTwits public stream: recent message volume + Bullish/Bearish tag ratio = direction

X is the design's primary buzz source but is DEFERRED (free tier can't do recent-search).
Reddit (PRAW) is wired as optional corroboration when REDDIT_CLIENT_ID is set.

Written fresh; the daemon loop reuses shared/daemon.py's backoff shape.
"""
from __future__ import annotations

import logging

import config
from shared import http
from shared.models import Signal, TrackedItem

log = logging.getLogger(__name__)

AGENT = "buzz"
STOCKTWITS = "https://api.stocktwits.com/api/2/streams/symbol/{sym}.json"
BUZZ_MAX_CONFIDENCE = float(getattr(config, "BUZZ_MAX_CONFIDENCE", 0.6))


def _trends_accel(term: str) -> tuple[float, str] | None:
    """Return (acceleration_ratio, detail) from Google Trends, or None if unavailable.

    acceleration = (latest_interest - window_mean) / window_mean  over the last 7 days.
    """
    try:
        from pytrends.request import TrendReq
        py = TrendReq(hl="en-US", tz=0, timeout=(10, 15),
                      requests_args={"verify": http.verify()})
        py.build_payload([term], timeframe="now 7-d")
        df = py.interest_over_time()
        if df is None or df.empty or term not in df:
            return None
        series = df[term].astype(float)
        latest = float(series.iloc[-1])
        base = float(series.mean())
        accel = (latest - base) / base if base else 0.0
        return accel, f"trends '{term}' latest={latest:.0f} vs 7d-avg={base:.0f} ({accel:+.0%})"
    except Exception as e:  # noqa: BLE001
        log.info("[buzz] trends unavailable for %s: %s", term, e)
        return None


def _stocktwits_sentiment(symbol: str) -> tuple[int, int, int] | None:
    """Return (messages, bullish_tags, bearish_tags) or None if unavailable."""
    try:
        resp = http.get(STOCKTWITS.format(sym=symbol),
                        headers={"User-Agent": "polymarket-macro-agent/0.1"})
        if resp.status_code != 200:
            return None
        msgs = resp.json().get("messages", [])
    except Exception as e:  # noqa: BLE001
        log.info("[buzz] stocktwits unavailable for %s: %s", symbol, e)
        return None
    bull = bear = 0
    for m in msgs:
        sent = ((m.get("entities") or {}).get("sentiment") or {})
        basic = sent.get("basic") if isinstance(sent, dict) else None
        if basic == "Bullish":
            bull += 1
        elif basic == "Bearish":
            bear += 1
    return len(msgs), bull, bear


def read_buzz(item: TrackedItem) -> Signal | None:
    """Combine trend acceleration (magnitude) + StockTwits tags (direction) into one
    low-weighted buzz signal. Neutral if no source is reachable."""
    details: list[str] = []
    accel = 0.0
    direction = "neutral"

    # Magnitude: Google Trends acceleration vs baseline
    if item.google_trends_term:
        tr = _trends_accel(item.google_trends_term)
        if tr:
            accel, d = tr
            details.append(d)

    # Direction: StockTwits Bullish/Bearish tag lean
    if item.stocktwits_symbol:
        st = _stocktwits_sentiment(item.stocktwits_symbol)
        if st:
            n, bull, bear = st
            details.append(f"stocktwits {n} msgs (bull={bull} bear={bear})")
            if bull > bear:
                direction = "bullish"
            elif bear > bull:
                direction = "bearish"

    if not details:
        return Signal(item.key, AGENT, "neutral", 0.0, "no buzz source reachable")

    # Confidence scales with positive acceleration only (a fading trend is not a buzz
    # signal), capped hard so buzz can never dominate a combination.
    raw = max(accel, 0.0)              # 0%..(cap at ~60% accel -> full)
    confidence = min(raw / 0.6, 1.0) * BUZZ_MAX_CONFIDENCE
    if direction == "neutral":
        confidence *= 0.3             # no directional read -> weak
    return Signal(item.key, AGENT, direction, round(confidence, 3), "; ".join(details))


async def run(items: list[TrackedItem], interval: int | None = None):
    from shared.daemon import run_periodic
    await run_periodic(AGENT, items, read_buzz, interval or config.BUZZ_INTERVAL)
