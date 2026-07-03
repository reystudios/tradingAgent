import datetime
from unittest.mock import MagicMock

from agents.head_agent import AccountConfig
from agents.options_agent import OptionsAgent
from config import OptionsConfig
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


def _agent(calendar_client=None, block_earnings=True) -> OptionsAgent:
    # Large enough that a $9,500/contract CSP collateral requirement (95 strike x 100)
    # comfortably fits within the 50% options allocation budget used in these tests.
    account = AccountConfig(account_balance=100_000, max_risk_percent=0.02, max_open_trades=2)
    options_config = OptionsConfig(
        min_dte=21, max_dte=35, target_put_delta=0.30, target_call_delta=0.30,
        max_contracts_per_position=2, max_concurrent_option_positions=3,
        max_options_allocation_percent=0.5, min_open_interest=50,
        max_bid_ask_spread_percent=20.0, earnings_blackout_days=3,
    )
    return OptionsAgent(
        account_config=account, options_config=options_config,
        calendar_client=calendar_client, block_through_earnings=block_earnings,
    )


def test_build_csp_plans_selects_delta_closest_to_target():
    # Underlying at 100. Strikes further OTM (lower) have lower delta.
    contracts = {
        "XYZ": [
            _contract(strike=90, option_type="put", iv=0.35),   # further OTM, lower delta
            _contract(strike=95, option_type="put", iv=0.35),   # closer to 0.30 target
            _contract(strike=99, option_type="put", iv=0.35),   # near the money, high delta
        ]
    }
    agent = _agent()

    plans = agent.build_csp_plans(contracts, held_equity_tickers=set())

    assert len(plans) == 1
    plan = plans[0]
    assert plan.option_type == "put"
    assert plan.action == "sell_to_open"
    assert 21 <= plan.days_to_expiration <= 35
    # Closest to a 0.30 target should not be the near-the-money (highest delta) strike.
    assert plan.strike != 99


def test_build_csp_plans_excludes_illiquid_contracts_even_if_closer_to_target():
    contracts = {
        "XYZ": [
            _contract(strike=95, option_type="put", iv=0.35, oi=1000),   # liquid, decent delta
            _contract(strike=94, option_type="put", iv=0.35, oi=5),      # closer to target delta but illiquid
        ]
    }
    agent = _agent()

    plans = agent.build_csp_plans(contracts, held_equity_tickers=set())

    assert len(plans) == 1
    assert plans[0].strike == 95  # the illiquid, closer-delta contract must be rejected


def test_build_csp_plans_skips_ticker_with_existing_equity_or_option_exposure():
    contracts = {"XYZ": [_contract(strike=95, option_type="put")]}
    agent = _agent()

    plans_held = agent.build_csp_plans(contracts, held_equity_tickers={"XYZ"})
    plans_existing_option = agent.build_csp_plans(contracts, held_equity_tickers=set(), existing_option_tickers={"XYZ"})

    assert plans_held == []
    assert plans_existing_option == []


def test_build_csp_plans_caps_contracts_at_max_contracts_per_position():
    contracts = {"XYZ": [_contract(strike=10, option_type="put", iv=0.35)]}  # cheap strike -> big budget headroom
    agent = _agent()

    plans = agent.build_csp_plans(contracts, held_equity_tickers=set())

    assert len(plans) == 1
    assert plans[0].contracts <= agent.options_config.max_contracts_per_position


def test_build_cc_plans_never_selects_strike_below_cost_basis():
    contracts = {
        "XYZ": [
            _contract(strike=85, option_type="call", underlying=100),  # below cost basis, must be excluded
            _contract(strike=105, option_type="call", underlying=100),  # at/above cost basis, eligible
        ]
    }
    positions = {"XYZ": {"total_shares": 100, "avg_price": 95.0}}
    agent = _agent()

    plans = agent.build_cc_plans(contracts, positions)

    assert len(plans) == 1
    assert plans[0].strike >= 95.0


def test_build_cc_plans_skips_positions_under_100_shares():
    contracts = {"XYZ": [_contract(strike=105, option_type="call")]}
    positions = {"XYZ": {"total_shares": 50, "avg_price": 90.0}}
    agent = _agent()

    plans = agent.build_cc_plans(contracts, positions)

    assert plans == []


def test_earnings_blackout_filters_contracts_crossing_earnings():
    contracts = {"XYZ": [_contract(strike=95, option_type="put", dte=28)]}

    calendar_client = MagicMock()
    # Earnings in 10 days — well before the 28 DTE contract's expiration, so it should be filtered.
    calendar_client.ticker_next_earnings_date.return_value = datetime.date.today() + datetime.timedelta(days=10)

    agent = _agent(calendar_client=calendar_client, block_earnings=True)
    plans = agent.build_csp_plans(contracts, held_equity_tickers=set())

    assert plans == []


def test_earnings_blackout_disabled_allows_contract_through():
    contracts = {"XYZ": [_contract(strike=95, option_type="put", dte=28)]}

    calendar_client = MagicMock()
    calendar_client.ticker_next_earnings_date.return_value = datetime.date.today() + datetime.timedelta(days=10)

    agent = _agent(calendar_client=calendar_client, block_earnings=False)
    plans = agent.build_csp_plans(contracts, held_equity_tickers=set())

    assert len(plans) == 1


def test_approximate_delta_call_and_put_are_consistent():
    # ATM options should have roughly 0.5 delta for both calls and puts.
    call_delta = approximate_delta(100, 100, 30, 0.30, "call")
    put_delta = approximate_delta(100, 100, 30, 0.30, "put")
    assert 0.4 < call_delta < 0.6
    assert 0.4 < put_delta < 0.6

    # Deep OTM put (low strike) should have low delta magnitude.
    deep_otm_put_delta = approximate_delta(100, 70, 30, 0.30, "put")
    assert deep_otm_put_delta < 0.2
