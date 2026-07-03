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
