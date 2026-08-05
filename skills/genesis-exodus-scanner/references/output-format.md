# Project Genesis + Exodus Output Formats

All scheduled scans and watcher executions must format their terminal output and logs using the following templates to ensure consistent, scannable reporting.

## 1. Hourly Full Scan Report Template

```markdown
# Genesis + Exodus Market Scan Report - YYYY-MM-DD HH:MM

## 1. Safety Preflight Checklist
- **NAV Baseline**: $<BASELINE_NAV>
- **Current NAV**: $<CURRENT_NAV>
- **Session Drawdown**: <DRAWDOWN_PCT>%
- **Daily Buys**: <BUYS_COUNT>/3
- **Kill-Switch**: <ACTIVE_OR_ARMED> (<REASON>)
- **Loss Streak Breaker**: <PASS_OR_TRIPPED>
- **Verdict**: **NEW BUYS ALLOWED** / **HALTED**

## 2. Market Regime & Sector Breadth
- **Class**: <REGIME_CLASS> (VIX = <VIX_VAL>)
- **SPY Above 50/200 SMA**: <YES_NO>
- **QQQ Above 50/200 SMA**: <YES_NO>
- **Sector Performance Summary**:
  - Technology: <TECH_PCT>%
  - Financials: <FIN_PCT>%
  - Healthcare: <HLTH_PCT>%

## 3. Candidate Stock Screener (Top 5 Ranked)
| Ticker | Close | 50 SMA | 52wk High | RS vs SPY | Confidence Score | Verdict |
| :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| <SYM1> | $<C1> | $<SMA1> | $<H1> | <RS1> | <SCORE1>/10 | BUY Setup / Reject |
| <SYM2> | $<C2> | $<SMA2> | $<H2> | <RS2> | <SCORE2>/10 | Watchlist |

## 4. Execution Decisions
- **Decision**: **BUY <SYM>** / **NO TRADE**
- **Order Details**: 
  - Action: Buy <QTY> shares of <SYM> @ Limit $<PRICE>
  - Safety Target Stop-Loss: $<STOP_PRICE> (calculated at <STOP_PCT>%)
  - Target Profit-Taking Limit: $<TARGET_PRICE> (calculated at <TARGET_PCT>%)
```

---

## 2. Position Watcher Summary Template

```markdown
# Genesis Position Watcher Report - YYYY-MM-DD HH:MM

## 1. Active Portfolio Holdings
| Ticker | Shares | Cost Basis | Current Price | Unrealized P&L | Stop-Loss | Profit Target | Distance to Stop | Status |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| <SYM1> | <QTY1> | $<BASIS1> | $<C1> | $<PL1> (<PL_PCT1>%) | $<SL1> | $<PT1> | <SL_DIST1>% | Active |
| <SYM2> | <QTY2> | $<BASIS2> | $<C2> | $<PL2> (<PL_PCT2>%) | $<SL2> | $<PT2> | <SL_DIST2>% | Target Reached! |

## 2. Execution Actions Taken
- **Orders Closed**:
  - Sold <QTY> of <SYM> at Limit $<PT_PRICE> (Profit target hit: <PL_PCT>%)
  - Closed <QTY> of <SYM> at Market $<SL_PRICE> (Stop-loss hit: <PL_PCT>%)
- **System Action Note**: <E.g., No actions taken, trailing stops updated, or halted due to drawdown.>
```
