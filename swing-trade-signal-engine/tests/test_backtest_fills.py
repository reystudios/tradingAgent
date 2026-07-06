import pandas as pd

from agents.head_agent import TradeBias, TradePlan
from backtest.fills import simulate_trade


def _bars(rows: list[tuple[str, float, float, float]]) -> pd.DataFrame:
    """rows: list of (date, high, low, close)."""
    dates = [pd.Timestamp(r[0]) for r in rows]
    return pd.DataFrame(
        {
            "High": [r[1] for r in rows],
            "Low": [r[2] for r in rows],
            "Close": [r[3] for r in rows],
        },
        index=pd.DatetimeIndex(dates),
    )


def _long_plan(entry=100.0, stop=97.0, target_1=105.25) -> TradePlan:
    return TradePlan(
        ticker="TEST",
        bias=TradeBias.LONG,
        entry_trigger=entry,
        stop_loss=stop,
        target_1=target_1,
        target_2=None,
        shares=10,
        max_dollar_risk=30.0,
        risk_per_share=round(entry - stop, 2),
        reward_to_risk_target_1=1.75,
        setup_score=70.0,
        reason="test",
        invalidation="test",
    )


def _short_plan(entry=100.0, stop=103.0, target_1=94.75) -> TradePlan:
    return TradePlan(
        ticker="TEST",
        bias=TradeBias.SHORT,
        entry_trigger=entry,
        stop_loss=stop,
        target_1=target_1,
        target_2=None,
        shares=10,
        max_dollar_risk=30.0,
        risk_per_share=round(stop - entry, 2),
        reward_to_risk_target_1=1.75,
        setup_score=70.0,
        reason="test",
        invalidation="test",
    )


def test_long_fills_when_high_reaches_entry_trigger():
    plan = _long_plan()
    future = _bars([
        ("2024-01-02", 99.0, 98.0, 98.5),   # doesn't reach entry (100)
        ("2024-01-03", 101.0, 99.5, 100.5),  # High >= 100 -> fills here
        ("2024-01-04", 102.0, 100.5, 101.5),
        ("2024-01-05", 103.0, 101.0, 102.0),
    ])
    trade = simulate_trade(plan, future)
    assert trade is not None
    assert trade.fill_date == pd.Timestamp("2024-01-03")
    assert trade.fill_price == 100.0


def test_never_fills_within_pending_window_returns_none():
    plan = _long_plan()
    # 6 days, all below entry trigger of 100 -- fill window is only 5 days.
    future = _bars([(f"2024-01-0{i}", 99.0, 97.5, 98.0) for i in range(2, 8)])
    assert simulate_trade(plan, future) is None


def test_ambiguous_bar_assumes_stop_hit_first():
    plan = _long_plan(entry=100.0, stop=97.0, target_1=105.25)
    future = _bars([
        ("2024-01-02", 100.5, 99.0, 100.0),  # fills at 100
        ("2024-01-03", 106.0, 96.0, 100.0),  # both stop (97) and target (105.25) touched
    ])
    trade = simulate_trade(plan, future)
    assert trade is not None
    assert trade.exit_reason == "stop"
    assert trade.exit_price == 97.0
    assert trade.realized_r == -1.0  # exactly 1R loss (risk_per_share = 3.0)


def test_target_hit_resolves_as_win():
    plan = _long_plan(entry=100.0, stop=97.0, target_1=105.25)
    future = _bars([
        ("2024-01-02", 100.5, 99.0, 100.0),   # fills at 100
        ("2024-01-03", 102.0, 99.5, 101.5),   # neither hit
        ("2024-01-04", 106.0, 101.0, 105.5),  # target (105.25) hit, stop (97) not
    ])
    trade = simulate_trade(plan, future)
    assert trade is not None
    assert trade.exit_reason == "target"
    assert trade.exit_price == 105.25
    assert trade.holding_days == 2
    assert round(trade.realized_r, 4) == round((105.25 - 100.0) / 3.0, 4)


def test_time_stop_after_max_holding_days():
    plan = _long_plan(entry=100.0, stop=90.0, target_1=120.0)  # wide stop/target, won't hit
    fill_bar = [("2024-01-02", 100.5, 99.0, 100.0)]
    drifting_bars = [(f"2024-02-{i:02d}", 101.0, 99.5, 100.5) for i in range(1, 25)]
    future = _bars(fill_bar + drifting_bars)
    trade = simulate_trade(plan, future)
    assert trade is not None
    assert trade.exit_reason == "time_stop"
    assert trade.holding_days == 20
    assert trade.exit_price == 100.5  # close of the 20th holding day


def test_fill_on_last_available_bar_resolves_as_same_day_time_stop():
    # Fills on the very last available bar -- nothing left to check afterward,
    # but the fill bar itself is still checked (for a same-day stop/target) and,
    # since neither hits here, resolves as an immediate time_stop rather than
    # being silently dropped.
    plan = _long_plan()
    future = _bars([("2024-01-02", 101.0, 99.0, 100.5)])
    trade = simulate_trade(plan, future)
    assert trade is not None
    assert trade.exit_reason == "time_stop"
    assert trade.exit_date == pd.Timestamp("2024-01-02")
    assert trade.exit_price == 100.5
    assert trade.holding_days == 0


def test_stop_hit_on_the_fill_day_itself_is_not_missed():
    # A wide-range reversal day: price rallies through the entry trigger (fills
    # at 100), then falls through the stop before the close -- all on the same
    # bar as the fill. This must resolve as a same-day stop-out, not be missed
    # because exit-checking used to start the day *after* the fill.
    plan = _long_plan(entry=100.0, stop=97.0, target_1=105.25)
    future = _bars([("2024-01-02", 100.5, 96.0, 97.5)])
    trade = simulate_trade(plan, future)
    assert trade is not None
    assert trade.exit_reason == "stop"
    assert trade.exit_date == pd.Timestamp("2024-01-02")
    assert trade.exit_price == 97.0
    assert trade.holding_days == 0
    assert trade.realized_r == -1.0


def test_short_fills_and_exits_on_target():
    plan = _short_plan(entry=100.0, stop=103.0, target_1=94.75)
    future = _bars([
        ("2024-01-02", 100.5, 99.5, 100.0),  # Low <= 100 -> fills at 100
        ("2024-01-03", 99.0, 94.0, 94.5),    # Low <= 94.75 target, High < 103 stop
    ])
    trade = simulate_trade(plan, future)
    assert trade is not None
    assert trade.fill_price == 100.0
    assert trade.exit_reason == "target"
    assert trade.exit_price == 94.75
    assert round(trade.realized_r, 4) == round((100.0 - 94.75) / 3.0, 4)
