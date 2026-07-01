"""
SQLite persistence.

Ported from polymarket-pipeline/logger.py (the _conn/WAL connection pattern, the
trades/outcomes tables, get_daily_pnl, get_recent_trades) and EXTENDED with the new
tables this multi-agent design needs:
  - signals               : the shared signal bus append log (also see shared/signal_bus.py)
  - combinations_evaluated : every combination the master agent scored (fired or rejected + why)
  - trade columns          : combination_id, direction, num_signals for per-combination analysis
  - calibration            : keyed to the signal combination, not one overall score

Single DB file shared by every daemon and the UI, WAL mode so concurrent readers/writers
don't block. This is the "same SQLite tables the daemons write to" the UI reads from.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).parent / "macro_agent.db"


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db():
    conn = _conn()
    conn.executescript(
        """
        -- Shared signal bus: every sub-agent appends normalized signals here.
        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tracked_item TEXT NOT NULL,
            signal_type  TEXT NOT NULL,
            direction    TEXT NOT NULL,
            confidence   REAL NOT NULL,
            detail       TEXT,
            published_at TEXT NOT NULL,
            created_at   TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_signals_item_type
            ON signals(tracked_item, signal_type, id DESC);

        -- Daemon heartbeats for the UI health view.
        CREATE TABLE IF NOT EXISTS agent_health (
            agent TEXT PRIMARY KEY,
            last_beat TEXT,
            last_signal_at TEXT,
            status TEXT,
            detail TEXT
        );

        -- Every combination the master agent evaluated, fired or not.
        CREATE TABLE IF NOT EXISTS combinations_evaluated (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tracked_item TEXT NOT NULL,
            market_id TEXT NOT NULL,
            market_question TEXT,
            combination TEXT NOT NULL,     -- e.g. "quant+sentiment"
            direction TEXT,
            blended_confidence REAL,
            edge REAL,
            fired INTEGER NOT NULL DEFAULT 0,
            reason TEXT,                   -- rejection reason or 'fired'
            evaluated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_combos_time
            ON combinations_evaluated(evaluated_at DESC);

        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tracked_item TEXT,
            market_id TEXT NOT NULL,
            market_question TEXT NOT NULL,
            combination TEXT,              -- winning combination for this trade
            direction TEXT,
            num_signals INTEGER,
            blended_confidence REAL NOT NULL,
            market_price REAL NOT NULL,
            edge REAL NOT NULL,
            side TEXT NOT NULL,
            amount_usd REAL NOT NULL,
            order_id TEXT,
            status TEXT NOT NULL DEFAULT 'dry_run',
            reasoning TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS outcomes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id INTEGER NOT NULL REFERENCES trades(id),
            resolved_at TEXT,
            result TEXT,
            pnl REAL,
            UNIQUE(trade_id)
        );

        -- Calibration keyed to the combination so we can see, e.g., quant+sentiment
        -- outperforming quant+buzz over time.
        CREATE TABLE IF NOT EXISTS calibration (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id INTEGER REFERENCES trades(id),
            combination TEXT,
            direction TEXT,
            blended_confidence REAL,
            entry_price REAL,
            exit_price REAL,
            actual_direction TEXT,
            correct INTEGER,
            resolved_at TEXT,
            UNIQUE(trade_id)
        );
        """
    )
    conn.commit()
    conn.close()


# ------------------------------------------------------------------ signals
def log_signal(
    tracked_item: str,
    signal_type: str,
    direction: str,
    confidence: float,
    detail: str,
    published_at: str,
) -> int:
    conn = _conn()
    cur = conn.execute(
        """INSERT INTO signals
           (tracked_item, signal_type, direction, confidence, detail, published_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (tracked_item, signal_type, direction, confidence, detail, published_at),
    )
    sid = cur.lastrowid
    conn.commit()
    conn.close()
    return sid


