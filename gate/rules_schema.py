from datetime import datetime
from typing import Literal, Optional, List, Dict, Any
from pydantic import BaseModel, Field

class TradeSignal(BaseModel):
    signal_id: str = Field(description="UUID generated at signal time")
    daemon: Literal["options_morning", "morning_scalp"]
    symbol: str
    instrument: Literal["option", "equity"]
    side: Literal["buy_call", "buy_put", "buy_shares"]
    ts: datetime = Field(description="Tz-aware timestamp, America/New_York")
    
    # pricing
    bid: float
    ask: float
    mid: float
    spread_pct: float = Field(description="(ask - bid) / mid")
    
    # sizing intent
    qty: int
    notional_usd: float = Field(description="qty * price * multiplier")
    max_loss_usd: float = Field(description="notional * stop_loss_pct")
    
    # signal features
    rsi: Optional[float] = None
    vwap_distance_pct: Optional[float] = None
    gap_pct: Optional[float] = None
    iv: Optional[float] = None
    minutes_since_open: float
    opening_range_break: Optional[bool] = None
    option_id: Optional[str] = None

class OpenPosition(BaseModel):
    symbol: str
    instrument: Literal["option", "equity"]
    qty: float
    notional_usd: float
    max_loss_usd: float

class AccountState(BaseModel):
    equity_usd: float
    open_positions: List[OpenPosition]
    total_open_risk_usd: float = Field(description="Sum of max_loss_usd across open positions")
    total_open_notional_usd: float
    day_trades_rolling5: int
    realized_pnl_today_usd: float
    realized_pnl_week_usd: float

class ConditionRule(BaseModel):
    id: str
    lesson_category: str
    status: Literal["active", "shadow", "retired"]
    created_from: Optional[str] = None
    applies_to: List[Literal["options_morning", "morning_scalp"]]
    condition: Dict[str, Any]
    action: Literal["block_entry"]
    rationale: str
    shadow_until: Optional[str] = None

class RulesConfig(BaseModel):
    version: int
    updated_at: str
    rules: List[ConditionRule]
