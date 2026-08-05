import os
import json
import logging
import asyncio
import datetime
import uuid
from typing import Dict, Any, Optional
from proposals.schema import TradeProposal
from proposals.queue import ProposalQueue
from accounting.database import insert_execution, insert_event

logger = logging.getLogger("execution.engine")

class ExecutionEngine:
    def __init__(self, client):
        self.client = client

    async def execute_proposal(self, proposal: TradeProposal, dry_run: bool = True) -> bool:
        """
        Executes an approved TradeProposal, placing the broker order and tracking fill state.
        Ensures partial fills matching, event logging, and broker state separation.
        """
        logger.info(f"ExecutionEngine initiating order placement for proposal {proposal.proposal_id}")
        mode = proposal.mode or ("DRY_RUN" if dry_run else "LIVE_CONTAINED")
        
        # 1. Update status to SUBMITTED
        ProposalQueue.update_status(proposal.proposal_id, "SUBMITTED")
        insert_event("OrderSubmitted", proposal.proposal_id, {
            "proposal_id": proposal.proposal_id,
            "symbol": proposal.symbol,
            "qty": proposal.qty,
            "price": proposal.price
        }, mode=mode)

        if dry_run:
            logger.info(f"[DRY RUN] Simulating order submission for {proposal.qty}x {proposal.symbol} at ${proposal.price:.2f}")
            # Simulate immediate fill with unmistakable synthetic dryrun prefix
            fake_exec_id = f"dryrun:{uuid.uuid4()}:{proposal.proposal_id}"
            exec_record = {
                "broker_execution_id": fake_exec_id,
                "broker_order_id": f"order-sim-{proposal.proposal_id}",
                "symbol": proposal.symbol,
                "side": "buy" if "buy" in proposal.side else "sell",
                "quantity": float(proposal.qty),
                "fill_price": float(proposal.price),
                "executed_at": datetime.datetime.now().isoformat(),
                "is_complete": True,
                "mode": mode
            }
            insert_execution(exec_record)
            ProposalQueue.update_status(proposal.proposal_id, "FILLED")
            return True
            
        # 2. Live Broker Order placement
        try:
            if proposal.instrument == "option":
                details = proposal.option_details
                if not details:
                    logger.error("Missing OptionDetails for option proposal")
                    ProposalQueue.update_status(proposal.proposal_id, "ERROR")
                    return False
                    
                res = await self.client.execute_option_order(
                    option_id=details.option_id,
                    side="buy" if "buy" in proposal.side else "sell",
                    quantity=proposal.qty,
                    price=proposal.price,
                    position_effect="open" if "buy" in proposal.side else "close",
                    time_in_force="gtc"
                )
            else:
                res = await self.client.execute_order(
                    symbol=proposal.symbol,
                    side=proposal.side,
                    quantity=proposal.qty,
                    price=proposal.price,
                    time_in_force="gtc"
                )
                
            if res.get("status") == "success":
                try:
                    resp_body = json.loads(res["response"])
                    order_id = resp_body.get("data", {}).get("order", {}).get("id") or resp_body.get("data", {}).get("id")
                    if order_id:
                        logger.info(f"Broker order placed successfully. Order ID: {order_id}")
                        insert_event("OrderAcknowledged", proposal.proposal_id, {"broker_order_id": order_id}, mode=mode)
                        ProposalQueue.update_status(proposal.proposal_id, "SUBMITTED", governor_decision_id=order_id)
                        return True
                except Exception as ex:
                    logger.error(f"Error parsing broker order response: {ex}")
                    
            logger.error(f"Broker order submission failed: {res.get('error') or res}")
            ProposalQueue.update_status(proposal.proposal_id, "REJECTED")
            return False
        except Exception as e:
            logger.error(f"ExecutionEngine exception during proposal execution: {e}")
            ProposalQueue.update_status(proposal.proposal_id, "ERROR")
            return False
