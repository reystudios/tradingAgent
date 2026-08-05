---
name: options-morning-run
description: Options Morning Trading run — triggered daily at 9:30 AM ET (Mon-Fri) to manage open positions and scan for entry setups.
---

# Options Morning Run Scheduled Task

This task launches the autonomous Options Morning Trading Agent, configured to run continuously starting at 9:30 AM ET to manage open option contracts and look for new entry setups.

---

## 1. Setup & Configuration

- **Execution Command**:
  ```bash
  python3 ~/.claude/skills/options-morning-agent/scripts/options_morning_daemon.py \
      --tickers SPY,QQQ,AAPL,NVDA,TSLA,MSFT \
      --max-allocation 200.0 \
      --allocation-fraction 0.10 \
      --min-dte 3 \
      --max-dte 10 \
      --tp 0.30 \
      --sl 0.20 \
      --max-trades 2
  ```
- **Safety Overrides**: If the durable kill switch in `control.json` is set to `halted: true`, the script is blocked from executing any new trades (position exits are still processed).
- **Hours Window**: The script runs throughout standard market hours. New entries are only permitted between 9:35 AM ET and 10:30 AM ET. Positions are checked every 10 seconds.

---

## 2. Scan & Execution Flow

1. **Preflight**: Verify accounts, select the agentic-allowed account, fetch buying power/equity, and check baseline NAV drawdowns.
2. **Buffer Check**: Wait until 9:35 AM ET before running buy scans to let bid-ask spreads narrow.
3. **Position Monitor**: Query `get_option_positions` and check mark prices. Execute exits if:
   - Option premium hits +30% target.
   - Option premium hits -20% stop-loss.
   - Expiration date is today or tomorrow (<=1 DTE).
4. **Setup Scan**: During Golden Hour (9:35 AM - 10:30 AM ET), evaluate technical trends for watchlist tickers.
5. **Contract Filter**: Retrieve chains, identify expirations (3-10 DTE), and locate ATM/slightly OTM strikes. Verify bid-ask spread is <=15%.
6. **Execution**: Review the trade with `review_option_order`, submit the limit order via `place_option_order` at mark price, and log to journal.
7. **Stand Down**: Sleep outside trading hours.
