"""Buzz agent — confidence is capped (can't dominate) and degrades gracefully."""
from __future__ import annotations

import config
from agents import buzz_agent


def test_buzz_neutral_when_no_source(monkeypatch):
    monkeypatch.setattr(buzz_agent, "_trends_accel", lambda term: None)
    monkeypatch.setattr(buzz_agent, "_stocktwits_sentiment", lambda sym: None)
    sig = buzz_agent.read_buzz(config.get_item("btc"))
    assert sig.direction == "neutral"
    assert sig.confidence == 0.0


def test_buzz_confidence_capped(monkeypatch):
    # Enormous acceleration + strong bullish tags must still be capped.
    monkeypatch.setattr(buzz_agent, "_trends_accel",
                        lambda term: (5.0, "huge spike"))
    monkeypatch.setattr(buzz_agent, "_stocktwits_sentiment",
                        lambda sym: (100, 90, 5))
    sig = buzz_agent.read_buzz(config.get_item("btc"))
    assert sig.direction == "bullish"
    assert sig.confidence <= buzz_agent.BUZZ_MAX_CONFIDENCE
    # And below quant's weight-normalised reach — buzz is supplementary.
    assert sig.confidence < 1.0


def test_buzz_direction_from_stocktwits(monkeypatch):
    monkeypatch.setattr(buzz_agent, "_trends_accel", lambda term: (0.3, "up"))
    monkeypatch.setattr(buzz_agent, "_stocktwits_sentiment", lambda sym: (50, 5, 40))
    sig = buzz_agent.read_buzz(config.get_item("btc"))
    assert sig.direction == "bearish"
