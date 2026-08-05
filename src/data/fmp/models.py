from pydantic import BaseModel, Field
from typing import Optional

class CompanyProfile(BaseModel):
    symbol: str
    price: float
    beta: float
    volAverage: float
    mktCap: float = Field(alias="marketCap", default=0.0)
    lastDiv: float = 0.0
    range: Optional[str] = None
    changes: float = 0.0
    companyName: str
    currency: Optional[str] = None
    exchange: Optional[str] = None
    exchangeShortName: Optional[str] = None
    industry: Optional[str] = None
    website: Optional[str] = None
    description: Optional[str] = None
    ceo: Optional[str] = None
    sector: Optional[str] = None
    country: Optional[str] = None
    fullTimeEmployees: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip: Optional[str] = None
    image: Optional[str] = None
    ipoDate: Optional[str] = None
    defaultImage: bool = False
    isEtf: bool = False
    isActivelyTrading: bool = True
    isAdr: bool = False
    isFund: bool = False

    class Config:
        populate_by_name = True

class FMPQuote(BaseModel):
    symbol: str
    name: Optional[str] = None
    price: float
    changesPercentage: float = 0.0
    change: float = 0.0
    dayLow: float = 0.0
    dayHigh: float = 0.0
    yearHigh: float = 0.0
    yearLow: float = 0.0
    marketCap: float = 0.0
    priceAvg50: float = 0.0
    priceAvg200: float = 0.0
    volume: float = 0.0
    avgVolume: float = 0.0
    exchange: Optional[str] = None
    open: float = 0.0
    previousClose: float = 0.0
    eps: float = 0.0
    pe: Optional[float] = None
    earningsAnnouncement: Optional[str] = None
    sharesOutstanding: float = 0.0
    timestamp: float = 0.0
