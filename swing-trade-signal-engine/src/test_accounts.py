import asyncio
import json
import os
import sys

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from data.robinhood_mcp_client import RobinhoodMCPClient

async def main():
    async with RobinhoodMCPClient() as client:
        print("Fetching all accounts...")
        res = await client.session.call_tool("get_accounts", {})
        data = json.loads(res.content[0].text)
        print(json.dumps(data, indent=2))

if __name__ == "__main__":
    asyncio.run(main())
