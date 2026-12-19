# Data grade validation (`data-grade-v2`), 1 November to 10 December 2026

Run on 19 December 2026, read only, from the development cut of the 19 December pull (everything before 12 December 00:00 UTC). The price data is CC BY-NC-SA 3.0 (ADR-0013) and stays out of git; per-row grades were written outside the repository. Every figure here is a count, share, median or percentile. **Probe:** `docs/research/probes/data_grade_validation.py` (about 2 minutes on a laptop).

## Why

ADR-0009 says the Data grade is validated by a "monthly check that grade C rows show higher error and revision rates". The grade was derived on 20 October from two weeks of data (`docs/methodology/data_grade.md`), and nothing had checked it since. This is the first check, on six weeks the derivation never saw.

## Method

- **Regrade.** For every snapshot hour from 1 November 00:00 to 10 December 23:00 UTC (960 hours), every item that traded in the trailing 24 hours gets the mart's inputs and grade, rebuilt from the 5-minute buckets as `dbt/models/marts/market_snapshot.sql` builds them:
  - two-sided hours in the last 24;
  - the price hour's distance from the item's own 24-hour median, on the worse side, rounded to 1 decimal place;
  - the window's recorded and outage buckets, with outages replayed oldest first by the ingest rule (`ingest.classify`) from the item count of each bucket;
  - the price hour's 12 buckets.

  That gives 4,051,621 item-hours, 1,992,549 of them with both sides quoted.
- **Staleness is a proxy.** The mart reads minutes since the staler side traded from `/latest`, fetched about 8 minutes after the hour; the dev data has no `/latest`. Each side's last trade is taken as the midpoint of its newest bucket up to the hour's own fetch time (from the mart where it has the hour, otherwise the median delay of 8 minutes 23 seconds). The cross-check below measures what this costs.
- **Outcomes** are the derivation's. **Next-hour drift** is the larger of the two sides' moves from the price-hour VWAP to the next hour's VWAP, counted only when both sides trade in the next hour. **Both sides trade next hour** is the share of item-hours where they do.
- **Weeks** are 7-day blocks from 1 November. The last block, 6 to 10 December, has 5 days.
- **C is split.** Half of all item-hours are C because one side did not trade in the price hour, so they have no quoted price and no drift. The October tables only saw quoted item-hours, so C is shown both ways.

## The answer

- **The ordering holds every week.** A drifts less than B, and B less than C, on both the median and the 90th percentile. Both sides trade again most often for A, then B, then C.
- **A still meets its criterion.** Its median next-hour drift is 0.83% to 0.93% each week, well under the 2% tax.
- **C: met on all C rows, missed on quoted C rows, met at each cut.** The criterion is that both sides trade again less than two times in three.
  - **All C item-hours**, including those missing a side in the price hour, trade again 32% of the time. The criterion is met in every week.
  - **Quoted C item-hours** trade again 67.0% to 68.8% of the time each week. That is just above two in three, so on these rows the criterion is missed in every week, narrowly.
  - **At the cuts themselves, it still holds.** At 15 two-sided hours both sides trade again 65.3% of the time, against 69.5% at 16. Measured at the hour boundary as derived, 30 to 45 minutes since trade gives 64.1%, against 74.3% at 20 to 30.
  - **Two rules lift quoted C above two in three.**
    - Rows withheld for sitting more than 10% from their median trade again 94.2% of the time. That rule was cut on drift, not on trading again, and they drift a median 11.74%.
    - Rows withheld for staleness trade again 78.1% of the time.
    - Without either group, quoted C would trade again under two in three: 56.2% without the first, 64.7% without the second.
  - **Why 78.1% and not 64.1%.** The 78.1% is measured at publication, about 8 minutes after the hour, on rows that have already passed the 16-hour coverage rule, so the thinnest items are gone. The 64.1% is measured at the hour boundary, on all quoted rows.
- **Every derived cut is still where the data puts it** (tables below). 24 of 24 two-sided hours is still the only coverage under 2% median drift. 10 minutes and 5% are still the last bands under 2%. More than 10% from the median is still where drift passes twice the tax: 6.69% at 10% to 15%, against 3.82% at 5% to 10%.

## By grade, whole period

| Grade | Item-hours | Share | Median next-hour drift | 90th percentile drift | Both sides trade next hour |
|---|---:|---:|---:|---:|---:|
| A | 495,962 | 12.2% | 0.88% | 4.04% | 100.0% |
| B | 561,113 | 13.8% | 1.58% | 9.75% | 95.0% |
| C, both sides quoted | 935,474 | 23.1% | 6.00% | 47.38% | 67.9% |
| C, one side missing in the price hour | 2,059,072 | 50.8% | | | 15.9% |
| C, all | 2,994,546 | 73.9% | 6.00% | 47.38% | 32.2% |

## By grade, by week

