# StockAnalyser — Accuracy & Capability Improvement Report

*Generated 2026-11-19 — based on a full read of `app/`, `tests/`, and the v3 "Full Portfolio Intelligence" release currently on `v3-portfolio-intelligence`.*

## Your stated goal, restated

1. Find **good opportunities in the market** using technical + fundamental analysis, with an AI concall summary layered on top.
2. Track your **actual Kite portfolio** against that same analysis (not a separate toy model).

Everything below is organized around those two goals. Findings are grouped by severity: **critical** (silently wrong or dead numbers today), **accuracy** (numbers are right but could be materially better), and **capability gap** (things you need for goal #1 that don't exist yet at all).

---

## 🔴 Critical — fix before trusting any score

### 1. The "Quality" pillar is dead in production (always `None`)

`ScorecardService.quality_score()` is weighted **25%** of the composite score and depends on ROCE, Debt/Equity, CFO/PAT, and Cash Conversion Cycle (`app/services/scorecard_service.py:55-69`). Those all come from `FundamentalAnalysisService.quality_profile()`, which reads `data["balance-sheet"]`, `data["cash-flow"]`, `data["ratios"]` (`app/services/fundamental_analysis_service.py:95-138`).

Tracing the actual data path:
- `Scraper_service.py` **does** scrape balance-sheet / cash-flow / ratios sections off screener.in (it generically parses every `<section id=...>` table).
- But `StockScrapeData` (`app/database/models.py`) only has columns for `quarter_result`, `growth_sales`, `growth_net_profit`, `growth_operating_profit`, `shareholding_pattern`, `profit_loss`, `months`. **There is no column for balance-sheet, cash-flow, or ratios.**
- `stock_scrape_data_service.save_scrape_result()` only extracts the 7 fields above — balance-sheet/cash-flow/ratios are scraped into memory and then thrown away before they ever reach the DB.
- `StockReportService._get_stock_context()` (`app/services/stock_report_service.py:424-433`) confirms this in a comment: *"balance-sheet / cash-flow / ratios are not persisted in stock_scrape_data yet; fundamentals degrade gracefully."*

**Effect:** every real `/portfolio/report` call has `roce_latest_percent`, `debt_to_equity`, `cfo_to_pat_percent`, `cash_conversion_cycle_latest` = `None`. `quality_score()` returns `None`, and `ScorecardService.build()` silently **re-normalizes the composite over the remaining 3 pillars** (`scored = {k: v for k, v in pillars.items() if v is not None}`). That means every stance you've seen so far is really a growth+technicals+valuation score wearing a "4-pillar" label — quality (profitability durability, leverage, cash conversion) has never once influenced a stance. For a fundamentals-driven decision this is the single highest-leverage fix in the repo.

**Fix:** add `balance_sheet`, `cash_flow`, `ratios` JSONB columns to `StockScrapeData`, persist them in `save_scrape_result`, pass them through in `_get_stock_context`. Everything downstream (`quality_profile`, `flags`, scorecard) already expects the exact screener.in key names (`"ROCE %"`, `"Cash from Operating Activity"`, `"Free Cash Flow"`, `"Cash Conversion Cycle"`, `"Debtor Days"`, `"Equity Capital"`, `"Reserves"`, `"Borrowings"`) — no key renaming needed, this is a pure plumbing fix.

### 2. Two independent technical-indicator engines that can disagree

- `app/services/technicalIndicator_service.py` — hand-rolled MACD/RSI/ATR, used by the scorecard, `portfolio_analysis_service.py`, and `stock_report_service.py`.
- `app/quant/indicators/{macd,rsi,atr,adx,bollinger_bands}.py` — proper OOP classes using pandas `.ewm(adjust=False)`, used only by `GET /technical-analysis/{ticker}` for charts.

Both claim to compute "RSI-14" and "MACD(12,26,9)" for the same stock, with different warm-up/seeding logic (`_ema_series` in `technicalIndicator_service.py` seeds the EMA with the first raw close instead of a proper warm-up window). With ~1y of history the seeding error decays to negligible by the time it reaches "latest," so today's numbers are *probably* close — but the moment you query both endpoints for the same ticker on the same day, you can get two different RSI/MACD values with no way to know which one is "correct," and any future tweak to one engine silently diverges from the other. This is a correctness trap waiting to bite, not just duplication.

**Fix:** delete `technicalIndicator_service.py` and have the scorecard/report pipeline call the `app/quant/indicators` classes directly (they're already unit-tested in `tests/test_quant_indicators.py`). One engine, one set of numbers, everywhere.

### 3. `MarketDataService` has no caching, no retry, and an unpinned `auto_adjust`

`app/services/market_data_service.py:44` calls `yf.download(ticker, period=period, interval=interval)` with no `auto_adjust` argument. yfinance changed this default (split/dividend-adjusted OHLC vs raw) across versions — whichever your installed version defaults to is silently baked into every DMA/MACD/RSI/support-resistance number with zero record of which mode was used. There's also no caching: `GET /portfolio/report` calls this once per holding, live, on every request, with no backoff — a flaky/rate-limited response (yfinance is known to throttle) turns into a missing/stale indicator for that one holding with no retry.

**Fix:** pin `auto_adjust=False` (or `True` — just pick one and comment why), add a short-TTL cache (even an in-memory dict keyed by `ticker:period:interval:date` is enough — prices don't need re-fetching more than once per day for this use case), and wrap `yf.download` in one retry with backoff.

---

## 🟡 Accuracy — numbers are directionally right, could be sharper

### Technical analysis
- **No relative strength vs. index.** You compute absolute RSI/MACD/DMA per stock but never compare the stock's return to Nifty 50/500 over the same window — yet `ScreenerPEService` already fetches Nifty PE series, so the index data pipe exists. Add a "relative strength vs Nifty" line (e.g. 1/3/6-month stock return minus index return) — this is usually a stronger "is this actually a good opportunity" signal than any single-stock oscillator.
- **Volume is fetched but barely used.** `avg_volume_20d` is computed and returned but never scored or flagged. A breakout/breakdown through support/resistance on 3x average volume is meaningfully different from one on thin volume — worth a flag in `ScorecardService.watch_triggers`.
- **Support/resistance via naive swing-window scan** (`_swing_levels`, window=5) will flag noisy micro-swings on volatile names. A pivot-point or ATR-filtered swing detection (only count a swing if it moves > 1×ATR from the prior pivot) would cut false support/resistance levels substantially.
- **DMA-200 on `period="1y"`** — 1 year of trading days (~250) leaves only ~50 bars of buffer past the 200-day window; any gap in yfinance data (a stock with a trading halt, a delisting/relisting) silently returns `None` for `dma_200`/`dma_crossover`. Fetch `period="2y"` and just slice to the latest when you only need 1y for display — cheap insurance against a flaky `None`.

### Fundamental analysis
- **PEG falls back to a single YoY growth number** (`valuation_profile`: `growth.get("profit_cagr_3y") or growth.get("net_profit_ttm_growth_percent")`) when 3y profit history isn't available. A single volatile quarter's YoY profit growth (e.g. off a low base) can produce a wildly misleading PEG. Worth a floor/cap (e.g. clamp growth used for PEG to [-30%, 60%]) or just suppressing PEG entirely rather than falling back to a noisy number.
- **No promoter pledge %.** Screener.in's shareholding section typically includes "Pledged %" alongside Promoters/FII/DII/Public — this is one of the highest-signal red flags in Indian-market fundamental investing (rising pledge = distress) and the scraper already touches that table; `shareholding_profile` just doesn't extract it yet.
- **No interest coverage ratio.** You track Debt/Equity but not EBIT/Interest — a company can have modest D/E and still be in trouble if rates rose and coverage collapsed. Screener's ratios section usually has "Interest" in the P&L; cheap to add once gap #1 above is fixed.
- **Flags thresholds are fixed constants** (e.g. `roce >= 18` is "healthy" regardless of sector). Capital-intensive sectors (infra, utilities) structurally run lower ROCE than asset-light ones (IT, FMCG) — a single global threshold will mislabel entire sectors. If you don't have sector tagging yet, at minimum store sector on the `stocks` table so thresholds can later be sector-relative.

### Concall summary (RAG)
- **The 5 questions never change** (`STATIC_QUESTIONS` in `agent_controller.py:148-154`) regardless of what the company actually discussed. For a quarter with a major one-off event (acquisition, regulatory action, management exit) none of the 5 fixed questions are guaranteed to surface it — the retriever will just stretch to answer a generic question against whatever's semantically closest. Consider a 6th free-form question like "What is the single most important thing management said that isn't captured by the above?" or a lightweight topic-extraction pass before the fixed Q&A.
- **Evaluator grounding check is regex over free text** (`evaluatorAgent.py`: `re.search(r'GROUNDED:\s*(YES|NO)', ...)`). If the LLM's output format drifts even slightly (a model update, a prompt change), grounding silently defaults to `False`/hallucination `True` (see the `except` fallback) and you lose answers that were actually fine. Moving to structured/JSON-mode output for the evaluator would remove this fragility entirely.
- **No run-to-run comparison.** You cache one summary per `doc_id`, but there's nothing that diffs this quarter's management commentary against last quarter's on the same 5 questions (e.g. "guidance last quarter said X, this quarter says Y"). That comparison is exactly what an analyst does by hand and is one of the highest-value additions you could make here — the data (5 answers × multiple quarters) is already sitting in `concall_summary`.

---

## 🟢 Capability gaps — things your stated goal needs that don't exist yet

### 1. There is no "find new opportunities" path — only "deep-dive on what I already picked"

Every analysis endpoint (`/technical-analysis/{ticker}`, `/fundamental-analysis/{ticker}`, `/portfolio/report`) requires you to already know the ticker, and `/portfolio/report` only ever looks at symbols already in your Kite holdings. Nothing in the repo scans a universe (Nifty 500, or even just the stocks already in your `stocks` table from prior scrapes) and ranks them by the scorecard to surface **new** ideas. This is the gap directly blocking your stated goal #1 ("find good opportunities in the market") — right now the system can only tell you more about stocks you've already found elsewhere.

**Concretely buildable today** because every piece already exists: loop `StockRepository.get_all()` (or a static Nifty 500 list) → run `FundamentalAnalysisService.analyze()` + `TechnicalIndicatorService` (post-fix) + `ScorecardService.build()` for each → sort by composite score → return top N with their red flags/positives. This is a few hours of wiring, not new analytical logic.

### 2. No portfolio history / no way to check if the scorecard was ever right

`KiteService.get_portfolio()` is always a live snapshot; nothing persists it over time. You can't answer "did the stocks I scored 8/10 three months ago actually outperform the ones I scored 4/10?" — which is the only real way to know if your scoring weights (30/25/20/25 in `ScorecardService.build`) are any good. A daily snapshot table (`portfolio_snapshot`: date, symbol, value, composite_score, stance) costs almost nothing to add and is what turns "a scorecard" into "a scorecard you can calibrate."

### 3. No benchmark-relative portfolio return

`calculate_portfolio_totals` gives absolute P&L but never compares it to Nifty 50/500 over the same holding period — again, the PE/index data pipe already exists via `ScreenerPEService`/`NiftyPE`, just not wired to portfolio returns. "+12% P&L" means something very different in a year the index did +25% vs +3%.

### 4. No alerting on watch triggers

`ScorecardService.watch_triggers()` already generates exactly the right alerts (200-DMA breach, RSI overbought, support break, concentration threshold) — but they only surface when you manually hit `/portfolio/report`. There's no scheduled job or notification (even a daily cron that diffs today's triggers against yesterday's and emails/logs the new ones) to make this proactive instead of pull-based.

---

## Engineering hygiene (quick, worth doing alongside the above)

- **No tests for the newest modules.** `app/quant/fundamental/*`, `app/services/screener_pe_service.py`, and `app/controllers/fundamental_analysis_controller.py` are all uncommitted and have zero test coverage, unlike the rest of `app/quant` and `app/services`. Given these are pure/stdlib-friendly by design (your own docstrings say so), they're cheap to test — do it before merging.
- **Two parallel "portfolio analysis" pipelines**: `portfolio_analysis_service.py` (v2, LLM-only short views, dummy-shaped indicator calls) vs `stock_report_service.py` (v3, full scorecard + fundamentals). Both are wired into `main.py` and reachable via `/portfolio/analysis` and `/portfolio/report`. Decide whether v2 is retired or intentionally kept as a "quick/cheap" mode — right now a future reader can't tell which one is authoritative.
- **Repo-root clutter in git status**: `script.py`, `script2.py`, `test.js`, `.DS_Store` are untracked at the repo root. Worth a decision (delete, move to `scripts/`, or `.gitignore`) before they get accidentally committed.
- **`.DS_Store` should be gitignored** (macOS artifact, no value in version control).

---

## Suggested roadmap (in priority order)

**Phase 1 — stop trusting wrong numbers (do this first, ~1-2 days)**
1. Add `balance_sheet` / `cash_flow` / `ratios` JSONB columns to `StockScrapeData`; wire them through `save_scrape_result` and `_get_stock_context`. Re-run `/portfolio/report` and confirm `quality_score` is no longer always `None`.
2. Pin `yf.download(..., auto_adjust=False)` (or `True` — just decide) in `MarketDataService.get_history`.
3. Retire `technicalIndicator_service.py`; point `ScorecardService`, `portfolio_analysis_service.py`, and `stock_report_service.py` at `app/quant/indicators` directly.

**Phase 2 — sharpen the signals (~3-5 days)**
4. Add relative-strength-vs-Nifty to the technical pillar.
5. Extract promoter pledge % and interest coverage into `quality_profile`/`flags`.
6. Add a short-TTL cache + retry around `MarketDataService`.
7. Write tests for `app/quant/fundamental/*` and `screener_pe_service.py`.

**Phase 3 — the actual "find opportunities" + "track against analysis" features (~1-2 weeks)**
8. Build a universe screener: score every stock in `stocks` (or a Nifty 500 list) and rank by composite score → surfaces new ideas, not just re-analysis of what you already hold.
9. Add a `portfolio_snapshot` table + daily job to persist Kite holdings + scorecard over time → lets you measure whether the scoring actually predicts anything.
10. Add benchmark-relative return (portfolio P&L % vs Nifty 50/500 over the same window) to the portfolio rollup.
11. Add a scheduled watch-trigger diff (new triggers since yesterday) as a notification, instead of pull-only via the report endpoint.
12. (Stretch) Quarter-over-quarter concall diffing: "what changed in management's answer to the same 5 questions since last quarter."

---

## File reference index (for implementation)

| Area | Key files |
|---|---|
| Quality-pillar data gap | `app/database/models.py` (StockScrapeData), `app/services/stock_scrape_data_service.py`, `app/services/stock_report_service.py:424-433` |
| Duplicate indicator engines | `app/services/technicalIndicator_service.py` vs `app/quant/indicators/*` |
| Market data fetch | `app/services/market_data_service.py` |
| Scorecard weights/thresholds | `app/services/scorecard_service.py` |
| Fundamental derived metrics | `app/services/fundamental_analysis_service.py` |
| Concall fixed questions | `app/controllers/agent_controller.py:148-154` |
| Evaluator grounding | `app/agenticAI/Agents/evaluatorAgent.py` |
| Kite portfolio math | `app/services/kite_service.py` |
| Report stitching | `app/services/stock_report_service.py` |
| PE/index data (reusable for benchmarking) | `app/services/screener_pe_service.py` |

*Not investment advice — this report is about the engineering and data-quality of the analysis pipeline, not stock recommendations.*
