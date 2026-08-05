import asyncio
import json
import os
import sys

repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.join(repo_dir, "swing-trade-signal-engine"))

from src.data.robinhood_mcp_client import RobinhoodMCPClient

async def check():
    async with RobinhoodMCPClient() as client:
        print("Connected!")
        orders = await client.get_option_orders()
        # Filter for active orders (state in ['placed', 'unconfirmed', 'partially_filled', 'confirmed'])
        active_orders = [o for o in orders if o.get("state") in ["placed", "unconfirmed", "partially_filled", "confirmed"]]
        print("ACTIVE OPTION ORDERS:")
        print(json.dumps(active_orders, indent=2))

if __name__ == "__main__":
    asyncio.run(check())
