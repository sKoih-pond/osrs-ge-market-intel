# Tuning the manual-trade sheet after the 11 December back-test (`picks-v2`)

Run on 12 December 2026, read only, from a local copy of the lake taken at 10:12 UTC (data to 12 December 10:00 UTC). The price data is CC BY-NC-SA 3.0 (ADR-0013) and stays out of git. The figures here are totals or paper-record results, which the site already publishes idea by idea; no prices are reproduced. Each figure comes from the probes listed at the end.

## Why

The 11 December back-test followed three prospects from the 06:00 UTC sheet for 24 hours:

- **As listed, on paper (`paper-v1`):** -16,127 GP.
- **As sent** (acted on an hour late, Runite bolts re-priced one coin lower): -110,524 GP.
- **Under the generous reading,** where an offer is matched before trades at worse prices: about +57,000 GP for both plans.

Runite bolts made the whole difference. Limpwurt root never filled, and Dragon javelin made a small profit.

The back-test suggested four lessons:

1. A falling market forces held stock out at a loss.
2. A 90% win share hides how big the losses are.
3. Big stacks are slow to sell at a 10% share of the volume.
4. A buy priced below a rising market never fills.

One day and three ideas is an anecdote. Runite bolts' record at the hour was 244 filled ideas, 234 won, 78% of its promise kept and a worst idea of -121,000, so its -17,664 sat inside its own record. Each lesson was therefore tested as a rule known at the hour, over every hour of the record, with weeks held back.

## Method

- **Candidates:** every Data grade A idea on a rated item (at least 30 filled ideas in its 14-day record), except items on the not-flippable list.
  - Tuning weeks: 167,458 candidates, from 2 November 23:00 to 25 November 23:00 UTC (553 hours, 490 with candidates).
  - Holdout: 99,429 candidates, from 27 November 00:00 to 11 December 09:00 UTC (346 hours). The holdout starts a day after the tuning weeks end.
- **Features**, all known at the hour:
  - the item's record over the 14 days before, counting only ideas whose 24 hours had closed;
  - the idea as listed;
  - price trend, volatility and volume from the 5-minute buckets before the hour.
- **Outcomes:** each candidate was re-scored with the repository's own `score_sql` under seven readings:
  - `paper-v1`;
  - matched first;
  - an hour late;
  - an hour late at one coin lower;
  - half size and quarter size;
  - half size, matched first.

  The `paper-v1` reading equals the local scoring of the record (`ge-intel paper score`) on every row.
- **Measure:**
  - The sheet is up to four members and two free-to-play ideas that are not probes.
  - GP per hour is the mean GP of a sheet traded on its own, over every clock hour, with an hour without a sheet counting as 0. It is not an income: consecutive sheets repeat items and share buy limits.
  - Rules are compared by a paired bootstrap over days.
- **Pre-registration:** the bar was written before the tuning round and amended, before the holdout was opened, to name the one eligible rule. A rule replaces `picks-v1` only if, on the holdout:
  1. its GP per hour is better in at least 90% of resamples;
  2. its GP per hour under the matched-first reading is not lower;
  3. its worst 5% of sheets is no worse;
  4. no item makes up more than 30% of its picks;
  5. it held in both halves of the tuning weeks.
- **Tuning round:**
  - Four proposers worked on the tuning weeks only, one per lesson. About 62 rule variants were tried in all.
  - Each rule carried forward was checked by an adversarial verifier: lookahead, reproduction, each half of the weeks, each threshold moved 25% either way, and the best item and day dropped.
  - An auditor checked the harness:
    - **No lookahead.** Grades matched the repository's `grade_sql` on all 167,458 rows, and `picks-v1`'s sheets matched `paper.picks` in all 490 hours.
    - **Four evaluator faults, fixed before the holdout was read.** Rules could read outcome columns; sheetless hours were left out of the count; sized picks lost some readings; and GP per hour was worded as an income.
- **The pre-registration** is kept verbatim in `docs/evidence/picks_tuning_preregistration.md` (SHA-256 `2f90ccb1…5037444` when the holdout was opened).
- **The holdout was read once.** An independent recompute of the holdout, written from the specification without the evaluator's code, matched every figure exactly.

