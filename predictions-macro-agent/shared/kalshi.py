"""
Kalshi API integration (NEW).

Encapsulates public and private Kalshi Trade API v2 REST operations:
  - RSA-PSS request signing for private endpoints (using the cryptography package)
  - Public market fetching & order book retrieval
  - Private limit order placement & balance query
  - Graceful keyless degradation to support offline dry-runs
"""
from __future__ import annotations

import base64
import time
import logging
import uuid
import config

log = logging.getLogger(__name__)


def get_base_url() -> str:
    """Kalshi REST host (recommended endpoints per docs.kalshi.com/getting_started/api_environments).

    Note the demo host is `.co`, not `.com`, and credentials are NOT shared across
    environments. The `/trade-api/v2` prefix is carried by each request path, not here."""
    return ("https://external-api.demo.kalshi.co" if config.KALSHI_USE_DEMO
            else "https://external-api.kalshi.com")


def get_private_key() -> str:
    if config.KALSHI_PRIVATE_KEY:
        return config.KALSHI_PRIVATE_KEY
    if config.KALSHI_PRIVATE_KEY_PATH:
        try:
            with open(config.KALSHI_PRIVATE_KEY_PATH, "r") as f:
                return f.read()
        except Exception as e:
            log.warning("[kalshi] failed to read private key from path %s: %s",
                        config.KALSHI_PRIVATE_KEY_PATH, e)
    return ""


def sign_request(method: str, path: str, body: str = "") -> tuple[str, str] | None:
    pkey_pem = get_private_key()
    if not config.KALSHI_KEY_ID or not pkey_pem:
        return None

    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        from cryptography.hazmat.primitives import serialization

        # Load PEM private key
        pkey = serialization.load_pem_private_key(
            pkey_pem.encode('utf-8') if isinstance(pkey_pem, str) else pkey_pem,
            password=None
        )
        timestamp = str(int(time.time() * 1000))
        message = timestamp + method + path + body
        
        signature = pkey.sign(
            message.encode('utf-8'),
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.MAX_LENGTH
            ),
            hashes.SHA256()
        )
        signature_b64 = base64.b64encode(signature).decode('utf-8')
        return signature_b64, timestamp
    except Exception as e:
        log.warning("[kalshi] failed to sign request: %s", e)
        return None


# Kalshi throttles with 429 and (per the rate-limits docs) sends no Retry-After header —
# the guidance is simply to apply exponential backoff. Token buckets refill continuously,
# so a short escalating sleep is enough for our low request volume.
_MAX_RETRIES = 3
_BACKOFF_BASE_SECONDS = 0.5


def _request(method: str, path: str, params: dict = None, json_data: dict = None, auth_required: bool = False) -> dict | None:
    from shared import http
    import json

    base_url = get_base_url()
    url = f"{base_url}{path}"
    body_str = json.dumps(json_data) if json_data else ""

    backoff = _BACKOFF_BASE_SECONDS
    for attempt in range(_MAX_RETRIES + 1):
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "kalshi-macro-agent/0.1",
        }
        if auth_required:
            # Re-sign every attempt: the signature commits to a fresh millisecond timestamp.
            signed = sign_request(method, path, body_str)
            if not signed:
                return None
            sig, ts = signed
            headers.update({
                "KALSHI-ACCESS-KEY": config.KALSHI_KEY_ID,
                "KALSHI-ACCESS-SIGNATURE": sig,
                "KALSHI-ACCESS-TIMESTAMP": ts,
                "API-KEY": config.KALSHI_KEY_ID,
                "API-SIGNATURE": sig,
                "API-TIMESTAMP": ts,
            })

        try:
            if method == "GET":
                resp = http.get(url, headers=headers, params=params)
            elif method == "POST":
                resp = http.post(url, headers=headers, json=json_data)
            else:
                return None

            if resp.status_code == 429 and attempt < _MAX_RETRIES:
                log.warning("[kalshi] 429 rate-limited on %s; backing off %.1fs", path, backoff)
                time.sleep(backoff)
                backoff *= 2
                continue

            if resp.status_code >= 400:
                log.warning("[kalshi] request failed (%s): %s", resp.status_code, resp.text)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            log.warning("[kalshi] %s request to %s failed: %s", method, path, e)
            return None
    return None


def fetch_markets(limit: int = 200, status: str = "open", series_ticker: str | None = None) -> list[dict]:
    """Fetch up to `limit` markets, following Kalshi's cursor pagination.

    The API caps page size at 100 and returns a `cursor` for the next page (empty when
    exhausted), so we page until we have `limit` markets or run out. Pass `series_ticker` to
    target one series (e.g. "KXGOLDW") — the global market list is dominated by tens of
    thousands of sports markets, so untargeted fetches never surface macro/price markets."""
    out: list[dict] = []
    cursor: str | None = None
    while len(out) < limit:
        params = {"status": status, "limit": min(100, limit - len(out))}
        if series_ticker:
            params["series_ticker"] = series_ticker
        if cursor:
            params["cursor"] = cursor
        data = _request("GET", "/trade-api/v2/markets", params=params)
        if not data:
            break
        batch = data.get("markets", [])
        out.extend(batch)
        cursor = data.get("cursor") or ""
        if not cursor or not batch:
            break
    return out[:limit]


