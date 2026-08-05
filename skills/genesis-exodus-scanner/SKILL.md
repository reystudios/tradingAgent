                                                            # Project Genesis + Exodus Trading Scanner Skill

This skill implements the **Project Genesis + Exodus Autonomous Trading Scanner**, a risk-first, long-only, capital-rotation market scanner. It integrates Financial Modeling Prep (FMP) for data signals, uses Robinhood MCP for order execution and position tracking, and enforces deterministic safety overrides via the `ops.py` safety core.

## 1. System Requirements & Setup

- **FMP Environment File**: The API key is stored in `~/.claude/skills/genesis-exodus-scanner/state/fmp.env` as `FMP_API_KEY=<key>`.
- **Deterministic Safety Core**: Located at `~/.claude/skills/genesis-exodus-scanner/scripts/ops.py`.
- **FMP Data Layer**: Located at `~/.claude/skills/genesis-exodus-scanner/scripts/fmp.py`.
- **References**: Supported by specific guidance files in `~/.claude/skills/genesis-exodus-scanner/references/`.

---

## 2. Main Directives

### A. Preflight Safety Check

Before conducting any buy scan or executing any trade, you MUST run a deterministic safety check:

1. Fetch the total portfolio value (NAV) using the Robinhood MCP server `get_accounts` tool to retrieve account equity, or fallback to cash + position value.
2. Run the preflight check command:
   ```bash
   python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py preflight --nav <TOTAL_PORTFOLIO_NAV>
   ```
3. **CRITICAL GATES**:
   - If the preflight output contains `"new_buys_allowed": false` or `"durable_kill_switch_tripped": true`, you **MUST NOT** scan for new trades, nor execute any buy orders. Stop execution immediately and output a safety warning.
   - If the preflight returns `"daily_loss_limit_tripped": true` or `"consecutive_losses_tripped": true`, do not enter any new trades.

### B. Trading Hours

- Scan activities must only be initiated during standard market hours (Monday - Friday, 9:45 AM to 3:45 PM ET).
- Position monitoring and stop checks (via the quick watch task) run from 9:30 AM to 4:00 PM ET.

### C. Cash Sizing & Risk Capping

- **Default Position Sizing**: Max allocation per trade is $100 or 10% of total portfolio cash (whichever is smaller) to ensure we remain cash-aware.
- **Maximum Active Positions**: 3 active long positions max.
- **Daily Buy Cap**: Max 3 new buy executions per day.
- **Default Action**: If there is no perfect setup matching the Genesis Breakout playbook rules, return **NO TRADE**.

---

## 3. Scan & Execution Flow

1. **Regime Classification**:
   Run `python3 ~/.claude/skills/genesis-exodus-scanner/scripts/fmp.py regime`. If the regime is `HIGH_VOL`, only manage exits; place no new buys.
2. **Scan/Screener**:
   Run `python3 ~/.claude/skills/genesis-exodus-scanner/scripts/fmp.py screener` to fetch the S&P/Large-Cap universe.
3. **Breakout Setup Filtering**:
   For candidate tickers, run `python3 ~/.claude/skills/genesis-exodus-scanner/scripts/fmp.py indicators <symbol>`.
   Filter tickers using the **Trend Template** (SMA 50 > 150 > 200, price above 200 SMA, price within 15% of 52-week high).
4. **Order Execution**:
   - Select the single best momentum setup based on RS score and pullback strength.
   - Run Robinhood MCP tool to place the buy order.
   - Call `python3 ~/.claude/skills/genesis-exodus-scanner/scripts/ops.py buy-record '{"symbol": "<ticker>"}'` immediately upon fill.
   - Place a mechanical stop loss and profit target order immediately.

For specific instructions on scan heuristics, see [playbooks.md](file:///Users/nate/.claude/skills/genesis-exodus-scanner/references/playbooks.md), and for order details, see [execution.md](file:///Users/nate/.claude/skills/genesis-exodus-scanner/references/execution.md).
