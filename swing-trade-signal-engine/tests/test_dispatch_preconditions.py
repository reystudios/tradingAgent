import datetime
import os

from scheduler import dispatch, process_runner

FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "fixtures", "slots_test.yaml")


def _read_orchestrator_log_tail():
    # Reads process_runner's *current* ORCHESTRATOR_LOG_PATH (module attribute
    # lookup, not a copied import) so each test's monkeypatched tmp_path log is
    # what gets read, not the real, ever-growing production log file.
    log_path = process_runner.ORCHESTRATOR_LOG_PATH
    if not os.path.exists(log_path):
        return ""
    with open(log_path) as f:
        return f.read()


def test_kill_switch_skips_slot_without_spawning(tmp_path, monkeypatch):
    kill_switch_path = tmp_path / "KILL_SWITCH"
    kill_switch_path.write_text("")
    monkeypatch.setattr(dispatch, "KILL_SWITCH_PATH", str(kill_switch_path))
    monkeypatch.setattr(process_runner, "ORCHESTRATOR_LOG_PATH", str(tmp_path / "orchestrator.log"))

    exit_code = dispatch.dispatch("echo_slot", registry_path=FIXTURE_PATH)

    assert exit_code == 0
    log_tail = _read_orchestrator_log_tail()
    assert "SKIPPED" in log_tail
    assert "kill_switch" in log_tail


def test_market_closed_skips_slot_without_spawning(tmp_path, monkeypatch):
    monkeypatch.setattr(dispatch, "is_market_open_today", lambda *a, **kw: False)
    monkeypatch.setattr(dispatch, "kill_switch_active", lambda *a, **kw: False)
    monkeypatch.setattr(process_runner, "ORCHESTRATOR_LOG_PATH", str(tmp_path / "orchestrator.log"))

    exit_code = dispatch.dispatch("echo_slot", registry_path=FIXTURE_PATH)

    assert exit_code == 0
    log_tail = _read_orchestrator_log_tail()
    assert "SKIPPED" in log_tail
    assert "market_closed" in log_tail


def test_normal_trading_day_spawns_registered_strategy(tmp_path, monkeypatch):
    monkeypatch.setattr(dispatch, "is_market_open_today", lambda *a, **kw: True)
    monkeypatch.setattr(dispatch, "kill_switch_active", lambda *a, **kw: False)
    monkeypatch.setattr(dispatch, "log_high_impact_events", lambda *a, **kw: None)
    monkeypatch.setattr(process_runner, "ORCHESTRATOR_LOG_PATH", str(tmp_path / "orchestrator.log"))

    exit_code = dispatch.dispatch("echo_slot", registry_path=FIXTURE_PATH)

    assert exit_code == 0
    log_tail = _read_orchestrator_log_tail()
    assert "strategy=echo_strategy" in log_tail
    assert "exit=0" in log_tail


def test_is_market_open_today_false_on_known_holiday():
    # July 4, 2026 is a Saturday-observed... use a fixed unambiguous NYSE holiday: Christmas.
    christmas = datetime.date(2026, 12, 25)
    assert dispatch.is_market_open_today(christmas) is False


def test_is_market_open_today_true_on_known_trading_day():
    # A plain Tuesday with no holiday overlap.
    trading_day = datetime.date(2026, 7, 7)
    assert dispatch.is_market_open_today(trading_day) is True
