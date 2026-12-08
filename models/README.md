# Stock trend model: how to train and compare iterations

The model predicts, for each NSE 500 stock and date, whether the **close about 3 months (63 trading days) later will be higher than today's close** (UP = 1, DOWN = 0). It uses technical indicators and point-in-time fundamentals, and is trained with XGBoost.

- **Code** lives in [`ml/`](../ml) and is tracked in git.
- **This folder** holds trained models, reports, charts and data caches. It is git-ignored, so none of it gets pushed. Only this README is tracked.
- Preprocessing rules, edge cases and the iteration checklist are in the Claude skill at `.claude/skills/train-stock-direction-model/SKILL.md`.

> **Chosen model: v10 ranker.** It's explained in plain words, with all its numbers and limits, in [`ml/MODEL_CARD_v10_ranker.md`](../ml/MODEL_CARD_v10_ranker.md).
>
> **Update (2026-12-03):** blending v10 with v7 (v13) doesn't beat v10 alone, and Kronos-small (zero-shot, stopped after 13 of 46 dates) ranked last on the clean post-release period. See the iteration log.
>
> **Current status (2026-11-26):** no model predicts absolute UP/DOWN better than "always UP" (58%). The models do **rank** stocks, and **the best is v10, the LambdaMART ranker.** Over 198 test windows (2018–2026), its top 20% beat its bottom 20% by **+6.0 points** of 3-month return, versus +3.1 for a plain momentum rule and +2.6 for the XGBoost classifier. That lead holds with capped returns (+5.3) and with medians (+3.6), in 79% of windows, and in 8 of 9 years. It's strongest in rising markets (+7.2) and weaker but positive in falling ones (+2.9), partly from favouring more volatile, smaller stocks. Use rankings, not BUY/SELL timing. See the [iteration log](#iteration-log).

## 1. Setup (once)

```bash
brew install libomp                     # macOS only: OpenMP runtime XGBoost needs
.venv/bin/pip install -r requirements.txt
```

You also need:
- `DATABASE_URL` in `.env`. Training reads `stocks` and `stock_scrape_data` in a read-only transaction.
- Scraped results for the stocks: run `script4.py` with the API server running.
- Internet access for yfinance prices, the Nifty 500 index, India VIX and NSE's sector CSV.
- For the `valuation` group: screener.in's chart API. That's 2 requests per stock (about 25 minutes for 496 stocks at a polite pace). Results are cached per stock in `models/cache/screener_pe/` and reused for 7 days.

## 2. Train

```bash
.venv/bin/python -m ml.train --iteration v1_tech_fund          # one iteration
.venv/bin/python -m ml.train --iteration v0_technical v2_tech_fund_market
.venv/bin/python -m ml.train --all                             # every config in ml/iterations
.venv/bin/python -m ml.train --all --refresh-data              # ignore today's cache and re-download
.venv/bin/python -m ml.compare                                 # rebuild comparison only
```

- The first run of the day downloads prices and builds the feature table (about 20 seconds).
- Later runs that day reuse `models/cache/`.
- Each iteration takes 15–45 seconds on a laptop.

## 2b. Predict for any stock (average 1–2 weeks, then BUY/SELL)

```bash
.venv/bin/python -m ml.predict --ticker TCS INFY GROWW            # average of the last 10 trading days
.venv/bin/python -m ml.predict --ticker TCS --days 5 --show-days  # ~1 week, and print each day's probability
.venv/bin/python -m ml.predict --ticker TCS --band 0.05           # HOLD when the average is within 0.45-0.55
.venv/bin/python -m ml.predict --csv my_indicators.csv            # your own indicator rows (one per day)
```

How it works:
- It uses `model_final.json` from the latest run of `--iteration` (default `v7_technical_stock_pe`).
- It computes the same features as training, straight from yfinance and screener, so **any NSE stock works, including one the model never saw**.
- It scores each of the last N days, averages the probabilities, and gives BUY (average ≥ 0.5) or SELL.
- Features that can't be computed (for example under 3 years of PE history) are listed in `missing_features` and treated as missing.
- Only technical and valuation models can score a single stock. Fundamental, market, sector and ranking features need the DB or the whole universe on the same day.

