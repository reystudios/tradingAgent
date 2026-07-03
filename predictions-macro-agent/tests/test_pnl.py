"""Precise paper-PnL accounting: entry price recorded per side, settled against the winner."""
from __future__ import annotations

import calibrator
import edge
from shared import orderbook
from shared.markets import Market
from shared.models import Signal


def _market(yes: float, no: float) -> Market:
    return Market(condition_id="c", question="Will X close above Y?",
                  yes_price=yes, no_price=no, volume=50_000, end_date="2026-12-31",
                  active=True, tokens=[{"token_id": "t1", "outcome": "Yes"},
                                       {"token_id": "t2", "outcome": "No"}])


def _sigs(direction: str):
    return {"quant": Signal("gold", "quant", direction, 0.8, "x"),
            "sentiment": Signal("gold", "sentiment", direction, 0.7, "x")}


def test_candidate_entry_price_is_side_price():
    # Distinct yes/no prices so YES vs NO entry is unambiguous.
    m = _market(yes=0.60, no=0.40)
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), _sigs("bullish"), m)
    assert ev.fired, ev.reason
    assert ev.candidate.side == "YES"
    assert ev.candidate.entry_price == 0.60          # paid the YES price

    # Inverted market: bullish item buys NO -> entry price is the NO price, not 1-yes.
    m2 = _market(yes=0.60, no=0.40)
    m2.yes_is_bullish = False
    ev2 = edge.evaluate_combination("gold", ("quant", "sentiment"), _sigs("bullish"), m2)
    assert ev2.candidate.side == "NO"
    assert ev2.candidate.entry_price == 0.40          # paid the NO price, not 1-0.60


def test_paper_pnl_uses_actual_fill_price_net_of_fees():
    # NO bought at 0.40, $10 stake, NO wins -> 25 shares -> +$15 gross, minus $0.42 entry fee.
    assert calibrator._paper_pnl("NO", 0.40, 10.0, yes_won=False) == ("win", 14.58)
    # NO loses -> lose the stake plus the entry fee.
    assert calibrator._paper_pnl("NO", 0.40, 10.0, yes_won=True) == ("loss", -10.42)
    # YES at 0.25, $10, YES wins -> 40 shares -> +$30 gross, minus $0.53 entry fee.
    assert calibrator._paper_pnl("YES", 0.25, 10.0, yes_won=True) == ("win", 29.47)


def test_vwap_walks_cheapest_asks_first():
    # Kalshi books quote OPPOSITE-side bids as [price_dollars, count_fp]; the fill price is
    # the reciprocal ask (ask = 1 - bid). Bids below yield asks 0.50/0.55/0.60 (arbitrary
    # order); buying $10 fills 0.50 (size 10 -> $5) then 0.55.
    bids = [["0.40", "100"],   # -> ask 0.60
            ["0.50", "10"],    # -> ask 0.50
            ["0.45", "20"]]    # -> ask 0.55
    price, filled = orderbook.vwap_buy(bids, 10.0)
    assert filled == 10.0
    # shares = 10 + 5/0.55 = 19.0909 ; vwap = 10 / 19.0909
    assert round(price, 4) == 0.5238


def test_vwap_empty_book_returns_zero():
    assert orderbook.vwap_buy([], 10.0) == (0.0, 0.0)


def test_simulated_fill_falls_back_without_token():
    # No ticker / zero stake / bad side -> caller's mid, no network.
    assert orderbook.simulated_fill_price("", "YES", 10.0, fallback=0.42) == 0.42
    assert orderbook.simulated_fill_price("tok", "YES", 0.0, fallback=0.42) == 0.42
    assert orderbook.simulated_fill_price("tok", "BAD", 10.0, fallback=0.42) == 0.42
