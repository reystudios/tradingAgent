import os
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

# Determine state directory (global Claude skill directory, fallback to local workspace)
STATE_DIR = os.path.join(os.path.expanduser("~"), ".claude", "skills", "options-morning-agent", "state")
if not os.path.exists(STATE_DIR):
    # Go up three directories from src/accounting/database.py to workspace root, then state/
    STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "state")
os.makedirs(STATE_DIR, exist_ok=True)

DB_PATH = os.path.join(STATE_DIR, "trading_platform.db")

def get_connection():
    """Create a sqlite connection with foreign keys, WAL mode, and a busy timeout."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.row_factory = sqlite3.Row
    return conn

@contextmanager
def db_transaction():
    """Context manager for running database operations in a transaction."""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def init_db():
    """Initialize database tables if they do not exist."""
    with db_transaction() as conn:
        # 1. Feature snapshots table
        conn.execute("""
        CREATE TABLE IF NOT EXISTS feature_snapshots (
            snapshot_id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            feature_schema_version TEXT NOT NULL,
            rsi REAL,
            vwap_distance REAL,
            gap REAL,
            atr REAL,
            relative_volume REAL,
            spread REAL,
            market_regime TEXT,
            regime_confidence REAL,
            news_score REAL
        );
        """)
        
        # 2. Proposals table
        conn.execute("""
        CREATE TABLE IF NOT EXISTS trade_proposals (
            proposal_id TEXT PRIMARY KEY,
            strategy TEXT NOT NULL,
            strategy_version TEXT NOT NULL,
            symbol TEXT,
            price REAL,
            qty INTEGER,
            feature_snapshot_id TEXT NOT NULL,
            signal_generated_at TEXT NOT NULL,
            proposal_created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            status TEXT NOT NULL,
            governor_decision_id TEXT,
            payload TEXT,
            FOREIGN KEY(feature_snapshot_id) REFERENCES feature_snapshots(snapshot_id),
            UNIQUE(strategy, symbol, feature_snapshot_id)
        );
        """)
        
        # Add new columns safely if table already existed
        for col, col_type in [("symbol", "TEXT"), ("price", "REAL"), ("qty", "INTEGER"), ("payload", "TEXT")]:
            try:
                conn.execute(f"ALTER TABLE trade_proposals ADD COLUMN {col} {col_type};")
            except sqlite3.OperationalError:
                pass
        
        # 3. Executions table (UNIQUE on broker_execution_id and mode is critical for separation)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS executions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            broker_execution_id TEXT NOT NULL,
            broker_order_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            quantity REAL NOT NULL,
            fill_price REAL NOT NULL,
            executed_at TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'DRY_RUN',
            UNIQUE(broker_execution_id, mode)
        );
        """)

        # Migrate executions tables created before the `mode` column existed.
        # SQLite can't add a composite UNIQUE(broker_execution_id, mode) constraint
        # via ALTER TABLE, so detect the old schema and recreate — this table has
        # been empty in every environment seen so far, so this is a no-op
        # data-loss-wise, but the INSERT...SELECT below preserves any rows anyway.
        existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(executions)").fetchall()}
        if "mode" not in existing_cols:
            conn.execute("ALTER TABLE executions RENAME TO executions_pre_mode_migration;")
            conn.execute("""
            CREATE TABLE executions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                broker_execution_id TEXT NOT NULL,
                broker_order_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                fill_price REAL NOT NULL,
                executed_at TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'DRY_RUN',
                UNIQUE(broker_execution_id, mode)
            );
            """)
            conn.execute("""
            INSERT INTO executions (broker_execution_id, broker_order_id, symbol, side, quantity, fill_price, executed_at, mode)
            SELECT broker_execution_id, broker_order_id, symbol, side, quantity, fill_price, executed_at, 'DRY_RUN'
            FROM executions_pre_mode_migration;
            """)
            conn.execute("DROP TABLE executions_pre_mode_migration;")


        # 4. Events table (immutable event log)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            payload TEXT NOT NULL,
            mode TEXT NOT NULL
        );
        """)

        # Migrate events tables created before the `mode` column existed — same
        # bug as the executions table above, and the one that actually crashed
        # today: insert_execution() writes executions + an events row in one
        # transaction, this table's missing `mode` column raised mid-transaction,
        # and the whole transaction (including the valid executions insert)
        # rolled back — silently discarding two real position-close fills.
        existing_event_cols = {row[1] for row in conn.execute("PRAGMA table_info(events)").fetchall()}
        if "mode" not in existing_event_cols:
            conn.execute("ALTER TABLE events RENAME TO events_pre_mode_migration;")
            conn.execute("""
            CREATE TABLE events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                payload TEXT NOT NULL,
                mode TEXT NOT NULL
            );
            """)
            conn.execute("""
            INSERT INTO events (event_type, entity_id, timestamp, payload, mode)
            SELECT event_type, entity_id, timestamp, payload, 'DRY_RUN'
            FROM events_pre_mode_migration;
            """)
            conn.execute("DROP TABLE events_pre_mode_migration;")


        # 5. Positions table (partitioned by symbol and mode)
        conn.execute("DROP TABLE IF EXISTS positions;")
        conn.execute("""
        CREATE TABLE IF NOT EXISTS positions (
            symbol TEXT NOT NULL,
            mode TEXT NOT NULL,
            quantity REAL NOT NULL,
            average_buy_price REAL NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(symbol, mode)
        );
        """)

# Initialize the database immediately
init_db()

def insert_feature_snapshot(snapshot: dict):
    with db_transaction() as conn:
        conn.execute("""
        INSERT INTO feature_snapshots (
            snapshot_id, symbol, timestamp, feature_schema_version,
            rsi, vwap_distance, gap, atr, relative_volume, spread,
            market_regime, regime_confidence, news_score
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            snapshot["snapshot_id"], snapshot["symbol"], snapshot["timestamp"],
            snapshot["feature_schema_version"], snapshot.get("rsi"), snapshot.get("vwap_distance"),
            snapshot.get("gap"), snapshot.get("atr"), snapshot.get("relative_volume"),
            snapshot.get("spread"), snapshot.get("market_regime"), snapshot.get("regime_confidence"),
            snapshot.get("news_score")
        ))

