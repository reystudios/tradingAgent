"""
Persisted simulated portfolio for ACCOUNT_MODE=paper. See config.py's
AccountMode/PAPER_* constants and CLAUDE.md's mode matrix.

Reuses TradePlan directly as the fill input -- no separate Fill dataclass --
since it's the exact same object OrderGateway/execute_trade already consume,
with TradeBias.LONG/SHORT read as buy/sell side.
"""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Dict, List

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import TradePlan
from execution.atomic_json import atomic_write_json, read_json_or_default

SCHEMA_VERSION = 1


@dataclass
class PaperPosition:
    ticker: str
    shares: int
    avg_cost: float


@dataclass
class PaperPortfolio:
    cash: float
    starting_balance: float
    positions: Dict[str, PaperPosition] = field(default_factory=dict)
    realized_pnl: float = 0.0
    fill_log: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    schema_version: int = SCHEMA_VERSION

    def fill_buy(self, plan: TradePlan) -> Dict[str, Any]:
        cost = plan.shares * plan.entry_trigger
        if plan.shares <= 0 or cost > self.cash:
            return self._reject(plan, "buy", reason="insufficient cash or non-positive shares")

        existing = self.positions.get(plan.ticker)
        if existing is None:
            self.positions[plan.ticker] = PaperPosition(
                ticker=plan.ticker, shares=plan.shares, avg_cost=plan.entry_trigger
            )
        else:
            total_shares = existing.shares + plan.shares
            weighted_cost = (existing.shares * existing.avg_cost + plan.shares * plan.entry_trigger) / total_shares
            self.positions[plan.ticker] = PaperPosition(
                ticker=plan.ticker, shares=total_shares, avg_cost=weighted_cost
            )

        self.cash -= cost
        return self._record_fill(plan, "buy", status="paper_filled")

    def fill_sell(self, plan: TradePlan) -> Dict[str, Any]:
        existing = self.positions.get(plan.ticker)
        if existing is None or plan.shares <= 0 or plan.shares > existing.shares:
            return self._reject(plan, "sell", reason="ticker not held or oversized sell")

        proceeds = plan.shares * plan.entry_trigger
        realized = (plan.entry_trigger - existing.avg_cost) * plan.shares
        self.cash += proceeds
        self.realized_pnl += realized

        remaining_shares = existing.shares - plan.shares
        if remaining_shares == 0:
            del self.positions[plan.ticker]
        else:
            self.positions[plan.ticker] = replace(existing, shares=remaining_shares)

        return self._record_fill(plan, "sell", status="paper_filled", realized_pnl=realized)

    def _reject(self, plan: TradePlan, side: str, reason: str) -> Dict[str, Any]:
        return self._record_fill(plan, side, status="paper_rejected", reason=reason)

    def _record_fill(self, plan: TradePlan, side: str, status: str, **extra: Any) -> Dict[str, Any]:
        timestamp = _now_iso()
        entry: Dict[str, Any] = {
            "timestamp": timestamp,
            "ticker": plan.ticker,
            "side": side,
            "shares": plan.shares,
            "price": plan.entry_trigger,
            "status": status,
            **extra,
        }
        self.fill_log.append(entry)
        self.updated_at = timestamp
        return entry


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _portfolio_to_dict(portfolio: PaperPortfolio) -> Dict[str, Any]:
    data = asdict(portfolio)
    return data


def _portfolio_from_dict(data: Dict[str, Any]) -> PaperPortfolio:
    positions = {
        ticker: PaperPosition(**pos) for ticker, pos in data.get("positions", {}).items()
    }
    return PaperPortfolio(
        cash=data["cash"],
        starting_balance=data["starting_balance"],
        positions=positions,
        realized_pnl=data.get("realized_pnl", 0.0),
        fill_log=data.get("fill_log", []),
        created_at=data.get("created_at", ""),
        updated_at=data.get("updated_at", ""),
        schema_version=data.get("schema_version", SCHEMA_VERSION),
    )


def load_portfolio(path: str, starting_balance: float) -> PaperPortfolio:
    """
    Missing file -> create fresh at starting_balance, persist, return. Existing
    file -> load and ignore starting_balance entirely; state persists across
    runs by design, it never silently resets. Corrupt JSON raises rather than
    silently resetting -- a quiet reset would erase real P&L history.
    """
    if not os.path.exists(path):
        now = _now_iso()
        portfolio = PaperPortfolio(
            cash=starting_balance,
            starting_balance=starting_balance,
            created_at=now,
            updated_at=now,
        )
        save_portfolio(portfolio, path)
        return portfolio

    data = read_json_or_default(path, None)
    return _portfolio_from_dict(data)


def save_portfolio(portfolio: PaperPortfolio, path: str) -> None:
    atomic_write_json(path, _portfolio_to_dict(portfolio))
