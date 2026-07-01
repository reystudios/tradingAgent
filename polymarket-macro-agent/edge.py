"""
Combination evaluation + position sizing used by the master agent.

size_position() is PORTED VERBATIM from polymarket-pipeline/edge.py (quarter-Kelly,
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
from dataclasses import dataclass, field

import config
from shared.markets import Market
from shared.models import Signal

OPTIONAL_SIGNALS = ("sentiment", "buzz", "calendar")


# ------------------------------------------------------------------ sizing (PORTED)
def size_position(edge: float) -> float:
    """Quarter-Kelly position sizing. Capped at MAX_BET_USD.
    Ported verbatim from polymarket-pipeline/edge.py."""
    fraction = edge * 0.25
    bankroll = config.DAILY_LOSS_LIMIT_USD * 10
    raw_size = bankroll * fraction
    return min(max(round(raw_size, 2), 1.0), config.MAX_BET_USD)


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


def evaluate_combination(
    item_key: str,
    combo: tuple[str, ...],
    signals: dict[str, Signal],
    market: Market,
) -> Evaluation:
    """Evaluate one combination against one market. Always returns an Evaluation with a
    reason so the master agent can log every rejection (missing quant, disagreement,
    below threshold, priced-in, calendar blackout)."""
    quant = signals.get("quant")
    if quant is None:
        return Evaluation(combo, False, "no_quant", "neutral", 0.0, 0.0)
    if not _is_directional(quant):
        return Evaluation(combo, False, "quant_neutral", "neutral", 0.0, 0.0)

    combo_sigs = [signals[t] for t in combo]
    directional = [s for s in combo_sigs if _is_directional(s)]
    if len({s.direction for s in directional}) > 1:
        return Evaluation(combo, False, "disagreement", quant.direction, 0.0, 0.0)

    direction = quant.direction
    weights = config.SIGNAL_WEIGHTS
    den = sum(weights[s.signal_type] for s in combo_sigs)
    num = sum(weights[s.signal_type] * s.confidence for s in combo_sigs)
    blended = round(num / den, 4) if den else 0.0

    if blended < config.COMBINATION_CONFIDENCE_FLOOR:
        return Evaluation(combo, False, "below_confidence", direction, blended, 0.0)

    price = market.yes_price
    if direction == "bullish":
        side = "YES"
        if price > 0.85:
            return Evaluation(combo, False, "priced_in", direction, blended, 0.0)
        edge = round(blended * (1.0 - price), 4)
    else:
        side = "NO"
        if price < 0.15:
            return Evaluation(combo, False, "priced_in", direction, blended, 0.0)
        edge = round(blended * price, 4)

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
