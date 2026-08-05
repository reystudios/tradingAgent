#!/usr/bin/env python3
"""
Deterministic Safety Core for Project Genesis + Exodus.
Manages kill-switch, daily drawdowns, consecutive-loss breakers, and trade tracking.
"""

import sys
import os
import json
import argparse
from datetime import datetime

STATE_DIR = os.path.join(os.path.expanduser("~"), ".claude", "skills", "genesis-exodus-scanner", "state")
os.makedirs(STATE_DIR, exist_ok=True)

CONTROL_PATH = os.path.join(STATE_DIR, "control.json")
NAV_PATH = os.path.join(STATE_DIR, "nav_baseline.json")
LEDGER_PATH = os.path.join(STATE_DIR, "ledger.jsonl")
BUYS_PATH = os.path.join(STATE_DIR, "buys_today.json")

CURRENT_DATE_OVERRIDE = None

def get_today_str():
    if CURRENT_DATE_OVERRIDE:
        return CURRENT_DATE_OVERRIDE
    return datetime.now().strftime("%Y-%m-%d")

def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return default

def save_json(path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=2)

def get_control():
    default = {"halted": False, "halt_reason": "", "live": False, "losses_acknowledged": True}
    return load_json(CONTROL_PATH, default)

def set_control(data):
    save_json(CONTROL_PATH, data)

def get_nav_baseline():
    return load_json(NAV_PATH, {})

def set_nav_baseline(data):
    save_json(NAV_PATH, data)

def get_buys_today(date_str):
    default = {"date": date_str, "count": 0, "symbols": []}
    current = load_json(BUYS_PATH, default)
    if current.get("date") != date_str:
        current = {"date": date_str, "count": 0, "symbols": []}
    return current

def set_buys_today(data):
    save_json(BUYS_PATH, data)

def check_consecutive_losses():
    """
    Trip the breaker if >=2 of the last 3 closed trades are losses.
    """
    if not os.path.exists(LEDGER_PATH):
        return False, "No closed trades in ledger yet."
    
    trades = []
    try:
        with open(LEDGER_PATH, "r") as f:
            for line in f:
                if line.strip():
                    trades.append(json.loads(line))
    except Exception as e:
        return False, f"Error reading ledger: {e}"
    
    if len(trades) < 3:
        return False, f"Only {len(trades)} trades in ledger (needs 3 to check consecutive losses)."
    
    # Get last 3 trades
    last_3 = trades[-3:]
    losses = sum(1 for t in last_3 if t.get("outcome") in ("loss", "stop") or float(t.get("realized_pl", 0)) < 0)
    
    if losses >= 2:
        return True, f"Tripped: {losses} of the last 3 closed trades were losses."
    return False, f"Pass: {losses}/3 recent losses."

def handle_preflight(nav):
    control = get_control()
    today_str = get_today_str()
    buys = get_buys_today(today_str)
    
    verdict = {
        "new_buys_allowed": True,
        "live": control.get("live", False),
        "durable_kill_switch_tripped": control.get("halted", False),
        "kill_switch_reason": control.get("halt_reason", ""),
        "daily_loss_limit_tripped": False,
        "consecutive_losses_tripped": False,
        "buy_cap_reached": False,
        "buys_today": buys.get("count", 0),
        "mechanical_stops_in_last3": False
    }
    
    # 1. Check master kill switch
    if control.get("halted"):
        verdict["new_buys_allowed"] = False
    
    # 2. Check Daily Loss Limit (down >= 5% vs day's session open baseline)
    nav_data = get_nav_baseline()
    if nav_data.get("date") == today_str and nav_data.get("baseline"):
        baseline = nav_data["baseline"]
        drawdown = ((nav - baseline) / baseline) * 100
        verdict["drawdown_pct"] = round(drawdown, 2)
        if drawdown <= -5.0:
            verdict["daily_loss_limit_tripped"] = True
            verdict["new_buys_allowed"] = False
    else:
        # Seed baseline if not set for today
        set_nav_baseline({"date": today_str, "baseline": nav})
        verdict["drawdown_pct"] = 0.0
    
    # 3. Check consecutive loss breaker
    has_loss_streak, streak_reason = check_consecutive_losses()
    verdict["mechanical_stops_in_last3"] = has_loss_streak
    if has_loss_streak and not control.get("losses_acknowledged", True):
        verdict["consecutive_losses_tripped"] = True
        verdict["new_buys_allowed"] = False
        
    # 4. Check daily buy cap (maximum 3 new buys per day)
    if buys.get("count", 0) >= 3:
        verdict["buy_cap_reached"] = True
        verdict["new_buys_allowed"] = False
        
    print(json.dumps(verdict, indent=2))
    return verdict["new_buys_allowed"]

