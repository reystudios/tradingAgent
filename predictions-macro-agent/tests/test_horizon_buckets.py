"""Horizon-aware learning + event-ladder dedup (offline, pure logic)."""
from __future__ import annotations

from datetime import datetime, timezone

import config
import edge
from shared.markets import Market
from shared.models import Signal

NOW = datetime(2026, 7, 3, 12, 0, tzinfo=timezone.utc)


def _market(yes: float = 0.5, end: str = "2026-07-04T17:00:00Z") -> Market:
    return Market(condition_id="KXTEST-26JUL0417-T100", question="Will X close above Y?",
                  yes_price=yes, no_price=1 - yes, volume=1000, end_date=end,
                  active=True, tokens=[])


def _sig(t: str, d: str, c: float) -> Signal:
    return Signal("gold", t, d, c, detail="{}" if t == "calendar" else "x")


# ------------------------------------------------------------------ event_key
def test_event_key_strips_strike():
    assert edge.event_key("KXSILVERMON-26JUL3117-T63.99") == "KXSILVERMON-26JUL3117"
    assert edge.event_key("KXSILVERMON-26JUL3117-T67.99") == "KXSILVERMON-26JUL3117"
    assert edge.event_key("KXBTCD-26JUL0317-T61499.99") == "KXBTCD-26JUL0317"


def test_event_key_degrades_gracefully():
    assert edge.event_key("NODASH") == "NODASH"
    assert edge.event_key("") == ""
    # A strikeless yes/no market (SERIES-EVENT, no strike segment) is its own event —
    # it must NOT collapse to the bare series root and block the whole series.
    assert edge.event_key("KXBTCD-26JUL0317") == "KXBTCD-26JUL0317"


# ------------------------------------------------------------------ horizon_bucket
def test_horizon_buckets():
    assert edge.horizon_bucket("2026-07-04T17:00:00Z", NOW) == "daily"
    assert edge.horizon_bucket("2026-07-09T17:00:00Z", NOW) == "weekly"
    assert edge.horizon_bucket("2026-07-31T17:00:00Z", NOW) == "monthly"
    assert edge.horizon_bucket("", NOW) == ""
    assert edge.horizon_bucket("not-a-date", NOW) == ""


# ------------------------------------------------------------------ bucket calibration
def _signals():
    return {"quant": _sig("quant", "bullish", 0.8),
            "sentiment": _sig("sentiment", "bullish", 0.7)}


def test_bucket_below_min_samples_is_neutral():
    stats = {"gold|daily": {"total": config.HORIZON_MIN_SAMPLES - 1, "wins": 0, "accuracy": 0.0}}
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), _signals(),
                                   _market(), bucket_stats=stats, now=NOW)
    assert ev.fired, ev.reason           # too little data -> no veto, keep building a record


def test_proven_poor_bucket_is_vetoed():
    n = config.HORIZON_MIN_SAMPLES
    stats = {"gold|daily": {"total": n, "wins": 0,
                            "accuracy": config.HORIZON_ACCURACY_FLOOR - 5}}
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), _signals(),
                                   _market(), bucket_stats=stats, now=NOW)
    assert not ev.fired and ev.reason == "weak_item_horizon"


def test_bucket_veto_only_hits_its_own_bucket():
    # A losing MONTHLY record must not veto a DAILY market on the same item.
    n = config.HORIZON_MIN_SAMPLES
    stats = {"gold|monthly": {"total": n, "wins": 0, "accuracy": 0.0}}
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), _signals(),
                                   _market(end="2026-07-04T17:00:00Z"),
                                   bucket_stats=stats, now=NOW)
    assert ev.fired, ev.reason
    ev_m = edge.evaluate_combination("gold", ("quant", "sentiment"), _signals(),
                                     _market(end="2026-07-31T17:00:00Z"),
                                     bucket_stats=stats, now=NOW)
    assert not ev_m.fired and ev_m.reason == "weak_item_horizon"


def test_winning_bucket_boosts_confidence():
    n = config.HORIZON_MIN_SAMPLES
    good = {"gold|daily": {"total": n, "wins": n, "accuracy": 100.0}}
    ev_plain = edge.evaluate_combination("gold", ("quant", "sentiment"), _signals(),
                                         _market(), now=NOW)
    ev_boost = edge.evaluate_combination("gold", ("quant", "sentiment"), _signals(),
                                         _market(), bucket_stats=good, now=NOW)
    assert ev_boost.blended_confidence > ev_plain.blended_confidence


def test_candidate_carries_horizon():
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), _signals(),
                                   _market(end="2026-07-31T17:00:00Z"), now=NOW)
    assert ev.fired and ev.candidate.horizon == "monthly"