| Week from | Grade | Item-hours | Share of week | Median drift | 90th percentile drift | Both sides next hour |
|---|---|---:|---:|---:|---:|---:|
| 1 Nov | A | 99,148 | 13.9% | 0.93% | 4.26% | 100.0% |
| 1 Nov | B | 96,533 | 13.6% | 1.84% | 10.74% | 94.8% |
| 1 Nov | C, both sides quoted | 168,913 | 23.7% | 6.63% | 48.07% | 68.8% |
| 1 Nov | C, one side missing | 347,196 | 48.8% | | | 16.6% |
| 8 Nov | A | 83,399 | 11.7% | 0.90% | 4.17% | 100.0% |
| 8 Nov | B | 103,616 | 14.6% | 1.56% | 9.63% | 95.7% |
| 8 Nov | C, both sides quoted | 165,937 | 23.3% | 6.36% | 49.19% | 67.9% |
| 8 Nov | C, one side missing | 358,061 | 50.4% | | | 16.1% |
| 15 Nov | A | 94,627 | 13.3% | 0.88% | 4.07% | 100.0% |
| 15 Nov | B | 92,717 | 13.1% | 1.67% | 9.93% | 94.7% |
| 15 Nov | C, both sides quoted | 165,500 | 23.3% | 5.69% | 46.87% | 68.6% |
| 15 Nov | C, one side missing | 356,787 | 50.3% | | | 15.9% |
| 22 Nov | A | 74,929 | 10.6% | 0.91% | 4.01% | 100.0% |
| 22 Nov | B | 100,147 | 14.1% | 1.50% | 9.25% | 94.5% |
| 22 Nov | C, both sides quoted | 159,957 | 22.6% | 5.62% | 46.26% | 67.0% |
| 22 Nov | C, one side missing | 372,894 | 52.7% | | | 15.4% |
| 29 Nov | A | 78,951 | 11.2% | 0.85% | 3.76% | 100.0% |
| 29 Nov | B | 101,241 | 14.3% | 1.47% | 9.24% | 95.2% |
| 29 Nov | C, both sides quoted | 160,446 | 22.7% | 5.77% | 45.97% | 67.3% |
| 29 Nov | C, one side missing | 365,934 | 51.8% | | | 15.8% |
| 6 Dec | A | 64,908 | 12.9% | 0.83% | 3.82% | 100.0% |
| 6 Dec | B | 66,859 | 13.2% | 1.48% | 9.80% | 94.7% |
| 6 Dec | C, both sides quoted | 114,721 | 22.7% | 5.91% | 47.92% | 67.9% |
| 6 Dec | C, one side missing | 258,200 | 51.2% | | | 15.6% |

The shares barely move from week to week. A is 10.6% to 13.9% of item-hours and B is 13.1% to 14.6%.

### Without the staleness proxy

The mart keeps its own grade on every idea row: grade A or B, with a positive net GP. On those rows the ordering needs no proxy:

| Week from | Mart grade | Idea rows | Median drift | 90th percentile drift | Both sides next hour |
|---|---|---:|---:|---:|---:|
| 1 Nov | A | 58,818 | 1.17% | 5.03% | 99.9% |
| 1 Nov | B | 69,725 | 2.20% | 11.71% | 95.1% |
| 8 Nov | A | 49,398 | 1.14% | 5.00% | 99.9% |
| 8 Nov | B | 73,188 | 1.97% | 10.73% | 95.8% |
| 15 Nov | A | 55,731 | 1.09% | 4.87% | 100.0% |
| 15 Nov | B | 66,097 | 2.05% | 10.94% | 95.0% |
| 22 Nov | A | 44,115 | 1.12% | 4.80% | 99.8% |
| 22 Nov | B | 69,180 | 1.89% | 10.27% | 94.8% |
| 29 Nov | A | 46,275 | 1.04% | 4.55% | 99.9% |
| 29 Nov | B | 71,164 | 1.84% | 10.25% | 95.4% |
| 6 Dec | A | 37,924 | 1.02% | 4.57% | 99.9% |
| 6 Dec | B | 46,978 | 1.85% | 10.86% | 95.0% |
| All | A | 292,261 | 1.10% | 4.83% | 99.9% |
| All | B | 396,332 | 1.97% | 10.80% | 95.2% |

Idea rows drift a little more than all A and B rows: a quoted margin wide enough to clear the tax is more often a price on the move. A stays under 2% every week.

### Why quoted item-hours are C

The rule shown is the first that fires, in the mart's order:

| Rule | Item-hours | Median drift | Both sides next hour |
|---|---:|---:|---:|
| Under 16 two-sided hours | 385,789 | 3.85% | 41.6% |
| More than 10% from the 24-hour median | 289,967 | 11.74% | 94.2% |
| Staler side more than 30 minutes before publication | 227,182 | 2.96% | 78.1% |
| Price hour missing a bucket or hit an outage | 32,536 | 1.36% | 75.6% |

