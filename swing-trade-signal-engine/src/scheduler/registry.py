"""
Loads and validates the strategy registry (slots.yaml): which strategies get
spawned for each named trigger slot.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import yaml

DEFAULT_REGISTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slots.yaml")


@dataclass(frozen=True)
class StrategySpec:
    """One strategy to spawn for a slot."""

    name: str
    module: str
    args: List[str] = field(default_factory=list)
    timeout_seconds: int = 300
    singleton: bool = False


def load_registry(path: Optional[str] = None) -> Dict[str, List[StrategySpec]]:
    """Load and validate slots.yaml (or an alternate path, e.g. for tests)."""
    registry_path = path or DEFAULT_REGISTRY_PATH
    if not os.path.exists(registry_path):
        raise FileNotFoundError(f"Registry file not found: {registry_path}")

    with open(registry_path, "r") as f:
        raw = yaml.safe_load(f) or {}

    registry: Dict[str, List[StrategySpec]] = {}
    for slot_name, entries in raw.items():
        if entries is None:
            entries = []
        specs = []
        for entry in entries:
            if "name" not in entry or "module" not in entry:
                raise ValueError(
                    f"Slot '{slot_name}' has an entry missing required 'name'/'module' keys: {entry}"
                )
            specs.append(
                StrategySpec(
                    name=entry["name"],
                    module=entry["module"],
                    args=list(entry.get("args") or []),
                    timeout_seconds=int(entry.get("timeout_seconds", 300)),
                    singleton=bool(entry.get("singleton", False)),
                )
            )
        registry[slot_name] = specs
    return registry


def get_slot(registry: Dict[str, List[StrategySpec]], slot_name: str) -> List[StrategySpec]:
    if slot_name not in registry:
        raise KeyError(f"Unknown slot '{slot_name}'. Known slots: {sorted(registry.keys())}")
    return registry[slot_name]
