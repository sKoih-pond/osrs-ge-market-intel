# The chance that an idea makes money: the baseline (`prediction-baseline-v1`)

Run on 19 December 2026, read only, on the development copy of the paper record: ideas whose 24-hour horizon closed before 12 December 2026 00:00 UTC. The price data is CC BY-NC-SA 3.0 (ADR-0013) and stays out of git. Every figure here is an aggregate; no idea-level rows or prices are reproduced. The method is fixed by `docs/registrations/prediction-baseline-v1.md` (commit `4d17af7`) and run by `docs/research/probes/prediction_baseline.py`. The test days (12 to 17 December) were run once, at the end, on a sealed copy; their results are in "Test days" below.

## What is measured

For each idea, `y = 1` when its realised GP under `paper-v1` is above 0. A loss, a flat result and an idea that never fills count as 0. The estimate `p` is built at the idea's hour from what was known then:

1. the item's own record over the Execution grade's window (ideas of the last 14 days whose horizon has closed): `n` ideas, `k` of them made money;
2. a group rate `m_g`, pooled over every item whose idea at that hour shares its Execution grade, its one-coin or wider margin, and members or free-to-play;
3. `p0 = (k + a * m_g) / (n + a)`, which pulls a thin record towards its group;
4. a monotone map from `p0` to the observed hit rate, fitted each week on the published ideas of the 21 days before it, clipped to 1% and 99%.

In plain words:

- **Brier score:** the mean squared gap between `p` and what happened (1 or 0). Lower is better. Saying 50% every time scores 0.25.
- **Brier skill:** how much lower the Brier score is than always saying the average hit rate of the calibration window. Above 0 means `p` beats the average; 0.09 means 9% lower.
- **Reliability, resolution, uncertainty (Murphy):** Brier = reliability - resolution + uncertainty. Reliability is how far `p` sits from the observed rate of ideas given that `p` (small is good). Resolution is how far those observed rates spread from the overall rate (large is good). Uncertainty is the part no forecast can remove.
- **AUC:** the chance that a random idea that made money got a higher `p` than a random idea that did not. 0.5 is a coin toss, 1 is a perfect ranking.
- **Precision at 10:** the share of each hour's top ten published ideas (by `idea_rank`, the site's own order) that made money. It measures `casual-v1`'s ranking, not `p`, so it does not change with `a`.
- **Fill rate, profit rate, win rate of filled:** the share of ideas that bought anything, the share that made money, and the share of filled ideas that made money.
- **Error of the promise:** the mean absolute gap between promised and realised GP, and the median of realised over promised (an idea that never fills counts as 0).

## The weeks

A week (UTC, Monday start) is evaluated once its calibration ideas span at least 7 days. An idea has no `p0` until the first horizons close (20 October 23:45), so calibration ideas start at 21 October 00:00. The week of 19 October has none and the week of 26 October has 4 days, so the first evaluable week is **2 November** (11 days, 21 to 31 October). The registration expected the week of 10 November (the week starting Monday 9 November); see "Readings" below. The development weeks are 2 November to 7 December. The last is cut at the boundary: its ideas run to 10 December 23:00, since ideas from 11 December close after 12 December 00:00.

## The weight `a`

Lowest Brier over every published idea of the development weeks (90,156 ideas):

| `a` (pseudo-ideas) | 5 | **10** | 20 | 50 | 100 |
|---|---|---|---|---|---|
| Brier, published | 0.22666 | **0.22637** | 0.22641 | 0.22686 | 0.22777 |

**`a = 10`** is chosen and fixed. Leaving out the week of 2 November chooses 10 as well, and the display rule still holds.

## Published ideas by week (`a = 10`)

| Week of | Ideas | Brier | Calibration rate | Skill | Reliability | Resolution | Uncertainty | AUC | Log loss | Precision at 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| 2 Nov | 16,434 | 0.2292 | 0.500 | 0.083 | 0.0025 | 0.0229 | 0.2496 | 0.666 | 0.649 | 0.416 |
| 9 Nov | 15,840 | 0.2256 | 0.507 | 0.098 | 0.0027 | 0.0271 | 0.2500 | 0.678 | 0.640 | 0.426 |
| 16 Nov | 16,236 | 0.2253 | 0.507 | 0.098 | 0.0015 | 0.0260 | 0.2498 | 0.672 | 0.639 | 0.378 |
| 23 Nov | 15,644 | 0.2280 | 0.511 | 0.087 | 0.0012 | 0.0228 | 0.2497 | 0.661 | 0.645 | 0.424 |
| 30 Nov | 16,602 | 0.2253 | 0.512 | 0.099 | 0.0015 | 0.0262 | 0.2500 | 0.675 | 0.640 | 0.399 |
| 7 Dec (to 10 Dec) | 9,400 | 0.2238 | 0.514 | 0.107 | 0.0028 | 0.0288 | 0.2499 | 0.682 | 0.636 | 0.376 |
| **All six** | **90,156** | **0.2264** | | **0.094** | 0.0019 | 0.0255 | 0.2499 | **0.669** | 0.642 | 0.405 |

