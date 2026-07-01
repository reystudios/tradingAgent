"""Calendar agent — unavailable without a key, neutral direction, blackout metadata."""
from __future__ import annotations

import json

import config
from agents import calendar_agent


def test_calendar_unavailable_without_key(monkeypatch):
    monkeypatch.setattr(config, "FMP_API_KEY", "")
    assert calendar_agent.read_calendar(config.get_item("gold")) is None


def test_calendar_signal_is_neutral_with_impact(monkeypatch):
    monkeypatch.setattr(config, "FMP_API_KEY", "fake")
    monkeypatch.setattr(calendar_agent, "_upcoming_macro",
                        lambda country, now: [{"event": "FOMC Rate Decision",
                                               "impact": "High", "hours": 6.0}])
    monkeypatch.setattr(calendar_agent, "_upcoming_earnings", lambda sym, now: [])
    sig = calendar_agent.read_calendar(config.get_item("gold"))
    assert sig.direction == "neutral"          # calendar never votes direction
    assert sig.confidence > 0                   # impact-weighted
    meta = json.loads(sig.detail)
    assert meta["nearest"]["event"] == "FOMC Rate Decision"
    assert meta["high_impact_soon"] is True     # 6h <= blackout window


def test_calendar_no_events_is_neutral_zero(monkeypatch):
    monkeypatch.setattr(config, "FMP_API_KEY", "fake")
    monkeypatch.setattr(calendar_agent, "_upcoming_macro", lambda country, now: [])
    monkeypatch.setattr(calendar_agent, "_upcoming_earnings", lambda sym, now: [])
    sig = calendar_agent.read_calendar(config.get_item("gold"))
    assert sig.direction == "neutral"
    assert sig.confidence == 0.0
