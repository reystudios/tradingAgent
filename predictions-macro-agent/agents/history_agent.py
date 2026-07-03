"""
History Agent (NEW) — pattern detection on a Kalshi market's own price history.

The other signals read the outside world (price momentum, news, social buzz, the calendar).
This one reads the *prediction market itself*: it pulls the representative Kalshi market's
daily candlesticks (via kalshi.fetch_candlesticks — the historical/live candlestick API) and
looks for two repeatable, tradable shapes in the YES-mid price series:

  - momentum  : a sustained, consistent drift over the lookback (the market has been steadily
                re-pricing one way) -> lean with the drift.
  - reversion : a sharp, recent move that stands out from the longer trend (an over-reaction
                spike) -> lean against the spike, expecting a partial revert.

The direction is first computed in YES-price terms, then translated to the *item's* direction
using the representative market's `yes_is_bullish` interpretation (so an inverted "close BELOW"
market flips correctly). It is a SUPPLEMENTARY signal — confidence is capped below quant
(config.HISTORY_MAX_CONFIDENCE) and it can never anchor an edge on its own (quant is still
mandatory). When there is no matched market, too few candles, or no clear pattern, it returns
None — no history signal, exactly like the calendar agent without a key.

Because a single market fetch serves every item, this agent runs its own once-per-cycle loop
(fetch markets once, read each item) instead of shared/daemon.run_periodic's per-item poll.
"""
from __future__ import annotations

import asyncio
import json
import logging

import config
import logger
from shared.models import Signal, TrackedItem

log = logging.getLogger(__name__)

AGENT = "history"


# ------------------------------------------------------------------ candlestick parsing
def _ohlc_close(ohlc: dict | None) -> float | None:
    """Close price (in dollars, 0-1) from a candlestick OHLC sub-object. Kalshi emits the
    fixed-point `close_dollars` (e.g. "0.4900"); older/other shapes use `close` (cents or
    dollars). None if absent/invalid; a value >1.5 is treated as legacy cents."""
    if not isinstance(ohlc, dict):
        return None
    raw = ohlc.get("close_dollars", ohlc.get("close"))
    try:
        f = float(raw)
    except (TypeError, ValueError):
        return None
    if f <= 0:
        return None
    return f / 100.0 if f > 1.5 else f


def yes_mid_closes(candles: list[dict]) -> list[float]:
    """Oldest→newest series of YES mid-price closes: mean of yes_bid/yes_ask closes when both
    are present, else the trade `price` close. Skips candles with no usable price."""
    rows = sorted(candles, key=lambda c: c.get("end_period_ts", 0))
    out: list[float] = []
    for c in rows:
        bid = _ohlc_close(c.get("yes_bid"))
        ask = _ohlc_close(c.get("yes_ask"))
        if bid is not None and ask is not None:
            out.append((bid + ask) / 2.0)
        else:
            pc = _ohlc_close(c.get("price"))
            if pc is not None:
                out.append(pc)
    return out


