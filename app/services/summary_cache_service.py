from typing import List, Optional, Tuple
from datetime import date
from app.database.connection import DatabaseConnection
from app.database.models import Stock
from app.database.summary_repository import SummaryRepository
from app.database.stock_repository import StockRepository
import logging

logger = logging.getLogger(__name__)

ANSWER_FIELDS = ["answer1", "answer2", "answer3", "answer4", "answer5"]


class SummaryCacheService:
    """Caches batch-evaluate Q&A answers in concall_summary, keyed by document_id (RAG doc_id)."""

    @staticmethod
    def get_cached_answers(document_id: str) -> Optional[List[str]]:
        """Return cached answer1..5 for a doc_id, or None if uncached / incomplete / DB disabled."""
        if not DatabaseConnection.is_enabled():
            return None

        session = DatabaseConnection.get_session()
        if not session:
            return None

        try:
            summary = SummaryRepository.get_by_document_id(session, document_id)
            if not summary:
                return None

            answers = [getattr(summary, field) for field in ANSWER_FIELDS]
            if any(answer is None for answer in answers):
                return None

            return answers
        finally:
            session.close()

    @staticmethod
    def save_answers(
        document_id: str,
        answers: List[str],
        ticker: Optional[str] = None,
        quarter_date: Optional[date] = None,
        concall_url: Optional[str] = None
    ) -> None:
        """
        Persist batch-evaluate answers. One row per (stock, quarter): an existing row for that stock and
        quarter is updated, else a row with this document_id (linking it to the stock and quarter), else a
        new row. No-ops if DB is not configured.
        """
        if not DatabaseConnection.is_enabled():
            return

        session = DatabaseConnection.get_session()
        if not session:
            return

        try:
            stock_id = None
            if ticker:
                stock = StockRepository.get_by_ticker(session, ticker)
                if stock:
                    stock_id = stock.id
                else:
                    logger.warning(f"Stock not found for ticker: {ticker}")

            answer_kwargs = {field: answers[i] for i, field in enumerate(ANSWER_FIELDS)}

            existing = None
            if stock_id and quarter_date:
                existing = SummaryRepository.get_by_stock_and_quarter(session, stock_id, quarter_date)
            existing = existing or SummaryRepository.get_by_document_id(session, document_id)
            if existing:
                link = {"stockid": stock_id, "quarter_date": quarter_date} if stock_id and quarter_date else {}
                SummaryRepository.update(session, existing.id, concall_url=concall_url or existing.concall_url,
                                         document_id=document_id, **link, **answer_kwargs)
            else:
                SummaryRepository.create(
                    session=session,
                    stock_id=stock_id,
                    quarter_date=quarter_date,
                    concall_url=concall_url,
                    document_id=document_id,
                    **answer_kwargs
                )
        except Exception as e:
            logger.error(f"Error saving cached summary answers for doc_id {document_id}: {str(e)}")
        finally:
            session.close()

    # ------------------------------------------------------------------ batch-evaluate guards
    @staticmethod
    def get_document_link(document_id: str) -> Optional[Tuple[Optional[str], Optional[date]]]:
        """(ticker, quarter_date) of the summary row holding this doc_id; None when there is no such row."""
        if not DatabaseConnection.is_enabled():
            return None
        session = DatabaseConnection.get_session()
        if not session:
            return None
        try:
            summary = SummaryRepository.get_by_document_id(session, document_id)
            if summary is None:
                return None
            return (summary.stock.ticker if summary.stock else None), summary.quarter_date
        finally:
            session.close()

    @staticmethod
    def get_tracking(ticker: str) -> Optional[bool]:
        """stocks.is_tracking for a ticker; None when the stock is unknown or the DB is not configured."""
        if not DatabaseConnection.is_enabled():
            return None
        session = DatabaseConnection.get_session()
        if not session:
            return None
        try:
            stock = StockRepository.get_by_ticker(session, ticker)
            return None if stock is None else bool(stock.is_tracking)
        finally:
            session.close()

    @staticmethod
    def get_quarter_answers(ticker: str, quarter_date: date) -> Optional[Tuple[List[str], str, Optional[str]]]:
        """
        Complete answers already stored for (ticker, quarter): (answers, owner_ticker, document_id), or None.
        Also checks other stock rows with the same screener link (the same company stored twice, e.g.
        STLTECH and STLTECH-BE), so one company's quarter is never summarised twice.
        """
        if not DatabaseConnection.is_enabled():
            return None
        session = DatabaseConnection.get_session()
        if not session:
            return None
        try:
            stock = StockRepository.get_by_ticker(session, ticker)
            if stock is None:
                return None
            candidates = [stock]
            if stock.screener_link:
                candidates += [s for s in session.query(Stock).filter(Stock.screener_link == stock.screener_link,
                                                                      Stock.id != stock.id).order_by(Stock.id)]
            for s in candidates:
                summary = SummaryRepository.get_by_stock_and_quarter(session, s.id, quarter_date)
                if summary is None:
                    continue
                answers = [getattr(summary, f) for f in ANSWER_FIELDS]
                if all((a or "").strip() for a in answers):
                    return answers, s.ticker, summary.document_id
            return None
        finally:
            session.close()
