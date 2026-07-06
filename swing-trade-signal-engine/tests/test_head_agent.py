import dataclasses

import pytest

from agents.head_agent import AccountConfig, HeadAgent, MarketSnapshot, ScreenerConfig, TradeBias


def _agent(account_balance, max_risk_percent=0.02, max_position_percent=0.20) -> HeadAgent:
    account = AccountConfig(
        account_balance=account_balance,
        max_risk_percent=max_risk_percent,
        max_position_percent=max_position_percent,
    )
    return HeadAgent(account_config=account)


def _short_eligible_snapshot() -> MarketSnapshot:
    # Same shape as head_agent.demo()'s SMCI example — a real short-eligible setup.
    return MarketSnapshot(
        ticker="SMCI",
        current_price=41.64,
        average_volume=49_000_000,
        atr_percent=4.6,
        sma_20=43.10,
        sma_50=45.50,
        sma_200=38.20,
        rsi=42,
        relative_strength_vs_spy=-2.4,
        latest_volume=52_000_000,
    )


def test_position_size_capped_by_concentration_not_just_risk():
    # $200 account, tight $0.10 stop distance, cheap $13 stock (like F).
    # Risk-only sizing would allow (200*0.02)/0.10 = 40 shares = $520 position (260% of account!).
    # The 20% concentration cap must be what actually limits it.
    agent = _agent(account_balance=200.0, max_risk_percent=0.02, max_position_percent=0.20)
    shares = agent._calculate_position_size(entry=13.0, stop=12.90)

    position_value = shares * 13.0
    assert position_value <= 200.0 * 0.20 + 13.0  # within one share of the cap
    assert shares < 40  # risk-only sizing would have allowed this; must be capped lower


def test_position_size_still_respects_risk_cap_when_it_is_the_binding_constraint():
    # Wide stop distance means risk-based sizing is the binding constraint, not concentration.
    agent = _agent(account_balance=1000.0, max_risk_percent=0.02, max_position_percent=0.50)
    shares = agent._calculate_position_size(entry=50.0, stop=45.0)  # $5 risk/share

    max_dollar_risk = 1000.0 * 0.02  # $20
    assert shares * 5.0 <= max_dollar_risk + 5.0  # within one share of the risk budget


def test_position_size_zero_when_entry_price_invalid():
    agent = _agent(account_balance=500.0)
    assert agent._calculate_position_size(entry=0.0, stop=1.0) == 0
    assert agent._calculate_position_size(entry=-5.0, stop=1.0) == 0


def test_max_position_value_property():
    account = AccountConfig(account_balance=200.0, max_position_percent=0.20)
    assert account.max_position_value == 40.0


def test_allow_short_true_can_generate_short_plans():
    account = AccountConfig(account_balance=10_000.0)
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, allow_short=True)
    agent = HeadAgent(account_config=account, screener_config=screener)

    watchlist = agent.build_watchlist([_short_eligible_snapshot()], macro_context="war_escalation")

    assert any(p.bias == TradeBias.SHORT for p in watchlist)


def test_allow_short_false_never_generates_short_plans():
    # Cash accounts (e.g. Robinhood cash accounts) reject short-sell orders with
    # "Never bought shares in that Instrument" — allow_short=False must guarantee
    # build_watchlist never hands back a plan the broker would reject.
    account = AccountConfig(account_balance=10_000.0)
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, allow_short=False)
    agent = HeadAgent(account_config=account, screener_config=screener)

    watchlist = agent.build_watchlist([_short_eligible_snapshot()], macro_context="war_escalation")

    assert not any(p.bias == TradeBias.SHORT for p in watchlist)


def _long_eligible_snapshot(atr_percent=4.2) -> MarketSnapshot:
    # Same shape as head_agent.demo()'s USO example — a real long-eligible setup.
    return MarketSnapshot(
        ticker="USO",
        current_price=78.50,
        average_volume=5_000_000,
        atr_percent=atr_percent,
        sma_20=76.80,
        sma_50=74.25,
        sma_200=72.10,
        rsi=61,
        relative_strength_vs_spy=3.2,
        latest_volume=7_000_000,
    )


def test_atr_stop_distance_scales_with_atr_percent_and_multiplier():
    screener = ScreenerConfig(
        min_atr_percent=4.0, max_atr_percent=5.0, use_atr_stops=True, atr_stop_multiplier=1.5
    )
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = _long_eligible_snapshot(atr_percent=4.2)

    expected = 1.5 * (78.50 * 4.2 / 100)
    assert agent._stop_distance(snapshot) == expected


def test_fixed_stop_percent_used_when_atr_stops_disabled():
    screener = ScreenerConfig(
        min_atr_percent=4.0, max_atr_percent=5.0, use_atr_stops=False, fixed_stop_percent=0.03
    )
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = _long_eligible_snapshot()

    assert agent._stop_distance(snapshot) == 78.50 * 0.03


