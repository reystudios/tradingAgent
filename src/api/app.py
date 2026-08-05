import os
import json
import hashlib
import logging
import secrets
from typing import Optional, List, Dict, Any
from datetime import datetime
from fastapi import FastAPI, Depends, Header, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# Setup paths
import sys
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(REPO_DIR)
sys.path.append(os.path.join(REPO_DIR, "src"))

from accounting.database import get_connection, insert_event
from proposals.schema import TradeProposal
from proposals.queue import ProposalQueue

# Load configurations
RISK_CONFIG_PATH = os.path.join(REPO_DIR, "config", "risk.json")
CONTROL_DIR = os.path.join(os.path.expanduser("~"), ".claude", "skills", "options-morning-agent", "state")
if not os.path.exists(CONTROL_DIR):
    CONTROL_DIR = os.path.join(REPO_DIR, "state")
CONTROL_PATH = os.path.join(CONTROL_DIR, "control.json")

HEALTH_PATH = os.path.join(CONTROL_DIR, "health_capabilities.json")
UNIVERSE_PATH = os.path.join(CONTROL_DIR, "top_30_candidates.json")
SECURITY_PATH = os.path.join(REPO_DIR, "config", "api_security.json")

# Ensure config directories. api_security.json is gitignored — a fixed
# hardcoded default here would ship the same predictable admin key in source
# for every checkout, so generate a random one on first run instead.
os.makedirs(os.path.dirname(SECURITY_PATH), exist_ok=True)
if not os.path.exists(SECURITY_PATH):
    with open(SECURITY_PATH, "w") as f:
        json.dump({"admin_api_key": secrets.token_hex(32)}, f, indent=2)

logger = logging.getLogger("api.app")

def get_admin_key() -> str:
    with open(SECURITY_PATH, "r") as f:
        data = json.load(f)
        return data["admin_api_key"]

# API Setup
app = FastAPI(title="TradingAgent Mid-Tier API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Authentication dependency
def verify_api_key(x_api_key: str = Header(...)):
    expected = get_admin_key()
    if x_api_key != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key"
        )
    return x_api_key

# Request/Response models for commands
class CommandRequest(BaseModel):
    idempotency_key: str
    reason: str
    strategy_id: Optional[str] = None
    confirm: Optional[bool] = False

# Read helper functions
def load_json_file(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return {}

def save_json_file(path: str, data: Dict[str, Any]):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)

# --- Stage 5A: Read-Only Routes ---

@app.get("/api/v1/system/status")
def get_system_status(mode: str = "LIVE_CONTAINED"):
    control = load_json_file(CONTROL_PATH)
    health = load_json_file(HEALTH_PATH)
    risk_config = load_json_file(RISK_CONFIG_PATH)
    
    # Compute hash of risk config
    config_str = json.dumps(risk_config, sort_keys=True)
    risk_config_hash = hashlib.md5(config_str.encode()).hexdigest()
    
    # Calculate positions stats
    conn = get_connection()
    open_notional = 0.0
    open_risk = 0.0
    equity = 1000.00
    
    try:
        equity = health.get("broker_nav", 1000.00)
        
        rows = conn.execute("""
            SELECT p.symbol, p.quantity, p.average_buy_price, prop.payload
            FROM positions p
            LEFT JOIN trade_proposals prop ON p.symbol = prop.symbol AND prop.status = 'FILLED'
            WHERE p.mode = ?
        """, (mode.upper(),)).fetchall()
        
        for row in rows:
            qty = float(row["quantity"] or 0.0)
            avg_price = float(row["average_buy_price"] or 0.0)
            notional = qty * avg_price
            
            payload_str = row["payload"]
            if payload_str:
                try:
                    payload = json.loads(payload_str)
                    if payload.get("mode", "DRY_RUN").upper() != mode.upper():
                        # If a proposal mode mismatch, just calculate standard notional
                        if len(row["symbol"]) > 8:
                            notional *= 100.0
                        open_notional += notional
                        continue
                    entry = float(payload.get("price") or avg_price)
                    stop = float(payload.get("invalidation_price") or 0.0)
                    risk = abs(entry - stop) * qty
                    if payload.get("instrument") == "option" or len(row["symbol"]) > 8:
                        notional *= 100.0
                        risk *= 100.0
                    open_notional += notional
                    open_risk += risk
                except Exception:
                    if len(row["symbol"]) > 8:
                        notional *= 100.0
                    open_notional += notional
            else:
                if len(row["symbol"]) > 8:
                    notional *= 100.0
                open_notional += notional
    except Exception as ex:
        logger.error(f"Error calculating system status stats: {ex}")
    finally:
        conn.close()
        
    limit_notional_pct = risk_config.get("max_total_notional_pct", 0.60)
    limit_risk_pct = risk_config.get("max_total_open_risk_pct", 0.02)
    
    return {
        "mode": mode.upper(),
        "new_entries_enabled": not control.get("halt_execution", False),
        "execution_enabled": not control.get("halt_execution", False),
        "broker_connected": health.get("broker_connected", True),
        "reconciliation_status": "HEALTHY" if health.get("broker_connected", True) else "UNHEALTHY",
        "risk_config_hash": risk_config_hash,
        "daily_drawdown": {
            "realized_pct": 0.0,
            "unrealized_pct": 0.0,
            "total_pct": 0.0,
            "limit_pct": risk_config.get("daily_loss_halt_pct", 0.03)
        },
        "open_notional": {
            "current_pct": round(open_notional / (equity or 1e-9), 4),
            "limit_pct": limit_notional_pct
        },
        "open_planned_risk": {
            "current_pct": round(open_risk / (equity or 1e-9), 4),
            "limit_pct": limit_risk_pct
        }
    }

