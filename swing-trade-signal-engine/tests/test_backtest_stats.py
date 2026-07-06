import pandas as pd

from agents.head_agent import TradeBias
from backtest.fills import SimulatedTrade
from backtest.stats import compute_stats


def _trade(realized_r: float, exit_date: str, holding_days: int = 5) -> SimulatedTrade:
    return SimulatedTrade(
        ticker="TEST",
        bias=TradeBias.LONG,
        entry_trigger=100.0,
        stop_loss=97.0,
        target_1=105.25,
        risk_per_share=3.0,
        fill_date=pd.Timestamp(exit_date) - pd.Timedelta(days=holding_days),
        fill_price=100.0,
        exit_date=pd.Timestamp(exit_date),
        exit_price=100.0 + realized_r * 3.0,
        exit_reason="target" if realized_r > 0 else "stop",
        realized_r=realized_r,
        holding_days=holding_days,
    )


def test_empty_trade_list_returns_zeroed_stats():
    stats = compute_stats([])
    assert stats.trade_count == 0
    assert stats.win_rate == 0.0
    assert stats.expectancy_r == 0.0
    assert stats.max_drawdown_r == 0.0


def test_win_rate_and_expectancy():
    trades = [
        _trade(1.75, "2024-01-05"),
        _trade(1.75, "2024-01-10"),
        _trade(-1.0, "2024-01-15"),
        _trade(-1.0, "2024-01-20"),
    ]
    stats = compute_stats(trades)
    assert stats.trade_count == 4
    assert stats.win_rate == 50.0
    assert round(stats.expectancy_r, 4) == round((1.75 + 1.75 - 1.0 - 1.0) / 4, 4)
    assert stats.avg_win_r == 1.75
    assert stats.avg_loss_r == -1.0


def test_max_drawdown_on_cumulative_r_curve():
    # Cumulative R path: +2, +1 (peak=2, dd=1), -1 (peak=2, dd=2), +3 (new peak=4)
    trades = [
        _trade(2.0, "2024-01-01"),
        _trade(-1.0, "2024-01-02"),
        _trade(-2.0, "2024-01-03"),
        _trade(3.0, "2024-01-04"),
    ]
    stats = compute_stats(trades)
    # cumulative: 2, 1, -1, 2 -- peak reaches 2 before dropping to -1 -> drawdown of 3
    assert stats.max_drawdown_r == 3.0


def test_stats_sort_by_exit_date_regardless_of_input_order():
    trades = [
        _trade(-2.0, "2024-03-01"),
        _trade(2.0, "2024-01-01"),
    ]
    stats = compute_stats(trades)
    # Sorted by exit_date: +2 first (peak=2), then -2 (cumulative=0, drawdown=2)
    assert stats.max_drawdown_r == 2.0


def test_avg_holding_days():
    trades = [_trade(1.0, "2024-01-05", holding_days=4), _trade(-1.0, "2024-01-10", holding_days=10)]
    stats = compute_stats(trades)
    assert stats.avg_holding_days == 7.0
