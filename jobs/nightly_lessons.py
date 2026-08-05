#!/usr/bin/env python3
"""
Nightly Lessons Analytics Job.
Scans state/ledger.jsonl for trades with realized losses, aggregates by lesson category,
and auto-generates rule proposals to state/proposals.jsonl to prevent them in the future.
"""

import os
import json
import datetime
from collections import Counter

def main():
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    state_dir = os.path.join(repo_dir, "state")
    
    ledger_path = os.path.join(state_dir, "ledger.jsonl")
    proposals_path = os.path.join(state_dir, "proposals.jsonl")
    
    if not os.path.exists(ledger_path):
        print("No completed trades ledger found. Standing down.")
        return
        
    losses = []
    try:
        with open(ledger_path, "r") as f:
            for line in f:
                if not line.strip():
                    continue
                trade = json.loads(line)
                realized_pl = float(trade.get("realized_pl") or 0.0)
                if realized_pl < 0:
                    losses.append(trade)
    except Exception as e:
        print(f"Error reading ledger: {e}")
        return
        
    if not losses:
        print("No realized losses found in the ledger. Outstanding performance!")
        return
        
    print(f"\nAnalyzing {len(losses)} realized loss events...")
    
    # Aggregate losses by lesson_category
    lessons_counter = Counter(t.get("lesson_category", "other") for t in losses)
    
    proposals = []
    ts_now = datetime.datetime.now().isoformat()
    
    for category, count in lessons_counter.items():
        if category == "none":
            continue
            
        print(f" -> Found category '{category}' associated with {count} losses.")
        
        # Determine rules templates based on category
        if category == "midday_lull":
            # Avoid midday lull hours (11:30 AM to 2:00 PM ET -> 120 to 270 minutes since open)
            rule = {
                "rule_id": "rule-proposed-midday-lull",
                "name": "Block entries during midday lull (11:30 AM - 2:00 PM ET)",
                "lesson_category": "midday_lull",
                "condition": {
                    "field": "minutes_since_open",
                    "op": "outside_window",
                    "value": [120.0, 270.0]
                },
                "proposed_at": ts_now,
                "approved": False
            }
            proposals.append(rule)
            
        elif category == "overbought_entry":
            # Prevent entering Long Calls when RSI is extremely high (> 68)
            rule = {
                "rule_id": "rule-proposed-rsi-overbought",
                "name": "Block Call buys when RSI is overbought (> 68)",
                "lesson_category": "overbought_entry",
                "condition": {
                    "all": [
                        {"field": "side", "op": "in", "value": ["buy_call"]},
                        {"field": "rsi", "op": "gt", "value": 68.0}
                    ]
                },
                "proposed_at": ts_now,
                "approved": False
            }
            proposals.append(rule)
            
        elif category == "oversold_entry":
            # Prevent entering Long Puts when RSI is extremely low (< 32)
            rule = {
                "rule_id": "rule-proposed-rsi-oversold",
                "name": "Block Put buys when RSI is oversold (< 32)",
                "lesson_category": "oversold_entry",
                "condition": {
                    "all": [
                        {"field": "side", "op": "in", "value": ["buy_put"]},
                        {"field": "rsi", "op": "lt", "value": 32.0}
                    ]
                },
                "proposed_at": ts_now,
                "approved": False
            }
            proposals.append(rule)
            
        elif category == "slippage":
            # Reject when the options bid-ask spread is excessively wide (> 10%)
            rule = {
                "rule_id": "rule-proposed-wide-spread",
                "name": "Block entry if options bid-ask spread is > 10%",
                "lesson_category": "slippage",
                "condition": {
                    "field": "spread_pct",
                    "op": "gt",
                    "value": 0.10
                },
                "proposed_at": ts_now,
                "approved": False
            }
            proposals.append(rule)
            
        elif category == "low_volatility_staple":
            # Exclude slow defensive tickers KO and PG
            rule = {
                "rule_id": "rule-proposed-exclude-staples",
                "name": "Block defensive low-beta tickers (KO, PG)",
                "lesson_category": "low_volatility_staple",
                "condition": {
                    "field": "symbol",
                    "op": "in",
                    "value": ["KO", "PG"]
                },
                "proposed_at": ts_now,
                "approved": False
            }
            proposals.append(rule)
            
    if not proposals:
        print("No matches for templates. No new proposals queued.")
        return
        
    # Append to state/proposals.jsonl (avoiding duplicates by rule_id)
    existing_proposed_ids = set()
    if os.path.exists(proposals_path):
        try:
            with open(proposals_path, "r") as f:
                for line in f:
                    if not line.strip():
                        continue
                    prop = json.loads(line)
                    existing_proposed_ids.add(prop.get("rule_id"))
        except Exception:
            pass
            
    added_count = 0
    try:
        with open(proposals_path, "a") as f:
            for prop in proposals:
                if prop["rule_id"] not in existing_proposed_ids:
                    f.write(json.dumps(prop) + "\n")
                    print(f"Queued new rule proposal: [{prop['rule_id']}] {prop['name']}")
                    added_count += 1
    except Exception as e:
        print(f"Error writing to proposals.jsonl: {e}")
        return
        
    print(f"\nLessons analysis completed. Queued {added_count} new candidate rule proposals.")

if __name__ == "__main__":
    main()
