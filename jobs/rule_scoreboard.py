#!/usr/bin/env python3
"""
Nightly Rule Scoreboard Analytics Job.
Joins blocks.jsonl + counterfactuals.jsonl + ledger.jsonl to calculate:
- Matches/Triggers
- Successful blocks (mock trades that would have lost)
- False blocks (mock trades that would have won)
- Net Realized P&L saved
- Rule status (Active vs Shadow) from rules.json
"""

import os
import json
import datetime
from collections import defaultdict

def main():
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    state_dir = os.path.join(repo_dir, "state")
    
    rules_path = os.path.join(state_dir, "rules.json")
    blocks_path = os.path.join(state_dir, "blocks.jsonl")
    counterfactuals_path = os.path.join(state_dir, "counterfactuals.jsonl")
    
    # 1. Load active/shadow rule states from rules.json
    rule_states = {}
    if os.path.exists(rules_path):
        try:
            with open(rules_path, "r") as f:
                rules_config = json.load(f)
                for r in rules_config.get("rules", []):
                    rule_states[r["id"]] = r.get("status", "shadow").capitalize()
        except Exception as e:
            print(f"Warning: Could not parse rules.json: {e}")
            
    # 2. Load blocks.jsonl — keyed by (signal_id, rule_id) so a signal that
    # matches multiple rules credits each rule, not just the last one logged.
    blocks = {}
    if os.path.exists(blocks_path):
        try:
            with open(blocks_path, "r") as f:
                for line in f:
                    if not line.strip():
                        continue
                    block = json.loads(line)
                    sig_id = block.get("signal_id")
                    rule_id = block.get("rule_id")
                    if sig_id and rule_id:
                        blocks[(sig_id, rule_id)] = block
        except Exception as e:
            print(f"Warning: Could not read blocks.jsonl: {e}")

    # 3. Load counterfactuals.jsonl (simulated outcomes of active-rule blocks)
    cf_by_signal = {}
    if os.path.exists(counterfactuals_path):
        try:
            with open(counterfactuals_path, "r") as f:
                for line in f:
                    if not line.strip():
                        continue
                    cf = json.loads(line)
                    sig_id = cf.get("signal_id")
                    if sig_id:
                        cf_by_signal[sig_id] = cf
        except Exception as e:
            print(f"Warning: Could not read counterfactuals.jsonl: {e}")

    # 3b. Load realized outcomes by signal_id — shadow-flagged trades execute
    # (live or paper) and their ledger rows are the ground truth for shadow
    # rules. Paper trades live in ledger_paper.jsonl with mode="paper".
    ledger_by_signal = {}
    for ledger_name in ("ledger.jsonl", "ledger_paper.jsonl"):
        ledger_path = os.path.join(state_dir, ledger_name)
        if not os.path.exists(ledger_path):
            continue
        try:
            with open(ledger_path, "r") as f:
                for line in f:
                    if not line.strip():
                        continue
                    trade = json.loads(line)
                    sig_id = trade.get("signal_id")
                    if sig_id:
                        ledger_by_signal[sig_id] = trade
        except Exception as e:
            print(f"Warning: Could not read {ledger_name}: {e}")

    # 4. Aggregations per rule.
    # Active blocks resolve via counterfactual sims; shadow hits resolve via the
    # real ledger. A blocked signal never has a ledger row and a shadow-flagged
    # signal never has a counterfactual, so trying both is unambiguous.
    rule_stats = defaultdict(lambda: [0, 0, 0, 0.0])

    for (sig_id, rule_id), block in blocks.items():
        rule_stats[rule_id][0] += 1

        pnl = None
        cf = cf_by_signal.get(sig_id)
        if cf is not None:
            pnl = float(cf.get("sim_pnl_usd") or 0.0)
        else:
            trade = ledger_by_signal.get(sig_id)
            if trade is not None:
                pnl = float(trade.get("realized_pl") or 0.0)

        if pnl is None:
            continue
        if pnl < 0:
            rule_stats[rule_id][1] += 1
            rule_stats[rule_id][3] += abs(pnl)
        elif pnl > 0:
            rule_stats[rule_id][2] += 1
            rule_stats[rule_id][3] -= pnl
                
    # 5. Build Scoreboard Table
    table_data = []
    for r_id, stats in rule_stats.items():
        state = rule_states.get(r_id, "Unknown/Retired")
        triggers, success, false_pos, pnl_saved = stats
        pnl_str = f"${pnl_saved:+.2f}"
        table_data.append([
            r_id,
            state,
            str(triggers),
            str(success),
            str(false_pos),
            pnl_str
        ])
        
    headers = [
        "Rule Name",
        "Current Status",
        "Total Triggers",
        "Successful Blocks (Loss Prevented)",
        "False Blocks (Win Missed)",
        "Est. NAV Saved/Lost"
    ]
    
    print("\n# Rule Engine Scoreboard & Analytics")
    print(f"Generated at: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print()
    
    # Render markdown table
    col_widths = [len(h) for h in headers]
    for row in table_data:
        for idx, val in enumerate(row):
            col_widths[idx] = max(col_widths[idx], len(val))
            
    header_row = "| " + " | ".join(headers[idx].ljust(col_widths[idx]) for idx in range(len(headers))) + " |"
    separator_row = "| " + " | ".join("-" * col_widths[idx] for idx in range(len(headers))) + " |"
    print(header_row)
    print(separator_row)
    for row in table_data:
        print("| " + " | ".join(row[idx].ljust(col_widths[idx]) for idx in range(len(row))) + " |")
    print()

if __name__ == "__main__":
    main()
