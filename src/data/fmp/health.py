import os
import json
import logging
import datetime
from typing import Dict, Any
from data.fmp.client import FMPClient

logger = logging.getLogger("fmp.health")

HEALTH_CAPABILITIES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), 
    "state", 
    "health_capabilities.json"
)

async def check_system_health(client=None) -> Dict[str, Any]:
    """
    Performs startup health checks across API dependencies (FMP, Robinhood Broker).
    Generates and saves a capability record JSON.
    """
    # Initialize capabilities map
    capabilities = {
        "broker_execution": False,
        "position_recovery": False,
        "market_scanning": False,
        "fmp_enrichment": False,
        "timestamp": ""
    }
    
    # 1. Broker & Position Recovery capability (via client/Robinhood MCP)
    if client and client.account_number:
        try:
            # Ping broker by fetching buying power
            bp = await client.get_buying_power()
            if bp is not None:
                capabilities["broker_execution"] = True
                capabilities["position_recovery"] = True
        except Exception as e:
            logger.error(f"Broker capability ping failed: {e}")
            
    # 2. FMP Capabilities (Market Scanning, Enrichment)
    fmp_api_key = os.getenv("FMP_API_KEY")
    if fmp_api_key:
        fmp_client = FMPClient(api_key=fmp_api_key)
        try:
            # Ping FMP by fetching AAPL quote
            res = await fmp_client.get_quote("AAPL")
            if res and isinstance(res, list) and len(res) > 0:
                capabilities["market_scanning"] = True
                capabilities["fmp_enrichment"] = True
        except Exception as e:
            logger.error(f"FMP capability ping failed: {e}")
        finally:
            await fmp_client.close()
    else:
        logger.warning("FMP_API_KEY environment variable is not set. FMP features will be disabled.")
        
    capabilities["timestamp"] = datetime.datetime.now().isoformat()
    
    # Save capability record to disk
    os.makedirs(os.path.dirname(HEALTH_CAPABILITIES_PATH), exist_ok=True)
    try:
        with open(HEALTH_CAPABILITIES_PATH, "w") as f:
            json.dump(capabilities, f, indent=2)
    except Exception as e:
        logger.error(f"Failed to save health capabilities record: {e}")
        
    return capabilities
