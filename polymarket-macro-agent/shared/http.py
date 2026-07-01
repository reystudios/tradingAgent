"""
Central HTTP helper.

One place to make outbound calls so TLS behaviour is consistent and auditable.

SECURITY: certificate verification is ON by default. The only way to disable it is the
MACRO_INSECURE_SSL env var, intended solely for development behind a TLS-intercepting
corporate/sandbox proxy whose root CA isn't in the trust store. It must never be set in
a real deployment — this code moves real money. When set, we log a loud warning.
"""
from __future__ import annotations

import logging
import os

import httpx

log = logging.getLogger(__name__)

_INSECURE = os.getenv("MACRO_INSECURE_SSL", "").lower() in ("1", "true", "yes")
if _INSECURE:
    log.warning("MACRO_INSECURE_SSL is set — TLS verification DISABLED. Dev/sandbox only!")
    try:  # silence the noisy per-request warning in this mode
        import warnings
        warnings.filterwarnings("ignore", message="Unverified HTTPS request")
    except Exception:  # noqa: BLE001
        pass


def verify() -> bool:
    return not _INSECURE


def get(url: str, **kwargs) -> httpx.Response:
    kwargs.setdefault("verify", verify())
    kwargs.setdefault("timeout", 15)
    kwargs.setdefault("follow_redirects", True)
    return httpx.get(url, **kwargs)


def yfinance_session():
    """A session for yfinance that honours the insecure flag; None uses the default."""
    if not _INSECURE:
        return None
    try:
        from curl_cffi import requests as cffi
        return cffi.Session(verify=False, impersonate="chrome")
    except Exception:  # noqa: BLE001
        return None
