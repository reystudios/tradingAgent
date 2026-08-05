import asyncio
import json
import os
import sys

repo_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(os.path.join(repo_dir, "swing-trade-signal-engine"))

from src.data.robinhood_mcp_client import RobinhoodMCPClient

async def check():
    async with RobinhoodMCPClient() as client:
        print("Connected! Account:", client.account_number)
        res = await client.session.call_tool("get_equity_positions", {"account_number": client.account_number})
        print("RAW RESPONSE TEXT:")
        print(res.content[0].text)

if __name__ == "__main__":
    asyncio.run(check())
