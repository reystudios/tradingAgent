# Trading Dashboard — Complete Technical Handoff

> Deep-dive reference for agents working on `trading-dashboard/`. Accurate as of 2026-07-12.
> Stack: **Next.js 14 (App Router, `next dev` on :3000) · React 18 · TypeScript · Tailwind · Recharts · lucide-react · clsx**.
> Everything is a single client-rendered page polling three local API routes that read JSON/JSONL state files from disk. There is no database and no auth; the API routes hardcode absolute paths on this machine.

---

## 1. File tree (source only)

```
trading-dashboard/
├── app/
│   ├── layout.tsx                 # root layout, globals.css (dark slate theme)
│   ├── page.tsx                   # THE page — all state, data fetching, panel composition
│   └── api/
│       ├── data/route.ts          # GET  → ledgers/journals/NAV for trades+KPIs+chart
│       ├── status/route.ts        # GET/POST → control.json (per-strategy halt/live toggles)
│       └── gate/route.ts          # GET  → gate/rules/scoreboard/universe data
├── components/
│   ├── FilterToggle.tsx           # combined | options | stocks view switch
│   ├── StatusBar.tsx              # per-strategy control cards (halt/resume, paper/live)
│   ├── UniverseGenerator.tsx      # dynamic watchlist scanner podium + ranked table
│   ├── RiskGovernorPanel.tsx      # drawdown gauges, day trades, rules count
│   ├── KPIPanel.tsx               # 4 KPI cards
│   ├── GateActivity.tsx           # tabs: Blocks / Counterfactuals / Rules
│   ├── RuleScoreboard.tsx         # per-rule saves/false-blocks/$-saved table
│   ├── PerformanceChart.tsx       # Recharts AreaChart equity curve
│   └── TradesTable.tsx            # expandable closed-trade rows + lesson cards
└── lib/
    ├── types.ts                   # all shared interfaces
    └── lessons.ts                 # client-side loss-diagnosis heuristics (Rules A–D)
```

## 2. Data sources on disk (who writes what)

Two state roots:

- `GATE_STATE = /Users/nate/Desktop/TradingAgent/tradingAgent/state/` (repo)
- `OPTIONS_STATE = ~/.claude/skills/options-morning-agent/state/` (skill)
- `STOCKS_STATE = ~/.claude/skills/genesis-exodus-scanner/state/` (separate Genesis stock scanner)

| File | Written by | Read by dashboard |
|---|---|---|
| `GATE_STATE/ledger.jsonl` | both daemons on every LIVE close (`log_exit_records`) — one JSON row per close, rich schema | `/api/data` (`centralLedger`), `/api/gate` (scoreboard join) |
| `GATE_STATE/ledger_paper.jsonl` | options daemon in PAPER mode (`mode:"paper"` tag) | **`/api/gate` scoreboard join only** — NOT `/api/data` (see §8) |
| `GATE_STATE/blocks.jsonl` | gate engine (`pre_trade_gate`) — every rule match, active or shadow, live or paper, with full signal snapshot | `/api/gate` |
| `GATE_STATE/counterfactuals.jsonl` | `gate/counterfactual.py` — resolved sims of active-rule blocks (`sim_pnl_usd`, `sim_exit_reason`) | `/api/gate` |
| `GATE_STATE/cf_pending.json` | counterfactual tracker (unresolved queue, max 20) | `/api/gate` (count only) |
| `GATE_STATE/rules.json` | hand-edited / agent-edited; hot-reloaded by gate engine | `/api/gate` |
| `GATE_STATE/day_trades.jsonl` | daemons on same-day round trips (live only) | `/api/gate` (rolling 5-day count) |
| `GATE_STATE/dynamic_universe_scores.json` | universe_generator (pre-market scanner in morning_scalp daemon) | `/api/gate` → UniverseGenerator |
| `OPTIONS_STATE/journal.jsonl` | options daemon (live): `options_buy` + `options_exit` actions | `/api/data` (buy-metadata enrichment) |
| `OPTIONS_STATE/journal_paper.jsonl` | options daemon (paper) | **nothing yet** |
| `OPTIONS_STATE/ledger.jsonl` | options daemon (live, legacy simple schema w/ `timestamp` field) | `/api/data` → NAV history + `/api/gate` P&L totals |
| `OPTIONS_STATE/nav_snapshot.json` / `nav_baseline.json` | options daemon | `/api/data` NAV resolution |
| `OPTIONS_STATE/control.json` | daemons (halt flips), `/api/status` POST, agents | `/api/status` |
| `STOCKS_STATE/ledger.jsonl`, `nav_baseline.json` | Genesis stock scanner (dormant since Jun 29) | `/api/data` |

