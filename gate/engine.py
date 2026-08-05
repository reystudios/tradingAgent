import os
import json
import logging
from datetime import datetime
from typing import Optional, List, Dict, Any
from gate.rules_schema import RulesConfig, TradeSignal, AccountState
from gate.conditions import evaluate_condition
from gate.governor import check_governor, GovernorVerdict
from pydantic import BaseModel

logger = logging.getLogger("gate.engine")

class GateResult(BaseModel):
    allowed: bool
    blocked_by: Optional[str] = None
    shadow_hits: List[str]
    governor_verdict: GovernorVerdict

# Global rules config cache
_rules_cache: Optional[RulesConfig] = None
_rules_mtime: float = 0.0

def _get_paths() -> tuple[str, str, str]:
    repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    state_dir = os.path.join(repo_dir, "state")
    os.makedirs(state_dir, exist_ok=True)
    
    rules_path = os.path.join(state_dir, "rules.json")
    blocks_path = os.path.join(state_dir, "blocks.jsonl")
    
    # Try global Claude skills directory first for control.json
    control_path = os.path.join(os.path.expanduser("~"), ".claude", "skills", "options-morning-agent", "state", "control.json")
    if not os.path.exists(control_path):
        control_path = os.path.join(repo_dir, "skills", "options-morning-agent", "state", "control.json")
        
    return rules_path, blocks_path, control_path

def _set_rules_degraded(control_path: str):
    try:
        if os.path.exists(control_path):
            with open(control_path, "r") as f:
                control = json.load(f)
            if not control.get("rules_degraded"):
                control["rules_degraded"] = True
                with open(control_path, "w") as f:
                    json.dump(control, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to set rules_degraded flag in {control_path}: {e}")

def _clear_rules_degraded(control_path: str):
    try:
        if os.path.exists(control_path):
            with open(control_path, "r") as f:
                control = json.load(f)
            if control.get("rules_degraded"):
                control["rules_degraded"] = False
                with open(control_path, "w") as f:
                    json.dump(control, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to clear rules_degraded flag in {control_path}: {e}")

def load_rules(rules_path: str, control_path: str) -> Optional[RulesConfig]:
    global _rules_cache, _rules_mtime
    if not os.path.exists(rules_path):
        logger.warning(f"Rules config not found at {rules_path}. Returning default empty config.")
        return RulesConfig(version=1, updated_at=datetime.now().isoformat(), rules=[])
        
    try:
        current_mtime = os.path.getmtime(rules_path)
        if current_mtime != _rules_mtime:
            with open(rules_path, "r") as f:
                content = f.read()
            config = RulesConfig.model_validate_json(content)
            _rules_cache = config
            _rules_mtime = current_mtime
            logger.info(f"Successfully loaded rules version {config.version} from {rules_path}.")
            _clear_rules_degraded(control_path)
    except Exception as e:
        logger.critical(
            f"CRITICAL: Failed to reload rules from {rules_path}: {e}. Keeping last-known-good config in memory.",
            exc_info=True
        )
        _set_rules_degraded(control_path)
        
    return _rules_cache

def pre_trade_gate(signal: TradeSignal, account: AccountState) -> GateResult:
    """
    Applies the portfolio governor check, active blocking rules, and shadow rules.
    Logs hits to blocks.jsonl and enqueues counterfactual simulations for active rule blocks.
    """
    rules_path, blocks_path, control_path = _get_paths()

    # 1. Evaluate Portfolio Governor (Fail-closed)
    gov_verdict = check_governor(signal, account)
    if not gov_verdict.allowed:
        # Check if loss halt and toggle control.json kill switch
        if gov_verdict.blocked_by in ("governor:daily_loss_halt_pct", "governor:weekly_loss_halt_pct"):
            try:
                if os.path.exists(control_path):
                    with open(control_path, "r") as f:
                        control = json.load(f)
                    if not control.get("halted"):
                        control["halted"] = True
                        control["halt_reason"] = gov_verdict.reason
                        with open(control_path, "w") as f:
                            json.dump(control, f, indent=2)
                        logger.warning(f"Flipped halted=True in control.json due to {gov_verdict.blocked_by}")
            except Exception as e:
                logger.error(f"Failed to flip halted status in control.json: {e}")
                
        # Governor block: reject immediately, skip counterfactual tracker
        return GateResult(
            allowed=False,
            blocked_by=gov_verdict.blocked_by,
            shadow_hits=[],
            governor_verdict=gov_verdict
        )
    
    # 2. Hot-reload rules.json configuration
    rules_config = load_rules(rules_path, control_path)
    
    active_hits = []
    shadow_hits = []
    
    # List of all matched rules to log
    matches_to_log = []
    
    if rules_config and rules_config.rules:
        for rule in rules_config.rules:
            # Skip if status is retired or daemon is not targeted
            if rule.status == "retired":
                continue
            if signal.daemon not in rule.applies_to:
                continue
                
            # Evaluate the rule condition
            if evaluate_condition(rule.condition, signal, rule.id):
                matches_to_log.append((rule.id, rule.status))
                if rule.status == "active":
                    active_hits.append(rule.id)
                elif rule.status == "shadow":
                    shadow_hits.append(rule.id)

    # 3. Log blocks to blocks.jsonl
    if matches_to_log:
        try:
            with open(blocks_path, "a") as f:
                for rule_id, status in matches_to_log:
                    log_entry = {
                        "ts": datetime.now().isoformat(),
                        "signal_id": signal.signal_id,
                        "daemon": signal.daemon,
                        "rule_id": rule_id,
                        "rule_status": status,
                        "signal": json.loads(signal.model_dump_json())
                    }
                    f.write(json.dumps(log_entry) + "\n")
        except Exception as e:
            logger.error(f"Failed to write block entries to {blocks_path}: {e}")

    # 4. Handle active rule block verdicts
    if active_hits:
        allowed = False
        blocked_by = active_hits[0] # First active rule hit wins the block
        
        # Enqueue blocked trade to counterfactual tracking system
        try:
            from gate.counterfactual import register_counterfactual
            register_counterfactual(signal, blocked_by)
        except Exception as e:
            logger.error(f"Failed to register counterfactual for blocked signal {signal.signal_id}: {e}")
    else:
        allowed = True
        blocked_by = None
        
    return GateResult(
        allowed=allowed,
        blocked_by=blocked_by,
        shadow_hits=shadow_hits,
        governor_verdict=gov_verdict
    )
