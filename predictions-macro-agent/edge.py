"""
Combination evaluation + position sizing used by the master agent.

size_position() is PORTED VERBATIM from the reference pipeline's edge.py (quarter-Kelly,
capped at MAX_BET_USD) — it doesn't need to change.

Everything else is FRESH: this is the multi-signal fusion the reference repo didn't have.
The core rules, straight from the design doc:
  - QUANT IS MANDATORY. enumerate_combinations() never emits a combination without quant,
    and never a single-signal combination. This is asserted by tests/test_edge_combinations.
  - Each combination is evaluated independently: directional agreement, blended confidence
    floor, then edge vs. the market's implied probability.
  - Buzz is the lowest-weighted signal (config.SIGNAL_WEIGHTS) and additionally can't
    dominate because its own agent caps its confidence.
"""
from __future__ import annotations

import itertools
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

import config
from shared.markets import Market
from shared.models import Signal


def event_key(condition_id: str) -> str:
    """Kalshi ticker SERIES-EVENT-STRIKE -> SERIES-EVENT (e.g. KXSILVERMON-26JUL3117-T63.99
    -> KXSILVERMON-26JUL3117). Every strike on one event ladder settles off the same closing
    price, so positions across them are one correlated bet — the master caps per event.
    A ticker with no strike segment (SERIES-EVENT, a strikeless yes/no market) is its own
    event — stripping its last segment would collapse a whole series into one key."""
    parts = (condition_id or "").split("-")
    return "-".join(parts[:-1]) if len(parts) >= 3 else (condition_id or "")


HORIZON_BUCKETS = ("daily", "weekly", "monthly")


