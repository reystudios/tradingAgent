"""
Sentiment Agent — curated trusted-source feed + Claude classification.

Curated-source feed (NOT a keyword firehose): per-item Yahoo Finance headlines plus a
configurable set of financial RSS outlets. Each relevant headline is classified by Claude
into bullish/bearish/neutral + materiality, then aggregated into one sentiment signal per
tracked item.

PORTED from the reference pipeline's classifier.py: the classification prompt shape, the JSON
extraction (```-fenced handling), the direction whitelist, the materiality clamp, and the
try/except-returns-neutral error handling are reused. ADAPTED: the prompt classifies a
headline's effect on a tracked ITEM'S price rather than on a specific market question, and
we aggregate across headlines. The RSS ingestion shape follows the reference scraper.py.

Curated X accounts are supported in config but DEFERRED — X's free tier can't read
timelines. If X_BEARER_TOKEN is set later, an X source can publish through this same agent.

Without ANTHROPIC_API_KEY the classifier returns neutral (matching the reference repo's
graceful degradation), so quant+sentiment edges simply won't fire until a key is set.
"""
from __future__ import annotations

import json
import logging

import feedparser

import config
from shared import http, llm
from shared.models import Signal, TrackedItem

log = logging.getLogger(__name__)

AGENT = "sentiment"
YAHOO_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={sym}&region=US&lang=en-US"

# Static classifier instructions + few-shot, ADAPTED from classifier.py's single-headline
# CLASSIFICATION_PROMPT into a BATCH classifier: one API call scores every headline for an
# item instead of one call per headline (was up to 8x the calls). The few-shot examples
# improve calibration. The static block lives in `system` and the per-item headlines in the
# user turn — a clean split that also leaves prompt caching a trivial future add (not worth
# it today: at ~800 tokens this prefix is well under Haiku's 4096-token cache minimum).
CLASSIFY_SYSTEM = """You are a financial-news classifier for a trading system. You judge how
each headline affects a specific tracked item's PRICE.

For each headline decide:
- direction: "bullish" (price more likely UP), "bearish" (price more likely DOWN), or
  "neutral" (not relevant / no clear price effect).
- materiality: 0.0-1.0 — how much it should move the price. 0.0 = none, 0.3 = minor,
  0.7 = significant, 1.0 = definitive / market-moving.

Guidance:
- Judge the effect on the ITEM named, not general market mood.
- Off-topic, vague, or pure-opinion headlines are neutral with materiality 0.0.
- A clear earnings beat/miss, supply shock, or regulatory action is high materiality.

Examples (item: Gold):
- "Gold hits record high as Fed signals rate cuts" -> bullish, 0.8
- "Gold slips as the dollar strengthens"           -> bearish, 0.5
- "Local jeweler opens a new gold showroom"        -> neutral, 0.0

Respond with ONLY a JSON array, one object per headline IN THE SAME ORDER, no prose and no
code fences:
[{"direction": "bullish"|"bearish"|"neutral", "materiality": <float>, "reasoning": "<=1 sentence"}]"""


def _neutral(reason: str) -> dict:
    return {"direction": "neutral", "materiality": 0.0, "reasoning": reason}


def _coerce(obj: dict) -> dict:
    """Whitelist direction + clamp materiality on one classifier result."""
    direction = obj.get("direction", "neutral")
    if direction not in ("bullish", "bearish", "neutral"):
        direction = "neutral"
    try:
        materiality = max(0.0, min(1.0, float(obj.get("materiality", 0))))
    except (TypeError, ValueError):
        materiality = 0.0
    return {"direction": direction, "materiality": materiality,
            "reasoning": str(obj.get("reasoning", ""))[:160]}


