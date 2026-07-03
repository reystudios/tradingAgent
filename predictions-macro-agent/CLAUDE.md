# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

The **Kalshi Macro Edge Agent** — a standalone multi-daemon system that trades Kalshi
prediction markets on a watchlist of "tracked items" (commodities, BTC, and publicly-traded
consumer companies). It lives inside the larger `tradingAgent` repo (git root is the parent
directory) but is entirely independent of the swing-trade equities engine in sibling folders.

It is built on top of an internal reference pipeline project; many modules are ported
from there (noted in each file's docstring — `logger.py`, `executor.py`, `shared/markets.py`,
`edge.size_position`, `calibrator.py`, and the CLI/verify flow). Everything to do with
multi-signal fusion and Kalshi integration is new.

## Commands

All commands run from `predictions-macro-agent/` inside the venv. On Windows use PowerShell
with `.venv\Scripts\activate`; the `setup.sh` script targets Git Bash.

```bash
bash setup.sh                      # venv + deps + .env + verify (one-time)
python cli.py verify               # check Python/deps/keys/connectivity
python cli.py probe                # one live reading from each of the 4 sub-agents
python cli.py probe --items btc,nike
python cli.py start                # launch all 4 sub-agents + master (DRY-RUN default)
python cli.py start --only quant   # run ONE daemon standalone for debugging
python cli.py --only sentiment     # shorthand for `start --only sentiment`
python cli.py watch                # foreground master loop, prints fusion decisions
python cli.py ui                   # dashboard at http://127.0.0.1:8787 (polls every 3s)
python cli.py backtest --limit 40  # replay resolved markets, accuracy per combination
python cli.py calibrate            # per-combination + per-(item,horizon) accuracy report
python cli.py data export          # write data/agent_data.sql (learning snapshot, committable)
python cli.py data import          # replay a pulled snapshot into the local macro_agent.db
python cli.py start --live         # LIVE trading — needs DRY_RUN=false in .env AND --live
```

### Tests

```bash
python -m pytest tests/ -q                              # full suite, no network needed
python -m pytest tests/test_edge_combinations.py -q     # single file
python -m pytest tests/test_edge_combinations.py::test_quant_plus_agreeing_fires -q
```

Tests are pure-logic and offline: they construct `Signal`/`Market` objects directly and
`monkeypatch` the market fetch, signal bus, and executor. No API keys or network required.

## Architecture

Independent daemons share a single SQLite file (`macro_agent.db`, WAL mode) as the
only communication channel — no direct calls between agents, no message broker. Five
signal daemons (quant, sentiment, buzz, calendar, history) publish; the master fuses; the
resolver turns settled markets into realized PnL.

```
agents/{quant,sentiment,buzz,calendar,history}_agent.py   each a daemon: fetch → publish Signal
        │  (publish to signals table via shared/signal_bus.py)
        ▼
shared/signal_bus.py  (SQLite signals table + TTL freshness)
        ▼
master_agent.py   reads latest fresh signal per item, enumerates combinations, evaluates,
        │         dedupes, executes
        ├── edge.py       enumerate_combinations / evaluate_combination / pick_one / size_position
        ├── executor.py   dry-run by default; live Kalshi order only when DRY_RUN=false
        └── logger.py     all SQLite persistence (signals, combinations, trades, calibration)

ui/server.py   FastAPI dashboard, read-only, reads the same SQLite tables
```

### The one rule that governs everything: quant is mandatory

This is the core invariant the whole design exists to enforce, and it is asserted by
`tests/test_edge_combinations.py`. Do not weaken it without understanding the consequences:

- **Every edge combination must include the quant signal.** `edge.enumerate_combinations`
  returns `[]` if quant isn't available, and never emits a single-signal combination —
  it produces `quant` + one-or-more of `{sentiment, buzz, calendar, history}`.
- If an item has no **fresh, directional** quant signal, the master agent skips it entirely
  that cycle regardless of how strong sentiment/buzz/calendar are (`master_agent.run_cycle`,
  the `quant is None or quant.direction == "neutral"` gate).
- Combinations excluding quant (e.g. `sentiment+buzz`) are never generated.
- Buzz is the lowest-weighted signal (`config.SIGNAL_WEIGHTS`) so it can never dominate a
  combination on its own; `dedup_rank_key` also prefers combinations that exclude buzz.

### Fusion flow (per master cycle)

`master_agent.run_cycle` → for each item: `signal_bus.read_fresh` (drops signals past their
per-type TTL) → quant gate → `edge.enumerate_combinations` → `edge.evaluate_combination`
(directional agreement → weighted `blended_confidence` vs `COMBINATION_CONFIDENCE_FLOOR` →
edge vs market price vs `EDGE_THRESHOLD`, plus `priced_in` and `calendar_blackout` guards).
**Every combination is logged whether it fires or is rejected**, with a reason string
(`no_fresh_quant`, `quant_neutral`, `disagreement`, `no_support`, `below_confidence`,
`low_calibration`, `weak_item_horizon`, `priced_in`, `too_cheap`, `below_edge`,
`calendar_blackout`, `not_price_market`) — the UI's edge feed reads these.
`not_price_market` comes from `agents.market_interpreter` (the AI market-semantics layer):
markets whose resolution doesn't track the item's price are rejected-and-logged, not
dropped, so a wrong interpretation stays visible in the feed. Then `edge.pick_one`
dedupes so **exactly one trade fires per market** even when several combinations qualify,
and the master additionally keeps **one strike per event ladder** (`edge.event_key`) and
skips ladders already holding an open position (`MAX_OPEN_PER_EVENT`) — every strike of
e.g. the KXSILVERMON July ladder settles off the same close, so stacking them is one
correlated bet.