def main():
    parser = argparse.ArgumentParser(description="ops.py Deterministic Safety Core")
    subparsers = parser.add_subparsers(dest="command", help="sub-command help")

    # preflight
    p_preflight = subparsers.add_parser("preflight", help="Check safety metrics before scanning")
    p_preflight.add_argument("--nav", type=float, required=True, help="Current portfolio total value")
    p_preflight.add_argument("--date", type=str, default=None, help="Force date context for tests")

    # nav-set
    p_nav_set = subparsers.add_parser("nav-set", help="Force set current baseline NAV")
    p_nav_set.add_argument("nav", type=float)

    # nav-check
    subparsers.add_parser("nav-check", help="View current NAV vs baseline")

    # halt / resume
    p_halt = subparsers.add_parser("halt", help="Trip master kill switch")
    p_halt.add_argument("reason", type=str)
    subparsers.add_parser("resume", help="Untrip master kill switch")

    # live mode
    p_live = subparsers.add_parser("live", help="Toggle live trading flag")
    p_live.add_argument("mode", choices=["on", "off"])

    # ack-losses
    p_ack = subparsers.add_parser("ack-losses", help="Acknowledge consecutive losses to clear breaker")
    p_ack.add_argument("note", type=str)

    # ledger-add
    p_ledger = subparsers.add_parser("ledger-add", help="Record a completed trade")
    p_ledger.add_argument("json_str", type=str)

    # buy-record
    p_buy_rec = subparsers.add_parser("buy-record", help="Record a buy order execution")
    p_buy_rec.add_argument("json_str", type=str)

    # buys-today
    subparsers.add_parser("buys-today", help="Print total buys recorded today")

    # status
    subparsers.add_parser("status", help="Brief status of the system")
    
    # perf / ledger-recent
    subparsers.add_parser("perf", help="Performance summary")
    subparsers.add_parser("ledger-recent", help="Recent trades from ledger")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    today_str = get_today_str()

    if args.command == "preflight":
        # Override date for testing if passed
        if args.date:
            global CURRENT_DATE_OVERRIDE
            CURRENT_DATE_OVERRIDE = args.date
            today_str = args.date
        handle_preflight(args.nav)

    elif args.command == "nav-set":
        set_nav_baseline({"date": today_str, "baseline": args.nav})
        print(f"NAV baseline set to ${args.nav:.2f} for {today_str}")

    elif args.command == "nav-check":
        nav_data = get_nav_baseline()
        if nav_data.get("baseline"):
            print(f"Baseline for {nav_data.get('date')}: ${nav_data['baseline']:.2f}")
        else:
            print("No baseline NAV recorded yet.")

    elif args.command == "halt":
        control = get_control()
        control["halted"] = True
        control["halt_reason"] = args.reason
        set_control(control)
        print(f"SYSTEM HALTED: {args.reason}")

    elif args.command == "resume":
        control = get_control()
        control["halted"] = False
        control["halt_reason"] = ""
        set_control(control)
        print("SYSTEM ARMED AND READY")

    elif args.command == "live":
        control = get_control()
        control["live"] = (args.mode == "on")
        set_control(control)
        print(f"LIVE TRADING MODE: {'ENABLED' if control['live'] else 'DISABLED (PAPER ONLY)'}")

    elif args.command == "ack-losses":
        control = get_control()
        control["losses_acknowledged"] = True
        set_control(control)
        print(f"Consecutive losses acknowledged: '{args.note}'. Breaker reset.")

    elif args.command == "ledger-add":
        try:
            trade = json.loads(args.json_str)
            trade["timestamp"] = datetime.now().isoformat()
            with open(LEDGER_PATH, "a") as f:
                f.write(json.dumps(trade) + "\n")
            print(f"Recorded closed trade for {trade.get('symbol')} in ledger.")
            
            # Check if this addition trips the loss streak breaker
            has_streak, streak_reason = check_consecutive_losses()
            if has_streak:
                control = get_control()
                control["losses_acknowledged"] = False
                set_control(control)
                print(f"[BREAKER DANGER] Loss streak detected: {streak_reason}. Breaker tripped.")
        except Exception as e:
            print(f"Failed to write to ledger: {e}", file=sys.stderr)
            sys.exit(1)

    elif args.command == "buy-record":
        try:
            order = json.loads(args.json_str)
            buys = get_buys_today(today_str)
            buys["count"] += 1
            buys["symbols"].append(order.get("symbol", "UNKNOWN").upper())
            set_buys_today(buys)
            print(f"Logged buy order for {order.get('symbol')}. Daily count: {buys['count']}/3.")
        except Exception as e:
            print(f"Failed to record buy: {e}", file=sys.stderr)
            sys.exit(1)

    elif args.command == "buys-today":
        buys = get_buys_today(today_str)
        print(f"Date: {buys['date']} | Count: {buys['count']} | Symbols: {buys['symbols']}")

    elif args.command == "status":
        control = get_control()
        status_info = {
            "halted": control.get("halted", False),
            "halt_reason": control.get("halt_reason", ""),
            "live": control.get("live", False),
            "losses_acknowledged": control.get("losses_acknowledged", True)
        }
        print(json.dumps(status_info, indent=2))

    elif args.command == "ledger-recent":
        if not os.path.exists(LEDGER_PATH):
            print("Ledger is empty.")
            return
        with open(LEDGER_PATH, "r") as f:
            for line in f:
                if line.strip():
                    trade = json.loads(line)
                    print(f"{trade.get('timestamp')[:16]} | {trade.get('symbol'):<6} | Outcome: {trade.get('outcome'):<5} | PnL: ${float(trade.get('realized_pl', 0)):+6.2f} ({float(trade.get('realized_pct', 0)):+5.2f}%)")

    elif args.command == "perf":
        if not os.path.exists(LEDGER_PATH):
            print("No trades completed yet. Win rate: N/A")
            return
        
        trades = []
        with open(LEDGER_PATH, "r") as f:
            for line in f:
                if line.strip():
                    trades.append(json.loads(line))
        
        total = len(trades)
        wins = sum(1 for t in trades if float(t.get("realized_pl", 0)) > 0)
        pnl = sum(float(t.get("realized_pl", 0)) for t in trades)
        pct = sum(float(t.get("realized_pct", 0)) for t in trades)
        
        win_rate = (wins / total) * 100 if total > 0 else 0.0
        print(f"--- Performance Ledger ---")
        print(f"Total Trades: {total}")
        print(f"Win Rate:     {win_rate:.1f}% ({wins} W / {total - wins} L)")
        print(f"Total Realized Cash PnL: ${pnl:+.2f}")
        print(f"Sum of Realized PnL %:   {pct:+.2f}%")

if __name__ == "__main__":
    main()