def fetch_market_details(ticker: str) -> dict | None:
    data = _request("GET", f"/trade-api/v2/markets/{ticker}")
    return data.get("market", {}) if data else None


def fetch_orderbook(ticker: str) -> dict | None:
    data = _request("GET", f"/trade-api/v2/markets/{ticker}/orderbook")
    return data.get("orderbook_fp", {}) if data else None


def place_order(ticker: str, side: str, action: str, amount_usd: float, price_dollars: float,
                time_in_force: str | None = None) -> dict | None:
    """Place a limit order via Kalshi's unified order endpoint.

    Body shape per the create-order v2 reference (POST /portfolio/events/orders):
      - `side`:  "bid" = buy YES, "ask" = SELL YES. Taking the NO outcome is a YES-sell,
                 so we send "ask" for a NO position. `action` is kept for signature
                 compatibility but unused — bid/ask fully encodes our (always-long) side.
      - `price`: FixedPointDollars string, always YES-DENOMINATED (it's the YES-book price
                 for both bid and ask). `price_dollars` here is the price of the outcome we
                 want to buy, so the NO case is converted to its YES price (1 - no_price).
      - `count`: FixedPointCount string, 0-2 decimals (fractional contracts allowed).
      - `time_in_force`: defaults to config.KALSHI_TIME_IN_FORCE (immediate_or_cancel).
      - `self_trade_prevention_type`: value from the v2 spec.
    """
    if price_dollars <= 0:
        return None

    is_yes = side.lower() == "yes"
    is_buy = action.lower() != "sell"
    # book side: bid = buy YES / sell NO; ask = sell YES / buy NO. So we buy or CLOSE (sell) a
    # position on either outcome. `price` stays YES-denominated below.
    order_side = "bid" if (is_yes == is_buy) else "ask"

    # `price` is quoted on the YES book for BOTH sides. Buying NO == selling YES at
    # (1 - no_price), so convert the NO outcome's price to its YES-denominated equivalent.
    yes_price = price_dollars if is_yes else round(1.0 - price_dollars, 4)
    if not 0.0 < yes_price < 1.0:
        return None

    # Fixed-point contract count (2 dp). Floor so total cost never exceeds the stake. Each
    # contract of the outcome we're buying costs `price_dollars` (the outcome's own price).
    count = int((amount_usd / price_dollars) * 100) / 100.0
    if count < 0.01:
        log.warning("[kalshi] bet amount $%s too small for price $%s", amount_usd, price_dollars)
        return None

    payload = {
        "ticker": ticker,
        "side": order_side,
        "count": f"{count:.2f}",
        "price": f"{yes_price:.4f}",
        "time_in_force": time_in_force or config.KALSHI_TIME_IN_FORCE,
        "self_trade_prevention_type": "taker_at_cross",
        "client_order_id": str(uuid.uuid4()),
    }

    return _request("POST", "/trade-api/v2/portfolio/events/orders",
                    json_data=payload, auth_required=True)


def fetch_candlesticks(ticker: str, lookback_days: int = 30, period_interval: int = 1440,
                       series_ticker: str | None = None) -> list[dict]:
    """Historical price candlesticks for a market (default: daily bars over `lookback_days`).

    Recent candles live in the LIVE tier, keyed by series ticker:
      GET /series/{series}/markets/{ticker}/candlesticks
    Older candles (past Kalshi's ~3-month cutoff) move to the historical tier, keyed by
    ticker only:
      GET /historical/markets/{ticker}/candlesticks
    Kalshi series tickers are the market ticker's prefix before the first '-', so we can
    derive it when not supplied. `period_interval` ∈ {1 (min), 60 (hour), 1440 (day)}.
    Returns the raw candlestick dicts (empty list on any failure)."""
    end_ts = int(time.time())
    start_ts = end_ts - max(1, lookback_days) * 86400
    params = {"start_ts": start_ts, "end_ts": end_ts, "period_interval": period_interval}

    series = series_ticker or (ticker.split("-", 1)[0] if "-" in ticker else ticker)
    data = _request("GET", f"/trade-api/v2/series/{series}/markets/{ticker}/candlesticks",
                    params=params)
    candles = data.get("candlesticks", []) if data else []
    if not candles:
        data = _request("GET", f"/trade-api/v2/historical/markets/{ticker}/candlesticks",
                        params=params)
        candles = data.get("candlesticks", []) if data else []
    return candles


def get_balance() -> float | None:
    data = _request("GET", "/trade-api/v2/portfolio/balance", auth_required=True)
    if not data:
        return None
    val = data.get("balance") or data.get("balance_cents")
    if val is None:
        return None
    try:
        if isinstance(val, int) or (isinstance(val, str) and val.isdigit()):
            return float(val) / 100.0
        return float(val)
    except (ValueError, TypeError):
        return None