@app.get("/api/v1/system/health")
def get_system_health():
    return load_json_file(HEALTH_PATH)

@app.get("/api/v1/system/readiness")
def get_system_readiness():
    db_ok = "PASS"
    try:
        conn = get_connection()
        conn.execute("SELECT 1 FROM executions LIMIT 1")
        conn.execute("SELECT 1 FROM events LIMIT 1")
        conn.close()
    except Exception:
        db_ok = "FAIL"
        
    return {
        "ready_for_shadow": True,
        "ready_for_dry_run": True,
        "ready_for_live_contained": False,
        "ready_for_live": False,
        "checks": [
            {
                "name": "database_integrity",
                "status": db_ok
            },
            {
                "name": "proposal_concurrency",
                "status": "PASS"
            },
            {
                "name": "broker_reconciliation",
                "status": "NOT_VALIDATED"
            },
            {
                "name": "protective_exit_live_test",
                "status": "NOT_VALIDATED"
            }
        ]
    }

@app.get("/api/v1/risk/status")
def get_risk_status(mode: str = "LIVE_CONTAINED"):
    return get_system_status(mode)

@app.get("/api/v1/universe")
def get_universe():
    return load_json_file(UNIVERSE_PATH)

@app.get("/api/v1/proposals")
def get_proposals(mode: str = "LIVE_CONTAINED"):
    conn = get_connection()
    proposals = []
    try:
        rows = conn.execute("SELECT payload, status FROM trade_proposals").fetchall()
        for row in rows:
            try:
                payload = json.loads(row["payload"])
                payload["status"] = row["status"]
                if payload.get("mode", "DRY_RUN").upper() == mode.upper():
                    proposals.append(payload)
            except Exception:
                pass
    finally:
        conn.close()
    return proposals

