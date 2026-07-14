import json

from agents.head_agent import TradeBias, TradePlan
from execution.position_state import (
    PositionState,
    clear_pending_removal,
    confirm_fill,
    decide_exit,
    load_positions,
    mark_pending_removal,
    record_position,
    remove_position,
    save_positions,
)


def _long_position(stop=95.0, target=110.0) -> PositionState:
    return PositionState(
        ticker="AAPL", bias=TradeBias.LONG.value, entry_trigger=100.0,
        stop_loss=stop, target_1=target, shares=1, opened_date="2026-07-01", order_id="ord-1",
    )


def _short_position(stop=105.0, target=90.0) -> PositionState:
    return PositionState(
        ticker="AAPL", bias=TradeBias.SHORT.value, entry_trigger=100.0,
        stop_loss=stop, target_1=target, shares=1, opened_date="2026-07-01", order_id="ord-1",
    )


def _plan(ticker="AAPL", bias=TradeBias.LONG) -> TradePlan:
    return TradePlan(
        ticker=ticker, bias=bias, entry_trigger=100.0, stop_loss=95.0, target_1=110.0,
        target_2=None, shares=1, max_dollar_risk=5.0, risk_per_share=5.0,
        reward_to_risk_target_1=2.0, setup_score=80.0, reason="test", invalidation="test",
    )


def test_missing_file_loads_empty(tmp_path):
    path = str(tmp_path / "positions.json")
    assert load_positions(path) == {}


def test_save_and_load_round_trip(tmp_path):
    path = str(tmp_path / "positions.json")
    positions = {"AAPL": _long_position()}
    save_positions(positions, path)

    loaded = load_positions(path)
    assert loaded == positions


def test_record_position_persists_and_remove_position_deletes(tmp_path):
    path = str(tmp_path / "positions.json")
    record_position("AAPL", _plan(), order_id="ord-1", opened_date="2026-07-01", path=path)

    positions = load_positions(path)
    assert positions["AAPL"].stop_loss == 95.0
    assert positions["AAPL"].order_id == "ord-1"

    remove_position("AAPL", path=path)
    assert load_positions(path) == {}


def test_decide_exit_long_stop_hit():
    assert decide_exit(_long_position(), current_price=94.0, holding_days=3) == "stop"


def test_decide_exit_long_target_hit():
    assert decide_exit(_long_position(), current_price=111.0, holding_days=3) == "target"


def test_decide_exit_long_no_exit_yet():
    assert decide_exit(_long_position(), current_price=102.0, holding_days=3) is None


def test_decide_exit_long_time_stop():
    assert decide_exit(_long_position(), current_price=102.0, holding_days=20) == "time_stop"


def test_decide_exit_short_stop_hit():
    assert decide_exit(_short_position(), current_price=106.0, holding_days=3) == "stop"


def test_decide_exit_short_target_hit():
    assert decide_exit(_short_position(), current_price=89.0, holding_days=3) == "target"


def test_decide_exit_short_no_exit_yet():
    assert decide_exit(_short_position(), current_price=98.0, holding_days=3) is None


def test_decide_exit_short_time_stop():
    assert decide_exit(_short_position(), current_price=98.0, holding_days=20) == "time_stop"


def test_record_position_defaults_fill_confirmed_date_to_none(tmp_path):
    path = str(tmp_path / "positions.json")
    record_position("AAPL", _plan(), order_id="ord-1", opened_date="2026-07-01", path=path)

    assert load_positions(path)["AAPL"].fill_confirmed_date is None


def test_confirm_fill_sets_date_once(tmp_path):
    path = str(tmp_path / "positions.json")
    record_position("AAPL", _plan(), order_id="ord-1", opened_date="2026-07-01", path=path)

    confirm_fill("AAPL", "2026-07-03", path=path)
    assert load_positions(path)["AAPL"].fill_confirmed_date == "2026-07-03"

    # Second call must not overwrite an already-confirmed date.
    confirm_fill("AAPL", "2026-07-05", path=path)
    assert load_positions(path)["AAPL"].fill_confirmed_date == "2026-07-03"


def test_confirm_fill_is_a_noop_for_untracked_ticker(tmp_path):
    path = str(tmp_path / "positions.json")
    confirm_fill("GHOST", "2026-07-03", path=path)
    assert load_positions(path) == {}


def test_mark_pending_removal_first_observation_flags_but_does_not_confirm(tmp_path):
    path = str(tmp_path / "positions.json")
    record_position("AAPL", _plan(), order_id="ord-1", opened_date="2026-07-01", path=path)

    confirmed = mark_pending_removal("AAPL", "2026-07-10", path=path)
    assert confirmed is False
    assert load_positions(path)["AAPL"].pending_removal_since == "2026-07-10"


def test_mark_pending_removal_second_observation_confirms(tmp_path):
    path = str(tmp_path / "positions.json")
    record_position("AAPL", _plan(), order_id="ord-1", opened_date="2026-07-01", path=path)

    mark_pending_removal("AAPL", "2026-07-10", path=path)
    confirmed = mark_pending_removal("AAPL", "2026-07-11", path=path)
    assert confirmed is True
    # mark_pending_removal never removes anything itself -- it only reports
    # confirmation; the caller decides whether to call remove_position().
    assert "AAPL" in load_positions(path)


def test_mark_pending_removal_is_a_noop_for_untracked_ticker(tmp_path):
    path = str(tmp_path / "positions.json")
    assert mark_pending_removal("GHOST", "2026-07-10", path=path) is False
    assert load_positions(path) == {}


def test_clear_pending_removal_resets_the_flag(tmp_path):
    path = str(tmp_path / "positions.json")
    record_position("AAPL", _plan(), order_id="ord-1", opened_date="2026-07-01", path=path)

    mark_pending_removal("AAPL", "2026-07-10", path=path)
    assert load_positions(path)["AAPL"].pending_removal_since == "2026-07-10"

    clear_pending_removal("AAPL", path=path)
    assert load_positions(path)["AAPL"].pending_removal_since is None

    # Now a fresh absence starts the two-observation count over, rather than
    # confirming immediately off the stale earlier flag.
    confirmed = mark_pending_removal("AAPL", "2026-07-15", path=path)
    assert confirmed is False


def test_clear_pending_removal_is_a_noop_for_untracked_ticker(tmp_path):
    path = str(tmp_path / "positions.json")
    clear_pending_removal("GHOST", path=path)  # must not raise
    assert load_positions(path) == {}
