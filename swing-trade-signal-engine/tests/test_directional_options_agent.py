import datetime
from unittest.mock import MagicMock

from agents.directional_options_agent import DirectionalOptionsAgent
from agents.head_agent import AccountConfig, TradeBias, TradePlan
from config import DirectionalOptionsConfig
from data.options_data_client import OptionContractSnapshot, approximate_delta


def _contract(strike, option_type, iv=0.30, dte=28, oi=500, bid=1.90, ask=2.10, underlying=100.0) -> OptionContractSnapshot:
    expiration = (datetime.date.today() + datetime.timedelta(days=dte)).isoformat()
    return OptionContractSnapshot(
        ticker="XYZ",
        expiration=expiration,
        strike=strike,
        option_type=option_type,
        bid=bid,
        ask=ask,
        last_price=(bid + ask) / 2,
        implied_volatility=iv,
        open_interest=oi,
        volume=100,
        in_the_money=False,
        underlying_price=underlying,
        days_to_expiration=dte,
        approx_delta=approximate_delta(underlying, strike, dte, iv, option_type),
    )


def _swing_plan(ticker="XYZ", bias=TradeBias.LONG, score=80) -> TradePlan:
    return TradePlan(
        ticker=ticker, bias=bias, entry_trigger=100.0, stop_loss=95.0, target_1=110.0,
        target_2=None, shares=1, max_dollar_risk=20.0, risk_per_share=5.0,
        reward_to_risk_target_1=2.0, setup_score=score, reason="test setup", invalidation="test invalidation",
    )


def _agent(calendar_client=None, block_earnings=True) -> DirectionalOptionsAgent:
    # Note: account.max_risk_percent (equity's 2%) is irrelevant here --
    # DirectionalOptionsConfig.max_risk_percent is its own, independent budget.
    account = AccountConfig(account_balance=10_000, max_risk_percent=0.02)
    config = DirectionalOptionsConfig(
        min_dte=21, max_dte=35, target_call_delta=0.40, target_put_delta=0.40,
        max_contracts_per_position=2, max_risk_percent=0.02,  # $200 budget
        min_open_interest=50, max_bid_ask_spread_percent=20.0, earnings_blackout_days=3,
    )
    return DirectionalOptionsAgent(
        account_config=account, directional_options_config=config,
        calendar_client=calendar_client, block_through_earnings=block_earnings,
    )


def test_long_bias_produces_call_plan_with_buy_to_open():
    chains = {"XYZ": [_contract(strike=105, option_type="call", iv=0.35, bid=1.00, ask=1.20)]}
    swing_plans = {"XYZ": _swing_plan(bias=TradeBias.LONG)}
    agent = _agent()

    plans = agent.build_directional_plans(chains, swing_plans)

    assert len(plans) == 1
    assert plans[0].option_type == "call"
    assert plans[0].action == "buy_to_open"


def test_short_bias_produces_put_plan():
    chains = {"XYZ": [_contract(strike=95, option_type="put", iv=0.35, bid=1.00, ask=1.20)]}
    swing_plans = {"XYZ": _swing_plan(bias=TradeBias.SHORT)}
    agent = _agent()

    plans = agent.build_directional_plans(chains, swing_plans)

    assert len(plans) == 1
    assert plans[0].option_type == "put"
    assert plans[0].action == "buy_to_open"


def test_no_swing_plan_means_no_directional_plan():
    chains = {"XYZ": [_contract(strike=105, option_type="call", iv=0.35)]}
    agent = _agent()

    plans = agent.build_directional_plans(chains, swing_plans={})

    assert plans == []


def test_illiquid_chain_produces_no_plan():
    chains = {"XYZ": [_contract(strike=105, option_type="call", iv=0.35, oi=5)]}  # below min_open_interest=50
    swing_plans = {"XYZ": _swing_plan(bias=TradeBias.LONG)}
    agent = _agent()

    plans = agent.build_directional_plans(chains, swing_plans)

    assert plans == []


def test_sizing_stays_within_directional_budget():
    # $200 directional budget / (mid_price=1.10 * 100) = 1.8 -> 1 contract,
    # even though max_contracts_per_position allows 2.
    chains = {"XYZ": [_contract(strike=105, option_type="call", iv=0.35, bid=1.00, ask=1.20)]}
    swing_plans = {"XYZ": _swing_plan(bias=TradeBias.LONG)}
    agent = _agent()

    plans = agent.build_directional_plans(chains, swing_plans)

    assert len(plans) == 1
    assert plans[0].contracts == 1
    assert plans[0].contracts * 100 * plans[0].limit_price <= agent._max_dollar_risk


def test_premium_too_expensive_for_budget_returns_hypothetical_zero_contract_plan():
    # mid_price=50 * 100 = $5,000/contract, way above a $200 directional budget
    # -- still returned (not dropped) so a maintainer/report can see what it
    # would have picked, with contracts=0 signaling "over budget."
    chains = {"XYZ": [_contract(strike=105, option_type="call", iv=0.35, bid=49.0, ask=51.0)]}
    swing_plans = {"XYZ": _swing_plan(bias=TradeBias.LONG)}
    agent = _agent()

    plans = agent.build_directional_plans(chains, swing_plans)

    assert len(plans) == 1
    assert plans[0].contracts == 0
    assert plans[0].strike == 105
    assert "over budget" in plans[0].max_risk_note.lower()


def test_directional_budget_is_independent_of_equity_max_risk_percent():
    # Even with account.max_risk_percent bumped way up, directional sizing
    # must only ever consult DirectionalOptionsConfig.max_risk_percent.
    account = AccountConfig(account_balance=10_000, max_risk_percent=0.50)  # would be $5,000 if (mis)used
    config = DirectionalOptionsConfig(
        min_dte=21, max_dte=35, target_call_delta=0.40, target_put_delta=0.40,
        max_contracts_per_position=2, max_risk_percent=0.02,  # $200 budget
        min_open_interest=50, max_bid_ask_spread_percent=20.0, earnings_blackout_days=3,
    )
    agent = DirectionalOptionsAgent(account_config=account, directional_options_config=config)
    chains = {"XYZ": [_contract(strike=105, option_type="call", iv=0.35, bid=1.00, ask=1.20)]}
    swing_plans = {"XYZ": _swing_plan(bias=TradeBias.LONG)}

    plans = agent.build_directional_plans(chains, swing_plans)

    assert agent._max_dollar_risk == 200.0
    assert len(plans) == 1
    assert plans[0].contracts == 1  # sized against $200, not $5,000


def test_earnings_blackout_filters_contract_crossing_earnings():
    chains = {"XYZ": [_contract(strike=105, option_type="call", iv=0.35, dte=28)]}
    swing_plans = {"XYZ": _swing_plan(bias=TradeBias.LONG)}
    calendar_client = MagicMock()
    calendar_client.ticker_next_earnings_date.return_value = datetime.date.today() + datetime.timedelta(days=10)

    agent = _agent(calendar_client=calendar_client, block_earnings=True)
    plans = agent.build_directional_plans(chains, swing_plans)

    assert plans == []


def test_no_chain_for_ticker_produces_no_plan():
    swing_plans = {"XYZ": _swing_plan(bias=TradeBias.LONG)}
    agent = _agent()

    plans = agent.build_directional_plans(chains={}, swing_plans=swing_plans)

    assert plans == []
