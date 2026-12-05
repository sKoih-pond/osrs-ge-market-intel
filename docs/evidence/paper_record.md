# The first paper record and the Execution grade check

Run on 5 December 2026 against the live lake (read only), with the rules in `docs/methodology/paper_record.md` (scorer `paper-v1`, grade `exec-grade-v1`, policy `casual-v1`). The data is CC BY-NC-SA 3.0 (ADR-0013) and stays out of git; every figure below can be rebuilt with the commands at the end.

## What was scored

- Every idea row in `gold/market_snapshot` from the first live hour (hour ending 19 October 23:00 UTC) whose 24-hour horizon had passed by the newest ingested bucket (5 December 03:00 UTC): **791,906 ideas** over 1,079 hours.
- **104,800 were published** (top 100 of an hour that went live). 1,046 of those are Old school bond ideas. They are flagged by the not-flippable seed and left out below, because a bought bond cannot be re-sold as bought (ADR-0008 amendment). The bond stayed an idea until the fix merged on 4 December, and on paper its ideas made 1.0B GP that no one could have made.
- The entry window opened at the first 5-minute bucket after each hour went live: a median of 15 minutes after the hour closed (5 to 45 minutes).
- Forced exits: 309 published ideas had no instant sell in their last hour and used the last one before it (`last_trade`). No idea lacked a price altogether.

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

Two thirds of the ideas that bought something won, but the losses were larger than the wins. Almost all the loss is in the forced exits: an idea that does not sell at its target within 24 hours is sold at the instant-sell price, paying the spread and the tax again. Items priced at 1M GP or more carried most of it.

The totals add up overlapping ideas: the same item is often an idea hour after hour, and one player could follow only some of them (the buy limit resets every 4 hours, and capital is shared). They measure the rule, not an income anyone could have earned.

## The Execution grade, checked walk-forward

Each item was graded at 00:00 UTC every day from 3 November to 3 December. Each grade used only the item's own scored ideas from the 14 days before, and only those already scored at that moment. Each idea of that day was then scored with the grade it carried. In production the grade is computed hourly; daily is the more conservative check, because each grade is up to a day older.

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

Grade A held in every week (weeks start on Monday):

| Week of | Grade A ideas | Won, of those that bought | Realised | Share kept |
|---|---|---|---|---|
| 2 November | 31,462 | 94.7% | +243.0M | 56.1% |
| 9 November | 37,344 | 94.5% | +274.0M | 52.8% |
| 16 November | 38,703 | 95.0% | +271.4M | 52.7% |
| 23 November | 35,614 | 94.2% | +223.1M | 43.6% |
| 30 November (to 3 December) | 22,173 | 94.4% | +131.9M | 41.6% |

Of the 841 items that carried grade A on at least 10 ideas, 770 made money over the period and 71 lost.

### What this does and does not show

- The grade sorts ideas by outcome, and the order held week after week. Grade C, the most common grade among published ideas this month (53,308 of 71,183), lost 77% of what it promised.
- **About half of grade A's result is one-coin items.** Ideas priced under 50 GP (runes, essence, feathers, logs: no tax, one coin of margin, very large queues) were 50,087 of the 165,296 grade A ideas and made +559.9M (86.1% of promise kept, 97.6% won). The rest made +583.5M (35.5% kept, 93.1% won). The one-coin results depend most on the 10% queue share, the assumption the simulator is least able to check, so they are the first thing the manual-trade log has to test.
- **The 30% line is not fully out of sample.** It was one of four candidate rules tried on a first, uncorrected scoring of these same weeks, before the scorer's corrections (forced exits with no price, entry from publication, embargo, the bond). The evidence is the size of the gap between A and C, and how steady it was week by week. The exact line is not the evidence.
- None of this is real trading. ADR-0008's known biases apply, and kickoff decision 12's manual-trade check is the test of whether the fills happen.

## Checks on the scorer

- **An independent implementation agreed exactly.** It was written from the methodology text alone, in plain Python with integer arithmetic, without reading `src/ge_intel/paper.py` (`docs/research/probes/paper_independent_scorer.py`). On 404 ideas (400 drawn at random with seed 20261205, plus the first idea of the Abyssal bludgeon, Air rune, Ancient essence and Old school bond), all 404 matched on every field: entry start, quantity bought, completion time, sold, forced, forced price, realised GP and outcome. The sample exercised partial fills, forced exits and hours that never went live; it did not reach the `last_trade` fallback, a flat result or the tax cap, which `tests/test_paper.py` covers.
- **Three ideas traced by hand from the raw 5-minute rows** (from the independent run):
  - Ashes, 3 December 15:00, rank 478: bought 20 of 2,408, sold all 20 at the target, +20 GP.
  - Splitbark gauntlets, 28 November 11:00, rank 469: bought 2 of 7, none sold at the target, forced exit at 2,400, -610 GP.
  - Wrath rune, 21 October 12:00, rank 59: no instant sell at or below 285 in 4 hours, nothing bought.
- **Unit tests:** `tests/test_paper.py` works out each rule by hand: publication start, the 4-hour entry window, completion before selling, partial fills, both forced-exit prices, the 45-minute start for an hour that never went live, the top-100 rule, the horizon embargo, the not-flippable flag, other policies left alone, the tax exemption and cap, and each grade boundary.

## Rebuild

```bash
.venv/bin/uv run ge-intel paper pull --cache data/cache     # R2 key from the Keychain, read only
.venv/bin/uv run ge-intel paper score --cache data/cache
.venv/bin/python docs/research/probes/paper_grade_walkforward.py data/cache
.venv/bin/python docs/research/probes/paper_independent_scorer.py
```

The pull read about 170 data files and their logs: a few hundred Class B operations, against 97,023 used of 10M this month at the time.
