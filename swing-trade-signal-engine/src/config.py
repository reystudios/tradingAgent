from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from enum import Enum

from dotenv import load_dotenv

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from agents.head_agent import AccountConfig, ScreenerConfig

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(REPO_ROOT, ".env"))


def load_account_config() -> AccountConfig:
    return AccountConfig(
        account_balance=float(os.getenv("ACCOUNT_BALANCE", "500")),
        max_risk_percent=float(os.getenv("MAX_RISK_PERCENT", "0.02")),
        max_open_trades=int(os.getenv("MAX_OPEN_TRADES", "2")),
        max_position_percent=float(os.getenv("MAX_POSITION_PERCENT", "0.20")),
    )


def load_screener_config() -> ScreenerConfig:
    return ScreenerConfig(
        min_atr_percent=float(os.getenv("MIN_ATR_PERCENT", "3.0")),
        max_atr_percent=float(os.getenv("MAX_ATR_PERCENT", "6.5")),
        min_average_volume=int(os.getenv("MIN_AVERAGE_VOLUME", "500000")),
        min_reward_to_risk=float(os.getenv("MIN_REWARD_TO_RISK", "1.5")),
        allow_short=os.getenv("ALLOW_SHORT_SELLING", "true").lower() == "true",
        use_atr_stops=os.getenv("USE_ATR_STOPS", "true").lower() == "true",
        atr_stop_multiplier=float(os.getenv("ATR_STOP_MULTIPLIER", "3.0")),
        fixed_stop_percent=float(os.getenv("FIXED_STOP_PERCENT", "0.03")),
        use_regime_filter=os.getenv("USE_REGIME_FILTER", "true").lower() == "true",
        rsi_lower_bound=float(os.getenv("RSI_LOWER_BOUND", "45.0")),
        rsi_upper_bound=float(os.getenv("RSI_UPPER_BOUND", "85.0")),
    )


ROBINHOOD_MCP_URL: str = os.getenv("ROBINHOOD_MCP_URL", "https://agent.robinhood.com/mcp/trading")

# --- Execution mode (system-wide dry-run gate) ---
# "dry_run" (default) or "live". Every strategy's order placement routes through
# execution.order_gateway.OrderGateway, which reads this value.
TRADING_MODE: str = os.getenv("TRADING_MODE", "dry_run")


class AccountMode(str, Enum):
    """
    Orthogonal to TradingMode: TRADING_MODE only matters when ACCOUNT_MODE is
    REAL. Under ACCOUNT_MODE=PAPER every fill mutates a persisted simulated
    portfolio regardless of TRADING_MODE -- there is no "paper + dry_run =
    don't touch the ledger" fourth mode.
    """

    REAL = "real"
    PAPER = "paper"


def get_account_mode() -> AccountMode:
    """Reads ACCOUNT_MODE from the environment, defaulting to real. Fails closed."""
    raw = os.getenv("ACCOUNT_MODE", "real").strip().lower()
    try:
        return AccountMode(raw)
    except ValueError:
        raise ValueError(
            f"Invalid ACCOUNT_MODE={raw!r}. Must be 'real' or 'paper'. "
            "Refusing to guess — fix the environment variable."
        )


# Paper trading mode: a persisted simulated portfolio, decoupled from the real
# Robinhood account balance. See execution/paper_portfolio.py.
PAPER_STARTING_BALANCE: float = float(os.getenv("PAPER_STARTING_BALANCE", "500"))
# A relative override (e.g. the .env default "output/paper_portfolio.json") is
# resolved against REPO_ROOT, not cwd -- every scheduled job and main.py's
# documented CLI usage both run with cwd=src/, so a bare relative path would
# otherwise silently land in src/output/ instead of the repo's real output/.
PAPER_PORTFOLIO_PATH: str = os.path.join(
    REPO_ROOT, os.getenv("PAPER_PORTFOLIO_PATH", os.path.join("output", "paper_portfolio.json"))
)
# Tracked open positions for main.py's paper-mode automated exit management
# (execution/position_state.py) -- kept separate from the real-mode
# positions_state.json (not shared) so real and paper tracked positions can
# never cross-contaminate if both modes are ever exercised on the same
# machine (e.g. a manual --live real-mode check while ACCOUNT_MODE=paper is
# the scheduled default).
PAPER_POSITIONS_STATE_PATH: str = os.path.join(
    REPO_ROOT, os.getenv("PAPER_POSITIONS_STATE_PATH", os.path.join("output", "paper_positions_state.json"))
)
# synthetic_wheel.py's paper-mode simulation of a resting GTC limit order --
# see execution/paper_pending_orders.py. The wheel's own stop-loss/profit
# target is recomputed fresh each run from PaperPortfolio's avg_cost (mirrors
# the real wheel's use of Robinhood's average_buy_price) so, unlike the swing
# engine, no separate stop/target tracking file is needed here -- only the
# "is there a resting order and has price reached it yet" state.
PAPER_WHEEL_ORDERS_PATH: str = os.path.join(
    REPO_ROOT, os.getenv("PAPER_WHEEL_ORDERS_PATH", os.path.join("output", "paper_wheel_orders.json"))
)

