# A second out-of-sample look: `picks-v2` and the Execution grade on 12 to 17 December

Run on 19 December 2026, read only, from a local copy of the lake pulled at 08:17 UTC (data to 19 December 08:00 UTC). The price data is CC BY-NC-SA 3.0 (ADR-0013) and stays out of git. The figures here are totals or paper-record results; no prices are reproduced. Each figure comes from the probes listed under Method, and was then recomputed with separate code that does not ship (see Independent check).

## Why

Two things shipped on evidence from weeks that are now behind us:

- **`picks-v2`**, the manual-trade sheet rule (`docs/evidence/picks_tuning.md`). It was tuned on data to 26 November and passed a one-shot holdout from 27 November to 11 December 09:00 UTC.
- **The Execution grade** (`exec-grade-v1`), checked walk-forward on 3 November to 3 December (`docs/evidence/paper_record.md`).

Nobody has tuned anything on the six whole UTC days since: idea hours 12 December 00:00 to 17 December 23:00 UTC (144 hours). This note scores both on those days, with the same code, and changes neither.

## Method

- **Inputs.** The full record pulled at 08:17 UTC on 19 December, scored to idea hour 18 December 07:00. Every idea of the window had its 24 hours closed before the newest bucket. SHA-256:

  | File | SHA-256 |
  |---|---|
  | `gold__market_snapshot.parquet` | `28dd7002cbc92cd330a78737ff144fe5ea55ca7df4a242ec6d2bd235cb78b028` |
  | `silver__prices_5m.parquet` | `7d40b562388309df7df1fcdb09095b86d1533abec6a902454a9fe8e0d2a0bcbd` |
  | `ops__task_runs.parquet` | `4b33719bb35d1550b61011a026129c28e45c88af0a6a14385906f7eb38ca381e` |
  | `paper_scored.parquet` | `c480ad82048d1dd9408fed77335aab4dc3c79c97c2284699f403a3e9ebbe1ca9` |
  | `cand_hold.parquet` (built below) | `80979204cf050dc6926c06c65f95fabfc38c9f69cbc16b666ed7f397009fd404` |

- **The window.** 12 December 00:00 to 17 December 23:00 UTC, both included: 144 clock hours, 6 days. Per-day figures use the same code on each day's 24 hours.
- **Same evaluator, same rules.** `picks_rules.py` and `picks_rules.json` are unchanged in what they compute. The evaluator gained an optional window (first and last hour); without it the behaviour is as before. The walk-forward probe gained `--from` and `--to` (default 3 November to 3 December, as before) and, under `--hourly`, a second table with win rate and GP per idea by grade, for every idea, for published ideas, and by day. Its earlier tables are unchanged.
- **Checks before reading the new days.**
  - The candidate build's own self-check: the `paper-v1` re-score differs from the scored record on 0 of 322,554 rows.
  - Run on the new pull, the evaluator reproduces both halves of `picks_tuning.md`'s results table exactly (tuning: 553 hours, `picks-v1` 128,360; holdout: 346 hours, `picks-v1` 85,662 and `picks-v2` 88,012, better in 98.8% of resamples), every rule and every column.
  - In all 144 hours of the window, the evaluator's `picks-v1` and `picks-v2` sheets equal the repository's own `paper.picks` (0 sheets differ, probes included).
  - The walk-forward probe, run with its default window, reproduces every grade table in `paper_record.md` exactly: every idea, published ideas, the weekly one-coin split, the 841 items (770 made money), and the hourly shares kept (49.5%, 2.5%, -91.0%).

Commands, from the repository root (`data/sprint_1219/` is git-ignored):

