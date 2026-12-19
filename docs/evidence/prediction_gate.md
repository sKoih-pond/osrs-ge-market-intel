# The casual-v2 gate: a model of the chance of profit against casual-v1's own order

19 December 2026. Development weeks were read from a local copy of the record with every idea's 24 hours closed before 12 December 2026 00:00 UTC; the six test days were run once, at the end, on a sealed copy ("Test days" below). Read only throughout. The price data is CC BY-NC-SA 3.0 (ADR-0013) and stays out of git; the figures here are totals and rates only.

Registrations: `docs/registrations/casual-v2.md` and `docs/registrations/prediction-baseline-v1.md`, both written at 08:19 UTC on 19 December. Probe: `docs/research/probes/prediction_gate.py`.

## The gate in plain words

`casual-v1` lists 100 ideas an hour, ranked by promised GP. `casual-v2` is a candidate that asks a different question of the same 100: how likely is each idea to make money at all? A small model (a logistic regression on 17 facts known at the hour, such as the item's record, the margin, recent prices and how much of the market the stack needs) gives each idea a chance `p`. Each hour the candidate keeps the 10 ideas with the best cautious expected GP: the promise times `p`, less the item's usual loss times `1 - p`.

It passes only if both hold on six test days it has never seen (12 to 17 December):

1. **It makes more GP than `casual-v1`'s top 10, by enough that luck is an unlikely reason.** Each day, add up the realised GP of the candidate's 10 picks in every hour and take away the same for `casual-v1`'s top 10. Resample the six days 2,000 times (seed 20261219) and take the 90% range of the mean daily gain. The bottom of that range must be above 0.
2. **Its chances are at least as accurate as the simple baseline's.** The Brier score (the mean squared gap between `p` and what happened) must be no worse than that of `prediction-baseline-v1`, the item's own win rate shrunk towards its group's and then calibrated.

Six days is little evidence, so "not proven" was the expected result before the run, and a fail would have been reported as such. Nothing on the site changes either way: a pass earns a shadow week under a later registration.

## Method (as registered, and how the probe reads it)

- **Pool:** each hour's published ideas. The Old school bond (the not-flippable list) is left out everywhere, as in every paper summary. `casual-v1`'s top 10 is `idea_rank` 1 to 10, as registered. In 577 development hours the bond held one of those ranks, so there `casual-v1` has nine picks. Filling the tenth place from rank 11 is the other reading, and it is reported beside the main figures. The bond does not appear after 4 December in the development data; whether it returns in the test days will only be known from the test run itself.
- **Weeks:** Monday-start UTC. The week of 10 November starts on Monday 9 November, so the five development weeks start on 9, 16, 23 and 30 November and 7 December. The last one has four days (7 to 10 December), as ideas from 11 December had not closed by 12 December.
- **Training:** for a week starting at `W`, published ideas from 3 November whose horizon closed at or before `W - 24 hours` (9,306 rows for the first week, 73,580 for the last).
- **Model:** L2 logistic regression with λ = 1.0 on the coefficients (`0.5 * λ * |b|^2` on the summed log loss), none on the intercept. Newton's method (IRLS), with `X'WX` and `X'(y - p)` summed in DuckDB and the step solved by Gaussian elimination. Every fit stopped in 11 to 13 steps with a largest change below 1e-8, and a final gradient norm below 2e-11.
- **Features:** the 17 registered ones, standardised on the training rows. The three gappy features (run-up, volatility, exit load) are never missing on a published idea from 3 November on (0 of the training and evaluated rows), so their flags are always 0 and their coefficients are 0.
- **Baseline:** built in this probe from its registration, as a cross-check of the baseline's own probe. A group is the item's Execution grade at the hour × the idea's one-coin margin × members, and each record idea counts towards the group of its own margin. An item's side (members or free-to-play) is the one on its latest idea at or before the hour, so a later change of side is never read early. The isotonic map pools ideas with the same `p0` before it merges blocks, is refitted for each Monday week of the idea hour, and is read as a step function. Its calibration rows have no 3 November floor (that is casual-v2's training rule); with one, the week of 9 November would have 5 days of ideas, under the 7 the baseline needs.
- **The weight `a`:** the baseline chooses it from {5, 10, 20, 50, 100} on these weeks, and the choice is the baseline team's. All five were run. Figures are shown for `a = 10`, which gave the lowest calibrated Brier here (0.22571 pooled, against 0.22586 for both `a = 5` and `a = 20`). The registration places the choice at the shrinkage step, and on `p0` before calibration `a = 5` is lowest by a hair (0.23314 against 0.23319), so which Brier decides is open. The other weights change the gain by under 0.5M GP a day and pass in every week.

## Development results (for information; they do not decide the gate)

`a = 10`. Brier on every published idea of the week. Gain is the candidate's net GP a day minus `casual-v1`'s, with its 90% day-block interval.

| Week of | Ideas | Days | Brier model | Brier baseline | Mean daily gain | 90% interval | Precision at 10: model / `casual-v1` | Pass |
|---|---|---|---|---|---|---|---|---|
| 9 Nov | 15,840 | 7 | 0.2199 | 0.2255 | +48.5M | +37.4M to +61.4M | 0.649 / 0.426 | yes |
| 16 Nov | 16,236 | 7 | 0.2194 | 0.2252 | +57.0M | +42.7M to +71.7M | 0.638 / 0.378 | yes |
| 23 Nov | 15,644 | 7 | 0.2214 | 0.2280 | +31.3M | +16.0M to +47.4M | 0.622 / 0.424 | yes |
| 30 Nov | 16,602 | 7 | 0.2206 | 0.2254 | +33.5M | +24.1M to +41.7M | 0.599 / 0.400 | yes |
| 7 Dec | 9,400 | 4 | 0.2181 | 0.2238 | +33.0M | +14.9M to +49.9M | 0.599 / 0.376 | yes |
| All 32 days | 73,722 | 32 | 0.2200 | 0.2257 | +41.4M | +34.8M to +48.4M | 0.623 / 0.402 | yes |

Filling `casual-v1`'s tenth place from rank 11 in the bond's 577 hours (160, 164, 155 and 98 hours in the first four weeks, none in the last) adds a pick that loses on average, so the gain is larger: +54.8M, +60.3M, +33.2M, +34.8M and +33.0M a day by week, and +44.2M (+37.3M to +51.5M) over all 32 days. Every week passes under either reading.

All five weights, every development day pooled:

| `a` | Brier model | Brier baseline | Mean daily gain | 90% interval |
|---|---|---|---|---|
| 5 | 0.2200 | 0.2259 | +41.3M | +34.8M to +48.3M |
| 10 | 0.2200 | 0.2257 | +41.4M | +34.8M to +48.4M |
| 20 | 0.2201 | 0.2259 | +41.4M | +34.8M to +48.4M |
| 50 | 0.2203 | 0.2262 | +41.5M | +34.9M to +48.5M |
| 100 | 0.2206 | 0.2269 | +41.3M | +34.8M to +48.2M |

**Where the gain comes from.** `casual-v1`'s top 10 lost about 37.5M GP a day on paper over these weeks, while the candidate's 10 made about 3.9M. Every one of the 32 days favoured the candidate. The gain is mostly losses avoided: the candidate shares only about 26% of its picks with `casual-v1`'s top 10, and its coefficients favour a margin that is small next to the item's price, which wins more often but promises less.

**Other measures (`a = 10`, all development days):**

- **AUC:** 0.695 for the model, 0.672 for the baseline.
- **Log loss:** 0.628 for the model, 0.640 for the baseline.
- **Baseline:** its Brier skill against the window's average rate is +0.087 to +0.107 in each week, and its p0 before calibration scores 0.2332.
- **Generous fill reading ("matched first"):** the picks were rescored by substitution in `paper.score_sql`, as `picks_candidates.py` does. The gain shrinks to +16.8M a day (+12.0M to +22.2M). Weekly, it ranges from +7.5M (30 November, interval -0.5M to +15.3M) to +26.3M.
- **Interval coverage:** not applicable, because the candidate gives no interval.

**Calibration of the model** (`a = 10`, all development days; mean `p`, then the observed rate):

| Band | n | Mean p | Observed |
|---|---|---|---|
| 0.0 to 0.1 | 513 | 0.079 | 0.055 |
| 0.1 to 0.2 | 3,193 | 0.157 | 0.124 |
| 0.2 to 0.3 | 7,281 | 0.257 | 0.254 |
| 0.3 to 0.4 | 10,962 | 0.351 | 0.377 |
| 0.4 to 0.5 | 12,449 | 0.451 | 0.472 |
| 0.5 to 0.6 | 14,908 | 0.551 | 0.562 |
| 0.6 to 0.7 | 13,991 | 0.648 | 0.636 |
| 0.7 to 0.8 | 8,603 | 0.741 | 0.716 |
| 0.8 to 0.9 | 747 | 0.829 | 0.755 |
| 0.9 to 1.0 | 1,075 | 0.997 | 0.984 |

**Coefficients** (standardised; `a = 10`, the fit for the week of 7 December, with the range over the five weekly fits):

| Feature | Coefficient | Range |
|---|---|---|
| intercept | 0.133 | 0.095 to 0.137 |
| p0 | 0.557 | 0.509 to 0.565 |
| log(1 + filled ideas) | 0.119 | 0.097 to 0.121 |
| capture | -0.118 | -0.127 to -0.089 |
| log(1 + margin in coins) | -2.419 | -2.850 to -2.320 |
| margin share of the buy | 0.018 | 0.017 to 0.184 |
| log10(buy price) | 2.285 | 2.159 to 2.651 |
| exit load | 0.034 | -0.054 to 0.046 |
| run-up | -0.033 | -0.047 to 0.013 |
| volatility | 0.071 | 0.054 to 0.071 |
| Data grade A | 0.037 | 0.037 to 0.049 |
| sin(hour) | 0.020 | 0.020 to 0.046 |
| cos(hour) | 0.070 | 0.054 to 0.070 |
| members | 0.048 | 0.045 to 0.081 |
| one-coin margin | 0.973 | 0.730 to 0.973 |
| missing flags (3) | 0 | always 0 |

The two largest terms work against each other: a wide margin in coins lowers the chance of profit, and a dear item raises it. Read together, they say that a margin that is large compared with the item's price is the one that fails.

## Checks

- The running-sum records match `paper.grade_sql` (counts, wins, losses, realised GP and the grade) for every item at three hours (9 November 00:00, 25 November 13:00, 10 December 23:00).
- The 24-hour instant-buy volume matches picks-v2's `hour_volume` for every idea at 30 November 17:00.
- Rescoring the picks at the policy's own 10% share reproduces `paper-v1`'s realised GP for all 12,981 of them before the matched-first reading is taken.
- The test path was run on development data twice. With `--test-start 2026-12-07T00:00:00+00:00 --test-end 2026-12-11T00:00:00+00:00` and `a = 20`, it reproduced the development week of 7 December to every reported figure. A rehearsal shaped like the test days, Saturday 5 to Thursday 10 December with `a = 10`, built two calibration maps (weeks of 30 November and 7 December) and gave a baseline to every idea. Its baseline estimates for 7 to 10 December matched the development run's for all 9,400 ideas.
- Test mode refuses to run without `--alpha`. If the matched-first rescoring fails, it is recorded as not computed and the gate figures are still written.
- Runtime: 3 minutes 17 seconds for all five weights in the final run (3 to 5 minutes in earlier runs), about 20 seconds of it to build records and features.

## Corrections after review

An independent check and a review of the probe found two faults and one reading that was not the literal one. All three were changed before the figures above were taken:

- **Tied `p0` in the isotonic map.** Ties were pooled only until a backward merge took the first of them into an earlier block; later ideas with the same `p0` then started a block of their own. Ties are common (every item with no record of its own gets its group's rate exactly), so the review counted up to 7,551 of a week's 15,840 baseline estimates that moved. The baseline's Brier moved by at most 0.00005 in any week and weight, and no verdict changed.
- **An item's side read from the whole file.** The members flag of a group came from every idea of the item in the file, later ones included. One item changed side in development (from members to free-to-play on 30 November), so the old rule kept its record in the members groups after the change. In the test run the same rule could have read a change from the test days. The flag now comes from the item's latest idea at or before the hour; the development figures moved in the fifth decimal place at most.

- **`casual-v1`'s top 10 where the bond held a rank.** The first draft filled the tenth place from rank 11. The registration names `idea_rank` 1 to 10, so that is now the main reading, with nine picks in those hours. This lowers the pooled gain from +44.2M to +41.4M a day (the check had found the same 41.4M); the filled reading is still reported. Keeping the bond in `casual-v1`'s ten at its paper GP would be one-sided, as the candidate cannot pick it, and is not used.

One reading is kept as registered: the baseline's map is fitted for each week, so its map for 14 to 17 December uses ideas from 12 and 13 December, which the candidate's single fit does not.

## Test days (12 to 17 December): the gate passes

Run once on 19 December 2026 at 09:29 UTC, from commit `34144df` of this branch, with `a = 10` (the baseline's development choice). The input was the sealed copy of the record: the whole record pulled read-only at 08:17 UTC and scored to 18 December 07:00. Both registrations were committed at 08:19 UTC (`74cdc1d`) and merged to main at 08:28 UTC (`57294a9`), before this run. The model was fitted once:
- **training rows:** 85,380 published ideas, horizon at or before 11 December 00:00;
- **convergence:** 10 Newton steps, final gradient norm 7.5e-12.

The test days have 137 published hours, 13,700 ideas. Seven hours of the 144 never went live. The Old school bond did not appear.

| Gate condition | Candidate | `casual-v1` / baseline | Verdict |
|---|---|---|---|
| 1. Mean daily gain, top 10 per hour | +31,917,231 GP a day | 90% interval +24,077,220 to +39,175,009 | **pass** (lower end above 0) |
| 2. Brier, published ideas | 0.21889 | 0.22365 (calibrated baseline) | **pass** (no worse) |

**`casual-v2` passes the registered gate.**

Daily gain, candidate minus `casual-v1`, in GP:

| Day | Candidate's 10 | `casual-v1`'s 10 | Gain |
|---|---|---|---|
| 12 Dec | +7,764,499 | -22,782,005 | +30,546,504 |
| 13 Dec | +2,597,488 | -43,108,596 | +45,706,084 |
| 14 Dec | +5,694,571 | -16,615,987 | +22,310,558 |
| 15 Dec | +1,287,013 | -36,410,114 | +37,697,127 |
| 16 Dec | +8,672,271 | -5,380,316 | +14,052,587 |
| 17 Dec | +3,496,789 | -37,693,738 | +41,190,527 |

Secondary measures, published ideas:
- **Precision at 10:** 0.637 for the candidate, 0.401 for `casual-v1`. They share 31.9% of their picks.
- **AUC:** 0.698 for the model, 0.679 for the baseline. **Log loss:** 0.625 against 0.637.
- **Calibration:** every model band with at least 200 ideas sits within 2.7 points of its observed rate. The largest gap is 0.4 to 0.5, with mean `p` 0.453 against 0.479 observed.
- **Matched first** (the generous fill reading): a gain of +10,814,750 GP a day (90% interval +5,289,065 to +15,988,862). The gain is smaller, but it is still above 0.
- **Interval coverage:** not applicable; the candidate gives no interval.

**What the pass means, and what it does not.**
- **Where the gain comes from:** it comes mostly from leaving out ideas that lose. `casual-v1`'s top 10 lost about 27.0M GP a day on paper over these six days, while the candidate's 10 made about +4.9M. The candidate does not find big winners. It mostly avoids ideas with a wide margin for their price. Its two largest weights are on the margin in coins (wider, less likely to pay off) and the buy price (dearer, more likely). Together they act much like the margin as a share of the price.
- **Limits:**
  - Six day-blocks are few, although every one of them favoured the candidate, as did all 32 development days.
  - The outcome is `paper-v1`'s simulated fill, not real trades.
- **The site does not change.** Under ADR-0010, a pass earns only a **shadow week**: `casual-v2` is computed every hour beside `casual-v1`, unpublished, under a new registration with new test days. Only after that can a ranking change be proposed.

**Independent checks of this run:**
- **Gain, interval and precision:** recomputed in separate code from the sealed `paper_scored.parquet`. The candidate's top-10 flags came from the probe's per-idea output; `casual-v1`'s top 10 and every realised GP came straight from the record. The daily gains, the mean (31,917,231), the 90% interval (24,077,220 to 39,175,009) and both precisions match exactly.
- **Condition 2 against the registered baseline itself:** `docs/research/probes/prediction_baseline.py` (a separate implementation, blind-checked) gives 0.22367 on the same 13,700 ideas, against this probe's own baseline at 0.22365. The model's 0.21889 is lower than both, so the verdict does not depend on which baseline is used.
- **The two baselines, idea by idea (development, `a = 10`):** they read "the group's rate" differently, so `p0` differs on individual ideas. This probe counts each record idea towards the group of its own margin; the baseline probe pools the whole records of the items whose idea at the hour is in the group. Their `p0` correlates at 0.9995, and their pooled Brier scores are 0.22571 and 0.22573. The registration's wording ("pooled `k / n` over every item's record in the group") fits the baseline probe's reading more closely. Its figures are the ones to quote for the baseline.

The command, from the repository root:

```
PYTHONPATH=src .venv/bin/python docs/research/probes/prediction_gate.py \
  --data <sealed folder> --out <out>/b_test.json \
  --alpha 10 --test-start 2026-12-12T00:00:00+00:00 --test-end 2026-12-18T00:00:00+00:00
```

Sealed inputs (SHA-256):
- `paper_scored.parquet`: `c480ad82048d1dd9408fed77335aab4dc3c79c97c2284699f403a3e9ebbe1ca9` (1,026,690 rows)
- `market_snapshot.parquet`: `28dd7002cbc92cd330a78737ff144fe5ea55ca7df4a242ec6d2bd235cb78b028`
- `prices_5m.parquet`: `7d40b562388309df7df1fcdb09095b86d1533abec6a902454a9fe8e0d2a0bcbd` (30,170,713 rows)
- `task_runs.parquet`: `4b33719bb35d1550b61011a026129c28e45c88af0a6a14385906f7eb38ca381e`

## Development inputs (SHA-256)

- `paper_scored.parquet`: `99dd65ae63d305d255ae8ab29e95129a0c9d0eb53d8dd41a197101f7752617a1` (909,032 rows)
- `market_snapshot.parquet`: `ca3da68f830b6a525a64e2e82ee47dae9a4c1c1001e14e6a10dfa6a0d580b88c`
- `prices_5m.parquet`: `a6fe25c715353b99a777a8ce2cd0b6b0d25fae1962f413d263141850f9054eb7` (26,603,253 rows)
- `task_runs.parquet`: `1a481f6828d2a8a7823904ff54fd2575b25b12a5f1b2a6d86c674831d0119084`