def test_long_plan_stop_matches_atr_formula():
    screener = ScreenerConfig(
        min_atr_percent=4.0, max_atr_percent=5.0, use_atr_stops=True, atr_stop_multiplier=2.0
    )
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = _long_eligible_snapshot(atr_percent=4.2)

    watchlist = agent.build_watchlist([snapshot], macro_context="risk_on")
    plan = next(p for p in watchlist if p.bias == TradeBias.LONG)

    expected_stop = round(snapshot.current_price - 2.0 * (snapshot.current_price * snapshot.atr_percent / 100), 2)
    assert plan.stop_loss == expected_stop


def test_long_plan_reproduces_old_fixed_3_percent_stop_when_atr_stops_disabled():
    # Regression guard: with the flag off and the old default percent, behavior
    # must exactly match what every plan produced before ATR-based stops existed.
    screener = ScreenerConfig(
        min_atr_percent=4.0, max_atr_percent=5.0, use_atr_stops=False, fixed_stop_percent=0.03
    )
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = _long_eligible_snapshot()

    watchlist = agent.build_watchlist([snapshot], macro_context="risk_on")
    plan = next(p for p in watchlist if p.bias == TradeBias.LONG)

    assert plan.stop_loss == round(snapshot.current_price * 0.97, 2)


def test_regime_filter_disabled_does_not_block_longs():
    # With use_regime_filter explicitly off, even an explicit "not in an
    # uptrend" signal must not block anything -- validated via backtest sweep
    # to default True (see CLAUDE.md), but the opt-out must still work.
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, use_regime_filter=False)
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)

    watchlist = agent.build_watchlist([_long_eligible_snapshot()], market_in_uptrend=False)

    assert any(p.bias == TradeBias.LONG for p in watchlist)


def test_regime_filter_blocks_longs_when_market_not_in_uptrend():
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, use_regime_filter=True)
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)

    watchlist = agent.build_watchlist([_long_eligible_snapshot()], market_in_uptrend=False)

    assert not any(p.bias == TradeBias.LONG for p in watchlist)


def test_regime_filter_allows_longs_when_market_in_uptrend():
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, use_regime_filter=True)
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)

    watchlist = agent.build_watchlist([_long_eligible_snapshot()], market_in_uptrend=True)

    assert any(p.bias == TradeBias.LONG for p in watchlist)


def test_regime_filter_unknown_signal_does_not_block_longs():
    # market_in_uptrend=None means "unknown" (e.g. the SPY fetch failed) --
    # must never block, same null-handling convention as every other optional
    # signal on MarketSnapshot/build_watchlist.
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, use_regime_filter=True)
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)

    watchlist = agent.build_watchlist([_long_eligible_snapshot()], market_in_uptrend=None)

    assert any(p.bias == TradeBias.LONG for p in watchlist)


def test_rsi_78_accepted_with_default_bounds():
    # RSI 78 falls within the validated 45-85 default band (widened from the
    # old hardcoded 45-70 via backtest/run_backtest.py --sweep -- see
    # CLAUDE.md "Shipped"): genuine momentum in a trend-following system,
    # not "about to reverse."
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0)
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = dataclasses.replace(_long_eligible_snapshot(), rsi=78)

    watchlist = agent.build_watchlist([snapshot], macro_context="risk_on")

    assert any(p.bias == TradeBias.LONG for p in watchlist)


def test_rsi_90_rejected_with_default_bounds():
    # RSI 90 falls outside even the widened 45-85 default band.
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0)
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = dataclasses.replace(_long_eligible_snapshot(), rsi=90)

    watchlist = agent.build_watchlist([snapshot], macro_context="risk_on")

    assert not any(p.bias == TradeBias.LONG for p in watchlist)


def test_rsi_90_accepted_when_upper_bound_raised():
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, rsi_upper_bound=95.0)
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = dataclasses.replace(_long_eligible_snapshot(), rsi=90)

    watchlist = agent.build_watchlist([snapshot], macro_context="risk_on")

    assert any(p.bias == TradeBias.LONG for p in watchlist)


def test_narrower_rsi_band_still_rejects_high_rsi():
    # The opt-in to a tighter (pre-sweep) band must still work for anyone who
    # wants the old, more conservative behavior.
    screener = ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, rsi_upper_bound=70.0)
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = dataclasses.replace(_long_eligible_snapshot(), rsi=78)

    watchlist = agent.build_watchlist([snapshot], macro_context="risk_on")

    assert not any(p.bias == TradeBias.LONG for p in watchlist)


def test_rsi_lower_bound_must_be_less_than_upper_bound():
    with pytest.raises(ValueError):
        ScreenerConfig(rsi_lower_bound=70.0, rsi_upper_bound=45.0)


def test_short_plan_stop_matches_atr_formula():
    screener = ScreenerConfig(
        min_atr_percent=4.0,
        max_atr_percent=5.0,
        use_atr_stops=True,
        atr_stop_multiplier=1.5,
        allow_short=True,
    )
    agent = HeadAgent(account_config=AccountConfig(account_balance=10_000.0), screener_config=screener)
    snapshot = _short_eligible_snapshot()

    watchlist = agent.build_watchlist([snapshot], macro_context="war_escalation")
    plan = next(p for p in watchlist if p.bias == TradeBias.SHORT)

    expected_stop = round(snapshot.current_price + 1.5 * (snapshot.current_price * snapshot.atr_percent / 100), 2)
    assert plan.stop_loss == expected_stop