**Ledger schema (central, one row per close):** `ts` (ISO, ET offset), `daemon` (`options_morning` \| `morning_scalp`), `mode` (`live`\|`paper`, added Jul 9), `signal_id` (joins to blocks/counterfactuals), `symbol`, `qty`, `entry_price`, `exit_price`, `realized_pl`, `realized_pct`, `setup` (exit reason string), `risk_at_entry_usd`, `r_multiple`, `spread_at_entry_pct` (decimal), `slippage_*`, `mae_pct`/`mfe_pct` (percent points), `time_in_trade_sec`, `lesson_category`, `gate_version`, optional `backfilled: true`.

## 3. API routes — exact behavior

### `/api/data` (GET)
Reads: `OPTIONS_STATE/journal.jsonl`, `OPTIONS_STATE/ledger.jsonl`, `STOCKS_STATE/ledger.jsonl`, `GATE_STATE/ledger.jsonl`, NAV files.
Returns `{ optionsJournal, optionsLedger, stocksLedger, centralLedger, optionsNav, stocksNav, navSource }`.
NAV resolution (`getOptionsNAV`): prefer `nav_snapshot.json` when `equity > buying_power` (only written on real portfolio fetches), else `nav_baseline.json` when `baseline > 50`, else null. `optionsNav` is returned re-dated to today.

