import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import main
from agents.head_agent import TradeBias, TradePlan
from main import _format_regime_status


def _snapshot(ticker="AAPL", price=150.0):
    from agents.head_agent import MarketSnapshot

    return MarketSnapshot(
        ticker=ticker, current_price=price, average_volume=5_000_000, atr_percent=4.0,
        sma_20=price - 1, sma_50=price - 2, sma_200=price - 3, rsi=55,
    )


def _plan(ticker="AAPL", entry=150.0, shares=1) -> TradePlan:
    return TradePlan(
        ticker=ticker, bias=TradeBias.LONG, entry_trigger=entry, stop_loss=entry - 5,
        target_1=entry + 10, target_2=None, shares=shares, max_dollar_risk=5.0,
        risk_per_share=5.0, reward_to_risk_target_1=2.0, setup_score=80.0,
        reason="test", invalidation="test",
    )


def _mock_client(snapshots):
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.get_snapshots = AsyncMock(return_value=snapshots)
    client.get_buying_power = AsyncMock(return_value=999.0)
    client.call_tool = AsyncMock()
    client.execute_trade = AsyncMock()
    client.execute_option_trade = AsyncMock()
    return client


@pytest.fixture(autouse=True)
def _paper_config(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PAPER_PORTFOLIO_PATH", str(tmp_path / "paper_portfolio.json"))
    monkeypatch.setattr(main, "PAPER_STARTING_BALANCE", 500.0)
    monkeypatch.setattr(main, "PAPER_POSITIONS_STATE_PATH", str(tmp_path / "paper_positions_state.json"))


def test_run_paper_never_calls_real_account_methods():
    client = _mock_client([_snapshot()])
    with patch("data.robinhood_mcp_client.RobinhoodMCPClient", return_value=client), \
         patch.object(main, "check_market_regime", return_value=True), \
         patch.object(main, "HeadAgent") as MockHeadAgent:
        MockHeadAgent.return_value.build_watchlist.return_value = []
        asyncio.run(main.run_paper(["AAPL"], "risk_off", None))

    client.get_buying_power.assert_not_called()
    client.call_tool.assert_not_called()
    client.execute_trade.assert_not_called()
    client.execute_option_trade.assert_not_called()


def test_run_paper_creates_portfolio_file_at_starting_balance():
    client = _mock_client([_snapshot()])
    with patch("data.robinhood_mcp_client.RobinhoodMCPClient", return_value=client), \
         patch.object(main, "check_market_regime", return_value=True), \
         patch.object(main, "HeadAgent") as MockHeadAgent:
        MockHeadAgent.return_value.build_watchlist.return_value = []
        asyncio.run(main.run_paper(["AAPL"], "risk_off", None))

    with open(main.PAPER_PORTFOLIO_PATH) as f:
        data = json.load(f)
    assert data["cash"] == 500.0


def test_run_paper_persists_state_and_excludes_held_ticker_from_rescreening():
    client = _mock_client([_snapshot("AAPL", 150.0)])
    with patch("data.robinhood_mcp_client.RobinhoodMCPClient", return_value=client), \
         patch.object(main, "check_market_regime", return_value=True), \
         patch.object(main, "HeadAgent") as MockHeadAgent:
        MockHeadAgent.return_value.build_watchlist.return_value = [_plan("AAPL", entry=150.0, shares=1)]
        asyncio.run(main.run_paper(["AAPL"], "risk_off", None))

    with open(main.PAPER_PORTFOLIO_PATH) as f:
        data = json.load(f)
    assert data["cash"] == pytest.approx(350.0)
    assert "AAPL" in data["positions"]

    client2 = _mock_client([_snapshot("AAPL", 150.0)])
    with patch("data.robinhood_mcp_client.RobinhoodMCPClient", return_value=client2), \
         patch.object(main, "check_market_regime", return_value=True), \
         patch.object(main, "HeadAgent") as MockHeadAgent2:
        asyncio.run(main.run_paper(["AAPL"], "risk_off", None))

    MockHeadAgent2.return_value.build_watchlist.assert_not_called()
    with open(main.PAPER_PORTFOLIO_PATH) as f:
        data2 = json.load(f)
    assert data2["cash"] == pytest.approx(350.0)  # not reset to 500 on second run


from execution.position_state import PositionState


def _tracked_position(
    ticker="AAPL", bias=TradeBias.LONG.value, stop=95.0, target=110.0, shares=1,
    opened_date="2020-01-01", order_id="entry-1", fill_confirmed_date=None,
):
    return PositionState(
        ticker=ticker, bias=bias, entry_trigger=100.0, stop_loss=stop,
        target_1=target, shares=shares, opened_date=opened_date, order_id=order_id,
        fill_confirmed_date=fill_confirmed_date,
    )


def _mock_management_client(snapshots=None):
    client = MagicMock()
    client.account_number = "acct-1"
    client.call_tool = AsyncMock()
    client.get_snapshots = AsyncMock(return_value=snapshots or [])
    return client


@pytest.fixture(autouse=True)
def _patch_pending_removal_tracking():
    # mark_pending_removal/clear_pending_removal are real production code that
    # would otherwise reach past the mocked load_positions and write to the
    # real on-disk DEFAULT_STATE_PATH during tests. Default return_value=False
    # for mark_pending_removal mirrors the safe production default: a single
    # "not held, not pending" observation only flags it, it doesn't confirm
    # removal -- tests that specifically want the confirmed-second-miss path
    # override this return_value explicitly.
    with patch.object(main, "mark_pending_removal", return_value=False), \
         patch.object(main, "clear_pending_removal"):
        yield


def _patched_position_state(positions):
    # confirm_fill is patched as a no-op everywhere: it's real production code
    # that would otherwise reach past the mocked load_positions and write to
    # the real on-disk DEFAULT_STATE_PATH during tests.
    return patch.object(main, "load_positions", return_value=positions), \
        patch.object(main, "confirm_fill"), \
        patch.object(main, "remove_position")


def test_manage_positions_cancels_stale_pending_entry(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "live")
    positions = {"AAPL": _tracked_position(opened_date="2020-01-01", order_id="entry-1")}
    positions_data = {"data": {"positions": []}}
    orders_data = {"data": {"orders": [{"symbol": "AAPL", "state": "confirmed", "id": "entry-1"}]}}

    client = _mock_management_client()
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    client.call_tool.assert_called_once()
    assert client.call_tool.call_args[0][0] == "cancel_equity_order"
    assert client.call_tool.call_args[0][1]["order_id"] == "entry-1"
    mock_remove.assert_called_once_with("AAPL")
    gateway.place_equity_order.assert_not_called()


def test_manage_positions_cancel_is_dry_run_gated_by_default(monkeypatch):
    monkeypatch.delenv("TRADING_MODE", raising=False)  # defaults to dry_run
    positions = {"AAPL": _tracked_position(opened_date="2020-01-01", order_id="entry-1")}
    positions_data = {"data": {"positions": []}}
    orders_data = {"data": {"orders": [{"symbol": "AAPL", "state": "confirmed", "id": "entry-1"}]}}

    client = _mock_management_client()
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    client.call_tool.assert_not_called()  # dry_run: no real cancel_equity_order call
    mock_remove.assert_called_once_with("AAPL")  # still cleans up tracked state


def test_manage_positions_cancel_failure_does_not_crash_or_remove_state(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "live")
    positions = {"AAPL": _tracked_position(opened_date="2020-01-01", order_id="entry-1")}
    positions_data = {"data": {"positions": []}}
    orders_data = {"data": {"orders": [{"symbol": "AAPL", "state": "confirmed", "id": "entry-1"}]}}

    client = _mock_management_client()
    client.call_tool = AsyncMock(side_effect=RuntimeError("network blip"))
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))  # must not raise

    mock_remove.assert_not_called()


