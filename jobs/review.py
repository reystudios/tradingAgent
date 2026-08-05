#!/usr/bin/env python3
"""
Interactive CLI Rule Review Tool.
Enables traders to:
1. Review auto-proposed rules, promoting them to Shadow state in rules.json.
2. Manage existing rules (Promote Shadow, Retire rules).
"""

import os
import json
import sys
import datetime

def load_rules(rules_path: str) -> dict:
    if os.path.exists(rules_path):
        try:
            with open(rules_path, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {"version": 1, "updated_at": datetime.datetime.now().isoformat(), "rules": []}

def save_rules(rules_path: str, config: dict) -> None:
    try:
        with open(rules_path, "w") as f:
            json.dump(config, f, indent=2)
        print("Updated rules.json successfully.")
    except Exception as e:
        print(f"Error saving rules.json: {e}")

def promote_proposal_to_shadow(rules_path: str, proposal: dict):
    config = load_rules(rules_path)
    config["version"] = config.get("version", 1) + 1
    config["updated_at"] = datetime.datetime.now().isoformat()
    
    new_rule = {
        "id": proposal["rule_id"],
        "lesson_category": proposal["lesson_category"],
        "status": "shadow",
        "created_from": "auto-proposed",
        "applies_to": ["options_morning", "morning_scalp"],
        "condition": proposal["condition"],
        "action": "block_entry",
        "rationale": "Auto-proposed from realized loss logs."
    }
    
    # Check if already exists
    exists = False
    for r in config.get("rules", []):
        if r["id"] == new_rule["id"]:
            exists = True
            break
            
    if not exists:
        config["rules"].append(new_rule)
        save_rules(rules_path, config)
        print(f"Rule '{new_rule['id']}' added as SHADOW.")
    else:
        print(f"Rule '{new_rule['id']}' already exists in rules.json.")

def main():
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    state_dir = os.path.join(repo_dir, "state")
    
    rules_path = os.path.join(state_dir, "rules.json")
    proposals_path = os.path.join(state_dir, "proposals.jsonl")
    
    print("=" * 80)
    print("                 TRADING RULES MANAGEMENT & LIFECYCLE CLI")
    print("=" * 80)
    
    while True:
        print("\nMain Menu:")
        print("1. Review pending auto-proposed rules")
        print("2. Manage existing rules (Promote Shadow, Retire rules)")
        print("3. Exit")
        
        choice = input("\nSelect option [1-3]: ").strip()
        
        if choice == "1":
            if not os.path.exists(proposals_path):
                print("No pending proposals found.")
                continue
                
            # Read proposals
            proposals = []
            try:
                with open(proposals_path, "r") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        proposals.append(json.loads(line))
            except Exception as e:
                print(f"Error reading proposals: {e}")
                continue
                
            unapproved = [p for p in proposals if not p.get("approved")]
            if not unapproved:
                print("No new pending proposals to review.")
                continue
                
            print(f"\nFound {len(unapproved)} pending rule proposals to review.")
            
            updated_proposals = []
            for prop in proposals:
                if prop.get("approved"):
                    updated_proposals.append(prop)
                    continue
                    
                print("-" * 50)
                print(f"PROPOSED RULE: {prop['name']}")
                print(f"ID:            {prop['rule_id']}")
                print(f"Category:      {prop['lesson_category']}")
                print(f"Condition:     {json.dumps(prop['condition'], indent=2)}")
                print("-" * 50)
                
                ans = input("Action [a]pprove (Promote to Shadow), [d]ecline (delete), [s]kip: ").strip().lower()
                
                if ans == 'a':
                    prop["approved"] = True
                    updated_proposals.append(prop)
                    promote_proposal_to_shadow(rules_path, prop)
                elif ans == 'd':
                    print("Proposal declined/deleted.")
                    continue
                else:
                    print("Proposal skipped.")
                    updated_proposals.append(prop)
                    
            # Write updated proposals back
            try:
                with open(proposals_path, "w") as f:
                    for prop in updated_proposals:
                        f.write(json.dumps(prop) + "\n")
            except Exception as e:
                print(f"Error updating proposals file: {e}")
                
        elif choice == "2":
            config = load_rules(rules_path)
            rules = config.get("rules", [])
            
            if not rules:
                print("No rules found in rules.json.")
                continue
                
            print("\nCurrent Rule Settings:")
            for idx, r in enumerate(rules):
                status = r.get("status", "shadow").upper()
                print(f"{idx + 1}. [{r['id']}]")
                print(f"   Name:   {r.get('name', r['id'])}")
                print(f"   Status: {status}")
                print(f"   Filter: {json.dumps(r['condition'])}")
                print()
                
            idx_choice = input(f"Enter rule number to toggle/retire, or [c]ancel: ").strip().lower()
            if idx_choice == 'c':
                continue
                
            try:
                rule_idx = int(idx_choice) - 1
                if 0 <= rule_idx < len(rules):
                    selected_rule = rules[rule_idx]
                    current_status = selected_rule.get("status", "shadow")
                    
                    print(f"\nSelected: [{selected_rule['id']}] {selected_rule.get('name', selected_rule['id'])}")
                    if current_status == "active":
                        act = input("Action: [d]emote to Shadow, [r]etire/disable completely, [c]ancel: ").strip().lower()
                        if act == 'd':
                            selected_rule["status"] = "shadow"
                            config["version"] += 1
                            config["updated_at"] = datetime.datetime.now().isoformat()
                            save_rules(rules_path, config)
                            print("Rule demoted to Shadow status.")
                        elif act == 'r':
                            selected_rule["status"] = "retired"
                            config["version"] += 1
                            config["updated_at"] = datetime.datetime.now().isoformat()
                            save_rules(rules_path, config)
                            print("Rule retired completely.")
                    elif current_status == "shadow":
                        act = input("Action: [p]romote to ACTIVE (veto live entries), [r]etire completely, [c]ancel: ").strip().lower()
                        if act == 'p':
                            selected_rule["status"] = "active"
                            config["version"] += 1
                            config["updated_at"] = datetime.datetime.now().isoformat()
                            save_rules(rules_path, config)
                            print("Rule PROMOTED to ACTIVE.")
                        elif act == 'r':
                            selected_rule["status"] = "retired"
                            config["version"] += 1
                            config["updated_at"] = datetime.datetime.now().isoformat()
                            save_rules(rules_path, config)
                            print("Rule retired completely.")
                    else: # retired
                        act = input("Action: [p]romote to Shadow, [a]ctive, [c]ancel: ").strip().lower()
                        if act == 'p':
                            selected_rule["status"] = "shadow"
                            config["version"] += 1
                            config["updated_at"] = datetime.datetime.now().isoformat()
                            save_rules(rules_path, config)
                            print("Rule promoted to Shadow.")
                        elif act == 'a':
                            selected_rule["status"] = "active"
                            config["version"] += 1
                            config["updated_at"] = datetime.datetime.now().isoformat()
                            save_rules(rules_path, config)
                            print("Rule promoted to Active.")
                else:
                    print("Invalid rule number.")
            except ValueError:
                print("Invalid input.")
                
        elif choice == "3":
            print("Exiting review tool.")
            break
        else:
            print("Invalid choice.")

if __name__ == "__main__":
    main()
