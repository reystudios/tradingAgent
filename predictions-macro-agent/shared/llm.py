"""
Shared LLM client accessor (NEW).

Centralizes the LLM client so every AI-using module (the sentiment classifier and
the market-semantics interpreter) shares one interface. Supports both Claude (Anthropic)
and Gemini (Google) as the LLM provider. The active provider is toggled via the UI (stored
in SQLite settings) and resolved dynamically.
"""
from __future__ import annotations

import logging
import config
import logger

log = logging.getLogger(__name__)


class GeminiContentBlock:
    def __init__(self, text: str):
        self.text = text


class GeminiResponse:
    def __init__(self, text: str):
        self.content = [GeminiContentBlock(text)]


class LLMClientWrapper:
    def __init__(self):
        self._anthropic_client = None

    @property
    def messages(self):
        return self

    def create(self, model: str, max_tokens: int, temperature: float, messages: list[dict], system: str | None = None):
        provider = get_provider()
        if provider == "gemini":
            return self._call_gemini(model, max_tokens, temperature, messages, system)
        else:
            if self._anthropic_client is None:
                import anthropic
                self._anthropic_client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
            kwargs = dict(model=model, max_tokens=max_tokens, messages=messages, system=system)
            try:
                return self._anthropic_client.messages.create(temperature=temperature, **kwargs)
            except Exception as e:  # noqa: BLE001
                # Newer models (Sonnet 5 / Opus 4.8) deprecate `temperature` -> retry without it.
                if "temperature" in str(e).lower():
                    return self._anthropic_client.messages.create(**kwargs)
                raise

    def _call_gemini(self, model: str, max_tokens: int, temperature: float, messages: list[dict], system: str | None = None):
        from shared import http
        
        gemini_model = config.GEMINI_MODEL
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent?key={config.GEMINI_API_KEY}"
        
        contents = []
        for msg in messages:
            contents.append({
                "role": "user" if msg["role"] == "user" else "model",
                "parts": [{"text": msg["content"]}]
            })
        
        payload = {
            "contents": contents,
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens
            }
        }
        if "gemini-2.5" in gemini_model:
            payload["generationConfig"]["thinkingConfig"] = {
                "thinkingBudget": 0
            }
        if system:
            payload["systemInstruction"] = {
                "parts": [{"text": system}]
            }

        try:
            resp = http.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return GeminiResponse(text)
        except Exception as e:
            log.error("[Gemini API Error] Failed to generate content via Gemini API: %s", e)
            raise e


_client = None


def get_provider() -> str:
    """Active LLM provider: the UI toggle (SQLite settings) when set, else the
    config.LLM_PROVIDER default seeded from .env."""
    return logger.get_setting("llm_provider", config.LLM_PROVIDER)


def available() -> bool:
    """True if the active LLM provider's API key is configured. Callers use this to short-circuit to
    their keyless fallback before constructing a client or building a prompt."""
    provider = get_provider()
    if provider == "gemini":
        return bool(config.GEMINI_API_KEY)
    else:
        return bool(config.ANTHROPIC_API_KEY)


def client() -> LLMClientWrapper:
    """Return the shared client wrapper."""
    global _client
    if _client is None:
        _client = LLMClientWrapper()
    return _client
