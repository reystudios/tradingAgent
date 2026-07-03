"""
Dry-run options chain data source, backed by yfinance. No brokerage connection
or credentials required — mirrors how data/market_data_client.py provides a
Yahoo-Finance-backed dry-run path for equities in main.py.

yfinance's option_chain() exposes strike/bid/ask/impliedVolatility/openInterest/
volume but no greeks, so this module approximates delta via a standard
Black-Scholes N(d1) using only the stdlib (no scipy dependency). See
approximate_delta() for the exact formula and its assumptions.
"""

from __future__ import annotations

import datetime
import math
import sys
from dataclasses import dataclass
from typing import List

import yfinance as yf


@dataclass(frozen=True)
class OptionContractSnapshot:
    """A normalized options contract snapshot for one strike/expiration."""

    ticker: str
    expiration: str  # "YYYY-MM-DD"
    strike: float
    option_type: str  # "put" | "call"
    bid: float
    ask: float
    last_price: float
    implied_volatility: float
    open_interest: int
    volume: int
    in_the_money: bool
    underlying_price: float
    days_to_expiration: int
    approx_delta: float

    @property
    def mid_price(self) -> float:
        if self.bid > 0 and self.ask > 0:
            return round((self.bid + self.ask) / 2, 2)
        return round(self.last_price, 2)

    @property
    def bid_ask_spread_percent(self) -> float:
        if self.mid_price <= 0:
            return 999.0
        return round(((self.ask - self.bid) / self.mid_price) * 100, 2)


def _safe_float(value, default: float = 0.0) -> float:
    """Coerces a yfinance chain cell to float, treating NaN/None as `default`."""
    if value is None:
        return default
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(f) else f


def _safe_int(value, default: int = 0) -> int:
    return int(_safe_float(value, default))


def approximate_delta(
    underlying_price: float,
    strike: float,
    dte_days: int,
    implied_volatility: float,
    option_type: str,
) -> float:
    """
    Approximates |delta| via the Black-Scholes N(d1), assuming a ~0 risk-free
    rate — a reasonable simplification for short-dated (21-35 DTE) wheel
    strike selection, where the rate term is negligible relative to iv*sqrt(t).

        d1 = (ln(S/K) + 0.5 * iv^2 * t) / (iv * sqrt(t))
        delta_call = N(d1)
        delta_put  = N(d1) - 1   (magnitude reported for OTM-%-style selection)

    Uses math.erf for the normal CDF so no scipy dependency is required.
    """
    if underlying_price <= 0 or strike <= 0 or dte_days <= 0 or implied_volatility <= 0:
        return 0.0

    t = dte_days / 365.0
    iv_sqrt_t = implied_volatility * math.sqrt(t)
    if iv_sqrt_t == 0:
        return 0.0

    d1 = (math.log(underlying_price / strike) + 0.5 * implied_volatility**2 * t) / iv_sqrt_t
    n_d1 = 0.5 * (1 + math.erf(d1 / math.sqrt(2)))

    if option_type == "call":
        return round(n_d1, 4)
    return round(abs(n_d1 - 1), 4)


class OptionsDataClient:
    """Dry-run options chain data source, yfinance-backed."""

    async def get_chain(
        self, ticker: str, dte_min: int, dte_max: int
    ) -> List[OptionContractSnapshot]:
        """
        Fetch call/put contracts for `ticker` across expirations whose
        days-to-expiration falls within [dte_min, dte_max].
        """
        try:
            yf_ticker = yf.Ticker(ticker)
            expirations = yf_ticker.options
        except Exception as e:
            print(f"[OptionsDataClient] Error fetching expirations for {ticker}: {e}", file=sys.stderr)
            return []

        if not expirations:
            return []

        today = datetime.date.today()
        underlying_price = self._get_underlying_price(yf_ticker)
        if underlying_price <= 0:
            print(f"[OptionsDataClient] Could not determine underlying price for {ticker}.", file=sys.stderr)
            return []

        snapshots: List[OptionContractSnapshot] = []
        for expiration_str in expirations:
            try:
                expiration_date = datetime.date.fromisoformat(expiration_str)
            except ValueError:
                continue

            dte = (expiration_date - today).days
            if not (dte_min <= dte <= dte_max):
                continue

            try:
                chain = yf_ticker.option_chain(expiration_str)
            except Exception as e:
                print(f"[OptionsDataClient] Error fetching chain for {ticker} {expiration_str}: {e}", file=sys.stderr)
                continue

            snapshots.extend(
                self._rows_to_snapshots(ticker, expiration_str, dte, underlying_price, chain.puts, "put")
            )
            snapshots.extend(
                self._rows_to_snapshots(ticker, expiration_str, dte, underlying_price, chain.calls, "call")
            )

        return snapshots

    def _get_underlying_price(self, yf_ticker: "yf.Ticker") -> float:
        try:
            fast_info = yf_ticker.fast_info
            price = fast_info.get("lastPrice") or fast_info.get("last_price")
            if price:
                return float(price)
        except Exception:
            pass
        try:
            hist = yf_ticker.history(period="1d")
            if len(hist) > 0:
                return float(hist["Close"].iloc[-1])
        except Exception:
            pass
        return 0.0

    def _rows_to_snapshots(
        self,
        ticker: str,
        expiration: str,
        dte: int,
        underlying_price: float,
        df,
        option_type: str,
    ) -> List[OptionContractSnapshot]:
        snapshots: List[OptionContractSnapshot] = []
        for _, row in df.iterrows():
            iv = _safe_float(row.get("impliedVolatility"))
            strike = _safe_float(row.get("strike"))
            delta = approximate_delta(underlying_price, strike, dte, iv, option_type)
            snapshots.append(
                OptionContractSnapshot(
                    ticker=ticker,
                    expiration=expiration,
                    strike=strike,
                    option_type=option_type,
                    bid=_safe_float(row.get("bid")),
                    ask=_safe_float(row.get("ask")),
                    last_price=_safe_float(row.get("lastPrice")),
                    implied_volatility=iv,
                    open_interest=_safe_int(row.get("openInterest")),
                    volume=_safe_int(row.get("volume")),
                    in_the_money=bool(row.get("inTheMoney") or False),
                    underlying_price=underlying_price,
                    days_to_expiration=dte,
                    approx_delta=delta,
                )
            )
        return snapshots
