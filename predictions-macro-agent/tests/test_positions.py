"""Exit logic (take-profit / stop-loss) + slippage-aware edge (offline)."""
from __future__ import annotations

import config
import edge
import position_manager as pm
from shared.markets import Market
from shared.models import Signal


def _trade(entry: float = 0.5) -> dict:
    return {"id": 1, "market_id": "m", "tracked_item": "btc", "side": "YES", "amount_usd": 10.0,
            "entry_price": entry, "combination": "quant+sentiment", "direction": "bullish",
            "blended_confidence": 0.6}


def _patch(monkeypatch, trades):
    outs, cals = [], []
    monkeypatch.setattr(pm.logger, "get_unresolved_trades", lambda limit=1000: trades)
    monkeypatch.setattr(pm.logger, "log_outcome", lambda *a, **k: outs.append((a, k)) or 1)
    monkeypatch.setattr(pm.logger, "log_calibration", lambda *a, **k: cals.append((a, k)) or 1)
    monkeypatch.setattr(pm.signal_bus, "read_fresh", lambda item: {})   # no signal-flip in tests
    return outs, cals


def test_take_profit_closes_and_books_gain(monkeypatch):
    outs, cals = _patch(monkeypatch, [_trade(0.5)])
    closed = pm.manage_open_positions({"m": 0.80})  # YES 0.5 -> 0.80 = +60% >= take-profit
    assert len(closed) == 1 and closed[0]["reason"] == "take_profit" and closed[0]["pnl"] > 0
    assert len(outs) == 1 and len(cals) == 1


def test_stop_loss_closes_and_books_loss(monkeypatch):
    _patch(monkeypatch, [_trade(0.5)])
    closed = pm.manage_open_positions({"m": 0.30})  # YES 0.5 -> 0.30 = -40% <= -stop-loss
    assert len(closed) == 1 and closed[0]["reason"] == "stop_loss" and closed[0]["pnl"] < 0


def test_holds_within_bands(monkeypatch):
    _patch(monkeypatch, [_trade(0.5)])
    assert pm.manage_open_positions({"m": 0.55}) == []   # +10% -> neither TP nor SL


def test_missing_price_is_skipped(monkeypatch):
    _patch(monkeypatch, [_trade(0.5)])
    assert pm.manage_open_positions({}) == []


def _sig(t, d, c):
    return Signal("gold", t, d, c, "x")


def test_slippage_haircut_reduces_edge():
    signals = {"quant": _sig("quant", "bullish", 0.8), "sentiment": _sig("sentiment", "bullish", 0.7)}
    combo = ("quant", "sentiment")
    tight = edge.evaluate_combination("gold", combo,
                                      signals, Market("c", "q", 0.5, 0.5, 1, "", True, []))
    wide = edge.evaluate_combination("gold", combo,
                                     signals, Market("c", "q", 0.5, 0.6, 1, "", True, []))  # 0.1 spread
    assert tight.fired                                   # tight book clears the bar
    assert wide.edge < tight.edge                        # the spread is haircut off the edge
    assert abs((tight.edge - wide.edge) - 0.1) < 1e-6
