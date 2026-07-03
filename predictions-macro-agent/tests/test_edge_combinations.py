"""
Tests for the master agent's combination rules — the heart of the design.

Covers the four cases the build plan requires:
  - quant missing            -> no edge
  - quant + 1 other agreeing -> edge
  - quant + others disagree   -> no edge
  - many combos on one market -> exactly one trade

Plus the hard invariant: enumerate_combinations NEVER emits a combination that excludes
quant, and never a single-signal combination.
"""
from __future__ import annotations

import itertools

import config
import edge
import master_agent
from shared.markets import Market
from shared.models import Signal


def _market(yes_price: float = 0.5) -> Market:
    return Market(
        condition_id="cond_test", question="Will X close above Y?",
        yes_price=yes_price, no_price=1 - yes_price, volume=50_000,
        end_date="2026-12-31", active=True,
        tokens=[{"token_id": "t1", "outcome": "Yes"},
                {"token_id": "t2", "outcome": "No"}],
    )


def _sig(stype: str, direction: str, conf: float) -> Signal:
    return Signal("gold", stype, direction, conf, detail="{}" if stype == "calendar" else "x")


# ------------------------------------------------------ invariant: quant always present
def test_enumerate_always_includes_quant_and_min_two():
    all_types = {"quant", "sentiment", "buzz", "calendar"}
    # Try every subset of available signal types.
    for r in range(len(all_types) + 1):
        for subset in itertools.combinations(sorted(all_types), r):
            available = set(subset)
            combos = edge.enumerate_combinations(available)
            for combo in combos:
                assert "quant" in combo, f"combo without quant: {combo}"
                assert len(combo) >= 2, f"single-signal combo: {combo}"
                assert set(combo).issubset(available)
            if "quant" not in available:
                assert combos == [], f"combos generated without quant: {combos}"


def test_no_combination_of_only_non_quant_signals():
    # sentiment+buzz+calendar available but NO quant -> nothing, ever.
    assert edge.enumerate_combinations({"sentiment", "buzz", "calendar"}) == []


def test_quant_only_produces_no_combination():
    # A single signal must never trade.
    assert edge.enumerate_combinations({"quant"}) == []


# ------------------------------------------------------ case 1: quant missing -> no edge
def test_quant_missing_no_edge():
    signals = {"sentiment": _sig("sentiment", "bullish", 0.9),
               "buzz": _sig("buzz", "bullish", 0.6)}
    combos = edge.enumerate_combinations(set(signals))
    assert combos == []
    # And evaluate_combination guards too.
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, _market())
    assert not ev.fired and ev.reason == "no_quant"


# ------------------------------------------------------ case 2: quant + 1 agreeing -> edge
def test_quant_plus_agreeing_fires():
    signals = {"quant": _sig("quant", "bullish", 0.8),
               "sentiment": _sig("sentiment", "bullish", 0.7)}
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, _market(0.5))
    assert ev.fired, ev.reason
    assert ev.candidate.side == "YES"
    assert ev.blended_confidence >= config.COMBINATION_CONFIDENCE_FLOOR
    assert ev.edge >= config.EDGE_THRESHOLD


# ----------------------------------------- market interpreter: buy the correct side
def test_yes_is_bullish_flips_side():
    """When the interpreter marks a market YES==price-DOWN, a bullish item must buy NO
    (and a bearish item YES). Default (None) keeps the historical YES==bullish mapping."""
    signals = {"quant": _sig("quant", "bullish", 0.8),
               "sentiment": _sig("sentiment", "bullish", 0.7)}

    # Normal market (YES == item up): bullish -> YES.
    normal = _market(0.5)
    assert edge.evaluate_combination("gold", ("quant", "sentiment"), signals,
                                     normal).candidate.side == "YES"

    # Inverted market (YES == item down): bullish -> NO.
    inverted = _market(0.5)
    inverted.yes_is_bullish = False
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, inverted)
    assert ev.fired, ev.reason
    assert ev.candidate.side == "NO"


def test_non_price_market_rejected_not_dropped():
    """A market the interpreter marked applies=False is rejected with a visible reason,
    not silently dropped."""
    signals = {"quant": _sig("quant", "bullish", 0.8),
               "sentiment": _sig("sentiment", "bullish", 0.7)}
    m = _market(0.5)
    m.applies = False
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, m)
    assert not ev.fired and ev.reason == "not_price_market"


def test_bearish_on_inverted_market_buys_yes():
    signals = {"quant": _sig("quant", "bearish", 0.8),
               "sentiment": _sig("sentiment", "bearish", 0.7)}
    inverted = _market(0.5)
    inverted.yes_is_bullish = False
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, inverted)
    assert ev.fired, ev.reason
    assert ev.candidate.side == "YES"


# ------------------------------------------------------ case 3: disagreement -> no edge
def test_quant_plus_disagreeing_no_edge():
    signals = {"quant": _sig("quant", "bullish", 0.8),
               "sentiment": _sig("sentiment", "bearish", 0.9)}
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, _market())
    assert not ev.fired and ev.reason == "disagreement"


def test_quant_neutral_no_edge():
    signals = {"quant": _sig("quant", "neutral", 0.0),
               "sentiment": _sig("sentiment", "bullish", 0.9)}
    ev = edge.evaluate_combination("gold", ("quant", "sentiment"), signals, _market())
    assert not ev.fired and ev.reason == "quant_neutral"


