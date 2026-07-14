import ast
import inspect

import pytest

from agents.head_agent import TradeBias, TradePlan
from execution.paper_portfolio import PaperPortfolio
from execution.paper_order_gateway import PaperOrderGateway


def _plan(bias=TradeBias.LONG, entry=150.0, shares=1) -> TradePlan:
    return TradePlan(
        ticker="AAPL",
        bias=bias,
        entry_trigger=entry,
        stop_loss=entry - 5,
        target_1=entry + 10,
        target_2=None,
        shares=shares,
        max_dollar_risk=5.0,
        risk_per_share=5.0,
        reward_to_risk_target_1=2.0,
        setup_score=80.0,
        reason="test",
        invalidation="test",
    )


def _portfolio(cash=500.0) -> PaperPortfolio:
    return PaperPortfolio(cash=cash, starting_balance=cash, created_at="t0", updated_at="t0")


@pytest.mark.asyncio
async def test_long_fills_at_entry_trigger_and_mutates_portfolio(tmp_path):
    path = str(tmp_path / "portfolio.json")
    gateway = PaperOrderGateway(_portfolio(cash=500.0), path)

    result = await gateway.place_equity_order(_plan(bias=TradeBias.LONG, entry=100.0, shares=2))

    assert result["status"] == "paper_filled"
    assert gateway.portfolio.cash == 300.0
    assert gateway.portfolio.positions["AAPL"].shares == 2


@pytest.mark.asyncio
async def test_short_sells_and_realizes_pnl(tmp_path):
    path = str(tmp_path / "portfolio.json")
    portfolio = _portfolio(cash=500.0)
    portfolio.fill_buy(_plan(bias=TradeBias.LONG, entry=100.0, shares=2))
    gateway = PaperOrderGateway(portfolio, path)

    result = await gateway.place_equity_order(_plan(bias=TradeBias.SHORT, entry=110.0, shares=2))

    assert result["status"] == "paper_filled"
    assert gateway.portfolio.realized_pnl == pytest.approx(20.0)


@pytest.mark.asyncio
async def test_insufficient_cash_returns_paper_rejected_and_unmutated(tmp_path):
    path = str(tmp_path / "portfolio.json")
    gateway = PaperOrderGateway(_portfolio(cash=50.0), path)

    result = await gateway.place_equity_order(_plan(bias=TradeBias.LONG, entry=100.0, shares=2))

    assert result["status"] == "paper_rejected"
    assert gateway.portfolio.cash == 50.0


@pytest.mark.asyncio
async def test_successful_fill_triggers_save(tmp_path):
    import os

    path = str(tmp_path / "portfolio.json")
    gateway = PaperOrderGateway(_portfolio(cash=500.0), path)

    await gateway.place_equity_order(_plan(bias=TradeBias.LONG, entry=100.0, shares=1))

    assert os.path.exists(path)


@pytest.mark.asyncio
async def test_place_option_order_raises(tmp_path):
    path = str(tmp_path / "portfolio.json")
    gateway = PaperOrderGateway(_portfolio(cash=500.0), path)

    with pytest.raises(NotImplementedError):
        await gateway.place_option_order(object())


def test_constructor_has_no_client_shaped_param():
    sig = inspect.signature(PaperOrderGateway.__init__)
    param_names = {name.lower() for name in sig.parameters}
    assert not any("client" in name for name in param_names)


def test_paper_modules_never_import_order_placement_machinery():
    # Structural guarantee, mirrors test_discover_and_evaluate.py's pattern:
    # fails loudly if either module ever imports the real-broker machinery.
    import execution.paper_order_gateway as paper_order_gateway
    import execution.paper_portfolio as paper_portfolio

    forbidden = {"OrderGateway", "RobinhoodMCPClient", "execution.order_gateway", "data.robinhood_mcp_client"}
    for module in (paper_order_gateway, paper_portfolio):
        source = inspect.getsource(module)
        tree = ast.parse(source)
        imported_names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_names.add(node.module)
                imported_names.update(alias.name for alias in node.names)

        assert not (imported_names & forbidden), (
            f"{module.__name__} must never import order-placement machinery, "
            f"found: {imported_names & forbidden}"
        )
