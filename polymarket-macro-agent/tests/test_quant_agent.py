"""Quant agent — momentum math + graceful fetch failure (no network in tests)."""
from __future__ import annotations

import config
from agents import quant_agent


def test_momentum_bullish():
    closes = [100.0] * 10 + [i for i in range(100, 120)]  # rising tail
    direction, conf, pct = quant_agent.compute_momentum(closes, config.QUANT_MOMENTUM_LOOKBACK)
    assert direction == "bullish"
    assert 0 < conf <= 1
    assert pct > 0


def test_momentum_bearish():
    closes = list(range(120, 100, -1))  # strictly falling
    direction, conf, pct = quant_agent.compute_momentum(closes, 10)
    assert direction == "bearish"
    assert pct < 0


def test_momentum_flat_is_neutral():
    closes = [100.0] * 30
    direction, conf, pct = quant_agent.compute_momentum(closes, 20)
    assert direction == "neutral"
    assert conf == 0.0


def test_momentum_insufficient_data():
    assert quant_agent.compute_momentum([100.0], 20) == ("neutral", 0.0, 0.0)


def test_read_quant_returns_none_on_fetch_failure(monkeypatch):
    def boom(item):
        raise RuntimeError("network down")
    monkeypatch.setattr(quant_agent, "_closes_for", boom)
    assert quant_agent.read_quant(config.get_item("gold")) is None
