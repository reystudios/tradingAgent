# Scheduled Task: Genesis + Exodus 15-Minute Scan

## Schedule
- **Trigger**: Every 15 minutes, Monday through Friday.
- **Expression**: `*/15 9-15 * * 1-5` (during active trading hours).

---

## Directives & Execution Flow

When triggered, perform the following steps autonomously:

### 1. Safety Preflight Check
- Fetch your current Robinhood portfolio NAV.
- Execute the preflight safety core check:
  ```bash
  python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py preflight --nav <CURRENT_NAV>
  ```
- **If the preflight check fails (returns `"new_buys_allowed": false`)**:
  - Immediately log the status report.
  - DO NOT run any scan or buy executions.
  - You may still check existing positions to manage stop losses.
  - End execution.

### 2. Market Regime Check
- Execute the regime query:
  ```bash
  python3 ~/.claude/skills/genesis-exodus-scanner/scripts/fmp.py regime
  ```
- If the regime class is `HIGH_VOL` or `BEARISH`:
  - Do not scan for new buys.
  - Limit the task output to current position exit reviews.
  - Exit.

### 3. Scan & Select Entry
- Run the stock screener query:
  ```bash
  python3 ~/.claude/skills/genesis-exodus-scanner/scripts/fmp.py screener
  ```
- Filter the top stocks through the **Trend Template** using `fmp.py indicators <symbol>`.
- Score each candidate using the Scoring Index (from 0 to 10).
- If the highest confidence score is >= 8 and we have fewer than 3 active positions, and we have enough buying power:
  - Formulate the buy plan.
  - Place a limit order on Robinhood using the MCP tool.
  - Record the buy order:
    ```bash
    python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py buy-record '{"symbol": "<TICKER>"}'
    ```
  - Place GTC stop-loss and limit sell target orders in Robinhood.

### 4. Report Generation
- Print the scan report using the format defined in `~/.claude/skills/genesis-exodus-scanner/references/output-format.md`.
