---
name: signal-fusion-expert
description: Multi-signal edge fusion, the quant-mandatory invariant, combination evaluation, dedup, sizing, and calibration for the Kalshi Macro Edge Agent. Use when touching edge.py, master_agent.py, shared/signal_bus.py, shared/models.py, calibrator.py, or anything about how signals become trades.
---

# Signal fusion & the edge engine

This is the heart of the system: turning per-agent `Signal`s into at most one trade per
market, deterministically and testably.

## The one invariant: quant is mandatory
- `edge.enumerate_combinations(available)` returns `[]` if `quant` not present, and never a
  single-signal combo — always `quant` + one-or-more of `{sentiment, buzz, calendar}`.
- `master_agent.run_cycle` skips any item with no fresh directional quant
  (`quant is None or quant.direction == "neutral"`).
- Never weaken this. It is asserted by `tests/test_edge_combinations.py`
  (`test_enumerate_always_includes_quant_and_min_two`, `test_no_combination_of_only_non_quant_signals`).

## Keep the decision math deterministic
`edge.evaluate_combination`, `edge.pick_one`, `edge.size_position` are pure functions with
NO I/O and NO LLM calls. The whole test suite is pure-logic and offline (constructs
`Signal`/`Market` directly, monkeypatches the bus/executor). Do not put network or AI in
this path — it must stay testable and fast (`master_agent` runs it every `MASTER_INTERVAL`).
AI belongs in *enrichment* (see `kalshi-expert` / `agents/market_interpreter.py`) or an
*advisory veto* before `executor.execute_edge`, never in the arithmetic.

## Evaluation flow (per master cycle)
`run_cycle` → per item: `signal_bus.read_fresh` (drops signals past per-type TTL) → quant
gate → `enumerate_combinations` → for each market × combo: `evaluate_combination` (which
checks, in order: quant present/directional → `market.applies` → directional agreement →
weighted `blended_confidence` vs `COMBINATION_CONFIDENCE_FLOOR` → correct side via
`market.yes_is_bullish` → `priced_in` guard → `calendar_blackout` → edge vs
`EDGE_THRESHOLD`) → **every combo is logged with a reason** → `pick_one` dedups to exactly
one trade per market.

## Reason strings (log every combo, fired or not)
`fired, no_fresh_quant, quant_neutral, disagreement, below_confidence, priced_in,
below_edge, calendar_blackout, not_price_market`. The UI edge feed reads these. When you add
a rejection path, add a reason — don't drop a market silently.

## Config knobs (`config.py`)
`SIGNAL_WEIGHTS` (quant 1.0 > sentiment 0.7 > calendar 0.6 > buzz 0.3 — buzz smallest by
design so it can't dominate), `COMBINATION_CONFIDENCE_FLOOR`, `EDGE_THRESHOLD`,
`SIGNAL_TTL_SECONDS`, `CALENDAR_BLACKOUT_*`. `dedup_rank_key` prefers more signals, then
higher confidence, then combos that exclude buzz.

## Adding a signal type
Add to `SIGNAL_TYPES` (shared/models.py), `SIGNAL_WEIGHTS` + `SIGNAL_TTL_SECONDS` +
interval (config.py), `OPTIONAL_SIGNALS` (edge.py), and register the agent in cli.py. No
master-loop change needed. See CLAUDE.md / AGENTS.md "Adding a new sub-agent".

## Always
Run `python -m pytest tests/test_edge_combinations.py -q` after any change here. If a change
would let a single non-quant signal trade, or a market with no fresh quant fire, it is wrong.