| Week of | Fill rate | Profit rate | Win rate of filled | Promise error (mean, GP) | Median realised / promised |
|---|---|---|---|---|---|
| 2 Nov | 0.733 | 0.519 | 0.707 | 247,059 | 0.020 |
| 9 Nov | 0.727 | 0.498 | 0.685 | 244,762 | 0.000 |
| 16 Nov | 0.722 | 0.515 | 0.712 | 242,068 | 0.013 |
| 23 Nov | 0.705 | 0.518 | 0.736 | 221,421 | 0.019 |
| 30 Nov | 0.714 | 0.506 | 0.708 | 225,909 | 0.005 |
| 7 Dec | 0.701 | 0.488 | 0.696 | 196,022 | 0.000 |
| All six | 0.718 | 0.509 | 0.708 | 232,092 | 0.007 |

What it says:

- `p` beats the calibration window's average in every development week, by 8% to 11% of the Brier score. That is a modest gain: about half of published ideas make money, so the uncertainty (0.25) is as large as it can be, and `p` removes about a tenth of it.
- The map is close to honest: reliability is 0.001 to 0.003, a few hundredths of the Brier score.
- AUC 0.66 to 0.68: `p` orders ideas better than chance, far from perfectly.
- Precision at 10 (0.38 to 0.43) is below the published profit rate (0.49 to 0.52): the site's top ten ideas make money less often than its top 100.
- The promise is a poor guide to one idea: the median published idea keeps about 1% of its promised GP.

## Reliability, published ideas, all six weeks (`a = 10`)

| Band of `p` | Ideas | Mean `p` | Observed | Gap (points) | P(fill) | P(profit given fill) |
|---|---|---|---|---|---|---|
| 0.0 to 0.1 | 657 | 0.070 | 0.091 | -2.1 | 0.222 | 0.411 |
| 0.1 to 0.2 | 2,768 | 0.143 | 0.152 | -0.9 | 0.359 | 0.425 |
| 0.2 to 0.3 | 3,531 | 0.266 | 0.243 | +2.3 | 0.468 | 0.519 |
| 0.3 to 0.4 | 11,369 | 0.360 | 0.339 | +2.1 | 0.569 | 0.595 |
| 0.4 to 0.5 | 18,976 | 0.447 | 0.429 | +1.8 | 0.671 | 0.640 |
| 0.5 to 0.6 | 25,214 | 0.563 | 0.563 | 0.0 | 0.776 | 0.725 |
| 0.6 to 0.7 | 24,861 | 0.640 | 0.641 | -0.1 | 0.829 | 0.773 |
| 0.7 to 0.8 | 1,028 | 0.758 | 0.758 | 0.0 | 0.886 | 0.855 |
| 0.8 to 0.9 | 486 | 0.805 | 0.784 | +2.1 | 0.899 | 0.872 |
| 0.9 to 1.0 | 1,266 | 0.988 | 0.988 | 0.0 | 0.998 | 0.990 |

Every band is within 2.3 points of its observed rate. Both parts rise with `p`: a high `p` means both a likelier fill and a likelier profit once filled.

## All ideas (`a = 10`)

The map is fitted on published ideas only, so the all-ideas figures show how it carries to the ideas the site does not publish. The skill reference is the same published calibration rate (about 0.51), while all ideas make money far more often (0.72), so the all-ideas skill flatters `p` and is reported only for completeness.

