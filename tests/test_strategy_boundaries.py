import os
import sys
import unittest

class TestStrategyBoundaries(unittest.TestCase):
    def test_no_illegal_imports_in_strategies(self):
        """
        Enforce strict broker-strategy separation in CI:
        Files under src/strategies/ must not import Robinhood, MCP, src.execution,
        broker clients, or order submission helpers.
        """
        strategies_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "strategies")
        if not os.path.exists(strategies_dir):
            # Skip if directory does not exist yet (as Phase 6 is not started)
            return
            
        illegal_patterns = [
            "robinhood", "mcp", "execution", "execute_order", "execute_option_order", "broker"
        ]
        
        for root, _, files in os.walk(strategies_dir):
            for file in files:
                if file.endswith(".py"):
                    filepath = os.path.join(root, file)
                    with open(filepath, "r", encoding="utf-8") as f:
                        content = f.read()
                        # Check each line for import statements containing illegal terms
                        for line_num, line in enumerate(content.splitlines(), 1):
                            if "import" in line or "from" in line:
                                for pattern in illegal_patterns:
                                    if pattern in line.lower():
                                        self.fail(
                                            f"Illegal import '{pattern}' found in strategy file "
                                            f"{file}:{line_num}: '{line.strip()}'"
                                        )

if __name__ == '__main__':
    unittest.main()