The 24-hour window rule (fewer than 259 of 288 buckets) never fired in this period, because every bucket without rows was recorded as an outage. Only the boundary tests cover it.

## October against now

The October tables are quoted from `docs/methodology/data_grade.md`. They were derived on `/1h` data (6 to 19 October) and 24 hours of `/5m` data. The new figures are hourly VWAPs built from the 5-minute buckets, over quoted item-hours from 1 November to 10 December.

**Input 1: two-sided hours in the last 24**

| Two-sided hours | October median drift | October both next | Item-hours now | Median drift now | Both next now |
|---:|---:|---:|---:|---:|---:|
| 12 | 4.03% | 52.2% | 31,085 | 3.89% | 53.7% |
| 14 | 3.98% | 61.3% | 35,479 | 3.64% | 61.3% |
| 15 | 3.64% | 64.9% | 38,332 | 3.63% | 65.3% |
| 16 | 3.28% | 69.1% | 42,496 | 3.51% | 69.5% |
| 18 | 3.27% | 75.2% | 54,110 | 3.52% | 76.9% |
| 20 | 3.21% | 83.5% | 80,009 | 2.94% | 86.0% |
| 22 | 3.01% | 91.2% | 110,568 | 2.67% | 91.4% |
| 23 | 2.05% | 95.6% | 174,712 | 2.16% | 95.0% |
| 24 | 1.28% | 99.1% | 924,286 | 1.35% | 98.9% |

**Input 2: minutes since the staler side traded.** This is measured at the hour boundary from the bucket midpoint, as the derivation measured it, not at publication.

| Minutes | October median drift | October both next | Item-hours now | Median drift now | Both next now |
|---|---:|---:|---:|---:|---:|
| 0 to 5 | 1.33% | 97.8% | 609,365 | 1.26% | 97.7% |
| 5 to 10 | 1.99% | 93.4% | 336,418 | 1.79% | 92.5% |
| 10 to 15 | 2.21% | 86.9% | 224,476 | 2.09% | 86.8% |
| 15 to 20 | 2.40% | 81.0% | 169,238 | 2.41% | 81.4% |
| 20 to 30 | 2.96% | 74.9% | 238,204 | 2.68% | 74.3% |
| 30 to 45 | 3.41% | 63.8% | 242,341 | 3.05% | 64.1% |
| 45 to 60 | 4.14% | 55.5% | 172,507 | 3.35% | 53.9% |

**Input 3: the price hour against its own 24-hour median.** Item-hours with 16 or more two-sided hours only.

| Distance | October median drift | Item-hours now | Median drift now | Both next now |
|---|---:|---:|---:|---:|
| within 2% | 0.69% | 647,368 | 0.71% | 95.5% |
| 2% to 5% | 1.76% | 356,801 | 1.78% | 94.9% |
| 5% to 10% | 3.98% | 218,256 | 3.82% | 93.2% |
| 10% to 15% | 6.97% | 99,427 | 6.69% | 91.7% |
| 15% to 25% | 10.50% | 96,922 | 10.13% | 90.8% |
| 25% to 50% | 16.67% | 87,876 | 16.28% | 89.6% |
| 50% to 100% | 24.85% | 51,077 | 24.89% | 88.9% |
| 2 to 3 times | 33.29% | 25,162 | 33.33% | 87.6% |
| over 3 times | 50.36% | 19,838 | 49.13% | 84.0% |

The new figures sit close to October's, and every pattern still runs in the same direction. Under 16 two-sided hours, drift now runs a little lower than in October. Both sides trade again at almost exactly the October rates, so the C cut at 16 sits where it did.

## Cross-check against the mart

There are 688,593 mart idea rows in the period. The regrade found every one of them.

| Check | Agreement |
|---|---:|
| Two-sided hours in the last 24 | 100.00% |
| Distance from the 24-hour median (1 dp) | 100.00% |
| Recorded and outage buckets in the window | 100.00% |
| Price-hour VWAPs | 100.00% |
| **Grade, using the mart's own minutes since trade** | **100.00%** |
| Minutes since trade: proxy within 2 minutes of `/latest` | 77.36% |
| Proxy and `/latest` on the same side of 10 minutes | 87.84% |
| Proxy and `/latest` on the same side of 30 minutes | 98.60% |
| **Grade, using the staleness proxy** | **92.45%** |

| Mart grade | Proxy regrade A | Proxy regrade B | Proxy regrade C |
|---|---:|---:|---:|
| A | 274,102 | 18,158 | 1 |
| B | 24,191 | 362,477 | 9,664 |

