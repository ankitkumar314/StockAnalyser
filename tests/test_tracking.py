"""stocks.is_tracking: Kite matching logic (pure) and the /stocks/tracking API (service mocked, no DB or Kite)."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import stock_routes
from app.services import stock_service
from app.services.kite_service import KiteTokenExpiredError
from app.services.stock_service import normalize_symbol, plan_sync


def _stock(id_, ticker, tracking=False):
    return SimpleNamespace(id=id_, ticker=ticker, stock_name=f"{ticker} Ltd", screener_link=None,
                           market_size=None, is_tracking=tracking)


STOCKS = [_stock(1, "KALYANKJIL"), _stock(2, "TCS", tracking=True), _stock(3, "STLTECH-BE"),
          _stock(4, "INFY", tracking=True)]


# ------------------------------------------------------------------ matching
def test_normalize_symbol_drops_series_suffix_and_case():
    assert normalize_symbol("stltech-be") == "STLTECH"
    assert normalize_symbol(" TCS ") == "TCS"
    assert normalize_symbol("BAJAJ-AUTO") == "BAJAJ-AUTO"   # a hyphen inside a real ticker stays


def test_plan_sync_tracks_new_holdings_and_reports_the_rest():
    plan = plan_sync(["KALYANKJIL", "tcs", "STLTECH", "NOTLISTED"], STOCKS)
    assert plan.to_track == [1, 3]
    assert plan.newly_tracked == ["KALYANKJIL", "STLTECH-BE"]
    assert plan.already_tracked == ["TCS"]
    assert plan.unmatched_symbols == ["NOTLISTED"]
    assert plan.to_untrack == [] and plan.untracked == []    # INFY stays tracked by default


def test_plan_sync_can_untrack_stocks_no_longer_held():
    plan = plan_sync(["KALYANKJIL", "TCS"], STOCKS, untrack_missing=True)
    assert plan.untracked == ["INFY"] and plan.to_untrack == [4]
    assert "TCS" not in plan.untracked


def test_plan_sync_ignores_duplicates_and_blanks():
    plan = plan_sync(["KALYANKJIL", "kalyankjil", "", None], STOCKS)
    assert plan.to_track == [1] and plan.unmatched_symbols == []


# ------------------------------------------------------------------ API
@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(stock_routes.router)
    return TestClient(app)


def test_get_tracked_stocks(client, monkeypatch):
    monkeypatch.setattr(stock_service.StockService, "get_tracked_stocks",
                        staticmethod(lambda session=None: [s for s in STOCKS if s.is_tracking]))
    r = client.get("/stocks/tracking")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2 and [s["ticker"] for s in body["stocks"]] == ["TCS", "INFY"]


def test_set_tracking(client, monkeypatch):
    seen = {}

    def fake(tickers, on):
        seen.update(tickers=tickers, on=on)
        return {"updated": ["TCS"], "not_found": ["NOPE"]}

    monkeypatch.setattr(stock_service.StockService, "set_tracking", staticmethod(fake))
    r = client.put("/stocks/tracking", json={"tickers": ["TCS", "NOPE"], "is_tracking": False})
    assert r.status_code == 200
    assert r.json() == {"updated": ["TCS"], "not_found": ["NOPE"], "is_tracking": False}
    assert seen == {"tickers": ["TCS", "NOPE"], "on": False}


def test_set_tracking_rejects_empty_list(client):
    assert client.put("/stocks/tracking", json={"tickers": []}).status_code == 422


def test_sync_kite_returns_summary(client, monkeypatch):
    result = {"holdings": 3, "newly_tracked": ["KALYANKJIL"], "already_tracked": ["TCS"], "untracked": [],
              "unmatched_symbols": ["NOTLISTED"], "total_tracked": 3}
    calls = {}

    def fake(untrack_missing=False, kite=None):
        calls["untrack_missing"] = untrack_missing
        return result

    monkeypatch.setattr(stock_service.StockService, "sync_from_kite", staticmethod(fake))
    r = client.post("/stocks/tracking/sync-kite?untrack_missing=true")
    assert r.status_code == 200 and r.json() == result
    assert calls["untrack_missing"] is True


def test_sync_kite_expired_token_is_401(client, monkeypatch):
    def boom(untrack_missing=False, kite=None):
        raise KiteTokenExpiredError("Kite session expired, log in again")

    monkeypatch.setattr(stock_service.StockService, "sync_from_kite", staticmethod(boom))
    r = client.post("/stocks/tracking/sync-kite")
    assert r.status_code == 401 and "log in" in r.json()["detail"]


def test_tracking_paths_do_not_collide_with_single_stock_routes(client, monkeypatch):
    """/stocks/tracking must not be swallowed by /stocks/{ticker} or /stocks/{stock_id}."""
    monkeypatch.setattr(stock_service.StockService, "get_tracked_stocks", staticmethod(lambda session=None: []))
    monkeypatch.setattr(stock_service.StockService, "set_tracking",
                        staticmethod(lambda t, on: {"updated": [], "not_found": t}))
    assert client.get("/stocks/tracking").json() == {"total": 0, "stocks": []}
    assert client.put("/stocks/tracking", json={"tickers": ["X"]}).status_code == 200


def test_exact_ticker_wins_over_suffix_match_regardless_of_row_order():
    rows = [_stock(19, "STLTECH-BE", tracking=True), _stock(433, "STLTECH")]
    for order in (rows, rows[::-1]):
        plan = plan_sync(["STLTECH"], order)
        assert plan.newly_tracked == ["STLTECH"] and plan.already_tracked == []
