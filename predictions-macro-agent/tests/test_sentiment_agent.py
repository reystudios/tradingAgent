"""Sentiment agent — aggregation + graceful degradation without an API key."""
from __future__ import annotations

import config
from agents import sentiment_agent


def test_classify_neutral_without_api_key(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    out = sentiment_agent.classify_headline("Gold soars to record high", config.get_item("gold"), "test")
    assert out["direction"] == "neutral"
    assert out["materiality"] == 0.0


def test_read_sentiment_no_headlines_is_neutral(monkeypatch):
    monkeypatch.setattr(sentiment_agent, "_relevant_headlines", lambda item, **k: [])
    sig = sentiment_agent.read_sentiment(config.get_item("gold"))
    assert sig.direction == "neutral"
    assert sig.confidence == 0.0
    assert sig.signal_type == "sentiment"


def test_read_sentiment_aggregates_bullish(monkeypatch):
    monkeypatch.setattr(sentiment_agent, "_relevant_headlines",
                        lambda item, **k: [{"title": "h1", "source": "s"},
                                           {"title": "h2", "source": "s"}])
    # read_sentiment now classifies the whole batch in one call.
    monkeypatch.setattr(sentiment_agent, "classify_headlines",
                        lambda headlines, item: [{"direction": "bullish", "materiality": 0.8,
                                                  "reasoning": "strong"} for _ in headlines])
    sig = sentiment_agent.read_sentiment(config.get_item("gold"))
    assert sig.direction == "bullish"
    assert sig.confidence > 0
