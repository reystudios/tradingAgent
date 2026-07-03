# swing-trade-signal-engine — operational context

Read this before exploring the codebase — it exists so a new session doesn't have
to re-derive architecture and safety rules from scratch. See README.md (repo root)
for the original product vision/screening-criteria spec; this file is the
operational/safety/architecture map on top of that.

## What this is, right now

An automated equity (and nascent options) trading system for a real Robinhood
"Agentic" cash account (~$50, account #854181765 — no margin, no short-selling).
It runs unattended via launchd 4x/day (market_open 9:30, mid_morning 9:45,
midday 12:00 via synthetic_wheel, power_hour 15:00) in **live** mode today.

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
  data/robinhood_mcp_client.py   MCP client — snapshots, buying power, execute_trade/execute_option_trade
  data/market_data_client.py     dry-run (no-broker) equity data via yfinance
  data/options_data_client.py    dry-run options chain data via yfinance (no greeks -> Black-Scholes approx)
  data/calendar_client.py    earnings (Finnhub, yfinance fallback) + macro events (FRED)
  data/ticker_discovery.py   fresh, non-persisted daily candidate tickers, additive to curated lists
  execution/order_gateway.py     THE dry-run/live chokepoint — TradingMode, OrderGateway
  scheduler/dispatch.py      entrypoint launchd calls: kill-switch + market-calendar checks, then spawns
  scheduler/process_runner.py    subprocess spawn/collect, per-strategy timeout, singleton PID locks
  scheduler/registry.py      slots.yaml loader — which strategies run for which trigger slot
  scheduler/slots.yaml       the actual schedule registry (human-edited, supports comments)
  strategies/options_wheel.py    options wheel CLI entrypoint (not currently scheduled)
  main.py                    equity swing-scan entrypoint (dry-run default, --live flag)
  synthetic_wheel.py         equity wheel-style strategy — ACTIVELY SCHEDULED (midday)
  etf_scalper.py             leveraged TQQQ/SOXL scalper — not scheduled (disabled, high-risk)
  morning_scalp_daemon.py    long-running daemon variant of etf_scalper — not scheduled
```

Currently scheduled (see `scheduler/slots.yaml`): equity swing scan (`main.py`)
and `synthetic_wheel.py`. Options wheel, ETF scalper, and the scalp daemon exist
but are deliberately not wired into any slot yet (small-account risk profile).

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

## Testing

```
cd swing-trade-signal-engine
python3 -m pytest tests/ -q          # 49 tests, should all pass
```

Tests live in `tests/`, fixtures in `tests/fixtures/`. `test_dispatch_preconditions.py`
monkeypatches `process_runner.ORCHESTRATOR_LOG_PATH` per-test — don't assert
against the real `output/orchestrator.log` in new tests.

## Type checking

Pyrefly (not Pylance) — config at `pyrefly.toml` (`search-path`/`python-interpreter-path`
keys, its own schema distinct from VS Code's Python extension settings).

## Known backlog (deferred, do not start without the user revisiting)

- ATR-based/volatility-scaled stops (currently fixed-percentage)
- Backtesting infrastructure
- Real market-regime filter
- Earnings-date awareness for the equity swing engine (options wheel already has it)
- Paper trading loop to tune the algorithm before scaling position sizes
- An actual LLM-reasoning decision layer (parked — not committed to)
