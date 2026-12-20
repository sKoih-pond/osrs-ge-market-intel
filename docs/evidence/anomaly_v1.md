# AT6: anomaly scan v1, first offline run

**AT6:** the anomaly feed never presents a data-quality problem as a market anomaly, and every alert lists its evidence: size of move, persistence, volume, and data grade. Checked by an automated test on injected bad data and a manual review of 20 live alerts. Plan step 8 (`docs/plans/v1.md`) sets the rule: moves of at least 3 robust z against the 7-day median that persist two hours on grade A or B data, with data faults held back with their reason.

Run on 19 December 2026, read only, on the local development copy of `silver/prices_5m` (CC BY-NC-SA 3.0, ADR-0013; it stays out of git). Code: `src/ge_intel/anomaly.py` (`anomaly-v1`); the published feed (20 December): `src/ge_intel/anomaly_feed.py`. Tests: `tests/test_anomaly.py`, `tests/test_anomaly_feed.py`. Probe: `docs/research/probes/anomaly_scan.py`. The per-row output (`alerts.parquet`, `held_back.parquet`) stays on the laptop. This note holds totals and 20 alerts for review, with no prices.

## The rules

An hour is labelled by its start: hour `T` covers the twelve 5-minute buckets in [T, T + 1h). The mart's Data grade for hour `T` is the row with `price_window_start = T` (its `snapshot_at` is the hour's end). The probe checked that key on 198 idea rows from a seeded sample of 200 (the same rows each run): the mart's instant-buy VWAP equals the scan's high-side VWAP to 2e-16.

Per item-hour, the scan takes each side's VWAP, volume, number of buckets traded and minutes from the end of its last traded bucket to the hour's end. A side traded in a bucket when its price is set and its volume is above zero.

- **Move.** The mid is the mean of the two sides' VWAPs, so one side alone is not enough. Its robust z is (mid - median) / (1.4826 x MAD) over the item's hourly mids in the previous 168 hours of the same measurement regime (`regime_id`, ADR-0006), not counting the current hour. A regime change restarts the history: the new source's level is never read as a move, and for its first 72 hours a move is held back as `no_history`. An hour has moved at |z| of 3 or more. On a flat history (MAD 0) any departure counts as a move, so that `no_history` can hold it back instead of letting it disappear.
- **Candidate.** It moved the same way in this hour and the hour before. Persistence is the run length: hours in a row moved the same way.
- **Held back.** Each rule is checked on both of the candidate's last two hours, and any hit holds it back with its reason code. A row can carry several codes.

| Code | Holds back when, in either hour |
|---|---|
| `outage` | the hour has an outage bucket: from the ingest manifest when given, otherwise derived from the prices by the ingest rule (item count below 0.6 x the median of the `ok` buckets in the previous 24 hours, `ingest.classify`), with a bucket with no rows, up to the scan's end, counting zero items as ingest records it. Also when fewer than 12 of the hour's buckets have any rows for the whole market, as the mart grades such an hour C: this catches a bucket not fetched yet, which the manifest does not list, and an hour still being filled. |
| `grade_c` | the mart's Data grade is C (when grades are given; of two rows for one item-hour, the worse) |
| `single_trade` | a side traded in only one bucket, or a side's volume is 1 |
| `stale_side` | a side's last trade ended more than 30 minutes before the hour's end |
| `one_bucket_spike` | without each side's single most extreme bucket, the mid no longer moves 3 robust z the same way. The most extreme bucket is the one whose removal pulls that side's VWAP furthest back against the move (leave one out; ties: the heavier, then the earlier), so a heavy bucket cannot hide behind a light one priced further out. A one-bucket side keeps its bucket; that is `single_trade`'s case. |
| `one_sided` | either side, on its own 7-day history, moved less than 1.5 robust z the same way. A side whose own history is flat (MAD 0) is measured against the mid's MAD instead, so a 1 GP tick on a side that never changes is not a move. |
| `no_history` | fewer than 72 hourly mids in the 7 days, or MAD 0 |

An alert carries `item_id`, `hour`, `direction`, `move_percent` (mid against the 7-day median), `z`, `persistence_hours`, `high_volume` and `low_volume` (the hour), `data_grade` (`unknown` when not supplied) and `evidence`, a list of short strings: the move and its z, each side's own z, the run length, both volumes, buckets traded and minutes since each side's last trade, the history length and the Data grade. A held-back row is the same plus `reasons`.

