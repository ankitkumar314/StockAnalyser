"""
Pure helpers for earnings-call (concall) links scraped from screener.in. No network calls here.
Used by ScraperService.scrape() (adds `latest_concalls` to the scrape result), /agent/batch-evaluate
(PDF-viewer links) and scripts/concall_pipeline.py, so every path maps calls to the same quarters.
"""
from datetime import date, datetime
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urljoin, urlparse


def call_month_to_quarter_end(label: str) -> Optional[date]:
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


def unwrap_pdf_viewer(url: str) -> Optional[str]:
    """
    Some companies link a PDF *viewer* page instead of the file, e.g. Maruti:
    https://www.marutisuzuki.com/pdf-viewer?pdf=%2Fcontent%2Fdam%2F...%2FTranscript.pdf
    Returns the direct PDF URL carried in the query string, or None.
    """
    parts = urlparse(url or "")
    for key in ("pdf", "file", "url", "src", "doc"):
        for val in parse_qs(parts.query).get(key, []):
            if ".pdf" in val.lower():
                return urljoin(f"{parts.scheme}://{parts.netloc}/", val)
    return None


def latest_concalls(concalls: Dict, n: int = 2) -> List[Dict]:
    """
    From ScraperService.parse_concalls() output ({"Nov 2026": [{"transcript": url, ...}], ...}, newest first),
    the latest n calls that have a transcript, one per quarter:
    [{"label": "Nov 2026", "quarter_date": date(2026, 9, 30), "url": "<transcript url>"}]
    """
    calls, seen = [], set()
    for label, docs in (concalls or {}).items():
        q = call_month_to_quarter_end(label)
        url = next((d["transcript"] for d in docs if d.get("transcript")), None)
        if not q or not url or q in seen:
            continue
        seen.add(q)
        calls.append({"label": label, "quarter_date": q, "url": url})
        if len(calls) == n:
            break
    return calls
