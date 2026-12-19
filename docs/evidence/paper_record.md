# The first paper record and the Execution grade check

Run on 5 December 2026 against the live lake (read only), with the rules in `docs/methodology/paper_record.md` (scorer `paper-v1`, grade `exec-grade-v1`, policy `casual-v1`). The data is CC BY-NC-SA 3.0 (ADR-0013) and stays out of git. Each figure below comes from one of the probes listed at the end.

## What was scored

- **791,906 idea rows** from `gold/market_snapshot`, over 1,051 idea hours: the hours ending 19 October 23:00 UTC to 4 December 02:00 UTC whose 24-hour horizon had passed by the newest ingested bucket (5 December 03:00 UTC). The first hour was built but never deployed; the first hour that went live was 20 October 02:00.
- **104,800 were published** (top 100 of an hour that went live). 1,046 of those are Old school bond ideas. The not-flippable seed flags them, and they are left out below because a bought bond cannot be re-sold as bought (ADR-0008 amendment). The bond stayed an idea until the fix merged on 4 December. On paper its ideas made 1.0B GP that no one could have made.
- **Entry start:** for the 1,048 hours that went live, the entry window opened at the first 5-minute bucket after publication, 5 to 35 minutes after the hour closed (median 15). The 3 hours that never went live start at their 45-minute AT4 deadline.
- **Forced-exit prices:** 26,236 published ideas had a forced exit. 309 of them had no instant sell in their last hour and used the last one before it (`last_trade`). None lacked a price altogether.

## The published record

| Published ideas, bond excluded | Count |
|---|---|
| Scored | 103,754 |
| Nothing bought (`no_fill`) | 27,993 (27%) |
| Won | 52,517 |
| Lost | 23,232 |
| Broke even | 12 |
| Median result of an idea that bought anything | +26,024 GP |
| Total realised | -13.48B GP |
| Total promised (`net_gp`) | 16.89B GP |

Two thirds of the ideas that bought something won, but the losses were larger than the wins. The loss is in the forced exits.

| Leg | GP |
|---|---|
| Sales at the target | +4.17B |
| Forced exits: price fell below the buy | -12.38B |
| Forced exits: tax | -5.27B |

The buy price is the instant-sell average, and a forced exit sells on that same side. So the forced loss is the price moving against the idea, not a spread paid twice. Ideas priced at 1M GP or more carried 11.31B of the 13.48B.

The totals add up overlapping ideas. The same item is often an idea hour after hour, and one player could follow only some of them (the buy limit resets every 4 hours, and capital is shared). They measure the rule, not an income anyone could have earned.

## The Execution grade, checked walk-forward

Each item was graded at 00:00 UTC every day from 3 November to 3 December. A grade used only the item's own scored ideas from the 14 days before, and only those already scored at that moment. Each idea of that day was then scored with the grade it carried. Grading every hour instead, as the page does, gave the same picture: grade A kept 49.5% of its promise (49.8% daily), B 2.5% (3.1%), C -91.0% (-90.9%).

**Every idea, 3 November to 3 December** (the bond excluded):

| Grade | Ideas | Items | Bought anything | Won, of those | Median, of those | 5th percentile | Worst | Realised | Share of promise kept |
|---|---|---|---|---|---|---|---|---|---|
| A | 165,296 | 902 | 152,111 | 94.5% | +2,740 | -117 | -2,550,550 | +1.14B | 49.8% |
| B | 174,187 | 1,122 | 147,573 | 87.2% | +2,224 | -22,354 | -5,240,822 | +0.11B | 3.1% |
| C | 165,077 | 806 | 129,196 | 75.7% | +7,056 | -558,416 | -10,030,950 | -10.24B | -90.9% |
| not rated | 25,801 | 900 | 15,509 | 82.7% | +322 | -66,881 | -5,287,582 | -0.37B | -59.2% |

**Published ideas only**, same period:

| Grade | Ideas | Items | Bought anything | Won, of those | Median, of those | Realised | Share of promise kept |
|---|---|---|---|---|---|---|---|
| A | 4,067 | 243 | 3,614 | 87.1% | +50,000 | +268.8M | 51.5% |
| B | 11,517 | 551 | 8,650 | 74.8% | +17,415 | -98.3M | -7.4% |
| C | 53,308 | 589 | 37,962 | 68.7% | +26,894 | -6.34B | -77.1% |
| not rated | 2,291 | 203 | 1,105 | 55.6% | +3,192 | -230.6M | -54.9% |

Grade A by week (weeks start on Monday), split into one-coin ideas (the sell price one coin above the buy, possible only where the sale pays no tax) and the rest:

| Week of | Ideas, one-coin / rest | Won (bought), one-coin / rest | Share kept, one-coin | Share kept, rest | Share kept, all grade A |
|---|---|---|---|---|---|
| 2 November | 7,339 / 24,123 | 98.1% / 93.5% | 93.4% | 43.6% | 56.1% |
| 9 November | 8,420 / 28,924 | 98.4% / 93.2% | 93.6% | 40.1% | 52.8% |
| 16 November | 8,889 / 29,814 | 98.2% / 93.9% | 93.1% | 38.9% | 52.7% |
| 23 November | 7,172 / 28,442 | 98.6% / 92.9% | 92.3% | 30.0% | 43.6% |
| 30 November (to 3 December) | 4,730 / 17,443 | 98.7% / 93.1% | 91.7% | 27.3% | 41.6% |

Of the 841 items that carried grade A on at least 10 ideas, 770 made money over the period and 71 lost.

### What this does and does not show

- **The grade sorts ideas by outcome, and the order held in every week.** Grade A made money each week; grade C, the most common grade among published ideas this month (53,308 of 71,183), lost 77% of what it promised.
- **Grade A's wider-margin ideas are slipping.** They kept 43.6% of their promise in the first week and 27.3% in the last, under the grade's own 30% line in the final two weeks, while still winning 93% of the time. Either these items got harder to trade, or a 14-day window reacts too slowly. The live record will show which within weeks. It is the first thing to watch, and a reason not to rank on the grade yet (ADR-0022).
- **Almost half of grade A's result is one-coin ideas.** 36,550 of the 165,296 grade A ideas (215 items) made +506.7M: 92.9% kept, 98.4% won. The other 128,746 (862 items) made +636.6M: 36.4% kept, 93.3% won. The one-coin results depend most on the 10% queue share, the assumption the simulator is least able to check. They are the first thing the manual-trade log has to test.
- **The 30% line is not fully out of sample.** It was one of four candidate rules tried on a first, uncorrected scoring of these same weeks, before the scorer's corrections (forced exits with no price, entry from publication, embargo, the bond). The gap between A and C is the evidence; the exact line is not.
- **None of this is real trading.** ADR-0008's known biases apply. Kickoff decision 12's manual-trade check is the test of whether the fills happen.
- **Checked again on 12 to 17 December** (`docs/evidence/out_of_sample_1217.md`): graded hourly, grade A still beat B and C on win rate and GP per idea, on each of the six days.

## Checks on the scorer

- **An independent implementation agreed exactly.** It was written from the methodology text alone, in plain Python with integer arithmetic, without reading `src/ge_intel/paper.py` (`docs/research/probes/paper_independent_scorer.py`).
  - **Sample:** 404 ideas, 400 drawn at random with seed 20261205, plus the first idea of the Abyssal bludgeon, Air rune, Ancient essence and Old school bond.
  - **Result:** all 404 matched on every field: entry start, quantity bought, completion time, sold, forced, forced price, realised GP and outcome.
  - **Coverage:** the sample exercised partial fills, forced exits and hours that never went live. It did not reach the `last_trade` fallback, a flat result or the tax cap; `tests/test_paper.py` covers those.
- **Three ideas traced by hand from the raw 5-minute rows** (from the independent run):
  - Ashes, 3 December 15:00, rank 478: bought 20 of 2,408, sold all 20 at the target, +20 GP.
  - Splitbark gauntlets, 28 November 11:00, rank 469: bought 2 of 7, none sold at the target, forced exit at 2,400, -610 GP.
  - Wrath rune, 21 October 12:00, rank 59: no instant sell at or below 285 in 4 hours, nothing bought.
- **Unit tests** (`tests/test_paper.py`) each work out one rule by hand:
  - start at publication, the first successful publish only, and the 45-minute start for an hour that never went live;
  - the 4-hour entry window, and the 10% shares rounded down;
  - selling only after the buy completed and before the horizon;
  - partial fills;
  - the forced exit at the last hour's VWAP, and the `last_trade` fallback;
  - a flat result;
  - the top-100 rule, the horizon embargo and the not-flippable flag;
  - other policies, and rows that are not ideas, left alone;
  - the tax exemption and cap, and each grade boundary;
  - the pick-sheet rule.
- **Mutation check:** nine deliberate rule changes to the scorer each fail at least one test, as does a changed tax rate used as a control. Examples are selling before the buy completed, rounding the 10% share up, and widening the forced-exit hour.
- **The real task, rehearsed:** `score_paper` (ADR-0022, the next pull request) re-scored every hour on a local Delta lake built from the same data. It took 1,051 hours in 11.5 minutes, and the next hourly run had nothing left to score.

## Rebuild

```bash
.venv/bin/uv run ge-intel paper pull --cache data/cache     # R2 key from the Keychain, read only
.venv/bin/uv run ge-intel paper score --cache data/cache
.venv/bin/python docs/research/probes/paper_evidence.py data/cache
.venv/bin/python docs/research/probes/paper_grade_walkforward.py data/cache --hourly
.venv/bin/python docs/research/probes/paper_independent_scorer.py --trace
```

The pull read about 170 data files and their logs: a few hundred Class B operations, against 97,023 used of 10M this month at the time.
