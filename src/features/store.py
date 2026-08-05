import os
import uuid
import datetime
from typing import Dict, Any
from accounting.database import get_connection

def save_feature_snapshot(symbol: str, features: Dict[str, Any]) -> str:
    """
    Saves a technical feature snapshot to the feature_snapshots SQLite table.
    Returns the generated unique snapshot_id.
    """
    snapshot_id = f"snap-{uuid.uuid4()}"
    timestamp = datetime.datetime.now().isoformat()
    
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO feature_snapshots (
                snapshot_id, symbol, timestamp, feature_schema_version,
                rsi, vwap_distance, gap, atr, relative_volume, spread,
                market_regime, regime_confidence, news_score
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            snapshot_id,
            symbol,
            timestamp,
            features.get("feature_schema_version", "1.0"),
            features.get("rsi"),
            features.get("vwap_distance"),
            features.get("gap"),
            features.get("atr"),
            features.get("relative_volume"),
            features.get("spread"),
            features.get("market_regime"),
            features.get("regime_confidence"),
            features.get("news_score")
        ))
        conn.commit()
    except Exception as e:
        import sys
        print(f"Error saving feature snapshot for {symbol}: {e}", file=sys.stderr)
    finally:
        conn.close()
        
    return snapshot_id
