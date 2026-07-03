"""Live execution records the ACTUAL Kalshi fill (create-order v2 response), offline."""
from __future__ import annotations

import executor
from edge import EdgeCandidate
from shared.markets import Market


def _cand(side: str, entry: float, bet: float) -> EdgeCandidate:
    m = Market(condition_id="T", question="q", yes_price=0.60, no_price=0.40,
               volume=1, end_date="", active=True, tokens=[])
    return EdgeCandidate(
        tracked_item="gold", market=m, combination=("quant", "sentiment"),
        direction="bullish", side=side, blended_confidence=0.7, edge=0.2,
        bet_amount=bet, num_signals=2, reasoning="", entry_price=entry)


def _capture_log(monkeypatch) -> dict:
    captured: dict = {}
    monkeypatch.setattr(executor.logger, "log_trade",
                        lambda **k: captured.update(k) or 1)
    return captured


def test_live_records_actual_yes_fill(monkeypatch):
    monkeypatch.setattr("shared.kalshi.place_order",
                        lambda **k: {"order_id": "o1", "fill_count": "10.00",
                                     "average_fill_price": "0.5000"})
    captured = _capture_log(monkeypatch)
    res = executor._execute_live(_cand("YES", entry=0.60, bet=12.0))
    assert res["status"] == "executed" and res["order_id"] == "o1"
    # Simulated 0.60 entry replaced by the real 0.50 VWAP; committed = 10 * 0.50.
    assert captured["entry_price"] == 0.50
    assert captured["amount_usd"] == 5.00


def test_live_no_side_converts_from_yes_denominated_fill(monkeypatch):
    # average_fill_price is YES-denominated; a NO fill at YES 0.55 == NO price 0.45.
    monkeypatch.setattr("shared.kalshi.place_order",
                        lambda **k: {"order_id": "o2", "fill_count": "10.00",
                                     "average_fill_price": "0.5500"})
    captured = _capture_log(monkeypatch)
    executor._execute_live(_cand("NO", entry=0.45, bet=9.0))
    assert captured["entry_price"] == 0.45
    assert captured["amount_usd"] == 4.50


def test_live_unfilled_ioc_records_no_position(monkeypatch):
    monkeypatch.setattr("shared.kalshi.place_order",
                        lambda **k: {"order_id": "o3", "fill_count": "0.00"})
    captured = _capture_log(monkeypatch)
    res = executor._execute_live(_cand("YES", entry=0.60, bet=12.0))
    assert res["status"] == "unfilled"
    assert captured["status"] == "unfilled"


def test_live_order_failure(monkeypatch):
    monkeypatch.setattr("shared.kalshi.place_order", lambda **k: None)
    captured = _capture_log(monkeypatch)
    res = executor._execute_live(_cand("YES", entry=0.60, bet=12.0))
    assert res["status"] == "error_order_failed"
