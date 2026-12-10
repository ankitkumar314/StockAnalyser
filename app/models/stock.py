from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime

class Stock(BaseModel):
    stock_name: str
    ticker: str
    screener_link: Optional[str] = None
    market_size: Optional[str] = None
    last_stock_price: Optional[int] = None

class StockCreateRequest(BaseModel):
    stock_name: str
    ticker: str
    screener_link: Optional[str] = None
    market_size: Optional[str] = None
    last_stock_price: Optional[int] = None


class StockUpdateRequest(BaseModel):
    stock_name: Optional[str] = None
    ticker: Optional[str] = None
    screener_link: Optional[str] = None
    market_size: Optional[str] = None
    last_stock_price: Optional[int] = None


class StockResponse(BaseModel):
    id: int
    stock_name: str
    ticker: str
    screener_link: Optional[str] = None
    market_size: Optional[str] = None
    last_stock_price: Optional[int] = None
    is_tracking: bool = False
    created_at: datetime
    update_at: datetime
    
    class Config:
        from_attributes = True


class StockListResponse(BaseModel):
    total: int
    stocks: list[StockResponse]


# ------------------------------------------------------------------ dashboard tracking (stocks.is_tracking)
class TrackedStock(BaseModel):
    """A stock shown on the stock tracker dashboard (stocks.is_tracking = true)."""
    id: int
    ticker: str
    stock_name: str
    screener_link: Optional[str] = None
    market_size: Optional[str] = None
    is_tracking: bool

    class Config:
        from_attributes = True


class TrackedStocksResponse(BaseModel):
    total: int
    stocks: List[TrackedStock]


class TrackingUpdateRequest(BaseModel):
    tickers: List[str] = Field(..., min_length=1, description="NSE tickers as stored in stocks.ticker")
    is_tracking: bool = True


class TrackingUpdateResponse(BaseModel):
    updated: List[str]
    not_found: List[str]
    is_tracking: bool


class KiteSyncResponse(BaseModel):
    """Result of matching the Kite holdings to the stocks table."""
    holdings: int = Field(..., description="Kite holdings with quantity > 0")
    newly_tracked: List[str]
    already_tracked: List[str]
    untracked: List[str] = Field(..., description="Tracked before but no longer held (only when untrack_missing=true)")
    unmatched_symbols: List[str] = Field(..., description="Kite symbols with no row in the stocks table")
    total_tracked: int
