# Ideas / Backlog (private — not committed, not shared with partners)

Single board for everything not yet built. Detailed, execution-ready specs for
anything below that has one live in `~/.claude/plans/*.md` (linked inline) —
this file is the index + the lighter-weight stuff that never needed a full spec.

Status tags: `idea` (not scoped) · `researching` · `planned` (has a detailed
spec) · `parked` (considered, not doing it now).

## swing-trade-signal-engine

- **`done`** Paper trading mode (persisted simulated portfolio, configurable
  starting balance, real quotes/no real account contact) — built for both
  `main.py`'s `run_paper()` (equity swing scan, incl. its own automated
  stop/target/time-stop exits) and `synthetic_wheel.py`'s
  `run_wheel_strategy_paper()` (call/put phases via a poll-based resting-order
  simulation, `execution/paper_pending_orders.py`), sharing one simulated cash
  pool exactly like the real account is shared across strategies. `.env`'s
  `ACCOUNT_MODE=paper` as of 2026-07-09, starting balance $500. **A 2026-07-13
  code review found the shared portfolio lets the wheel and swing engine
  silently override each other's exit logic on overlapping tickers, so
  `synthetic_wheel.py`'s `midday` slot is disabled until positions get an
  owner/strategy tag — only `main.py`'s paper mode is actively scheduled
  today.** See CLAUDE.md's "Known backlog" for the re-enable condition.
  `discover_and_evaluate.py` is unaffected (advisory-only in every mode,
  doesn't trade). Full spec (equity-swing-only original scope):
  `~/.claude/plans/linear-doodling-meteor.md`.
- **`done`** Automated exit management for the equity swing engine — tracks
  every real entry (`execution/position_state.py`), `main.py`'s `run_live()`
  cancels stale pending entries and sells confirmed-held positions on a
  bias-aware stop/target/time-stop signal that mirrors `backtest/fills.py`
  exactly; the same logic was also ported into `run_paper()`
  (`_manage_paper_positions()`, simpler since paper fills are immediate).
  `TRADING_MODE` stays `dry_run` under `ACCOUNT_MODE=real`; a real fill (and
  therefore a real automated exit under real money) hasn't happened yet, see
  CLAUDE.md's "Shipped" entry. Full spec:
  `~/.claude/plans/sleepy-meandering-truffle.md`.
- **`idea`** Earnings-date awareness for the swing scanner — options wheel
  already blackouts around earnings (`calendar_client.py`), `main.py`/
  `head_agent.py`'s scanner doesn't. Live-only feature (can't validate in the
  historical backtest — `CalendarClient.ticker_next_earnings_date()` has no
  `as_of` param); verify via mocked-`CalendarClient` unit tests.
- **`idea`** Directional long options — execution. Plan-building side is done
  (`discover_and_evaluate.py`, `DirectionalOptionsAgent`), advisory only today.
  Deferred pieces: wiring the real `buy_to_open` order through
  `OrderGateway.place_option_order` (do this only after watching the picks for
  a while and trusting them); the delta-target sweep (current `0.40` is an
  unvalidated guess); no live Robinhood-native chain usage; no multi-leg/spread
  support; no IV rank/greeks; no automatic CSP/CC phase selection.
- **`idea`** Synthetic options backtest — no real historical options-chain data
  exists (yfinance only exposes today's live chain), so the only honest
  fallback is replaying historical underlying prices through Black-Scholes
  (extending `options_data_client.py`'s `approximate_delta`) with a fixed-IV
  or realized-vol proxy. Would be the way to actually validate the `0.40`
  delta default above instead of leaving it a guess.
- **`parked`** LLM-reasoning decision layer / spawn an AI agent when the
  trading loop kicks off — not committed to, just a maybe-someday idea.
- Minor non-blocking cleanup (from the 2026-07-07 code review, none affect
  correctness): `run_backtest.py`'s CSV writer duplicates
  `reports/generate_watchlist.py`'s pattern; `fills.py`'s long/short branches
  in `_find_fill_index`/`_resolve_exit` could share one directional
  comparison; `run_backtest.py`'s `--sweep` vs. plain-run branches in `main()`
  are near-duplicates; `backtest/engine.py` recomputes indicators over the
  full growing window every simulated day (O(n²) per ticker, fine at current
  scale); `market_regime.py`'s `check_market_regime()` fetches SPY
  independently from the per-ticker snapshot fetch that already pulls it (2x
  yfinance calls per scan); `OptionsDataClient.get_chain()` is `async def`
  with no real `await` (blocking yfinance calls, sequential loop in
  `discover_and_evaluate.py` is slower than necessary — would need
  `asyncio.to_thread`, not just `gather`); the 3-line
  "filter by type → `filter_liquidity` → `filter_earnings`" pipeline is
  repeated at 3 call sites, could be a `select_candidates()` helper in
  `agents/options_filters.py`; `_contract()` test fixture builders are
  copy-pasted across 3 test files, could be a shared `conftest.py` factory.

## New modules

- **`researching`** Futures / perpetual-futures trading daemon. Candidate
  venues: Hyperliquid, dYdX v4, Coinbase Financial Markets, Kraken Futures
  (Binance excluded — not US-derivatives-accessible). Rough sketch:
  `~/.claude/plans/futures-perps-daemon-research.md`. Blocked on solo venue
  research (auth model, leverage caps, SDK maturity, historical data access)
  before a real spec gets written.
- **`done`** Cron-driven, agent-spawning options/equities scheduler — this is
  what `scheduler/`, `execution/order_gateway.py`, and the options wheel
  module already are. Original spec (historical reference only):
  `~/.claude/plans/inherited-percolating-pony.md`.

## Cross-repo / eventual

- **`idea`** Merge this branch's stocks/options work with the partner's
  separate stocks/options module once both exist in a mergeable state — pick
  the best parts of each rather than a straight merge.
