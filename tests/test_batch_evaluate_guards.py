"""Token guards inside AgentController.batch_evaluate (DB, ingest and DeepSeek mocked) + concall helpers."""
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.controllers import agent_controller as ac
from app.models.agent import BatchQuestionRequest
from app.services import concall_calls

SEP = date(2026, 9, 30)
URL = "https://www.bseindia.com/stockinfo/AnnPdfOpen.aspx?Pname=x.pdf"


@pytest.fixture
def env(monkeypatch):
    state = {"tracking": True, "stored": None, "doc_cache": None, "doc_link": None, "ingested": [], "llm_runs": 0,
             "saved": []}
    monkeypatch.setattr(ac.SummaryCacheService, "get_tracking", staticmethod(lambda t: state["tracking"]))
    monkeypatch.setattr(ac.SummaryCacheService, "get_quarter_answers", staticmethod(lambda t, q: state["stored"]))
    monkeypatch.setattr(ac.SummaryCacheService, "get_cached_answers", staticmethod(lambda d: state["doc_cache"]))
    monkeypatch.setattr(ac.SummaryCacheService, "get_document_link", staticmethod(lambda d: state["doc_link"]))
    monkeypatch.setattr(ac.SummaryCacheService, "save_answers", staticmethod(lambda **k: state["saved"].append(k)))
    monkeypatch.setattr(ac.DatabaseConnection, "is_enabled", staticmethod(lambda: True))

    class FakeGraph:
        def __init__(self, *a):
            pass

        def compile(self):
            return self

        def invoke(self, payload, config=None):
            state["llm_runs"] += 1
            return {"final_answer": f"answer to {payload['query'][:10]}", "iteration_count": 1}

    for name in ("PlannerAgent", "RetrieverAgent", "AnswerAgent", "EvaluatorAgent"):
        monkeypatch.setattr(ac, name, lambda *a, **k: None)
    monkeypatch.setattr(ac, "RAGGraph", FakeGraph)
    monkeypatch.setattr(ac.LLMFactory, "get_deepseek", staticmethod(lambda **k: None))
    monkeypatch.setattr(ac.LLMFactory, "get_evaluator_model", staticmethod(lambda **k: None))
    monkeypatch.setattr(ac.langsmith_config, "get_run_config", lambda **k: None)

    ctrl = object.__new__(ac.AgentController)  # skip __init__ (no vector DB)
    ctrl.vector_db_manager = SimpleNamespace(load_vector_store=lambda d: object())

    def fake_ingest(req):
        state["ingested"].append(req.pdf_url)
        return SimpleNamespace(doc_id="doc:new")

    ctrl.ingest_pdf = fake_ingest
    return ctrl, state


def req(**kw):
    base = dict(ticker="KALYANKJIL", quarter_date=SEP, concall_url=URL)
    base.update(kw)
    return BatchQuestionRequest(**base)


def test_untracked_stock_skips_before_ingest_and_llm(env):
    ctrl, st = env
    st["tracking"] = False
    res = ctrl.batch_evaluate(req())
    assert res.skipped_reason.startswith("stock is not tracked") and res.results == []
    assert st["ingested"] == [] and st["llm_runs"] == 0


def test_unknown_stock_is_404(env):
    ctrl, st = env
    st["tracking"] = None
    with pytest.raises(HTTPException) as e:
        ctrl.batch_evaluate(req())
    assert e.value.status_code == 404


def test_already_summarised_quarter_returns_stored_answers_without_ingest(env):
    ctrl, st = env
    st["stored"] = (["a1", "a2", "a3", "a4", "a5"], "STLTECH-BE", "concall:abc")
    res = ctrl.batch_evaluate(req())
    assert res.cached and [r.answer for r in res.results] == ["a1", "a2", "a3", "a4", "a5"]
    assert res.doc_id == "concall:abc" and st["ingested"] == [] and st["llm_runs"] == 0


def test_dry_run_reports_and_stops(env):
    ctrl, st = env
    res = ctrl.batch_evaluate(req(dry_run=True))
    assert res.skipped_reason.startswith("dry run") and st["ingested"] == [] and st["llm_runs"] == 0