## Tests on injected bad data

27 tests, all on synthetic prices: six items over eight days, both sides traded in every bucket with about 1% noise. Before the module existed the file failed to collect (`ModuleNotFoundError: No module named 'ge_intel.anomaly'`). The first version passed its 19 tests. A later review found that ranking both sides against the mid's median let a heavy bucket only 2% up (less than the spread) stay in the instant-sell VWAP; a new test showed it come out as an alert, and ranking each side against its own median fixed it (20 passed). A second review found four more faults that came out as alerts (see "Review round 2"); each became a test, all six new scan tests failed as alerts before the fix, and the module passes all 27 after it.

- **Recall.** A clean two-hour move of +20% on both sides at normal volume is an alert (up, persistence 2, z of 3 or more, about +20%), and its first hour alone is not. A -20% move is a down alert. A three-hour move reports persistence 3. The alert's evidence names the move, z, "2 hours", both volumes and "Data grade B" from a supplied grade; without grades it says `unknown`.
- **Persistence.** A one-hour move is neither an alert nor held back.
- **Precision.** Each fault is injected into the clean move and must be held back with that reason alone and never appear as an alert: an outage derived from the prices (most items missing in one bucket), a bucket missing outright, an outage from the manifest, the newest hour's last two buckets missing for the whole market where the prices end, the newest hour cut off after 7 of 12 buckets, a bucket missing under a manifest that does not list it, grade C, a side traded in one bucket, a side with volume 1, a side whose trades stop 35 minutes before the hour's end, a heavy bucket at twice the price, or 2% up, in each hour, a heavy bucket at +20% next to a 1-unit decoy at +25%, a move on one side only, a 40% move on one side while the other side's flat history ticks up 1 GP, an item with 48 hours of history, and a flat history (MAD 0; no z reported).
- A change of measurement regime with a 20% step in the new source's level is neither an alert nor held back: the history restarts, so the hour has nothing to move against.
- `derive_outages` given an end counts the empty buckets after the last priced one as outages, as ingest would.
- The reason codes are a fixed list, and `cli.py`, `tasks.py`, `build.py` and `publish.py` never mention the module.

### Mutation check (by hand)

Rerun on the module after review round 2. Each rule in turn was replaced by `false`, then each part added in round 2 was reverted on its own; the tests were run each time and the file was restored with `git checkout`. Every change broke at least one test, and every failing scan test failed on its "not an alert" assertion: with the rule off, the fault came out as an alert.

| Change | Tests that failed |
|---|---|
| `outage` off | 6: derived, missing bucket, manifest, tail of the range, short final hour, missing under a manifest |
| `grade_c` off | 1 |
| `single_trade` off | 2: one bucket, volume 1 |
| `stale_side` off | 1 |
| `one_bucket_spike` off | 3: twice the price, 2% up, behind a decoy |
| `one_sided` off | 2: one side, flat side |
| `no_history` off | 2: short history, flat history |
| `outage` without the 12-recorded-buckets part | 1: missing under a manifest (derived outages still catch the other two) |
| `derive_outages` without its end | 1: the direct test of `derive_outages` (in the scan, the 12-bucket part covers it) |
| both of the two above | 3: tail of the range, short final hour, missing under a manifest |
| spike ranked by price, not leave one out | 1: behind a decoy |
| flat side measured on its own MAD | 1: flat side |
| history not split by regime | 1: regime change |

## The development run

Hours from 1 December 00:00 to 11 December 23:00 UTC (264 hours), reading prices from 22 November so the first hour has its 7-day history and the outage rule its trailing day: 9,414,523 price rows. The task named "the last 21 days" but gave these dates, which are 11 days; the dates were used. Outages were derived from the prices: 13 buckets in the window (1 December 10:00 to 10:25, 8 December 09:30 to 09:50, 9 December 12:00, 11 December 10:45).

The local snapshot holds idea rows only, all grade A or B, so `grade_c` could not fire here and most alerts carry grade `unknown`.

