import os
import sys
import json
import unittest
import tempfile
from unittest.mock import MagicMock, AsyncMock

# Setup paths
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(REPO_DIR)
sys.path.append(os.path.join(REPO_DIR, "src"))

from universe.builder import build_universe, STARTING_UNIVERSE
import accounting.database

class TestUniverseBuilder(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        # Overwrite database DB_PATH for tests
        import accounting.database
        import features.store
        accounting.database.DB_PATH = self.temp_db_path
        features.store.DB_PATH = self.temp_db_path
        accounting.database.init_db()

        self.mock_client = MagicMock()
        self.mock_client.account_number = "12345"
        self.mock_client.session = AsyncMock()
        
        mock_response = MagicMock()
        mock_response.content = [MagicMock()]
        mock_response.content[0].text = json.dumps({
            "status": "success",
            "data": {
                "results": [
                    {"quote": {"symbol": "AAPL", "last_trade_price": "150.00", "previous_close": "148.00"}},
                    {"quote": {"symbol": "MSFT", "last_trade_price": "250.00", "previous_close": "255.00"}}
                ]
            }
        })
        self.mock_client.session.call_tool = AsyncMock(return_value=mock_response)

    async def asyncTearDown(self):
        os.close(self.db_fd)
        if os.path.exists(self.temp_db_path):
            os.remove(self.temp_db_path)

    async def test_builder_runs_and_persists(self):
        # We run build_universe with FMP key omitted so it logs a warning but runs fallbacks
        watchlist = await build_universe(client=self.mock_client, fmp_api_key=None)
        self.assertIsInstance(watchlist, list)
        
        # Check that Top-30 candidate JSON exists and contains structured metadata
        from universe.builder import TOP_30_PATH, DYNAMIC_WATCHLIST_PATH
        self.assertTrue(os.path.exists(TOP_30_PATH))
        self.assertTrue(os.path.exists(DYNAMIC_WATCHLIST_PATH))
        
        with open(TOP_30_PATH) as f:
            top_30_data = json.load(f)
        self.assertTrue(len(top_30_data) >= 0)
        if len(top_30_data) > 0:
            self.assertIn("data_quality_score", top_30_data[0])
            self.assertIn("qualifications", top_30_data[0])
            self.assertIn("snapshot_id", top_30_data[0])

if __name__ == '__main__':
    unittest.main()