- **The logic is exact.** Given the mart's own staleness, the regrade matches the mart's grade on every idea row. Every input that comes from the 5-minute buckets matches too.
- **The gap is staleness.** It comes from the proxy alone:
  - A 5-minute bucket cannot place a trade inside its 5 minutes, so the 10-minute line is where most disagreements fall. They run both ways (18,158 A to B, 24,191 B to A), so the A and B shares are about right overall.
- **Absent buckets.** 45 buckets have no rows in the data. The mart's window counts show they were recorded as empty outages, not left unrecorded. The first run assumed the opposite, and 20 hours on 24 and 25 November disagreed until it was corrected.
- **Hours without mart rows.** 27 of the 960 hours have no mart rows. Each has an outage bucket in its price hour, so every item is C and the hour has no ideas to keep. The regrade finds no A or B rows in any of them.

## What it means

Six weeks after it was set, on data it never saw, the Data grade still does what it says. Prices quoted at grade A barely move in the next hour: a median 0.9%, with nine in ten moves under about 4%. At grade B they move about twice as much. At grade C (quoted) they move a median 6%, and one in ten moves more than 47%. The order holds in every week. Each threshold still sits where the October data put it: on the derivation's tables, none would move.

The one criterion that reads differently is C's. Across all C rows it is met: they trade again 32% of the time. On quoted C rows it is narrowly missed, at 68%. The October rule asked each input whether both sides trade again less than two times in three, and at each cut they still do. Quoted C also holds rows withheld for an outlying price, which trade again readily but at a different price, and rows withheld for staleness measured at publication. That is a reading of the criterion, not a fault in the grade. For the outlying prices, the drift is the measure that matters.

## Limits

- **One source feed.** Prices, staleness and outcomes all come from the same Wiki real-time feed (Jagex data since 30 September). There is no independent price to call an error. As in the derivation, the outcome is drift: a price that moves is not wrong.
- **Revisions are not measured.** ADR-0009 also asks for revision rates. The `/1h` reconciliation input does not exist yet (M2), so nothing here measures how often a quoted price is later revised.
- **Volume is not used.** The grade has no volume input (tested and dropped in October), and the outcomes weigh a thin market the same as a deep one. A grade A price on a few trades counts as much as one on thousands.
- **Staleness is a proxy.** The by-grade tables use it on every item-hour, and 7.5% of idea rows grade differently with it. The idea-row table uses the mart's own grade and shows the same order.
- **Staleness at publication overlaps the next hour.** Trades in the first 8 minutes after the hour count towards staleness, live and here. Part of grade A's "both sides trade next hour" is therefore known when the grade is set. Its drift figures are unaffected.
- **Only idea rows can be cross-checked.** Retention keeps only idea rows in the mart (grades A and B), so the C side of the regrade has no mart rows to compare with. Its inputs come from the same code path as the A and B rows, which match exactly.
- **Six weeks, one regime.** Every row is in one measurement regime (`measurement-jagex`). A regime change would need its own check.

## Boundary tests

`tests/test_data_grade.py` builds the real dbt mart once, on a small synthetic lake. It then runs the mart's own compiled SQL again under three more bucket manifests for the window rules. The file takes 15 to 25 seconds on a laptop. Setting the A staleness edge to 11 minutes, or the window minimum to 258, fails it. In each test the item is grade A on every input but one, and that input sits exactly on one side of an edge. The test also asserts the input value, so a pass cannot be a near miss.

The edges, with the grade each side lands on:

| Input | One side | Other side |
|---|---|---|
| Two-sided hours, A edge | 24: A | 23: B |
| Minutes since trade, A edge | 10: A | 11: B |
| Distance from median, A edge | 5.0%: A | 5.1%: B |
| Minutes since trade, C edge | 30: B | 31: C |
| Distance from median, C edge | 10.0%: B | 10.1%: C |
| Two-sided hours, C edge | 16: B | 15: C |
| Recorded buckets in the window | 259, one an outage: A | 258: every row C |

Two more cases withhold every row as C: a bucket missing from the price hour, and an outage bucket in the price hour. The edge values are written into the test, so a retune fails it until the methodology and the tests change together.

Each input is the worse of the two sides, so five more items move one side only, and each lands on B:

| Item | Pins |
|---|---|
| Instant sell last traded 11 minutes ago, instant buy 5 | the staler side sets minutes since trade |
| Instant buy last traded 11 minutes ago, instant sell 5 | the same, from the other side |
| Instant buy 5.5% below its median | the buy side counts, and a fall counts as much as a rise |
| Instant sell 5.3% below its median | a fall on the sell side counts too |
| Instant buy traded in 23 hours, instant sell in 24 | an hour is two-sided only if both sides traded |

Each threshold moved one unit either way, each comparison flipped, and each of these input definitions changed (the newer trade in place of the older, one side only, the sign of a move kept), fails at least one test. The one change that passes is dropping the "time of last trade is known" guard from the A rule, which changes nothing: an unknown time already falls through to B.
