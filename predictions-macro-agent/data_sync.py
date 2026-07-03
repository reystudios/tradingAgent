"""
Portable data snapshot — carry the agent's LEARNED STATE between machines as a file.

`python cli.py data export` writes the learning-critical tables to a plain-text SQL file
(data/agent_data.sql by default). The snapshot is PERSONAL trading data, so data/ is
gitignored (like macro_agent.db itself) — it is never committed or pushed; move it between
machines by hand (portable drive, direct copy) into the other repo's data/ folder. There,
`python cli.py data import` replays it into the local DB with INSERT OR REPLACE,
preserving row ids — trades keep their outcome/calibration links and the calibration gate
picks up exactly where it left off.

Exported (the state the agent learns from):
  - trades / outcomes / calibration : the track record driving the calibration-aware edge
  - market_interpretations          : the cached LLM market-semantics verdicts (saves cost)
Deliberately excluded: signals + combinations_evaluated (bulky telemetry, pruned after
PRUNE_KEEP_DAYS anyway), market_prices (stale marks), agent_health, settings/run_state.

One-machine-at-a-time model: export where you last ran the agent, commit + push, pull on
the other machine, import. Running BOTH machines live and merging is NOT supported —
autoincrement ids would collide and REPLACE would silently overwrite rows.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import logger

EXPORT_TABLES = ("trades", "outcomes", "calibration", "market_interpretations")
DEFAULT_PATH = Path(__file__).parent / "data" / "agent_data.sql"


def _conn() -> sqlite3.Connection:
    """Same patience as logger._conn — the daemons may be writing while we export/import."""
    conn = sqlite3.connect(logger.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _quote(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def export_data(path: str | Path | None = None) -> dict:
    """Dump EXPORT_TABLES as INSERT OR REPLACE statements (column-named, so schema column
    order doesn't matter on import). Returns per-table row counts."""
    path = Path(path) if path else DEFAULT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = _conn()
    counts: dict[str, int] = {}
    lines = [
        "-- Kalshi Macro Edge Agent — portable learning data.",
        f"-- Exported {datetime.now(timezone.utc).isoformat(timespec='seconds')} "
        f"from {logger.DB_PATH.name}. Apply with: python cli.py data import",
        "BEGIN;",
    ]
    for table in EXPORT_TABLES:
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
        counts[table] = len(rows)
        if rows:
            cols = ", ".join(rows[0].keys())
            for r in rows:
                vals = ", ".join(_quote(v) for v in r)
                lines.append(f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({vals});")
    conn.close()
    lines.append("COMMIT;")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"path": str(path), "counts": counts}


def import_data(path: str | Path | None = None) -> dict:
    """Replay an exported snapshot into the local DB (schema is created/migrated by
    logger.init_db on import, so this works on a fresh clone). Existing rows with the same
    id are overwritten; local-only rows are kept."""
    path = Path(path) if path else DEFAULT_PATH
    if not path.exists():
        raise FileNotFoundError(f"No snapshot at {path} — run 'python cli.py data export' "
                                "on the machine that has the data, then copy the file into "
                                "this machine's data/ folder.")
    sql = path.read_text(encoding="utf-8")
    conn = _conn()
    conn.executescript(sql)
    conn.commit()
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in EXPORT_TABLES}
    conn.close()
    return {"path": str(path), "counts": counts}
