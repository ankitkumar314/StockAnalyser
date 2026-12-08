---
name: concall-summarizer
description: Use when summarising earnings-call (concall) transcripts for stocks in the `stocks` table and storing the five-question answers in `concall_summary` — e.g. "summarise concalls", "run the concall pipeline", "fill concall_summary", "answer the 5 concall questions for TICKER", or refreshing summaries after a new quarter's calls. Covers the fetch → pack → per-stock agent → save workflow in scripts/concall_pipeline.py, and the exact answer format a per-stock summariser must produce. No LLM API key is needed: Claude itself is the summariser.
---

# Concall summariser

Pipeline script: `scripts/concall_pipeline.py` (run from the repo root with the project's Python).
The five questions live in `app/services/concall_questions.py` — the same list `/agent/batch-evaluate`
uses, so `answer1..answer5` mean the same thing whichever path wrote them.

```
fetch  → Screener page → latest 2 calls with a transcript → PDF → cleaned text
         → concall_transcript (transcript_text, status='fetched')         [cached in data/concall/{pdf,text}]
pack   → BM25 retrieval per question over each transcript → data/concall/packs/<TICKER>.md
         (both calls in one pack; whole transcript if it fits the budget)
agent  → ONE agent session per stock reads its pack, writes data/concall/answers/<TICKER>.json,
         runs `save --tickers <TICKER>`
save   → concall_summary row per (stock, quarter); transcript.summary_id linked, status='completed'
```

## Orchestrating (main session)

1. `python scripts/concall_pipeline.py fetch` (all active stocks; `--tickers A,B` / `--limit N` to scope;
   `--workers 4` is gentle enough for Screener). Re-runs only touch new/changed calls.
   Failures go to `data/concall/fetch_errors.jsonl` (scanned PDFs → `no_text`, dead links → `failed`).
2. `python scripts/concall_pipeline.py pack` — only stocks with an un-summarised call get a pack.
3. `python scripts/concall_pipeline.py todo --csv` — tickers still needing answers.
4. Spawn **one background agent per ticker** (separate session per stock; both calls in the same
   session so the quarter-on-quarter comparison is grounded). Run in waves of ~8–10. Prompt:

   > Read `.claude/skills/concall-summarizer/SKILL.md` and follow the "Per-stock summariser" section
   > for ticker `<TICKER>`. Reply with one line only: `<TICKER> OK` or `<TICKER> FAILED: <reason>`.

5. `python scripts/concall_pipeline.py status` to check progress; `save` (no args) re-saves every answers
   file if anything needs repairing.

### Scheduled batch run (one cron firing = at most 20 stocks)

Batches keep the main session's token use bounded: each firing spawns ≤20 agents that reply with one
line each, and never overlaps with the previous batch.

1. `python scripts/concall_pipeline.py pack` (idempotent; picks up stocks the background fetch has added).
2. `python scripts/concall_pipeline.py status` — if `inflight` > 0, the previous batch is still running:
   reply `concall batch: skipped, N in flight` and stop.
3. `python scripts/concall_pipeline.py todo --limit 20 --csv --claim` — claims the next batch
   (claims expire after 90 min, so a crashed agent's stock is retried later).
4. Empty list and `todo=0 inflight=0` and fetch has finished (no `fetch` process in `ps aux`): the run is
   complete — CronList → CronDelete the concall batch job and report the final `status`.
5. Otherwise spawn one background `general-purpose` agent per ticker with the prompt above and
   `model: "sonnet"` (keeps a batch well inside one 5-hour usage window), all in one message. Don't wait on them or read their output files. Reply with one line:
   `concall batch: started N (<first>…<last>)`. FAILED replies from agents: just note the ticker.

New quarter later? Just re-run steps 1–4: the newest call is marked ANSWER, the already-summarised
one is marked CONTEXT and is used only for the comparison.

## Per-stock summariser (one agent session = one stock)

1. Read `data/concall/packs/<TICKER>.md`. It lists the calls (transcript_id, quarter_date, ANSWER/CONTEXT),
   the five questions, then each transcript (full, or BM25-retrieved excerpts marked `[… Q&A …]`).
2. If the excerpts don't cover a question well (common for Q4 risks and Q5 catalysts), look it up:
   `python scripts/concall_pipeline.py search <transcript_id> "capex guidance capacity FY28" -k 3`.
   Prefer 1–3 targeted searches over reading the whole transcript.
3. Write `data/concall/answers/<TICKER>.json` containing **only the ANSWER calls**:

```json
{
  "ticker": "KALYANKJIL",
  "calls": [
    {
      "transcript_id": 3,
      "quarter_date": "2026-09-30",
      "answers": ["<Q1>", "<Q2>", "<Q3>", "<Q4>", "<Q5>"],
      "prev_concall_history": "<comparison with the previous call, see below>"
    }
  ]
}
```

4. Run `python scripts/concall_pipeline.py save --tickers <TICKER>`. If it logs an error, fix the JSON and re-run.
   Run every command in the foreground (never `run_in_background`). Only reply `OK` after `save` has logged
   `Saved 1 stocks, 0 failed`; otherwise reply `FAILED: <reason>`.

### How to write the answers

- **Grounded only in the transcript.** No outside knowledge, no share-price views, no buy/sell calls.
  If the call doesn't address a question, say so in one sentence ("Management did not discuss specific risks
  beyond …") — never invent.
- **Numbers first.** Keep the figures, units and periods exactly as stated (₹ crore, %, bps, YoY/QoQ, GW, MT…).
  Attribute guidance to management ("management guided …", "CFO expects …").
- Markdown bullets, 4–8 per answer, ~120–250 words. Lead with the most material point. No preamble,
  no restating the question.
- Q1 = what happened this quarter (reported numbers, drivers, segments). Q2 = why / how management is steering
  (strategy, operations, cost, mix, balance sheet). Q3 = forward-looking (guidance, capex, capacity, pipeline,
  targets with dates). Q4 = risks and headwinds named by management *and* concerns analysts pressed on.
  Q5 = discrete events/catalysts (launches, approvals, commissioning dates, M&A, fund-raises, policy triggers).
  Avoid repeating the same point across answers.
- **prev_concall_history**
  - For the latest call: 3–6 bullets comparing it with the previous call in the pack — guidance raised/cut/
    maintained, whether last quarter's targets or promises were delivered, new topics vs dropped topics,
    change in tone. Use concrete numbers from both calls.
  - For the oldest call in the pack (no earlier call available): `null`.
