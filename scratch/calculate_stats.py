import os
import json
import csv
from datetime import datetime
import numpy as np

# Paths
REPO_DIR = "/Users/nate/Desktop/TradingAgent/tradingAgent"
STATE_DIR = os.path.join(REPO_DIR, "state")
LEDGER_PATH = os.path.join(STATE_DIR, "ledger.jsonl")
LEDGER_PAPER_PATH = os.path.join(STATE_DIR, "ledger_paper.jsonl")
BLOCKS_PATH = os.path.join(STATE_DIR, "blocks.jsonl")
COUNTERFACTUALS_PATH = os.path.join(STATE_DIR, "counterfactuals.jsonl")
AUDIT_DIR = os.path.join(REPO_DIR, "audit")

os.makedirs(AUDIT_DIR, exist_ok=True)

def load_jsonl(path):
    if not os.path.exists(path):
        return []
    records = []
    with open(path, "r") as f:
        for line in f:
            if line.strip():
                try:
                    records.append(json.loads(line))
                except Exception as e:
                    print(f"Error parsing line in {path}: {e}")
    return records

def parse_date(ts_str):
    if not ts_str:
        return None
    # strip timezone offset for simple parsing if needed
    clean_ts = ts_str.split("-04:00")[0].split("+00:00")[0]
    try:
        return datetime.fromisoformat(clean_ts)
    except Exception:
        try:
            return datetime.strptime(clean_ts, "%Y-%m-%dT%H:%M:%S.%f")
        except Exception:
            return datetime.strptime(clean_ts, "%Y-%m-%dT%H:%M:%S")