## What the tuning weeks showed, lesson by lesson

The figures in this section come from the first round of the evaluator, which counted only hours with candidates (490 of 553). They are per sheet, about 13% above the per-hour figures in the results table.

**1. Falling market: no rule.**
- A short fall (the 6-hour price under the 24-hour price) was not a bad sign: filtering it cost about 2,000 and 3,900 GP per sheet in the two halves.
- The weak side was the run-up. Picks whose 24-hour price sat 5% or more above their 7-day price were 20% of the picks but carried 49% of the losses.
- Filtering them halved the worst 5% of sheets but added only 4,300 GP per sheet (better in 81% of resamples), and it lowered the matched-first result.

**2. Loss size: no rule.**
- The Execution grade already removes most of the tail. Among the tuning weeks' candidates that were not probes, losses against wins were:
  - grade A: -0.08B against +0.39B;
  - grade B: -0.36B against +0.40B;
  - grade C: -6.17B against +1.27B.
- Profit factor, worst idea, losing days, the spread of daily results, and risk-adjusted rankings each lost GP in both halves. The best (one losing day at most) lost 2,900 GP per sheet.

**3. Big stacks: one rule.**
- The exit load is the listed stack over the item's instant-buy volume in the 24 hours before the hour. It is small for most picks: the median was 0.5%.
- Picks with a load of 5% or more averaged 1,800 GP on paper and 19,500 GP under matched first, against about 24,000 GP and 37,000 GP for a typical pick. They are weak under either reading.
- Dropping them is `picks-v2`. A cap of 2% gained more on paper, but the matched-first result fell.
- Offering half or a quarter of every stack cost 34% or 62% of the GP.

**4. Fills: no rule.**
- In paper, a buy that never fills costs nothing, and the share of promise kept already marks down items that often fail to fill. So no-fill filters cut the no-fill rate but picked replacements that earned the same or less.

**The operating lesson.**
- On the tuning weeks, acting on `picks-v1`'s sheet an hour late cost 6% of its paper result, and an hour late at one coin lower cost 17%.
- Most of the late loss came from picks that still filled but on worse terms, not from missed fills.
- On items under 100 GP, late and a coin lower kept only three quarters of the result.

## The results

GP per hour of the sheet (the mean of one sheet traded on its own, every hour) under `paper-v1`. "Better" is the share of paired day resamples in which the rule beats `picks-v1`.

| Rule | Tuning: GP/h | Tuning: vs v1 (better) | Tuning: matched first | Tuning: worst 5% of sheets | Holdout: GP/h | Holdout: vs v1 (better) | Holdout: matched first | Holdout: worst 5% of sheets |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `picks-v1` | 128,360 | | 197,741 | -221,481 | 85,662 | | 195,651 | -356,361 |
| **`picks-v2`: exit load under 5%** | 129,099 | +738 (100%) | 197,996 | -220,270 | 88,012 | +2,350 (99%) | 197,291 | -355,537 |
| Not eligible: exit load under 2% | 136,434 | +8,074 (100%) | 193,722 | -179,024 | 87,003 | +1,342 (69%) | 183,571 | -348,260 |
| Not eligible: no 24 h run-up | 132,178 | +3,818 (81%) | 193,125 | -101,398 | 96,821 | +11,159 (99%) | 186,590 | -260,939 |
| Not eligible: liquid buys (10,000 instant sells in the hour) | 133,940 | +5,580 (98%) | 187,800 | -188,677 | 82,375 | -3,286 (28%) | 149,119 | -385,002 |

**`picks-v2` meets all five criteria on the holdout.**
- It is better in 98.8% of resamples, and the matched-first result rose by 1,640.
- The worst 5% of sheets is no worse, and the largest single item, Occult necklace, is 9.3% of its picks.
- The gain is almost the same without 11 December, the back-test day that suggested the lessons: +2,420 (99%).

