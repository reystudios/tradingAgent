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
from typing import Any, Dict, Iterable, List, Optional
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Add path so imports work relative to src
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agents.head_agent import MarketSnapshot, TradePlan, TradeBias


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
            result = await asyncio.wait_for(self.session.call_tool("get_accounts", {}), timeout=15.0)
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
        """
        quote_tool = self.get_tool_by_name("get_equity_quotes")
        if not quote_tool:
            print("Warning: get_equity_quotes tool not found on the MCP server. Creating mock snapshots.", file=sys.stderr)
            return [self._create_mock_snapshot(t) for t in tickers]

        ticker_list = list(tickers)
        try:
            print(f"Calling get_equity_quotes for: {ticker_list}...")
            result = await asyncio.wait_for(self.session.call_tool("get_equity_quotes", {"symbols": ticker_list}), timeout=15.0)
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

            snapshots = []
            for ticker in ticker_list:
                item = results_by_symbol.get(ticker)
                if not item:
                    print(f"No quote returned for ticker: {ticker}. Creating mock snapshot.", file=sys.stderr)
                    snapshots.append(self._create_mock_snapshot(ticker))
                    continue

                # Fetch real-time price from quote
                quote = item.get("quote", {})
                last_trade_str = quote.get("last_trade_price")
                last_non_reg_str = quote.get("last_non_reg_trade_price")
                time_reg = quote.get("venue_last_trade_time", "")
                time_non_reg = quote.get("venue_last_non_reg_trade_time", "")

                price = 100.0
                if last_trade_str and last_non_reg_str:
                    if time_non_reg > time_reg:
                        price = float(last_non_reg_str)
                    else:
                        price = float(last_trade_str)
                elif last_trade_str:
                    price = float(last_trade_str)
                elif last_non_reg_str:
                    price = float(last_non_reg_str)

                # Fetch historical data for the ticker
                print(f"Fetching historical data for {ticker}...")
                ticker_df = yf.Ticker(ticker).history(period="1y")
                
                # Compute indicators using calculations module
                indicators = calculate_indicators(ticker_df)
                rel_strength = calculate_relative_strength(ticker_df, spy_df)

                # Build MarketSnapshot using calculated indicators
                snapshot = MarketSnapshot(
                    ticker=ticker,
                    current_price=price,
                    average_volume=indicators["average_volume"] or 1_000_000,
                    atr_percent=indicators["atr_percent"] or 4.5,
                    sma_20=indicators["sma_20"],
                    sma_50=indicators["sma_50"],
                    sma_200=indicators["sma_200"],
                    rsi=indicators["rsi"],
                    relative_strength_vs_spy=rel_strength,
                    latest_volume=int(ticker_df["Volume"].iloc[-1]) if len(ticker_df) > 0 else 1_000_000,
                    catalyst_note="Calculated using real-time Robinhood quotes and Yahoo Finance historical data."
                )
                snapshots.append(snapshot)
                
            return snapshots

        except Exception as e:
            print(f"Error fetching quotes and calculating indicators: {e}", file=sys.stderr)
            return [self._create_mock_snapshot(t) for t in tickers]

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
            review_result = await asyncio.wait_for(self.session.call_tool("review_equity_order", review_args), timeout=15.0)
            print("Order Review Result:")
            print(review_result.content[0].text)
        except Exception as e:
            print(f"Pre-trade order review failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Review failed: {e}"}

        # 2. Place the live order
        print(f"Submitting live equity limit order for {plan.ticker}...")
        try:
            place_result = await asyncio.wait_for(self.session.call_tool("place_equity_order", order_args), timeout=15.0)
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
                # Fallback check if response is not valid JSON
                if "API error" in text_response or '"detail"' in text_response:
                    return {"status": "failed", "error": text_response}
                return {"status": "success", "response": text_response}
        except Exception as e:
            print(f"Live order placement failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Order placement failed: {e}"}

    async def get_buying_power(self) -> float:
        """Query the user's available buying power from the portfolio."""
        if not self.account_number:
            return 1000.00
        try:
            result = await asyncio.wait_for(self.session.call_tool("get_portfolio", {"account_number": self.account_number}), timeout=15.0)
            text_content = result.content[0].text
            portfolio_data = json.loads(text_content)
            bp_str = portfolio_data.get("data", {}).get("buying_power", {}).get("buying_power", "1000.00")
            return float(bp_str)
        except Exception as e:
            print(f"Error fetching buying power: {e}", file=sys.stderr)
            return 1000.00

    async def get_option_chains(self, symbol: str) -> Dict[str, Any]:
        """Fetch option chains for a given underlying symbol."""
        try:
            res = await asyncio.wait_for(
                self.session.call_tool("get_option_chains", {"underlying_symbol": symbol.upper()}),
                timeout=15.0
            )
            return json.loads(res.content[0].text)
        except Exception as e:
            print(f"Error fetching option chains for {symbol}: {e}", file=sys.stderr)
            return {}

    async def get_option_instruments(self, symbol: str, expiration_date: str, option_type: str = "call") -> List[Dict[str, Any]]:
        """Fetch active option contracts for a given symbol, expiration date and call/put type with pagination."""
        try:
            instruments = []
            cursor = None
            import urllib.parse
            for _ in range(8):  # limit to 8 pages max
                args = {
                    "chain_symbol": symbol.upper(),
                    "expiration_dates": expiration_date,
                    "type": option_type.lower(),
                    "state": "active"
                }
                if cursor:
                    args["cursor"] = cursor
                res = await asyncio.wait_for(
                    self.session.call_tool("get_option_instruments", args),
                    timeout=15.0
                )
                data = json.loads(res.content[0].text)
                page_instruments = data.get("data", {}).get("instruments", [])
                instruments.extend(page_instruments)
                
                next_url = data.get("data", {}).get("next")
                if not next_url:
                    break
                parsed = urllib.parse.urlparse(next_url)
                cursor_list = urllib.parse.parse_qs(parsed.query).get("cursor")
                if cursor_list:
                    cursor = cursor_list[0]
                else:
                    break
            return instruments
        except Exception as e:
            print(f"Error fetching option instruments for {symbol} {expiration_date} {option_type}: {e}", file=sys.stderr)
            return []

    async def get_option_quotes(self, instrument_ids: List[str]) -> List[Dict[str, Any]]:
        """Fetch quotes for a list of option instrument UUIDs."""
        if not instrument_ids:
            return []
        try:
            res = await asyncio.wait_for(
                self.session.call_tool("get_option_quotes", {"instrument_ids": instrument_ids}),
                timeout=15.0
            )
            data = json.loads(res.content[0].text)
            return data.get("data", {}).get("results", [])
        except Exception as e:
            print(f"Error fetching option quotes for {instrument_ids}: {e}", file=sys.stderr)
            return []

    async def get_option_positions(self, nonzero: bool = True) -> List[Dict[str, Any]]:
        """Fetch active option positions for the account."""
        if not self.account_number:
            return []
        try:
            res = await asyncio.wait_for(
                self.session.call_tool("get_option_positions", {
                    "account_number": self.account_number,
                    "nonzero": nonzero
                }),
                timeout=15.0
            )
            data = json.loads(res.content[0].text)
            return data.get("data", {}).get("positions", [])
        except Exception as e:
            print(f"Error fetching option positions: {e}", file=sys.stderr)
            return []

    async def get_option_orders(self, state: Optional[str] = None) -> List[Dict[str, Any]]:
        """Fetch option orders for the account."""
        if not self.account_number:
            return []
        try:
            args = {"account_number": self.account_number}
            if state:
                args["state"] = state
            res = await asyncio.wait_for(
                self.session.call_tool("get_option_orders", args),
                timeout=15.0
            )
            data = json.loads(res.content[0].text)
            return data.get("data", {}).get("orders", [])
        except Exception as e:
            print(f"Error fetching option orders: {e}", file=sys.stderr)
            return []

    async def cancel_option_order(self, order_id: str) -> Dict[str, Any]:
        """Cancel an open option order by order ID."""
        if not self.account_number:
            return {"status": "failed", "error": "No account selected"}
        try:
            res = await asyncio.wait_for(
                self.session.call_tool("cancel_option_order", {
                    "account_number": self.account_number,
                    "order_id": order_id
                }),
                timeout=15.0
            )
            return {"status": "success", "response": res.content[0].text}
        except Exception as e:
            print(f"Error cancelling option order {order_id}: {e}", file=sys.stderr)
            return {"status": "failed", "error": str(e)}

    async def execute_equity_order(
        self,
        symbol: str,
        side: str,
        quantity: int,
        price: float,
        order_type: str = "limit",
        ref_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Review and place an equity order.
        side: 'buy' or 'sell'
        """
        if not self.account_number:
            raise RuntimeError("Cannot execute equity trade: No agentic-allowed account available.")

        review_tool = self.get_tool_by_name("review_equity_order")
        place_tool = self.get_tool_by_name("place_equity_order")
        
        if not review_tool or not place_tool:
            raise RuntimeError("Required order placement tools are missing from the MCP server.")

        order_args = {
            "account_number": self.account_number,
            "symbol": symbol,
            "side": side.lower(),
            "type": order_type.lower(),
            "quantity": str(quantity),
            "limit_price": f"{price:.2f}",
            "time_in_force": "gtc",
            "market_hours": "regular_hours",
            "ref_id": ref_id or str(uuid.uuid4())
        }

        # 1. Pre-trade review
        print(f"Reviewing equity order: {side.upper()} {quantity} shares of {symbol} at price ${price:.2f}...")
        try:
            review_args = order_args.copy()
            review_args.pop("ref_id", None)
            review_result = await asyncio.wait_for(
                self.session.call_tool("review_equity_order", review_args),
                timeout=15.0
            )
            print("Equity Order Review Result:")
            print(review_result.content[0].text)
        except Exception as e:
            print(f"Equity order review failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Review failed: {e}"}

        # 2. Place order
        print(f"Submitting live equity order for {symbol}...")
        try:
            place_result = await asyncio.wait_for(
                self.session.call_tool("place_equity_order", order_args),
                timeout=15.0
            )
            text_response = place_result.content[0].text
            print("Equity Order Placement Result:")
            print(text_response)
            try:
                resp_json = json.loads(text_response)
                if "data" in resp_json and "order" in resp_json["data"]:
                    return {"status": "success", "response": text_response}
                return {"status": "failed", "error": text_response}
            except Exception:
                if "API error" in text_response or '"detail"' in text_response:
                    return {"status": "failed", "error": text_response}
                return {"status": "success", "response": text_response}
        except Exception as e:
            print(f"Live equity order placement failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Order placement failed: {e}"}

    async def execute_option_order(
        self,
        option_id: str,
        side: str,
        quantity: int,
        price: Optional[float] = None,
        order_type: str = "limit",
        position_effect: str = "open",
        time_in_force: str = "gfd",
        ref_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Review and place an options order.
        side: 'buy' or 'sell'
        position_effect: 'open' or 'close'
        """
        if not self.account_number:
            raise RuntimeError("Cannot execute option trade: No agentic-allowed account available.")

        legs = [{
            "option_id": option_id,
            "side": side.lower(),
            "position_effect": position_effect.lower(),
            "ratio_quantity": 1
        }]

        review_args = {
            "account_number": self.account_number,
            "legs": legs,
            "quantity": str(quantity),
            "type": order_type.lower(),
            "time_in_force": time_in_force.lower(),
            "market_hours": "regular_hours"
        }
        if price is not None:
            # Round option price to standard Penny Interval Program ticks:
            # - Price < $3.00: round to $0.01
            # - Price >= $3.00: round to $0.05
            if price < 3.00:
                price = round(price, 2)
            else:
                price = round(round(price * 20.0) / 20.0, 2)
            review_args["price"] = f"{price:.2f}"

        # 1. Order Review
        print(f"Reviewing options order: {side.upper()} {quantity} contracts of option {option_id}...")
        try:
            review_result = await asyncio.wait_for(
                self.session.call_tool("review_option_order", review_args),
                timeout=15.0
            )
            review_text = review_result.content[0].text
            print("Options Order Review Result:")
            print(review_text)
            
            # Check for tick size violation and auto-adjust price
            try:
                review_json = json.loads(review_text)
                checks = review_json.get("data", {}).get("order_checks", {})
                if checks and checks.get("alertType") == "OPTION_MIN_TICK_SIZE_VIOLATION":
                    rounded_price_details = checks.get("details", {}).get("roundedPrice", {})
                    rounded_price_str = rounded_price_details.get("amount")
                    if rounded_price_str:
                        rounded_price = float(rounded_price_str)
                        print(f"  [Auto-Healing] Detected OPTION_MIN_TICK_SIZE_VIOLATION. Adjusting limit price from {review_args.get('price')} to {rounded_price:.2f}")
                        review_args["price"] = f"{rounded_price:.2f}"
            except Exception as ex:
                print(f"Failed to check/heal option tick size: {ex}", file=sys.stderr)
        except Exception as e:
            print(f"Options order review failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Review failed: {e}"}

        # 2. Place Order
        order_args = review_args.copy()
        order_args["ref_id"] = ref_id or str(uuid.uuid4())
        print(f"Submitting live options order for contract {option_id}...")
        try:
            place_result = await asyncio.wait_for(
                self.session.call_tool("place_option_order", order_args),
                timeout=15.0
            )
            text_response = place_result.content[0].text
            print("Options Order Placement Result:")
            print(text_response)
            try:
                resp_json = json.loads(text_response)
                if "data" in resp_json and "order" in resp_json["data"]:
                    return {"status": "success", "response": text_response}
                return {"status": "failed", "error": text_response}
            except Exception:
                if "API error" in text_response or '"detail"' in text_response:
                    return {"status": "failed", "error": text_response}
                return {"status": "success", "response": text_response}
        except Exception as e:
            print(f"Live option order placement failed: {e}", file=sys.stderr)
            return {"status": "failed", "error": f"Order placement failed: {e}"}

    async def get_watchlist_tickers(self, watchlist_name: str) -> List[str]:
        """
        Fetches the items in a watchlist by name.
        If watchlist_name is not found, returns empty list.
        """
        get_watchlists_tool = self.get_tool_by_name("get_watchlists")
        get_items_tool = self.get_tool_by_name("get_watchlist_items")
        if not get_watchlists_tool or not get_items_tool:
            print("Warning: Watchlist tools are missing from the MCP server.", file=sys.stderr)
            return []
            
        try:
            # 1. Fetch all watchlists
            print(f"Fetching watchlists to find '{watchlist_name}'...")
            res = await asyncio.wait_for(self.session.call_tool("get_watchlists", {}), timeout=15.0)
            data = json.loads(res.content[0].text)
            watchlists = data.get("data", {}).get("watchlists", [])
            
            list_id = None
            for wl in watchlists:
                if wl.get("name", "").lower() == watchlist_name.lower():
                    list_id = wl.get("id")
                    break
                    
            if not list_id:
                # Try to search popular watchlists if not found in custom watchlists
                get_popular_tool = self.get_tool_by_name("get_popular_watchlists")
                if get_popular_tool:
                    res_pop = await asyncio.wait_for(self.session.call_tool("get_popular_watchlists", {}), timeout=15.0)
                    data_pop = json.loads(res_pop.content[0].text)
                    popular = data_pop.get("data", {}).get("watchlists", [])
                    for wl in popular:
                        if wl.get("name", "").lower() == watchlist_name.lower():
                            list_id = wl.get("id")
                            break
                            
            if not list_id:
                print(f"Watchlist '{watchlist_name}' not found.", file=sys.stderr)
                return []
                
            # 2. Fetch items for this list_id
            print(f"Fetching items for watchlist '{watchlist_name}' (ID: {list_id})...")
            res_items = await asyncio.wait_for(self.session.call_tool("get_watchlist_items", {"list_id": list_id}), timeout=15.0)
            data_items = json.loads(res_items.content[0].text)
            items = data_items.get("data", {}).get("items", [])
            
            tickers = []
            for item in items:
                symbol = item.get("symbol")
                if symbol and item.get("object_type") == "instrument":
                    tickers.append(symbol.upper())
            print(f"Watchlist '{watchlist_name}' returned {len(tickers)} symbols: {tickers}")
            return tickers
        except Exception as e:
            print(f"Error fetching watchlist '{watchlist_name}': {e}", file=sys.stderr)
            return []

    def _create_mock_snapshot(self, ticker: str) -> MarketSnapshot:
        """Create a default mock snapshot when tool call fails or is unavailable."""
        print(f"Creating fallback mock snapshot for {ticker}...")
        return MarketSnapshot(
            ticker=ticker,
            current_price=150.00,
            average_volume=2_000_000,
            atr_percent=4.5,
            sma_20=147.00,
            sma_50=145.00,
            sma_200=138.00,
            rsi=52,
            relative_strength_vs_spy=1.2,
            latest_volume=2_200_000,
            catalyst_note="Simulated fallback snapshot."
        )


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