| Week of | Ideas | Brier | Skill | AUC | Log loss | Fill rate | Profit rate | Promise error (mean, GP) | Median realised / promised |
|---|---|---|---|---|---|---|---|---|---|
| 2 Nov | 128,332 | 0.1887 | 0.245 | 0.735 | 0.558 | 0.843 | 0.722 | 54,656 | 0.400 |
| 9 Nov | 121,330 | 0.1806 | 0.269 | 0.741 | 0.541 | 0.843 | 0.724 | 52,245 | 0.400 |
| 16 Nov | 122,016 | 0.1798 | 0.272 | 0.741 | 0.539 | 0.838 | 0.726 | 49,962 | 0.408 |
| 23 Nov | 109,619 | 0.1797 | 0.268 | 0.741 | 0.538 | 0.829 | 0.721 | 48,592 | 0.397 |
| 30 Nov | 120,729 | 0.1817 | 0.258 | 0.743 | 0.543 | 0.836 | 0.721 | 50,062 | 0.406 |
| 7 Dec | 66,559 | 0.1805 | 0.260 | 0.750 | 0.543 | 0.833 | 0.718 | 43,340 | 0.390 |
| All six | 668,585 | 0.1820 | 0.262 | 0.739 | 0.544 | 0.838 | 0.722 | 50,412 | 0.400 |

On all ideas `p` runs low: in the 0.6 to 0.7 band (282,009 ideas) mean `p` is 0.650 and the observed rate 0.786. A map for the cards is fitted on published ideas, which is what the cards show.

## Display rule on the development weeks

Rule 1, development part: Brier skill on published ideas is above 0 in **every** development week (lowest 0.083, week of 2 November). It holds. The test-days part of rule 1, and rule 2 (every test band with at least 200 ideas within 5 points), are decided only by the test run below. For reference, all ten development bands are within 5 points.

## Readings of the registration

1. **The first evaluable week.** The rule "at least 7 days of such ideas" admits the week of 2 November (its calibration ideas span 11 days, 21 October 00:00 to 31 October 23:00), not the week of 10 November (starting Monday 9 November) the registration expected. The rule is followed as written. Leaving the week out changes nothing: `a` is still 10 and every remaining week has skill above 0.
2. **The group.** One-coin is a property of the idea at the hour, so the group at hour `h` is the items whose idea at `h` shares grade, margin and members; `m_g` pools their whole records (`sum k / sum n`). Each idea's own `members` value is used (one item changed it). In the live parameters, where the data's end has no ideas, each item is placed by its latest idea. That moves the unrated groups a long way (unrated wider members 0.445 at the end against 0.324 at the last idea hour, since every item counts, not only those with an idea), and the graded groups by up to 2 points. The cards should compute `m_g` from the live hour's ideas, as the method does, not read it from the parameters.
3. **Skill reference.** The pooled hit rate of that week's published calibration ideas. The all-ideas figures use the same reference. A figure over several weeks gives each idea its own week's reference.
4. **Choosing `a`.** The Brier score pooled over every published idea of the development weeks, not a mean of weekly scores. A tie would go to the smaller `a`.
5. **The map between and outside its blocks.** A step: `p0` takes the value of the last block that starts at or below it, and the first block's value below the first. The live parameters hold the block starts. The registration names pool-adjacent-violators, whose fit is a step; joining block ends with straight lines (as some libraries do) would be an added assumption. It would move `p` for 1,878 of the 668,585 evaluated ideas (114 published), and the weekly published figures by at most 0.0001 (2 November: Brier 0.2293, skill 0.0829).
6. **"Horizon closed before the week started"** is read as `horizon < week start`, and "the 21 days before" as `snapshot_at >= week start - 21 days`.
7. **The data's end** is `paper.data_end`'s definition, the newest price bucket plus 5 minutes (12 December 00:00 here), capped at the development boundary in development mode.
8. **Precision at 10** is each hour's share, averaged over the hours, as "the share of each hour's published ideas ranked 1 to 10" reads. Before 4 December an hour whose top ten held the Old school bond has nine flippable ideas there, so the share is of nine. Pooling every top-ten idea instead would read 0.424 for 23 November and 0.400 for 30 November (0.4239 and 0.3995 against 0.4241 and 0.3990) and leave the other weeks unchanged.
9. **Ideas with no `p0`** (no record anywhere yet, 19 October 23:00 to 20 October 23:00) are left out of calibration; none falls in an evaluated week.
10. **No record, or no group rate.** An idea whose item has no record (`n = 0`) gets `p0 = m_g`, as registered: 676 ideas in the evaluated weeks, 38 of them published. When the group has no record either, "the pooled rate of all records at `h`" is read as `sum k / sum n` over every flippable item's record at `h`, not only the items with an idea at `h`. This touches 22 ideas in the evaluated weeks, none published, so the reading cannot move a published figure here.

## Independent checks

Three checks were run on the development data after the probe was written. None found a defect, and the probe was not changed.