### `/api/status` (GET/POST)
Single source: `OPTIONS_STATE/control.json` (shared by both daemons).
- GET returns the whole control object. If `strategies` map is missing it **seeds** it with 4 entries (`options_morning`, `morning_scalp`, `synthetic_wheel`, `bb_scalper`), initializing `options_morning` from the legacy global `halted`/`live` flags, and writes the file back.
- POST body `{ strategy, field: 'halted'|'live', value }` sets `control.strategies[strategy][field]`. Side effects: un-halting ANY strategy clears the **global** `halted`+`halt_reason`; changes to `options_morning` also mirror onto the global `halted`/`live` for daemon backward-compat.
- ⚠️ The Python daemons currently read only the **global** `halted`/`live` flags (and the options daemon's live-ness actually comes from its `--live` CLI flag, not control.json). Per-strategy toggles for `synthetic_wheel`/`bb_scalper` are UI state only unless/until daemons read `strategies.*`. Not verified whether the newest `morning_scalp_daemon` reads them.

### `/api/gate` (GET)
Reads all `GATE_STATE` files. Returns `{ blocks (last 100, newest first), counterfactuals (last 100), pendingCount, rules, rulesVersion, rulesUpdatedAt, dayTrades, dailyPnl, weeklyPnl, scoreboard, universeScores }`.
- `getPnlTotals()` sums `realized_pl` from **skill** options ledger + genesis stocks ledger, bucketing by `timestamp ?? ts` date-string vs today / Monday-of-week. ⚠️ Uses `toISOString()` (UTC) for "today", so after 8 PM ET the daily figure rolls to the next date.
- `getScoreboard(blocks, cfs, rules)` — the learning-loop join. Dedupes on `(signal_id, rule_id)`. For each block: triggers+1; outcome = counterfactual `sim_pnl_usd` if one exists (active-rule blocks) else central-ledger `realized_pl` matched on `signal_id` (shadow-rule hits — the trade executed). pnl<0 ⇒ save (+|pnl| to netSaved); pnl>0 ⇒ falseBlock (−pnl). `evaluated` counts resolved ones; `triggers − evaluated` = pending. Rules with zero triggers still appear. **The Python twin is `jobs/rule_scoreboard.py`** (reads BOTH `ledger.jsonl` and `ledger_paper.jsonl`; ⚠️ this TS version reads only `ledger.jsonl` — paper outcomes resolve in the Python job but show as pending in the UI panel; keep both in sync when editing).

## 4. page.tsx — client logic

State: `trades`, `navHistory`, `status`, `gateData`, `universeScores`, `filter`, `baselineNAV`, loading/refresh timestamps.
`fetchData()` fires all three routes in parallel (`cache: 'no-store'`), on mount and every **30 s** (`setInterval`), plus manual Refresh button.

**NAV derivation (`baselineNAV`)**: `optionsNav.baseline + Σ(options skill-ledger P&L dated AFTER baseline date) + stocksNav.baseline + Σ(stocks P&L after its baseline date)`. Falls back to `allPL` if ≤ 0.

**`buildTrades(data)`** — trades table source of truth:
- One `Trade` per `centralLedger` row (`daemon==='options_morning'` ⇒ type `options`, else `stock`). ID: `central-${index}-${ts}`.
- Enrichment: journal `options_buy` entries grouped by symbol; picks the **latest buy with timestamp ≤ exit ts** to supply `optionType`, `strike`, `entryReason` (heuristic join — safe since one-entry-per-symbol-per-day, but can mislabel older repeat-symbol history).
- `entryTimestamp` = exit ts − `time_in_trade_sec` (fallback: buy ts, then exit ts). `holdDuration` = rounded minutes.
- Genesis `stocksLedger` rows appended as minimal `stock` trades (qty 1, entry=exit ts).
- Sorted ascending by exit ts; TradesTable re-sorts descending for display.

**KPI computations** (client-side over `filteredTrades`): totalPL, winRate = wins/total, totalPLPct = totalPL / currentNAV, where `currentNAV = baselineNAV > 0 ? baselineNAV : allPL`.

**`buildNavHistory(data)`** — equity curve: merges skill options ledger + genesis ledger chronologically; `impliedStart = (optionsBaseline + stocksBaseline) − ΣtotalLedgerPL`; walks forward adding each `realized_pl` ⇒ one `NavPoint {date, balance}` per trade. ⚠️ Uses the **skill** ledger, not the central one, and knows nothing about paper.

**Control handlers**: `handleToggleHalt` / `handleToggleLive` POST `/api/status` then re-fetch.

## 5. Components — props & render behavior

- **FilterToggle** — `{value, onChange}`; three buttons; pure UI.
- **StatusBar** — `{status, onToggleHalt, onToggleLive}`. Shows amber `rules_degraded` banner if set. Renders one **StrategyCard** per `status.strategies` entry: name, id, HALTED/ACTIVE pill, `PAPER TEST`↔`LIVE MONEY` toggle (cyan/rose), HALT↔ACTIVATE button (red/green, pulses when halted). Null-safe placeholder while loading.
- **UniverseGenerator** — `{data: {updated_at, scores[]} | null}`. Empty state explains the 9:30 scanner. Else: top-3 "podium" cards (gold/silver/bronze gradients, score circle, MOM/GAP/VOL minis) + searchable ranked table; first 10 rows badged "Active Watchlist"; score chip color-banded ≥80 green / ≥60 indigo. `UniverseScore = {symbol, score, momentum, gap, volume, news, trend, liquidity, price, spread, gap_pct}`.
- **RiskGovernorPanel** — `{nav, dailyPnl, weeklyPnl, dayTrades, rules, pendingCFs}`. Four cells: Day Trades (shows "unlimited (modernized)", gauge always empty), Daily & Weekly drawdown gauges (fill = |min(pnl,0)|/limit; amber ≥75%, red on breach + "Halt Active" chip), Rules Engine counts (active/shadow + first shadow's `shadow_until`). ⚠️ **Display limits are hardcoded in the component**: `DAILY_LIMIT_PCT=0.03`, `WEEKLY_LIMIT_PCT=0.06`, `MAX_DAY_TRADES=3` — these are cosmetic and do NOT track `gate/governor.py` `LIMITS` (which has diverged); treat this panel as illustrative, not authoritative.
- **KPIPanel** — 4 accent-bordered cards: Total NAV (+gain since start), Net Profit ($ + % return), Win Rate (green ≥50% else amber), Trade Breakdown (respects filter).
- **GateActivity** — `{blocks, counterfactuals, rules}`; header chips (blocks today via UTC date-prefix match; $saved/$cost from cf `sim_pnl_usd`); tabs:
  - *Blocks*: expandable rows — symbol, CALL/PUT/SHARES tag, rule chip (red BLOCKED for active / indigo "shadow hit"), RSI/spread/notional; expanded: daemon, qty, bid/ask, minutes-since-open.
  - *Counterfactuals*: summary bar (saved vs opportunity-cost vs net) + per-cf rows: would-have outcome icon (tp/stop/time/eod), rule id, ±$ with "loss avoided"/"opportunity cost".
  - *Rules*: rules.json entries with status badge, lesson category, per-daemon tags; expanded shows condition JSON + shadow_until note.
- **RuleScoreboard** — `{entries: RuleScoreboardEntry[]}` sorted by netSaved desc; header chip = Σ net gate value; columns: rule (mono + lesson chip), status badge, triggers, losses prevented (green), wins missed (amber), pending (= triggers−evaluated), Est. $ Saved (±colored).
- **PerformanceChart** — Recharts AreaChart of NavPoints; emerald gradient; Y domain = min/max ±15% padding; header shows current balance and total gain vs first point. ⚠️ Hardcoded `MILESTONES` ($250 start / $239 drawdown / $315 surge) are **stale** — from an old account era; ReferenceDots attach to closest-balance points and are now meaningless; subtitle "from $250 starting capital" equally stale.
- **TradesTable** — `{trades}`; header w/ legend (🏆 win / 💡 lesson); rows: expand chevron, OPT/STK badge, symbol + CALL/PUT + strike + ×qty, exit ts + hold time, entry→exit price hover, ±P&L, outcome badge. Expanded: price/qty/hold stats; execution-quality stats (R-multiple, spread-at-entry %, MAE/MFE, lesson category — populated from central-ledger fields, present on trades since Jul 8); Entry Signal card (journal reason); Exit Trigger card; win analysis (`getWinSummary`) or loss lesson card (`getLessonLearned`) with rule badge + recommendation.
- **lib/lessons.ts** — pure client heuristics on the `Trade` (independent of the daemon's `lesson_category`): Rule A overbought call (entryReason RSI≥70) / oversold put (≤35), Rule B midday entry (11:30–14:00 ET parsed naively from entryTimestamp string), Rule C wide spread (parses "spread" from reason or `spreadAtEntryPct ≥ 0.05`), Rule D low-beta ticker set (KO, PG, T, …), generic fallback. `getWinSummary` produces the "why it worked" blurb.

## 6. Types (lib/types.ts, current)

Key interfaces: `OptionsJournalEntry` (buy/exit union), `OptionsLedgerEntry` (legacy skill ledger), `StockLedgerEntry` (genesis), `CentralLedgerEntry` (full schema incl. `mode`, `signal_id`, execution-quality fields), `Trade` (view model incl. `rMultiple`, `spreadAtEntryPct`, `maePct`, `mfePct`, `lessonCategory`, `signalId`), `NavPoint`, `NavBaseline`, `RuleScoreboardEntry {ruleId,status,lessonCategory?,triggers,saves,falseBlocks,netSavedUsd,evaluated}`, `StrategyControl {name,halted,live}`, `StatusData {halted?,halt_reason?,live?,losses_acknowledged?,rules_degraded?,strategies?}`, `DashboardData` (the /api/data payload).

## 7. System context the dashboard reflects

- **Since 2026-07-09 the options daemon runs in PAPER mode** (no `--live`): simulated fills at mark, $1,000 simulated bankroll (`PAPER_STARTING_NAV` + paper P&L), positions in `active_positions_paper.json`, all-day window. Real ledgers are frozen (live week ended ≈ −$260; real account ≈ $990 cash).
- Strategy roster is expanding (control.json seeds `synthetic_wheel`, `bb_scalper`; morning_scalp daemon now imports a universe generator + wheel strategy). The dashboard's `daemon` field mapping (`options_morning` ⇒ options, everything else ⇒ stock) will need per-strategy treatment as those come online.
- The exit ladder that produces `setup` strings: `Stop-Loss hit`, `Breakeven ratchet stop`, `Scale-out: resting/simulated TP fill`, `Trailing stop on runner`, `Programmatic Take-Profit`, `Time stop hit`, `DTE exit`.

## 8. Known gaps / quirks (ordered by importance)

1. **Paper blindness in `/api/data`**: paper trades (`ledger_paper.jsonl`, `journal_paper.jsonl`) are invisible to TradesTable/KPIs/chart, while KPIs show frozen live books. Planned fix: a Paper/Live source toggle in page.tsx that swaps ledger/journal paths (and uses $1,000 + paper P&L as NAV).
2. **TS scoreboard vs Python scoreboard divergence**: `app/api/gate/route.ts#getScoreboard` reads only `ledger.jsonl`; `jobs/rule_scoreboard.py` reads live+paper. Paper-resolved shadow hits show as "pending" in the UI.
3. **RiskGovernorPanel constants are cosmetic** and no longer match `gate/governor.py` LIMITS; blocks/cf "today" chips and `/api/gate` P&L bucketing use **UTC** dates (wrong after 8 PM ET).
4. **PerformanceChart milestones/subtitle stale** ($250-era); NavHistory built from skill ledger (not central), excludes paper, and `impliedStart` math breaks if baselines are missing/paper-polluted.
5. **Per-strategy toggles are partially decorative**: only `options_morning` syncs to the global flags daemons actually read; the options daemon's paper/live is really controlled by the `--live` CLI flag in `run-options-daemon.sh`, so the UI "LIVE MONEY" toggle for it does NOT by itself switch modes.
6. **Journal-buy enrichment is a heuristic** (latest buy ≤ exit per symbol) — fine going forward (one entry/symbol/day) but can mislabel pre-Jul-9 repeat-symbol history; historical duplicate round trips appear as merged backfilled journal exits.
7. Central ledger contains 9 `backfilled:true` rows (Jul 1–6) with reduced schema (no time_in_trade/MAE/MFE/signal_id) — expanded trade rows for those show fewer stats.
8. `/api/status` GET seeds & writes control.json as a side effect of a read; concurrent daemon writes could race (last-writer-wins, no locking anywhere in the system — all state files are bare JSON).