**The holdout gain is mostly one event.**
- The sheets differed in only 16 hours.
- On 4 December, `picks-v1` listed a Gold ring stack in three consecutive hours as its price fell, and lost 159,000 to 216,000 GP each time. `picks-v2` skipped them because the stack had just crossed 5% of the instant-buy volume (5.05% to 5.8%). Those three hours are 78% of the gain.
- Without that day the gain is about +510 GP per hour, close to the tuning weeks' +738, and the matched-first result is 306 lower than `picks-v1`'s.
- The 5% line is not a sharp edge, but the margins near it are thin. On the tuning weeks, the matched-first and worst-5% criteria flip at 3.75% and 6.25%. On the holdout, the gain falls to +413 at 6%. The line was not retuned on the holdout.
- The honest reading:
  - The exit load is a cheap guard against stacks the market cannot take back: it is rarely worse, by little, and sometimes avoids a large loss.
  - Its typical gain is under 1%.
  - It does not fix the 11 December case: Runite bolts' stack of 11,000 was well under 5% of its daily volume. `picks-v2` lists the same three prospects at that hour (see below).

**The run-up filter was the strongest rule on paper in both periods.**
- On the holdout it added 11,159 GP per hour (13%), cut the worst 5% of sheets by a quarter and left no losing day.
- But it lowers the matched-first result in both periods.
- Its gain may come from the 10% queue share's own bias rather than the market, and only the manual-trade log can tell which.
- It is the first candidate for the next round, with the 2% exit-load cap.

**Acting late cost more in the holdout weeks.** For `picks-v1` up to 10 December, where every pick has a late reading, an hour late cost 13% of the paper result, and an hour late at one coin lower cost 20%.

**A second out-of-sample look, on 12 to 17 December** (`docs/evidence/out_of_sample_1217.md`): `picks-v2` was 1,384 GP per hour behind `picks-v1` and missed criteria 1 to 3. One hour decided the `paper-v1` result; under matched first it was lower with or without that hour.

## The 11 December 06:00 UTC sheet under `picks-v2`

`picks-v2` lists the same eight ideas as `picks-v1` did, including all three prospects. Every stack was well under the 5% cap:

- Runite bolts: 0.4% of the day's instant-buy volume.
- Dragon javelin: 1.8%.
- Limpwurt root: 2.3%.

Over every holdout hour and every fourth tuning hour (461 hours), the repository's `paper.picks` and the evaluated rule chose the same sheets, with no mismatches.

The run-up filter, which is not shipped, would have dropped four of the six: Runite bolts (its 24-hour price 11.8% above its 7-day price), Dragon javelin, Ironwood logs and Amethyst dart. That would have avoided the bolts' -17,664, but also two of the sheet's three best results (+88,236 and +44,000). This is a footnote: the day did not choose the rule.

## Limits

- One fill model decides most of these gains. The 10% queue share and the matched-first reading disagree on nearly every rule that cuts thin or large stacks, and no price data can settle which is closer to the game. The manual-trade log can.
- About 62 variants were tried on the tuning weeks. The holdout was read once, with one eligible rule and three reported only.
- Both periods are short (24 and 15 days). The holdout's markets were weaker: `picks-v1` made about 40% less per sheet than in the tuning weeks, and 18% of its sheets lost.
- GP per hour is per isolated sheet, not an income anyone could earn hour after hour.

## Rebuild

```bash
.venv/bin/uv run ge-intel paper pull --cache data/cache     # R2 key from the Keychain, read only
.venv/bin/uv run ge-intel paper score --cache data/cache
.venv/bin/python docs/research/probes/picks_candidates.py data/cache data/tune 2026-11-27T00:00:00+00:00
.venv/bin/python docs/research/probes/picks_rules.py data/tune/cand_tune.parquet docs/research/probes/picks_rules.json
.venv/bin/python docs/research/probes/picks_rules.py data/tune/cand_hold.parquet docs/research/probes/picks_rules.json
```

`docs/research/probes/picks_rules.json` holds the four rules in the results table; `picks-v1` runs first as the baseline. Run as committed, the evaluator reproduces both halves of the table exactly.

The pull read the three input tables (about 170 data files and their logs), a few hundred Class B operations, between hourly runs.
