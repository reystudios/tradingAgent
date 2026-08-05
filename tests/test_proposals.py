import os
import sys
import json
import unittest
import tempfile
import datetime
from zoneinfo import ZoneInfo

# Setup paths
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(REPO_DIR)
sys.path.append(os.path.join(REPO_DIR, "src"))

from proposals.schema import TradeProposal, OptionDetails
from proposals.queue import ProposalQueue
import accounting.database

class TestProposalQueue(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        # Overwrite database DB_PATH for tests
        import accounting.database
        accounting.database.DB_PATH = self.temp_db_path
        accounting.database.init_db()

        self.tz = ZoneInfo("America/New_York")
        self.proposal = TradeProposal(
            proposal_id="prop-unique-id-999",
            strategy_id="options_morning",
            strategy_version="1.0.0",
            feature_snapshot_id="snap-mock-123",
            symbol="AAPL",
            instrument="option",
            side="buy_call",
            qty=2,
            price=1.50,
            invalidation_price=1.20,
            target_price=1.95,
            expected_r_multiple=1.5,
            signal_generated_at=datetime.datetime.now(self.tz).isoformat(),
            expires_at=(datetime.datetime.now(self.tz) + datetime.timedelta(minutes=5)).isoformat(),
            option_details=OptionDetails(
                option_id="opt-AAPL-12345",
                strike_price=150.0,
                expiration_date="2026-07-17",
                option_type="call",
                bid=1.48,
                ask=1.52,
                mid=1.50,
                spread_pct=0.026,
                open_interest=500,
                volume=120
            )
        )
        
        # Insert a mock feature snapshot to satisfy foreign key constraints
        mock_snapshot = {
            "snapshot_id": "snap-mock-123",
            "symbol": "AAPL",
            "timestamp": datetime.datetime.now(self.tz).isoformat(),
            "feature_schema_version": "1.0",
            "rsi": 50.0,
            "vwap_distance": 0.0,
            "gap": 0.0,
            "atr": 1.0,
            "relative_volume": 1.0,
            "spread": 0.02,
            "market_regime": "neutral",
            "regime_confidence": 1.0,
            "news_score": 0.0
        }
        accounting.database.insert_feature_snapshot(mock_snapshot)

    def tearDown(self):
        os.close(self.db_fd)
        if os.path.exists(self.temp_db_path):
            os.remove(self.temp_db_path)

    def test_enqueue_and_get_pending(self):
        # Enqueue proposal
        success = ProposalQueue.enqueue(self.proposal)
        self.assertTrue(success)

        # Get pending proposals
        pending = ProposalQueue.get_pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].proposal_id, "prop-unique-id-999")
        self.assertEqual(pending[0].symbol, "AAPL")
        self.assertEqual(pending[0].option_details.option_id, "opt-AAPL-12345")

    def test_update_status(self):
        # Enqueue proposal
        ProposalQueue.enqueue(self.proposal)

        # Update status to APPROVED
        ProposalQueue.update_status("prop-unique-id-999", "APPROVED")

        # Pending should now be empty
        pending = ProposalQueue.get_pending()
        self.assertEqual(len(pending), 0)

        # Check DB directly
        conn = accounting.database.get_connection()
        row = conn.execute("SELECT status FROM trade_proposals WHERE proposal_id = 'prop-unique-id-999'").fetchone()
        conn.close()
        self.assertEqual(row["status"], "APPROVED")

    def test_clean_expired(self):
        # Create expired proposal
        expired_proposal = self.proposal.model_copy(update={
            "proposal_id": "prop-expired-999",
            "expires_at": (datetime.datetime.now(self.tz) - datetime.timedelta(seconds=1)).isoformat()
        })

        # Enqueue it
        ProposalQueue.enqueue(expired_proposal)

        # Pending list will auto-call clean_expired, returning 0 pending
        pending = ProposalQueue.get_pending()
        self.assertEqual(len(pending), 0)

        # Check status in DB is EXPIRED
        conn = accounting.database.get_connection()
        row = conn.execute("SELECT status FROM trade_proposals WHERE proposal_id = 'prop-expired-999'").fetchone()
        conn.close()
        self.assertEqual(row["status"], "EXPIRED")

    def test_two_workers_cannot_claim_same_proposal(self):
        ProposalQueue.enqueue(self.proposal)
        
        # Worker 1 claims
        w1_success = ProposalQueue.claim_proposal("prop-unique-id-999", "PENDING", "APPROVED")
        self.assertTrue(w1_success)
        
        # Worker 2 tries to claim same PENDING proposal
        w2_success = ProposalQueue.claim_proposal("prop-unique-id-999", "PENDING", "APPROVED")
        self.assertFalse(w2_success)

    def test_expired_proposal_cannot_be_approved(self):
        expired_proposal = self.proposal.model_copy(update={
            "proposal_id": "prop-expired-block"
        })
        ProposalQueue.enqueue(expired_proposal)
        ProposalQueue.update_status("prop-expired-block", "EXPIRED")
        
        with self.assertRaises(ValueError):
            ProposalQueue.update_status("prop-expired-block", "APPROVED")

    def test_rejected_proposal_cannot_be_submitted(self):
        rejected_proposal = self.proposal.model_copy(update={
            "proposal_id": "prop-rejected-block"
        })
        ProposalQueue.enqueue(rejected_proposal)
        ProposalQueue.update_status("prop-rejected-block", "REJECTED")
        
        with self.assertRaises(ValueError):
            ProposalQueue.update_status("prop-rejected-block", "SUBMITTED")

    def test_approved_proposal_submits_only_once(self):
        ProposalQueue.enqueue(self.proposal)
        ProposalQueue.update_status("prop-unique-id-999", "SUBMITTED")
        
        with self.assertRaises(ValueError):
            ProposalQueue.update_status("prop-unique-id-999", "SUBMITTED")

    def test_duplicate_signal_fingerprint_is_blocked(self):
        ProposalQueue.enqueue(self.proposal)
        
        # Create different proposal_id but same strategy, symbol, snapshot
        dup_proposal = self.proposal.model_copy(update={
            "proposal_id": "prop-duplicate-id"
        })
        success = ProposalQueue.enqueue(dup_proposal)
        self.assertFalse(success)

    def test_new_feature_snapshot_permits_new_proposal(self):
        ProposalQueue.enqueue(self.proposal)
        
        # Insert a new feature snapshot
        mock_snapshot = {
            "snapshot_id": "snap-new-456",
            "symbol": "AAPL",
            "timestamp": datetime.datetime.now(self.tz).isoformat(),
            "feature_schema_version": "1.0",
            "rsi": 60.0,
            "vwap_distance": 0.0,
            "gap": 0.0,
            "atr": 1.0,
            "relative_volume": 1.0,
            "spread": 0.02,
            "market_regime": "neutral",
            "regime_confidence": 1.0,
            "news_score": 0.0
        }
        accounting.database.insert_feature_snapshot(mock_snapshot)
        
        # Create proposal with new snapshot
        new_proposal = self.proposal.model_copy(update={
            "proposal_id": "prop-new-456",
            "feature_snapshot_id": "snap-new-456"
        })
        success = ProposalQueue.enqueue(new_proposal)
        self.assertTrue(success)

    def test_missing_feature_snapshot_causes_insert_failure(self):
        bad_proposal = self.proposal.model_copy(update={
            "proposal_id": "prop-missing-snap",
            "feature_snapshot_id": "snap-does-not-exist"
        })
        success = ProposalQueue.enqueue(bad_proposal)
        self.assertFalse(success)

    def test_every_transition_emits_event(self):
        ProposalQueue.enqueue(self.proposal)
        ProposalQueue.update_status("prop-unique-id-999", "APPROVED")
        
        # Verify event log contains the ProposalAPPROVED event
        conn = accounting.database.get_connection()
        row = conn.execute("SELECT * FROM events WHERE event_type = 'ProposalAPPROVED' AND entity_id = 'prop-unique-id-999'").fetchone()
        conn.close()
        self.assertIsNotNone(row)
        payload = json.loads(row["payload"])
        self.assertEqual(payload["new_status"], "APPROVED")

if __name__ == '__main__':
    unittest.main()
