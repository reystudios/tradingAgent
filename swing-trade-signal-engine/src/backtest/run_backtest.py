"""
Backtest CLI — measure the swing-trade-signal-engine's screening rules against
historical data before trusting or tuning them further.

Usage:
    cd swing-trade-signal-engine/src
    python3 -m backtest.run_backtest --tickers F,SOFI,AAL --start 2024-01-01 --end 2025-01-01

Sweep one ScreenerConfig field across variants (e.g. to compare a future
ATR-stop multiplier or RSI band once those fields exist):
    python3 -m backtest.run_backtest --tickers F,SOFI,AAL --start 2024-01-01 \
        --end 2025-01-01 --sweep min_reward_to_risk=1.0,1.5,2.0

This module never imports OrderGateway or RobinhoodMCPClient — it cannot place
a real order or open a live connection, regardless of TRADING_MODE.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime
import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.head_agent import AccountConfig
from config import load_account_config, load_screener_config

from backtest import data_loader
from backtest.engine import run_walk_forward
from backtest.stats import BacktestStats, compute_stats
from backtest.fills import SimulatedTrade


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backtest the swing-trade-signal-engine's screening rules against historical data."
    )
    parser.add_argument("--tickers", type=str, required=True, help="Comma-separated ticker list")
    parser.add_argument("--start", type=str, required=True, help="YYYY-MM-DD")
    parser.add_argument("--end", type=str, required=True, help="YYYY-MM-DD")
    parser.add_argument("--macro", type=str, default=None, help="Macro context, e.g. risk_off")
    parser.add_argument(
        "--account-balance",
        type=float,
        default=None,
        help="Override the account balance used for position sizing (defaults to .env's ACCOUNT_BALANCE).",
    )
    parser.add_argument(
        "--sweep",
        type=str,
        default=None,
        help="Compare variants of one ScreenerConfig field, e.g. min_reward_to_risk=1.0,1.5,2.0",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=_default_output_dir(),
        help="Directory for CSV output (default: <repo>/output/backtests, regardless of cwd).",
    )
    return parser.parse_args()


def _default_output_dir() -> str:
    # .../swing-trade-signal-engine/src/backtest/run_backtest.py -> .../swing-trade-signal-engine
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(repo_root, "output", "backtests")


def build_account_config(account_balance_override: float | None) -> AccountConfig:
    base = load_account_config()
    if account_balance_override is not None:
        return dataclasses.replace(base, account_balance=account_balance_override)
    return base


def print_summary(label: str, stats: BacktestStats) -> None:
    print(
        f"{label:32s}  trades={stats.trade_count:4d}  win_rate={stats.win_rate:5.1f}%  "
        f"expectancy={stats.expectancy_r:+.2f}R  avg_win={stats.avg_win_r:+.2f}R  "
        f"avg_loss={stats.avg_loss_r:+.2f}R  max_dd={stats.max_drawdown_r:.2f}R  "
        f"avg_hold={stats.avg_holding_days:.1f}d"
    )


def trades_to_rows(trades: list[SimulatedTrade]) -> list[dict]:
    return [
        {
            "ticker": t.ticker,
            "bias": t.bias.value,
            "fill_date": t.fill_date.date().isoformat(),
            "fill_price": t.fill_price,
            "exit_date": t.exit_date.date().isoformat(),
            "exit_price": t.exit_price,
            "exit_reason": t.exit_reason,
            "realized_r": round(t.realized_r, 3),
            "holding_days": t.holding_days,
        }
        for t in trades
    ]


def write_csv(rows: list[dict], path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not rows:
        return
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _coerce(current_value, raw_value: str):
    if isinstance(current_value, bool):
        return raw_value.strip().lower() == "true"
    return type(current_value)(raw_value)


def main() -> None:
    args = parse_args()
    tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    start = datetime.date.fromisoformat(args.start)
    end = datetime.date.fromisoformat(args.end)
    account_config = build_account_config(args.account_balance)
    base_screener = load_screener_config()
    today = datetime.date.today().isoformat()

    # Fetched once and reused across every sweep variant (and the single-run
    # case) — the price history doesn't change per ScreenerConfig variant, so
    # refetching it per variant would be pure redundant network I/O.
    price_data = data_loader.fetch_universe(tickers, start, end)

    if args.sweep:
        field_name, raw_values = args.sweep.split("=", 1)
        current_value = getattr(base_screener, field_name)
        summary_rows = []

        for raw_value in raw_values.split(","):
            value = _coerce(current_value, raw_value)
            label = f"{field_name}={raw_value}"
            try:
                screener_config = dataclasses.replace(base_screener, **{field_name: value})
            except ValueError as e:
                # A cross-field ScreenerConfig invariant (e.g. rsi_lower_bound <
                # rsi_upper_bound) can be violated by a single-field sweep. Skip
                # just this variant rather than losing every already-computed
                # variant's results below.
                print(f"Skipping variant {label}: {e}")
                continue
            trades = run_walk_forward(
                tickers, start, end, account_config, screener_config, args.macro, price_data
            )
            stats = compute_stats(trades)
            print_summary(label, stats)
            summary_rows.append({"variant": label, **dataclasses.asdict(stats)})

        write_csv(summary_rows, os.path.join(args.output_dir, f"sweep_{field_name}_{today}.csv"))
    else:
        trades = run_walk_forward(tickers, start, end, account_config, base_screener, args.macro, price_data)
        stats = compute_stats(trades)
        print_summary("backtest", stats)
        write_csv(trades_to_rows(trades), os.path.join(args.output_dir, f"trades_{today}.csv"))


if __name__ == "__main__":
    main()
