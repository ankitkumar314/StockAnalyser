from pydantic import BaseModel, model_validator
from typing import Optional, List
from datetime import date


class PDFIngestRequest(BaseModel):
    """Request model for creating a transcript."""
    pdf_url: str
    ticker: str


class PDFIngestResponse(BaseModel):
    doc_id: str
    message: str
    chunks_count: int


class QueryRequest(BaseModel):
    query: str
    doc_id: str


class QueryResponse(BaseModel):
    query: str
    answer: str
    doc_id: str


class QuestionAnswer(BaseModel):
    question: str
    answer: str
    iteration_count: int


class BatchQuestionRequest(BaseModel):
    """
    Answer the 5 concall questions for one transcript. ticker + quarter_date are always required: they name
    the one concall_summary row this call fills, whichever way the transcript is given.
    - doc_id: an already-ingested vector store (from /agent/ingest-pdf). No tracking check, no ingest.
    - concall_url (no doc_id): the stock must be tracked; the transcript is ingested only if the quarter
      has no summary yet.
    quarter_date: any date inside the results quarter (YYYY-MM-DD); it is rounded to the quarter end, so
    2026-07-15, 2026-08-30 and 2026-09-30 all mean the Jul-Sep 2026 quarter. It is the quarter the results
    are for, not the date of the call (a call held in Nov 2026 about Jul-Sep results is 2026-09-30).
    A quarter that already has a complete summary returns the stored answers (cached=True) without any LLM
    call, also when it is stored under a duplicate row of the same company.
    dry_run=True stops before ingest/LLM and reports what would happen.
    """
    ticker: str
    quarter_date: date
    doc_id: Optional[str] = None
    concall_url: Optional[str] = None
    dry_run: bool = False

    @model_validator(mode="after")
    def _need_doc_or_url(self):
        self.ticker = self.ticker.strip()
        self.doc_id = (self.doc_id or "").strip() or None
        self.concall_url = (self.concall_url or "").strip() or None
        if not self.ticker:
            raise ValueError("ticker cannot be empty")
        if not self.doc_id and not self.concall_url:
            raise ValueError("send doc_id, or concall_url to ingest the transcript")
        self.quarter_date = quarter_end(self.quarter_date)
        return self


def quarter_end(d: date) -> date:
    month = ((d.month - 1) // 3 + 1) * 3
    return date(d.year, month, 31 if month in (3, 12) else 30)


class BatchQuestionResponse(BaseModel):
    doc_id: Optional[str] = None
    total_questions: int
    results: List[QuestionAnswer]
    cached: bool = False
    skipped_reason: Optional[str] = None  # set when nothing was run (not tracked, dry run, run already in progress)
