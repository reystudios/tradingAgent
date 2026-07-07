"""
Discovery + dual-evaluation report — one row per ticker discover_and_evaluate.py
looked at, covering both the swing-trade signal and the directional-options
signal. Advisory only, mirrors reports/generate_watchlist.py's conventions
(markdown + CSV, date-stamped) but under a distinct filename prefix
(discovery_eval_<date>) so it can never collide with the same-day
watchlist_<date>.* files main.py writes.
"""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from datetime import date
from typing import List, Optional


@dataclass(frozen=True)
class DiscoveryEvalRow:
    """One ticker's combined swing + directional-options evaluation."""

    ticker: str
    swing_bias: Optional[str] = None
    swing_score: Optional[float] = None
    entry: Optional[float] = None
    stop: Optional[float] = None
    target_1: Optional[float] = None
    has_options_chain: bool = False
    liquidity_pass: bool = False
    option_type: Optional[str] = None
    strike: Optional[float] = None
    expiration: Optional[str] = None
    contracts: Optional[int] = None
    premium_estimate: Optional[float] = None
    delta: Optional[float] = None
    reason: str = ""


def generate_markdown(rows: List[DiscoveryEvalRow]) -> str:
    today = date.today().strftime("%B %d, %Y")
    lines = [
        f"# Discovery Evaluation — {today}",
        f"**Tickers evaluated:** {len(rows)}  |  **Advisory only — no orders placed.**",
        "",
    ]
    for i, r in enumerate(rows, 1):
        swing_line = (
            f"{r.swing_bias.upper()} (score {r.swing_score}/100) — entry ${r.entry:.2f}, "
            f"stop ${r.stop:.2f}, target ${r.target_1:.2f}"
            if r.swing_bias
            else "No swing setup"
        )
        if r.contracts is not None and r.contracts >= 1:
            options_line = (
                f"BUY {r.contracts}x {r.expiration} ${r.strike} {r.option_type} "
                f"(~{r.delta:.2f} delta) — est. cost ${r.premium_estimate:,.2f}"
            )
        elif r.contracts == 0:
            options_line = (
                f"Would buy 1x {r.expiration} ${r.strike} {r.option_type} "
                f"(~{r.delta:.2f} delta) — est. cost ${r.premium_estimate:,.2f} (over budget)"
            )
        elif not r.has_options_chain:
            options_line = "No options chain available"
        elif not r.liquidity_pass:
            options_line = "Options chain too illiquid (spread/open interest fail)"
        elif not r.swing_bias:
            options_line = "No directional options plan (no swing bias)"
        else:
            options_line = "No directional options plan (earnings blackout)"

        lines += [
            "---",
            f"## {i}. {r.ticker}",
            "",
            f"**Swing:** {swing_line}",
            "",
            f"**Options:** {options_line}",
            "",
            f"> {r.reason}" if r.reason else "",
            "",
        ]
    return "\n".join(lines)


def save_discovery_report(
    rows: List[DiscoveryEvalRow],
    output_dir: str = "output",
) -> tuple[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    today = date.today().isoformat()

    md_path = os.path.join(output_dir, f"discovery_eval_{today}.md")
    with open(md_path, "w") as f:
        f.write(generate_markdown(rows))

    csv_path = os.path.join(output_dir, f"discovery_eval_{today}.csv")
    fieldnames = [
        "ticker", "swing_bias", "swing_score", "entry", "stop", "target_1",
        "has_options_chain", "liquidity_pass", "option_type", "strike",
        "expiration", "contracts", "premium_estimate", "delta", "reason",
    ]
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({
                "ticker": r.ticker,
                "swing_bias": r.swing_bias or "",
                "swing_score": r.swing_score if r.swing_score is not None else "",
                "entry": r.entry if r.entry is not None else "",
                "stop": r.stop if r.stop is not None else "",
                "target_1": r.target_1 if r.target_1 is not None else "",
                "has_options_chain": r.has_options_chain,
                "liquidity_pass": r.liquidity_pass,
                "option_type": r.option_type or "",
                "strike": r.strike if r.strike is not None else "",
                "expiration": r.expiration or "",
                "contracts": r.contracts if r.contracts is not None else "",
                "premium_estimate": r.premium_estimate if r.premium_estimate is not None else "",
                "delta": r.delta if r.delta is not None else "",
                "reason": r.reason,
            })

    return md_path, csv_path
