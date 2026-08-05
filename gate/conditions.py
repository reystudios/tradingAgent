import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo
from typing import Dict, Any, Union
from gate.rules_schema import TradeSignal

logger = logging.getLogger("gate.conditions")

# Track logged missing fields per rule per day to avoid spamming: (today_str, rule_id, field)
_logged_missing_fields = set()

def _log_missing_field_once(rule_id: str, field: str):
    today_str = datetime.now().strftime("%Y-%m-%d")
    cache_key = (today_str, rule_id, field)
    if cache_key not in _logged_missing_fields:
        _logged_missing_fields.add(cache_key)
        logger.warning(
            f"[Field Missing] Rule '{rule_id}' tried to evaluate missing or null field '{field}' on TradeSignal. Evaluating to False."
        )

def evaluate_condition(condition: Dict[str, Any], signal: TradeSignal, rule_id: str) -> bool:
    """
    Evaluates a condition rule dictionary against a TradeSignal instance.
    
    Condition format:
    - Composite: {"all": [...]} or {"any": [...]} or {"not": {...}}
    - Leaf: {"field": "field_name", "op": "operator", "value": val}
    """
    if "all" in condition:
        if not isinstance(condition["all"], list):
            logger.error(f"Rule '{rule_id}' 'all' condition must be a list: {condition['all']}")
            return False
        return all(evaluate_condition(c, signal, rule_id) for c in condition["all"])
        
    elif "any" in condition:
        if not isinstance(condition["any"], list):
            logger.error(f"Rule '{rule_id}' 'any' condition must be a list: {condition['any']}")
            return False
        return any(evaluate_condition(c, signal, rule_id) for c in condition["any"])
        
    elif "not" in condition:
        return not evaluate_condition(condition["not"], signal, rule_id)
        
    # It must be a leaf condition
    field = condition.get("field")
    op = condition.get("op")
    value = condition.get("value")
    
    if not field or not op:
        logger.error(f"Rule '{rule_id}' invalid leaf condition: {condition}")
        return False
        
    # Get the value from the trade signal
    if not hasattr(signal, field):
        _log_missing_field_once(rule_id, field)
        return False
        
    attr_val = getattr(signal, field)
    if attr_val is None:
        _log_missing_field_once(rule_id, field)
        return False
        
    # Evaluate comparison operators
    try:
        if op == ">":
            return attr_val > value
        elif op == ">=":
            return attr_val >= value
        elif op == "<":
            return attr_val < value
        elif op == "<=":
            return attr_val <= value
        elif op == "==":
            return attr_val == value
        elif op == "!=":
            return attr_val != value
        elif op == "in":
            return attr_val in value
        elif op == "not_in":
            return attr_val not in value
        elif op == "outside_window":
            # outside_window: value must be [start_time_str, end_time_str] in "HH:MM" format
            if not isinstance(value, list) or len(value) != 2:
                logger.error(f"Rule '{rule_id}' invalid outside_window value format: {value}")
                return False
                
            # Convert signal timestamp to America/New_York
            ny_tz = ZoneInfo("America/New_York")
            ts_ny = signal.ts.astimezone(ny_tz)
            
            # Parse target times
            start_h, start_m = map(int, value[0].split(":"))
            end_h, end_m = map(int, value[1].split(":"))
            
            start_time = time(start_h, start_m)
            end_time = time(end_h, end_m)
            
            sig_time = ts_ny.time()
            return sig_time < start_time or sig_time > end_time
        else:
            logger.error(f"Rule '{rule_id}' unsupported operator: {op}")
            return False
            
    except Exception as e:
        logger.error(f"Error evaluating rule '{rule_id}' condition ({field} {op} {value}) vs value '{attr_val}': {e}")
        return False
