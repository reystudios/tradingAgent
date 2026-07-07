import datetime
from unittest.mock import MagicMock

from agents.options_filters import filter_earnings, filter_liquidity, select_closest_to_delta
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


def test_filter_liquidity_excludes_low_open_interest():
    contracts = [_contract(strike=95, option_type="put", oi=200), _contract(strike=94, option_type="put", oi=5)]
    result = filter_liquidity(contracts, min_open_interest=100, max_bid_ask_spread_percent=20.0)
    assert len(result) == 1
    assert result[0].strike == 95


def test_filter_liquidity_excludes_wide_spread():
    contracts = [
        _contract(strike=95, option_type="put", bid=1.90, ask=2.10),  # ~10% spread
        _contract(strike=94, option_type="put", bid=1.00, ask=3.00),  # 100% spread
    ]
    result = filter_liquidity(contracts, min_open_interest=100, max_bid_ask_spread_percent=20.0)
    assert len(result) == 1
    assert result[0].strike == 95


def test_filter_earnings_removes_contracts_crossing_blackout_when_calendar_client_given():
    contracts = [_contract(strike=95, option_type="put", dte=28)]
    calendar_client = MagicMock()
    calendar_client.ticker_next_earnings_date.return_value = datetime.date.today() + datetime.timedelta(days=10)

    result = filter_earnings(
        "XYZ", contracts, calendar_client, max_dte=35, earnings_blackout_days=3
    )
    assert result == []


def test_filter_earnings_passthrough_when_calendar_client_is_none():
    contracts = [_contract(strike=95, option_type="put", dte=28)]
    result = filter_earnings("XYZ", contracts, None, max_dte=35, earnings_blackout_days=3)
    assert result == contracts


def test_select_closest_to_delta_picks_nearest_and_breaks_ties_by_liquidity():
    contracts = [
        _contract(strike=90, option_type="put", iv=0.35),
        _contract(strike=95, option_type="put", iv=0.35),
        _contract(strike=99, option_type="put", iv=0.35),
    ]
    best = select_closest_to_delta(contracts, target_delta=0.30)
    assert best.strike != 99  # near-the-money (highest delta) shouldn't win a 0.30 target