```bash
# a cache folder of links to the sealed pull, so nothing is written next to it
mkdir -p data/sprint_1219/out/f/cache && cd data/sprint_1219/out/f/cache
ln -s ../../../sealed/market_snapshot.parquet gold__market_snapshot.parquet
ln -s ../../../sealed/prices_5m.parquet silver__prices_5m.parquet
ln -s ../../../sealed/task_runs.parquet ops__task_runs.parquet
ln -s ../../../sealed/paper_scored.parquet paper_scored.parquet
cd -
F=data/sprint_1219/out/f
PYTHONPATH=src .venv/bin/python docs/research/probes/picks_candidates.py $F/cache $F/cand 2026-11-27T00:00:00+00:00
# checks: the published tuning and holdout rows
PYTHONPATH=src .venv/bin/python docs/research/probes/picks_rules.py $F/cand/cand_tune.parquet docs/research/probes/picks_rules.json
PYTHONPATH=src .venv/bin/python docs/research/probes/picks_rules.py $F/cand/cand_hold.parquet docs/research/probes/picks_rules.json 2026-11-27T00:00:00+00:00 2026-12-11T09:00:00+00:00
# the new days, whole and one day at a time (12 to 17)
PYTHONPATH=src .venv/bin/python docs/research/probes/picks_rules.py $F/cand/cand_hold.parquet docs/research/probes/picks_rules.json 2026-12-12T00:00:00+00:00 2026-12-17T23:00:00+00:00
PYTHONPATH=src .venv/bin/python docs/research/probes/picks_rules.py $F/cand/cand_hold.parquet docs/research/probes/picks_rules.json 2026-12-12T00:00:00+00:00 2026-12-12T23:00:00+00:00
PYTHONPATH=src .venv/bin/python docs/research/probes/picks_shipped_match.py $F/cache $F/cand/cand_hold.parquet 2026-12-12T00:00:00+00:00 2026-12-17T23:00:00+00:00
PYTHONPATH=src .venv/bin/python docs/research/probes/picks_sheet_diff.py $F/cand/cand_hold.parquet docs/research/probes/picks_rules.json picks-v1 exit-load-under-0.05 2026-12-12T00:00:00+00:00 2026-12-17T23:00:00+00:00 --at 2026-12-13T01 2026-12-13T04 2026-12-13T09 2026-12-15T03
# the Execution grade: the new days, then the default window as a check
PYTHONPATH=src .venv/bin/python docs/research/probes/paper_grade_walkforward.py $F/cache --from 2026-12-12 --to 2026-12-18 --hourly
PYTHONPATH=src .venv/bin/python docs/research/probes/paper_grade_walkforward.py $F/cache --hourly
```

## (a) `picks-v2` on the new days

The bar is the pre-registered one (`docs/evidence/picks_tuning_preregistration.md`), quoted:

> 1. Its GP per hour beats picks-v1's in at least 90% of paired day-block bootstrap resamples.
> 2. Under the generous fill reading (matched first) its GP per hour is at least picks-v1's.
> 3. Its worst 5% of sheets (CVaR 5%) is no worse than picks-v1's.
> 4. No single item makes up more than 30% of its picks.
> 5. It holds in both halves of the tuning period (checked by the verifiers before the holdout).

GP per hour of the sheet (up to four members and two free-to-play picks that are not probes, every clock hour, a sheetless hour as 0) under `paper-v1`, 12 to 17 December:

| Rule | GP/h | 90% range (day blocks) | vs v1 (better) | Matched first | Worst 5% of sheets | Worst sheet | Sheets that lost | Top item share |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `picks-v1` | 57,685 | 34,584 to 81,709 | | 135,323 | -354,678 | -468,207 | 22.6% | 5.8% |
| **`picks-v2`: exit load under 5%** | 56,302 | 31,858 to 80,667 | -1,384 (33%) | 130,449 | -368,784 | -468,207 | 21.9% | 6.0% |
| Not eligible: exit load under 2% | 55,456 | 26,785 to 84,426 | -2,229 (34%) | 126,160 | -414,132 | -563,074 | 21.2% | 6.6% |
| Not eligible: no 24 h run-up | 86,375 | 73,404 to 100,056 | +28,690 (99.5%) | 139,119 | -177,974 | -331,185 | 10.9% | 6.0% |
| Not eligible: liquid buys | 54,744 | 25,281 to 86,846 | -2,941 (37%) | 114,325 | -392,816 | -440,155 | 21.2% | 6.5% |

137 of the 144 hours had a sheet; in the other 7 the hourly build produced no ideas at all (see Limits). `picks-v2` was better on 2 days, worse on 3, and the same on 1.

**`picks-v2` against the five criteria on these days:**

| Criterion | On 12 to 17 December | |
|---|---|---|
| 1. Better in at least 90% of resamples | 33.3% | Not met |
| 2. Matched first at least `picks-v1`'s | 130,449 against 135,323 | Not met |
| 3. Worst 5% of sheets no worse | -368,784 against -354,678 | Not met |
| 4. No item over 30% of picks | 6.0% | Met |
| 5. Held in both tuning halves | A tuning-period check; not re-tested here | Carried over |

Per day. With 21 to 24 sheets a day, the worst 5% of sheets is the single worst sheet, so the table shows that. A one-day bootstrap means nothing, so there is no "better" column.