def test_new_quarter_ingests_url_then_runs_and_saves(env):
    ctrl, st = env
    res = ctrl.batch_evaluate(req())
    assert st["ingested"] == [URL] and st["llm_runs"] == 5 and not res.cached and res.doc_id == "doc:new"
    assert st["saved"][0]["quarter_date"] == SEP and st["saved"][0]["ticker"] == "KALYANKJIL"


def test_pdf_viewer_link_is_unwrapped_before_ingest(env):
    ctrl, st = env
    ctrl.batch_evaluate(req(concall_url="https://www.marutisuzuki.com/pdf-viewer?pdf=%2Fc%2FT.pdf"))
    assert st["ingested"] == ["https://www.marutisuzuki.com/c/T.pdf"]


# ------------------------------------------------------------------ doc_id path
def doc_req(**kw):
    base = dict(ticker="KALYANKJIL", quarter_date=SEP, doc_id="doc:old")
    base.update(kw)
    return BatchQuestionRequest(**base)


def test_doc_path_runs_without_tracking_check_or_ingest_and_saves_to_stock_quarter(env):
    ctrl, st = env
    st["tracking"] = False  # would block the ticker path, not this one
    res = ctrl.batch_evaluate(doc_req())
    assert st["llm_runs"] == 5 and st["ingested"] == [] and res.doc_id == "doc:old"
    assert (st["saved"][0]["ticker"], st["saved"][0]["quarter_date"], st["saved"][0]["document_id"]) == \
        ("KALYANKJIL", SEP, "doc:old")


def test_doc_path_returns_quarter_summarised_by_ticker_path(env):
    """Ticker path summarised Sep under another doc_id; a doc_id call for the same quarter must not run again."""
    ctrl, st = env
    st["stored"] = (["a1", "a2", "a3", "a4", "a5"], "KALYANKJIL", "doc:from-url")
    res = ctrl.batch_evaluate(doc_req())
    assert res.cached and res.doc_id == "doc:from-url" and st["llm_runs"] == 0 and st["saved"] == []


def test_doc_path_old_unlinked_doc_row_is_linked_to_stock_quarter(env):
    ctrl, st = env
    st["doc_cache"] = ["c1", "c2", "c3", "c4", "c5"]
    res = ctrl.batch_evaluate(doc_req())
    assert res.cached and st["llm_runs"] == 0
    assert (st["saved"][0]["ticker"], st["saved"][0]["quarter_date"]) == ("KALYANKJIL", SEP)


def test_doc_path_doc_id_of_another_stock_or_quarter_is_409(env):
    ctrl, st = env
    st["doc_link"] = ("TCS", SEP)
    with pytest.raises(HTTPException) as e:
        ctrl.batch_evaluate(doc_req())
    assert e.value.status_code == 409 and st["llm_runs"] == 0


def test_doc_path_unknown_stock_is_404(env):
    ctrl, st = env
    st["tracking"] = None
    with pytest.raises(HTTPException) as e:
        ctrl.batch_evaluate(doc_req())
    assert e.value.status_code == 404


def test_parallel_run_for_same_stock_quarter_is_refused(env):
    ctrl, st = env
    lock = ac._run_locks.setdefault(f"KALYANKJIL|{SEP}", ac.threading.Lock())
    lock.acquire()
    try:
        res = ctrl.batch_evaluate(req())
        assert "already running" in res.skipped_reason and st["llm_runs"] == 0
    finally:
        lock.release()


@pytest.mark.parametrize("kw", [dict(ticker="X", quarter_date=SEP),            # no doc_id / url
                                dict(doc_id="d", quarter_date=SEP),              # no ticker
                                dict(ticker="X", doc_id="d"),                    # no quarter
                                dict(ticker=" ", quarter_date=SEP, doc_id="d")])
def test_request_validation(kw):
    with pytest.raises(ValidationError):
        BatchQuestionRequest(**kw)


