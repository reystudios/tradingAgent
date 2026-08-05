import os
import json
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from gate.pdt_tracker import get_rolling_day_trade_count, record_day_trade

class TestPDT(unittest.TestCase):
    
    def setUp(self):
        repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.pdt_path = os.path.join(repo_dir, "state", "day_trades.jsonl")
        
        # Backup existing
        self.backup = None
        if os.path.exists(self.pdt_path):
            with open(self.pdt_path, "r") as f:
                self.backup = f.read()
            os.remove(self.pdt_path)

    def tearDown(self):
        if os.path.exists(self.pdt_path):
            os.remove(self.pdt_path)
        if self.backup is not None:
            with open(self.pdt_path, "w") as f:
                f.write(self.backup)

    def test_pdt_tracker(self):
        # 1. Starts at 0
        self.assertEqual(get_rolling_day_trade_count(), 0)
        
        # 2. Record one
        record_day_trade("SOFI")
        self.assertEqual(get_rolling_day_trade_count(), 1)
        
        # 3. Add an old record (6 days ago) and a recent one (2 days ago)
        ny_tz = ZoneInfo("America/New_York")
        now = datetime.now(ny_tz)
        
        r1 = {"ts": (now - timedelta(days=6)).isoformat(), "symbol": "AAPL"}
        r2 = {"ts": (now - timedelta(days=2)).isoformat(), "symbol": "MSFT"}
        
        with open(self.pdt_path, "a") as f:
            f.write(json.dumps(r1) + "\n")
            f.write(json.dumps(r2) + "\n")
            
        # Total rolling should be 2 (SOFI now, MSFT 2 days ago; AAPL is excluded)
        self.assertEqual(get_rolling_day_trade_count(), 2)

if __name__ == '__main__':
    unittest.main()
