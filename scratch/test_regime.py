import sys
import os

repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.join(repo_dir, "swing-trade-signal-engine"))
sys.path.append(os.path.join(repo_dir, "swing-trade-signal-engine", "src"))

from src.regime_classifier import classify_regime, get_trading_config

def test():
    print("Classifying regime...")
    res = classify_regime()
    print("Type of result:", type(res))
    print("Result:", res)
    print("Getting config...")
    cfg = get_trading_config(res)
    print("Config:", cfg)

if __name__ == "__main__":
    test()