def _mock_tool_result(text: str) -> MagicMock:
    result = MagicMock()
    result.content = [MagicMock(text=text)]
    return result


def test_cancel_resting_order_true_on_confirmed_cancel(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "live")
    client = MagicMock()
    client.account_number = "acct-1"
    client.call_tool = AsyncMock(return_value=_mock_tool_result('{"data": {"cancelled": true}}'))

    assert asyncio.run(main._cancel_resting_order(client, "order-1")) is True


def test_cancel_resting_order_false_when_response_says_already_filled(monkeypatch):
    # A cancel call that doesn't raise but whose body reports the order can't
    # be cancelled (e.g. already filled) must not be treated as a real
    # cancel -- this is the race finding: a fill can happen between the
    # snapshot and the cancel call.
    monkeypatch.setenv("TRADING_MODE", "live")
    client = MagicMock()
    client.account_number = "acct-1"
    client.call_tool = AsyncMock(
        return_value=_mock_tool_result('{"error": "Order already filled, cannot cancel."}')
    )

    assert asyncio.run(main._cancel_resting_order(client, "order-1")) is False


def test_cancel_resting_order_dry_run_never_calls_tool(monkeypatch):
    monkeypatch.delenv("TRADING_MODE", raising=False)  # defaults to dry_run
    client = MagicMock()
    client.call_tool = AsyncMock()

    assert asyncio.run(main._cancel_resting_order(client, "order-1")) is True
    client.call_tool.assert_not_called()


