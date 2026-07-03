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


def _os_trust_context():
    """An SSL context that verifies against the OS trust store (Windows/macOS/Linux) instead
    of certifi's bundle. This keeps verification ON while trusting CAs that only live in the
    system store — e.g. a TLS-intercepting antivirus/proxy (Avast, Zscaler, corporate MITM)
    whose root cert Windows trusts but certifi doesn't. Returns None if truststore is absent."""
    try:
        import ssl
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:  # noqa: BLE001
        return None


# Verification target for httpx: False when explicitly insecure; otherwise the OS trust store
# (via truststore) when available, else certifi's default (verify=True).
_VERIFY = False if _INSECURE else (_os_trust_context() or True)


def verify():
    """The `verify` value passed to httpx (bool or an ssl.SSLContext)."""
    return _VERIFY


def get(url: str, **kwargs) -> httpx.Response:
    kwargs.setdefault("verify", _VERIFY)
    kwargs.setdefault("timeout", 15)
    kwargs.setdefault("follow_redirects", True)
    return httpx.get(url, **kwargs)


def post(url: str, **kwargs) -> httpx.Response:
    kwargs.setdefault("verify", _VERIFY)
    kwargs.setdefault("timeout", 30)
    kwargs.setdefault("follow_redirects", True)
    return httpx.post(url, **kwargs)


def yfinance_session():
    """A session for yfinance. By default a plain `requests.Session`, which routes through
    Python's `ssl` (honoring the truststore OS-trust-store injection) rather than yfinance's
    default curl_cffi client — curl_cffi uses its own TLS stack, so a TLS-intercepting AV/proxy
    (Avast) breaks it. In insecure mode, a verify-disabled curl_cffi session. None on failure
    (yfinance then uses its own default)."""
    if _INSECURE:
        try:
            from curl_cffi import requests as cffi
            return cffi.Session(verify=False, impersonate="chrome")
        except Exception:  # noqa: BLE001
            return None
    try:
        import requests
        session = requests.Session()
        session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        })
        return session
    except Exception:  # noqa: BLE001
        return None