# Emergency stop: if this file exists, scheduler.dispatch skips every spawn without
# even evaluating the registry. `touch` it to halt everything; delete it to resume.
# A relative override (e.g. the .env default "output/KILL_SWITCH") is resolved
# against REPO_ROOT, not cwd -- every scheduled job (launchd's WorkingDirectory,
# process_runner.py's subprocess cwd) runs with cwd=src/, so a bare relative
# path would silently check src/output/KILL_SWITCH instead of the repo's real
# output/ dir where a human would actually touch the file.
KILL_SWITCH_PATH: str = os.path.join(
    REPO_ROOT, os.getenv("KILL_SWITCH_PATH", os.path.join("output", "KILL_SWITCH"))
)

# --- Economic/earnings calendar ---
# Earnings dates: Finnhub (free tier covers this).
FINNHUB_API_KEY: str = os.getenv("FINNHUB_API_KEY", "")
# Macro economic events (CPI, NFP, GDP, PCE, etc.): FRED (St. Louis Fed), free,
# no paid tier. Finnhub's own economic-calendar endpoint is premium-only as of
# this writing (confirmed via live 403), so FRED is the primary source here.
FRED_API_KEY: str = os.getenv("FRED_API_KEY", "")

# If True, options_agent filters out any CSP/CC contract whose expiration crosses a
# known earnings date for that ticker (avoids selling premium into IV-crush/gap risk).
BLOCK_OPTIONS_THROUGH_EARNINGS: bool = os.getenv("BLOCK_OPTIONS_THROUGH_EARNINGS", "true").lower() == "true"

# If True, dispatch.py skips spawning new equity swing entries on days with a known
# high-impact macro event (CPI, FOMC, NFP, etc). Default False: the user does not want
# to systematically miss the large moves these events can produce; events are logged
# either way for visibility.
BLOCK_EQUITY_ON_HIGH_IMPACT_DAYS: bool = os.getenv("BLOCK_EQUITY_ON_HIGH_IMPACT_DAYS", "false").lower() == "true"


@dataclass(frozen=True)
class OptionsConfig:
    """Wheel-strategy strike/expiry selection and risk settings."""

    min_dte: int = 21
    max_dte: int = 35
    target_put_delta: float = 0.30
    target_call_delta: float = 0.30
    max_contracts_per_position: int = 1
    max_concurrent_option_positions: int = 3
    max_options_allocation_percent: float = 0.20
    min_open_interest: int = 100
    max_bid_ask_spread_percent: float = 15.0
    earnings_blackout_days: int = 3


def load_options_config() -> OptionsConfig:
    return OptionsConfig(
        min_dte=int(os.getenv("OPTIONS_MIN_DTE", "21")),
        max_dte=int(os.getenv("OPTIONS_MAX_DTE", "35")),
        target_put_delta=float(os.getenv("OPTIONS_TARGET_PUT_DELTA", "0.30")),
        target_call_delta=float(os.getenv("OPTIONS_TARGET_CALL_DELTA", "0.30")),
        max_contracts_per_position=int(os.getenv("OPTIONS_MAX_CONTRACTS", "1")),
        max_concurrent_option_positions=int(os.getenv("OPTIONS_MAX_CONCURRENT_POSITIONS", "3")),
        max_options_allocation_percent=float(os.getenv("OPTIONS_MAX_ALLOCATION_PERCENT", "0.20")),
        min_open_interest=int(os.getenv("OPTIONS_MIN_OPEN_INTEREST", "100")),
        max_bid_ask_spread_percent=float(os.getenv("OPTIONS_MAX_SPREAD_PERCENT", "15.0")),
        earnings_blackout_days=int(os.getenv("OPTIONS_EARNINGS_BLACKOUT_DAYS", "3")),
    )


