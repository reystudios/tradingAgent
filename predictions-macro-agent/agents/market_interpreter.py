"""
Market-semantics interpreter (NEW).

WHY THIS EXISTS — a correctness gap in keyword matching:
`shared/markets.match_markets_to_item` attaches a market to a tracked item whenever the
question mentions the item's keyword. But a mention is not a direction. Two problems:

  1. The market's YES outcome may mean the item goes DOWN — e.g. "Will gold close BELOW
     $2000 by March?" A bullish quant read on gold should buy NO there, not YES. The old
     code assumed YES == item-up everywhere (edge.evaluate_combination), so a flipped
     market produced a wrong-*direction* trade, not merely a missed one.
  2. The market may not track the item's price at all — "Will the Gold Cup final go to
     extra time?" matches the keyword but is noise.

This module asks Claude, once per (item, market), (1) whether the market's resolution
actually depends on the item's price and (2) whether YES corresponds to the price rising,
then annotates the `Market` so `edge.py` can pick the correct side and drop non-price
markets.

AI PLACEMENT — this is an *enrichment* step at market-fetch time, deliberately OFF the
per-cycle decision hot path: markets change slowly, results are cached per (item,
condition_id) for the market's lifetime, and the deterministic edge math in `edge.py` is
untouched. It never manufactures or sizes a trade — it only corrects which side a trade
would take, and prunes markets that don't apply.

GRACEFUL DEGRADATION — without `ANTHROPIC_API_KEY`, every market passes through unchanged
(`applies=True`, `yes_is_bullish=None`), which is byte-for-byte the historical
keyword-only behavior. No key, no change.
"""
from __future__ import annotations

import json
import logging

import config
from shared import llm

log = logging.getLogger(__name__)

# Cache keyed by "<item_key>:<condition_id>" — a market's question (and therefore its
# semantics for a given item) is fixed for the market's lifetime, so we never re-ask.
_CACHE: dict[str, dict] = {}

# Static instructions + few-shot. Kept small on purpose: this is a cheap, high-value
# binary-ish judgement, not open-ended reasoning.
INTERPRET_SYSTEM = """You map a prediction market to a tracked financial item.

Given a tracked item (a commodity, crypto, or stock) and a market question, decide:

- applies: true if the market RESOLVES based on that item's PRICE / value / market cap
  (e.g. "Will gold close above $2500?", "Will Bitcoin hit $150k?"). false if the keyword
  is incidental and resolution does NOT depend on the item's price (sports, sponsorships,
  trivia, company scandals unrelated to price, etc.).
- yes_is_bullish: when applies is true, true if the market resolving YES coincides with
  the item's price going UP; false if YES coincides with the price going DOWN. Null when
  applies is false.

Examples (item: Gold):
- "Will gold close above $2500 by year end?"  -> applies true,  yes_is_bullish true
- "Will gold fall below $1900 in Q1?"         -> applies true,  yes_is_bullish false
- "Will the Golden State Warriors win?"        -> applies false, yes_is_bullish null

Respond with ONLY a JSON object, no prose, no code fences:
{"applies": true|false, "yes_is_bullish": true|false|null, "reasoning": "<=1 sentence"}"""

# Passthrough result == historical keyword-only behavior (keep everything, don't flip).
_PASSTHROUGH = {"applies": True, "yes_is_bullish": None, "reasoning": "no interpreter"}


def _prompt(item, market) -> str:
    return (f"Tracked item: {item.name} ({item.asset_class})\n"
            f"Market question: {market.question}")


def interpret_market(item, market) -> dict:
    """Return {applies, yes_is_bullish, reasoning} for one (item, market). Cached per
    (item_key, condition_id). Neutral passthrough on any error or when no API key."""
    cache_key = f"{item.key}:{market.condition_id}"
    if cache_key in _CACHE:
        return _CACHE[cache_key]

    import logger
    db_cached = logger.get_market_interpretation(item.key, market.condition_id)
    if db_cached is not None:
        _CACHE[cache_key] = db_cached
        return db_cached

    if not llm.available():
        _CACHE[cache_key] = _PASSTHROUGH
        return _PASSTHROUGH

    import time
    # Throttle LLM requests to avoid rate limits
    time.sleep(1.0)
    log.info("[interpreter] Cache miss for %s:%s, querying LLM...", item.key, market.condition_id)

    try:
        resp = llm.client().messages.create(
            model=config.INTERPRETER_MODEL,
            max_tokens=200, temperature=0.0,
            system=INTERPRET_SYSTEM,
            messages=[{"role": "user", "content": _prompt(item, market)}],
        )
        text = resp.content[0].text.strip()
        if "```" in text:                        # ported JSON-fence handling
            text = text.split("```")[1]
            if text.startswith("json"):
                text = text[4:]
            text = text.strip()
        data = json.loads(text)
        applies = bool(data.get("applies", True))
        yib = data.get("yes_is_bullish", None)
        result = {
            "applies": applies,
            # Only trust a concrete bool; anything else -> unknown (fall back to YES-bull).
            "yes_is_bullish": yib if (applies and isinstance(yib, bool)) else None,
            "reasoning": str(data.get("reasoning", ""))[:160],
        }
        logger.save_market_interpretation(item.key, market.condition_id, result["applies"], result["yes_is_bullish"], result["reasoning"])
    except Exception as e:  # noqa: BLE001
        log.warning("[interpreter] %s: %s", market.condition_id, e)
        result = _PASSTHROUGH

    _CACHE[cache_key] = result
    return result


def annotate(item, markets):
    """Annotate matched markets with resolution semantics: set `applies` (does the market
    track the item's price) and `yes_is_bullish` (which side is 'item up') on each market.

    We do NOT drop non-applying markets — edge.evaluate_combination rejects them with reason
    'not_price_market' so they stay visible in the combination feed (a wrong interpretation
    is then something you can SEE and correct, not something that silently disappears). A
    no-op passthrough (applies=True, yes_is_bullish=None) when no API key is configured."""
    for m in markets:
        info = interpret_market(item, m)
        m.applies = info["applies"]
        m.yes_is_bullish = info["yes_is_bullish"]
    return markets
