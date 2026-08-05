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
        res = await client.session.call_tool("get_portfolio", {"account_number": client.account_number})
        data = json.loads(res.content[0].text)
        print("PORTFOLIO DATA:")
        print(json.dumps(data, indent=2))
        
        res_cash = await client.session.call_tool("get_cash_balances", {"account_number": client.account_number})
        data_cash = json.loads(res_cash.content[0].text)
        print("CASH BALANCES:")
        print(json.dumps(data_cash, indent=2))

if __name__ == "__main__":
    asyncio.run(check())
