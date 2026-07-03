"""
Backtest — replay RESOLVED Kalshi markets per watchlist series and report accuracy per signal
combination, WITHOUT persisting anything.

Shares its engine with the calibration seeder (`seeder.run_seed`): the same per-series resolved
-market fetch + quant/history reconstruction + combination scoring. `backtest` runs it with
persist=False (report only); `seed` runs it with persist=True (writes calibration priors).
Only quant + history are historically reconstructable; buzz/calendar/sentiment prove out live.
"""
from __future__ import annotations

from rich.console import Console
from rich.table import Table

import seeder

console = Console()


def run_backtest(limit: int = 40) -> dict:
    console.print("[bold]Replaying resolved Kalshi markets per series (report only)...[/bold]")
    res = seeder.run_seed(limit_per_series=limit, persist=False)
    by_combo = res["by_combo"]
    if not by_combo:
        console.print("[yellow]No reconstructable combinations fired. Note: only quant + history "
                      "are backtestable; buzz/calendar/sentiment must be validated in live "
                      "dry-run.[/yellow]")
        return res
    table = Table(title="Backtest — per signal combination (resolved markets)", header_style="bold cyan")
    table.add_column("Combination")
    table.add_column("Trades", justify="right")
    table.add_column("Accuracy", justify="right")
    for combo, s in sorted(by_combo.items(), key=lambda kv: kv[1]["wins"] / max(1, kv[1]["total"]), reverse=True):
        acc = round(s["wins"] / s["total"] * 100, 1) if s["total"] else 0.0
        color = "bright_green" if acc >= 60 else "yellow" if acc >= 50 else "red"
        table.add_row(combo, str(s["total"]), f"[{color}]{acc:.1f}%[/{color}]")
    console.print(table)
    console.print("[dim]quant + history only. Buzz/calendar/sentiment aren't historically "
                  "reconstructable — validate them via live dry-run calibration.[/dim]")
    return res


if __name__ == "__main__":
    run_backtest(limit=30)
