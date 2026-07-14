"""
Shared atomic JSON persistence for every execution/*.py state file
(paper_portfolio.py, position_state.py, paper_pending_orders.py). Centralized
so a future fix (corrupt-file handling, fsync, etc.) lands once instead of
needing to be ported across every module that persists state this way.
"""

from __future__ import annotations

import json
import os
from typing import Any


def read_json_or_default(path: str, default: Any) -> Any:
    if not os.path.exists(path):
        return default
    with open(path, "r") as f:
        return json.load(f)


def atomic_write_json(path: str, data: Any) -> None:
    """Write to a `.tmp` file, then os.replace over the real path."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp_path, path)


__all__ = ["atomic_write_json", "read_json_or_default"]
