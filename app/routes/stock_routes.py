from fastapi import APIRouter, Depends, Query
from typing import Dict
from app.models.stock import (Stock, StockListResponse, StockCreateRequest, StockUpdateRequest, StockResponse,
                              KiteSyncResponse, TrackedStocksResponse, TrackingUpdateRequest, TrackingUpdateResponse)
from app.controllers.stock_controller import StockController

router = APIRouter(prefix="/stocks", tags=["stocks"])

stock_controller = StockController()


@router.post("/addStock", response_model=StockResponse, status_code=201)
def create_stock(request: StockCreateRequest):
    return stock_controller.create_stock_db(request)


@router.get("")
def get_stocks(limit: int = Query(100, le=1000), offset: int = Query(0, ge=0)) -> StockListResponse:
    return stock_controller.get_all_stocks(limit=limit, offset=offset)


@router.get("/tracking", response_model=TrackedStocksResponse)
def get_tracked_stocks():
    """Stocks shown on the stock tracker dashboard (stocks.is_tracking = true)."""
    return stock_controller.get_tracked_stocks()


@router.put("/tracking", response_model=TrackingUpdateResponse)
def set_tracking(request: TrackingUpdateRequest):
    """Track or untrack stocks by ticker: {"tickers": ["TCS"], "is_tracking": true}."""
    return stock_controller.set_tracking(request)


@router.post("/tracking/sync-kite", response_model=KiteSyncResponse)
def sync_tracking_from_kite(untrack_missing: bool = Query(False, description="Also untrack stocks no longer held in Kite")):
    """Flag every current Kite holding as tracked. Needs today's Kite login (401 when the token expired)."""
    return stock_controller.sync_tracking_from_kite(untrack_missing=untrack_missing)


# --- single stock ---------------------------------------------------------------------------------------------

@router.get("/{ticker}", response_model=StockResponse)
def get_stock(ticker: str):
    return stock_controller.get_stock_by_ticker(ticker)


@router.put("/{stock_id}", response_model=StockResponse)
def update_stock(stock_id: int, request: StockUpdateRequest):
    return stock_controller.update_stock_db(stock_id, request)
