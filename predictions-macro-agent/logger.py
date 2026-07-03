"""
SQLite persistence.

Ported from the reference pipeline's logger.py (the _conn/WAL connection pattern, the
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
            entry_price REAL,              -- actual price paid for the side bought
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

        -- Dynamic settings (like the active LLM provider)
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );

        -- Market interpretations cached across restarts to prevent rate limits.
        CREATE TABLE IF NOT EXISTS market_interpretations (
            item_key TEXT NOT NULL,
            condition_id TEXT NOT NULL,
            applies INTEGER NOT NULL,
            yes_is_bullish INTEGER,
            reasoning TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (item_key, condition_id)
        );

        -- Latest known YES price per market, so open dry-run trades can be marked-to-market.
        CREATE TABLE IF NOT EXISTS market_prices (
            condition_id TEXT PRIMARY KEY,
            yes_price REAL NOT NULL,
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """
    )
    # Migrate pre-existing DBs that were created before these columns were added.
    cols = [r[1] for r in conn.execute("PRAGMA table_info(trades)").fetchall()]
    if "entry_price" not in cols:
        conn.execute("ALTER TABLE trades ADD COLUMN entry_price REAL")
    if "horizon" not in cols:                 # time-to-resolution bucket (daily/weekly/monthly)
        conn.execute("ALTER TABLE trades ADD COLUMN horizon TEXT")
    ccols = [r[1] for r in conn.execute("PRAGMA table_info(calibration)").fetchall()]
    if "tracked_item" not in ccols:           # (item, horizon) calibration buckets
        conn.execute("ALTER TABLE calibration ADD COLUMN tracked_item TEXT")
        conn.execute("ALTER TABLE calibration ADD COLUMN horizon TEXT")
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


def get_recent_combinations(limit: int = 50, fired: int | None = None,
                            offset: int = 0, sort: str = "recent") -> list[dict]:
    """Evaluations for the feed. `fired` filters to fired (1) or rejected (0) rows (only a few
    of ~1500/cycle fire, so fired rows are otherwise buried). `sort`='edge' ranks by edge (for
    the fired table, highest first); else newest first. `offset`/`limit` paginate."""
    order = "edge DESC, id DESC" if sort == "edge" else "id DESC"
    where = "WHERE fired=?" if fired in (0, 1) else ""
    params = ([fired] if fired in (0, 1) else []) + [limit, offset]
    conn = _conn()
    rows = conn.execute(
        f"SELECT * FROM combinations_evaluated {where} ORDER BY {order} LIMIT ? OFFSET ?",
        params).fetchall()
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
    entry_price: float | None = None,
    horizon: str = "",
) -> int:
    conn = _conn()
    cur = conn.execute(
        """INSERT INTO trades
           (tracked_item, market_id, market_question, combination, direction,
            num_signals, blended_confidence, market_price, entry_price, edge, side,
            amount_usd, order_id, status, reasoning, horizon)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (tracked_item, market_id, market_question, combination, direction,
         num_signals, blended_confidence, market_price, entry_price, edge, side,
         amount_usd, order_id, status, reasoning, horizon),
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


def get_unresolved_trades(limit: int = 500) -> list[dict]:
    """Open trades (dry-run/executed) that have no outcome row yet — the resolver's work
    queue. Avoids re-querying Kalshi for already-resolved trades every cycle."""
    conn = _conn()
    rows = conn.execute(
        """SELECT t.* FROM trades t
           LEFT JOIN outcomes o ON o.trade_id = t.id
           WHERE o.id IS NULL AND t.status IN ('dry_run','filled','executed')
           ORDER BY t.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def log_outcome(trade_id: int, result: str, pnl: float,
                resolved_at: str | None = None) -> int:
    """Record a resolved trade's result + PnL (idempotent per trade). Feeds the equity
    curve (get_realized_pnl_points) and the portfolio realized-PnL number."""
    conn = _conn()
    resolved_at = resolved_at or datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        """INSERT OR REPLACE INTO outcomes (trade_id, resolved_at, result, pnl)
           VALUES (?, ?, ?, ?)""",
        (trade_id, resolved_at, result, pnl),
    )
    oid = cur.lastrowid
    conn.commit()
    conn.close()
    return oid


def get_realized_pnl() -> float:
    """Sum of resolved-outcome PnL (empty/0.0 until markets resolve in calibration)."""
    conn = _conn()
    row = conn.execute(
        "SELECT COALESCE(SUM(pnl), 0) AS p FROM outcomes WHERE pnl IS NOT NULL"
    ).fetchone()
    conn.close()
    return row["p"]


def get_open_exposure() -> float:
    """Capital committed to trades that have no resolved outcome yet."""
    conn = _conn()
    row = conn.execute(
        """SELECT COALESCE(SUM(t.amount_usd), 0) AS e
           FROM trades t LEFT JOIN outcomes o ON o.trade_id = t.id
           WHERE o.id IS NULL AND t.status IN ('dry_run','filled','executed')"""
    ).fetchone()
    conn.close()
    return row["e"]


