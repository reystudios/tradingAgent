"""
Pure aggregation of simulated trades into summary statistics.

No pandas/network dependency — operates on a plain list of SimulatedTrade.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

from .fills import SimulatedTrade


@dataclass(frozen=True)
class BacktestStats:
    """Summary statistics for a pool of completed simulated trades."""

    trade_count: int
    win_rate: float  # percent, 0-100
    expectancy_r: float  # mean realized R across all trades
    avg_win_r: float
    avg_loss_r: float
    max_drawdown_r: float  # peak-to-trough on the cumulative-R curve
    avg_holding_days: float


def compute_stats(trades: List[SimulatedTrade]) -> BacktestStats:
    """Aggregate a list of completed trades into BacktestStats."""
    if not trades:
        return BacktestStats(
            trade_count=0,
            win_rate=0.0,
            expectancy_r=0.0,
            avg_win_r=0.0,
            avg_loss_r=0.0,
            max_drawdown_r=0.0,
            avg_holding_days=0.0,
        )

    ordered = sorted(trades, key=lambda t: t.exit_date)
    r_values = [t.realized_r for t in ordered]

    wins = [r for r in r_values if r > 0]
    losses = [r for r in r_values if r <= 0]

    return BacktestStats(
        trade_count=len(ordered),
        win_rate=100.0 * len(wins) / len(ordered),
        expectancy_r=sum(r_values) / len(ordered),
        avg_win_r=(sum(wins) / len(wins)) if wins else 0.0,
        avg_loss_r=(sum(losses) / len(losses)) if losses else 0.0,
        max_drawdown_r=_max_drawdown(r_values),
        avg_holding_days=sum(t.holding_days for t in ordered) / len(ordered),
    )


def _max_drawdown(r_values: List[float]) -> float:
    """Largest peak-to-trough drop on the cumulative-R curve, in R."""
    cumulative = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in r_values:
        cumulative += r
        peak = max(peak, cumulative)
        max_dd = max(max_dd, peak - cumulative)
    return max_dd