- **Re-derivation.** A separate script built from the registration and `paper.grade_sql` (a literal self-join for the 14-day record, its own pool-adjacent-violators fit and metrics) matched every compared figure to 4 decimals (251 figures: every week, both populations, every reliability band, the Brier by `a` and the calibration set sizes) and `p0` and `p` for all 668,585 evaluated ideas to 1e-9. Its author had seen this probe's readings before writing their own, so the agreement confirms the code more than the readings.
- **Look-ahead.** In a copy of the development data, every outcome whose horizon closed after a cut-off was changed. No record, grade, group rate, `p0`, map or `p` at or before the cut-off moved; one hour after it, 659 of 667 ideas did, so a leak of one hour would have shown.
- **Statistics.** Brier, AUC (by average ranks, a different method), log loss, precision at 10, the bands, P(fill), P(profit given fill), the skill references and the weekly maps were recomputed from the predictions and agree to 6 decimals. The Murphy parts add up to the Brier score within rounding in every entry, and `p0`, grade and group agree with `paper.grade_sql` at four further hours.

## Test days (12 to 17 December)

Run once on 19 December 2026 at 09:24 UTC, from commit `e328406` of this branch, on the sealed copy of the record: the whole record pulled read-only at 08:17 UTC and scored to 18 December 07:00. `a = 10` was fixed and nothing else changed. The registration was committed at 08:19 UTC (`74cdc1d`) and merged to main at 08:28 UTC (`57294a9`), before this run. The probe's own checks passed on the sealed data: the grade equalled `paper.grade_sql` at five hours (up to 2,290 items), `p0` equalled a brute-force count, and the pool-adjacent-violators check passed.

| File (sealed) | Rows | SHA-256 |
|---|---|---|
| `paper_scored.parquet` | 1,026,690 | `c480ad82048d1dd9408fed77335aab4dc3c79c97c2284699f403a3e9ebbe1ca9` |
| `market_snapshot.parquet` | 1,044,413 | `28dd7002cbc92cd330a78737ff144fe5ea55ca7df4a242ec6d2bd235cb78b028` |
| `prices_5m.parquet` | 30,170,713 | `7d40b562388309df7df1fcdb09095b86d1533abec6a902454a9fe8e0d2a0bcbd` |
| `task_runs.parquet` | 11,031 | `4b33719bb35d1550b61011a026129c28e45c88af0a6a14385906f7eb38ca381e` |

Published ideas, `a = 10`. The six days fall in two calibration weeks:

| Idea days | Map of the week of | Ideas | Brier | Calibration rate | Skill | Reliability | Resolution | Uncertainty | AUC | Log loss | Precision at 10 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 12 to 13 Dec | 7 Dec | 4,800 | 0.2257 | 0.514 | 0.096 | 0.0035 | 0.0276 | 0.2497 | 0.678 | 0.643 | 0.415 |
| 14 to 17 Dec | 14 Dec | 8,900 | 0.2226 | 0.509 | 0.109 | 0.0014 | 0.0284 | 0.2496 | 0.679 | 0.634 | 0.393 |
| **All six days** | | **13,700** | **0.2237** | 0.511 | **0.104** | 0.0021 | 0.0281 | 0.2497 | **0.679** | 0.637 | **0.401** |
| Development, for comparison | | 90,156 | 0.2264 | | 0.094 | 0.0019 | 0.0255 | 0.2499 | 0.669 | 0.642 | 0.405 |

Across the six days, the published ideas filled 71.6% of the time, made money 51.8% of the time (72.4% of filled ideas), missed their promise by 198,796 GP on average, and kept a median of 1.6% of it.

Reliability, published ideas, all six days. The gap is the observed rate minus the mean `p`, in points:

| Band of `p` | Ideas | Mean `p` | Observed | Gap | P(fill) | P(profit given fill) |
|---|---|---|---|---|---|---|
| 0.0 to 0.1 | 95 | 0.044 | 0.147 | +10.4 | 0.389 | 0.378 |
| 0.1 to 0.2 | 602 | 0.155 | 0.184 | +2.9 | 0.419 | 0.440 |
| 0.2 to 0.3 | 1,113 | 0.270 | 0.269 | -0.1 | 0.518 | 0.519 |
| 0.3 to 0.4 | 1,859 | 0.366 | 0.356 | -1.0 | 0.583 | 0.610 |
| 0.4 to 0.5 | 1,530 | 0.445 | 0.449 | +0.4 | 0.652 | 0.688 |
| 0.5 to 0.6 | 3,978 | 0.556 | 0.567 | +1.1 | 0.763 | 0.744 |
| 0.6 to 0.7 | 4,158 | 0.656 | 0.662 | +0.6 | 0.839 | 0.789 |
| 0.7 to 0.8 | 173 | 0.755 | 0.740 | -1.5 | 0.867 | 0.853 |
| 0.8 to 0.9 | 48 | 0.846 | 0.979 | +13.3 | 0.979 | 1.000 |
| 0.9 to 1.0 | 144 | 0.986 | 0.993 | +0.7 | 1.000 | 0.993 |

