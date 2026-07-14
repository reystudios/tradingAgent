import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import synthetic_wheel
from agents.head_agent import MarketSnapshot
from execution.paper_pending_orders import load_pending_orders, record_pending_order
from execution.paper_portfolio import PaperPortfolio, PaperPosition, load_portfolio


def _snapshot(ticker="AAPL", price=100.0, sma_20=None, rsi=60.0, rel_strength=0.0):
    return MarketSnapshot(
        ticker=ticker, current_price=price, average_volume=5_000_000, atr_percent=4.0,
        sma_20=sma_20 if sma_20 is not None else price - 1, sma_50=price - 2, sma_200=price - 3,
        rsi=rsi, relative_strength_vs_spy=rel_strength,
    )


def _mock_client(snapshots):
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.get_snapshots = AsyncMock(return_value=snapshots)
    client.get_buying_power = AsyncMock(return_value=999.0)
    client.call_tool = AsyncMock()
    client.execute_trade = AsyncMock()
    return client


@pytest.fixture(autouse=True)
def _paper_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(synthetic_wheel, "PAPER_PORTFOLIO_PATH", str(tmp_path / "paper_portfolio.json"))
    monkeypatch.setattr(synthetic_wheel, "PAPER_STARTING_BALANCE", 500.0)
    monkeypatch.setattr(synthetic_wheel, "PAPER_WHEEL_ORDERS_PATH", str(tmp_path / "paper_wheel_orders.json"))


def test_wheel_paper_never_calls_real_account_methods():
    client = _mock_client([_snapshot("AAPL", 100.0)])
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=["AAPL"], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=False, max_allocation=None,
        ))

    client.get_buying_power.assert_not_called()
    client.call_tool.assert_not_called()
    client.execute_trade.assert_not_called()


def test_wheel_paper_records_discount_buy_for_new_ticker():
    client = _mock_client([_snapshot("AAPL", 100.0)])
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=["AAPL"], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=False, max_allocation=100.0,
        ))

    orders = load_pending_orders(synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)
    assert "AAPL" in orders
    assert orders["AAPL"].side == "buy"
    assert orders["AAPL"].target_price == 98.0  # 100 * (1 - 2%)


def test_wheel_paper_fills_pending_buy_once_price_drops_to_target():
    record_pending_order("AAPL", "buy", target_price=98.0, shares=1, reason="test",
                          path=synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)

    client = _mock_client([_snapshot("AAPL", 97.0)])  # dropped through the target
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=["AAPL"], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=False, max_allocation=100.0,
        ))

    portfolio = load_portfolio(synthetic_wheel.PAPER_PORTFOLIO_PATH, synthetic_wheel.PAPER_STARTING_BALANCE)
    assert "AAPL" in portfolio.positions
    assert portfolio.positions["AAPL"].shares == 1
    # A new call-phase sell target gets recorded for the just-bought position
    # in the same run's [5/5] step -- the old pending buy is gone either way.
    orders = load_pending_orders(synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)
    assert orders["AAPL"].side == "sell"


def test_wheel_paper_pending_buy_not_filled_if_price_above_target():
    record_pending_order("AAPL", "buy", target_price=98.0, shares=1, reason="test",
                          path=synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)

    client = _mock_client([_snapshot("AAPL", 99.0)])  # hasn't reached the discount yet
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=["AAPL"], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=False, max_allocation=100.0,
        ))

    portfolio = load_portfolio(synthetic_wheel.PAPER_PORTFOLIO_PATH, synthetic_wheel.PAPER_STARTING_BALANCE)
    assert "AAPL" not in portfolio.positions
    orders = load_pending_orders(synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)
    assert orders["AAPL"].side == "buy"  # still resting