**Runtime:** 36 s (outage derivation 0.8 s, scan 35.5 s) on the laptop while it was shared with other jobs (load average 6 to 11); a second run took 28 s. Treat these as upper bounds. Most of it is the windowed medians and MADs over 1.49 million item-hours.

### Candidates

| | Item-hours |
|---|---:|
| Candidates | 33,797 |
| Alerts | 15,509 |
| Held back | 18,288 (54.1%) |

Held back by reason (a row can have several, so these sum to more than 18,288):

| Reason | Item-hours | By this reason alone |
|---|---:|---:|
| `outage` | 768 | 342 |
| `grade_c` | 0 | 0 |
| `single_trade` | 9,871 | 1,884 |
| `stale_side` | 7,613 | 937 |
| `one_bucket_spike` | 3,810 | 1,718 |
| `one_sided` | 6,649 | 1,789 |
| `no_history` | 4,905 | 1,822 |

Against the first run, round 2 moved 507 alerts to held back and added none. Across all held-back rows, `one_bucket_spike` hits rose by 550 (the leave-one-out ranking) and `one_sided` hits by 348 (flat sides on the mid's MAD); these counts include rows already held for another reason, so they are not a split of the 507. The rows match, field for field, the reviewer's own patched run. The 12-bucket outage part and the regime split changed nothing here: the data runs to 11 December 23:55 with no gap in the market's buckets, and every row in the window is in the `measurement-jagex` regime.

### Alerts per day

An alert is an item-hour, so a move that lasts a day gives up to 23 alerts. An episode starts at an alert whose item did not alert the same way in the hour before: after a held-back hour, a run's next alert starts a new episode. On 1 December 00:00 every alert starts one, as the scan shows nothing earlier.

| Day (UTC) | Alert item-hours | Episodes starting | Items |
|---|---:|---:|---:|
| 1 December | 1,259 | 353 | 209 |
| 2 December | 1,453 | 315 | 230 |
| 3 December | 1,267 | 307 | 230 |
| 4 December | 1,220 | 320 | 242 |
| 5 December | 1,641 | 374 | 264 |
| 6 December | 1,897 | 398 | 305 |
| 7 December | 1,551 | 331 | 251 |
| 8 December | 1,242 | 321 | 217 |
| 9 December | 1,187 | 359 | 232 |
| 10 December | 1,478 | 349 | 251 |
| 11 December | 1,314 | 356 | 236 |

In all, 3,783 episodes. Of the 15,509 alert item-hours, 10,456 were up and 5,053 down. Data grade: A 3,089, B 3,622, `unknown` 8,798 (no idea row that hour). Persistence: 2 hours 2,021; 3 hours 1,605; 4 hours 1,214; 5 hours 990; 6 or more 9,679. A re-priced item keeps moving against its 7-day median until the median catches up, so most alert hours belong to long runs. Absolute move against the median: 5th percentile 3.7%, quartiles 8.0%, 16.3% and 36.3%, 95th percentile 170%. 1,364 alert item-hours (8.8%) passed `one_sided` with a side whose own history is flat (MAD 0), measured on the mid's MAD.

### 20 alerts for review

**Superseded on 20 December.** The first list here (1 to 11 December, before the grade join) had 13 of its 20 alerts at grade `unknown`, which the published feed can never show, so it is replaced by the list below. What it showed still holds: thin items with a handful of trades a side pass every rule, and one of them was grade B, so the grade join does not remove every thin market.

The list below is what the published feed would have shown: alerts after the grade join (both checked hours graded A or B), grouped into episodes as `anomalies.json` groups them. Run on 20 December with `docs/research/probes/anomaly_review.py list`, read only, over the hours from 12 December 00:00 to 19 December 08:00 UTC, on the local sealed copy of `silver/prices_5m` (it stays out of git).

**What this run stands in for, and how it differs from the live feed:**

- **Grades.** The local copy of the mart holds only the rows of items that were trade ideas, so an item has a grade here only in hours it was an idea. The live feed reads every item's grade, so it will show more alerts than this run, and the alert-hour counts below will shift. The list can be re-run on the mart's full grades with the probe's `pull` step (one read-only pull, about 400 Class B).
- **Outages** come from the price grid itself (hours with fewer than 12 buckets for the whole market), not from the manifest.
- Everything else is the code the feed runs: `anomaly.scan`, `anomaly_feed.gate` and `anomaly_feed.group_episodes`.

**Totals.** 10,986 alert item-hours before the grade join; 3,315 shown (A 1,586, B 1,729; up 2,009, down 1,306); 7,671 left out with no grade A or B. 13,383 item-hours held back. They make 1,198 episodes, 99 to 196 starting a day. Episodes by alert hours: 1 hour 538, 2 hours 265, 3 hours 125, 4 hours 75, 5 hours 60, 6 or more 135. Absolute move against the median: 5th percentile 3.9%, quartiles 7.0%, 11.5% and 18.7%, 95th percentile 43.8%.

**The list.** The episodes in order of their first alert hour, taking 20 evenly spaced (index round(i x (n - 1) / 19) for i = 0 to 19), each shown at its first alert hour. "Moved hours" is how long the move had lasted by then (its persistence); "Alert hours" is how many hours the episode alerted. Volumes are instant-buy / instant-sell in the hour; side z is each side on its own history ("(flat)": its own history is flat, so it is measured on the mid's MAD); buckets are of 12 in the hour; minutes are from each side's last trade to the hour's end.

| Item | First alert hour (UTC) | Move | Mid z | Moved hours | Alert hours | Volume | Grade | Side z (buy, sell) | Buckets | Minutes |
|---|---|---|---:|---:|---:|---:|---|---|---|---|
| Yew longbow (u) (66) | 12 Dec 00:00 | up 20.8% | +3.9 | 18 | 1 | 70,107 / 28,083 | B | +5.4, +3.6 | 11, 10 | 0, 0 |
| Toktz-ket-xil (6524) | 12 Dec 06:00 | down 5.0% | -4.0 | 8 | 10 | 17 / 14 | B | -2.5, -3.9 | 10, 8 | 0, 0 |
| Limpwurt root (225) | 12 Dec 17:00 | up 4.0% | +3.4 | 38 | 1 | 62,942 / 25,852 | A | +2.7, +3.9 | 12, 12 | 0, 0 |
| Dragon arrowtips (11237) | 13 Dec 00:00 | down 3.5% | -3.3 | 7 | 1 | 23,192 / 81,609 | B | -2.6, -3.9 | 6, 12 | 0, 0 |
| Seers ring (6731) | 13 Dec 08:00 | up 7.7% | +4.0 | 3 | 2 | 11 / 12 | B | +3.8, +3.4 | 8, 9 | 5, 5 |
| Arcane prayer scroll (21079) | 13 Dec 16:00 | down 16.6% | -4.0 | 25 | 2 | 8 / 10 | A | -3.6, -4.6 | 4, 7 | 15, 10 |
| Burnt page (20718) | 13 Dec 23:00 | up 19.6% | +3.6 | 56 | 1 | 4,602 / 4,657 | A | +3.6, +3.5 | 11, 12 | 0, 0 |
| Butterfly jar (10012) | 14 Dec 09:00 | up 40.0% | +6.1 | 35 | 1 | 2,369 / 1,644 | B | +12.3, +3.1 | 8, 3 | 5, 5 |
| Seed dibber (5343) | 14 Dec 19:00 | down 8.5% | -6.1 | 4 | 1 | 122 / 32 | B | -6.5, -9.9 (flat) | 12, 8 | 0, 10 |
| Wine of Zamorak (245) | 15 Dec 04:00 | up 6.8% | +5.1 | 28 | 3 | 22,012 / 19,327 | A | +4.4, +4.4 | 12, 12 | 0, 0 |
| Sapphire dragon bolts (e) (21940) | 15 Dec 16:00 | down 5.3% | -3.7 | 2 | 3 | 3,630 / 686 | A | -2.5, -4.1 | 9, 3 | 10, 10 |
| Serpentine helm (uncharged) (12929) | 16 Dec 02:00 | up 3.4% | +4.5 | 2 | 3 | 42 / 30 | A | +4.4, +4.5 | 12, 9 | 0, 5 |
| Yew logs (1515) | 16 Dec 16:00 | up 4.2% | +3.3 | 2 | 1 | 103,909 / 118,069 | A | +3.1, +2.5 | 12, 12 | 0, 0 |
| Dragon cannonball (31916) | 17 Dec 01:00 | up 6.3% | +3.6 | 3 | 1 | 2,800 / 3,744 | B | +2.8, +3.8 | 2, 12 | 5, 0 |
| Black dragon leather (2509) | 17 Dec 13:00 | up 4.1% | +3.8 | 3 | 1 | 34 / 6,062 | A | +4.5, +2.7 | 4, 5 | 15, 5 |
| Diamond ascension bolts (e) (34696) | 17 Dec 22:00 | down 6.4% | -3.4 | 2 | 2 | 255,588 / 89,649 | B | -3.5, -3.2 | 12, 7 | 0, 0 |
| Amulet of power (1731) | 18 Dec 13:00 | down 4.1% | -4.9 | 2 | 1 | 3,100 / 354 | A | -2.8, -58.0 | 12, 12 | 0, 0 |
| Tormented synapse (29580) | 18 Dec 21:00 | down 6.4% | -6.5 | 5 | 5 | 42 / 47 | B | -6.2, -6.5 | 12, 12 | 0, 0 |
| Raw anglerfish (13439) | 19 Dec 03:00 | down 8.9% | -3.8 | 6 | 5 | 33,895 / 62,811 | B | -3.6, -4.1 | 7, 12 | 0, 0 |
| Boots of Brimstone (22951) | 19 Dec 07:00 | down 5.7% | -4.3 | 2 | 1 | 13 / 12 | B | -2.7, -5.8 | 7, 10 | 0, 0 |

What the list shows before anyone reviews it:

- **Moves that began during a hold-back.** Several episodes start with a long persistence (Burnt page: 56 hours; Limpwurt root: 38) and alert for one hour. Their earlier hours were held back or had no grade, so the feed shows the move late and briefly. The card's "Moving for" gives the full length, so the reader is not misled about when it began.
- **Thin items still pass.** Seers ring (11 and 12 a side), Arcane prayer scroll (8 and 10) and Boots of Brimstone (13 and 12) are grade A or B. The reviewer should judge whether a move on a dozen trades a side is worth showing.
- **A flat side measured on the mid's MAD** (Seed dibber) and a side z far beyond the mid's (Amulet of power, sell side -58.0) are the cases the evidence column exists for.

**Known limits for the reviewer.** Two come from the page's order, not the detector, and the detector is left as it is:

- **Coarse price ticks rank first.** The page sorts by the size of the robust z. On a very cheap item one coin is a large share of the price, and a history with almost no spread gives a tiny MAD, so a one-coin change scores a huge z. In the preview built from this period, the top card was Bronze bolts, a 3 GP item down one coin (28.4%) with both sides flat, at z -77. It is a real change in the price, but not the strongest move in the market.
- **The list stops at 100 episodes.** Moves still going are listed first. In the preview (every item given grade B, so more than live) 132 were going in the newest hour, so "Earlier in the last 24 hours" listed none of the other 431. The page now says when the list is cut and how many moves it leaves out. The real count is the first thing to look at once the feed runs on full grades.

## Review round 2

Three reviewers tried to get data faults through as alerts. Each finding was reproduced on the module before the fix; every fault that got through is now a permanent test.

| Finding | Outcome |
|---|---|
| A heavy bucket at +20% hides behind a 1-unit decoy at +25%: ranking by price drops the decoy and keeps the spike (alert at +20%) | Fixed. Buckets are ranked by how far leaving each out pulls its side's VWAP back against the move. Test: behind a decoy. |
| A side whose history is flat (MAD 0) ticks up 1 GP while the other side rises 40%: "any departure" counted it as moved (alert) | Fixed. A flat side is measured against the mid's MAD, which is above 0 whenever `no_history` does not fire. Test: flat side. |
| Buckets missing for the whole market at the end of the scanned range were never counted, as the derived grid stopped at the last priced bucket; a short final hour, and a bucket the manifest has not recorded yet, also passed (alert). Three reviewers found this. | Fixed. `outage` also fires when fewer than 12 of the hour's buckets have rows, as the mart grades such an hour C; `derive_outages` takes the scan's end. Tests: tail of the range, short final hour, missing under a manifest, and `derive_outages` to the end. |
| A change of measurement regime with a level step in the new source read as a move (alert at +20%) | Fixed. The history is split by `regime_id`, so it restarts at a change; the reason list is unchanged. Test: regime change. |
| Two buckets at twice the price, with ten times the normal volume, in each hour get through (alert at +66.7%) | Rejected. The spec's rule is the single most extreme bucket, and two separate buckets carrying most of an hour's volume at a new price is a plausible market move rather than a data fault. Each alert lists the buckets traded for the reviewer. Kept as a known limit below. |
| The probe's hour-key check sampled without a seed, so its count changed from run to run (37 in the note, 42 in a report) | Fixed. The filter runs before a seeded sample (`reservoir(200 rows) repeatable (1)`): 198 rows on two runs. |

## The feed (20 December)

Plan step 8's remaining work: the Data grade join, one entry per episode, a contract, the page, and wiring into the hourly path. Code: `src/ge_intel/anomaly_feed.py`; the detector (`anomaly.py`) is unchanged. Contract: `contracts/v1/anomalies.schema.json` 1.0.0 (`docs/data_contract.md`). Page: `/ge/anomalies/`. Tests: `tests/test_anomaly_feed.py`, plus two in `tests/test_e2e.py`.

- **Window.** Each hour the feed scans the 24 hours before the newest closed hour's end. It reads 193 hours of prices for them: the 24 hours, the hour before the first (its candidates need it), and 168 hours of history before that.
- **Outages** come from the bucket manifest `publish` already reads, as ingest recorded them; the 12-recorded-buckets part of the `outage` rule still catches a bucket not fetched yet.
- **The grade join.** The mart row with `price_window_start` T grades hour T (its `snapshot_at` is T + 1h). Today's partition comes from the table `publish` already reads; the hours before midnight UTC are read from the mart. An alert enters the feed only when both its checked hours are graded A or B. The scan's `grade_c` rule holds back a C. An hour with no grade is not "A or B", so it is left out of the feed and counted as `grade_unknown_hours`, not added as an eighth reason: the reason list stays fixed.
- **Episodes.** A run of feed alerts for one item, the same way, in consecutive hours. Only alert rows are read, so a held-back or gated hour can only end an episode, never extend it, supply a figure or mark it ongoing. An episode carries its first and latest alert hours, how many alert hours, whether it is ongoing (its latest alert is the newest hour), and its latest alert's figures. `moving_since` is the latest alert's hour less its run length (`persistence_hours`), so an episode that began before the window says so. At most 100 are listed (ongoing first, then the newest, then the largest robust z); the counts cover all.
- **Fail soft.** `publish` calls `feed` before it deploys, and `feed` never raises. Against R2 the reads and the scan run in a spawned child process stopped after 90 seconds, or at the run's budget if sooner (the deploy still follows it), and skipped when under 15 seconds are left. Any fault, a timeout, a document the schema rejects, or the kill switch (`GE_ANOMALY_FEED=off`) publishes the feed as unavailable with its reason, and the hour goes live as before. The run log's `publish` row records `anomaly_feed` and `anomaly_feed_seconds`.
- **Licence.** The document carries the attribution and the CC BY-NC-SA 3.0 notice (ADR-0013), and the schema requires both.

### Reads, time and memory

The build reads only 24 hours of prices, so the feed cannot be "none extra" (plan section 4, corrected). Counted on a local S3 server over production's file layout (`docs/research/probes/anomaly_r2_cost.py`; the server is #48's): one file per hourly commit, partitioned by day, compacted weekly on Monday.

| Hour ending (UTC) | Price files in the table | Mart files | Prices: Class B | Grades: Class B | Whole feed in its child: Class A, Class B | Seconds |
|---|---:|---:|---:|---:|---|---:|
| 14 December 00:00 (Sunday's last hour) | 190 | 54 | 352 | 100 | 4, 452 | 9.7 |
| 14 December 03:00 (after Monday's compaction) | 14 | 5 | 36 | 22 | 4, 58 | 9.5 |
| 17 December 14:00 (Thursday) | 102 | 40 | 196 | 49 | 4, 245 | 11.6 |

At most 336,288 Class B a month (3.4% of the free tier) and 2,976 Class A (0.3%), at one publishing run an hour; about 1.9% of Class B on average over a week. The child's peak memory was 1.7 GB, on a laptop. The mart copy holds idea rows only, so its files are smaller than production's but as many; reads are counted per file, so the counts hold.

Rejected: carrying the 7-day history between runs. An Actions cache would put licensed price data where fork pull requests' workflows can read it. A state object in R2 would go stale when the gap-fill heals a bucket. Either way a re-run would no longer give the same feed.

### Tests

32 tests in `tests/test_anomaly_feed.py`, synthetic prices only, plus two end-to-end:

- **The grade join:** a clean move on grade B data is one episode; no grade, or no grade for the hour before, keeps it out and counts it; a C for the hour after does not hold the hour back, and a C for the hour itself does (the key is the window's start); of two rows for an hour, the worse counts.
- **Precision at the feed:** for each of the seven reasons, its fault injected into a clean move produces a valid document with no episode, the reason counted, and a test checks every reason has its case.
- **Episodes:** a six-hour move is one episode with its latest figures; an outage in the newest hour of a three-hour move leaves the hour before as the episode, not ongoing; an outage mid-move splits it in two; a gap or a change of direction starts a new one; the order and the cap.
- **Contract:** the document validates and carries the licence; each unavailable reason validates; the schema refuses grade C or `unknown`, a persistence of 1, a missing list or licence, and an unavailable document with episodes.
- **Fail soft:** a fault, a timeout, no time left and the kill switch each publish the feed as unavailable; a document the schema rejects is never published; `run_limited` stops a slow child; the child-process path reads and scans a lake and returns the same answer as in-process; the read covers exactly 193 hours. End to end, a fault in the feed leaves the hour built, `snapshot.json` valid, and `anomalies.json` unavailable. `tests/test_anomaly.py`'s import test now checks that the scan reaches the hourly path only through `anomaly_feed.feed`.

### Mutation check at the feed (by hand)

Each rule in `anomaly.RULES` in turn replaced by `false`, `tests/test_anomaly_feed.py` run, the module restored with `git checkout`:

| Rule off | Feed tests that failed |
|---|---|
| `outage` | 3: its fault, the newest-hour fault, the split |
| `grade_c` | 2: its fault, the grade key |
| `single_trade` | 1: its fault |
| `stale_side` | 1: its fault |
| `one_bucket_spike` | 1: its fault |
| `one_sided` | 1: its fault |
| `no_history` | 1: its fault |

With `grade_c` off, the C still never reaches the feed: the feed's own gate takes the worse grade and leaves it out. The test fails on the missing reason count instead.

### The page

`/ge/anomalies/`, linked from the screener. "Moving now" and "Earlier in the last 24 hours" list one card per episode; "Held back as possible data faults" gives the counts by reason, each linked to its definition. Every figure's label links to its definition and every time is UTC (AT2), the stale banner comes from `status.json` (AT3), and the page says so when the feed is unavailable or missing, without touching the rest of the site.

Checked on 20 December against the Design Foundations pre-ship checklist, in Chromium at 320 px, with a feed built locally from the sealed prices (stand-in grades, never committed):

- **Width and text size:** at 100%, 150% and 200% text, nothing is wider than the page and no card's content passes its edge, with every evidence list open; at 200% each card's facts stack under their labels, as on the screener.
- **Keyboard:** every link and each "Evidence" disclosure is reached with Tab and opened with Enter, with a 3 px focus ring.
- **Not colour alone:** direction is a word ("Up", "Down") with a decorative arrow hidden from screen readers; the grade is a letter with a solid or dashed border.
- **Targets:** the disclosure is 44 px tall; the inline definition links follow the screener's pattern.
- **Contrast:** the page uses only the existing role tokens.
- **Unavailable and missing:** both states were checked, an unavailable document and a 404.

## Not done yet

- **The 20-alert human review** that AT6 asks for (see "20 alerts for review"). The list there comes from grades of trade-idea rows only; it can be regenerated on the mart's full grades before the review.
- **Spikes carried by two or more buckets.** The spike rule leaves out one bucket a side, as the spec sets it. A move carried by two heavy buckets an hour still alerts (review round 2). A volume-weighted median price per side would catch it, at the cost of changing what the move measures.
- **The first hours after a regime change** are silent: with no history in the new regime there is nothing to move against, so they are neither alerts nor held back, and for 72 hours after that a move is held back as `no_history`.