def classify_headlines(headlines: list[dict], item: TrackedItem) -> list[dict]:
    """Classify a batch of headlines in ONE API call. Returns a list of
    {direction, materiality, reasoning} aligned 1:1 with `headlines`. Every headline is
    neutral on any error or when no API key is configured (ported degradation)."""
    n = len(headlines)
    if n == 0:
        return []
    if not llm.available():
        return [_neutral("no LLM API key")] * n

    numbered = "\n".join(
        f"{i + 1}. {h['title']}  [source: {h.get('source', '')}]"
        for i, h in enumerate(headlines)
    )
    user = (f"Tracked item: {item.name} ({item.asset_class})\n\n"
            f"Headlines:\n{numbered}\n\nReturn a JSON array of {n} objects, in order.")
    try:
        resp = _anthropic().messages.create(
            model=config.CLASSIFICATION_MODEL,
            max_tokens=min(1024, 128 + 64 * n), temperature=0.1,
            system=CLASSIFY_SYSTEM,
            messages=[{"role": "user", "content": user}],
        )
        text = resp.content[0].text.strip()
        if "```" in text:                        # ported JSON-fence handling
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
        parsed = json.loads(text)
        if not isinstance(parsed, list):
            raise ValueError("expected a JSON array")
        results = [_coerce(o) if isinstance(o, dict) else _neutral("bad element")
                   for o in parsed]
    except Exception as e:  # noqa: BLE001
        log.warning("[sentiment] classify error: %s", e)
        return [_neutral(f"error: {type(e).__name__}")] * n

    # Keep the output aligned 1:1 with the input even if the model miscounts.
    if len(results) < n:
        results += [_neutral("missing from batch")] * (n - len(results))
    return results[:n]


def _anthropic():
    from shared import llm            # shared lazily-created client
    return llm.client()


def classify_headline(headline: str, item: TrackedItem, source: str) -> dict:
    """Single-headline convenience wrapper over classify_headlines (kept for callers/tests
    that classify one headline at a time). Neutral without an API key."""
    return classify_headlines([{"title": headline, "source": source}], item)[0]


def _fetch_feed(url: str) -> list[dict]:
    """Fetch an RSS feed via http (so it honours the TLS helper) and parse entries."""
    try:
        resp = http.get(url, headers={"User-Agent": "kalshi-macro-agent/0.1"})
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
    except Exception as e:  # noqa: BLE001
        log.warning("[sentiment] feed error %s: %s", url, e)
        return []
    return [{"title": e.get("title", "").strip(),
             "source": parsed.feed.get("title", url)} for e in parsed.entries]


def _relevant_headlines(item: TrackedItem,
                        max_headlines: int = config.SENTIMENT_MAX_HEADLINES) -> list[dict]:
    """Curated feed: Yahoo per-symbol headlines (equities) + keyword-filtered financial RSS."""
    headlines: list[dict] = []
    if item.earnings_symbol:
        headlines += _fetch_feed(YAHOO_RSS.format(sym=item.earnings_symbol))

    kws = [k.lower() for k in (item.market_keywords + [item.name])]
    for feed_url in config.FINANCIAL_RSS_FEEDS:
        for h in _fetch_feed(feed_url):
            if any(k in h["title"].lower() for k in kws):
                headlines.append(h)

    # Dedup by title prefix (ported from scraper.deduplicate idea)
    seen, unique = set(), []
    for h in headlines:
        key = h["title"].lower()[:80]
        if key and key not in seen:
            seen.add(key)
            unique.append(h)
    return unique[:max_headlines]


def read_sentiment(item: TrackedItem) -> Signal | None:
    """Aggregate classified headlines into one sentiment signal for the item."""
    headlines = _relevant_headlines(item)
    if not headlines:
        # No news is a valid, fresh reading: neutral, zero materiality.
        return Signal(item.key, AGENT, "neutral", 0.0, "no relevant headlines")

    scores = classify_headlines(headlines, item)   # one batched API call for all headlines
    material = [s for s in scores if s["direction"] != "neutral" and s["materiality"] > 0]
    if not material:
        return Signal(item.key, AGENT, "neutral", 0.0,
                      f"{len(headlines)} headlines, none material")

    bull = sum(s["materiality"] for s in material if s["direction"] == "bullish")
    bear = sum(s["materiality"] for s in material if s["direction"] == "bearish")
    if bull >= bear:
        direction, confidence = "bullish", bull / len(material)
    else:
        direction, confidence = "bearish", bear / len(material)

    top = max(material, key=lambda s: s["materiality"])
    detail = f"{len(material)}/{len(headlines)} material; top: {top['reasoning'][:120]}"
    return Signal(item.key, AGENT, direction, min(confidence, 1.0), detail)


async def run(items: list[TrackedItem], interval: int | None = None):
    from shared.daemon import run_periodic
    await run_periodic(AGENT, items, read_sentiment, interval or config.SENTIMENT_INTERVAL)