**The display rule passes.**

1. Brier skill is above 0 in every development week (lowest 0.083) and in the test days (0.096 and 0.104 by calibration week, 0.104 together).
2. Six test bands have at least 200 ideas, and all six sit within 5 points of their observed rate (the largest gap is 2.9 points).

So, under ADR-0009, the cards may show `p` with its band's observed hit rate. Two thin bands missed by far more: 0.0 to 0.1 (95 ideas, +10.4 points) and 0.8 to 0.9 (48 ideas, +13.3 points). That is why a card must show the band's own count and observed rate beside `p`, not `p` alone.

**In plain words:** on six days the method had never seen, the chance of profit beat always saying the average by about 10% in Brier terms. Wherever a band held enough ideas to judge, its stated chances matched what happened within 3 points. It put an idea that made money above one that did not about 68% of the time. It is a modest forecast: most published ideas get a chance between 30% and 70%, and about half of them make money.

The site's top ten made money 40.1% of the time, against 51.8% for all published ideas, as in every development week. The ranking by promised GP favours ideas that come true less often than the rest of the page.

**Independent checks of this run:**

- **Aggregates:** the Brier score and precision at 10 were recomputed in separate code from the per-idea output (`a1_test_predictions.parquet`). They came to 0.22367 and 0.40073, the same as the probe.
- **Blind re-implementation:** the separate script from the development check was re-run on the sealed data, with only its cut-off moved to 18 December. It agreed with the probe idea for idea on all 96,256 test-day ideas: `y`, `p0` and `p` all differed by 0.0. On published ideas it gave the same Brier score (0.22367) and the same precision at 10 (0.40073).

**Limits:**

- Six days in two calibration weeks, from one market.
- The outcome is `paper-v1`'s simulated fill (at most 10% of the hour's trades at the price), not real trades.
- The ends of the range are thin.

The command, from the root of a checkout of this branch (`SPRINT` is the sprint worktree that holds `.venv` and `data/sprint_1219`):

```bash
SPRINT=/path/to/.claude/worktrees/v1-sprint
PYTHONPATH=src $SPRINT/.venv/bin/python docs/research/probes/prediction_baseline.py \
  --data $SPRINT/data/sprint_1219/sealed --out $SPRINT/data/sprint_1219/out/a1_test.json \
  --eval-start 2026-12-12T00:00:00+00:00 --eval-end 2026-12-18T00:00:00+00:00 --alpha 10
```

## Rebuild

```bash
PYTHONPATH=src $SPRINT/.venv/bin/python docs/research/probes/prediction_baseline.py \
  --data $SPRINT/data/sprint_1219/dev --out $SPRINT/data/sprint_1219/out/a1_dev.json \
  --params-out $SPRINT/data/sprint_1219/out/a1_dev_params.json
```

It reads only `paper_scored.parquet` (and the newest price bucket for the data's end), prints the SHA-256 and row count of each input, and checks itself before it reports: the grade equals `paper.grade_sql` for every item at five hours, `p0` equals a brute-force count at one hour, and the Murphy parts add up to the Brier score. The development run takes about a minute (50 seconds on the last run); a re-run gave the same figures, parameters and per-idea predictions. Its inputs:

| File | Rows | SHA-256 |
|---|---|---|
| `paper_scored.parquet` | 909,032 | `99dd65ae63d305d255ae8ab29e95129a0c9d0eb53d8dd41a197101f7752617a1` |
| `market_snapshot.parquet` | 924,876 | `ca3da68f830b6a525a64e2e82ee47dae9a4c1c1001e14e6a10dfa6a0d580b88c` |
| `prices_5m.parquet` | 26,603,253 | `a6fe25c715353b99a777a8ce2cd0b6b0d25fae1962f413d263141850f9054eb7` |
| `task_runs.parquet` | 9,549 | `1a481f6828d2a8a7823904ff54fd2575b25b12a5f1b2a6d86c674831d0119084` |

907,982 ideas are used (the 1,050 Old school bond ideas are on the not-flippable list), 120,054 of them published; 90,156 published ideas fall in the evaluated weeks.