def latest_signal(tracked_item: str, signal_type: str) -> dict | None:
    conn = _conn()
    row = conn.execute(
        """SELECT * FROM signals
           WHERE tracked_item=? AND signal_type=?
           ORDER BY id DESC LIMIT 1""",
        (tracked_item, signal_type),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def latest_signals_for_item(tracked_item: str) -> dict[str, dict]:
    """Most recent signal of each type for one item -> {signal_type: row}."""
    conn = _conn()
    rows = conn.execute(
        """SELECT s.* FROM signals s
           JOIN (SELECT signal_type, MAX(id) AS mid FROM signals
                 WHERE tracked_item=? GROUP BY signal_type) m
           ON s.id = m.mid""",
        (tracked_item,),
    ).fetchall()
    conn.close()
    return {r["signal_type"]: dict(r) for r in rows}


def get_recent_signals(limit: int = 50) -> list[dict]:
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM signals ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ health
def heartbeat(agent: str, status: str = "alive", detail: str = "",
              signal_published: bool = False):
    conn = _conn()
    now = datetime.now(timezone.utc).isoformat()
    existing = conn.execute(
        "SELECT last_signal_at FROM agent_health WHERE agent=?", (agent,)
    ).fetchone()
    last_signal_at = existing["last_signal_at"] if existing else None
    if signal_published:
        last_signal_at = now
    conn.execute(
        """INSERT INTO agent_health (agent, last_beat, last_signal_at, status, detail)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(agent) DO UPDATE SET
             last_beat=excluded.last_beat,
             last_signal_at=excluded.last_signal_at,
             status=excluded.status,
             detail=excluded.detail""",
        (agent, now, last_signal_at, status, detail),
    )
    conn.commit()
    conn.close()


def get_health() -> list[dict]:
    conn = _conn()
    rows = conn.execute("SELECT * FROM agent_health ORDER BY agent").fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ combinations
def log_combination(
    tracked_item: str,
    market_id: str,
    market_question: str,
    combination: str,
    direction: str,
    blended_confidence: float,
    edge: float,
    fired: bool,
    reason: str,
) -> int:
    conn = _conn()
    cur = conn.execute(
        """INSERT INTO combinations_evaluated
           (tracked_item, market_id, market_question, combination, direction,
            blended_confidence, edge, fired, reason)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (tracked_item, market_id, market_question, combination, direction,
         blended_confidence, edge, 1 if fired else 0, reason),
    )
    cid = cur.lastrowid
    conn.commit()
    conn.close()
    return cid


def get_recent_combinations(limit: int = 50) -> list[dict]:
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM combinations_evaluated ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ trades
def log_trade(
    tracked_item: str,
    market_id: str,
    market_question: str,
    combination: str,
    direction: str,
    num_signals: int,
    blended_confidence: float,
    market_price: float,
    edge: float,
    side: str,
    amount_usd: float,
    order_id: str | None = None,
    status: str = "dry_run",
    reasoning: str = "",
) -> int:
    conn = _conn()
    cur = conn.execute(
        """INSERT INTO trades
           (tracked_item, market_id, market_question, combination, direction,
            num_signals, blended_confidence, market_price, edge, side, amount_usd,
            order_id, status, reasoning)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (tracked_item, market_id, market_question, combination, direction,
         num_signals, blended_confidence, market_price, edge, side, amount_usd,
         order_id, status, reasoning),
    )
    tid = cur.lastrowid
    conn.commit()
    conn.close()
    return tid


def get_recent_trades(limit: int = 50) -> list[dict]:
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM trades ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_daily_pnl() -> float:
    """Negative = capital committed today (dry-run counts as committed exposure)."""
    conn = _conn()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    row = conn.execute(
        """SELECT COALESCE(SUM(
               CASE WHEN status IN ('filled','executed','dry_run')
                    THEN -amount_usd ELSE 0 END), 0) AS spent
           FROM trades WHERE created_at LIKE ?""",
        (f"{today}%",),
    ).fetchone()
    conn.close()
    return row["spent"]


def get_trade_stats() -> dict:
    conn = _conn()
    total = conn.execute("SELECT COUNT(*) AS c FROM trades").fetchone()["c"]
    by_status = conn.execute(
        "SELECT status, COUNT(*) AS c FROM trades GROUP BY status"
    ).fetchall()
    conn.close()
    return {
        "total_trades": total,
        "by_status": {r["status"]: r["c"] for r in by_status},
    }


# ------------------------------------------------------------------ calibration
def log_calibration(
    trade_id: int,
    combination: str,
    direction: str,
    blended_confidence: float,
    entry_price: float,
    exit_price: float | None = None,
    actual_direction: str | None = None,
    correct: bool | None = None,
    resolved_at: str | None = None,
):
    conn = _conn()
    conn.execute(
        """INSERT OR REPLACE INTO calibration
           (trade_id, combination, direction, blended_confidence, entry_price,
            exit_price, actual_direction, correct, resolved_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (trade_id, combination, direction, blended_confidence, entry_price,
         exit_price, actual_direction,
         1 if correct else (0 if correct is not None else None), resolved_at),
    )
    conn.commit()
    conn.close()


def get_calibration_by_combination() -> dict[str, dict]:
    """Accuracy per signal combination -> {combination: {total, wins, accuracy}}."""
    conn = _conn()
    rows = conn.execute(
        """SELECT combination,
                  COUNT(*) AS total,
                  SUM(CASE WHEN correct=1 THEN 1 ELSE 0 END) AS wins
           FROM calibration
           WHERE correct IS NOT NULL
           GROUP BY combination""",
    ).fetchall()
    conn.close()
    out = {}
    for r in rows:
        total = r["total"] or 0
        wins = r["wins"] or 0
        out[r["combination"]] = {
            "total": total,
            "wins": wins,
            "accuracy": round(wins / total * 100, 1) if total else 0.0,
        }
    return out


# Initialize on import (matches the reference repo's behaviour).
init_db()
