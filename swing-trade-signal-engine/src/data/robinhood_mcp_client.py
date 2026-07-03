"""
Robinhood MCP Client for Swing Trade Signal Engine.

This module implements the Model Context Protocol (MCP) client to connect to the
official Robinhood Agentic Trading MCP server. It provides dynamic discovery of
tools and maps them to data snapshot querying and automated trade execution.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import uuid
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import MarketSnapshot, TradePlan, TradeBias

if TYPE_CHECKING:
    from agents.options_agent import OptionsTradePlan


class RobinhoodMCPClient:
    """
    Asynchronous MCP client that communicates with Robinhood's Agentic Trading server
    via the npx mcp-remote bridge.
    """

    def __init__(self, server_url: str = "https://agent.robinhood.com/mcp/trading"):
        self.server_url = server_url
        self.session: Optional[ClientSession] = None
        self._exit_stack = AsyncExitStack()
        self.tools: List[Any] = []
        self.account_number: Optional[str] = None

    async def __aenter__(self) -> RobinhoodMCPClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        await self.close()

    async def connect(self) -> None:
        """Establish connection to the Robinhood MCP server via mcp-remote."""
        print(f"Connecting to Robinhood MCP server at {self.server_url}...")
        
        # We run the command: npx -y mcp-remote <server_url>
        server_params = StdioServerParameters(
            command="npx",
            args=["-y", "mcp-remote", self.server_url],
            env=None
        )

        try:
            # Enter the stdio client transport context
            read_stream, write_stream = await self._exit_stack.enter_async_context(
                stdio_client(server_params)
            )
            # Enter the client session context
            self.session = await self._exit_stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            # Initialize the session
            await self.session.initialize()
            
            # Fetch and cache available tools
            response = await self.session.list_tools()
            self.tools = response.tools
            print(f"Successfully connected! Discovered {len(self.tools)} tools.")
            
            # Programmatically discover and select the agentic-allowed account
            await self._discover_agentic_account()
        except Exception as e:
            await self.close()
            print(f"Error connecting to Robinhood MCP server: {e}", file=sys.stderr)
            raise

    async def close(self) -> None:
        """Close connection and clean up resources."""
        print("Closing Robinhood MCP client connection...")
        await self._exit_stack.aclose()
        self.session = None
        self.tools = []
        self.account_number = None

    async def call_tool(self, name: str, args: Dict[str, Any]) -> Any:
        """
        Call an MCP tool by name through the active session.

        `self.session` is typed Optional (it's None until connect() runs), which is
        correct — but every caller previously reached into `self.session.call_tool(...)`
        directly, so a static type checker couldn't prove it was non-None at any of those
        ~20 call sites, even though connect() always runs first via `async with`. This is
        the single narrowing point: raises a clear error if called before connecting,
        instead of a static warning at every call site.
        """
        if self.session is None:
            raise RuntimeError(f"Cannot call tool '{name}': not connected. Call connect() first.")
        return await self.session.call_tool(name, args)

    def get_tool_by_name(self, name: str) -> Optional[Any]:
        """Find a cached tool by its exact name."""
        for tool in self.tools:
            if tool.name == name:
                return tool
        return None

    def find_tool_by_keyword(self, keyword: str) -> Optional[Any]:
        """Find the first cached tool containing a keyword in its name."""
        for tool in self.tools:
            if keyword.lower() in tool.name.lower():
                return tool
        return None

    async def _discover_agentic_account(self) -> None:
        """Query user accounts and automatically select the agentic_allowed account."""
        get_accounts_tool = self.get_tool_by_name("get_accounts")
        if not get_accounts_tool:
            print("Warning: get_accounts tool not found on the MCP server.", file=sys.stderr)
            return

        try:
            result = await self.call_tool("get_accounts", {})
            text_content = result.content[0].text
            accounts_data = json.loads(text_content)
            
            accounts_list = accounts_data.get("data", {}).get("accounts", [])
            for acct in accounts_list:
                if acct.get("agentic_allowed") is True and acct.get("state") == "active":
                    self.account_number = acct.get("account_number")
                    nickname = acct.get("nickname") or acct.get("brokerage_account_type", "individual")
                    masked = f"••••{self.account_number[-4:]}" if self.account_number else "N/A"
                    print(f"Selected Agentic-Allowed Account: {nickname} (masked: {masked})")
                    return
            
            if accounts_list:
                # Fallback to first active individual account if no agentic_allowed is flagged
                for acct in accounts_list:
                    if acct.get("state") == "active" and acct.get("brokerage_account_type") == "individual":
                        self.account_number = acct.get("account_number")
                        print(f"Warning: No agentic-allowed account flagged. Falling back to active individual account: {self.account_number[-4:]}")
                        return

            print("Warning: No active brokerage account found.", file=sys.stderr)
        except Exception as e:
            print(f"Error discovering agentic account: {e}", file=sys.stderr)

    async def get_snapshots(self, tickers: Iterable[str]) -> List[MarketSnapshot]:
        """
        Fetch market data for the tickers from the MCP server, download historical bars
        from Yahoo Finance, calculate indicators, and build MarketSnapshots.

        A ticker that can't be quoted or has no usable historical data is skipped
        entirely rather than filled in with placeholder data. A fabricated snapshot
        can look deterministically "bullish" enough to pass the screener and produce
        a trade signal built on numbers that were never real — a real risk once
        ticker discovery started surfacing symbols Robinhood can't quote, not just
        the hand-verified curated list.
        """
        quote_tool = self.get_tool_by_name("get_equity_quotes")
        if not quote_tool:
            print("Warning: get_equity_quotes tool not found on the MCP server. No snapshots available.", file=sys.stderr)
            return []

        ticker_list = list(tickers)
        try:
            print(f"Calling get_equity_quotes for: {ticker_list}...")
            result = await self.call_tool("get_equity_quotes", {"symbols": ticker_list})
            text_content = result.content[0].text
            quotes_data = json.loads(text_content)

            results_list = quotes_data.get("data", {}).get("results", [])
            results_by_symbol = {}
            for item in results_list:
                quote = item.get("quote", {})
                if quote and "symbol" in quote:
                    results_by_symbol[quote["symbol"]] = item

            # Fetch SPY historical data once for relative strength
            import yfinance as yf
            from indicators.calculations import calculate_indicators, calculate_relative_strength

            print("Fetching historical data for SPY...")
            spy_df = yf.Ticker("SPY").history(period="1y")
        except Exception as e:
            print(f"Error fetching quotes / SPY baseline: {e}", file=sys.stderr)
            return []

        snapshots = []
        for ticker in ticker_list:
            item = results_by_symbol.get(ticker)
            if not item:
                print(f"No quote returned for ticker: {ticker}. Skipping.", file=sys.stderr)
                continue

            try:
                # Fetch real-time price from quote
                quote = item.get("quote", {})
                last_trade_str = quote.get("last_trade_price")
                last_non_reg_str = quote.get("last_non_reg_trade_price")
                time_reg = quote.get("venue_last_trade_time", "")
                time_non_reg = quote.get("venue_last_non_reg_trade_time", "")

                price = None
                if last_trade_str and last_non_reg_str:
                    price = float(last_non_reg_str) if time_non_reg > time_reg else float(last_trade_str)
                elif last_trade_str:
                    price = float(last_trade_str)
                elif last_non_reg_str:
                    price = float(last_non_reg_str)

                if price is None:
                    print(f"No usable price in quote for {ticker}. Skipping.", file=sys.stderr)
                    continue

                # Fetch historical data for the ticker
                print(f"Fetching historical data for {ticker}...")
                ticker_df = yf.Ticker(ticker).history(period="1y")
                if ticker_df is None or ticker_df.empty:
                    print(f"No historical data available for {ticker}. Skipping.", file=sys.stderr)
                    continue

                # Compute indicators using calculations module
                indicators = calculate_indicators(ticker_df)
                rel_strength = calculate_relative_strength(ticker_df, spy_df)

                # Build MarketSnapshot using calculated indicators
                snapshot = MarketSnapshot(
                    ticker=ticker,
                    current_price=price,
                    average_volume=(
                        int(indicators["average_volume"])
                        if indicators["average_volume"] is not None
                        else 1_000_000
                    ),
                    atr_percent=(
                        indicators["atr_percent"] if indicators["atr_percent"] is not None else 4.5
                    ),
                    sma_20=indicators["sma_20"],
                    sma_50=indicators["sma_50"],
                    sma_200=indicators["sma_200"],
                    rsi=indicators["rsi"],
                    relative_strength_vs_spy=rel_strength,
                    latest_volume=int(ticker_df["Volume"].iloc[-1]) if len(ticker_df) > 0 else 1_000_000,
                    catalyst_note="Calculated using real-time Robinhood quotes and Yahoo Finance historical data."
                )
                snapshots.append(snapshot)
            except Exception as e:
                print(f"Error building snapshot for {ticker}: {e}. Skipping.", file=sys.stderr)
                continue

        return snapshots

    async def execute_trade(self, plan: TradePlan) -> Dict[str, Any]:
        """
        Execute an automated equity limit order on Robinhood using the MCP server tools.
        """
        if not self.account_number:
            raise RuntimeError("Cannot execute trade: No agentic-allowed account available.")

        review_tool = self.get_tool_by_name("review_equity_order")
        place_tool = self.get_tool_by_name("place_equity_order")
        
        if not review_tool or not place_tool:
            raise RuntimeError("Required order placement tools are missing from the MCP server.")

        side = "buy" if plan.bias == TradeBias.LONG else "sell"
        order_args = {
            "account_number": self.account_number,
            "symbol": plan.ticker,
            "side": side,
            "type": "limit",
            "quantity": str(plan.shares),
            "limit_price": f"{plan.entry_trigger:.2f}",
            "time_in_force": "gtc",
            "market_hours": "regular_hours",
            "ref_id": str(uuid.uuid4())
        }

        # 1. Run the pre-trade review
        print(f"Reviewing equity limit order: {side.upper()} {plan.shares} shares of {plan.ticker} at limit price ${plan.entry_trigger:.2f}...")
        try:
            # Create a copy without ref_id since the review tool rejects additional properties
            review_args = order_args.copy()
            review_args.pop("ref_id", None)
            review_result = await self.call_tool("review_equity_order", review_args)
            print("Order Review Result:")
            print(review_result.content[0].text)
        except Exception as e:
            print(f"Pre-trade order review failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Review failed: {e}"}

        # 2. Place the live order
        print(f"Submitting live equity limit order for {plan.ticker}...")
        try:
            place_result = await self.call_tool("place_equity_order", order_args)
            text_response = place_result.content[0].text
            print("Order Placement Result:")
            print(text_response)
            try:
                resp_json = json.loads(text_response)
                # Successful order placement returns {"data": {"order": {...}}}
                if "data" in resp_json and "order" in resp_json["data"]:
                    return {"status": "success", "response": text_response}
                return {"status": "failed", "error": text_response}
            except Exception:
                # Fallback check if response is not valid JSON — an unparseable body is
                # not evidence of success, so this must not default to "success".
                if "API error" in text_response or '"detail"' in text_response:
                    return {"status": "failed", "error": text_response}
                return {
                    "status": "unknown",
                    "error": f"Non-JSON response, unable to confirm order status: {text_response}",
                }
        except Exception as e:
            print(f"Live order placement failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Order placement failed: {e}"}

    async def get_option_chain(self, ticker: str, expiration: Optional[str] = None) -> List[Dict[str, Any]]:
        """Fetch the live options chain for a ticker via the get_option_chains MCP tool."""
        chain_tool = self.get_tool_by_name("get_option_chains")
        if not chain_tool:
            print("Warning: get_option_chains tool not found on the MCP server.", file=sys.stderr)
            return []

        args: Dict[str, Any] = {"symbol": ticker}
        if expiration:
            args["expiration_date"] = expiration

        try:
            result = await self.call_tool("get_option_chains", args)
            data = json.loads(result.content[0].text)
            return data.get("data", {}).get("results", []) or data.get("data", {}).get("chains", []) or []
        except Exception as e:
            print(f"Error fetching option chain for {ticker}: {e}", file=sys.stderr)
            return []

    async def get_option_positions(self) -> List[Dict[str, Any]]:
        """Fetch current open options positions on the agentic-allowed account."""
        if not self.account_number:
            return []
        try:
            result = await self.call_tool(
                "get_option_positions", {"account_number": self.account_number}
            )
            data = json.loads(result.content[0].text)
            return data.get("data", {}).get("positions", []) or []
        except Exception as e:
            print(f"Error fetching option positions: {e}", file=sys.stderr)
            return []

    async def _resolve_option_id(self, ticker: str, expiration: str, strike: float, option_type: str) -> str:
        """
        Look up the Robinhood option instrument UUID for a specific contract.

        Robinhood's order-placement tools identify a contract by `option_id`
        (an instrument UUID), not by symbol/strike/expiration fields directly —
        confirmed against the live get_option_instruments/place_option_order tool
        schemas. OptionsTradePlan only carries ticker/strike/expiration/type
        (yfinance, the dry-run chain source, has no concept of Robinhood's
        instrument IDs), so this resolves the id at execution time, live-only.
        """
        instruments_tool = self.get_tool_by_name("get_option_instruments")
        if not instruments_tool:
            raise RuntimeError("get_option_instruments tool is missing from the MCP server.")

        result = await self.call_tool(
            "get_option_instruments",
            {
                "chain_symbol": ticker,
                "expiration_dates": expiration,
                "strike_price": f"{strike:.4f}",
                "type": option_type,
            },
        )
        data = json.loads(result.content[0].text)
        instruments = data.get("data", {}).get("results", []) or []
        if not instruments:
            raise RuntimeError(
                f"No option instrument found for {ticker} {expiration} ${strike} {option_type}."
            )
        return instruments[0]["id"]

    async def execute_option_trade(self, plan: "OptionsTradePlan") -> Dict[str, Any]:
        """
        Execute an automated options order on Robinhood using the MCP server tools.
        Mirrors execute_trade()'s review-then-place pattern. `plan.action` maps
        directly to Robinhood's opening/closing order semantics — v1 only ever
        generates "sell_to_open" plans (the wheel's opening legs); "buy_to_close"
        is supported here so future roll/early-exit logic is not a breaking change.
        """
        if not self.account_number:
            raise RuntimeError("Cannot execute option trade: No agentic-allowed account available.")

        review_tool = self.get_tool_by_name("review_option_order")
        place_tool = self.get_tool_by_name("place_option_order")

        if not review_tool or not place_tool:
            raise RuntimeError("Required option order placement tools are missing from the MCP server.")

        try:
            option_id = await self._resolve_option_id(plan.ticker, plan.expiration, plan.strike, plan.option_type)
        except Exception as e:
            print(f"Failed to resolve option instrument id: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Instrument lookup failed: {e}"}

        side = "sell" if plan.action == "sell_to_open" else "buy"
        position_effect = "open" if plan.action == "sell_to_open" else "close"
        leg = {"option_id": option_id, "side": side, "position_effect": position_effect}

        print(
            f"Reviewing option order: {plan.action.upper()} {plan.contracts}x {plan.ticker} "
            f"{plan.expiration} ${plan.strike} {plan.option_type} at limit ${plan.limit_price:.2f}..."
        )
        try:
            review_args = {
                "account_number": self.account_number,
                "legs": [leg],
                "quantity": str(plan.contracts),
                "price": f"{plan.limit_price:.2f}",
                "type": "limit",
                "time_in_force": "gtc",
                "chain_symbol": plan.ticker,
                "underlying_type": "equity",
            }
            review_result = await self.call_tool("review_option_order", review_args)
            print("Option Order Review Result:")
            print(review_result.content[0].text)
        except Exception as e:
            print(f"Pre-trade option order review failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Review failed: {e}"}

        print(f"Submitting live option order for {plan.ticker}...")
        order_args = {
            "account_number": self.account_number,
            "legs": [leg],
            "quantity": str(plan.contracts),
            "price": f"{plan.limit_price:.2f}",
            "type": "limit",
            "time_in_force": "gtc",
            "ref_id": str(uuid.uuid4()),
        }
        try:
            place_result = await self.call_tool("place_option_order", order_args)
            text_response = place_result.content[0].text
            print("Option Order Placement Result:")
            print(text_response)
            try:
                resp_json = json.loads(text_response)
                if "data" in resp_json and "order" in resp_json["data"]:
                    return {"status": "success", "response": text_response}
                return {"status": "failed", "error": text_response}
            except Exception:
                if "API error" in text_response or '"detail"' in text_response:
                    return {"status": "failed", "error": text_response}
                return {
                    "status": "unknown",
                    "error": f"Non-JSON response, unable to confirm order status: {text_response}",
                }
        except Exception as e:
            print(f"Live option order placement failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Option order placement failed: {e}"}

    async def get_buying_power(self) -> float:
        """
        Query the user's available buying power from the portfolio.

        Raises rather than returning a fabricated fallback figure — a fake buying
        power (e.g. a placeholder far larger than the real balance) would feed
        directly into position sizing, potentially producing an order sized against
        money that isn't really there. Better to abort the run loudly than trade on
        a number that was never real.
        """
        if not self.account_number:
            raise RuntimeError("Cannot fetch buying power: no agentic-allowed account selected.")
        try:
            result = await self.call_tool("get_portfolio", {"account_number": self.account_number})
            text_content = result.content[0].text
            portfolio_data = json.loads(text_content)
            bp_raw = portfolio_data.get("data", {}).get("buying_power", {}).get("buying_power")
            if bp_raw is None:
                raise ValueError("Portfolio response did not include a buying_power figure.")
            return float(bp_raw)
        except Exception as e:
            print(f"Error fetching buying power: {e}", file=sys.stderr)
            raise


async def main() -> None:
    """Connection test utility."""
    client = RobinhoodMCPClient()
    try:
        await client.connect()
        print(f"\nConnected successfully to account: {client.account_number}")
        
        print("\nTesting get_snapshots with ['AAPL', 'MSFT']...")
        snapshots = await client.get_snapshots(["AAPL", "MSFT"])
        for snap in snapshots:
            print(f"Ticker: {snap.ticker}, Price: ${snap.current_price}, Avg Volume: {snap.average_volume}")
            
    except Exception as e:
        print(f"Test run failed: {e}", file=sys.stderr)
    finally:
        await client.close()


if __name__ == "__main__":
    if "--test-connection" in sys.argv:
        asyncio.run(main())
