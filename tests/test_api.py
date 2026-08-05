import os
import sys
import json
import unittest
import tempfile
from fastapi.testclient import TestClient

# Setup paths
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(REPO_DIR)
sys.path.append(os.path.join(REPO_DIR, "src"))

import accounting.database
import api.app
from api.app import app

class TestTradingAPI(unittest.TestCase):
    def setUp(self):
        # Create unique database file for this test run to prevent pollution
        self.db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.db_fd)
        
        # Override database configuration
        accounting.database.DB_PATH = self.temp_db_path
        accounting.database.init_db()
        
        self.client = TestClient(app)
        
        # Mock config files
        self.temp_dir = tempfile.TemporaryDirectory()
        api.app.CONTROL_PATH = os.path.join(self.temp_dir.name, "control.json")
        api.app.HEALTH_PATH = os.path.join(self.temp_dir.name, "health_capabilities.json")
        api.app.UNIVERSE_PATH = os.path.join(self.temp_dir.name, "top_30_candidates.json")
        api.app.SECURITY_PATH = os.path.join(self.temp_dir.name, "api_security.json")
        
        # Write default security config
        with open(api.app.SECURITY_PATH, "w") as f:
            json.dump({"admin_api_key": "test-key-123"}, f)
        # Write control status config
        with open(api.app.CONTROL_PATH, "w") as f:
            json.dump({"halt_execution": False}, f)
        # Write health status capabilities
        with open(api.app.HEALTH_PATH, "w") as f:
            json.dump({"broker_connected": True, "broker_nav": 1000.00}, f)

    def tearDown(self):
        self.temp_dir.cleanup()
        # Clean up database path
        if os.path.exists(self.temp_db_path):
            try:
                os.remove(self.temp_db_path)
            except OSError:
                pass

    def test_get_status(self):
        resp = self.client.get("/api/v1/system/status")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["mode"], "LIVE_CONTAINED")
        self.assertTrue(data["new_entries_enabled"])
        self.assertEqual(data["open_planned_risk"]["limit_pct"], 0.02) # Enforce 2% NAV open risk ceiling

    def test_get_readiness(self):
        resp = self.client.get("/api/v1/system/readiness")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ready_for_shadow"])
        self.assertFalse(data["ready_for_live_contained"])
        self.assertEqual(data["checks"][0]["name"], "database_integrity")
        self.assertEqual(data["checks"][0]["status"], "PASS")

    def test_halt_unauthenticated(self):
        resp = self.client.post("/api/v1/system/halt", json={
            "idempotency_key": "key-1",
            "reason": "testing halt",
            "confirm": True
        })
        self.assertEqual(resp.status_code, 422) # Missing authentication headers

    def test_halt_authenticated(self):
        resp = self.client.post(
            "/api/v1/system/halt",
            headers={"x-api-key": "test-key-123"},
            json={
                "idempotency_key": "key-1",
                "reason": "testing halt",
                "confirm": True
            }
        )
        self.assertEqual(resp.status_code, 200)
        
        # Verify status is now halted
        status_resp = self.client.get("/api/v1/system/status")
        self.assertFalse(status_resp.json()["new_entries_enabled"])

        # Verify event was recorded in DB
        conn = accounting.database.get_connection()
        row = conn.execute("SELECT * FROM events WHERE event_type = 'KillSwitchTriggered'").fetchone()
        conn.close()
        self.assertIsNotNone(row)

if __name__ == '__main__':
    unittest.main()
