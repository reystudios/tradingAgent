"""
Order Gateway: the single chokepoint for all order placement (equity and options)
across every strategy in this repo.

Every strategy — existing (main.py, etf_scalper.py, synthetic_wheel.py,
morning_scalp_daemon.py) and new (strategies/options_wheel.py) — routes order
placement through an OrderGateway instance instead of calling
RobinhoodMCPClient.execute_trade()/execute_option_trade() directly. This
guarantees dry-run gating can never be accidentally skipped by one script rolling
its own logic, and gives one place to reason about "did anything real ever get
sent to the broker."

Mode is decided by the TRADING_MODE env var (see config.py), defaulting to
dry_run. A script's own --dry-run/--live CLI flag, when explicitly passed, takes
precedence over the env var for that single run.
"""

from __future__ import annotations

import os
import sys
from enum import Enum
from typing import TYPE_CHECKING, Any, Dict, Optional

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import TradePlan

if TYPE_CHECKING:
    from agents.options_agent import OptionsTradePlan
    from data.robinhood_mcp_client import RobinhoodMCPClient


class TradingMode(str, Enum):
    DRY_RUN = "dry_run"
    LIVE = "live"


def get_trading_mode() -> TradingMode:
    """
    Reads TRADING_MODE from the environment, defaulting to dry_run.
    Fails closed: an unrecognized value raises rather than silently trading live.
    """
    raw = os.getenv("TRADING_MODE", "dry_run").strip().lower()
    try:
        return TradingMode(raw)
    except ValueError:
        raise ValueError(
            f"Invalid TRADING_MODE={raw!r}. Must be 'dry_run' or 'live'. "
            "Refusing to guess — fix the environment variable."
        )


class OrderGateway:
    """Single chokepoint for equity and options order placement."""

    def __init__(self, client: "RobinhoodMCPClient", mode: Optional[TradingMode] = None):
        self.client = client
        self.mode = mode if mode is not None else get_trading_mode()

    async def place_equity_order(self, plan: TradePlan) -> Dict[str, Any]:
        if self.mode is TradingMode.DRY_RUN:
            return self._log_and_mock("equity", plan)
        return await self.client.execute_trade(plan)

    async def place_option_order(self, plan: "OptionsTradePlan") -> Dict[str, Any]:
        if self.mode is TradingMode.DRY_RUN:
            return self._log_and_mock("option", plan)
        return await self.client.execute_option_trade(plan)

    def _log_and_mock(self, kind: str, plan: Any) -> Dict[str, Any]:
        print(f"[DRY-RUN BLOCKED] Would have placed {kind} order: {plan}")
        return {"status": "dry_run", "would_have": plan}