def insert_trade_proposal(proposal: dict):
    with db_transaction() as conn:
        conn.execute("""
        INSERT INTO trade_proposals (
            proposal_id, strategy, strategy_version, symbol, price, qty, feature_snapshot_id,
            signal_generated_at, proposal_created_at, expires_at, status, governor_decision_id, payload
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            proposal["proposal_id"], proposal["strategy"], proposal["strategy_version"],
            proposal.get("symbol"), proposal.get("price"), proposal.get("qty"),
            proposal["feature_snapshot_id"], proposal["signal_generated_at"],
            proposal["proposal_created_at"], proposal["expires_at"], proposal["status"],
            proposal.get("governor_decision_id"), proposal.get("payload")
        ))

def update_proposal_status(proposal_id: str, status: str, governor_decision_id: str = None):
    with db_transaction() as conn:
        if governor_decision_id:
            conn.execute("""
            UPDATE trade_proposals SET status = ?, governor_decision_id = ? WHERE proposal_id = ?
            """, (status, governor_decision_id, proposal_id))
        else:
            conn.execute("""
            UPDATE trade_proposals SET status = ? WHERE proposal_id = ?
            """, (status, proposal_id))

def insert_execution(execution: dict) -> bool:
    """
    Atomically insert the broker execution. Returns True if inserted,
    returns False if already exists (UniqueConstraintError, idempotent no-op).
    """
    mode = execution.get("mode", "DRY_RUN").upper()
    try:
        with db_transaction() as conn:
            conn.execute("""
            INSERT INTO executions (broker_execution_id, broker_order_id, symbol, side, quantity, fill_price, executed_at, mode)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                execution["broker_execution_id"], execution["broker_order_id"],
                execution["symbol"].upper(), execution["side"].lower(),
                execution["quantity"], execution["fill_price"], execution["executed_at"],
                mode
            ))
            
            # Apply execution to positions
            apply_execution_to_position(conn, execution, mode)
            
            # Record Fill or PartialFill event
            event_type = "Fill" if execution.get("is_complete", True) else "PartialFill"
            insert_event_conn(conn, event_type, execution["broker_execution_id"], execution, mode)
            
        return True
    except sqlite3.IntegrityError as e:
        if "UNIQUE constraint failed" in str(e):
            return False
        raise e

def apply_execution_to_position(conn, execution: dict, mode: str):
    symbol = execution["symbol"].upper()
    side = execution["side"].lower()
    qty = float(execution["quantity"])
    price = float(execution["fill_price"])
    now_str = datetime.now().isoformat()
    
    # Fetch current position
    cursor = conn.execute("SELECT * FROM positions WHERE symbol = ? AND mode = ?", (symbol, mode))
    pos = cursor.fetchone()
    
    if side == "buy":
        if pos:
            current_qty = float(pos["quantity"])
            current_avg = float(pos["average_buy_price"])
            new_qty = current_qty + qty
            if new_qty > 0:
                new_avg = ((current_avg * current_qty) + (price * qty)) / new_qty
            else:
                new_avg = 0.0
            conn.execute("""
            UPDATE positions SET quantity = ?, average_buy_price = ?, updated_at = ? WHERE symbol = ? AND mode = ?
            """, (new_qty, new_avg, now_str, symbol, mode))
        else:
            conn.execute("""
            INSERT INTO positions (symbol, mode, quantity, average_buy_price, updated_at) VALUES (?, ?, ?, ?, ?)
            """, (symbol, mode, qty, price, now_str))
    elif side == "sell":
        if pos:
            current_qty = float(pos["quantity"])
            new_qty = max(0.0, current_qty - qty)
            if new_qty == 0.0:
                conn.execute("DELETE FROM positions WHERE symbol = ? AND mode = ?", (symbol, mode))
            else:
                conn.execute("""
                UPDATE positions SET quantity = ?, updated_at = ? WHERE symbol = ? AND mode = ?
                """, (new_qty, now_str, symbol, mode))

def insert_event(event_type: str, entity_id: str, payload: dict, mode: str = "DRY_RUN"):
    with db_transaction() as conn:
        insert_event_conn(conn, event_type, entity_id, payload, mode)

def insert_event_conn(conn, event_type: str, entity_id: str, payload: dict, mode: str = "DRY_RUN"):
    now_str = datetime.now().isoformat()
    conn.execute("""
    INSERT INTO events (event_type, entity_id, timestamp, payload, mode) VALUES (?, ?, ?, ?, ?)
    """, (event_type, entity_id, now_str, json.dumps(payload), mode))
