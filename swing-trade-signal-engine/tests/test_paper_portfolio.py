import json
import os

import pytest

from agents.head_agent import TradeBias, TradePlan
from execution.paper_portfolio import PaperPortfolio, load_portfolio, save_portfolio


def _plan(ticker="AAPL", bias=TradeBias.LONG, entry=150.0, shares=1) -> TradePlan:
    return TradePlan(
        ticker=ticker,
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


def _fresh_portfolio(cash=500.0) -> PaperPortfolio:
    return PaperPortfolio(cash=cash, starting_balance=cash, created_at="t0", updated_at="t0")


def test_fresh_portfolio_starts_at_configured_balance(tmp_path):
    path = str(tmp_path / "portfolio.json")
    portfolio = load_portfolio(path, starting_balance=500.0)
    assert portfolio.cash == 500.0
    assert portfolio.starting_balance == 500.0
    assert portfolio.positions == {}


def test_buy_deducts_cash_and_opens_position():
    portfolio = _fresh_portfolio(cash=500.0)
    result = portfolio.fill_buy(_plan(entry=100.0, shares=2))

    assert result["status"] == "paper_filled"
    assert portfolio.cash == 300.0
    assert portfolio.positions["AAPL"].shares == 2
    assert portfolio.positions["AAPL"].avg_cost == 100.0


def test_two_buys_update_weighted_avg_cost():
    portfolio = _fresh_portfolio(cash=1000.0)
    portfolio.fill_buy(_plan(entry=100.0, shares=2))
    portfolio.fill_buy(_plan(entry=110.0, shares=2))

    pos = portfolio.positions["AAPL"]
    assert pos.shares == 4
    assert pos.avg_cost == pytest.approx(105.0)


def test_sell_updates_cash_and_realized_pnl():
    portfolio = _fresh_portfolio(cash=500.0)
    portfolio.fill_buy(_plan(entry=100.0, shares=2))
    result = portfolio.fill_sell(_plan(bias=TradeBias.SHORT, entry=110.0, shares=2))

    assert result["status"] == "paper_filled"
    assert portfolio.realized_pnl == pytest.approx(20.0)
    assert portfolio.cash == pytest.approx(300.0 + 220.0)


def test_full_close_removes_position_entirely():
    portfolio = _fresh_portfolio(cash=500.0)
    portfolio.fill_buy(_plan(entry=100.0, shares=2))
    portfolio.fill_sell(_plan(bias=TradeBias.SHORT, entry=110.0, shares=2))

    assert "AAPL" not in portfolio.positions


def test_buy_rejected_on_insufficient_cash_leaves_state_unchanged():
    portfolio = _fresh_portfolio(cash=50.0)
    result = portfolio.fill_buy(_plan(entry=100.0, shares=2))

    assert result["status"] == "paper_rejected"
    assert portfolio.cash == 50.0
    assert portfolio.positions == {}


def test_sell_rejected_on_oversized_sell_leaves_state_unchanged():
    portfolio = _fresh_portfolio(cash=500.0)
    portfolio.fill_buy(_plan(entry=100.0, shares=1))
    result = portfolio.fill_sell(_plan(bias=TradeBias.SHORT, entry=110.0, shares=5))

    assert result["status"] == "paper_rejected"
    assert portfolio.positions["AAPL"].shares == 1
    assert portfolio.realized_pnl == 0.0


def test_save_and_load_round_trip(tmp_path):
    path = str(tmp_path / "portfolio.json")
    portfolio = _fresh_portfolio(cash=500.0)
    portfolio.fill_buy(_plan(entry=100.0, shares=2))
    save_portfolio(portfolio, path)

    loaded = load_portfolio(path, starting_balance=999.0)
    assert loaded.cash == portfolio.cash
    assert loaded.positions["AAPL"].shares == 2
    assert loaded.starting_balance == 500.0  # starting_balance arg ignored on existing file


def test_missing_file_creates_and_persists(tmp_path):
    path = str(tmp_path / "nested" / "portfolio.json")
    portfolio = load_portfolio(path, starting_balance=500.0)

    assert os.path.exists(path)
    with open(path) as f:
        data = json.load(f)
    assert data["cash"] == 500.0


def test_corrupt_json_raises_instead_of_silently_resetting(tmp_path):
    path = str(tmp_path / "portfolio.json")
    with open(path, "w") as f:
        f.write("{not valid json")

    with pytest.raises(json.JSONDecodeError):
        load_portfolio(path, starting_balance=500.0)


def test_save_leaves_no_lingering_tmp_file(tmp_path):
    path = str(tmp_path / "portfolio.json")
    save_portfolio(_fresh_portfolio(), path)

    assert not os.path.exists(f"{path}.tmp")
    assert os.path.exists(path)
