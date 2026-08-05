import os
import json
import datetime
import logging
from typing import List, Optional
from accounting.database import get_connection, insert_trade_proposal, update_proposal_status
from proposals.schema import TradeProposal

logger = logging.getLogger("proposals.queue")

class ProposalQueue:
    @staticmethod
    def enqueue(proposal: TradeProposal) -> bool:
        """
        Enqueues a TradeProposal into the SQLite database in the PENDING state.
        """
        try:
            # Serialize complete model
            proposal_dict = proposal.model_dump()
            proposal_dict["status"] = "PENDING"
            proposal_dict["proposal_created_at"] = datetime.datetime.now().isoformat()
            proposal_dict["payload"] = proposal.model_dump_json()
            proposal_dict["strategy"] = proposal.strategy_id
            
            insert_trade_proposal(proposal_dict)
            logger.info(f"Enqueued proposal {proposal.proposal_id} for symbol {proposal.symbol} (status=PENDING)")
            return True
        except Exception as e:
            import sys
            print(f"Failed to enqueue proposal {proposal.proposal_id}: {e}", file=sys.stderr)
            logger.error(f"Failed to enqueue proposal {proposal.proposal_id}: {e}")
            return False

    @staticmethod
    def update_status(proposal_id: str, status: str, governor_decision_id: Optional[str] = None):
        """
        Updates the status of a proposal in the database.
        Checks for invalid transitions:
        - Expired proposal cannot be approved/submitted.
        - Rejected proposal cannot be submitted.
        - Approved proposal submits only once.
        """
        conn = get_connection()
        try:
            with conn:
                row = conn.execute("SELECT status FROM trade_proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
                if not row:
                    logger.error(f"Proposal {proposal_id} not found for status update")
                    return
                current = row["status"]
                
                # Check invalid transitions
                if current == "EXPIRED" and status in ("APPROVED", "SUBMITTED", "EVALUATING"):
                    raise ValueError(f"Invalid transition: Cannot transition from EXPIRED to {status}")
                if current == "REJECTED" and status in ("SUBMITTED", "APPROVED"):
                    raise ValueError(f"Invalid transition: Cannot transition from REJECTED to {status}")
                if current == "SUBMITTED" and status == "SUBMITTED":
                    raise ValueError(f"Invalid transition: Proposal already submitted once")
                
                # Emit transition event
                from accounting.database import insert_event_conn
                insert_event_conn(conn, f"Proposal{status}", proposal_id, {
                    "proposal_id": proposal_id,
                    "previous_status": current,
                    "new_status": status
                })
                
                # Update status
                if governor_decision_id:
                    conn.execute("""
                        UPDATE trade_proposals SET status = ?, governor_decision_id = ? WHERE proposal_id = ?
                    """, (status, governor_decision_id, proposal_id))
                else:
                    conn.execute("""
                        UPDATE trade_proposals SET status = ? WHERE proposal_id = ?
                    """, (status, proposal_id))
            logger.info(f"Updated proposal {proposal_id} status to {status}")
        except Exception as e:
            import sys
            print(f"Failed to update proposal {proposal_id} status: {e}", file=sys.stderr)
            logger.error(f"Failed to update proposal {proposal_id} status: {e}")
            raise e
        finally:
            conn.close()

    @staticmethod
    def get_pending() -> List[TradeProposal]:
        """
        Retrieves all proposals in the PENDING state.
        """
        ProposalQueue.clean_expired()
        
        conn = get_connection()
        proposals = []
        try:
            cursor = conn.execute("SELECT payload FROM trade_proposals WHERE status = 'PENDING'")
            rows = cursor.fetchall()
            for row in rows:
                try:
                    payload = json.loads(row["payload"])
                    proposals.append(TradeProposal(**payload))
                except Exception as ex:
                    logger.error(f"Error parsing trade proposal payload: {ex}")
        finally:
            conn.close()
        return proposals

    @staticmethod
    def clean_expired():
        """
        Scans trade_proposals and transitions any expired proposals to EXPIRED status.
        """
        conn = get_connection()
        now_str = datetime.datetime.now().isoformat()
        try:
            conn.execute("""
                UPDATE trade_proposals 
                SET status = 'EXPIRED' 
                WHERE status IN ('PENDING', 'EVALUATING') AND expires_at < ?
            """, (now_str,))
            conn.commit()
        except Exception as e:
            logger.error(f"Error cleaning expired proposals: {e}")
        finally:
            conn.close()

    @staticmethod
    def claim_proposal(proposal_id: str, current_status: str, target_status: str) -> bool:
        """
        Atomically transitions a proposal from current_status to target_status.
        Returns True if successful, False if another worker claimed it first.
        """
        conn = get_connection()
        try:
            with conn:
                cursor = conn.execute("""
                    UPDATE trade_proposals 
                    SET status = ? 
                    WHERE proposal_id = ? AND status = ?
                """, (target_status, proposal_id, current_status))
                return cursor.rowcount > 0
        except Exception as e:
            logger.error(f"Failed to claim proposal {proposal_id}: {e}")
            return False
        finally:
            conn.close()
