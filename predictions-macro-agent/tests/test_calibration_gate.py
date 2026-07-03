"""Calibration-aware edges: proven-poor combos vetoed, proven-good boosted (offline)."""
from __future__ import annotations

import config
import edge
from shared.markets import Market
from shared.models import Signal


def _market(yes: float = 0.5) -> Market:
    return Market(condition_id="c", question="Will X close above Y?", yes_price=yes,
                  no_price=1 - yes, volume=1000, end_date="2026-12-31", active=True, tokens=[])


def _sig(t: str, d: str, c: float) -> Signal:
    return Signal("gold", t, d, c, detail="{}" if t == "calendar" else "x")


def test_low_calibration_vetoes_a_normally_firing_combo():
    signals = {"quant": _sig("quant", "bullish", 0.8), "sentiment": _sig("sentiment", "bullish", 0.7)}
    combo = ("quant", "sentiment")
    # Enough resolved history and poor accuracy -> veto.
    stats = {"quant+sentiment": {"total": config.CALIBRATION_MIN_SAMPLES, "wins": 3, "accuracy": 33.3}}
    ev = edge.evaluate_combination("gold", combo, signals, _market(0.5), stats)
    assert not ev.fired and ev.reason == "low_calibration"


def test_insufficient_samples_is_neutral():
    signals = {"quant": _sig("quant", "bullish", 0.8), "sentiment": _sig("sentiment", "bullish", 0.7)}
    combo = ("quant", "sentiment")
    # Same poor accuracy but too few samples -> NOT gated, fires normally.
    stats = {"quant+sentiment": {"total": 5, "wins": 1, "accuracy": 20.0}}
    ev = edge.evaluate_combination("gold", combo, signals, _market(0.5), stats)
    assert ev.fired, ev.reason


def test_high_accuracy_boost_rescues_a_borderline_combo():
    # Raw blended ~0.538 -> below the 0.55 floor without calibration.
    signals = {"quant": _sig("quant", "bullish", 0.6), "sentiment": _sig("sentiment", "bullish", 0.45)}
    combo = ("quant", "sentiment")
    base = edge.evaluate_combination("gold", combo, signals, _market(0.5))
    assert not base.fired and base.reason == "below_confidence"
    # A strong track record boosts confidence over the floor -> fires.
    stats = {"quant+sentiment": {"total": 30, "wins": 27, "accuracy": 90.0}}
    ev = edge.evaluate_combination("gold", combo, signals, _market(0.5), stats)
    assert ev.fired, ev.reason
    assert ev.blended_confidence > base.blended_confidence


def test_no_stats_matches_prior_behavior():
    signals = {"quant": _sig("quant", "bullish", 0.8), "sentiment": _sig("sentiment", "bullish", 0.7)}
    combo = ("quant", "sentiment")
    assert edge.evaluate_combination("gold", combo, signals, _market(0.5)).fired
    assert edge.evaluate_combination("gold", combo, signals, _market(0.5), None).fired
