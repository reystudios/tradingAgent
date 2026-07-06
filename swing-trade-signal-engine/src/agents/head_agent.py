"""
Head Agent for Swing Trade Signal Engine.

This module orchestrates the trading research workflow:
1. Load account and screener configuration.
2. Pull or receive market data.
3. Calculate indicator snapshots.
4. Run long and short candidate scoring.
5. Apply risk management.
6. Produce human-reviewable trade plans.

Important:
    This agent generates signals and trade plans, which are fed into
    the Robinhood MCP client for automated trading execution on a dedicated
    Agentic Trading sub-account.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, List, Optional, Protocol


class TradeBias(str, Enum):
    """Supported directional trade biases."""

    LONG = "long"
    SHORT = "short"


@dataclass(frozen=True)
class AccountConfig:
    """Account-level risk settings."""

    account_balance: float = 1_000.00
    max_risk_percent: float = 0.02
    max_open_trades: int = 2
    # Caps how much of the account can go into a single position, independent of
    # stop-distance-based risk sizing below. Without this, a tight stop can size a
    # position up to a large fraction of the account even though the *stop-defined*
    # risk looks small — a gap or slippage on that position then risks far more than
    # intended. Default chosen for small accounts: at most 2 concurrent positions
    # (see max_open_trades) x 20% each leaves a 60%+ cash buffer at all times.
    max_position_percent: float = 0.20

    @property
    def max_dollar_risk(self) -> float:
        """Maximum dollar risk allowed per trade."""
        return self.account_balance * self.max_risk_percent

    @property
    def max_position_value(self) -> float:
        """Maximum dollars allowed in a single position, regardless of stop distance."""
        return self.account_balance * self.max_position_percent


@dataclass(frozen=True)
class ScreenerConfig:
    """Technical filter settings for candidate selection."""

    min_atr_percent: float = 4.0
    max_atr_percent: float = 5.0
    min_average_volume: int = 500_000
    max_sma_distance_percent: float = 10.0
    min_reward_to_risk: float = 1.5
    # Cash accounts cannot short-sell (sell shares they never bought) — only margin
    # accounts with short-selling approval can. Set False for cash accounts so
    # build_watchlist never generates a SHORT plan that the broker would reject.
    allow_short: bool = True
    # Stop-loss basis: ATR-scaled (True, default) vs. a flat percent of price
    # (False, the old behavior, kept as an opt-out). 3.0 chosen by
    # backtest/run_backtest.py --sweep atr_stop_multiplier=... over 13
    # curated tickers, 2023-2025: fixed-3% baseline was ~breakeven (+0.01R
    # expectancy, 33.8R max drawdown); 3.0x ATR: +0.19R expectancy, 10.7R max
    # drawdown, 96 trades, ~16-day avg hold — see CLAUDE.md "Shipped".
    # ATR-in-dollars is backed out of atr_percent — see
    # MarketSnapshot.atr_percent, always non-None by construction.
    use_atr_stops: bool = True
    atr_stop_multiplier: float = 3.0
    fixed_stop_percent: float = 0.03
    # Hard gate on new longs when the broader market (SPY) isn't in an uptrend
    # — see indicators/calculations.py's is_market_in_uptrend. Validated via
    # backtest/run_backtest.py --sweep use_regime_filter=True,False over the 13
    # curated tickers, 2023-2025: off gave +0.19R expectancy/10.7R max drawdown
    # (96 trades); on gave +0.17R/7.9R drawdown (83 trades) — chosen for the
    # ~26% drawdown cut given the small-account, avoid-blowups philosophy, even
    # though "off" edges it on raw expectancy. Distinct from `macro_context`,
    # which only nudges score and is never a hard gate.
    use_regime_filter: bool = True
    # RSI band treated as "constructive" (not overbought/oversold) for long
    # trend-strength scoring — see _has_long_trend_strength. Validated via
    # backtest/run_backtest.py --sweep rsi_upper_bound=70,75,80,85 over the 13
    # curated tickers, 2023-2025: 70 (old hardcoded default) gave +0.17R
    # expectancy/7.91R max drawdown/83 trades; 85 gave +0.22R/6.07R/93 trades —
    # strictly better on every metric (expectancy, win rate, drawdown, trade
    # count), unlike the ATR-stop/regime-filter sweeps which were tradeoffs.
    # "Overbought" isn't "about to reverse" in a real uptrend — see CLAUDE.md
    # "Shipped".
    rsi_lower_bound: float = 45.0
    rsi_upper_bound: float = 85.0

    def __post_init__(self) -> None:
        if self.atr_stop_multiplier <= 0:
            raise ValueError("atr_stop_multiplier must be > 0 (a non-positive stop distance divides by zero downstream)")
        if self.fixed_stop_percent <= 0:
            raise ValueError("fixed_stop_percent must be > 0 (a non-positive stop distance divides by zero downstream)")
        if self.rsi_lower_bound >= self.rsi_upper_bound:
            raise ValueError("rsi_lower_bound must be < rsi_upper_bound")


def regime_blocks_longs(use_regime_filter: bool, market_in_uptrend: Optional[bool]) -> bool:
    """
    The single source of truth for whether the regime filter is actually
    gating new longs right now — shared by build_watchlist (the real gate)
    and main.py's status display, so the two can never drift apart.
    """
    return use_regime_filter and market_in_uptrend is False


@dataclass(frozen=True)
class MarketSnapshot:
    """A normalized market data and indicator snapshot for one ticker."""

    ticker: str
    current_price: float
    average_volume: int
    atr_percent: float
    sma_20: Optional[float] = None
    sma_50: Optional[float] = None
    sma_200: Optional[float] = None
    rsi: Optional[float] = None
    relative_strength_vs_spy: Optional[float] = None
    relative_strength_vs_qqq: Optional[float] = None
    latest_volume: Optional[int] = None
    catalyst_note: Optional[str] = None


@dataclass(frozen=True)
class TradePlan:
    """A complete human-reviewable trade plan."""

    ticker: str
    bias: TradeBias
    entry_trigger: float
    stop_loss: float
    target_1: float
    target_2: Optional[float]
    shares: int
    max_dollar_risk: float
    risk_per_share: float
    reward_to_risk_target_1: float
    setup_score: float
    reason: str
    invalidation: str


class MarketDataProvider(Protocol):
    """Interface for market data providers."""

    def get_snapshots(self, tickers: Iterable[str]) -> List[MarketSnapshot]:
        """Return market snapshots for a ticker universe."""
        ...


class HeadAgent:
    """
    Main orchestrator for screening, scoring, and trade-plan generation.

    The HeadAgent is intentionally conservative. It rejects trades that do not
    meet liquidity, volatility, position-sizing, or reward-to-risk rules.
    """

    def __init__(
        self,
        account_config: Optional[AccountConfig] = None,
        screener_config: Optional[ScreenerConfig] = None,
    ) -> None:
        self.account_config = account_config or AccountConfig()
        self.screener_config = screener_config or ScreenerConfig()

    def build_watchlist(
        self,
        snapshots: List[MarketSnapshot],
        *,
        macro_context: Optional[str] = None,
        market_in_uptrend: Optional[bool] = None,
        limit: int = 5,
    ) -> List[TradePlan]:
        """
        Build a ranked watchlist of trade plans.

        Args:
            snapshots: Precomputed market snapshots for candidate tickers.
            macro_context: Optional macro note, such as "risk_off", "oil_shock",
                "ai_bubble_pressure", or "normal".
            market_in_uptrend: Whether the broader market (SPY) is itself in an
                uptrend — see indicators.calculations.is_market_in_uptrend.
                `None` means unknown/not supplied and never blocks anything
                (matches every other optional signal in this class); only
                blocks new longs when it's explicitly `False` *and*
                `screener_config.use_regime_filter` is enabled.
            limit: Maximum number of trade plans to return.

        Returns:
            Ranked trade plans that passed risk and setup filters.
        """
        candidates: List[TradePlan] = []
        blocks_longs = regime_blocks_longs(self.screener_config.use_regime_filter, market_in_uptrend)

        for snapshot in snapshots:
            if not self._passes_base_filters(snapshot):
                continue

            long_plan = None if blocks_longs else self._create_long_plan(snapshot, macro_context)
            short_plan = (
                self._create_short_plan(snapshot, macro_context)
                if self.screener_config.allow_short
                else None
            )

            for plan in [long_plan, short_plan]:
                if plan and self._passes_trade_rules(plan):
                    candidates.append(plan)

        return sorted(candidates, key=lambda plan: plan.setup_score, reverse=True)[:limit]

    def _passes_base_filters(self, snapshot: MarketSnapshot) -> bool:
        """Check volatility and liquidity rules."""
        config = self.screener_config

        if snapshot.current_price <= 0:
            return False

        if snapshot.average_volume < config.min_average_volume:
            return False

        if not (config.min_atr_percent <= snapshot.atr_percent <= config.max_atr_percent):
            return False

        return True

    def _create_long_plan(
        self,
        snapshot: MarketSnapshot,
        macro_context: Optional[str],
    ) -> Optional[TradePlan]:
        """Create a long setup when trend and structure support it."""
        if not self._has_long_trend_strength(snapshot):
            return None

        entry = round(snapshot.current_price * 1.01, 2)
        stop = round(snapshot.current_price - self._stop_distance(snapshot), 2)
        target_1 = round(entry + ((entry - stop) * 1.75), 2)
        target_2 = round(entry + ((entry - stop) * 2.5), 2)

        shares = self._calculate_position_size(entry, stop)
        if shares <= 0:
            return None

        score = self._score_long_setup(snapshot, macro_context)
        risk_per_share = abs(entry - stop)
        reward_to_risk = abs(target_1 - entry) / risk_per_share

        return TradePlan(
            ticker=snapshot.ticker,
            bias=TradeBias.LONG,
            entry_trigger=entry,
            stop_loss=stop,
            target_1=target_1,
            target_2=target_2,
            shares=shares,
            max_dollar_risk=self.account_config.max_dollar_risk,
            risk_per_share=round(risk_per_share, 2),
            reward_to_risk_target_1=round(reward_to_risk, 2),
            setup_score=round(score, 2),
            reason=(
                "Price shows early trend strength, liquidity is sufficient, "
                "ATR% is in the target range, and risk/reward is valid."
            ),
            invalidation="Price fails to hold above the trigger or loses VWAP/support.",
        )

    def _create_short_plan(
        self,
        snapshot: MarketSnapshot,
        macro_context: Optional[str],
    ) -> Optional[TradePlan]:
        """Create a short setup when weakness and macro context support it."""
        if not self._has_short_trend_weakness(snapshot, macro_context):
            return None

        entry = round(snapshot.current_price * 0.99, 2)
        stop = round(snapshot.current_price + self._stop_distance(snapshot), 2)
        target_1 = round(entry - ((stop - entry) * 1.75), 2)
        target_2 = round(entry - ((stop - entry) * 2.5), 2)

        shares = self._calculate_position_size(entry, stop)
        if shares <= 0:
            return None

        score = self._score_short_setup(snapshot, macro_context)
        risk_per_share = abs(stop - entry)
        reward_to_risk = abs(entry - target_1) / risk_per_share

        return TradePlan(
            ticker=snapshot.ticker,
            bias=TradeBias.SHORT,
            entry_trigger=entry,
            stop_loss=stop,
            target_1=target_1,
            target_2=target_2,
            shares=shares,
            max_dollar_risk=self.account_config.max_dollar_risk,
            risk_per_share=round(risk_per_share, 2),
            reward_to_risk_target_1=round(reward_to_risk, 2),
            setup_score=round(score, 2),
            reason=(
                "Ticker is liquid, ATR% is in the target range, and price action "
                "shows potential weakness suitable for a failed-bounce or breakdown setup."
            ),
            invalidation="Price reclaims VWAP/resistance and holds above the stop area.",
        )

    def _stop_distance(self, snapshot: MarketSnapshot) -> float:
        """
        Dollar distance from current price to the stop, before rounding/direction.
        ATR-scaled by default (atr_stop_multiplier x ATR-in-dollars, backed out of
        atr_percent since MarketSnapshot never stores a raw dollar ATR); falls back
        to a flat fixed_stop_percent of price when use_atr_stops is False.
        """
        config = self.screener_config
        if config.use_atr_stops:
            atr_dollar = snapshot.current_price * snapshot.atr_percent / 100
            return config.atr_stop_multiplier * atr_dollar
        return snapshot.current_price * config.fixed_stop_percent

    def _has_long_trend_strength(self, snapshot: MarketSnapshot) -> bool:
        """Basic long trend validation."""
        if snapshot.sma_20 is None:
            return False

        price_above_sma_20 = snapshot.current_price >= snapshot.sma_20
        rsi_constructive = (
            snapshot.rsi is None
            or self.screener_config.rsi_lower_bound <= snapshot.rsi <= self.screener_config.rsi_upper_bound
        )
        relative_strength_ok = (
            snapshot.relative_strength_vs_spy is None
            or snapshot.relative_strength_vs_spy > 0
        )

        return price_above_sma_20 and rsi_constructive and relative_strength_ok

    def _has_short_trend_weakness(
        self,
        snapshot: MarketSnapshot,
        macro_context: Optional[str],
    ) -> bool:
        """Basic short trend validation."""
        # A ticker that already qualifies as long-trend-strong can never also be
        # flagged short — risk_off_boost below is macro-only (no technical condition),
        # so without this guard a ticker could satisfy both and get simultaneous
        # opposing LONG and SHORT plans in the same run.
        if self._has_long_trend_strength(snapshot):
            return False

        below_sma_20 = snapshot.sma_20 is not None and snapshot.current_price < snapshot.sma_20
        below_sma_50 = snapshot.sma_50 is not None and snapshot.current_price < snapshot.sma_50
        weak_relative_strength = (
            snapshot.relative_strength_vs_spy is not None
            and snapshot.relative_strength_vs_spy < 0
        )
        risk_off_boost = macro_context in {
            "risk_off",
            "recession",
            "ai_bubble_pressure",
            "war_escalation",
        }

        return below_sma_20 or below_sma_50 or weak_relative_strength or risk_off_boost

    def _score_long_setup(
        self,
        snapshot: MarketSnapshot,
        macro_context: Optional[str],
    ) -> float:
        """Score long setup quality from 0 to 100."""
        score = 50.0

        if snapshot.sma_20 and snapshot.current_price > snapshot.sma_20:
            score += 10
        if snapshot.sma_50 and snapshot.current_price > snapshot.sma_50:
            score += 10
        if snapshot.relative_strength_vs_spy and snapshot.relative_strength_vs_spy > 0:
            score += 10
        if snapshot.latest_volume and snapshot.latest_volume > snapshot.average_volume:
            score += 10
        if macro_context in {"risk_on", "sector_tailwind"}:
            score += 10
        if macro_context in {"risk_off", "war_escalation", "recession"}:
            score -= 10

        return max(0.0, min(score, 100.0))

    def _score_short_setup(
        self,
        snapshot: MarketSnapshot,
        macro_context: Optional[str],
    ) -> float:
        """Score short setup quality from 0 to 100."""
        score = 50.0

        if snapshot.sma_20 and snapshot.current_price < snapshot.sma_20:
            score += 10
        if snapshot.sma_50 and snapshot.current_price < snapshot.sma_50:
            score += 10
        if snapshot.relative_strength_vs_spy and snapshot.relative_strength_vs_spy < 0:
            score += 10
        if snapshot.latest_volume and snapshot.latest_volume > snapshot.average_volume:
            score += 10
        if macro_context in {"risk_off", "recession", "ai_bubble_pressure", "war_escalation"}:
            score += 10
        if macro_context in {"risk_on", "sector_tailwind"}:
            score -= 10

        return max(0.0, min(score, 100.0))

    def _calculate_position_size(self, entry: float, stop: float) -> int:
        """
        Calculate share size as the smaller of two independent caps:
          1. Stop-distance risk: shares such that a stop-out loses at most max_dollar_risk.
          2. Position concentration: shares such that the position never exceeds
             max_position_value, regardless of how tight the stop is. (1) alone can size
             a tight-stop trade into a large fraction of the account; (2) is what actually
             bounds the damage from a gap or slippage past the stop.
        """
        risk_per_share = abs(entry - stop)
        if risk_per_share <= 0 or entry <= 0:
            return 0

        shares_by_risk = int(self.account_config.max_dollar_risk // risk_per_share)
        shares_by_position_cap = int(self.account_config.max_position_value // entry)
        return max(0, min(shares_by_risk, shares_by_position_cap))

    def _passes_trade_rules(self, plan: TradePlan) -> bool:
        """Reject trades that fail final risk/reward rules."""
        if plan.shares <= 0:
            return False

        if plan.risk_per_share <= 0:
            return False

        if plan.reward_to_risk_target_1 < self.screener_config.min_reward_to_risk:
            return False

        estimated_risk = plan.shares * plan.risk_per_share
        if estimated_risk > self.account_config.max_dollar_risk:
            return False

        return True


def demo() -> None:
    """Run a small local demo using mocked market snapshots."""
    snapshots = [
        MarketSnapshot(
            ticker="SMCI",
            current_price=41.64,
            average_volume=49_000_000,
            atr_percent=4.6,
            sma_20=43.10,
            sma_50=45.50,
            sma_200=38.20,
            rsi=42,
            relative_strength_vs_spy=-2.4,
            latest_volume=52_000_000,
            catalyst_note="AI capex and recession-risk short candidate.",
        ),
        MarketSnapshot(
            ticker="USO",
            current_price=78.50,
            average_volume=5_000_000,
            atr_percent=4.2,
            sma_20=76.80,
            sma_50=74.25,
            sma_200=72.10,
            rsi=61,
            relative_strength_vs_spy=3.2,
            latest_volume=7_000_000,
            catalyst_note="Oil shock / geopolitical escalation long candidate.",
        ),
    ]

    agent = HeadAgent()
    watchlist = agent.build_watchlist(snapshots, macro_context="war_escalation")

    for plan in watchlist:
        print("=" * 72)
        print(f"Ticker: {plan.ticker}")
        print(f"Bias: {plan.bias.value}")
        print(f"Entry Trigger: ${plan.entry_trigger}")
        print(f"Stop Loss: ${plan.stop_loss}")
        print(f"Target 1: ${plan.target_1}")
        print(f"Target 2: ${plan.target_2}")
        print(f"Shares: {plan.shares}")
        print(f"Risk/Share: ${plan.risk_per_share}")
        print(f"Reward/Risk to T1: {plan.reward_to_risk_target_1}R")
        print(f"Setup Score: {plan.setup_score}/100")
        print(f"Reason: {plan.reason}")
        print(f"Invalidation: {plan.invalidation}")


if __name__ == "__main__":
    demo()