@dataclass(frozen=True)
class DirectionalOptionsConfig:
    """
    Long call/put (buy_to_open) strike/expiry selection and risk settings —
    the discovery-driven directional-options evaluation, distinct from the
    OptionsConfig wheel (which sells premium and needs collateral this
    account doesn't have). Advisory only today: DirectionalOptionsAgent never
    places an order, see discover_and_evaluate.py.

    target_call_delta/target_put_delta default to 0.40 (more ATM-ish than the
    wheel's 0.30 selling target) as an initial, NOT sweep-validated guess —
    unlike every other tunable in this repo, there's no historical options
    chain data to backtest against, so this is pending observation from a
    dry-run track record rather than a validated default.

    max_risk_percent is deliberately its OWN field, not AccountConfig's
    equity max_risk_percent (2%) -- a long option's max loss is the premium
    paid, capped by construction (no stop-slippage risk the way equity has),
    so a bigger share of the account can reasonably go into one defined-risk
    bet than into an equity position with an uncertain worst case. At a
    small account (~$300), 2% ($6) is smaller than almost any real contract's
    100-share-multiplier cost, so every pick would be skipped; 30% gives
    real headroom to actually size a position during this initial
    data-gathering period. Like the deltas above, this is a starting point
    the user chose to avoid "always skipped," not a validated number --
    revisit once there's a track record.
    """

    min_dte: int = 21
    max_dte: int = 35
    target_call_delta: float = 0.40
    target_put_delta: float = 0.40
    max_contracts_per_position: int = 1
    max_risk_percent: float = 0.30
    min_open_interest: int = 100
    max_bid_ask_spread_percent: float = 15.0
    earnings_blackout_days: int = 3
    block_through_earnings: bool = True


def load_directional_options_config() -> DirectionalOptionsConfig:
    return DirectionalOptionsConfig(
        min_dte=int(os.getenv("DIRECTIONAL_OPTIONS_MIN_DTE", "21")),
        max_dte=int(os.getenv("DIRECTIONAL_OPTIONS_MAX_DTE", "35")),
        target_call_delta=float(os.getenv("DIRECTIONAL_OPTIONS_TARGET_CALL_DELTA", "0.40")),
        target_put_delta=float(os.getenv("DIRECTIONAL_OPTIONS_TARGET_PUT_DELTA", "0.40")),
        max_contracts_per_position=int(os.getenv("DIRECTIONAL_OPTIONS_MAX_CONTRACTS", "1")),
        max_risk_percent=float(os.getenv("DIRECTIONAL_OPTIONS_MAX_RISK_PERCENT", "0.30")),
        min_open_interest=int(os.getenv("DIRECTIONAL_OPTIONS_MIN_OPEN_INTEREST", "100")),
        max_bid_ask_spread_percent=float(os.getenv("DIRECTIONAL_OPTIONS_MAX_SPREAD_PERCENT", "15.0")),
        earnings_blackout_days=int(os.getenv("DIRECTIONAL_OPTIONS_EARNINGS_BLACKOUT_DAYS", "3")),
        block_through_earnings=os.getenv("DIRECTIONAL_OPTIONS_BLOCK_THROUGH_EARNINGS", "true").lower() == "true",
    )


@dataclass(frozen=True)
class DiscoveryConfig:
    """Fresh-each-run ticker discovery bounds — see data/ticker_discovery.py."""

    min_price: float = 1.0
    max_price: float = 75.0
    min_volume: int = 3_000_000
    max_tickers: int = 10
    earnings_within_days: int = 7


def load_discovery_config() -> DiscoveryConfig:
    return DiscoveryConfig(
        min_price=float(os.getenv("DISCOVERY_MIN_PRICE", "1.0")),
        max_price=float(os.getenv("DISCOVERY_MAX_PRICE", "75.0")),
        min_volume=int(os.getenv("DISCOVERY_MIN_VOLUME", "3000000")),
        max_tickers=int(os.getenv("DISCOVERY_MAX_TICKERS", "10")),
        earnings_within_days=int(os.getenv("DISCOVERY_EARNINGS_WITHIN_DAYS", "7")),
    )
