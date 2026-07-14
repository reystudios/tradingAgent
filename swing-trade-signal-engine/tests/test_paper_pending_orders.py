import json
import os

from execution.paper_pending_orders import (
    load_pending_orders,
    record_pending_order,
    remove_pending_order,
    save_pending_orders,
)


def test_missing_file_loads_empty(tmp_path):
    path = str(tmp_path / "orders.json")
    assert load_pending_orders(path) == {}


def test_record_and_load_round_trip(tmp_path):
    path = str(tmp_path / "orders.json")
    record_pending_order("AAPL", "sell", target_price=105.0, shares=2, reason="target", path=path)

    orders = load_pending_orders(path)
    assert orders["AAPL"].side == "sell"
    assert orders["AAPL"].target_price == 105.0
    assert orders["AAPL"].shares == 2


def test_remove_pending_order_deletes(tmp_path):
    path = str(tmp_path / "orders.json")
    record_pending_order("AAPL", "buy", target_price=95.0, shares=1, reason="discount", path=path)

    remove_pending_order("AAPL", path=path)
    assert load_pending_orders(path) == {}


def test_record_overwrites_existing_pending_order_for_same_ticker(tmp_path):
    path = str(tmp_path / "orders.json")
    record_pending_order("AAPL", "buy", target_price=95.0, shares=1, reason="discount", path=path)
    record_pending_order("AAPL", "sell", target_price=110.0, shares=1, reason="target", path=path)

    orders = load_pending_orders(path)
    assert len(orders) == 1
    assert orders["AAPL"].side == "sell"


def test_save_leaves_no_lingering_tmp_file(tmp_path):
    path = str(tmp_path / "orders.json")
    save_pending_orders({}, path)

    assert not os.path.exists(f"{path}.tmp")
    assert os.path.exists(path)