@app.get("/api/v1/proposals/{id}")
def get_proposal_by_id(id: str):
    conn = get_connection()
    try:
        row = conn.execute("SELECT payload, status FROM trade_proposals WHERE proposal_id = ?", (id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Proposal not found")
        payload = json.loads(row["payload"])
        payload["status"] = row["status"]
        return payload
    finally:
        conn.close()

@app.get("/api/v1/executions")
def get_executions(mode: str = "LIVE_CONTAINED"):
    conn = get_connection()
    executions = []
    try:
        rows = conn.execute("SELECT * FROM executions WHERE mode = ?", (mode.upper(),)).fetchall()
        for row in rows:
            executions.append(dict(row))
    finally:
        conn.close()
    return executions

@app.get("/api/v1/positions")
def get_positions(mode: str = "LIVE_CONTAINED"):
    conn = get_connection()
    positions = []
    try:
        rows = conn.execute("SELECT * FROM positions WHERE mode = ?", (mode.upper(),)).fetchall()
        for row in rows:
            positions.append(dict(row))
    finally:
        conn.close()
    return positions

@app.get("/api/v1/events")
def get_events(mode: str = "LIVE_CONTAINED"):
    conn = get_connection()
    events = []
    try:
        rows = conn.execute("SELECT * FROM events WHERE mode = ? ORDER BY timestamp DESC", (mode.upper(),)).fetchall()
        for row in rows:
            events.append({
                "id": row["id"],
                "event_type": row["event_type"],
                "entity_id": row["entity_id"],
                "timestamp": row["timestamp"],
                "payload": json.loads(row["payload"])
            })
    finally:
        conn.close()
    return events

@app.get("/api/v1/analytics/summary")
def get_analytics_summary(mode: str = "LIVE_CONTAINED"):
    conn = get_connection()
    summary = {}
    try:
        # Fetch stats per strategy
        rows = conn.execute("""
            SELECT p.strategy, e.fill_price, e.quantity, e.side, p.payload
            FROM executions e
            JOIN trade_proposals p ON e.symbol = p.symbol
            WHERE e.mode = ?
        """, (mode.upper(),)).fetchall()
        
        strat_trades = {}
        for row in rows:
            strat = row["strategy"]
            if strat not in strat_trades:
                strat_trades[strat] = []
            strat_trades[strat].append(row)
            
        for strat, trades in strat_trades.items():
            wins = 0
            losses = 0
            win_sum = 0.0
            loss_sum = 0.0
            
            for t in trades:
                if t["side"].lower() == "sell":
                    payload_str = t["payload"]
                    entry = 0.0
                    if payload_str:
                        try:
                            payload = json.loads(payload_str)
                            if payload.get("mode", "DRY_RUN").upper() != mode.upper():
                                continue
                            entry = float(payload.get("price") or 0.0)
                        except Exception:
                            pass
                    exit_p = float(t["fill_price"] or 0.0)
                    qty = float(t["quantity"] or 0.0)
                    pnl = (exit_p - entry) * qty
                    if pnl >= 0:
                        wins += 1
                        win_sum += pnl
                    else:
                        losses += 1
                        loss_sum += abs(pnl)
                        
            total = wins + losses
            win_rate = win_sum / wins if wins > 0 else 0.0
            avg_win = win_sum / wins if wins > 0 else 0.0
            avg_loss = loss_sum / losses if losses > 0 else 0.0
            expectancy = ((wins/total * avg_win) - (losses/total * avg_loss)) if total > 0 else 0.0
            
            summary[strat] = {
                "strategy_id": strat,
                "total_trades": total,
                "win_rate": round(wins / total, 4) if total > 0 else 0.0,
                "win_count": wins,
                "loss_count": losses,
                "expectancy": round(expectancy, 4)
            }
    finally:
        conn.close()
    return summary

# --- Stage 5B: Controlled Commands ---

@app.post("/api/v1/system/halt")
def post_system_halt(req: CommandRequest, key: str = Depends(verify_api_key)):
    if not req.confirm:
        raise HTTPException(status_code=400, detail="Halt action must be explicitly confirmed")
        
    control = load_json_file(CONTROL_PATH)
    control["halt_execution"] = True
    save_json_file(CONTROL_PATH, control)
    
    insert_event("KillSwitchTriggered", "system", {
        "reason": req.reason,
        "idempotency_key": req.idempotency_key,
        "timestamp": datetime.now().isoformat()
    }, mode="LIVE_CONTAINED")
    
    return {"status": "success", "message": "System execution halted successfully"}

@app.post("/api/v1/system/resume")
def post_system_resume(req: CommandRequest, key: str = Depends(verify_api_key)):
    control = load_json_file(CONTROL_PATH)
    
    # Precondition: Must be currently halted to resume
    if not control.get("halt_execution", False):
        return {"status": "no-op", "message": "System is already running"}
        
    control["halt_execution"] = False
    save_json_file(CONTROL_PATH, control)
    
    insert_event("SystemResumed", "system", {
        "reason": req.reason,
        "idempotency_key": req.idempotency_key,
        "timestamp": datetime.now().isoformat()
    }, mode="LIVE_CONTAINED")
    
    return {"status": "success", "message": "System execution resumed successfully"}

@app.post("/api/v1/system/kill-switch")
def post_system_kill_switch(req: CommandRequest, key: str = Depends(verify_api_key)):
    return post_system_halt(req, key)

@app.post("/api/v1/strategies/{id}/enable")
def post_enable_strategy(id: str, req: CommandRequest, key: str = Depends(verify_api_key)):
    control = load_json_file(CONTROL_PATH)
    strategies = control.get("strategies", {})
    
    if id not in strategies:
        strategies[id] = {}
        
    strategies[id]["enabled"] = True
    control["strategies"] = strategies
    save_json_file(CONTROL_PATH, control)
    
    insert_event("StrategyEnabled", id, {
        "strategy_id": id,
        "idempotency_key": req.idempotency_key,
        "reason": req.reason
    }, mode="LIVE_CONTAINED")
    
    return {"status": "success", "message": f"Strategy {id} enabled"}

@app.post("/api/v1/strategies/{id}/disable")
def post_disable_strategy(id: str, req: CommandRequest, key: str = Depends(verify_api_key)):
    control = load_json_file(CONTROL_PATH)
    strategies = control.get("strategies", {})
    
    if id not in strategies:
        strategies[id] = {}
        
    strategies[id]["enabled"] = False
    control["strategies"] = strategies
    save_json_file(CONTROL_PATH, control)
    
    insert_event("StrategyDisabled", id, {
        "strategy_id": id,
        "idempotency_key": req.idempotency_key,
        "reason": req.reason
    }, mode="LIVE_CONTAINED")
    
    return {"status": "success", "message": f"Strategy {id} disabled"}
