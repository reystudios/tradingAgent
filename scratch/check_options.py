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
        positions = await client.get_option_positions()
        print("OPEN OPTIONS POSITIONS:")
        print(json.dumps(positions, indent=2))

if __name__ == "__main__":
    asyncio.run(check())
