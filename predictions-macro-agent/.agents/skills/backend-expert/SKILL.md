---
name: backend-expert
description: FastAPI UI backend, SQLite persistence (logger.py, WAL), the daemon/async model, config, and executor for the Kalshi Macro Edge Agent. Use when touching ui/server.py, logger.py, shared/daemon.py, shared/signal_bus.py, executor.py, config.py, or cli.py.
---

# Backend: storage, daemons, API

## Architecture in one line
Five independent daemons (`agents/{quant,sentiment,buzz,calendar}_agent.py` + `master_agent`)
share ONE SQLite file (`macro_agent.db`, WAL mode) as their only channel — no direct calls,
no broker. `ui/server.py` is a read-only FastAPI layer over the SAME tables.

## SQLite / logger.py rules
- **All** SQLite lives in `logger.py`. Every function opens its own `_conn()` (WAL,
  `busy_timeout`), does its work, commits, closes. Follow that pattern exactly — short-lived
  connections, no shared connection object (five processes write concurrently).
- `logger.py` calls `init_db()` at import — importing it creates/migrates the schema. Delete
  `macro_agent.db` to reset all state.
- Tables: `signals`, `agent_health`, `combinations_evaluated`, `trades`, `outcomes`,
  `calibration`, `settings`. Add columns/tables in `init_db()` with `CREATE TABLE IF NOT EXISTS` /
  `CREATE INDEX IF NOT EXISTS` so it stays idempotent.
- Timestamps are UTC. DB defaults use `datetime('now')` → `"YYYY-MM-DD HH:MM:SS"`; some
  caller-set fields (outcomes.resolved_at) may be ISO. Normalize before comparing.

## FastAPI (ui/server.py)
- Read-only for dashboard, plus setting endpoints (like toggling LLM provider). Every endpoint just calls a `logger.*` reader/writer and returns JSON — no business logic, no writes. Keep new SQL in `logger.py`, assembly/shaping in `server.py`.
- Serves `ui/static/index.html` at `/` via `FileResponse`; static mounted at `/static`. The
  UI is a single polling SPA — no build step.
- Money/series endpoints: `/api/portfolio`, `/api/series?window=1D|1W|1M|ALL`. Bankroll basis
  is `config.DAILY_LOSS_LIMIT_USD * 10` (must match `edge.size_position`). Realized PnL comes
  from `outcomes` (often empty in dry-run — keep charts honest, don't fabricate).

## Daemons / async (shared/daemon.py)
- Each agent exposes `read_<name>(item) -> Signal | None` and `async run(items, interval)`
  delegating to `shared.daemon.run_periodic` (poll → publish → backoff).
- Blocking work (HTTP, SQLite, LLM) runs in `loop.run_in_executor` — never block the event
  loop. `master_agent.run` offloads `run_cycle` the same way.
- Heartbeat via `logger.heartbeat(agent, status, detail, signal_published=)` so the health
  strip stays live.

## Config (config.py)
Env-driven via `.env` + python-dotenv. Nothing hardcoded/committed; `.env` and
`macro_agent.db` are gitignored. Every API key optional — degrade gracefully (see CLAUDE.md / AGENTS.md
key table). Add new tunables as `os.getenv(...)` with sane defaults.

## Executor safety (executor.py)
A live order requires `config.DRY_RUN is False` AND `--live` (cli sets DRY_RUN=False only
under `--live`) AND `cryptography` installed (Kalshi RSA request signing). Default path is dry-run → `logger.log_trade`.
Don't loosen the double gate.

## HTTP
All outbound HTTP goes through `shared/http.py` (centralized TLS). `MACRO_INSECURE_SSL=1`
is dev-only, never for live.

## Verify
`python -m pytest tests/ -q` (offline). For the API, `python cli.py ui` then hit the
endpoints; they must work against an empty DB (fresh install).
