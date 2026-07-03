import os
import sys
import logging

# Ensure root logger prints to stdout
logging.basicConfig(level=logging.INFO)

# Set LLM provider to gemini for testing
os.environ["LLM_PROVIDER"] = "gemini"

import config
from shared import llm
from shared.models import TrackedItem
from shared.markets import Market

item = TrackedItem(
    key="gold", name="Gold", asset_class="commodity",
    quant_symbol="GC=F", quant_source="yfinance",
    market_keywords=["gold"],
    kalshi_series=["KXGOLDW", "KXGOLDD"]
)

market = Market(
    condition_id="KXGOLDW-26DEC31-T2500",
    question="Will gold close above $2500 by year end?",
    yes_price=0.50,
    no_price=0.50,
    volume=1000,
    end_date="2026-12-31",
    active=True,
    tokens=[]
)

print("Active LLM provider:", llm.get_provider())
print("Is LLM available:", llm.available())

try:
    print("Calling Gemini directly...")
    import httpx
    from agents.market_interpreter import INTERPRET_SYSTEM, _prompt
    
    gemini_model = "gemini-1.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent?key={config.GEMINI_API_KEY}"
    
    payload = {
        "contents": [{
            "role": "user",
            "parts": [{"text": _prompt(item, market)}]
        }],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": 200,
            "thinkingConfig": {
                "thinkingBudget": 0
            }
        },
        "systemInstruction": {
            "parts": [{"text": INTERPRET_SYSTEM}]
        }
    }
    
    resp = httpx.post(url, json=payload)
    print("Status:", resp.status_code)
    print("Headers:", dict(resp.headers))
    print("Raw text:")
    print(resp.text)
    data = resp.json()
    print("Parsed candidate text:")
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    print(repr(text))
except Exception as e:
    print("Caught exception:")
    import traceback
    traceback.print_exc()
