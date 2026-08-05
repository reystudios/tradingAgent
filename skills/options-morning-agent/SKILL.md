# Autonomous Options Morning Trading Agent Skill

This skill implements the **Autonomous Options Morning Trading Agent**, which leverages the Robinhood MCP options capabilities to scan, review, and trade single-leg option contracts (Long Calls and Long Puts) fully autonomously every morning at 9:30 AM ET.

---

## 1. System Requirements & Directory Layout

- **Daemon Script**: Located at `~/.claude/skills/options-morning-agent/scripts/options_morning_daemon.py` or run directly from the workspace at `swing-trade-signal-engine/src/options_morning_daemon.py`.
- **State Directory**: Located at `~/.claude/skills/options-morning-agent/state/` containing:
  - `control.json`: Durable kill-switch (`"halted": true|false`) and breaker reset (`"losses_acknowledged": true|false`).
  - `nav_baseline.json`: Baseline NAV value recorded at session-open to evaluate drawdown.
  - `buys_today.json`: Trade counter to cap daily entries.
  - `ledger.jsonl`: Append-only log of closed options positions.
  - `journal.jsonl`: Detailed execution log of every scan loop.

---

## 2. Core Directives

### A. Preflight Safety Checks
Before conducting any buy scan or submitting options orders, the daemon performs these checks:
1. **Durable Kill Switch**: If `control.json` has `halted: true`, all buy scans and entries are disabled immediately.
2. **Daily Drawdown**: NAV baseline is set at market open. If the current portfolio equity falls 5% or more below this baseline, new buys are halted.
3. **Consecutive Losses**: If 2 of the last 3 closed options trades in `ledger.jsonl` were losses, new buys are blocked until the user resets `"losses_acknowledged": true` in `control.json`.
4. **Daily Trade Cap**: Limits new entries to 2 buy executions per day.

### B. Startup Timing Buffer
- The market opens at 9:30 AM ET.
- To prevent entering trades during the highly volatile first few minutes of open (when bid-ask spreads are excessively wide), the daemon waits for a **5-minute timing buffer (until 9:35 AM ET)** before scanning or executing new trades.

### C. Trading Hours Window
- **New Entries**: Permitted only between 9:35 AM ET and 10:30 AM ET (Golden Hour).
- **Position Monitoring**: Active between 9:30 AM ET and 4:00 PM ET.
- **Sleep Mode**: The script sleeps in low-power mode outside of market hours.

---

## 3. Options Selection Strategy

1. **Trend & Bias Identification**:
   - For configured tickers, query yfinance daily historical prices.
   - If the price is above the daily 20 SMA and 50 SMA, and 5-minute RSI is constructive (>=45), set a **Bullish Bias** (Long Call).
   - If the price is below the daily 20 SMA and 50 SMA, and 5-minute RSI is weak (<=55), set a **Bearish Bias** (Long Put).
   - Stand down (neutral) if there is no clear trend or if VIX is extremely elevated (>22).

2. **Expiration & Strike Matching**:
   - Filter expiration dates for the nearest Friday that is 3 to 14 days to expiration (DTE).
   - Filter active contracts for ATM or slightly Out-Of-The-Money (OTM) strikes:
     - **Call Strike**: Lowest strike price >= current stock price.
     - **Put Strike**: Highest strike price <= current stock price.
   - Select option contract and fetch its quote.

3. **Liquidity Guard**:
   - Calculate bid-ask spread: `spread = ask_price - bid_price`.
   - Reject the contract if the spread represents more than **15% of the mark price** (`spread / mark_price > 0.15`).

---

## 4. Execution & Sizing

- **Maximum Trade Allocation**: Lesser of 10% of portfolio equity or a hard limit of $200 per position.
- **Order Review**: Every buy and sell order is simulated via the `review_option_order` MCP tool to fetch estimated costs, collateral requirements, and PDT flags.
- **Order Submission**: Placed via `place_option_order` as a limit order at the bid-ask midpoint (mark price) with a unique `ref_id` for idempotency.

---

## 5. Exit Management

Open positions are polled every 10 seconds to evaluate:
- **Take-Profit (TP)**: Exit immediately if option premium rises **30% or more** above entry price.
- **Stop-Loss (SL)**: Exit immediately if option premium drops **20% or more** below entry price.
- **Time Exit**: Close positions automatically at **1 DTE** to avoid theta crush and assignment risk.