### Horizon-aware learning (where we win, not just with what)

Calibration is tracked on two axes: per signal combination (as always) AND per
`(tracked_item, horizon)` bucket, where `edge.horizon_bucket` classes a market by
time-to-resolution (daily ≤2d / weekly ≤10d / monthly). Both feed `edge.evaluate_combination`:
a bucket with ≥`HORIZON_MIN_SAMPLES` resolved outcomes below `HORIZON_ACCURACY_FLOOR`
accuracy is vetoed (`weak_item_horizon`), a winning one boosts confidence. Independently,
`HORIZON_SIZE_FACTORS` discounts stake and selection priority for longer-dated markets
(a monthly locks capital and delays calibration feedback for weeks; a daily recycles both
within hours). Trades store their `horizon`; the resolver and position manager write
`tracked_item`+`horizon` into calibration rows. The UI's Performance panel and
`/api/performance` show the breakdown.

### Signal model

`shared/models.py::Signal` is the single normalized unit every sub-agent publishes:
`tracked_item, signal_type, direction (bullish/bearish/neutral), confidence (0-1), detail,
published_at`. `__post_init__` clamps confidence and coerces unknown directions to neutral.
`TrackedItem` describes a watchlist entry plus per-agent data-sourcing hints; every item
**must** have a `quant_symbol` because quant is required.

### Adding a new sub-agent

Each agent module exposes `read_<name>(item) -> Signal | None` (None on fetch failure) and an
`async run(items, interval)` that delegates to `shared.daemon.run_periodic` (the shared
poll-publish-with-backoff loop). To add a signal type: add it to `SIGNAL_TYPES` in
`shared/models.py`, `SIGNAL_WEIGHTS` / `SIGNAL_TTL_SECONDS` in `config.py`, `OPTIONAL_SIGNALS`
in `edge.py` (if optional), and register the module in `cli.py`'s `AGENTS`/`registry`. No
change to the master loop is needed.

## Key conventions & gotchas

- **Config is env-driven.** All keys and risk parameters come from `.env` via `config.py`
  (loaded with `python-dotenv`). Nothing is hardcoded or committed. `.env` and
  `macro_agent.db` are gitignored.
- **Runs keyless in dry-run.** Every API key is optional; agents degrade gracefully. Without
  `ANTHROPIC_API_KEY` sentiment stays neutral (no `quant+sentiment` edges); without
  `FMP_API_KEY` calendar is unavailable (no `*+calendar` combos). `verify` reports which
  are inactive. See `SETUP.md` §3 for the full key/priority table.
- **Live-trading safety is double-gated.** A real order is placed only when `config.DRY_RUN`
  is False *and* `--live` was passed (`cli.py` sets `DRY_RUN=False` only under `--live`).
  Live also requires cryptography for request signing. The live Kalshi path in `executor._execute_live` is implemented.
- **All HTTP goes through `shared/http.py`** so TLS behaviour is centralized. Cert verification
  is on by default; `MACRO_INSECURE_SSL=1` disables it for dev behind a TLS-intercepting proxy
  only — never for live trading.
- **`logger.py` initializes the DB schema on import** (`init_db()` at module bottom). Importing
  `logger` anywhere creates/migrates `macro_agent.db`. Delete that file to reset all state.
- **Market discovery is series-targeted, not a global scan.** Each `TrackedItem` lists
  `kalshi_series` (e.g. gold → `["KXGOLDW","KXGOLDD"]`); `shared/markets.get_markets_for_watchlist`
  fetches `/markets?series_ticker=<s>` per series. This is mandatory because Kalshi's global
  market list is dominated by tens of thousands of sports markets — an untargeted scan never
  surfaces macro/price markets. Per item, markets are capped to the `MAX_MARKETS_PER_ITEM`
  nearest 50/50 (bounds LLM-interpreter cost). The `MIN/MAX_VOLUME_USD` niche filter is now
  **off by default** (`niche_only=False`) — Kalshi price markets often report 0 recorded
  volume yet are tradable, so a volume floor drops everything.
- **Learning data travels between machines via `python cli.py data export`/`import`**
  (`data_sync.py`): a plain-text snapshot (`data/agent_data.sql`) of trades, outcomes,
  calibration, and cached market interpretations. `data/` is **gitignored — personal
  trading data is never committed/pushed**; the operator moves the file by portable drive.
  One machine at a time — parallel runs + merge are unsupported (autoincrement ids
  collide). See SETUP.md §10.
- **Calibration and backtest are keyed per combination**, not overall — this is deliberate:
  live trading is gated on a combination showing ≥20 resolved trades AND ≥60% accuracy
  (`calibrator.get_report`). Buzz and calendar combinations cannot be backtested and must
  prove themselves in live dry-run.
- **Sync work in async daemons** is offloaded via `loop.run_in_executor` (see
  `shared/daemon.py` and `master_agent.run`) since the read functions are blocking HTTP.

## Design intent

`README.md` is the authoritative design doc (the "why"); `SETUP.md` is the operator guide
(install, keys, going-live checklist, troubleshooting). When behaviour and the README seem to
conflict, the README's stated rules — especially the quant-mandatory rule and "never trade on
a single signal" — are the intent to preserve.