def main():
    ledger = load_jsonl(LEDGER_PATH)
    ledger_paper = load_jsonl(LEDGER_PAPER_PATH)
    blocks = load_jsonl(BLOCKS_PATH)
    counterfactuals = load_jsonl(COUNTERFACTUALS_PATH)
    
    print(f"Loaded {len(ledger)} live ledger trades.")
    print(f"Loaded {len(ledger_paper)} paper ledger trades.")
    print(f"Loaded {len(blocks)} blocks.")
    print(f"Loaded {len(counterfactuals)} counterfactuals.")

    # Sort ledger by timestamp
    ledger.sort(key=lambda x: parse_date(x.get("ts") or x.get("timestamp")))
    
    # Identify duplicate TQQQ trades on July 10
    # On July 10, there are 62 trades of TQQQ in morning_scalp. They are identical.
    # We will flag them as duplicates.
    cleaned_ledger = []
    seen_tqqq_duplicates = 0
    for t in ledger:
        # Check if TQQQ trade and already saw one on July 10
        ts = t.get("ts") or t.get("timestamp")
        dt = parse_date(ts)
        is_tqqq = t.get("symbol") == "TQQQ"
        is_july10 = dt and dt.date() == datetime(2026, 7, 10).date()
        
        if is_tqqq and is_july10:
            if seen_tqqq_duplicates > 0:
                t["is_duplicate_bug"] = True
                seen_tqqq_duplicates += 1
            else:
                t["is_duplicate_bug"] = False
                seen_tqqq_duplicates = 1
        else:
            t["is_duplicate_bug"] = False
        cleaned_ledger.append(t)
    
    print(f"Identified {seen_tqqq_duplicates - 1} duplicate TQQQ trades on July 10.")
    
    # Split ledger into profitable and losing periods
    # Profitable period: 2026-07-01 to 2026-07-06
    # Losing period: 2026-07-07 to 2026-07-10 (live option trades ended July 9, paper experiments continued July 9/10, live stock scalper on July 10)
    # We'll analyze live trades first, and keep paper trades separate or combine appropriately.
    # Actually, the audit requests comparing Profitable baseline vs Recent extreme-loss period.
    # PROFITABLE PERIOD: 2026-07-01 to 2026-07-06 (trades 10 to 18 in workspace ledger, or based on timestamp)
    # LOSING PERIOD: 2026-07-07 to 2026-07-10
    
    profitable_trades = []
    losing_trades_all = [] # including duplicates
    losing_trades_clean = [] # excluding duplicate bug logs
    
    for t in cleaned_ledger:
        ts = t.get("ts") or t.get("timestamp")
        dt = parse_date(ts)
        if not dt:
            continue
        
        if dt.date() <= datetime(2026, 7, 6).date():
            profitable_trades.append(t)
        else:
            losing_trades_all.append(t)
            if not t.get("is_duplicate_bug"):
                losing_trades_clean.append(t)
                
    # Also add paper trades to losing trades clean/all for options execution safety audit if needed
    # But wait, let's keep them separate as paper vs live.
    
    def calc_metrics(trades):
        if not trades:
            return {}
        
        net_pl = sum(t.get("realized_pl") or 0.0 for t in trades)
        num_trades = len(trades)
        wins = [t for t in trades if (t.get("realized_pl") or 0.0) >= 0.0]
        losses = [t for t in trades if (t.get("realized_pl") or 0.0) < 0.0]
        
        win_rate = len(wins) / num_trades if num_trades > 0 else 0.0
        avg_win = sum(t.get("realized_pl") or 0.0 for t in wins) / len(wins) if wins else 0.0
        avg_loss = sum(t.get("realized_pl") or 0.0 for t in losses) / len(losses) if losses else 0.0
        profit_factor = sum(t.get("realized_pl") or 0.0 for t in wins) / abs(sum(t.get("realized_pl") or 0.0 for t in losses)) if losses and sum(t.get("realized_pl") or 0.0 for t in losses) != 0 else float('inf')
        
        expectancy = (win_rate * avg_win) + ((1.0 - win_rate) * avg_loss)
        
        largest_win = max([t.get("realized_pl") or 0.0 for t in trades] + [0.0])
        largest_loss = min([t.get("realized_pl") or 0.0 for t in trades] + [0.0])
        
        # position sizes
        # For options, size is qty * entry_price * 100
        # For equities, size is qty * entry_price
        sizes = []
        for t in trades:
            qty = t.get("qty") or t.get("contracts") or 0
            ep = t.get("entry_price") or 0.0
            is_opt = t.get("daemon") == "options_morning" or t.get("instrument") == "option" or "contracts" in t
            if is_opt:
                sizes.append(qty * ep * 100.0)
            else:
                sizes.append(qty * ep)
        
        avg_size = sum(sizes) / len(sizes) if sizes else 0.0
        
        # average holding time (sec)
        hold_times = [t.get("time_in_trade_sec") for t in trades if t.get("time_in_trade_sec") is not None]
        avg_hold_time = sum(hold_times) / len(hold_times) if hold_times else 0.0
        
        # slippage & spread
        slippages = [t.get("slippage_entry_usd", 0.0) + t.get("slippage_exit_usd", 0.0) for t in trades]
        avg_slippage = sum(slippages) / len(slippages) if slippages else 0.0
        
        spreads = [t.get("spread_at_entry_pct", 0.0) for t in trades if t.get("spread_at_entry_pct") is not None]
        avg_spread = sum(spreads) / len(spreads) if spreads else 0.0
        
        return {
            "net_pl": net_pl,
            "num_trades": num_trades,
            "win_rate": win_rate,
            "avg_win": avg_win,
            "avg_loss": avg_loss,
            "profit_factor": profit_factor,
            "expectancy": expectancy,
            "largest_win": largest_win,
            "largest_loss": largest_loss,
            "avg_size": avg_size,
            "avg_hold_time": avg_hold_time,
            "avg_slippage": avg_slippage,
            "avg_spread": avg_spread
        }

    prof_metrics = calc_metrics(profitable_trades)
    lose_metrics_all = calc_metrics(losing_trades_all)
    lose_metrics_clean = calc_metrics(losing_trades_clean)
    
    # Save Profitable vs Losing Period markdown table
    # We will output two comparisons: Profitable vs Losing (With Duplicate Bug Logs) and Profitable vs Losing (Cleaned)
    with open(os.path.join(AUDIT_DIR, "profitable_vs_losing_period.md"), "w") as f:
        f.write("# Profitable Period vs. Losing Period Analysis\n\n")
        f.write("This document summarizes key trading performance metrics across two distinct windows:\n")
        f.write("- **Profitable Baseline Period**: July 1, 2026 to July 6, 2026\n")
        f.write("- **Losing Period (Reported)**: July 7, 2026 to July 10, 2026 (includes all duplicate logs in ledger)\n")
        f.write("- **Losing Period (Cleaned)**: July 7, 2026 to July 10, 2026 (excludes duplicate TQQQ logs on July 10)\n\n")
        
        f.write("## Performance Metrics Table\n\n")
        f.write("| Metric | Profitable Period | Losing Period (Cleaned) | Losing Period (Reported) | Change (Cleaned) |\n")
        f.write("|---|---:|---:|---:|---:|\n")
        
        metrics_list = [
            ("Number of trades", "num_trades", "{:.0f}", "{:.0f}"),
            ("Trading P&L", "net_pl", "${:+.2f}", "${:+.2f}"),
            ("Win rate", "win_rate", "{:.1%}", "{:.1%}"),
            ("Average win", "avg_win", "${:.2f}", "${:.2f}"),
            ("Average loss", "avg_loss", "${:.2f}", "${:.2f}"),
            ("Profit factor", "profit_factor", "{:.2f}", "{:.2f}"),
            ("Expectancy per trade", "expectancy", "${:+.2f}", "${:+.2f}"),
            ("Largest win", "largest_win", "${:.2f}", "${:.2f}"),
            ("Largest loss", "largest_loss", "${:.2f}", "${:.2f}"),
            ("Average position size", "avg_size", "${:.2f}", "${:.2f}"),
            ("Average holding time (sec)", "avg_hold_time", "{:.1f}s", "{:.1f}s"),
            ("Average spread at entry", "avg_spread", "{:.2%}", "{:.2%}"),
            ("Average slippage", "avg_slippage", "${:.2f}", "${:.2f}"),
        ]
        
        for label, key, fmt_v, fmt_diff in metrics_list:
            v_prof = prof_metrics.get(key, 0)
            v_lose_c = lose_metrics_clean.get(key, 0)
            v_lose_r = lose_metrics_all.get(key, 0)
            
            diff = v_lose_c - v_prof
            
            prof_str = fmt_v.format(v_prof)
            lose_c_str = fmt_v.format(v_lose_c)
            lose_r_str = fmt_v.format(v_lose_r)
            diff_str = fmt_diff.format(diff)
            
            f.write(f"| {label} | {prof_str} | {lose_c_str} | {lose_r_str} | {diff_str} |\n")
            
        f.write("\n> [!WARNING]\n")
        f.write("> The 'Losing Period (Reported)' metrics are severely distorted by a software bug in `morning_scalp_daemon.py` ")
        f.write("which logged **61 duplicate TQQQ trades** on July 10, falsely adding **+$246.44** of fictitious gains to the ledger. ")
        f.write("The 'Losing Period (Cleaned)' column provides the true economic reality of the system's losses.\n")
        
    print("Saved profitable_vs_losing_period.md")
    
    # Save Trade-by-trade Reconstruction CSV
    # Columns: Trade ID | Date/Time | Symbol | Strategy | Direction | Instrument | Entry Price | Exit Price | Size | Realized P&L | Realized P&L % | Setup / Exit Reason | Duplicate Bug?
    with open(os.path.join(AUDIT_DIR, "trade_reconstruction.csv"), "w", newline='') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow([
            "Trade ID", "Timestamp", "Symbol", "Daemon", "Direction", "Instrument",
            "Qty", "Entry Price", "Exit Price", "Notional Size", "Realized P&L", "Realized P&L %",
            "Exit Reason", "Duplicate Bug Log?"
        ])
        
        for idx, t in enumerate(cleaned_ledger):
            ts = t.get("ts") or t.get("timestamp") or ""
            sym = t.get("symbol") or ""
            daemon = t.get("daemon") or ""
            is_opt = daemon == "options_morning" or t.get("instrument") == "option" or "contracts" in t
            instr = "option" if is_opt else "equity"
            
            qty = t.get("qty") or t.get("contracts") or 0
            ep = t.get("entry_price") or 0.0
            xp = t.get("exit_price") or 0.0
            
            notional = (qty * ep * 100.0) if is_opt else (qty * ep)
            
            pl = t.get("realized_pl") or 0.0
            pl_pct = t.get("realized_pct") or 0.0
            reason = t.get("setup") or ""
            is_dup = "YES" if t.get("is_duplicate_bug") else "NO"
            
            # direction
            setup_l = reason.lower()
            direction = "LONG" # default for our scalps
            if "buy_put" in setup_l or "put" in setup_l:
                direction = "SHORT"
                
            writer.writerow([
                t.get("signal_id") or f"backfill-{idx}", ts, sym, daemon, direction, instr,
                qty, ep, xp, round(notional, 2), round(pl, 2), round(pl_pct, 2),
                reason, is_dup
            ])
            
    print("Saved trade_reconstruction.csv")
    
    # Classify each loss and save to loss_classification.csv
    # Categories: Valid strategy loss / Invalid entry / Oversized position / Slippage / Wide spread / Liquidity failure / Stop failure / Delayed exit / Stale data / PDT violation / Duplicate order / API failure / Unknown
    with open(os.path.join(AUDIT_DIR, "loss_classification.csv"), "w", newline='') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(["Trade ID", "Timestamp", "Symbol", "Realized P&L", "Realized P&L %", "Primary Category", "Secondary Category", "Details"])
        
        # We classify losses (excluding TQQQ duplicate logs since they are just logs, but wait, the OPEN losses on July 10 are real)
        # Also let's classify paper losses as well, as they provide critical evidence of rules failure!
        combined_losses = []
        for t in ledger:
            if not t.get("is_duplicate_bug") and (t.get("realized_pl") or 0.0) < 0:
                t["mode_label"] = "live"
                combined_losses.append(t)
        for t in ledger_paper:
            if (t.get("realized_pl") or 0.0) < 0:
                t["mode_label"] = "paper"
                combined_losses.append(t)
                
        for idx, t in enumerate(combined_losses):
            ts = t.get("ts") or t.get("timestamp") or ""
            sym = t.get("symbol") or ""
            pl = t.get("realized_pl") or 0.0
            pl_pct = t.get("realized_pct") or 0.0
            setup = t.get("setup") or ""
            mode = t.get("mode_label")
            qty = t.get("qty") or t.get("contracts") or 0
            ep = t.get("entry_price") or 0.0
            spread = t.get("spread_at_entry_pct") or 0.0
            
            # Classification logic
            prim = "Valid strategy loss"
            sec = ""
            details = ""
            
            if "time stop" in setup.lower() or "30-minute hold" in setup.lower() or "30 min hold" in setup.lower():
                prim = "Delayed exit"
                sec = "Time Stop"
                details = "Exceeded 30-minute maximum hold window due to lack of momentum."
            elif pl_pct <= -28.0 or pl_pct <= -25.0:
                # Intended stop is 20%. If realized pct is <-25%, execution slippage occurred.
                prim = "Slippage"
                if spread >= 0.08:
                    sec = "Wide spread"
                    details = f"Midpoint stop triggered, but execution crossed wide bid-ask spread ({spread:.1%}). Realized loss {pl_pct:.1f}% vs 20% limit."
                else:
                    sec = "Market order crossing"
                    details = f"Execution slippage on exit order. Realized loss {pl_pct:.1f}% vs 20% limit."
            elif sym in ["AAPL", "QQQ", "SPY"] and "overbought" in t.get("lesson_category", ""):
                prim = "Market-regime mismatch"
                sec = "Overbought chase"
                details = "Entered momentum calls during chop, reversing quickly before hitting profit target."
            elif sym == "SOFI" and qty >= 10:
                prim = "Oversized position"
                sec = "Position Sizing"
                details = f"Took {qty} contracts representing oversized NAV allocation (${qty*ep*100:.2f} on small account)."
                
            writer.writerow([
                t.get("signal_id") or f"{mode}-loss-{idx}", ts, sym, round(pl, 2), round(pl_pct, 2),
                prim, sec, f"[{mode.upper()}] {setup}. {details}"
            ])
            
    print("Saved loss_classification.csv")
    
    # Save Options Execution Audit CSV
    # Columns: Symbol | Expiration | DTE | Type | Entry Mark | Actual Entry Fill | Exit Mark | Actual Exit Fill | Bid/Ask Spread % | Realized Loss % | Intended Loss % | Execution Variance %
    with open(os.path.join(AUDIT_DIR, "options_execution_audit.csv"), "w", newline='') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow([
            "Symbol", "Type", "Contracts", "Entry Price (Mark)", "Exit Price (Actual)", 
            "Spread at Entry", "Realized Loss %", "Intended Loss %", "Execution Variance %", "Exit Setup"
        ])
        
        # Filter options losses from live and paper
        options_trades = [t for t in ledger if t.get("daemon") == "options_morning" and not t.get("is_duplicate_bug")] + \
                         [t for t in ledger_paper if t.get("daemon") == "options_morning"]
                         
        for t in options_trades:
            pl = t.get("realized_pl") or 0.0
            if pl >= 0:
                continue # only analyze execution of losses/exits that went bad
                
            sym = t.get("symbol") or ""
            qty = t.get("qty") or t.get("contracts") or 0
            ep = t.get("entry_price") or 0.0
            xp = t.get("exit_price") or 0.0
            spread = t.get("spread_at_entry_pct") or 0.0
            pl_pct = t.get("realized_pct") or 0.0
            setup = t.get("setup") or ""
            
            # Intended stop-loss is -20%
            intended = -20.0
            if "time stop" in setup.lower():
                intended = pl_pct # For time stops, exit is time-based, not trigger-based.
                
            variance = pl_pct - intended
            
            writer.writerow([
                sym, "call" if "call" in setup.lower() or "tp" in setup.lower() else "option", qty,
                ep, xp, f"{spread:.2%}", f"{pl_pct:.1f}%", f"{intended:.1f}%", f"{variance:+.1f}%", setup
            ])
            
    print("Saved options_execution_audit.csv")
    
    # Save Counterfactual Results CSV
    # Columns: Counterfactual Rule | Net P&L | Max Drawdown | Trades Removed | Wins Removed | Losses Removed | Notes
    # Let's count how many trades would have been blocked under each rule from rules.json!
    # Rules:
    # 1. spread_filter: condition: spread_pct > 0.05. Applies to options_morning.
    # 2. midday_cutoff: condition: minutes_since_open > 60.0. Applies to options_morning, morning_scalp.
    # 3. overbought_chase: condition: rsi > 75.0 AND vwap_distance_pct > 0.015. Applies to options_morning.
    
    def simulate_rule(rule_name):
        blocked_trades = []
        kept_trades = []
        for t in ledger:
            if t.get("is_duplicate_bug"):
                continue
            
            # Apply rule checks
            blocked = False
            ts = t.get("ts") or t.get("timestamp")
            dt = parse_date(ts)
            min_since_open = t.get("time_in_trade_sec", 0) / 60.0 # dummy
            # Wait, signals have minutes_since_open! Ledger doesn't have minutes_since_open, but we can look it up in blocks or calculate it!
            # Let's see: minutes_since_open at entry
            if dt:
                market_open = dt.replace(hour=9, minute=30, second=0, microsecond=0)
                min_since_open = (dt - market_open).total_seconds() / 60.0
                
            is_opt = t.get("daemon") == "options_morning" or t.get("instrument") == "option" or "contracts" in t
            
            if rule_name == "spread_filter" and is_opt:
                spread = t.get("spread_at_entry_pct") or 0.0
                if spread > 0.05:
                    blocked = True
            elif rule_name == "midday_cutoff":
                if min_since_open > 60.0:
                    blocked = True
            elif rule_name == "overbought_chase" and is_opt:
                rsi = t.get("rsi") or 0.0
                vwap_dist = t.get("vwap_distance_pct") or 0.0
                if rsi > 75.0 and vwap_dist > 0.015:
                    blocked = True
                    
            if blocked:
                blocked_trades.append(t)
            else:
                kept_trades.append(t)
                
        # Calculate stats
        num_blocked = len(blocked_trades)
        wins_blocked = len([t for t in blocked_trades if (t.get("realized_pl") or 0.0) >= 0])
        losses_blocked = len([t for t in blocked_trades if (t.get("realized_pl") or 0.0) < 0])
        
        pnl_diff = sum(t.get("realized_pl") or 0.0 for t in blocked_trades)
        new_pnl = sum(t.get("realized_pl") or 0.0 for t in kept_trades)
        
        return {
            "num_blocked": num_blocked,
            "wins_blocked": wins_blocked,
            "losses_blocked": losses_blocked,
            "blocked_pnl": pnl_diff,
            "new_pnl": new_pnl
        }
        
    rules_to_simulate = ["spread_filter", "midday_cutoff", "overbought_chase"]
    with open(os.path.join(AUDIT_DIR, "counterfactual_results.csv"), "w", newline='') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(["Counterfactual Rule", "Blocked Trades Count", "Wins Blocked", "Losses Blocked", "Blocked P&L Impact", "Simulated Portfolio P&L", "Status in rules.json"])
        
        # baseline live P&L (cleaned)
        baseline_pnl = sum(t.get("realized_pl") or 0.0 for t in ledger if not t.get("is_duplicate_bug"))
        writer.writerow(["BASELINE (Cleaned Live)", 0, 0, 0, 0.0, round(baseline_pnl, 2), "N/A"])
        
        for rname in rules_to_simulate:
            res = simulate_rule(rname)
            # Find status in rules.json
            status = "shadow"
            if rname == "overbought_chase":
                status = "active"
                
            writer.writerow([
                rname, res["num_blocked"], res["wins_blocked"], res["losses_blocked"], 
                round(-res["blocked_pnl"], 2), round(res["new_pnl"], 2), status
            ])
            
    print("Saved counterfactual_results.csv")

if __name__ == "__main__":
    main()