def test_wheel_paper_fills_pending_sell_once_price_reaches_target():
    portfolio = PaperPortfolio(
        cash=400.0, starting_balance=500.0,
        positions={"AAPL": PaperPosition(ticker="AAPL", shares=1, avg_cost=100.0)},
        created_at="t0", updated_at="t0",
    )
    from execution.paper_portfolio import save_portfolio
    save_portfolio(portfolio, synthetic_wheel.PAPER_PORTFOLIO_PATH)
    record_pending_order("AAPL", "sell", target_price=103.0, shares=1, reason="test",
                          path=synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)

    client = _mock_client([_snapshot("AAPL", 104.0)])  # reached the target
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=[], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=False, max_allocation=100.0,
        ))

    reloaded = load_portfolio(synthetic_wheel.PAPER_PORTFOLIO_PATH, synthetic_wheel.PAPER_STARTING_BALANCE)
    assert "AAPL" not in reloaded.positions
    assert "AAPL" not in load_pending_orders(synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)


def test_wheel_paper_stop_loss_exits_immediately_and_beats_pending_sell():
    portfolio = PaperPortfolio(
        cash=400.0, starting_balance=500.0,
        positions={"AAPL": PaperPosition(ticker="AAPL", shares=1, avg_cost=100.0)},
        created_at="t0", updated_at="t0",
    )
    from execution.paper_portfolio import save_portfolio
    save_portfolio(portfolio, synthetic_wheel.PAPER_PORTFOLIO_PATH)
    record_pending_order("AAPL", "sell", target_price=103.0, shares=1, reason="test",
                          path=synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)

    client = _mock_client([_snapshot("AAPL", 94.0)])  # breaches 5% stop (100 * 0.95 = 95)
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=[], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=False, max_allocation=100.0,
        ))

    reloaded = load_portfolio(synthetic_wheel.PAPER_PORTFOLIO_PATH, synthetic_wheel.PAPER_STARTING_BALANCE)
    assert "AAPL" not in reloaded.positions
    assert "AAPL" not in load_pending_orders(synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)


def test_wheel_paper_trend_filter_skips_downtrending_ticker():
    client = _mock_client([_snapshot("AAPL", 100.0, sma_20=105.0)])  # price below SMA_20
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=["AAPL"], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=True, max_allocation=100.0,
        ))

    assert "AAPL" not in load_pending_orders(synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)


def test_wheel_paper_already_held_ticker_skips_put_phase():
    portfolio = PaperPortfolio(
        cash=400.0, starting_balance=500.0,
        positions={"AAPL": PaperPosition(ticker="AAPL", shares=1, avg_cost=100.0)},
        created_at="t0", updated_at="t0",
    )
    from execution.paper_portfolio import save_portfolio
    save_portfolio(portfolio, synthetic_wheel.PAPER_PORTFOLIO_PATH)

    client = _mock_client([_snapshot("AAPL", 100.0)])
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=["AAPL"], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=False, max_allocation=100.0,
        ))

    orders = load_pending_orders(synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)
    # Only a call-phase sell target should be recorded, never a competing buy.
    assert orders["AAPL"].side == "sell"


def test_wheel_paper_new_orders_size_against_diminishing_cash_not_full_balance():
    # Two tickers, each priced so a single one would consume most of the
    # $500 starting paper cash. Before the fix, every ticker in the loop was
    # sized against the SAME undiminished portfolio.cash -- the second order
    # would come out identically sized to the first even though committing
    # to the first already used up nearly all of the available cash.
    client = _mock_client([_snapshot("AAPL", 100.0), _snapshot("MSFT", 100.0)])
    with patch("synthetic_wheel.RobinhoodMCPClient", return_value=client):
        asyncio.run(synthetic_wheel.run_wheel_strategy_paper(
            tickers=["AAPL", "MSFT"], profit_target_percent=3.0, entry_discount_percent=2.0,
            stop_loss_percent=5.0, trend_filter=False, max_allocation=500.0,
        ))

    orders = load_pending_orders(synthetic_wheel.PAPER_WHEEL_ORDERS_PATH)
    assert orders["AAPL"].shares == 5  # 500 // 98
    # MSFT must be sized against the ~$10 left after AAPL's order, not the
    # full $500 again -- insufficient for even 1 share at this price, so no
    # order gets recorded for it at all.
    assert "MSFT" not in orders
