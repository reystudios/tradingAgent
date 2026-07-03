from __future__ import annotations

import csv
import os
from datetime import date
from typing import List

import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import TradePlan


def generate_markdown(plans: List[TradePlan], macro_context: str) -> str:
    today = date.today().strftime("%B %d, %Y")
    lines = [
        f"# Trade Watchlist — {today}",
        f"**Macro:** {macro_context}  |  **Setups found:** {len(plans)}",
        "",
    ]
    for i, p in enumerate(plans, 1):
        t2 = f"${p.target_2:.2f}" if p.target_2 else "—"
        lines += [
            f"---",
            f"## {i}. {p.ticker} &nbsp; `{p.bias.value.upper()}` &nbsp; Score: {p.setup_score}/100",
            f"",
            f"| | |",
            f"|---|---|",
            f"| **Entry trigger** | ${p.entry_trigger:.2f} |",
            f"| **Stop loss** | ${p.stop_loss:.2f} |",
            f"| **Target 1** | ${p.target_1:.2f} |",
            f"| **Target 2** | {t2} |",
            f"| **Risk / share** | ${p.risk_per_share:.2f} |",
            f"| **Position size** | {p.shares} shares |",
            f"| **Max dollar risk** | ${p.max_dollar_risk:.2f} |",
            f"| **Reward : Risk** | {p.reward_to_risk_target_1}R |",
            f"",
            f"> **Reason:** {p.reason}",
            f">",
            f"> **Invalidation:** {p.invalidation}",
            f"",
        ]
    return "\n".join(lines)


def save_watchlist(
    plans: List[TradePlan],
    macro_context: str,
    output_dir: str = "output",
) -> tuple[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    today = date.today().isoformat()

    md_path = os.path.join(output_dir, f"watchlist_{today}.md")
    with open(md_path, "w") as f:
        f.write(generate_markdown(plans, macro_context))

    csv_path = os.path.join(output_dir, f"watchlist_{today}.csv")
    fieldnames = [
        "ticker", "bias", "entry", "stop", "target_1", "target_2",
        "shares", "risk_per_share", "max_risk", "reward_risk", "score", "reason",
    ]
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for p in plans:
            writer.writerow({
                "ticker": p.ticker,
                "bias": p.bias.value,
                "entry": p.entry_trigger,
                "stop": p.stop_loss,
                "target_1": p.target_1,
                "target_2": p.target_2 or "",
                "shares": p.shares,
                "risk_per_share": p.risk_per_share,
                "max_risk": p.max_dollar_risk,
                "reward_risk": p.reward_to_risk_target_1,
                "score": p.setup_score,
                "reason": p.reason,
            })

    return md_path, csv_path