| Day | v1 GP/h | v2 GP/h | v2 minus v1 | v1 matched first | v2 matched first | v1 worst sheet | v2 worst sheet |
|---|---:|---:|---:|---:|---:|---:|---:|
| 12 Dec | 114,802 | 113,064 | -1,738 | 184,929 | 172,040 | -71,880 | -71,880 |
| 13 Dec | 15,524 | 15,524 | 0 | 73,287 | 73,287 | -468,207 | -468,207 |
| 14 Dec | 17,745 | 15,390 | -2,355 | 120,567 | 116,396 | -265,836 | -265,836 |
| 15 Dec | 55,653 | 64,643 | +8,990 | 137,770 | 134,742 | -125,321 | -125,321 |
| 16 Dec | 59,296 | 45,651 | -13,645 | 134,559 | 124,372 | -344,032 | -344,560 |
| 17 Dec | 83,092 | 83,538 | +447 | 160,828 | 161,858 | -123,184 | -123,184 |

**Where the two sheets differed.**
- The sheets differed in 11 of the 144 hours (16 of 346 on the holdout). In each, `picks-v2` swapped one pick. Under `paper-v1`, 7 of those hours went its way and 4 did not; under matched first, 3 went its way, 7 did not and 1 was even.
- One hour decided the `paper-v1` result. At 16 December 21:00, `picks-v1` listed Tuna, whose stack was 6.2% of the day's instant-buy volume, so `picks-v2` dropped it. The free-to-play slot then went to Steel bar, whose stack was 0.3%, and it lost 430,000 GP under both readings: a price move, not a stack the market could not take back. That one hour is -398,766 GP against `picks-v2`.
- Without that hour, `picks-v2` is ahead under `paper-v1` by about 1,390 GP per hour, a small gain of the same order as its holdout gain without 4 December (+510) and its tuning gain (+738).
- **The matched-first shortfall does not rest on that hour.** Without it, `picks-v2` is still about 2,470 GP per hour lower under matched first. Most of that is 12 December 12:00, where the dropped Ardeaglais teleport (6.9% of the day's volume) did far better under matched first than its replacement; without that hour as well, the gap is about 320 GP per hour. The holdout showed the same lean: without 4 December, its matched-first result was 306 lower than `picks-v1`'s. Criteria 1 and 3 turn on the Steel bar hour; criterion 2 does not.
- On `paper-v1`, this is the holdout's story the other way round. There, one item (Gold ring on 4 December) made `picks-v2` look good; here, one item made it look bad. In both periods the rule changes about one hour in twenty, by one pick, and the paper result rests on a single large outcome.

**Also measured.**
- **Acting late cost more again.** For `picks-v1`, an hour late kept 43,020 GP per hour (25% less) and an hour late at one coin lower 38,565 (33% less), against 13% and 20% on the holdout and 6% and 17% in the tuning weeks.
- **The run-up filter led again, and this time under both readings.** It added 28,690 GP per hour (better in 99.5% of resamples), halved the worst 5% of sheets and, unlike in the tuning weeks and the holdout, also raised the matched-first result (139,119 against 135,323). Most of the gain came on 13 and 14 December; it was behind on 12 and 16 December. It was not eligible to ship and is not shipped by this note. This is its third period ahead on paper, and the first where the generous reading agreed, which makes it the stronger candidate for the next round.
- **The markets were weaker again.** `picks-v1` made 57,685 GP per hour, against 85,662 on the holdout and 128,360 in the tuning weeks, and 22.6% of its sheets lost.

**The prospects sheets, as context only.** The prospects sheets sent from 13 December 01:00, 04:00 and 09:00 and 15 December 03:00 UTC fall in the window and were scored like every other hour. At the three 13 December hours, `picks-v1` and `picks-v2` listed the same sheet. At 15 December 03:00 they differed by one pick (`picks-v2` listed Amethyst arrow in place of Ring of life): `picks-v2`'s sheet made 18,348 GP more under `paper-v1` and 15,018 less under matched first. Those hours change nothing in the scoring.

## (b) The Execution grade on the new days

Graded at each idea's own hour, as the page grades it, every idea of 12 to 17 December (the not-flippable list excluded), beside the 3 November to 3 December walk-forward on the same method:

| Grade | Ideas, before | Won (bought), before | GP per idea, before | Share kept, before | Ideas, new | Won (bought), new | GP per idea, new | Share kept, new |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 165,606 | 94.5% | +6,888 | 49.5% | 27,994 | 94.3% | +5,468 | 44.7% |
| B | 174,523 | 87.1% | +525 | 2.5% | 33,584 | 86.7% | +631 | 3.0% |
| C | 164,385 | 75.7% | -62,253 | -91.0% | 29,072 | 77.2% | -53,673 | -91.5% |
| not rated | 25,847 | 82.6% | -13,330 | -56.2% | 5,606 | 81.0% | -9,318 | -41.5% |

Published ideas only, graded hourly:

| Grade | Ideas, before | Won (bought), before | GP per idea, before | Ideas, new | Won (bought), new | GP per idea, new | Share kept, new |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 4,101 | 86.6% | +65,150 | 739 | 87.3% | +57,861 | 49.0% |
| B | 11,613 | 74.7% | -9,450 | 2,810 | 76.5% | -6,930 | -6.8% |
| C | 53,166 | 68.8% | -119,228 | 9,605 | 70.3% | -103,765 | -78.9% |
| not rated | 2,303 | 55.9% | -93,884 | 546 | 55.1% | -53,931 | -36.1% |

Every idea, graded hourly, day by day:

| Day | A: won | A: GP per idea | B: won | B: GP per idea | C: won | C: GP per idea |
|---|---:|---:|---:|---:|---:|---:|
| 12 Dec | 94.4% | +6,206 | 88.6% | +2,945 | 79.3% | -53,961 |
| 13 Dec | 93.9% | +5,364 | 85.6% | +332 | 74.5% | -76,838 |
| 14 Dec | 93.3% | +4,807 | 83.6% | -1,759 | 74.6% | -56,695 |
| 15 Dec | 94.3% | +5,163 | 85.0% | +581 | 76.3% | -53,056 |
| 16 Dec | 94.6% | +5,537 | 88.5% | +2,891 | 79.3% | -25,795 |
| 17 Dec | 95.3% | +5,625 | 89.4% | -1,392 | 79.1% | -53,100 |

Graded once a day at 00:00 UTC instead (the paper record's main tables), the order is the same: grade A won 94.3% of the ideas that bought anything and made +5,253 GP per idea (42.8% of promise kept), B 86.8% and +792 (3.7%), C 77.1% and -53,775 (-91.4%). Of the 516 items that carried grade A on at least 10 ideas, 466 made money (90%, against 92% before).

**Grade A's wider-margin ideas are still under the 30% line, taken together.** On the daily grade, grade A ideas that are not one-coin kept 27.6% of their promise over the six days (32.8% on 12 and 13 December, 24.7% on 14 to 17 December), against 36.4% over 3 November to 3 December and 27.3% in its last week. The one-coin ideas kept 90.0% and made 51% of grade A's result. The watch item in `paper_record.md` has not gone away.

## Independent check

After the note was first written, every figure in part (a) except the run-up and liquid-buys rows, and every figure in part (b), was recomputed by a second reader with separate code that does not reuse the probes. That code is scratch work and is not in the repository.

- **How.**
  - The sheets were picked straight from the definitions in `paper.picks_sql` and `grade_sql` and the pre-registration, from the same four sealed files (same SHA-256s as above).
  - Matched first and the two late readings were scored by a separate scorer. Before it was used, it was run under `paper-v1` on all 1,194 picked rows and equalled the record's realised GP and entry time on every one (0 differ).
  - The Execution grade was computed with a separate range join, not by running `grade_sql` hour by hour.
  - The day-block bootstrap was counted exactly, over all 6^6 = 46,656 ways to draw six days, instead of the evaluator's 2,000 random draws.
- **Result.** Every figure recomputed matches the tables above at the precision shown: GP per hour, matched first, worst 5% and worst sheet, sheets that lost, top item share, the per-day table, the 11 differing hours (7 for and 4 against `picks-v2` under `paper-v1`; 3, 7 and 1 even under matched first), the Steel bar and Ardeaglais teleport hours, the late readings, the prospects hours, the exit load under 2% row, and every grade table in part (b), hourly, daily, published and by day. The seven empty hours were confirmed as described under Limits.
- **The one difference is the bootstrap, and neither side is wrong.** The evaluator samples 2,000 draws with a fixed seed; the exact count is the same statistic without sampling. At 2,000 draws and a share near a third, one standard error is about 1.1 points, so the gaps below are sampling noise. The tables above keep the evaluator's figures, the same evaluator as the holdout; the exact ones are:

  | Figure | Evaluator (2,000 draws) | Exact (46,656 draws) |
  |---|---:|---:|
  | `picks-v2` better than `picks-v1` (criterion 1) | 33.3% | 33.8% |
  | `picks-v1` 90% range | 34,584 to 81,709 | 34,584 to 81,157 |
  | `picks-v2` 90% range | 31,858 to 80,667 | 31,875 to 80,651 |
  | Exit load under 2% better than `picks-v1` | 34% | 33.5% |

  Criterion 1 is not met either way.
- **Criterion 3 does not rest on how the worst 5% is counted.** The evaluator takes the worst 6 of 137 sheets. Taking the worst 7 (rounding 5% up), or the worst 5% of all 144 hours with an empty hour as 0, gives -335,626 for `picks-v1` and -353,233 for `picks-v2`: still not met.
- **Not recomputed:** the run-up and liquid-buys rows of the first table. They were not eligible and change no verdict, but the pointer to the run-up filter under What this shows rests on the evaluator's figures alone.

## What this shows

- **`picks-v2` did not repeat its holdout result on these six days.** It was 1,384 GP per hour behind `picks-v1` (2.4%), better in a third of the resamples, lower under matched first and worse in its worst 5% of sheets. It fails three of the five criteria here, where it passed all five on the holdout.
- **The honest reading has not changed, only its sign this week.** The exit load changed 11 of 144 hours, by one pick each, and the `paper-v1` result turns on whichever single large outcome lands in those hours: leave out the one Steel bar hour and the small gain of the earlier periods is back. Under matched first it leans slightly behind `picks-v1` with or without that hour, as it did on the holdout without 4 December. Six days and 11 differing hours cannot tell a cheap guard from noise. Nothing here is a reason to roll back to `picks-v1`, and nothing is a reason to trust the 5% line more than the tuning note did.
- **The Execution grade still sorts ideas the way it did.** Over the six days, grade A beat B and C on both win rate and GP per idea, for every idea and for published ideas, graded hourly or daily. Taking every idea, it did so on each of the six days. Grade A's GP per idea was about a fifth lower than before (+5,468 against +6,888) and its share kept fell from 49.5% to 44.7%. Grade C still lost about all it promised (-91.5% against -91.0%), and grade B still kept almost nothing.
- **The run-up filter is the thing to look at next,** with the trade log to tell the two fill readings apart.

## Limits

- **Six days, 137 idea hours.** 7 of the 144 hours (14 December 01:00, 07:00 and 15:00, 15 December 10:00, 16 December 12:00 and 14:00, 17 December 12:00) have no ideas. The task log shows why they are empty rather than missing: in each, the hourly snapshot build succeeded but logged 0 ideas, with every row at Data grade C, and the publish run succeeded with 0 ideas published. The snapshot and the scored record both hold the same 137 idea hours (96,256 idea rows), and no idea row is left unscored. So these are hours with no sheet, not hours with an unscored sheet. They count as 0 for both rules, as the pre-registered measure says, so they lower both GP per hour figures alike and do not change the difference. The cause is in the 5-minute prices: six of those hours had an outage bucket in their price hour (a bucket holding under 0.6 times the usual item count; ratios 0.04 to 0.59) and the seventh, 14 December 15:00, had a bucket missing from it (11 of 12), so the mart graded every item C and published no ideas, as the Data grade is meant to (a data fault is withheld, never shown). For example, the 00:05 bucket of 14 December held 675 items against about 1,850 in its neighbours, and 15 December 09:00 to 09:20 held 66 to 516 items against about 1,400. Since 20 October, 38 of 1,444 builds (2.6%) published no ideas for this reason; these six days had 7 of 144 (4.9%).
- **Few days for a bootstrap.** The day-block bootstrap has only six blocks to draw from, so its share of resamples moves in large steps (there are only 6^6 = 46,656 possible draws; see Independent check), and per-day figures rest on 21 to 24 sheets.
- **Paper only.** Every result is the `paper-v1` simulation (the 10% queue share) or its matched-first reading. Neither is a real fill; the manual-trade log is the test of which is closer.
- **The prospects sheets of 13 and 15 December fall in the window.** They were scored like any other hour and do not change the result.
- **Read after the fact.** The rules were fixed before the window opened, but this note was written after it closed. The run-up filter's result on these days is a third look at the same idea, not a pre-registered test.
- **GP per hour is per isolated sheet,** not an income anyone could earn hour after hour: consecutive sheets repeat items and share buy limits.