def get_exposure_by_item() -> dict[str, float]:
    """Open (unresolved) capital committed per tracked item — for the risk panel and the
    correlation guard."""
    conn = _conn()
    rows = conn.execute(
        """SELECT t.tracked_item AS item, COALESCE(SUM(t.amount_usd), 0) AS e
           FROM trades t LEFT JOIN outcomes o ON o.trade_id = t.id
           WHERE o.id IS NULL AND t.status IN ('dry_run','filled','executed')
           GROUP BY t.tracked_item"""
    ).fetchall()
    conn.close()
    return {r["item"]: r["e"] for r in rows}


def recently_traded_markets(within_seconds: int) -> set[str]:
    """Market ids traded within the cooldown window — the master skips re-entering these."""
    conn = _conn()
    rows = conn.execute(
        """SELECT DISTINCT market_id FROM trades
           WHERE created_at >= datetime('now', ?)""",
        (f"-{int(within_seconds)} seconds",),
    ).fetchall()
    conn.close()
    return {r["market_id"] for r in rows}


def count_open_positions(item_key: str) -> int:
    """Open (unresolved) dry-run/live positions currently held on one item — throttles how
    many concurrent bets the master keeps on the same item."""
    conn = _conn()
    row = conn.execute(
        """SELECT COUNT(*) AS n FROM trades t LEFT JOIN outcomes o ON o.trade_id = t.id
           WHERE o.id IS NULL AND t.tracked_item = ? AND t.status IN ('dry_run','filled','executed')""",
        (item_key,),
    ).fetchone()
    conn.close()
    return row["n"] or 0


def record_market_prices(pairs: list[tuple[str, float]]):
    """Upsert latest YES price per market (batch), for marking open trades to market."""
    if not pairs:
        return
    now = datetime.now(timezone.utc).isoformat()
    conn = _conn()
    conn.executemany(
        """INSERT INTO market_prices (condition_id, yes_price, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(condition_id) DO UPDATE SET yes_price=excluded.yes_price,
                                                   updated_at=excluded.updated_at""",
        [(cid, float(p), now) for cid, p in pairs],
    )
    conn.commit()
    conn.close()


def get_market_prices_map() -> dict[str, float]:
    conn = _conn()
    rows = conn.execute("SELECT condition_id, yes_price FROM market_prices").fetchall()
    conn.close()
    return {r["condition_id"]: r["yes_price"] for r in rows}


def prune_old(keep_days: int = 7) -> int:
    """Delete combination-evaluation and signal rows older than `keep_days` (they grow fast —
    the master logs every evaluation). Trades/outcomes/calibration/interpretations are kept.
    Returns rows pruned from combinations_evaluated."""
    conn = _conn()
    cur = conn.execute(
        "DELETE FROM combinations_evaluated WHERE evaluated_at < datetime('now', ?)",
        (f"-{int(keep_days)} days",))
    pruned = cur.rowcount or 0
    conn.execute("DELETE FROM signals WHERE created_at < datetime('now', ?)",
                 (f"-{int(keep_days)} days",))
    conn.commit()
    conn.close()
    return pruned


def get_outcomes_map() -> dict[int, dict]:
    """trade_id -> {result, pnl} for resolved trades (per-trade realized PnL)."""
    conn = _conn()
    rows = conn.execute(
        "SELECT trade_id, result, pnl FROM outcomes WHERE pnl IS NOT NULL"
    ).fetchall()
    conn.close()
    return {r["trade_id"]: {"result": r["result"], "pnl": r["pnl"]} for r in rows}


