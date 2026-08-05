from pydantic import BaseModel, Field, field_validator
from typing import Optional, Dict, Any, List
from datetime import datetime

class OptionDetails(BaseModel):
    option_id: str
    strike_price: float
    expiration_date: str
    option_type: str # "call" or "put"
    bid: float
    ask: float
    mid: float
    spread_pct: float
    open_interest: Optional[int] = 0
    volume: Optional[int] = 0

class TradeProposal(BaseModel):
    proposal_id: str
    strategy_id: str
    strategy_version: str = "1.0.0"
    feature_snapshot_id: str
    symbol: str
    instrument: str # "equity" or "option"
    side: str # "buy", "sell", "buy_call", "buy_put"
    qty: int
    price: float # expected entry price
    invalidation_price: float # stop loss
    target_price: float # take profit
    expected_r_multiple: float = 0.0
    signal_generated_at: str
    expires_at: str
    option_details: Optional[OptionDetails] = None
    regime_details: Optional[Dict[str, Any]] = None
    mode: str = "DRY_RUN"

    @field_validator("instrument")
    @classmethod
    def validate_instrument(cls, v):
        if v not in ("equity", "option"):
            raise ValueError("Instrument must be 'equity' or 'option'")
        return v

    @field_validator("qty")
    @classmethod
    def validate_qty(cls, v):
        if v <= 0:
            raise ValueError("Quantity must be greater than zero")
        return v

    @field_validator("expected_r_multiple")
    @classmethod
    def validate_r_multiple(cls, v, info):
        # Calculate if not set
        return v