def horizon_bucket(end_date: str, now: datetime | None = None) -> str:
    """Bucket a market by time-to-resolution: 'daily' (<= 2 days), 'weekly' (<= 10), else
    'monthly'; '' when the close time is missing/unparseable (no adjustment applied).
    Deterministic given `now` (tests pass it explicitly)."""
    if not end_date:
        return ""
    try:
        dt = datetime.fromisoformat(str(end_date).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    days = (dt - (now or datetime.now(timezone.utc))).total_seconds() / 86400.0
    if days <= 2:
        return "daily"
    if days <= 10:
        return "weekly"
    return "monthly"


def bucket_label(item_key: str, horizon: str) -> str:
    """Key for the (tracked_item, horizon) calibration bucket, e.g. 'silver|monthly'."""
    return f"{item_key}|{horizon}"


def shifted_probability(market_price: float, confidence: float) -> float:
    """Our probability estimate that the side we're buying wins: the market's implied
    probability (its price) nudged in our signal's favor by `EDGE_SHIFT_STRENGTH * confidence`
    in log-odds space. Bounded to (0,1); the nudge moves the odds most near 0.5 and barely at
    the extremes — the heart of the strike-aware edge (no longshot bias)."""
    p = min(max(market_price, 1e-4), 1.0 - 1e-4)
    logit = math.log(p / (1.0 - p))
    shifted = logit + config.EDGE_SHIFT_STRENGTH * max(0.0, min(1.0, confidence))
    return 1.0 / (1.0 + math.exp(-shifted))

OPTIONAL_SIGNALS = ("sentiment", "buzz", "calendar", "history")


# ------------------------------------------------------------------ sizing (capital-aware)
def size_for_capital(edge: float, budget: float) -> float:
    """Bet size against a specific available `budget` — never exceeds it. Quarter-Kelly on the
    edge as a fraction of BANKROLL_USD, capped at MAX_TRADE_FRACTION of bankroll and MAX_BET_USD.
    Returns 0 if nothing sensible fits."""
    frac = max(0.0, edge) * 0.25
    cap = min(config.BANKROLL_USD * config.MAX_TRADE_FRACTION, config.MAX_BET_USD)
    size = min(config.BANKROLL_USD * frac, cap, max(0.0, budget))
    return round(size, 2) if size >= config.MIN_BET_USD else 0.0


def size_position(edge: float) -> float:
    """Provisional size for ranking/display. The master re-sizes at execution against live
    available capital via size_for_capital."""
    return size_for_capital(edge, config.BANKROLL_USD)


# ------------------------------------------------------------------ combinations
def combo_label(combo: tuple[str, ...]) -> str:
    return "+".join(combo)


def enumerate_combinations(available: set[str]) -> list[tuple[str, ...]]:
    """Every quant-anchored combination of the available signal types.

    HARD RULE: quant must be present, and each combination has >= 2 signals (quant plus
    one or more of sentiment/buzz/calendar). Combinations excluding quant are never
    generated, regardless of what the other signals say.
    """
    if "quant" not in available:
        return []
    others = [s for s in OPTIONAL_SIGNALS if s in available]
    combos: list[tuple[str, ...]] = []
    for r in range(1, len(others) + 1):
        for c in itertools.combinations(others, r):
            combos.append(("quant",) + c)
    return combos


@dataclass
class EdgeCandidate:
    tracked_item: str
    market: Market
    combination: tuple[str, ...]
    direction: str
    side: str                 # YES / NO
    blended_confidence: float
    edge: float
    bet_amount: float
    num_signals: int
    reasoning: str
    entry_price: float = 0.0        # actual price paid for `side` (YES->yes, NO->no)
    horizon: str = ""               # time-to-resolution bucket (daily/weekly/monthly)

    @property
    def excludes_buzz(self) -> bool:
        return "buzz" not in self.combination


@dataclass
class Evaluation:
    combination: tuple[str, ...]
    fired: bool
    reason: str               # 'fired' or rejection reason
    direction: str
    blended_confidence: float
    edge: float
    candidate: EdgeCandidate | None = None


def _is_directional(sig: Signal) -> bool:
    return sig.direction in ("bullish", "bearish")


def _calendar_blackout(signals: dict[str, Signal]) -> bool:
    """True if the item's fresh calendar signal flags a high-impact event within the
    blackout window (regardless of whether calendar is in the current combination)."""
    cal = signals.get("calendar")
    if not cal:
        return False
    try:
        meta = json.loads(cal.detail)
    except (json.JSONDecodeError, TypeError):
        return False
    return bool(meta.get("high_impact_soon"))


def _calibration_adjust(combo: tuple[str, ...], blended: float,
                        combo_stats: dict | None) -> tuple[float, bool]:
    """Apply the historical track record for this combination. Returns
    (adjusted_blended, vetoed). Only acts once a combination has >= CALIBRATION_MIN_SAMPLES
    resolved outcomes; below that it's left neutral so it can build a record."""
    stats = (combo_stats or {}).get(combo_label(combo))
    if not stats or stats.get("total", 0) < config.CALIBRATION_MIN_SAMPLES:
        return blended, False
    acc = stats.get("accuracy", 0.0)
    if acc < config.CALIBRATION_ACCURACY_FLOOR:
        return blended, True                        # proven poor -> veto
    # Scale by accuracy vs the 60% go-live bar: 60% -> 1.0, higher boosts (cap 1.25),
    # lower dampens (floor 0.7). Favors combinations that have actually worked.
    factor = max(0.7, min(1.25, acc / 60.0))
    return round(blended * factor, 4), False


def _bucket_adjust(item_key: str, horizon: str, blended: float,
                   bucket_stats: dict | None) -> tuple[float, bool]:
    """Apply the (tracked_item, horizon) track record — the 'where do we actually win'
    dimension the per-combination stats can't see (quant+buzz on a BTC daily and on a silver
    monthly are very different bets). Same shape as _calibration_adjust but with gentler
    bounds and its own (lower) sample bar, since each bucket accrues data slowly."""
    if not horizon:
        return blended, False
    stats = (bucket_stats or {}).get(bucket_label(item_key, horizon))
    if not stats or stats.get("total", 0) < config.HORIZON_MIN_SAMPLES:
        return blended, False
    acc = stats.get("accuracy", 0.0)
    if acc < config.HORIZON_ACCURACY_FLOOR:
        return blended, True                        # this item+horizon keeps losing -> veto
    factor = max(0.85, min(1.15, acc / 60.0))
    return round(blended * factor, 4), False


def evaluate_combination(
    item_key: str,
    combo: tuple[str, ...],
    signals: dict[str, Signal],
    market: Market,
    combo_stats: dict | None = None,
    bucket_stats: dict | None = None,
    now: datetime | None = None,
) -> Evaluation:
    """Evaluate one combination against one market. Always returns an Evaluation with a
    reason so the master agent can log every rejection (missing quant, disagreement,
    below threshold, priced-in, calendar blackout, low_calibration, weak_item_horizon).

    `combo_stats` (from logger.get_calibration_by_combination) makes the edge
    calibration-aware: proven-poor combinations are vetoed and proven-good ones get a
    confidence boost — see _calibration_adjust. `bucket_stats` (from
    logger.get_calibration_by_bucket) does the same per (tracked_item, horizon), so the
    agent learns e.g. that its daily-crypto record beats its monthly-silver one."""
    quant = signals.get("quant")
    if quant is None:
        return Evaluation(combo, False, "no_quant", "neutral", 0.0, 0.0)
    if not _is_directional(quant):
        return Evaluation(combo, False, "quant_neutral", "neutral", 0.0, 0.0)

    # Market interpreter judged this market's resolution not tied to the item's price
    # (keyword coincidence). Reject-and-log rather than drop, so it stays in the feed.
    if not market.applies:
        return Evaluation(combo, False, "not_price_market", quant.direction, 0.0, 0.0)

    combo_sigs = [signals[t] for t in combo]
    directional = [s for s in combo_sigs if _is_directional(s)]
    if len({s.direction for s in directional}) > 1:
        return Evaluation(combo, False, "disagreement", quant.direction, 0.0, 0.0)

    # Require REAL support: at least one NON-quant signal that is directional, agrees with
    # quant, AND is meaningfully confident. A 0-confidence "agreeing" signal (e.g. buzz@0.00)
    # doesn't make an edge — that's effectively a single-signal trade, which is forbidden.
    support = [s for s in combo_sigs
               if s.signal_type != "quant" and _is_directional(s)
               and s.direction == quant.direction
               and s.confidence >= config.SUPPORT_MIN_CONF]
    if not support:
        return Evaluation(combo, False, "no_support", quant.direction, 0.0, 0.0)

    direction = quant.direction
    weights = config.SIGNAL_WEIGHTS
    den = sum(weights[s.signal_type] for s in combo_sigs)
    num = sum(weights[s.signal_type] * s.confidence for s in combo_sigs)
    blended = round(num / den, 4) if den else 0.0

    # Calibration-aware: veto proven-poor combinations, boost/dampen by track record.
    blended, vetoed = _calibration_adjust(combo, blended, combo_stats)
    if vetoed:
        return Evaluation(combo, False, "low_calibration", direction, blended, 0.0)

    # Horizon-aware: same idea keyed by (item, time-to-resolution bucket) — where we win.
    horizon = horizon_bucket(market.end_date, now)
    blended, vetoed = _bucket_adjust(item_key, horizon, blended, bucket_stats)
    if vetoed:
        return Evaluation(combo, False, "weak_item_horizon", direction, blended, 0.0)

    if blended < config.COMBINATION_CONFIDENCE_FLOOR:
        return Evaluation(combo, False, "below_confidence", direction, blended, 0.0)

    # Which market outcome corresponds to the item's price going UP. Keyword matching can
    # attach a market whose YES means the item goes DOWN (e.g. "Will gold close BELOW $X?"),
    # so agents.market_interpreter sets market.yes_is_bullish and we buy the correct side.
    # Unknown (None -> e.g. no ANTHROPIC_API_KEY) keeps the historical assumption YES==up,
    # which reproduces the previous YES/NO + edge math exactly.
    yes_is_bullish = market.yes_is_bullish is not False
    if direction == "bullish":
        side = "YES" if yes_is_bullish else "NO"
    else:
        side = "NO" if yes_is_bullish else "YES"

    # Guard/edge use the price of the side we'd actually buy: if it already costs > 0.85
    # the edge is priced in; otherwise edge scales with the remaining distance to 1.0.
    price = market.yes_price if side == "YES" else market.no_price
    if price > 0.85:
        return Evaluation(combo, False, "priced_in", direction, blended, 0.0)
    if price < config.EDGE_PRICE_FLOOR:
        # Deep out-of-money longshot — direction alone doesn't justify a far strike; skip it.
        return Evaluation(combo, False, "too_cheap", direction, blended, 0.0)

    # STRIKE-AWARE EDGE: edge = (our probability the side wins) - (its price). Our probability
    # is the market's implied price nudged in our favor in log-odds space, so the edge is the
    # expected mispricing — it peaks on near-money markets (where a directional read actually
    # moves the odds) and shrinks toward the extremes. No cheap-contract bias.
    p_ours = shifted_probability(price, blended)
    edge = round(p_ours - price, 4)

    # Slippage-aware: haircut the edge by the market's implied bid/ask spread (round-trip book
    # cost = yes_ask + no_ask - 1), so wide-spread markets need more raw edge to clear the bar.
    if config.SLIPPAGE_AWARE:
        spread = max(0.0, round(market.yes_price + market.no_price - 1.0, 4))
        edge = round(edge - spread, 4)

    # Risk rule: no new entry right before a high-impact event unless confidence is high.
    if _calendar_blackout(signals) and blended < config.CALENDAR_BLACKOUT_CONF:
        return Evaluation(combo, False, "calendar_blackout", direction, blended, edge)

    if edge < config.EDGE_THRESHOLD:
        return Evaluation(combo, False, "below_edge", direction, blended, edge)

    reasoning = "; ".join(
        f"{s.signal_type}:{s.direction}({s.confidence:.2f})" for s in combo_sigs
    )
    candidate = EdgeCandidate(
        tracked_item=item_key, market=market, combination=combo, direction=direction,
        side=side, blended_confidence=blended, edge=edge,
        bet_amount=size_position(edge), num_signals=len(combo_sigs), reasoning=reasoning,
        entry_price=price, horizon=horizon,
    )
    return Evaluation(combo, True, "fired", direction, blended, edge, candidate)


def dedup_rank_key(c: EdgeCandidate) -> tuple:
    """Ranking for choosing ONE trade when several combinations fire on the same market:
    most agreeing signals, then highest confidence, then prefer the combination that
    excludes buzz (the designated lowest-weight signal). Deterministic."""
    return (c.num_signals, c.blended_confidence, 1 if c.excludes_buzz else 0)


def pick_one(candidates: list[EdgeCandidate]) -> EdgeCandidate | None:
    """Dedup: exactly one trade per market, never stacked."""
    if not candidates:
        return None
    return max(candidates, key=dedup_rank_key)
