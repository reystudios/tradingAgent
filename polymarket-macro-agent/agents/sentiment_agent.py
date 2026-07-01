"""
Sentiment Agent — curated trusted-source feed + Claude classification.

Curated-source feed (NOT a keyword firehose): per-item Yahoo Finance headlines plus a
configurable set of financial RSS outlets. Each relevant headline is classified by Claude
into bullish/bearish/neutral + materiality, then aggregated into one sentiment signal per
tracked item.

PORTED from polymarket-pipeline/classifier.py: the classification prompt shape, the JSON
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
from shared import http
from shared.models import Signal, TrackedItem

log = logging.getLogger(__name__)

AGENT = "sentiment"
YAHOO_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={sym}&region=US&lang=en-US"

# Adapted from classifier.py's CLASSIFICATION_PROMPT.
CLASSIFICATION_PROMPT = """You are a financial news classifier for a trading system.

## Tracked Item
{name} ({asset_class})

## Headline
{headline}
Source: {source}

## Task
Does this headline make {name}'s price MORE likely to go UP (bullish), MORE likely to go
DOWN (bearish), or is it NOT RELEVANT / no clear effect (neutral)?

Also rate MATERIALITY — how much should this move the price? 0.0 = no impact,
1.0 = definitive, market-moving.

Respond with ONLY valid JSON:
{{
  "direction": "bullish" | "bearish" | "neutral",
  "materiality": <float 0.0 to 1.0>,
  "reasoning": "<1 sentence>"
}}"""

_client = None


def _anthropic():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    return _client


def classify_headline(headline: str, item: TrackedItem, source: str) -> dict:
    """Classify one headline -> {direction, materiality, reasoning}. Neutral on any error
    or when no API key is configured (ported error handling from classifier.py)."""
    if not config.ANTHROPIC_API_KEY:
        return {"direction": "neutral", "materiality": 0.0, "reasoning": "no ANTHROPIC_API_KEY"}

    prompt = CLASSIFICATION_PROMPT.format(
        name=item.name, asset_class=item.asset_class, headline=headline, source=source,
    )
    try:
        resp = _anthropic().messages.create(
            model=config.CLASSIFICATION_MODEL,
            max_tokens=200, temperature=0.1,
            messages=[{"role": "user", "content": prompt}],
        )
        text = resp.content[0].text.strip()
        if "```" in text:                       # ported JSON-fence handling
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
        result = json.loads(text)
        direction = result.get("direction", "neutral")
        if direction not in ("bullish", "bearish", "neutral"):
            direction = "neutral"
        materiality = max(0.0, min(1.0, float(result.get("materiality", 0))))
        return {"direction": direction, "materiality": materiality,
                "reasoning": result.get("reasoning", "")}
    except Exception as e:  # noqa: BLE001
        log.warning("[sentiment] classify error: %s", e)
        return {"direction": "neutral", "materiality": 0.0,
                "reasoning": f"error: {type(e).__name__}"}


def _fetch_feed(url: str) -> list[dict]:
    """Fetch an RSS feed via http (so it honours the TLS helper) and parse entries."""
    try:
        resp = http.get(url, headers={"User-Agent": "polymarket-macro-agent/0.1"})
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)
    except Exception as e:  # noqa: BLE001
        log.warning("[sentiment] feed error %s: %s", url, e)
        return []
    return [{"title": e.get("title", "").strip(),
             "source": parsed.feed.get("title", url)} for e in parsed.entries]


def _relevant_headlines(item: TrackedItem, max_headlines: int = 8) -> list[dict]:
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

    scores = [classify_headline(h["title"], item, h["source"]) for h in headlines]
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
