# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

The **Polymarket Macro Edge Agent** — a standalone multi-daemon system that trades Polymarket
prediction markets on a watchlist of "tracked items" (commodities, BTC, and publicly-traded
consumer companies). It lives inside the larger `tradingAgent` repo (git root is the parent
directory) but is entirely independent of the swing-trade equities engine in sibling folders.

It is built on top of the `polymarket-pipeline` reference project; many modules are ported
from there (noted in each file's docstring — `logger.py`, `executor.py`, `shared/markets.py`,
`edge.size_position`, `calibrator.py`, and the CLI/verify flow). Everything to do with
multi-signal fusion is new.

## Commands

All commands run from `polymarket-macro-agent/` inside the venv. On Windows use PowerShell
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
python cli.py calibrate            # per-combination accuracy report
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

Five independent daemons share a single SQLite file (`macro_agent.db`, WAL mode) as the
only communication channel — no direct calls between agents, no message broker.

```
agents/{quant,sentiment,buzz,calendar}_agent.py   each a daemon: fetch → publish Signal
        │  (publish to signals table via shared/signal_bus.py)
        ▼
shared/signal_bus.py  (SQLite signals table + TTL freshness)
        ▼
master_agent.py   reads latest fresh signal per item, enumerates combinations, evaluates,
        │         dedupes, executes
        ├── edge.py       enumerate_combinations / evaluate_combination / pick_one / size_position
        ├── executor.py   dry-run by default; live CLOB order only when DRY_RUN=false
        └── logger.py     all SQLite persistence (signals, combinations, trades, calibration)

ui/server.py   FastAPI dashboard, read-only, reads the same SQLite tables
```

### The one rule that governs everything: quant is mandatory

This is the core invariant the whole design exists to enforce, and it is asserted by
`tests/test_edge_combinations.py`. Do not weaken it without understanding the consequences:

- **Every edge combination must include the quant signal.** `edge.enumerate_combinations`
  returns `[]` if quant isn't available, and never emits a single-signal combination —
  it produces `quant` + one-or-more of `{sentiment, buzz, calendar}`.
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
(`no_fresh_quant`, `quant_neutral`, `disagreement`, `below_confidence`, `priced_in`,
`below_edge`, `calendar_blackout`) — the UI's edge feed reads these. Then `edge.pick_one`
dedupes so **exactly one trade fires per market** even when several combinations qualify.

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
  Live also requires `pip install py-clob-client` (not installed by default) and Polymarket
  CLOB creds. The live CLOB path in `executor._execute_live` is implemented but untested E2E.
- **All HTTP goes through `shared/http.py`** so TLS behaviour is centralized. Cert verification
  is on by default; `MACRO_INSECURE_SSL=1` disables it for dev behind a TLS-intercepting proxy
  only — never for live trading.
- **`logger.py` initializes the DB schema on import** (`init_db()` at module bottom). Importing
  `logger` anywhere creates/migrates `macro_agent.db`. Delete that file to reset all state.
- **Market matching is word-boundary keyword-based** (`shared/markets.match_markets_to_item`),
  so "gold" won't match "Golden State". Markets are filtered to niche volume
  (`MIN_VOLUME_USD`..`MAX_VOLUME_USD`) by default.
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
