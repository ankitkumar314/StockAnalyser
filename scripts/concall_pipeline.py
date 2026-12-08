"""
Concall summarisation pipeline: Screener -> transcript PDFs -> DB -> RAG evidence packs -> answers -> DB.

The LLM step (answering the 5 questions) happens outside this script, one agent
session per stock (see .claude/skills/concall-summarizer/SKILL.md). Everything
else is deterministic and lives here.

    python scripts/concall_pipeline.py fetch  [--tickers A,B] [--limit N] [--workers 4] [--refresh]
    python scripts/concall_pipeline.py pack   [--tickers A,B] [--budget 22000]
    python scripts/concall_pipeline.py todo   [--limit N] [--csv] [--claim]  # tickers whose pack still needs answers
    python scripts/concall_pipeline.py search <transcript_id> "query terms" [-k 3]   # agent gap-filling
    python scripts/concall_pipeline.py save   [--tickers A,B]      # answers/*.json -> concall_summary
    python scripts/concall_pipeline.py status

Working files live in data/concall/ (gitignored):
    pdf/<sha>.pdf, text/<sha>.txt   download + extraction cache, keyed by URL hash
    packs/<TICKER>.md               evidence pack handed to the summariser agent
    answers/<TICKER>.json           agent output, consumed by `save`
"""

import argparse
import hashlib
import io
import json
import logging
import math
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402
from pypdf import PdfReader  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.database.connection import DatabaseConnection  # noqa: E402
from app.database.models import ConcallSummary, ConcallTranscript, Stock  # noqa: E402
from app.services.concall_questions import CONCALL_QUESTIONS  # noqa: E402
from app.services.Scraper_service import ScraperService  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("concall")
for noisy in ("pypdf", "urllib3"):
    logging.getLogger(noisy).setLevel(logging.ERROR)

DATA = ROOT / "data" / "concall"
PDF_DIR, TEXT_DIR, PACK_DIR, ANSWER_DIR = (DATA / d for d in ("pdf", "text", "packs", "answers"))
for d in (PDF_DIR, TEXT_DIR, PACK_DIR, ANSWER_DIR):
    d.mkdir(parents=True, exist_ok=True)