def get_realized_pnl_points() -> list[dict]:
    """Each resolved outcome as {t, pnl}, oldest first — for the equity curve."""
    conn = _conn()
    rows = conn.execute(
        """SELECT COALESCE(o.resolved_at, t.created_at) AS t, o.pnl AS pnl
           FROM outcomes o JOIN trades t ON t.id = o.trade_id
           WHERE o.pnl IS NOT NULL
           ORDER BY t ASC"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_trade_points() -> list[dict]:
    """Each trade as {t, amount_usd}, oldest first — for the cumulative-committed curve."""
    conn = _conn()
    rows = conn.execute(
        "SELECT created_at AS t, amount_usd FROM trades ORDER BY created_at ASC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_activity_points() -> list[dict]:
    """Hourly {t, fired, evaluated} from the combination feed — drives the liveness chart.
    Always populated (the master logs every evaluation), even in a fresh dry run."""
    conn = _conn()
    rows = conn.execute(
        """SELECT substr(evaluated_at, 1, 13) AS t,
                  COALESCE(SUM(fired), 0) AS fired,
                  COUNT(*) AS evaluated
           FROM combinations_evaluated
           GROUP BY t ORDER BY t ASC"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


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
    tracked_item: str | None = None,
    horizon: str | None = None,
):
    conn = _conn()
    conn.execute(
        """INSERT OR REPLACE INTO calibration
           (trade_id, combination, direction, blended_confidence, entry_price,
            exit_price, actual_direction, correct, resolved_at, tracked_item, horizon)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (trade_id, combination, direction, blended_confidence, entry_price,
         exit_price, actual_direction,
         1 if correct else (0 if correct is not None else None), resolved_at,
         tracked_item, horizon),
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


def get_calibration_by_bucket() -> dict[str, dict]:
    """Accuracy per (tracked_item, horizon) bucket -> {'item|horizon': {total, wins,
    accuracy}}. The 'where do we win' dimension: e.g. 'btc|daily' vs 'silver|monthly'.
    Rows written before the bucket columns existed (NULL item/horizon) are excluded."""
    conn = _conn()
    rows = conn.execute(
        """SELECT tracked_item || '|' || horizon AS bucket,
                  COUNT(*) AS total,
                  SUM(CASE WHEN correct=1 THEN 1 ELSE 0 END) AS wins
           FROM calibration
           WHERE correct IS NOT NULL AND tracked_item IS NOT NULL
                 AND horizon IS NOT NULL AND horizon != ''
           GROUP BY bucket""",
    ).fetchall()
    conn.close()
    out = {}
    for r in rows:
        total = r["total"] or 0
        wins = r["wins"] or 0
        out[r["bucket"]] = {
            "total": total,
            "wins": wins,
            "accuracy": round(wins / total * 100, 1) if total else 0.0,
        }
    return out


def open_market_ids() -> list[str]:
    """Market ids of open (unresolved) positions — the master derives event ladders from
    these to enforce MAX_OPEN_PER_EVENT."""
    conn = _conn()
    rows = conn.execute(
        """SELECT t.market_id FROM trades t LEFT JOIN outcomes o ON o.trade_id = t.id
           WHERE o.id IS NULL AND t.status IN ('dry_run','filled','executed')"""
    ).fetchall()
    conn.close()
    return [r["market_id"] for r in rows]


def get_performance_breakdown() -> dict:
    """Trades/wins/realized-PnL grouped by tracked item, by horizon bucket, and by the two
    combined — the UI's 'where the agent actually makes money' panel."""
    conn = _conn()

    def _group(expr: str) -> list[dict]:
        rows = conn.execute(
            f"""SELECT {expr} AS k,
                       COUNT(*) AS trades,
                       SUM(CASE WHEN o.pnl IS NOT NULL THEN 1 ELSE 0 END) AS resolved,
                       SUM(CASE WHEN o.pnl > 0 THEN 1 ELSE 0 END) AS wins,
                       ROUND(COALESCE(SUM(o.pnl), 0), 2) AS pnl,
                       ROUND(COALESCE(SUM(CASE WHEN o.id IS NULL THEN t.amount_usd END), 0), 2)
                           AS open_exposure
                FROM trades t LEFT JOIN outcomes o ON o.trade_id = t.id
                WHERE t.status IN ('dry_run','filled','executed')
                GROUP BY k ORDER BY pnl DESC""",
        ).fetchall()
        return [dict(r) for r in rows]

    out = {
        "by_item": _group("COALESCE(t.tracked_item, '?')"),
        "by_horizon": _group("COALESCE(NULLIF(t.horizon, ''), 'unknown')"),
        "by_item_horizon": _group(
            "COALESCE(t.tracked_item, '?') || ' · ' || COALESCE(NULLIF(t.horizon, ''), 'unknown')"),
    }
    conn.close()
    return out


def get_market_interpretation(item_key: str, condition_id: str) -> dict | None:
    try:
        conn = _conn()
        row = conn.execute(
            """SELECT applies, yes_is_bullish, reasoning FROM market_interpretations
               WHERE item_key=? AND condition_id=?""",
            (item_key, condition_id),
        ).fetchone()
        conn.close()
        if row:
            return {
                "applies": bool(row["applies"]),
                "yes_is_bullish": bool(row["yes_is_bullish"]) if row["yes_is_bullish"] is not None else None,
                "reasoning": row["reasoning"],
            }
        return None
    except sqlite3.OperationalError:
        return None


def save_market_interpretation(item_key: str, condition_id: str, applies: bool, yes_is_bullish: bool | None, reasoning: str):
    try:
        conn = _conn()
        yib = int(yes_is_bullish) if yes_is_bullish is not None else None
        conn.execute(
            """INSERT OR REPLACE INTO market_interpretations
               (item_key, condition_id, applies, yes_is_bullish, reasoning)
               VALUES (?, ?, ?, ?, ?)""",
            (item_key, condition_id, 1 if applies else 0, yib, reasoning),
        )
        conn.commit()
        conn.close()
    except sqlite3.OperationalError:
        pass


def get_setting(key: str, default: str = "") -> str:
    try:
        conn = _conn()
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        conn.close()
        return row["value"] if row else default
    except sqlite3.OperationalError:
        # Table might not exist yet if init_db wasn't run
        return default


def set_setting(key: str, value: str):
    conn = _conn()
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value)
    )
    conn.commit()
    conn.close()


# Initialize on import (matches the reference repo's behaviour).
init_db()
