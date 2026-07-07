import ast
import datetime
import inspect
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import discover_and_evaluate
from agents.head_agent import AccountConfig, MarketSnapshot, ScreenerConfig
from config import DirectionalOptionsConfig, DiscoveryConfig
from data.options_data_client import OptionContractSnapshot, approximate_delta


def test_module_never_imports_order_placement_machinery():
    # Durable guard for the "advisory only, no orders ever placed" property --
    # a docstring claiming this can silently go stale; this test fails loudly
    # the moment anyone adds an OrderGateway/RobinhoodMCPClient import here.
    source = inspect.getsource(discover_and_evaluate)
    tree = ast.parse(source)
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)
            imported_names.update(alias.name for alias in node.names)

    forbidden = {"OrderGateway", "RobinhoodMCPClient", "execution.order_gateway", "data.robinhood_mcp_client"}
    assert not (imported_names & forbidden), (
        f"discover_and_evaluate.py must never import order-placement machinery, found: {imported_names & forbidden}"
    )


def _long_eligible_snapshot() -> MarketSnapshot:
    # Same shape as tests/test_head_agent.py's _long_eligible_snapshot().
    return MarketSnapshot(
        ticker="USO", current_price=78.50, average_volume=5_000_000, atr_percent=4.2,
        sma_20=76.80, sma_50=74.25, sma_200=72.10, rsi=61,
        relative_strength_vs_spy=3.2, latest_volume=7_000_000,
    )


def _short_eligible_snapshot() -> MarketSnapshot:
    # Same shape as tests/test_head_agent.py's _short_eligible_snapshot().
    return MarketSnapshot(
        ticker="SMCI", current_price=41.64, average_volume=49_000_000, atr_percent=4.6,
        sma_20=43.10, sma_50=45.50, sma_200=38.20, rsi=42,
        relative_strength_vs_spy=-2.4, latest_volume=52_000_000,
    )


def _contract(ticker, strike, option_type, iv=0.35, dte=28, oi=500, bid=1.00, ask=1.20, underlying=100.0):
    expiration = (datetime.date.today() + datetime.timedelta(days=dte)).isoformat()
    return OptionContractSnapshot(
        ticker=ticker, expiration=expiration, strike=strike, option_type=option_type,
        bid=bid, ask=ask, last_price=(bid + ask) / 2, implied_volatility=iv,
        open_interest=oi, volume=100, in_the_money=False, underlying_price=underlying,
        days_to_expiration=dte, approx_delta=approximate_delta(underlying, strike, dte, iv, option_type),
    )


@pytest.fixture(autouse=True)
def _patched_configs():
    calendar_client = MagicMock()
    calendar_client.ticker_next_earnings_date.return_value = None  # "no known earnings date" -- never blocks

    with patch("discover_and_evaluate.load_account_config", return_value=AccountConfig(account_balance=10_000, max_risk_percent=0.02)), \
         patch("discover_and_evaluate.load_screener_config", return_value=ScreenerConfig(min_atr_percent=4.0, max_atr_percent=5.0, allow_short=False)), \
         patch("discover_and_evaluate.load_discovery_config", return_value=DiscoveryConfig(max_tickers=0)), \
         patch("discover_and_evaluate.load_directional_options_config", return_value=DirectionalOptionsConfig(
             min_dte=21, max_dte=35, target_call_delta=0.40, target_put_delta=0.40,
             max_contracts_per_position=2, min_open_interest=50, max_bid_ask_spread_percent=20.0,
         )), \
         patch("discover_and_evaluate.CalendarClient", return_value=calendar_client), \
         patch("discover_and_evaluate.check_market_regime", return_value=True):
        yield


def test_long_eligible_ticker_gets_swing_and_options_plan():
    with patch("discover_and_evaluate.discover_extra_tickers", return_value=[]), \
         patch("discover_and_evaluate.MarketDataClient") as MockMarketData, \
         patch("discover_and_evaluate.OptionsDataClient") as MockOptionsData:
        MockMarketData.return_value.get_snapshots = AsyncMock(return_value=[_long_eligible_snapshot()])
        MockOptionsData.return_value.get_chain = AsyncMock(
            return_value=[_contract("USO", strike=82, option_type="call")]
        )

        rows = discover_and_evaluate_run(["USO"])

    row = next(r for r in rows if r.ticker == "USO")
    assert row.swing_bias == "long"
    assert row.has_options_chain is True
    assert row.liquidity_pass is True
    assert row.option_type == "call"
    assert row.contracts is not None and row.contracts >= 1


def test_allow_short_override_surfaces_put_candidate_for_short_eligible_ticker():
    # The real screener config passed in has allow_short=False (see fixture
    # above) -- if evaluate() didn't override it to True internally, this
    # SHORT-eligible ticker would never produce a swing plan at all, let
    # alone a put.
    with patch("discover_and_evaluate.discover_extra_tickers", return_value=[]), \
         patch("discover_and_evaluate.MarketDataClient") as MockMarketData, \
         patch("discover_and_evaluate.OptionsDataClient") as MockOptionsData:
        MockMarketData.return_value.get_snapshots = AsyncMock(return_value=[_short_eligible_snapshot()])
        MockOptionsData.return_value.get_chain = AsyncMock(
            return_value=[_contract("SMCI", strike=38, option_type="put")]
        )

        rows = discover_and_evaluate_run(["SMCI"])

    row = next(r for r in rows if r.ticker == "SMCI")
    assert row.swing_bias == "short"
    assert row.option_type == "put"


def test_illiquid_chain_reports_liquidity_fail_but_keeps_swing_plan():
    with patch("discover_and_evaluate.discover_extra_tickers", return_value=[]), \
         patch("discover_and_evaluate.MarketDataClient") as MockMarketData, \
         patch("discover_and_evaluate.OptionsDataClient") as MockOptionsData:
        MockMarketData.return_value.get_snapshots = AsyncMock(return_value=[_long_eligible_snapshot()])
        MockOptionsData.return_value.get_chain = AsyncMock(
            return_value=[_contract("USO", strike=82, option_type="call", oi=5)]  # below min_open_interest=50
        )

        rows = discover_and_evaluate_run(["USO"])

    row = next(r for r in rows if r.ticker == "USO")
    assert row.swing_bias == "long"  # swing eligibility is independent of options liquidity
    assert row.has_options_chain is True
    assert row.liquidity_pass is False
    assert row.option_type is None


def discover_and_evaluate_run(base_tickers):
    import asyncio
    return asyncio.run(discover_and_evaluate.evaluate(base_tickers))
