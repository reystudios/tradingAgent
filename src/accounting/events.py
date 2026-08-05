import json
from datetime import datetime
from typing import Dict, Any
from accounting.database import insert_event

class TradingEvent:
    def __init__(self, event_type: str, entity_id: str, payload: Dict[str, Any]):
        self.event_type = event_type
        self.entity_id = entity_id
        self.payload = payload
        self.timestamp = datetime.now().isoformat()

    def persist(self):
        """Write the event to the SQLite database."""
        # Include metadata in payload
        self.payload["timestamp"] = self.timestamp
        insert_event(self.event_type, self.entity_id, self.payload)

def log_proposal_created(proposal: Dict[str, Any]):
    event = TradingEvent("ProposalCreated", proposal["proposal_id"], proposal)
    event.persist()

def log_proposal_approved(proposal_id: str, governor_decision_id: str, target_exposure: float):
    payload = {
        "proposal_id": proposal_id,
        "governor_decision_id": governor_decision_id,
        "target_exposure": target_exposure
    }
    event = TradingEvent("ProposalApproved", proposal_id, payload)
    event.persist()

def log_proposal_rejected(proposal_id: str, governor_decision_id: str, reason: str):
    payload = {
        "proposal_id": proposal_id,
        "governor_decision_id": governor_decision_id,
        "reason": reason
    }
    event = TradingEvent("ProposalRejected", proposal_id, payload)
    event.persist()

def log_order_submitted(order: Dict[str, Any]):
    event = TradingEvent("OrderSubmitted", order["client_order_id"], order)
    event.persist()

def log_order_acknowledged(client_order_id: str, broker_order_id: str):
    payload = {
        "client_order_id": client_order_id,
        "broker_order_id": broker_order_id
    }
    event = TradingEvent("OrderAcknowledged", client_order_id, payload)
    event.persist()

def log_stop_placed(stop_order: Dict[str, Any]):
    event = TradingEvent("StopPlaced", stop_order["client_order_id"], stop_order)
    event.persist()

def log_position_closed(symbol: str, exit_price: float, pnl: float, qty: float):
    payload = {
        "symbol": symbol.upper(),
        "exit_price": exit_price,
        "pnl": pnl,
        "quantity": qty
    }
    event = TradingEvent("PositionClosed", symbol.upper(), payload)
    event.persist()

def log_kill_switch_triggered(reason: str):
    payload = {
        "reason": reason
    }
    event = TradingEvent("KillSwitchTriggered", "system", payload)
    event.persist()

def log_governor_rejected(proposal_id: str, rule: str, reason: str):
    payload = {
        "proposal_id": proposal_id,
        "rule": rule,
        "reason": reason
    }
    event = TradingEvent("GovernorRejected", proposal_id, payload)
    event.persist()
