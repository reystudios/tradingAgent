from unittest.mock import AsyncMock, MagicMock

import pytest

from agents.head_agent import TradeBias, TradePlan
from execution.order_gateway import OrderGateway, TradingMode, get_trading_mode


def _sample_plan() -> TradePlan:
    return TradePlan(
        ticker="AAPL",
        bias=TradeBias.LONG,
        entry_trigger=150.0,
        stop_loss=145.0,
        target_1=160.0,
        target_2=None,
        shares=1,
        max_dollar_risk=5.0,
        risk_per_share=5.0,
        reward_to_risk_target_1=2.0,
        setup_score=80.0,
        reason="test",
        invalidation="test",
    )


def test_get_trading_mode_defaults_to_dry_run(monkeypatch):
    monkeypatch.delenv("TRADING_MODE", raising=False)
    assert get_trading_mode() is TradingMode.DRY_RUN


def test_get_trading_mode_reads_live(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "live")
    assert get_trading_mode() is TradingMode.LIVE


def test_get_trading_mode_fails_closed_on_garbage(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "yolo")
    with pytest.raises(ValueError):
        get_trading_mode()


@pytest.mark.asyncio
async def test_dry_run_never_calls_underlying_client():
    client = MagicMock()
    client.execute_trade = AsyncMock(return_value={"status": "success"})
    gateway = OrderGateway(client, mode=TradingMode.DRY_RUN)

    result = await gateway.place_equity_order(_sample_plan())

    client.execute_trade.assert_not_called()
    assert result["status"] == "dry_run"


@pytest.mark.asyncio
async def test_live_mode_calls_underlying_client_with_exact_plan():
    client = MagicMock()
    client.execute_trade = AsyncMock(return_value={"status": "success"})
    gateway = OrderGateway(client, mode=TradingMode.LIVE)
    plan = _sample_plan()

    result = await gateway.place_equity_order(plan)

    client.execute_trade.assert_called_once_with(plan)
    assert result["status"] == "success"


@pytest.mark.asyncio
async def test_dry_run_never_calls_underlying_option_client():
    client = MagicMock()
    client.execute_option_trade = AsyncMock(return_value={"status": "success"})
    gateway = OrderGateway(client, mode=TradingMode.DRY_RUN)

    # Intentionally the wrong type: dry-run must block on mode alone, never inspecting
    # or depending on the plan's shape — this proves it doesn't even try to.
    result = await gateway.place_option_order(object())  # type: ignore

    client.execute_option_trade.assert_not_called()
    assert result["status"] == "dry_run"