# ------------------------------------------------------------------ save: one row per (stock, quarter)
@pytest.fixture
def repo(monkeypatch):
    from app.services import summary_cache_service as scs
    rows = []

    class Repo:
        @staticmethod
        def get_by_stock_and_quarter(session, stock_id, q):
            return next((r for r in rows if r.stockid == stock_id and r.quarter_date == q), None)

        @staticmethod
        def get_by_document_id(session, d):
            return next((r for r in rows if r.document_id == d), None)

        @staticmethod
        def update(session, rid, **kw):
            row = next(r for r in rows if r.id == rid)
            for k, v in kw.items():
                if v is not None:
                    setattr(row, k, v)

        @staticmethod
        def create(session, stock_id=None, **kw):  # the real create() stores stock_id as the stockid column
            rows.append(SimpleNamespace(id=len(rows) + 1, stockid=stock_id, **kw))

    monkeypatch.setattr(scs, "SummaryRepository", Repo)
    monkeypatch.setattr(scs.StockRepository, "get_by_ticker", staticmethod(lambda s, t: SimpleNamespace(id=7)))
    monkeypatch.setattr(scs.DatabaseConnection, "is_enabled", staticmethod(lambda: True))
    monkeypatch.setattr(scs.DatabaseConnection, "get_session", staticmethod(lambda: SimpleNamespace(close=lambda: None)))
    return scs.SummaryCacheService, rows


def test_save_same_quarter_twice_with_different_doc_ids_keeps_one_row(repo):
    svc, rows = repo
    svc.save_answers("doc:a", list("12345"), ticker="X", quarter_date=SEP)
    svc.save_answers("doc:b", list("abcde"), ticker="X", quarter_date=SEP)
    assert len(rows) == 1 and rows[0].document_id == "doc:b" and rows[0].answer1 == "a"


def test_save_links_an_old_doc_only_row(repo):
    svc, rows = repo
    rows.append(SimpleNamespace(id=1, stockid=None, quarter_date=None, document_id="doc:a", concall_url=None))
    svc.save_answers("doc:a", list("12345"), ticker="X", quarter_date=SEP)
    assert len(rows) == 1 and (rows[0].stockid, rows[0].quarter_date) == (7, SEP)


# ------------------------------------------------------------------ concall helpers
@pytest.mark.parametrize("label,quarter", [("Nov 2026", date(2026, 9, 30)), ("Aug 2026", date(2026, 6, 30)),
                                           ("May 2026", date(2026, 3, 31)), ("Feb 2026", date(2025, 12, 31)),
                                           ("bad", None)])
def test_call_month_to_quarter_end(label, quarter):
    assert concall_calls.call_month_to_quarter_end(label) == quarter


def test_latest_concalls_one_per_quarter_newest_first():
    concalls = {"Nov 2026": [{"ppt": "p"}, {"transcript": "t-nov"}], "Oct 2026": [{"transcript": "t-oct-dup"}],
                "Aug 2026": [{"rec": "r"}], "May 2026": [{"transcript": "t-may"}]}
    got = concall_calls.latest_concalls(concalls, n=2)
    assert [(c["label"], c["url"]) for c in got] == [("Nov 2026", "t-nov"), ("May 2026", "t-may")]


def test_unwrap_pdf_viewer():
    assert concall_calls.unwrap_pdf_viewer(
        "https://www.marutisuzuki.com/pdf-viewer?pdf=%2Fcontent%2Fx%2FTranscript_Q2.pdf") == \
        "https://www.marutisuzuki.com/content/x/Transcript_Q2.pdf"
    assert concall_calls.unwrap_pdf_viewer(URL) is None


@pytest.mark.parametrize("given,expected", [(date(2026, 9, 10), SEP), (date(2026, 8, 30), SEP), (date(2026, 7, 1), SEP),
                                            (SEP, SEP), (date(2026, 1, 5), date(2026, 3, 31)),
                                            (date(2026, 5, 31), date(2026, 6, 30)),
                                            (date(2026, 11, 2), date(2026, 12, 31))])
def test_quarter_date_is_rounded_to_quarter_end(given, expected):
    assert BatchQuestionRequest(ticker="X", quarter_date=given, doc_id="d").quarter_date == expected


def test_mid_quarter_date_finds_the_stored_quarter(env):
    ctrl, st = env
    seen = []
    ac.SummaryCacheService.get_quarter_answers = staticmethod(
        lambda t, q: seen.append(q) or (["a1", "a2", "a3", "a4", "a5"], t, "doc:x"))
    res = ctrl.batch_evaluate(req(quarter_date=date(2026, 8, 30)))
    assert res.cached and seen == [SEP] and st["llm_runs"] == 0