# ------------------------------------------------------ buzz can't dominate
def test_buzz_weight_is_smallest():
    w = config.SIGNAL_WEIGHTS
    assert w["buzz"] < w["quant"]
    assert w["buzz"] <= min(w["sentiment"], w["calendar"])


# ------------------------------------------------------ case 4: dedup -> exactly one trade
def test_multiple_combinations_one_trade(monkeypatch):
    """quant+sentiment+buzz all bullish -> 3 combinations fire on the same market,
    but run_cycle must take exactly ONE trade."""
    item = config.get_item("gold")
    market = _market(0.5)
    signals = {
        "quant": _sig("quant", "bullish", 0.8),
        "sentiment": _sig("sentiment", "bullish", 0.7),
        "buzz": _sig("buzz", "bullish", 0.6),
    }

    executed = _patch_cycle_io(monkeypatch, item, [market], signals)

    trades = master_agent.run_cycle([item])

    # 3 quant-anchored combos would fire, but exactly one trade is taken on the market.
    assert len(executed) == 1, f"expected 1 trade, got {len(executed)}"
    assert len(trades) == 1
    # And it should be the richest combination (most signals), per dedup ranking.
    assert executed[0].num_signals == 3


def _patch_cycle_io(monkeypatch, item, markets, signals, open_market_ids=()):
    """Standard offline harness for run_cycle: fake market fetch/signal bus, no-op DB writes."""
    monkeypatch.setattr(master_agent.market_mod, "get_markets_for_watchlist",
                        lambda items: {item.key: markets})
    monkeypatch.setattr(master_agent.signal_bus, "read_fresh", lambda key: signals)
    monkeypatch.setattr(master_agent.logger, "log_combination", lambda *a, **k: 0)
    monkeypatch.setattr(master_agent.logger, "heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(master_agent.logger, "record_market_prices", lambda *a, **k: None)
    monkeypatch.setattr(master_agent.logger, "count_open_positions", lambda *a, **k: 0)
    monkeypatch.setattr(master_agent.logger, "get_open_exposure", lambda: 0.0)
    monkeypatch.setattr(master_agent.logger, "get_realized_pnl", lambda: 0.0)
    monkeypatch.setattr(master_agent.logger, "get_exposure_by_item", lambda: {})
    monkeypatch.setattr(master_agent.logger, "get_calibration_by_combination", lambda: {})
    monkeypatch.setattr(master_agent.logger, "get_calibration_by_bucket", lambda: {})
    monkeypatch.setattr(master_agent.logger, "open_market_ids", lambda: list(open_market_ids))
    monkeypatch.setattr(master_agent.logger, "recently_traded_markets", lambda s: set())
    monkeypatch.setattr(master_agent.position_manager, "manage_open_positions",
                        lambda pm: [])
    executed: list = []
    monkeypatch.setattr(master_agent.executor, "execute_edge",
                        lambda cand: executed.append(cand) or {"status": "dry_run",
                        "side": cand.side, "amount": cand.bet_amount,
                        "market": cand.market.question,
                        "combination": edge.combo_label(cand.combination)})
    return executed


def _strike_market(ticker: str, yes: float) -> Market:
    m = _market(yes)
    m.condition_id = ticker
    return m


def test_one_trade_per_event_ladder(monkeypatch):
    """Two strikes of the SAME event (e.g. the silver monthly ladder) both fire -> only the
    better one trades; strikes on one ladder settle off the same close, so holding several
    is one stacked bet."""
    item = config.get_item("silver")
    ladder = [_strike_market("KXSILVERMON-26JUL3117-T62.99", 0.50),
              _strike_market("KXSILVERMON-26JUL3117-T63.99", 0.42)]
    signals = {"quant": _sig("quant", "bullish", 0.8),
               "sentiment": _sig("sentiment", "bullish", 0.7)}
    monkeypatch.setattr(config, "MAX_TRADES_PER_ITEM_PER_CYCLE", 5)
    executed = _patch_cycle_io(monkeypatch, item, ladder, signals)

    master_agent.run_cycle([item])
    assert len(executed) == 1, [c.market.condition_id for c in executed]


def test_open_position_blocks_same_event(monkeypatch):
    """Already holding a strike on an event ladder -> no new entry on any other strike."""
    item = config.get_item("silver")
    markets = [_strike_market("KXSILVERMON-26JUL3117-T63.99", 0.42)]
    signals = {"quant": _sig("quant", "bullish", 0.8),
               "sentiment": _sig("sentiment", "bullish", 0.7)}
    executed = _patch_cycle_io(monkeypatch, item, markets, signals,
                               open_market_ids=["KXSILVERMON-26JUL3117-T62.99"])

    master_agent.run_cycle([item])
    assert executed == []


def test_item_skipped_when_no_fresh_quant(monkeypatch):
    """No fresh quant -> item produces no trade even with strong other signals."""
    item = config.get_item("gold")
    market = _market(0.5)
    signals = {"sentiment": _sig("sentiment", "bullish", 0.95),
               "buzz": _sig("buzz", "bullish", 0.6)}

    executed = _patch_cycle_io(monkeypatch, item, [market], signals)

    trades = master_agent.run_cycle([item])
    assert executed == []
    assert trades == []
