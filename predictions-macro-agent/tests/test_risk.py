"""Risk/sizing rules: real-support requirement + capital-aware sizing (offline)."""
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


def test_zero_confidence_support_is_rejected():
    # buzz agrees in direction but at 0.00 confidence -> not real support -> no edge.
    signals = {"quant": _sig("quant", "bullish", 0.9), "buzz": _sig("buzz", "bullish", 0.0)}
    ev = edge.evaluate_combination("gold", ("quant", "buzz"), signals, _market(0.5))
    assert not ev.fired and ev.reason == "no_support"


def test_real_support_fires():
    signals = {"quant": _sig("quant", "bullish", 0.7), "sentiment": _sig("sentiment", "bullish", 0.6)}
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, _market(0.5))
    assert ev.fired, ev.reason


def test_size_for_capital_respects_budget_and_caps():
    # Never exceeds the available budget...
    assert edge.size_for_capital(0.9, budget=3.0) <= 3.0
    # ...nor the per-trade cap (MAX_TRADE_FRACTION of bankroll, and MAX_BET_USD).
    big = edge.size_for_capital(0.9, budget=10_000)
    assert big <= config.BANKROLL_USD * config.MAX_TRADE_FRACTION + 1e-9
    assert big <= config.MAX_BET_USD
    # Below the minimum bet -> 0 (don't place dust trades).
    assert edge.size_for_capital(0.01, budget=0.5) == 0.0


def test_deep_out_of_money_longshot_rejected():
    # A 5¢ YES contract (below the price floor) is a longshot -> too_cheap, no trade.
    signals = {"quant": _sig("quant", "bullish", 0.9), "sentiment": _sig("sentiment", "bullish", 0.8)}
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, _market(0.05))
    assert not ev.fired and ev.reason == "too_cheap"
    # A near-money 45¢ contract still fires.
    assert edge.evaluate_combination("gold", ("quant", "sentiment"), signals, _market(0.45)).fired


def test_strike_aware_edge_peaks_near_money():
    # Same signals across strikes: the near-money edge must BEAT the cheap and the rich extreme
    # (the old blended*(1-price) formula did the opposite — it rewarded cheap longshots).
    signals = {"quant": _sig("quant", "bullish", 0.8), "sentiment": _sig("sentiment", "bullish", 0.7)}
    e = lambda yes: edge.evaluate_combination("gold", ("quant", "sentiment"), signals, _market(yes)).edge
    near, cheap, rich = e(0.45), e(0.20), e(0.80)
    assert near > cheap, (near, cheap)   # no longshot bias
    assert near > rich, (near, rich)
