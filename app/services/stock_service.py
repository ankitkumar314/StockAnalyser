"""
Business logic on the stocks table, including which stocks the stock tracker dashboard shows (stocks.is_tracking)
and syncing that list from the Kite portfolio.

    StockService.get_tracked_stocks()                 # the reader every consumer uses
    StockService.sync_from_kite(untrack_missing=False) # flag every current Kite holding
    StockService.set_tracking(["TCS"], True)          # manual track / untrack
"""
import logging
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from sqlalchemy import text

from app.database.connection import DatabaseConnection
from app.database.models import Stock
from app.database.stock_repository import StockRepository
from app.services.kite_service import KiteService

logger = logging.getLogger(__name__)

# Kite suffixes for non-regular NSE series (trade-to-trade, SME, etc.); the stocks table stores the bare ticker.
_SERIES_SUFFIX = re.compile(r"-(BE|BZ|BL|SM|ST|EQ)$", re.IGNORECASE)


class StockDBUnavailableError(Exception):
    """Database is not configured or the connection failed."""


def normalize_symbol(symbol: str) -> str:
    """'stltech-be' -> 'STLTECH'"""
    return _SERIES_SUFFIX.sub("", (symbol or "").strip().upper())


@dataclass
class SyncPlan:
    to_track: List[int] = field(default_factory=list)       # stock ids to flag
    newly_tracked: List[str] = field(default_factory=list)
    already_tracked: List[str] = field(default_factory=list)
    to_untrack: List[int] = field(default_factory=list)
    untracked: List[str] = field(default_factory=list)
    unmatched_symbols: List[str] = field(default_factory=list)


def plan_sync(kite_symbols: Iterable[str], stocks: Iterable[Stock], untrack_missing: bool = False) -> SyncPlan:
    """
    Pure matching step: Kite holding symbols vs rows of the stocks table.
    A holding matches a stock when their tickers are equal after upper-casing and dropping series suffixes (-BE...).
    Stocks tracked earlier but no longer held stay tracked unless untrack_missing=True.
    """
    # An exact ticker match wins over a suffix-stripped one, so duplicate rows (e.g. STLTECH and STLTECH-BE)
    # always resolve to the same row instead of whichever the database returned first.
    by_ticker: Dict[str, Stock] = {}
    for s in sorted(stocks, key=lambda s: (s.ticker.upper() != normalize_symbol(s.ticker), s.id)):
        by_ticker.setdefault(normalize_symbol(s.ticker), s)
    plan = SyncPlan()
    held = set()
    for sym in sorted({normalize_symbol(x) for x in kite_symbols if x}):
        st = by_ticker.get(sym)
        if st is None:
            plan.unmatched_symbols.append(sym)
            continue
        held.add(st.id)
        if st.is_tracking:
            plan.already_tracked.append(st.ticker)
        else:
            plan.to_track.append(st.id)
            plan.newly_tracked.append(st.ticker)
    if untrack_missing:
        for st in sorted(by_ticker.values(), key=lambda s: s.ticker):
            if st.is_tracking and st.id not in held:
                plan.to_untrack.append(st.id)
                plan.untracked.append(st.ticker)
    return plan


class StockService:
    @staticmethod
    def _session():
        if not DatabaseConnection.is_enabled():
            raise StockDBUnavailableError("Database not configured")
        session = DatabaseConnection.get_session()
        if session is None:
            raise StockDBUnavailableError("Database connection failed")
        return session

    @staticmethod
    def ensure_schema() -> None:
        """Add stocks.is_tracking to an existing database (create_all never adds columns). Safe to re-run."""
        with DatabaseConnection.get_engine().begin() as c:
            c.execute(text("ALTER TABLE stocks ADD COLUMN IF NOT EXISTS is_tracking BOOLEAN NOT NULL DEFAULT false"))

    # ------------------------------------------------------------------ tracking: reader
    @staticmethod
    def get_tracked_stocks(session=None) -> List[Stock]:
        """
        The stocks the dashboard shows, ordered by ticker. Pass a session to keep the rows attached to it
        (needed if the caller reads relationships); otherwise a short-lived session is used and the returned
        rows are detached, which is fine for their plain columns.
        """
        if session is not None:
            return StockRepository.get_tracked(session)
        own = StockService._session()
        try:
            rows = StockRepository.get_tracked(own)
            for r in rows:
                own.expunge(r)
            return rows
        finally:
            own.close()

    # ------------------------------------------------------------------ tracking: writers
    @staticmethod
    def set_tracking(tickers: List[str], is_tracking: bool = True) -> Dict[str, List[str]]:
        session = StockService._session()
        try:
            raw = {t.strip().upper() for t in tickers if t and t.strip()}
            rows = StockRepository.get_by_tickers(session, sorted(raw | {normalize_symbol(t) for t in raw}))
            StockRepository.set_tracking(session, [r.id for r in rows], is_tracking)
            found = {normalize_symbol(r.ticker) for r in rows}
            return {"updated": sorted(r.ticker for r in rows),
                    "not_found": sorted(t for t in raw if normalize_symbol(t) not in found)}
        finally:
            session.close()

    @staticmethod
    def sync_from_kite(untrack_missing: bool = False, kite: Optional[KiteService] = None) -> Dict:
        """
        Flag every current Kite holding (quantity > 0) as tracked. Raises the KiteService errors
        (KiteTokenExpiredError, KiteNetworkError, KiteAPIError) unchanged so callers can map them.
        """
        holdings = (kite or KiteService()).get_portfolio()["holdings"]
        symbols = [h["symbol"] for h in holdings]
        session = StockService._session()
        try:
            plan = plan_sync(symbols, session.query(Stock).all(), untrack_missing)
            StockRepository.set_tracking(session, plan.to_track, True)
            StockRepository.set_tracking(session, plan.to_untrack, False)
            total = len(StockRepository.get_tracked(session))
        finally:
            session.close()
        logger.info("Kite sync: %d holdings, %d newly tracked, %d already, %d untracked, %d unmatched",
                    len(symbols), len(plan.newly_tracked), len(plan.already_tracked), len(plan.untracked),
                    len(plan.unmatched_symbols))
        return {
            "holdings": len(symbols),
            "newly_tracked": plan.newly_tracked,
            "already_tracked": plan.already_tracked,
            "untracked": plan.untracked,
            "unmatched_symbols": plan.unmatched_symbols,
            "total_tracked": total,
        }