Every report shows how accurate this averaging rule was in the backtest, in the "Averaging daily predictions" table. Check that table and the verdict before acting on a signal.

## 2d. Blend trained models and test Kronos

```bash
.venv/bin/python -m ml.blend --name v13_2_blend_80_20 --weights v10_ranker=0.8 v7_technical_stock_pe=0.2
.venv/bin/python -m ml.blend --name v13_4_blend_learned --learn v10_ranker v7_technical_stock_pe
.venv/bin/python -m ml.kronos_eval forecast    # resumable, ~5 min per date on an M3 Pro
.venv/bin/python -m ml.kronos_eval evaluate    # models/kronos/report.md
```

Blends write a normal run folder and leaderboard row. Kronos needs `git clone https://github.com/shiyu-coder/Kronos models/kronos/repo` and `pip install einops==0.8.1` first.

**Kronos-small, zero-shot, stopped early:** 13 dates done, Sep 2025 to Mar 2026, all after its release so it can't have seen this data.
- **Worst of all models:** rank IC −0.10, top − bottom −5.6 points, top beat bottom on 1 of 12 dates. Momentum, v4 and v7 were all positive over the same dates.
- **Why:** its 3-month forecast mostly says that stocks above their 400-day average will fall back (correlation −0.80 with that distance). That's the opposite of the momentum effect.
- **Upstream code issue:** the Kronos repo never calls `eval()`, so dropout stays on during prediction. `ml/kronos_eval.py` fixes this.

## 2c. Detailed review workbook (check the misses by hand)

```bash
.venv/bin/python -m ml.review                      # models/reports/model_review_<date>.xlsx (~1 minute)
.venv/bin/python -m ml.review --min-move 0.25      # list only misses where the stock moved 25%+
```

The workbook has 7 sheets:

| Sheet | What it shows |
|---|---|
| Read me | How to use it, definitions and caveats |
| Model summary | Every model's headline numbers |
| Features | Every input in plain English, with each model's importance rank |
| Stock scorecard | Each stock's accuracy under v4/v5/v6/v7 (red = below 50%) |
| Big misses | The cases to check by hand |
| Windows | Every stock × 15-day window, with all models side by side |
| Latest forecast | What the models predict now, and the reasons |

How the Big misses sheet works:
- A miss is listed when v7 got the direction wrong and the stock moved 15% or more.
- Overlapping windows of the same stock that share the same biggest-move day are merged into one event.
- Each event shows the biggest 1-day move and its date, which is usually the news or event day.
- It also shows splits, bonuses and dividends from yfinance, and flags days that were market-wide.
- Fill in the two yellow columns with what you find.

Formulas are calculated when Excel or Numbers opens the file.

## 3. What happens in a run