# ------------------------------------------------------------------ pattern detection (pure)
def detect_pattern(closes: list[float]) -> tuple[str, float, str, dict]:
    """Classify the YES-price series into a pattern. Returns
    (yes_direction, confidence, pattern_name, meta) where yes_direction is
    bullish/bearish/neutral in terms of the YES price going UP/DOWN.

    - momentum (PRIMARY): a prediction market's YES price trends TOWARD its resolution, so a
      sustained, consistent drift is the meaningful read — lean with it.
    - reversion (RARE fallback): only a very sharp, isolated spike out of an otherwise flat base
      (a likely over-reaction) is faded; choppy series are left neutral, not force-called.
    Otherwise neutral. (Order matters: momentum is checked first — the old code let a loose
    reversion rule preempt it, producing a near-constant contrarian bearish signal.)"""
    n = len(closes)
    if n < config.HISTORY_MIN_POINTS:
        return "neutral", 0.0, "insufficient", {"points": n}

    diffs = [closes[i + 1] - closes[i] for i in range(n - 1)]
    net = closes[-1] - closes[0]
    mean_abs = (sum(abs(d) for d in diffs) / len(diffs)) or 1e-9
    cap = config.HISTORY_MAX_CONFIDENCE

    # Momentum (primary): sustained drift with a consistent step direction.
    if abs(net) >= config.HISTORY_MIN_MOVE:
        ups = sum(1 for d in diffs if d > 0)
        downs = sum(1 for d in diffs if d < 0)
        consistency = (ups if net > 0 else downs) / len(diffs)
        if consistency >= 0.55:
            yes_dir = "bullish" if net > 0 else "bearish"
            conf = min(cap, 0.25 + abs(net) + (consistency - 0.55))
            return yes_dir, round(conf, 3), "momentum", {
                "points": n, "yes_change": round(net, 4),
                "consistency": round(consistency, 3)}

    # Reversion (rare): a sharp, isolated recent spike erupting from a flat base — fade it. Much
    # stricter than before so it doesn't dominate.
    rw = max(1, n // 4)
    base_trend = closes[-rw - 1] - closes[0]
    recent = closes[-1] - closes[-rw - 1]
    if abs(base_trend) < config.HISTORY_MIN_MOVE and abs(recent) >= max(2 * config.HISTORY_MIN_MOVE, 5 * mean_abs):
        yes_dir = "bearish" if recent > 0 else "bullish"     # expect a partial revert
        conf = min(cap, 0.25 + abs(recent) * 0.5)            # lower confidence for the contrarian call
        return yes_dir, round(conf, 3), "reversion", {
            "points": n, "yes_change": round(net, 4), "recent_change": round(recent, 4),
            "base_change": round(base_trend, 4)}

    return "neutral", 0.0, "no_pattern", {"points": n, "yes_change": round(net, 4)}


def to_item_direction(yes_dir: str, yes_is_bullish: bool | None) -> str:
    """Map a YES-price direction to the item's direction. When the market's YES means the
    item goes DOWN (yes_is_bullish is False), flip; otherwise (True/None -> assume YES==up)
    keep it."""
    if yes_dir == "neutral":
        return "neutral"
    if yes_is_bullish is False:
        return "bullish" if yes_dir == "bearish" else "bearish"
    return yes_dir


# ------------------------------------------------------------------ reading
def read_history(item: TrackedItem, markets: list | None = None) -> Signal | None:
    """One history reading for an item. Uses the highest-volume matched market as the
    representative. None when there's no matched market, too few candles, or no clear
    pattern (so the master simply never forms a {..history} combination)."""
    from shared import kalshi
    if markets is None:
        from shared import markets as markets_mod
        markets = markets_mod.get_markets_for_watchlist([item], interpret=True).get(item.key, [])
    if not markets:
        return None

    # Pick the LONGEST-LIVED market (earliest open) — it has the most price history. Kalshi
    # daily markets live ~1 day (no usable history); weekly/monthly ones have real series.
    rep = min(markets, key=lambda m: (m.open_date or "9999", -m.volume))
    candles = kalshi.fetch_candlesticks(
        rep.condition_id, lookback_days=config.HISTORY_LOOKBACK_DAYS,
        period_interval=config.HISTORY_PERIOD_INTERVAL)
    closes = yes_mid_closes(candles)
    if len(closes) < config.HISTORY_MIN_POINTS:
        return None

    yes_dir, conf, pattern, meta = detect_pattern(closes)
    item_dir = to_item_direction(yes_dir, rep.yes_is_bullish)
    if item_dir == "neutral" or conf <= 0:
        return None                                          # no pattern -> no signal

    detail = json.dumps({
        "pattern": pattern, "market": rep.condition_id,
        "lookback_days": config.HISTORY_LOOKBACK_DAYS,
        "yes_is_bullish": rep.yes_is_bullish, **meta,
    })
    return Signal(item.key, AGENT, item_dir, conf, detail)


# ------------------------------------------------------------------ daemon loop
def _run_cycle(items: list[TrackedItem]) -> int:
    """Fetch the watchlist's markets once, then publish a history signal per item that has a
    pattern. Returns how many were published."""
    from shared import markets as markets_mod, signal_bus
    mapping = markets_mod.get_markets_for_watchlist(items, interpret=True)
    published = 0
    for item in items:
        sig = read_history(item, mapping.get(item.key, []))
        if sig is not None:
            signal_bus.publish(sig)
            published += 1
    return published


async def run(items: list[TrackedItem], interval: int | None = None):
    interval = interval or config.HISTORY_INTERVAL
    backoff = 1
    loop = asyncio.get_event_loop()
    while True:
        try:
            published = await loop.run_in_executor(None, _run_cycle, items)
            logger.heartbeat(AGENT, "alive", f"cycle ok, {published}/{len(items)} published")
            backoff = 1
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("[history] cycle error: %s (backoff %ss)", e, backoff)
            logger.heartbeat(AGENT, "erroring", str(e))
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)
