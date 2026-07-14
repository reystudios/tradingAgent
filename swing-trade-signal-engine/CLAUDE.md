# swing-trade-signal-engine — operational context

Read this before exploring the codebase — it exists so a new session doesn't have
to re-derive architecture and safety rules from scratch. See README.md (repo root)
for the original product vision/screening-criteria spec; this file is the
operational/safety/architecture map on top of that.

## What this is, right now

An automated equity (and nascent options) trading system for a real Robinhood
"Agentic" cash account (~$50 real balance, account #854181765 — no margin,
no short-selling; account is expected to grow, dry-run sizing assumes $300
via `.env`'s `ACCOUNT_BALANCE` — see Conventions). It runs unattended via
launchd — market_open 9:30, mid_morning 9:45, midday 12:00 (currently no
strategy, see below), power_hour 15:00.

**As of 2026-07-13, `synthetic_wheel.py`'s `midday` slot is disabled** (see
"Currently scheduled" and "Known backlog" below) — a code review found it and
`main.py`'s paper mode fight over the same shared portfolio. `main.py`'s
swing scan is unaffected and keeps running on its normal 3x/day schedule.

**As of 2026-07-09, `.env`'s `ACCOUNT_MODE=paper`** — every scheduled slot
(main.py's 3x/day swing scan) is now trading a persisted **simulated** $500
portfolio instead of touching the real account at all beyond fetching live
quotes. This is a deliberate step before scaling real position sizes: paper
mode exercises the *entire* system — entries, automated stop/target/time-stop
exits — end to end. `synthetic_wheel.py` also has a paper mode
(`run_wheel_strategy_paper()`, sharing the same simulated portfolio) but it
isn't currently scheduled — see above. See "Mode matrix" below for the full
real/dry_run/paper breakdown. **Careful, `ACCOUNT_MODE=real` is not "live
trading" in the order-placing sense either**: the scheduled jobs pass
`--live` to `main.py` (real quotes/buying power from Robinhood), but
`TRADING_MODE` (`.env`) is the only thing that gates whether a *real* order
is actually placed when `ACCOUNT_MODE=real` — check `.env` directly, don't
infer either setting from `slots.yaml`.

## Safety rules — do not skip these

- **System-wide dry-run default.** `TRADING_MODE` env var defaults to `dry_run`;
  every order placement routes through `execution/order_gateway.py`'s
  `OrderGateway`, the single chokepoint. Never bypass it with a direct
  `client.execute_trade(...)` call. `cancel_equity_order` calls are a separate
  real API call `OrderGateway` doesn't cover (only `place_*` does) — `main.py`'s
  `_cancel_resting_order()` gates it on `TRADING_MODE` explicitly (fixed
  2026-07-09), mirroring `synthetic_wheel.py`'s pre-existing `if dry_run: ...
  else: real cancel` pattern; don't add a new cancel call anywhere without the
  same gate.
- **Never call `RobinhoodMCPClient.connect()` (or anything that triggers it,
  including running a live script) without warning the user first** — it opens
  a real OAuth browser tab against the real account. This has happened
  accidentally before; always ask first, even for "just testing startup."
- **Kill switch**: `output/KILL_SWITCH` (path in `config.KILL_SWITCH_PATH`) —
  if present, `scheduler/dispatch.py` skips every spawn before evaluating
  anything else. `touch` to halt, delete to resume. `KILL_SWITCH_PATH` is
  always anchored to `REPO_ROOT` regardless of cwd (fixed 2026-07-09 — a bare
  relative `.env` override previously resolved against cwd, and every
  scheduled job runs with `cwd=src/`, so touching the top-level `output/`
  file a human would actually reach for silently did nothing).
- **Cash account, no shorting**: `.env` sets `ALLOW_SHORT_SELLING=false`. The
  `ScreenerConfig.allow_short` dataclass default is `True` — don't assume the
  default is safe, it's the `.env` override that makes it safe for this account.
- **Multi-partner repo.** Several people iterate on this independently. Never
  merge branches to `main` unless explicitly asked. Additive changes preferred
  over invasive rewrites of scripts partners rely on.
- **Never commit without explicit approval**, even after a big batch of fixes —
  the user reviews changes and says "commit" when ready.

### Mode matrix: TRADING_MODE x ACCOUNT_MODE

Two independent axes. `ACCOUNT_MODE` (`.env`, default `real`) decides whose
balance/positions get touched; `TRADING_MODE` only means something when
`ACCOUNT_MODE=real`:

| ACCOUNT_MODE | TRADING_MODE | Behavior |
|---|---|---|
| `real` | `dry_run` (default) | Real Robinhood connection (real quotes/buying power/positions), no order ever sent — what all 5 launchd plists run today. |
| `real` | `live` | Real orders placed for real, via `OrderGateway`. |
| `paper` | irrelevant | Persisted simulated portfolio (`execution/paper_portfolio.py`), real live quotes via `RobinhoodMCPClient` for realistic pricing, but zero other real-account contact — never `get_buying_power`/`get_equity_positions`/`get_equity_orders`/`cancel_equity_order`/`execute_trade`/`execute_option_trade`. Every paper fill mutates the ledger; there is no "paper + dry_run = don't touch it" fourth mode. Needs `--live` (main.py) to open the quote connection at all — without it, `main.py` prints a note and falls back to offline `run_dry()`. **Exists for both `main.py` (`run_paper()`) and `synthetic_wheel.py` (`run_wheel_strategy_paper()`), sharing one `PAPER_PORTFOLIO_PATH` cash/positions pool** — but only `main.py` is currently scheduled (see "Known backlog": the two scripts have no concept of which one opened a given position, so running both against the same portfolio isn't safe yet). Still calls `RobinhoodMCPClient.connect()` for quotes and is covered by the "warn before connect()" rule above even though it can never place a real order.

## Architecture map

```
src/
  agents/head_agent.py       equity screener/scorer — build_watchlist(), position sizing
  agents/options_agent.py    CSP -> covered-call wheel plan builder (not live-scheduled)
  agents/options_filters.py      shared liquidity/earnings/delta-selection helpers (OptionsAgent + DirectionalOptionsAgent)
  agents/directional_options_agent.py   long calls/puts off the swing signal — advisory only, never places an order
  data/robinhood_mcp_client.py   MCP client — snapshots, buying power, execute_trade/execute_option_trade
  data/market_data_client.py     dry-run (no-broker) equity data via yfinance
  data/options_data_client.py    dry-run options chain data via yfinance (no greeks -> Black-Scholes approx)
  data/calendar_client.py    earnings (Finnhub, yfinance fallback) + macro events (FRED)
  data/ticker_discovery.py   fresh, non-persisted daily candidate tickers, additive to curated lists
  data/market_regime.py      shared SPY-uptrend check (main.py + discover_and_evaluate.py)
  discover_and_evaluate.py   discovery + dual (swing + directional-options) evaluation — advisory only, no orders ever
  reports/generate_discovery_report.py   discover_and_evaluate.py's report writer (discovery_eval_<date>.md/.csv)
  execution/order_gateway.py     THE dry-run/live chokepoint — TradingMode, OrderGateway
  execution/paper_portfolio.py    ACCOUNT_MODE=paper's persisted simulated portfolio (PaperPortfolio, fill_buy/fill_sell)
  execution/paper_order_gateway.py    ACCOUNT_MODE=paper's OrderGateway equivalent — no RobinhoodMCPClient reference, structurally cannot touch the real account
  execution/position_state.py    tracked open positions for main.py's automated exit management — PositionState, decide_exit(), confirm_fill(), mark_pending_removal()/clear_pending_removal() (two-consecutive-miss grace period before untracking a position)
  execution/paper_pending_orders.py    synthetic_wheel.py's paper-mode resting-order simulation — poll-based, since PaperOrderGateway fills are immediate
  execution/atomic_json.py    shared atomic-write/read-or-default JSON helpers used by paper_portfolio.py/position_state.py/paper_pending_orders.py
  scheduler/dispatch.py      entrypoint launchd calls: kill-switch + market-calendar checks, then spawns
  scheduler/process_runner.py    subprocess spawn/collect, per-strategy timeout, singleton PID locks
  scheduler/registry.py      slots.yaml loader — which strategies run for which trigger slot
  scheduler/slots.yaml       the actual schedule registry (human-edited, supports comments)
  strategies/options_wheel.py    options wheel CLI entrypoint (not currently scheduled)
  backtest/data_loader.py    yfinance start=/end= historical fetch — the only network call in backtest/
  backtest/fills.py          pure fill/exit simulation on daily OHLC bars (SimulatedTrade)
  backtest/stats.py          pure win-rate/expectancy/drawdown aggregation (BacktestStats)
  backtest/engine.py         day-by-day walk-forward loop, reuses HeadAgent.build_watchlist() as-is
  backtest/run_backtest.py   CLI: --tickers --start --end [--sweep field=v1,v2,...] [--account-balance]
  main.py                    equity swing-scan entrypoint (dry-run default, --live flag, run_paper() under ACCOUNT_MODE=paper, _manage_open_positions() automated exits in run_live())
  synthetic_wheel.py         equity wheel-style strategy — has a paper mode (run_wheel_strategy_paper()) but NOT CURRENTLY SCHEDULED (see "Known backlog")
  etf_scalper.py             leveraged TQQQ/SOXL scalper — not scheduled (disabled, high-risk)
  morning_scalp_daemon.py    long-running daemon variant of etf_scalper — not scheduled
```

Currently scheduled (see `scheduler/slots.yaml`): equity swing scan (`main.py`,
3x/day) and `discover_and_evaluate.py` (once daily, `market_close` — advisory
only, writes a report, never places an order). `synthetic_wheel.py`'s `midday`
slot is disabled (see "Known backlog" — kept as an explicit empty list in
`slots.yaml`, not removed, since `dispatch.py`'s `get_slot()` raises on a
missing slot name and the `midday` launchd plist still fires daily expecting
this key to exist). Options wheel, ETF scalper, the scalp daemon, and
`backtest/` exist but are deliberately not wired into any slot — `backtest/`
is an on-demand CLI tool by design (historical, not a live trigger), the
others are disabled on small-account risk grounds.

## Backtesting

`backtest/engine.py` walks forward day-by-day per ticker and calls the real
`HeadAgent.build_watchlist()` on each day with no open position — it does not
re-implement the filter/scoring/sizing chain, so any change to `head_agent.py`
is automatically reflected here. Fill/exit is simulated on daily OHLC only (no
intraday data): entry fills the first day `High`/`Low` reaches the trigger
(discarded if not filled within 5 trading days), exit resolves against
stop/target_1 over the next 20 trading days (stop wins if both are touched on
the same bar; force-closed as `time_stop` if neither hits). It intentionally
does not model portfolio-level concurrency (`max_open_trades`, shared cash) —
it answers "does this rule set have positive per-trade expectancy," not "what
would my account curve have looked like."

```
cd swing-trade-signal-engine/src
python3 -m backtest.run_backtest --tickers F,SOFI,AAL --start 2024-01-01 --end 2025-01-01
python3 -m backtest.run_backtest --tickers F,SOFI,AAL --start 2024-01-01 --end 2025-01-01 \
    --sweep min_reward_to_risk=1.0,1.5,2.0   # compares ScreenerConfig variants, one row per value
```

Output: console summary + CSV under `output/backtests/` (gitignored, same as
`output/` generally). Never imports `OrderGateway`/`RobinhoodMCPClient` — a
backtest run cannot place a real order or open a live connection, structurally,
regardless of `TRADING_MODE`.

## Conventions

- All live order placement goes through `RobinhoodMCPClient.call_tool()` — the
  single null-check point for `self.session`. Don't reach into
  `self.session.call_tool(...)` directly in new code.
- Position sizing takes `min(risk-based shares, concentration-cap shares)` —
  see `AccountConfig.max_position_percent` / `HeadAgent._calculate_position_size`.
  A tight stop alone must never be allowed to size a position past the
  concentration cap.
- Robinhood option orders require `legs: [{option_id, side, position_effect}]`
  and `price` — NOT the equity-order field shape (`symbol`/`limit_price`/etc).
  `option_id` must be resolved via `get_option_instruments` at execution time;
  yfinance (the dry-run chain source) has no concept of it.
- Startup banners print the resolved trading mode *after* `OrderGateway` has
  resolved it (not the raw CLI flag) — the CLI flag and env var can disagree.
- `.env`'s `ACCOUNT_BALANCE` is a **dry-run-only** value — `main.py --live`
  always overrides `AccountConfig.account_balance` with real fetched buying
  power via `dataclasses.replace(...)`, so this never affects live sizing.
  Currently `300` (bumped from the real `~$50` balance, anticipating a
  top-up) — safe to change freely, it only changes dry-run report/backtest
  math. `run_backtest.py`'s `--account-balance` overrides it per-run without
  touching `.env` at all.

## Testing

```
cd swing-trade-signal-engine
python3 -m pytest tests/ -q          # 182 tests, should all pass
```

Tests live in `tests/`, fixtures in `tests/fixtures/`. `test_dispatch_preconditions.py`
monkeypatches `process_runner.ORCHESTRATOR_LOG_PATH` per-test — don't assert
against the real `output/orchestrator.log` in new tests.

## Type checking

Pyrefly (not Pylance) — config at `pyrefly.toml` (`search-path`/`python-interpreter-path`
keys, its own schema distinct from VS Code's Python extension settings).

## Shipped

- **Backtesting infrastructure** (`backtest/`, see above) — was priority 1 of
  the backlog below. Nothing in `head_agent.py` changed to build it; it
  measures today's exact rules, doesn't alter them.
- **ATR-based/volatility-scaled stops** — was priority 2. `ScreenerConfig.use_atr_stops`
  (default `True`) + `atr_stop_multiplier` (default `3.0`), computed in
  `HeadAgent._stop_distance`. Fixed 3% flat stop kept as an opt-out
  (`use_atr_stops=False`, `fixed_stop_percent=0.03`). Validated via
  `backtest/run_backtest.py --sweep atr_stop_multiplier=1.0,1.5,2.0,2.5,3.0,3.5,4.0,5.0`
  over the 13 curated tickers, 2023-2025: fixed-3% baseline was ~breakeven
  (+0.01R expectancy, 225 trades, 33.8R max drawdown); 3.0x ATR: +0.19R
  expectancy, 96 trades, 10.7R max drawdown, ~16-day avg hold. Wider
  multipliers (3.5x+) had marginally better expectancy but a shrinking,
  less-trustworthy sample (down to ~80 trades) and 3+ week holds — 3.0
  was chosen as the balance point, not the single best-looking number.
- **Real market-regime filter** — was priority 3. `ScreenerConfig.use_regime_filter`
  (default `True`) hard-gates new longs via `is_market_in_uptrend`
  (`indicators/calculations.py`: SPY close > SMA50 > SMA200), computed via
  `data/market_regime.py`'s `check_market_regime()` for live/dry-run (shared by
  `main.py` and `discover_and_evaluate.py`) and per-day (cached,
  shared across tickers) in `backtest/engine.py`. Distinct from and additive
  to `macro_context`, which still only nudges score. Validated via
  `backtest/run_backtest.py --sweep use_regime_filter=True,False`: off gave
  +0.19R expectancy/10.7R max drawdown (96 trades); on gave +0.17R/7.9R
  drawdown (83 trades) — chosen for the ~26% drawdown cut over the small
  expectancy giveback, matching the small-account avoid-blowups philosophy;
  this one was a closer call than the ATR-stop sweep, not a clean win.
- **Widened RSI band** — was priority 4/last item of the backlog below.
  `ScreenerConfig.rsi_lower_bound`/`rsi_upper_bound` (default `45.0`/`85.0`),
  used in `HeadAgent._has_long_trend_strength` to decide whether RSI counts
  as "constructive" for a long setup. Old hardcoded band was 45-70 — excluding
  RSI>70 threw out genuine momentum in a trend-following system ("overbought"
  isn't "about to reverse" in a real uptrend). Validated via
  `backtest/run_backtest.py --sweep rsi_upper_bound=70,75,80,85` over the 13
  curated tickers, 2023-2025 (ATR stops 3.0x and the regime filter both on):
  70 gave +0.17R expectancy/7.91R max drawdown/83 trades; 85 gave +0.22R/6.07R/93
  trades — unlike the ATR-stop and regime-filter sweeps, this was a clean win
  across every metric (expectancy, win rate, drawdown, trade count), not a
  tradeoff.
- **Discovery + directional-options evaluation (advisory only)** — was backlog
  item 2 below ("researched, not started"); now implemented, but **unlike every
  entry above, NOT sweep-validated** — see "Known backlog" for why (no
  historical options chain data exists to backtest against). `discover_and_evaluate.py`
  (scheduled once daily, `market_close`) reuses `TickerDiscoveryClient.discover()`
  (via the new shared `data/ticker_discovery.py`'s `discover_extra_tickers()`,
  also used by `main.py`) and `HeadAgent.build_watchlist()` unchanged, then
  builds a long call/put plan (`agents/directional_options_agent.py`'s
  `DirectionalOptionsAgent`, LONG bias → call, SHORT bias → put) sized by
  premium cost (not collateral) against its own budget —
  `DirectionalOptionsConfig.max_risk_percent` (default `0.30`), deliberately
  independent of `AccountConfig.max_risk_percent` (equity's `2%`), since a
  long option's max loss is capped by construction and 2% of a ~$300 account
  ($6) is smaller than almost any real contract's 100-share-multiplier cost —
  every pick would otherwise be skipped. When the best contract's premium
  still exceeds the budget, the plan is returned anyway with `contracts=0` (a
  "would have picked this" hypothetical, distinct from no plan at all) instead
  of being silently dropped, so the report stays informative even before the
  account can afford a full contract. `ScreenerConfig.allow_short` is
  overridden to `True` for this evaluation only (a long put isn't a short
  sale, so the cash-account restriction doesn't apply) — the real
  equity-facing config is untouched. `target_call_delta`/`target_put_delta`
  default to `0.40` and `max_risk_percent` defaults to `0.30`
  (`DirectionalOptionsConfig` in `config.py`) as **explicit, deliberately
  chosen but NOT validated guesses** — revisit once there's a dry-run track
  record to look at. **Contains no
  `OrderGateway`/`RobinhoodMCPClient` import at all** (enforced by
  `tests/test_discover_and_evaluate.py::test_module_never_imports_order_placement_machinery`,
  which parses the module's AST and fails if either is ever imported) — it
  only writes `output/discovery_eval_<date>.md/.csv`. Wiring in actual order
  placement is a deliberate, separate future step, not something to add
  casually to this file.
- **Paper trading mode** (`ACCOUNT_MODE=paper`) — a persisted simulated
  portfolio for the equity swing engine (`main.py`'s `run_paper()`), decoupled
  from the real ~$50 Robinhood balance. `execution/paper_portfolio.py`'s
  `PaperPortfolio` tracks cash/positions/realized P&L/fill log across runs
  (atomic write to `output/paper_portfolio.json`, default configurable via
  `PAPER_STARTING_BALANCE`); `execution/paper_order_gateway.py`'s
  `PaperOrderGateway` fills at `plan.entry_trigger` immediately (no
  slippage/partial fills, matching the existing dry-run "realistic sizing
  math, not market microstructure" philosophy) and structurally cannot touch
  the real account — its constructor takes no `RobinhoodMCPClient`/`client`
  param at all, enforced by an AST import-guard test
  (`tests/test_paper_order_gateway.py`, mirrors
  `test_discover_and_evaluate.py`'s pattern) that fails if either new module
  ever imports `OrderGateway`/`RobinhoodMCPClient`. Insufficient cash or an
  oversized sell returns `{"status": "paper_rejected", ...}` rather than
  raising or clamping — mirrors `OrderGateway`'s existing `dry_run` result-dict
  contract so call sites don't need new exception handling, and doesn't
  silently override `HeadAgent`'s sizing decision. See "Mode matrix" above for
  how `ACCOUNT_MODE` interacts with `TRADING_MODE`. Scope is deliberately
  limited to `main.py` — see "Known backlog" for what's deferred (options,
  `synthetic_wheel.py`'s paper equivalent, launchd scheduling, file-locking).
- **Automated exit management for the equity swing engine** — `main.py`'s
  `run_live()` previously only ever placed entry BUY orders; the
  `stop_loss`/`target_1` a `TradePlan` computes were purely informational,
  never acted on. `execution/position_state.py`'s `PositionState` now tracks
  every real entry this system places (`record_position()`, called right
  after a successful order in `run_live()`'s `[5/5]` step), and `run_live()`'s
  new `[2/5]` step (`_manage_open_positions()`) checks each tracked position
  every scheduled run: cancels a stale pending entry past
  `MAX_PENDING_ENTRY_DAYS` (5 trading days, imported from `backtest.fills`,
  not redefined), and for confirmed-held positions calls the pure
  `decide_exit()` function — bias-aware stop/`target_1`/time-stop
  (`MAX_HOLDING_DAYS`, 20 trading days) precedence that mirrors
  `backtest/fills.py`'s simulated exit rules exactly, so live behavior
  matches the numbers the ATR-stop/regime-filter/RSI-band sweeps above were
  actually validated against — `target_2` is deliberately never used live
  since the backtest never models it either. On a signal, cancels any
  resting sell order then places a real marketable limit sell (current
  price − 5%, mirroring `synthetic_wheel.py`'s existing convention) via the
  same `OrderGateway` chokepoint every other order goes through. The
  time-stop clock is anchored to `PositionState.fill_confirmed_date`
  (`confirm_fill()`, set the first run a tracked entry is observed actually
  held) rather than order-placement date — a GTC limit entry can take up to
  `MAX_PENDING_ENTRY_DAYS` to fill, and anchoring to placement date would let
  live time-stops fire earlier than the fill-anchored backtest validated.
  The exit sell always sells the actually-held quantity from Robinhood's own
  position data, not the originally-recorded entry size, so a partial fill
  doesn't cause an oversell. `cancel_equity_order` calls never raise past
  `_manage_open_positions()` (best-effort, logged on failure) so one flaky
  cancel can't take down an entire scheduled run, and `remove_position()`
  only runs once a cancel/sell is confirmed rather than unconditionally.
  `TRADING_MODE` stays `dry_run` under `ACCOUNT_MODE=real` as of this writing
  — this path is built and tested but a real entry fill (and therefore a real
  automated exit) hasn't happened yet; do not flip `TRADING_MODE` to `live`
  without a separate, explicit decision. (`ACCOUNT_MODE=paper` is a separate,
  already-active path — see below.)
- **Unified paper trading, every active strategy** — the original paper-mode
  pass (above) only covered `main.py`'s entries; two follow-ups closed the
  gaps so `ACCOUNT_MODE=paper` now exercises the *whole* system the same way
  `ACCOUNT_MODE=real` does, not just a buy-only preview:
  - `main.py`'s `run_paper()` gained its own `_manage_paper_positions()` step
    — the same bias-aware stop/`target_1`/time-stop `decide_exit()` logic as
    `run_live()`, tracked via a separate `PAPER_POSITIONS_STATE_PATH` file (not
    shared with real-mode's `positions_state.json`, so the two can never
    cross-contaminate). Simpler than the real version: paper fills are
    immediate, so `fill_confirmed_date` is set the instant a paper buy fills
    (no pending-order state to track at all), and the exit sell fills exactly
    at the current quote (no marketable-limit discount needed — there's no
    real order book to guarantee a fill against).
  - `synthetic_wheel.py` gained a full paper-mode twin,
    `run_wheel_strategy_paper()`, dispatched the same way as `main.py`
    (`get_account_mode() is AccountMode.PAPER`). It shares the **same**
    `PaperPortfolio`/`PAPER_PORTFOLIO_PATH` as `main.py`'s paper mode — one
    simulated cash pool across both strategies, exactly like the real account
    is shared — so a position either strategy opens is visible to the other as
    held. The real wheel's resting GTC call/put orders have no direct
    equivalent under `PaperOrderGateway`'s immediate-fill model;
    `execution/paper_pending_orders.py` substitutes a poll-based simulation
    (record a target price, fill it the first run the market actually reaches
    it) — the same "check each scheduled run" philosophy this whole codebase
    already uses for every other poll-based exit. Stop-loss and profit-target
    are recomputed fresh each run from `PaperPortfolio`'s `avg_cost` (mirrors
    the real wheel's use of Robinhood's `average_buy_price`), so unlike
    `main.py`'s tracked-stop model, no separate stop/target state file is
    needed for the wheel at all.
  - Along the way: `_cancel_resting_order()`'s `cancel_equity_order` calls
    (real mode only) are now gated on `TRADING_MODE` like every other
    order-affecting call, matching `synthetic_wheel.py`'s real-mode pattern —
    previously they fired for real regardless of `TRADING_MODE` (harmless in
    practice so far since nothing had ever been tracked to cancel, but a real
    gap, fixed 2026-07-09).
  - `discover_and_evaluate.py` is unaffected by any of this and stays
    advisory-only in every mode (no `OrderGateway`/`RobinhoodMCPClient`
    import at all) — it doesn't trade, so "paper trading" doesn't apply to it.
- **Code-review fix pass (2026-07-13)** on the paper-trading/exit-management
  work above, before pushing:
  - **`synthetic_wheel.py`'s `midday` slot disabled** — see "Currently
    scheduled" and "Known backlog" below for why (shared-portfolio conflict
    with `main.py`'s tracked positions).
  - **Real-mode exit tracking is no longer removed on mere order acceptance.**
    `_manage_open_positions()` previously called `remove_position()` the
    instant `place_equity_order` returned `"success"`/`"dry_run"` for an exit
    sell — but that only means the broker *accepted* a GTC limit order, not
    that it filled; an unfilled exit would have become permanently invisible
    to future stop/target/time-stop checks. Tracking is now left in place
    until a later run confirms the ticker is genuinely no longer held.
  - **Two-consecutive-miss grace period for untracking a real position.**
    `execution/position_state.py`'s new `mark_pending_removal()`/
    `clear_pending_removal()` mean a single "not held, not pending" API
    response (e.g. a transient thin/empty `get_equity_positions` result) no
    longer wipes tracking outright — it takes two separate runs both
    observing the ticker absent before `remove_position()` actually runs.
    This is also what makes the point above safe: an exit sell that fills
    is naturally recognized and untracked through this same mechanism, no
    separate "did my own sell fill" check needed.
  - **No duplicate exit orders while one is still resting** —
    `_manage_open_positions()` now checks for an already-open sell order on
    a ticker (narrowed to `side == "sell"`, unlike the existing pending-entry
    check) before placing another exit, instead of re-triggering `decide_exit`
    into a fresh sell every run.
  - **`_cancel_resting_order()` now inspects the cancel response body**
    instead of treating any non-exception result as a successful cancel —
    mirrors `execute_trade()`'s existing error/detail-text heuristic. Closes
    a race where an order fills between the run's position snapshot and the
    cancel call: Robinhood's "already filled, can't cancel" response is a
    normal (non-exception) result, and was previously indistinguishable from
    an actual successful cancel.
  - **`synthetic_wheel.py`'s paper mode no longer over-sizes new pending buy
    orders.** The new-order loop sized every eligible ticker against the same
    undiminished `portfolio.cash`, unlike the real-money version's
    `buying_power -=` running total — now mirrors that pattern with a local
    `remaining_cash`.
  - **Cleanup**: `execution/atomic_json.py` centralizes the atomic
    write-then-`os.replace` pattern that `paper_portfolio.py`/
    `position_state.py`/`paper_pending_orders.py` each hand-rolled
    identically; a shared `_build_exit_plan()` helper in `main.py` removes
    the near-duplicate dummy-`TradePlan` construction between
    `_manage_open_positions` (real) and `_manage_paper_positions` (paper).

## Known backlog (deferred, do not start without the user revisiting)

Priority order, per a "would a pro agree with these rules" review. Each of
these should be validated/tuned via `backtest/run_backtest.py --sweep` (now
that it exists) rather than guessed — sweep, pick the winner by expectancy-in-R
(win rate/drawdown as tie-breakers), update the dataclass default, keep the
toggle so it's never silently re-hardcoded:

1. **Earnings-date awareness for the equity swing engine** (options wheel
   already has an earnings blackout via `calendar_client.py`; `main.py` /
   `head_agent.py` swing scanner does not — real gap risk from holding through
   an earnings report). Note: `CalendarClient.ticker_next_earnings_date()` is
   wall-clock-bound (no `as_of` param), so this gate can't be validated inside
   the historical `backtest/` walk-forward loop — ship as a live-only feature,
   verify with mocked-`CalendarClient` unit tests (mirror
   `test_options_agent.py`'s earnings-blackout tests).
2. **Directional long options — execution.** The evaluation/plan-building side
   is done, see "Shipped" above (`discover_and_evaluate.py`,
   `DirectionalOptionsAgent`) — it's advisory only today, no order ever placed.
   What's still deliberately deferred: (a) wiring an actual `buy_to_open` order
   through `OrderGateway.place_option_order`/`RobinhoodMCPClient.execute_option_trade`
   (both already support the shape; only the wheel's `sell_to_open` is ever
   produced today) — do this only after watching `discover_and_evaluate.py`'s
   picks for a while and trusting them, per the user's explicit instruction;
   (b) the delta-target sweep this needed but couldn't get from a real
   historical backtest (see the *synthetic* backtest idea below) — the current
   `0.40` default is a guess, not validated; (c) no live Robinhood-native chain
   usage anywhere (`options_wheel.py` and the new directional agent both source
   strikes from yfinance even in principle-live mode); (d) no multi-leg/spread
   support anywhere (Robinhood's `legs` field is structurally a list but every
   call site here populates exactly one); no IV rank/percentile; no
   gamma/theta/vega; no automatic CSP/CC phase selection.
   - **The synthetic-backtest idea, still not built**: no real historical-options
     backtest is possible — yfinance only exposes today's live chain, never
     historical ones. The only honest fallback is a *synthetic* backtest:
     replay historical underlying prices (already fetched by
     `backtest/data_loader.py`) and reprice a hypothetical option day-by-day
     via Black-Scholes (extending the existing `approximate_delta` math in
     `options_data_client.py` to full option pricing), using a fixed IV
     assumption or realized volatility as an IV proxy since historical IV
     isn't available either. Directionally useful but explicitly less
     trustworthy than the equity backtest — would be the way to actually
     validate the `0.40` delta guess above instead of leaving it as one.
- **Re-enabling `synthetic_wheel.py`'s `midday` slot** (disabled 2026-07-13 —
  see "Shipped" above): needs positions tagged with which strategy opened
  them (e.g. an `owner`/`strategy` field on `PaperPosition`/`PositionState`)
  so the wheel's flat-% stop-loss/profit-target rules and `main.py`'s
  ATR-based tracked stop/target can coexist against the same shared
  portfolio without one silently overriding the other's exit. Not designed
  yet — a real design decision, not a quick fix.
- **Paper trading mode follow-ups** (core equity-swing paper mode is done and
  scheduled — see "Shipped" above): file-locking on
  `output/paper_portfolio.json`/`paper_positions_state.json`/
  `paper_wheel_orders.json` if paper mode is ever run concurrently from
  multiple processes (today: sequential launchd slots only, so not an issue
  in practice); options paper execution (wheel CSP/CC, directional calls/puts)
  — stays advisory-only.
- An actual LLM-reasoning decision layer (parked — not committed to)

Minor, non-blocking cleanup flagged by code review but deliberately deferred
(none affect correctness): `run_backtest.py`'s CSV writer duplicates
`reports/generate_watchlist.py`'s pattern instead of sharing it; `fills.py`'s
long/short branches in `_find_fill_index`/`_resolve_exit` could share one
directional comparison; `run_backtest.py`'s `--sweep` vs. plain-run branches
in `main()` are near-duplicates; `backtest/engine.py` recomputes indicators
over the full growing window every simulated day (correct, but O(n²) per
ticker — fine at current scale, would matter for very long/many-ticker runs).
`data/market_regime.py`'s `check_market_regime()` fetches SPY independently
from the per-ticker snapshot fetch that already pulls SPY for
relative-strength moments earlier in the same run (2x yfinance calls per
scan, in both `main.py` and `discover_and_evaluate.py`) — deliberately not
threaded through `MarketDataProvider`'s protocol, since that would mean
changing both `MarketDataClient`/`RobinhoodMCPClient` for a fairly small
payoff.

From the `discover_and_evaluate.py`/directional-options code review
(2026-07-07): `OptionsDataClient.get_chain()` is declared `async def` but has
no real `await` inside (yfinance calls are blocking) — `discover_and_evaluate.py`
fetches one ticker's chain at a time in a sequential loop, which is genuinely
slower than necessary (adds up over ~15-25 tickers) but matches the
pre-existing pattern already used by `strategies/options_wheel.py`, so not
unique to this diff; fixing it for real would need `asyncio.to_thread`/
`run_in_executor` around the blocking yfinance calls, not just
`asyncio.gather` (which wouldn't help on its own since nothing yields).
The 3-line "filter by type → `filter_liquidity` → `filter_earnings`" pipeline
is repeated at each of `OptionsAgent`'s two call sites and
`DirectionalOptionsAgent`'s one — a `select_candidates(...)` helper in
`agents/options_filters.py` could unify them, judged not worth touching
already-tested wheel code for a 3-line convenience. Test-only duplication:
`_contract()` fixture builders are copy-pasted near-identically across
`test_options_agent.py`, `test_options_filters.py`, and
`test_directional_options_agent.py`; `test_discover_and_evaluate.py`'s three
tests repeat the same triple-`patch()` boilerplate. Both would be cleaner as
a shared `conftest.py` fixture/factory if this test file set grows further.

Position sizing (`min(risk-based shares, concentration-cap shares)`) and the
liquidity/trend base filters are considered solid as-is — not part of this
backlog.
