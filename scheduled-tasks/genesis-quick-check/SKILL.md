# Scheduled Task: Genesis Quick Check (Watcher)

## Schedule
- **Trigger**: Every 5 minutes, between 9:30 AM and 4:00 PM ET, Monday through Friday.
- **Expression**: `*/5 9-16 * * 1-5` (during active trading and checkout hours).

---

## Directives & Execution Flow

When triggered, perform the following steps autonomously:

### 1. Daily Drawdown Guard
- Fetch current Robinhood portfolio NAV.
- Check drawdown against the morning's baseline. If the drawdown has exceeded 5%:
  - Trigger system-wide emergency halt:
    ```bash
    python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py halt "Emergency Drawdown: session loss exceeded 5%"
    ```
  - Close all open positions immediately to preserve capital.
  - End execution.

### 2. Monitor Active Positions
- Retrieve current active holdings from Robinhood.
- For each position:
  - Fetch its current price.
  - Compare the current price against the entry cost basis.
  - **Stop-Loss Breach (Price <= Cost Basis * 0.97)**:
    - Execute a sell order immediately on Robinhood to close the position.
    - Record the exit:
      ```bash
      python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py ledger-add '{"symbol": "<TICKER>", "outcome": "stop", "realized_pl": <PNL_CASH>, "realized_pct": <PNL_PCT>}'
      ```
  - **Profit Target Breach (Price >= Cost Basis * 1.06)**:
    - If a limit sell order was not already filled, execute a sell order to close the position.
    - Record the exit:
      ```bash
      python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py ledger-add '{"symbol": "<TICKER>", "outcome": "win", "realized_pl": <PNL_CASH>, "realized_pct": <PNL_PCT>}'
      ```

### 3. Report Generation
- Print the watcher summary report using the format defined in `~/.claude/skills/genesis-exodus-scanner/references/output-format.md`.