def test_manage_positions_sells_position_past_stop_but_leaves_tracked_until_fill_confirmed():
    # Placing the exit sell only means the broker ACCEPTED it, not that it
    # filled (a GTC limit order can sit unfilled on a gap/halt/illiquidity) --
    # tracking must not be cleared on mere acceptance, only once a later run
    # confirms the ticker is genuinely no longer held.
    positions = {"AAPL": _tracked_position(stop=95.0, target=110.0, opened_date=main.datetime.date.today().isoformat())}
    positions_data = {"data": {"positions": [{"symbol": "AAPL", "quantity": "1"}]}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client(snapshots=[_snapshot("AAPL", 90.0)])
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock(return_value={"status": "success"})

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    gateway.place_equity_order.assert_called_once()
    sold_plan = gateway.place_equity_order.call_args[0][0]
    assert sold_plan.ticker == "AAPL"
    assert sold_plan.bias is TradeBias.SHORT  # closing a LONG position is a sell
    assert sold_plan.shares == 1
    mock_remove.assert_not_called()


def test_manage_positions_skips_duplicate_exit_while_sell_order_still_resting():
    # A prior run already placed the exit sell (still resting, unfilled) --
    # this run must not place a second one.
    positions = {"AAPL": _tracked_position(stop=95.0, target=110.0, opened_date=main.datetime.date.today().isoformat())}
    positions_data = {"data": {"positions": [{"symbol": "AAPL", "quantity": "1"}]}}
    orders_data = {"data": {"orders": [{"symbol": "AAPL", "state": "confirmed", "id": "exit-1", "side": "sell"}]}}

    client = _mock_management_client(snapshots=[_snapshot("AAPL", 90.0)])
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    gateway.place_equity_order.assert_not_called()
    mock_remove.assert_not_called()


def test_manage_positions_sells_actual_held_quantity_not_recorded_entry_size():
    # Tracked state remembers the ORIGINAL entry order size (10), but the
    # account only actually holds 5 (a partial fill) -- the exit must sell
    # what's actually held, not what was originally recorded.
    positions = {"AAPL": _tracked_position(stop=95.0, target=110.0, shares=10, opened_date=main.datetime.date.today().isoformat())}
    positions_data = {"data": {"positions": [{"symbol": "AAPL", "quantity": "5"}]}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client(snapshots=[_snapshot("AAPL", 90.0)])
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock(return_value={"status": "success"})

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    sold_plan = gateway.place_equity_order.call_args[0][0]
    assert sold_plan.shares == 5


def test_manage_positions_exit_of_short_position_buys_to_cover():
    positions = {"AAPL": _tracked_position(
        bias=TradeBias.SHORT.value, stop=105.0, target=90.0, opened_date=main.datetime.date.today().isoformat(),
    )}
    positions_data = {"data": {"positions": [{"symbol": "AAPL", "quantity": "1"}]}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client(snapshots=[_snapshot("AAPL", 106.0)])  # stop breached for a SHORT
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock(return_value={"status": "success"})

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    sold_plan = gateway.place_equity_order.call_args[0][0]
    assert sold_plan.bias is TradeBias.LONG  # buy-to-cover, not another sell


def test_manage_positions_leaves_in_bounds_position_alone():
    positions = {"AAPL": _tracked_position(stop=95.0, target=110.0, opened_date=main.datetime.date.today().isoformat())}
    positions_data = {"data": {"positions": [{"symbol": "AAPL", "quantity": "1"}]}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client(snapshots=[_snapshot("AAPL", 102.0)])
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    gateway.place_equity_order.assert_not_called()
    mock_remove.assert_not_called()


def test_manage_positions_uses_fill_confirmed_date_not_opened_date_for_time_stop():
    # opened_date is ancient (would trip time_stop on its own), but
    # fill_confirmed_date is today -- decide_exit must use the latter.
    positions = {"AAPL": _tracked_position(
        stop=50.0, target=200.0, opened_date="2020-01-01", fill_confirmed_date=main.datetime.date.today().isoformat(),
    )}
    positions_data = {"data": {"positions": [{"symbol": "AAPL", "quantity": "1"}]}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client(snapshots=[_snapshot("AAPL", 100.0)])  # neither stop nor target hit
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    gateway.place_equity_order.assert_not_called()  # no premature time_stop
    mock_remove.assert_not_called()


def test_manage_positions_confirms_fill_on_first_observation_of_held_position():
    positions = {"AAPL": _tracked_position(
        stop=95.0, target=110.0, opened_date=main.datetime.date.today().isoformat(), fill_confirmed_date=None,
    )}
    positions_data = {"data": {"positions": [{"symbol": "AAPL", "quantity": "1"}]}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client(snapshots=[_snapshot("AAPL", 102.0)])
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    with patch.object(main, "load_positions", return_value=positions), \
         patch.object(main, "confirm_fill") as mock_confirm, \
         patch.object(main, "remove_position"):
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    mock_confirm.assert_called_once()
    assert mock_confirm.call_args[0][0] == "AAPL"


def test_manage_positions_first_observation_of_phantom_position_does_not_remove():
    # A single "not held, not pending" observation only flags it (a transient
    # thin/empty get_equity_positions response shouldn't wipe tracking for a
    # position that's still genuinely held) -- no sell attempt either way.
    positions = {"AAPL": _tracked_position()}
    positions_data = {"data": {"positions": []}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client()
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    p1, p2, p3 = _patched_position_state(positions)
    with patch.object(main, "mark_pending_removal", return_value=False), p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    gateway.place_equity_order.assert_not_called()
    client.call_tool.assert_not_called()
    mock_remove.assert_not_called()


def test_manage_positions_removes_phantom_position_on_confirmed_second_absence():
    # mark_pending_removal returning True means this ticker was ALSO absent on
    # a prior run -- now safe to actually clear tracked state.
    positions = {"AAPL": _tracked_position()}
    positions_data = {"data": {"positions": []}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client()
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock()

    p1, p2, p3 = _patched_position_state(positions)
    with patch.object(main, "mark_pending_removal", return_value=True), p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    gateway.place_equity_order.assert_not_called()
    client.call_tool.assert_not_called()
    mock_remove.assert_called_once_with("AAPL")


def test_manage_positions_dry_run_routes_sell_through_mocked_gateway():
    positions = {"AAPL": _tracked_position(stop=95.0, target=110.0, opened_date=main.datetime.date.today().isoformat())}
    positions_data = {"data": {"positions": [{"symbol": "AAPL", "quantity": "1"}]}}
    orders_data = {"data": {"orders": []}}

    client = _mock_management_client(snapshots=[_snapshot("AAPL", 90.0)])
    gateway = MagicMock()
    gateway.place_equity_order = AsyncMock(return_value={"status": "dry_run"})

    p1, p2, p3 = _patched_position_state(positions)
    with p1, p2, p3 as mock_remove:
        asyncio.run(main._manage_open_positions(client, gateway, positions_data, orders_data))

    gateway.place_equity_order.assert_called_once()
    mock_remove.assert_not_called()


from execution.paper_order_gateway import PaperOrderGateway
from execution.paper_portfolio import PaperPortfolio, PaperPosition
from execution.position_state import load_positions as _load_positions_for_test
from execution.position_state import save_positions as _save_positions_for_test


def _paper_portfolio(cash=400.0, positions=None):
    return PaperPortfolio(
        cash=cash, starting_balance=500.0, positions=positions or {}, created_at="t0", updated_at="t0",
    )


def test_manage_paper_positions_sells_on_stop_breach():
    _save_positions_for_test(
        {"AAPL": _tracked_position(stop=95.0, target=110.0, opened_date="2026-07-01", fill_confirmed_date="2026-07-01")},
        main.PAPER_POSITIONS_STATE_PATH,
    )
    portfolio = _paper_portfolio(positions={"AAPL": PaperPosition(ticker="AAPL", shares=1, avg_cost=100.0)})
    gateway = PaperOrderGateway(portfolio, main.PAPER_PORTFOLIO_PATH)

    asyncio.run(main._manage_paper_positions(gateway, portfolio, {"AAPL": 90.0}))

    assert "AAPL" not in portfolio.positions
    assert portfolio.cash == 490.0  # 400 + 1 share sold @ $90
    assert _load_positions_for_test(main.PAPER_POSITIONS_STATE_PATH) == {}


def test_manage_paper_positions_leaves_in_bounds_position_alone():
    _save_positions_for_test(
        {"AAPL": _tracked_position(stop=95.0, target=110.0, opened_date="2026-07-01", fill_confirmed_date="2026-07-01")},
        main.PAPER_POSITIONS_STATE_PATH,
    )
    portfolio = _paper_portfolio(positions={"AAPL": PaperPosition(ticker="AAPL", shares=1, avg_cost=100.0)})
    gateway = PaperOrderGateway(portfolio, main.PAPER_PORTFOLIO_PATH)

    asyncio.run(main._manage_paper_positions(gateway, portfolio, {"AAPL": 102.0}))

    assert "AAPL" in portfolio.positions
    assert len(_load_positions_for_test(main.PAPER_POSITIONS_STATE_PATH)) == 1


def test_manage_paper_positions_cleans_up_phantom_without_sell_attempt():
    _save_positions_for_test(
        {"AAPL": _tracked_position(opened_date="2026-07-01", fill_confirmed_date="2026-07-01")},
        main.PAPER_POSITIONS_STATE_PATH,
    )
    portfolio = _paper_portfolio(positions={})  # not actually held -- state drift

    gateway = PaperOrderGateway(portfolio, main.PAPER_PORTFOLIO_PATH)

    asyncio.run(main._manage_paper_positions(gateway, portfolio, {"AAPL": 100.0}))

    assert _load_positions_for_test(main.PAPER_POSITIONS_STATE_PATH) == {}


def test_manage_paper_positions_quote_failure_skips_without_crash():
    _save_positions_for_test(
        {"AAPL": _tracked_position(stop=95.0, target=110.0, opened_date="2026-07-01", fill_confirmed_date="2026-07-01")},
        main.PAPER_POSITIONS_STATE_PATH,
    )
    portfolio = _paper_portfolio(positions={"AAPL": PaperPosition(ticker="AAPL", shares=1, avg_cost=100.0)})
    gateway = PaperOrderGateway(portfolio, main.PAPER_PORTFOLIO_PATH)

    asyncio.run(main._manage_paper_positions(gateway, portfolio, {}))  # no quote for AAPL

    assert "AAPL" in portfolio.positions


def test_run_paper_records_position_on_fill_and_exits_it_next_run():
    client = _mock_client([_snapshot("AAPL", 150.0)])
    with patch("data.robinhood_mcp_client.RobinhoodMCPClient", return_value=client), \
         patch.object(main, "check_market_regime", return_value=True), \
         patch.object(main, "HeadAgent") as MockHeadAgent:
        MockHeadAgent.return_value.build_watchlist.return_value = [_plan("AAPL", entry=150.0, shares=1)]
        asyncio.run(main.run_paper(["AAPL"], "risk_off", None))

    tracked = _load_positions_for_test(main.PAPER_POSITIONS_STATE_PATH)
    assert "AAPL" in tracked
    assert tracked["AAPL"].stop_loss == 145.0  # entry(150) - 5, from _plan()
    assert tracked["AAPL"].fill_confirmed_date is not None

    # Next run: price has dropped through the recorded stop -- the position
    # should be automatically exited before any re-entry screening happens.
    client2 = _mock_client([_snapshot("AAPL", 140.0)])
    with patch("data.robinhood_mcp_client.RobinhoodMCPClient", return_value=client2), \
         patch.object(main, "check_market_regime", return_value=True), \
         patch.object(main, "HeadAgent") as MockHeadAgent2:
        MockHeadAgent2.return_value.build_watchlist.return_value = []
        asyncio.run(main.run_paper(["AAPL"], "risk_off", None))

    assert _load_positions_for_test(main.PAPER_POSITIONS_STATE_PATH) == {}
    with open(main.PAPER_PORTFOLIO_PATH) as f:
        data = json.load(f)
    assert "AAPL" not in data["positions"]


def test_filter_off_never_claims_to_block():
    assert "informational only" in _format_regime_status(False, use_regime_filter=False)
    assert "informational only" in _format_regime_status(True, use_regime_filter=False)


def test_filter_on_and_market_down_reports_blocking():
    assert "blocking new longs" in _format_regime_status(False, use_regime_filter=True)


def test_filter_on_and_market_up_does_not_claim_blocking():
    # Regression: this previously said "blocking new longs" even when SPY was
    # in an uptrend and nothing was actually being blocked (only checked
    # use_regime_filter, never market_in_uptrend itself).
    status = _format_regime_status(True, use_regime_filter=True)
    assert "blocking new longs" not in status
    assert "not blocking" in status


def test_filter_on_and_regime_unknown_does_not_claim_blocking():
    status = _format_regime_status(None, use_regime_filter=True)
    assert "blocking new longs" not in status
    assert "not blocking" in status