| Step | Rule |
|---|---|
| Universe | Active rows in `stocks` (today's Nifty 500 list) |
| Eligibility | Set by `universe` in the config. Rejected stocks go to `excluded_stocks.csv` with a reason. |
| | `results_since_data_start` (v0–v3): quarterly results **and** prices from **Sep 2023** |
| | `min_history` (v4–v5): at least **5 years** of prices, plus screener PE when PE is used |
| Label | `close[t+63] > close[t]` → 1, otherwise 0. Ties are dropped, and the last 63 days have no label yet. |
| Fundamentals | Each quarter counts only from its **SEBI deadline**: 45 days after quarter end, or 60 for March. Shareholding counts from 21 days. |
| PE ratios (`valuation`) | Current PE divided by the **trailing 5-year median PE**, recomputed on each date from past values only (needs 3 years of history), for the stock, Nifty 500 and Nifty 50. Each value is used from the day after its date, and a loss-making PE is left blank. Screener's own "Median PE" isn't used: it's one number for the whole window, so it includes future data. |
| Train window | **2 years**, using only rows whose 3-month outcome was already known on the training day |
| Gap | **0.5 month** (15 days) between training and testing |
| Test window | **0.5 month**, then everything slides forward 0.5 month. That gives 23 windows (Sep 2025 to Aug 2026) for v0–v3, and about 195 windows (Jul 2018 to Aug 2026) for v4–v5. |
| Early stopping | The last 42 days of each training window, purged |
| Forecast | Retrained on the latest 2 years, then predicts every stock on the latest price date |

## 4. Output of every run

`models/<iteration>/<iteration>_<YYYYMMDD-HHMMSS>/`

| File | What it is |
|---|---|
| `report.md` | **Start here.** Verdict checks, headline metrics, charts, data used, setup, test windows, per-stock results, latest forecast, caveats |
| `charts/fold_accuracy.png` | Accuracy per test window against the two baselines |
| `charts/fold_auc.png` | Ranking quality per window (0.5 = coin flip) |
| `charts/top_vs_bottom.png` | 3-month return of the model's top 20% picks against its bottom 20% |
| `charts/calibration.png` | Predicted probability against the actual share that went UP |
| `charts/feature_importance.png` | Top 20 features |
| `charts/per_stock_accuracy.png` | How accuracy spreads across stocks |
| `charts/up_rate_over_time.png` | Market regime: share of stocks that rose over the next 3 months |
| `forecast_latest.csv` | **Output per stock**: prob_up, UP/DOWN, confidence, and the features that pushed each prediction up or down |
| `per_stock_test.csv` | Per-stock test accuracy, actual up rate, average predicted probability and latest forecast |
| `predictions_test.csv` | Every test prediction (date, ticker, prob_up, actual, 3-month return, window) |
| `folds.csv` | Metrics for each test window |
| `features.csv` | Every feature with its group, missing % and importance |
| `excluded_stocks.csv`, `data_issues.csv` | Stocks left out, and individual rows ignored (misaligned scrape rows) |
| `data_summary.json`, `config.json`, `metrics.json` | Counts, date ranges, the exact config, all metrics and git commit |
| `model_final.json` | The trained forecast model (XGBoost) |

Across iterations:

| File | What it is |
|---|---|
| `leaderboard.csv` | One row for every run ever made |
| `comparison.md` | The latest run of each iteration side by side, with links to each report |
| `comparison_summary.png` | AUC and accuracy against baseline for each iteration |
| `comparison_folds.png` | AUC per test window for each iteration |

### How to read the verdict

A run is only promising when it passes **all four** checks. These thresholds are judgement calls, set in `ml/report.py`:

1. **Beats the baseline by at least 1 point.** The baseline is always predicting the training window's more common outcome.
2. **AUC of at least 0.52.** It must rank rising stocks above falling ones.
3. **AUC above 0.5 in at least two-thirds of the test windows.** The result must be consistent, not one lucky stretch.
4. **Top 20% picks beat the bottom 20%** on average 3-month return.

Even with 4 of 4, confirm it on newer data before using it. The test windows overlap, and repeated iterations gradually fit them.

## 5. Add an iteration

1. Copy a config in `ml/iterations/` to `vN_short_name.json`, and change only what you're testing. One idea per iteration keeps comparisons meaningful. Fields and defaults are in `ml/config.py`:
   - `feature_groups`: any of `technical`, `fundamental`, `market`, `sector`, `cross_sectional`, `valuation`
   - `model_type`: which model is trained, see the table below
   - `universe`, `min_history_years`, `require_pe_history`: which stocks are used
   - `screener_days`, `pe_median_years`, `pe_median_min_years`: PE history length and median window
   - `exclude_features`: names from `features.csv`
   - `horizon_days`, `train_months`, `gap_days`, `test_days`, `step_days`
   - `xgb_params`: overrides the defaults
   Model types (`ml/models.py`):

   | `model_type` | What it is | Output |
   |---|---|---|
   | `classifier` (default) | XGBoost, early stopping on the purged tail of each training window | P(UP) |
   | `logistic` | Median impute → quantile-normal transform → L2 logistic regression (`model_params`, e.g. `{"C": 0.05}`) | P(UP) |
   | `random_forest` | XGBoost random-forest mode: 300 bagged depth-8 trees (`model_params`) | P(UP) |
   | `ensemble` | Average of classifier, logistic and random_forest | P(UP) |
   | `ranker` | XGBoost LambdaMART (`rank:ndcg`). It orders stocks on each date by their coming return, graded into `rank_levels` within-date quantiles. | Ranking |
   | `rule` | No learning: rank by `rule_feature` (default `t_ret_126d`, 6-month momentum). The benchmark. | Ranking |

   Ranking outputs become a within-date percentile in `prob_up`, so every metric still works. For these models, accuracy only means "top half", so judge them on AUC within a window, rank IC, and top minus bottom return. Their first verdict check is rank IC ≥ 0.02 instead of beating the baseline.
2. If the idea needs a new feature, add it in `ml/features.py` or `ml/fundamentals.py` with its group's prefix (`t_`, `f_`, `m_`, `s_`, `cs_`, `v_`). Then add a test in `tests/test_ml_pipeline.py`, especially for anything date-related.
3. Run `.venv/bin/python -m ml.train --iteration vN_short_name`.
4. Open `models/comparison.md`, then add a row to the iteration log below. Record what changed, what happened, and whether to keep it.

## Iteration log

**v0–v3:** 415 stocks, 23 test windows (Sep 2025 to Aug 2026), 94,190 test rows. The baseline is 51.8%; always predicting UP scores 47.2%.

| Iteration | What changed | Accuracy | AUC | AUC > 0.5 | Top − bottom 3-month return | Checks | Finding |
|---|---|---|---|---|---|---|---|
| v0_technical | Technical indicators only (28) | 52.1% | 0.541 | 17/23 | **+1.40 pts** | 3/4 | Best stock-picker. Trend features dominate (200-DMA gap, 50 vs 200 DMA, 6-month return). Accuracy only 0.3 points above baseline. |
| v1_tech_fund | + quarterly fundamentals (55) | 48.8% | 0.480 | 12/23 | −0.42 pts | 0/4 | Worse than technicals alone. 4-quarter shareholding changes and earnings yield are blank for every stock until 2025, so blanks act as a period flag (see v3). |
| v2_tech_fund_market | + market regime, sector, same-day ranks (78) | **53.5%** | **0.569** | 16/23 | −0.39 pts | 3/4 | Best accuracy and AUC, mostly from market breadth and Nifty trend (when the whole market moves). Its top picks behave like defensive stocks: they fell less in Oct–Dec 2025 but rose less in the Feb–Apr 2026 rally. |
| v3_no_late_features | v2 minus 12 late-starting features (66) | 52.4% | 0.558 | 15/23 | −1.87 pts | 1/4 | Removing them did not help, so the blanks are not the whole story. Fundamentals with only about 3 years of history are weak here. |

**v4–v7:** 380 stocks with 5+ years of prices and screener PE, 198 test windows (Jul 2018 to Aug 2026), about 730k test rows. The baseline is 57.1%; always predicting UP scores 58.2%. These results are much more trustworthy than v0–v3, because they cover 8 years and several market conditions.

| Iteration | What changed | Accuracy (1 day / 10-day average) | Pooled AUC | AUC within a window | Top − bottom 3-month return (1 day / 10-day average) | Positive in | Finding |
|---|---|---|---|---|---|---|---|
| v4_technical_5y | Technical only (28) | 55.4% / 55.6% | 0.484 | 0.522 | **+2.69 / +2.93 pts** | 138/198 | Best ranker, tied with v7. Weak on absolute direction. |
| v7_technical_stock_pe | Technical + stock PE / 5-year median (29) | 55.4% / 55.6% | 0.488 | 0.524 | +2.56 / +2.68 pts | **140/198** | Same as v4 within noise. The stock PE ratio ranks #13 of 29 features and adds little. |
| v5_technical_pe | Technical + stock, Nifty 500 and Nifty 50 PE ratios (31) | 52.0% / 52.1% | 0.468 | 0.526 | +2.36 / +2.13 pts | 133/198 | The Nifty PE ratios dominate and **time the market wrongly** (2020: 72% of stocks rose, 43% predicted UP; 2023: 79% rose, 49% predicted). Accuracy drops 3.4 points. |
| v6_technical_pe_unseen_stocks | v5, scored only on 76 stocks never trained on | 52.2% / 52.3% | 0.475 | 0.523 | +2.55 / +2.65 pts | 130/198 | Matches v5, so **the model generalises to unseen stocks**. |

**v8–v12, the model-type comparison:** same 380 stocks, 198 windows and inputs as v7 (technical + stock PE ratio). Only the model changes. Columns are the averages per window.

| Iteration | Model | AUC within window | Rank IC | Top − bottom (mean) | Same, returns capped 1–99% | Same, medians | Windows won | Falling / rising markets | Checks |
|---|---|---|---|---|---|---|---|---|---|
| **v10_ranker** | XGBoost LambdaMART | 0.516 | **+0.066** | **+5.89 pts** | **+5.27** | **+3.63** | **79%** | +2.9 / +7.2 | 2/4 |
| v8_momentum_rule | Rank by 6-month return (no ML) | 0.515 | +0.048 | +3.03 | +3.12 | +2.81 | 66% | +4.2 / +2.5 | 2/4 |
| v4_technical_5y | XGBoost classifier | 0.522 | +0.056 | +2.63 | +2.69 | +2.07 | 70% | +5.1 / +1.6 | 2/4 |
| v12_ensemble | Average of XGBoost, logistic and random forest | 0.522 | +0.054 | +2.61 | +2.66 | +2.06 | 67% | – | 1/4 |
| v7_technical_stock_pe | XGBoost classifier | 0.524 | +0.059 | +2.46 | +2.57 | +2.20 | 71% | +5.1 / +1.3 | 1/4 |
| v9_logistic | Logistic regression | 0.516 | +0.041 | +2.66 | +2.54 | +1.84 | 65% | – | 1/4 |
| v11_random_forest | Random forest | 0.523 | +0.052 | +2.30 | +2.35 | +1.95 | 66% | – | 2/4 |

(The leaderboard's top-minus-bottom pools all rows, so its numbers differ slightly: v10 is +6.03 there.)

Findings:
- **The ranker wins on every ranking measure.** It isn't driven by a few huge winners (its top 5 stocks account for 11% of top-group gains), and it's only partly momentum (rank correlation with v8 is 0.35).
- **It tilts toward risk.** Its top picks are 23% more volatile and smaller than average, so its best years are small-cap rallies (2021 +12.8, 2023 +15.4). In 2018 it was −0.3.
- **The XGBoost classifiers are the opposite: defensive.** They're best in falling markets (+5.1, 84–87% of windows won) and weak in rallies. A blend of the ranker and v7 could be steadier in both, and is the obvious next iteration.
- **Plain momentum (v8) beats every classifier** on top − bottom, so for picking stocks, classification adds nothing over a simple rule.
- **Logistic regression, random forest and the ensemble don't beat XGBoost.** The model family matters less than the training objective: ranking beats classification.
- **The ranker fails the two AUC checks.** AUC measures UP/DOWN separation, which a ranker doesn't optimise. Those thresholds were set before the comparison and are left unchanged.

**v13 – blending v10 + v7 predictions** (`python -m ml.blend`). No retraining: each base run's out-of-sample predictions are turned into within-date percentiles and combined with a weighted sum. Same 732k stock-days and 198 windows. The two models disagree enough to try (rank correlation 0.33, 40% overlap in top-20% picks), and they're strong in opposite markets.

| Iteration | Blend | Rank IC | Top − bottom 3m (mean / capped / median) | Windows won | Worst window | Falling / rising | Losing years | 1-year top − bottom |
|---|---|---|---|---|---|---|---|---|
| v10 alone | – | +0.067 | **+5.89 / +5.27 / +3.63** | 79% | −22.7 | +2.9 / **+7.2** | 1 | **+28.0** |
| v13_2_blend_80_20 | 80% v10 + 20% v7 | +0.071 | +5.69 / +5.20 / +3.61 | 79% | **−20.8** | +3.2 / +6.8 | **0** | +26.5 |
| v13_1_blend_70_30 | 70 / 30 | +0.072 | +5.51 / +5.08 / +3.56 | 79% | −20.9 | +3.6 / +6.4 | 1 | +24.1 |
| v13_3_blend_60_40 | 60 / 40 | **+0.073** | +5.38 / +5.00 / +3.54 | 78% | −23.3 | +4.0 / +6.0 | 1 | +23.3 |
| v13_4_blend_learned | Weight learned per window from past outcomes only (the fair test) | +0.063 | +4.53 / +4.41 / +2.92 | 76% | −24.9 | +3.1 / +5.2 | 1 | +20.2 |

Findings:
- **Blending doesn't beat v10.** Each step toward v7 trades top-pick return for a little downside protection. Return per unit of window-to-window volatility is unchanged (0.67–0.68), and the 80/20 differences are within noise.
- **The fair, learned-weight version is clearly worse.** In 2019–21 it leaned on v7 (weight on v10: 0.09–0.22) because v7 looked better on the outcomes known at that time. It only moved to v10 from 2024 (0.6–0.8). Past performance didn't reliably say which model would do better next.
- **Not built: a meta-model (an XGBoost stacker over v10/v7/v8 plus market regime).** Learning even one weight from history hurt, so a more flexible stacker would most likely overfit.
- **Keep v10 as the main model.** v13_2 (80/20) is an optional, slightly smoother variant: no losing year and a smaller worst window, for about 0.2 points less.

Findings that hold for all of v4–v7:
- **Averaging 1–2 weeks** of daily predictions changes accuracy by 0.1–0.2 points. It's harmless but not a fix.
- **Absolute UP/DOWN is mostly market direction.** The models get that wrong, and the market-wide PE features make it worse.
- **Ranking stocks against each other** works modestly and consistently, including on unseen stocks.

**Recommended next steps** (after v7):
1. **Treat the output as a ranking.** Each day, score every stock and buy from the top 20%, avoiding the bottom 20%. Backtest that portfolio with transaction costs and monthly rebalancing. The current metrics already show the spread; a portfolio backtest turns it into a return.
2. **Train for ranking directly:** a label of "beats the median stock over 3 months", or XGBoost's ranking objective, plus same-day ranks (`cs_`) and sector on the 5-year universe.
3. **If absolute timing is still needed,** build a separate small market model (Nifty 500 over 3 months), with FII/DII flows, rates, USD/INR, crude and VIX. Only combine it if it beats "always UP" (58%) on its own.

**Earlier ideas (fundamentals track)**, most promising first:
1. **Longer fundamentals history.** Store 5+ years of quarterly EPS, which screener's EPS chart has, and dated annual P&L. Then YoY growth exists across the whole training window.
2. **Actual result dates.** Screener's EPS series changes on the real announcement day. That allows a `days_since_result` feature and a post-result price reaction.
3. **Longer price-only training.** Technical features don't need fundamentals. Train v0-style on 5–10 years of prices; see the earlier learning-curve test.
4. **Split the job.** A market-direction model (Nifty 500 over 3 months) plus a stock-ranking model, because the market's direction dominates this label.
5. **Tuning:** shallower trees, a stronger `min_child_weight`, and a monotonic constraint on trend features. Do this only after the data changes above.

## Known limitations

- **Survivorship bias:** today's Nifty 500 is used for the past, so stocks that dropped out are missing.
- **Restated numbers:** screener shows restated quarterly figures, not first-reported ones.
- **Conservative result dates:** results count from the legal deadline, not the actual announcement day.
- **Exclusions:** 81 of 496 stocks are left out. 31 have results starting after Sep 2023, 30 listed later, 17 have quarter gaps (demergers, or mixed standalone/consolidated `(S)` columns), and 3 have missing data.
