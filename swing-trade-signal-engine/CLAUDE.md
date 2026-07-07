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
launchd 4x/day (market_open 9:30, mid_morning 9:45, midday 12:00 via
synthetic_wheel, power_hour 15:00). **Careful, this is not "live trading" in
the order-placing sense**: the scheduled jobs pass `--live` to `main.py`
(real quotes/buying power from Robinhood), but `TRADING_MODE` (`.env`,
currently `dry_run`) is the only thing that gates whether an order is
actually placed — check `.env`'s `TRADING_MODE` directly, don't infer it
from `--live` being present in `slots.yaml`.

## Safety rules — do not skip these

- **System-wide dry-run default.** `TRADING_MODE` env var defaults to `dry_run`;
  every order placement routes through `execution/order_gateway.py`'s
  `OrderGateway`, the single chokepoint. Never bypass it with a direct
  `client.execute_trade(...)` call.
- **Never call `RobinhoodMCPClient.connect()` (or anything that triggers it,
  including running a live script) without warning the user first** — it opens
  a real OAuth browser tab against the real account. This has happened
  accidentally before; always ask first, even for "just testing startup."
- **Kill switch**: `output/KILL_SWITCH` (path in `config.KILL_SWITCH_PATH`) —
  if present, `scheduler/dispatch.py` skips every spawn before evaluating
  anything else. `touch` to halt, delete to resume.
- **Cash account, no shorting**: `.env` sets `ALLOW_SHORT_SELLING=false`. The
  `ScreenerConfig.allow_short` dataclass default is `True` — don't assume the
  default is safe, it's the `.env` override that makes it safe for this account.
- **Multi-partner repo.** Several people iterate on this independently. Never
  merge branches to `main` unless explicitly asked. Additive changes preferred
  over invasive rewrites of scripts partners rely on.
- **Never commit without explicit approval**, even after a big batch of fixes —
  the user reviews changes and says "commit" when ready.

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
  main.py                    equity swing-scan entrypoint (dry-run default, --live flag)
  synthetic_wheel.py         equity wheel-style strategy — ACTIVELY SCHEDULED (midday)
  etf_scalper.py             leveraged TQQQ/SOXL scalper — not scheduled (disabled, high-risk)
  morning_scalp_daemon.py    long-running daemon variant of etf_scalper — not scheduled
```

Currently scheduled (see `scheduler/slots.yaml`): equity swing scan (`main.py`),
`synthetic_wheel.py`, and `discover_and_evaluate.py` (once daily, `market_close`
— advisory only, writes a report, never places an order). Options wheel, ETF
scalper, the scalp daemon, and `backtest/` exist but are deliberately not wired
into any slot — `backtest/` is an on-demand CLI tool by design (historical, not
a live trigger), the others are disabled on small-account risk grounds.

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
python3 -m pytest tests/ -q          # 105 tests, should all pass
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
- Paper trading loop to tune the algorithm before scaling position sizes
- An actual LLM-reasoning decision layer (parked — not committed to)

Minor, non-blocking cleanup flagged by code review but deliberately deferred
(none affect correctness): `run_backtest.py`'s CSV writer duplicates
`reports/generate_watchlist.py`'s pattern instead of sharing it; `fills.py`'s
long/short branches in `_find_fill_index`/`_resolve_exit` could share one
directional comparison; `run_backtest.py`'s `--sweep` vs. plain-run branches
in `main()` are near-duplicates; `backtest/engine.py` recomputes indicators
over the full growing window every simulated day (correct, but O(n²) per
ticker — fine at current scale, would matter for very long/many-ticker runs).
`main.py`'s `_check_market_regime()` fetches SPY independently from the
per-ticker snapshot fetch that already pulls SPY for relative-strength
moments earlier in the same run (2x yfinance calls per scan) — deliberately
not threaded through `MarketDataProvider`'s protocol, since that would mean
changing both `MarketDataClient`/`RobinhoodMCPClient` for a fairly small
payoff.

Position sizing (`min(risk-based shares, concentration-cap shares)`) and the
liquidity/trend base filters are considered solid as-is — not part of this
backlog.
