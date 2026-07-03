import os

import pytest

from scheduler.registry import StrategySpec, get_slot, load_registry

FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "fixtures", "slots_test.yaml")


def test_load_registry_parses_entries():
    registry = load_registry(FIXTURE_PATH)
    assert "echo_slot" in registry
    specs = registry["echo_slot"]
    assert len(specs) == 1
    assert specs[0] == StrategySpec(
        name="echo_strategy",
        module="tests.fixtures.echo_strategy",
        args=["--message", "hello"],
        timeout_seconds=10,
        singleton=False,
    )


def test_load_registry_keeps_explicit_empty_slot():
    registry = load_registry(FIXTURE_PATH)
    assert "empty_slot" in registry
    assert registry["empty_slot"] == []


def test_load_registry_commented_out_entries_are_absent():
    registry = load_registry(FIXTURE_PATH)
    assert "disabled_slot" not in registry


def test_get_slot_missing_raises_keyerror():
    registry = load_registry(FIXTURE_PATH)
    with pytest.raises(KeyError):
        get_slot(registry, "does_not_exist")


def test_load_registry_missing_file_raises():
    with pytest.raises(FileNotFoundError):
        load_registry("/nonexistent/path/slots.yaml")


def test_load_registry_missing_required_key_raises(tmp_path):
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("some_slot:\n  - name: missing_module\n")
    with pytest.raises(ValueError):
        load_registry(str(bad_yaml))