CALLS_PER_STOCK = 2
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.bseindia.com/", "Accept": "*/*"}
MIN_TRANSCRIPT_CHARS = 3000  # below this the PDF is scanned/empty or not a real transcript

# Transcript statuses: fetched (text stored) -> completed (summary linked); failed / no_text on errors.


# ----------------------------------------------------------------------------- helpers

def url_key(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def call_month_to_quarter_end(label: str) -> date | None:
    """Screener labels calls by call month ("Nov 2026"). The call discusses the last quarter
    that ended *before* that month: Nov -> Sep 30, Aug -> Jun 30, May -> Mar 31, Feb -> Dec 31."""
    try:
        d = datetime.strptime(label.strip(), "%b %Y").date()
    except ValueError:
        return None
    m = d.month - 1 - ((d.month - 1) % 3)  # last quarter-end month strictly before call month (0 = prev Dec)
    if m == 0:
        return date(d.year - 1, 12, 31)
    return {3: date(d.year, 3, 31), 6: date(d.year, 6, 30), 9: date(d.year, 9, 30)}[m]


def quarter_label(q: date) -> str:
    fy = q.year + 1 if q.month > 3 else q.year  # Indian FY: Apr-Mar
    return f"Q{((q.month - 4) % 12) // 3 + 1}FY{fy % 100:02d}"


def db_session():
    s = DatabaseConnection.get_session()
    if s is None:
        sys.exit("DATABASE_URL not configured")
    return s


def ensure_schema():
    with DatabaseConnection.get_engine().begin() as c:
        c.execute(text("ALTER TABLE concall_transcript ADD COLUMN IF NOT EXISTS transcript_text TEXT"))


def select_stocks(session, tickers: str | None, limit: int | None):
    q = session.query(Stock).filter(Stock.is_active == 1, Stock.screener_link.isnot(None))
    if tickers:
        q = q.filter(Stock.ticker.in_([t.strip().upper() for t in tickers.split(",")]))
    q = q.order_by(Stock.id)
    return q.limit(limit).all() if limit else q.all()


# ----------------------------------------------------------------------------- text cleaning

_SPEAKER = re.compile(r"^(?:[A-Z][\w.'’\-]*\.?\s?){1,6}\s?:\s")
_TRANSCRIPT_START = re.compile(
    r"(Moderator\s*:|Ladies and gentlemen|Good (?:morning|afternoon|evening),? (?:ladies|everyone|all))", re.I
)
# Ordered by reliability: "first question is from" only ever marks the actual start of Q&A,
# while "question-and-answer session" / "open the floor" also appear in the moderator's intro.
_QA_START = [re.compile(p, re.I) for p in (
    r"first question (?:is|comes) from|first question is on the line",
    r"(?:will|shall) now begin the question",
)]


def qa_start(doc: str) -> int:
    for pat in _QA_START:
        m = pat.search(doc)
        if m:
            return doc.rfind("\n\n", 0, m.start()) + 2 if "\n\n" in doc[: m.start()] else m.start()
    return len(doc)
_NOISE_LINE = re.compile(r"^(page\s*\d+(\s*of\s*\d+)?|\d+\s*(of|/)\s*\d+|\d{1,3})$", re.I)


def extract_pdf_text(pdf_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = [(p.extract_text() or "") for p in reader.pages]
    # Drop letterhead/footer lines repeated across pages.
    if len(pages) >= 3:
        counts = Counter(l.strip() for p in pages for l in set(p.splitlines()) if l.strip())
        repeated = {l for l, c in counts.items() if c >= max(3, 0.4 * len(pages))}
    else:
        repeated = set()
    lines = []
    for p in pages:
        for l in p.splitlines():
            s = l.strip()
            if s and s not in repeated and not _NOISE_LINE.match(s):
                lines.append(s)
    return clean_transcript("\n".join(lines))


def clean_transcript(raw: str) -> str:
    # Skip the stock-exchange cover letter: start at the first moderator/greeting line.
    m = _TRANSCRIPT_START.search(raw)
    if m and m.start() < len(raw) * 0.5:
        raw = raw[raw.rfind("\n", 0, m.start()) + 1:]
    # Re-flow wrapped lines into one paragraph per speaker turn.
    paras, cur = [], []
    for line in raw.splitlines():
        if _SPEAKER.match(line) and cur:
            paras.append(" ".join(cur))
            cur = []
        cur.append(line)
    if cur:
        paras.append(" ".join(cur))
    out = []
    for p in paras:
        p = re.sub(r"(\w)- (\w)", r"\1\2", p)
        p = re.sub(r"\s+", " ", p).strip()
        if p:
            out.append(p)
    return "\n\n".join(out)


# ----------------------------------------------------------------------------- fetch

_thread_local = threading.local()


def http() -> requests.Session:
    if not hasattr(_thread_local, "s"):
        _thread_local.s = requests.Session()
        _thread_local.s.headers.update(HEADERS)
    return _thread_local.s


def get_with_retry(url: str, tries: int = 4, timeout: int = 45) -> requests.Response:
    for attempt in range(tries):
        try:
            r = http().get(url, timeout=timeout)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except requests.RequestException:
            if attempt == tries - 1:
                raise
            time.sleep(3 * (2 ** attempt))


def latest_calls(screener_url: str, n: int = CALLS_PER_STOCK) -> list[dict]:
    """Latest n calls with a transcript, one per quarter, newest first."""
    soup = BeautifulSoup(get_with_retry(screener_url).text, "html.parser")
    concalls = ScraperService(screener_url).parse_concalls(soup)
    calls, seen = [], set()
    for label, docs in concalls.items():  # Screener lists newest first
        q = call_month_to_quarter_end(label)
        url = next((d["transcript"] for d in docs if d.get("transcript")), None)
        if not q or not url or q in seen:
            continue
        seen.add(q)
        calls.append({"label": label, "quarter_date": q, "url": url})
        if len(calls) == n:
            break
    return calls


def transcript_text_for(url: str, refresh: bool = False) -> str:
    key = url_key(url)
    txt_path, pdf_path = TEXT_DIR / f"{key}.txt", PDF_DIR / f"{key}.pdf"
    if txt_path.exists() and not refresh:
        return txt_path.read_text()
    if pdf_path.exists():  # --refresh re-extracts from the cached PDF; delete data/concall/pdf to re-download
        data = pdf_path.read_bytes()
    else:
        data = get_with_retry(url, timeout=90).content
        if not data.startswith(b"%PDF"):
            raise ValueError("not a PDF")
        pdf_path.write_bytes(data)
    txt = extract_pdf_text(data)
    txt_path.write_text(txt)
    return txt


def fetch_stock(stock_id: int, ticker: str, screener_link: str, refresh: bool) -> dict:
    """Scrape + download + store for one stock. Runs in a worker thread with its own DB session."""
    result = {"ticker": ticker, "stored": 0, "skipped": 0, "errors": []}
    calls = latest_calls(screener_link)
    if not calls:
        result["errors"].append("no transcripts on screener")
        return result
    session = db_session()
    try:
        for call in calls:
            row = (session.query(ConcallTranscript)
                   .filter_by(stock_id=stock_id, quarter_date=call["quarter_date"]).first())
            if row and row.transcript_text and row.transcript_url == call["url"] and not refresh:
                result["skipped"] += 1
                continue
            if row is None:
                row = ConcallTranscript(stock_id=stock_id, quarter_date=call["quarter_date"])
                session.add(row)
            row.transcript_url = call["url"]
            try:
                txt = transcript_text_for(call["url"], refresh)
                if len(txt) < MIN_TRANSCRIPT_CHARS:
                    row.status, row.transcript_text = "no_text", None
                    result["errors"].append(f"{call['label']}: only {len(txt)} chars (scanned PDF?)")
                else:
                    row.transcript_text = txt
                    if row.status != "completed" or refresh:
                        row.status = "fetched"
                    result["stored"] += 1
            except Exception as e:  # keep going with the other call
                row.status = "failed"
                result["errors"].append(f"{call['label']}: {e}")
            session.commit()
    finally:
        session.close()
    return result


def cmd_fetch(args):
    ensure_schema()
    session = db_session()
    stocks = [(s.id, s.ticker, s.screener_link) for s in select_stocks(session, args.tickers, args.limit)]
    session.close()
    log.info(f"Fetching latest {CALLS_PER_STOCK} transcripts for {len(stocks)} stocks ({args.workers} workers)")
    totals = Counter()
    errors_log = (DATA / "fetch_errors.jsonl").open("a")
    with ThreadPoolExecutor(args.workers) as pool:
        futs = {pool.submit(fetch_stock, *s, args.refresh): s[1] for s in stocks}
        for i, f in enumerate(as_completed(futs), 1):
            t = futs[f]
            try:
                r = f.result()
            except Exception as e:
                r = {"ticker": t, "stored": 0, "skipped": 0, "errors": [f"screener: {e}"]}
            totals.update(stored=r["stored"], skipped=r["skipped"], errored_stocks=bool(r["errors"]))
            if r["errors"]:
                errors_log.write(json.dumps({"at": datetime.now().isoformat(), **r}) + "\n")
            log.info(f"[{i}/{len(stocks)}] {t}: stored={r['stored']} cached={r['skipped']} "
                     + (f"errors={r['errors']}" if r["errors"] else ""))
    errors_log.close()
    log.info(f"Done: {dict(totals)}")


# ----------------------------------------------------------------------------- RAG: BM25 evidence packs

QUESTION_QUERIES = [
    "revenue sales growth yoy qoq ebitda margin profit pat volume realization quarter crore percent bps "
    "increase decline improved highlights performance segment",
    "strategy priority focus initiative efficiency cost mix operating improvement market share execution "
    "capital allocation working capital debt cash flow roce productivity driver",
    "guidance outlook expect target next year going forward capex expansion capacity pipeline order book "
    "visibility demand growth medium term plan aspire",
    "risk challenge headwind pressure uncertainty slowdown competition regulatory tariff raw material "
    "inflation volatility delay weak concern impact constraint geopolitical",
    "announce launch new acquisition merger approval commissioning commercial order contract partnership "
    "fund raise qip demerger plant product catalyst upcoming board",
]
_STOP = set("the a an and or of to in on for is are was were be been we our it this that with as at by from "
            "have has had will would can could so also there their they you your i me my us not but if "
            "which what about into than then these those its very just like well yes okay sir".split())


def tokenize(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z0-9]+", s.lower()) if w not in _STOP]


def chunk_paragraphs(doc: str, target: int = 1100) -> list[str]:
    chunks, cur = [], ""
    for p in doc.split("\n\n"):
        while len(p) > target * 1.6:  # split very long monologues on a sentence boundary
            if cur:
                chunks.append(cur.strip())
                cur = ""
            cut = p.rfind(". ", 0, target) + 1 or target
            chunks.append(p[:cut].strip())
            p = p[cut:].strip()
        if cur and len(cur) + len(p) > target:
            chunks.append(cur.strip())
            cur = ""
        cur += ("\n" if cur else "") + p
    if cur.strip():
        chunks.append(cur.strip())
    return chunks


def bm25_scores(chunks_tok: list[list[str]], query: list[str], k1=1.5, b=0.75) -> list[float]:
    n = len(chunks_tok)
    avgdl = sum(map(len, chunks_tok)) / max(n, 1)
    df = Counter(w for c in chunks_tok for w in set(c))
    tfs = [Counter(c) for c in chunks_tok]
    out = []
    for c, tf in zip(chunks_tok, tfs):
        s = 0.0
        for w in query:
            if w in tf:
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                s += idf * tf[w] * (k1 + 1) / (tf[w] + k1 * (1 - b + b * len(c) / avgdl))
        out.append(s)
    return out


def evidence(doc: str, budget: int) -> str:
    """Whole transcript if it fits, else BM25-selected chunks (per-question top hits first,
    prepared remarks boosted), rendered in document order."""
    if len(doc) <= budget * 1.15:
        return doc
    chunks = chunk_paragraphs(doc)
    qa_at = qa_start(doc)
    pos, offsets = 0, []
    for c in chunks:
        i = doc.find(c[:60], pos)
        offsets.append(i if i >= 0 else pos)
        pos = max(pos, offsets[-1])
    in_remarks = [o < qa_at for o in offsets]
    toks = [tokenize(c) for c in chunks]
    per_q = []
    for q in QUESTION_QUERIES:
        sc = bm25_scores(toks, tokenize(q))
        mx = max(sc) or 1.0
        per_q.append([s / mx * (1.4 if r else 1.0) for s, r in zip(sc, in_remarks)])
    chosen, used = set(), 0

    def take(i):
        nonlocal used
        if i not in chosen and used + len(chunks[i]) <= budget:
            chosen.add(i)
            used += len(chunks[i])

    # Round-robin the top 3 chunks of each question, then fill by best score for any question.
    ranked = [sorted(range(len(chunks)), key=lambda i: -sc[i]) for sc in per_q]
    for rank in range(3):
        for r in ranked:
            take(r[rank])
    for i in sorted(range(len(chunks)), key=lambda i: -max(sc[i] for sc in per_q)):
        take(i)
    parts, last = [], -2
    for i in sorted(chosen):
        if i != last + 1:
            parts.append(f"[… {'Q&A' if not in_remarks[i] else 'prepared remarks'} …]")
        parts.append(chunks[i])
        last = i
    return "\n\n".join(parts)


def cmd_pack(args):
    session = db_session()
    made = 0
    stocks = select_stocks(session, args.tickers, args.limit)
    # One metadata query for everything; text comes from the local cache (the remote DB is slow
    # for ~1000 large text columns), falling back to the DB copy only when the cache file is missing.
    meta = (session.query(ConcallTranscript.id, ConcallTranscript.stock_id, ConcallTranscript.quarter_date,
                          ConcallTranscript.status, ConcallTranscript.transcript_url)
            .filter(ConcallTranscript.stock_id.in_([s.id for s in stocks]),
                    ConcallTranscript.transcript_text.isnot(None))
            .order_by(ConcallTranscript.quarter_date.desc()).all())
    by_stock = {}
    for m in meta:
        by_stock.setdefault(m.stock_id, []).append(m)

    def load_text(r) -> str:
        f = TEXT_DIR / f"{url_key(r.transcript_url)}.txt"
        if f.exists():
            return f.read_text()
        return session.query(ConcallTranscript.transcript_text).filter_by(id=r.id).scalar()

    for stock in stocks:
        rows = by_stock.get(stock.id, [])[:CALLS_PER_STOCK]
        if not rows:
            continue
        need = [r for r in rows if r.status != "completed"]
        if not need and not args.force:
            continue
        texts = {r.id: load_text(r) for r in rows}
        lines = [
            f"# {stock.ticker} — {stock.stock_name}",
            "",
            "Answer the 5 questions for every call marked **ANSWER**. Calls marked CONTEXT are already "
            "summarised; use them only for the quarter-on-quarter comparison.",
            "",
            "## Calls",
        ]
        for r in rows:
            mark = "ANSWER" if (r in need or args.force) else "CONTEXT"
            lines.append(f"- transcript_id={r.id} quarter_date={r.quarter_date} ({quarter_label(r.quarter_date)}) "
                         f"[{mark}] url={r.transcript_url}")
        lines += ["", "## Questions"] + [f"{i}. {q}" for i, q in enumerate(CONCALL_QUESTIONS, 1)]
        for r in rows:
            doc = texts[r.id]
            ev = evidence(doc, args.budget)
            full = "full transcript" if ev == doc else f"retrieved excerpts, {len(ev)}/{len(doc)} chars"
            lines += ["", f"## Transcript {quarter_label(r.quarter_date)} (quarter ended {r.quarter_date}, "
                          f"transcript_id={r.id}) — {full}", "", ev]
        path, content = PACK_DIR / f"{stock.ticker}.md", "\n".join(lines)
        if not path.exists() or path.read_text() != content:
            path.write_text(content)
            made += 1
    session.close()
    log.info(f"Wrote/updated {made} evidence packs to {PACK_DIR.relative_to(ROOT)}")


def pending_packs() -> list[str]:
    """Packs with no answers file, or newer than their answers (a new quarter was packed)."""
    out = []
    for p in PACK_DIR.glob("*.md"):
        a = ANSWER_DIR / f"{p.stem}.json"
        if not a.exists() or a.stat().st_mtime < p.stat().st_mtime:
            out.append(p.stem)
    return sorted(out)


def cmd_search(args):
    """Targeted retrieval over one full transcript, for gaps the evidence pack didn't cover."""
    session = db_session()
    tr = session.get(ConcallTranscript, args.transcript_id)
    session.close()
    if tr is None or not tr.transcript_text:
        sys.exit(f"transcript_id={args.transcript_id} has no stored text")
    chunks = chunk_paragraphs(tr.transcript_text)
    sc = bm25_scores([tokenize(c) for c in chunks], tokenize(args.query))
    for i in sorted(range(len(chunks)), key=lambda i: -sc[i])[: args.k]:
        if sc[i] > 0:
            print(f"--- chunk {i} (score {sc[i]:.1f})\n{chunks[i]}\n")


CLAIM_DIR = DATA / "claims"


def cmd_todo(args):
    """With --claim, marks the returned tickers as in flight so the next scheduled batch skips them
    until they have answers or the claim is older than --claim-ttl minutes (agent died)."""
    CLAIM_DIR.mkdir(exist_ok=True)
    now = time.time()
    todo = [t for t in pending_packs()
            if not ((c := CLAIM_DIR / t).exists() and now - c.stat().st_mtime < args.claim_ttl * 60)]
    if args.limit:
        todo = todo[: args.limit]
    if args.claim:
        for t in todo:
            (CLAIM_DIR / t).touch()
    print(",".join(todo) if args.csv else "\n".join(todo))


# ----------------------------------------------------------------------------- save answers

def validate_answers(payload: dict) -> list[dict]:
    calls = payload.get("calls")
    if not isinstance(calls, list) or not calls:
        raise ValueError("'calls' must be a non-empty list")
    for c in calls:
        a = c.get("answers")
        if not isinstance(a, list) or len(a) != 5 or not all(isinstance(x, str) and len(x.strip()) > 40 for x in a):
            raise ValueError(f"transcript_id={c.get('transcript_id')}: 'answers' must be 5 non-trivial strings")
        if not isinstance(c.get("transcript_id"), int):
            raise ValueError("each call needs an integer transcript_id")
    return calls


def cmd_save(args):
    session = db_session()
    files = sorted(ANSWER_DIR.glob("*.json"))
    if args.tickers:
        wanted = {t.strip().upper() for t in args.tickers.split(",")}
        files = [f for f in files if f.stem in wanted]
    ok = bad = 0
    for f in files:
        try:
            calls = validate_answers(json.loads(f.read_text()))
            for c in calls:
                tr = session.get(ConcallTranscript, c["transcript_id"])
                if tr is None:
                    raise ValueError(f"transcript_id={c['transcript_id']} not found")
                summ = (session.get(ConcallSummary, tr.summary_id) if tr.summary_id else None) or \
                    session.query(ConcallSummary).filter_by(stockid=tr.stock_id, quarter_date=tr.quarter_date).first()
                if summ is None:
                    summ = ConcallSummary(stockid=tr.stock_id, quarter_date=tr.quarter_date)
                    session.add(summ)
                for i, ans in enumerate(c["answers"], 1):
                    setattr(summ, f"answer{i}", ans.strip())
                summ.prev_concall_hisotry = (c.get("prev_concall_history") or "").strip() or None
                summ.concall_url = tr.transcript_url
                summ.document_id = f"concall:{url_key(tr.transcript_url)}"
                session.flush()
                tr.summary_id, tr.status = summ.id, "completed"
            session.commit()
            ok += 1
        except Exception as e:
            session.rollback()
            bad += 1
            log.error(f"{f.name}: {e}")
    session.close()
    log.info(f"Saved {ok} stocks, {bad} failed")


def cmd_status(args):
    with DatabaseConnection.get_engine().connect() as c:
        for q in [
            "SELECT status, count(*) FROM concall_transcript GROUP BY 1 ORDER BY 1",
            "SELECT count(DISTINCT stock_id) AS stocks_with_transcripts FROM concall_transcript WHERE transcript_text IS NOT NULL",
            "SELECT count(DISTINCT stockid) AS stocks_summarised, count(*) AS summaries FROM concall_summary WHERE stockid IS NOT NULL",
        ]:
            print(q.split("FROM")[0].replace("SELECT", "").strip(), "->", [tuple(r) for r in c.execute(text(q))])
    packs, answers = len(list(PACK_DIR.glob("*.md"))), len(list(ANSWER_DIR.glob("*.json")))
    pend, now = pending_packs(), time.time()
    inflight = [t for t in pend if (c := CLAIM_DIR / t).exists() and now - c.stat().st_mtime < 90 * 60]
    print(f"packs={packs} answers={answers} todo={len(pend) - len(inflight)} inflight={len(inflight)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("fetch", "pack", "todo", "save", "status"):
        p = sub.add_parser(name)
        p.add_argument("--tickers")
        p.add_argument("--limit", type=int)
    sub.choices["fetch"].add_argument("--workers", type=int, default=4)
    sub.choices["fetch"].add_argument("--refresh", action="store_true", help="re-extract text from cached PDFs and overwrite stored text")
    sub.choices["pack"].add_argument("--budget", type=int, default=22000, help="max evidence chars per transcript")
    sub.choices["pack"].add_argument("--force", action="store_true", help="re-pack already summarised stocks")
    sub.choices["todo"].add_argument("--csv", action="store_true")
    sub.choices["todo"].add_argument("--claim", action="store_true", help="mark returned tickers in flight")
    sub.choices["todo"].add_argument("--claim-ttl", type=int, default=90, help="minutes before a claim expires")
    sp = sub.add_parser("search", help="BM25 search inside one stored transcript")
    sp.add_argument("transcript_id", type=int)
    sp.add_argument("query")
    sp.add_argument("-k", type=int, default=3)
    args = ap.parse_args()
    {"search": cmd_search, "fetch": cmd_fetch, "pack": cmd_pack, "todo": cmd_todo, "save": cmd_save, "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    main()
