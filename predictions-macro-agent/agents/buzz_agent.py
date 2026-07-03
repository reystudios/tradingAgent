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

_REDDIT_TOKEN = None
_REDDIT_TOKEN_EXPIRES = 0


def _get_reddit_token() -> str | None:
    global _REDDIT_TOKEN, _REDDIT_TOKEN_EXPIRES
    import time
    now = time.time()
    if _REDDIT_TOKEN and now < _REDDIT_TOKEN_EXPIRES:
        return _REDDIT_TOKEN

    if not config.REDDIT_CLIENT_ID or not config.REDDIT_CLIENT_SECRET:
        return None

    try:
        from shared import http
        url = "https://www.reddit.com/api/v1/access_token"
        headers = {
            "User-Agent": config.REDDIT_USER_AGENT
        }
        auth = (config.REDDIT_CLIENT_ID, config.REDDIT_CLIENT_SECRET)
        data = {"grant_type": "client_credentials"}
        
        resp = http.post(url, headers=headers, auth=auth, data=data, timeout=15)
        resp.raise_for_status()
        token_data = resp.json()
        _REDDIT_TOKEN = token_data.get("access_token")
        expires_in = token_data.get("expires_in", 3600)
        _REDDIT_TOKEN_EXPIRES = now + expires_in - 60
        return _REDDIT_TOKEN
    except Exception as e:
        log.warning("[buzz] failed to authenticate with Reddit: %s", e)
        return None


def _reddit_buzz(query: str) -> tuple[int, int, int, str] | None:
    token = _get_reddit_token()
    if not token:
        return None

    try:
        from shared import http
        url = "https://oauth.reddit.com/search.json"
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": config.REDDIT_USER_AGENT
        }
        params = {
            "q": query,
            "sort": "new",
            "limit": 25
        }
        resp = http.get(url, headers=headers, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        children = data.get("data", {}).get("children", [])
        
        posts_count = len(children)
        total_score = sum(c.get("data", {}).get("score", 0) for c in children)
        total_comments = sum(c.get("data", {}).get("num_comments", 0) for c in children)
        
        detail = f"reddit '{query}' new_posts={posts_count} score={total_score} comments={total_comments}"
        return posts_count, total_score, total_comments, detail
    except Exception as e:
        log.info("[buzz] reddit search failed for %s: %s", query, e)
        return None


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
                        headers={"User-Agent": "kalshi-macro-agent/0.1"})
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
    direction = "neutral"
    mag_scores: list[float] = []

    # Magnitude: Google Trends acceleration vs baseline
    if item.google_trends_term:
        tr = _trends_accel(item.google_trends_term)
        if tr:
            accel, d = tr
            details.append(d)
            mag_scores.append(min(max(accel, 0.0) / 0.6, 1.0))

    # Magnitude: Reddit search engagement
    if config.REDDIT_CLIENT_ID and item.reddit_query:
        rb = _reddit_buzz(item.reddit_query)
        if rb:
            posts, score, comments, d = rb
            details.append(d)
            engagement = score + comments * 2
            mag_scores.append(min(engagement / 500.0, 1.0))

    # Direction + conviction: StockTwits Bullish/Bearish tag lean
    st_bull = st_bear = st_total = 0
    if item.stocktwits_symbol:
        st = _stocktwits_sentiment(item.stocktwits_symbol)
        if st:
            st_total, st_bull, st_bear = st
            details.append(f"stocktwits {st_total} msgs (bull={st_bull} bear={st_bear})")
            if st_bull > st_bear:
                direction = "bullish"
            elif st_bear > st_bull:
                direction = "bearish"

    if not details:
        return Signal(item.key, AGENT, "neutral", 0.0, "no buzz source reachable")

    # Confidence from whichever source is strongest:
    #  - magnitude: Google Trends acceleration / Reddit engagement (often unavailable), and
    #  - conviction: the StockTwits directional skew scaled by volume — a firm, high-volume
    #    lean (e.g. 17 bull / 0 bear) IS a real read even when Trends is rate-limited, which it
    #    usually is. Previously this contributed nothing, so buzz reported 0.00 on strong skews.
    mag = max(mag_scores) if mag_scores else 0.0
    conviction = 0.0
    if direction != "neutral" and (st_bull + st_bear) > 0:
        skew = abs(st_bull - st_bear) / (st_bull + st_bear)     # 0..1
        volume = min(st_total / 25.0, 1.0)                      # more messages -> firmer
        conviction = skew * volume
    confidence = max(mag, conviction) * BUZZ_MAX_CONFIDENCE
    if direction == "neutral":
        confidence *= 0.3             # no directional read -> weak
    return Signal(item.key, AGENT, direction, round(confidence, 3), "; ".join(details))



async def run(items: list[TrackedItem], interval: int | None = None):
    from shared.daemon import run_periodic
    await run_periodic(AGENT, items, read_buzz, interval or config.BUZZ_INTERVAL)
