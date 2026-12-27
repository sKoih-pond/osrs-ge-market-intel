# AT6: anomaly scan v1, first offline run

**AT6:** the anomaly feed never presents a data-quality problem as a market anomaly, and every alert lists its evidence: size of move, persistence, volume, and data grade. Checked by an automated test on injected bad data and a manual review of 20 live alerts. Plan step 8 (`docs/plans/v1.md`) sets the rule: moves of at least 3 robust z against the 7-day median that persist two hours on grade A or B data, with data faults held back with their reason.

Run on 19 December 2026, read only, on the local development copy of `silver/prices_5m` (CC BY-NC-SA 3.0, ADR-0013; it stays out of git). Code: `src/ge_intel/anomaly.py` (`anomaly-v1`); the published feed (20 December): `src/ge_intel/anomaly_feed.py`. Tests: `tests/test_anomaly.py`, `tests/test_anomaly_feed.py`. Probe: `docs/research/probes/anomaly_scan.py`. The per-row output (`alerts.parquet`, `held_back.parquet`) stays on the laptop. This note holds totals and 20 alerts for review, with no prices.

> **The first live runs, on "Not verified" in review round 3 (2026-12-27):** on the runner the feed took 17 to 53 seconds (median 29), timed around the whole `feed` call, against 10 to 12 on the laptop, timed around the child's spawn and run alone. The slowest, Monday 21 December's 00:06 run, used 59% of the 90-second limit. The run log does not record the runner's memory. The heaviest run used 2,754 Class B, 55% of the 5,000 cap: Sunday 20 December's 23:06, not a daily-compaction run. Both compaction runs in that time put off tasks (below), so the cost of one that carries every task was not measured. These figures cover the runs from 20 December 07:06 to 22 December 14:26 UTC; `docs/runbook.md` ("Unusual price moves (AT6)") is where they are updated. `score_paper` was put off at two of the four midnights from 21 to 24 December. The 00:06 runs of 21 and 22 December spent the run's budget by the end of the daily compaction; their `tasks_deferred` lines name `maintain`, `score_paper` and `shadow_casual_v2` (on 22 December `maintain` was already done for its week). The 00:06 runs of 23 and 24 December put off nothing, nor did 20 December's, before the feed. Earlier midnights, from the run log read on 26 December: the 00:06 runs of 16 and 17 December did the same, and their records name `maintain` (already done for its week) and `score_paper` as put off; those of 15, 18 and 19 December put off nothing. Since then, 25 December's 00:06 run put off nothing, 26 December's put off the same three as 21 and 22 December, and 27 December's put off nothing (from its GitHub Actions log). So the midnight deferrals are older than the feed, and two of the six midnights before it (15 to 20 December) against three of the seven since (21 to 27 December) are too few to say whether it made them more frequent.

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

**Superseded on 20 December.** The first list here (1 to 11 December, before the grade join) had 13 of its 20 alerts at grade `unknown`, which the published feed can never show, so it is replaced by the list below. What it showed still holds: thin items with a handful of trades a side pass every rule.

The list below is what the published feed would have shown: alerts after the grade join, grouped into episodes as `anomalies.json` groups them. Run on 20 December with `docs/research/probes/anomaly_review.py`, read only, over the hours from 12 December 00:00 to 19 December 08:00 UTC.

- **Prices** come from the local sealed copy of `silver/prices_5m` (it stays out of git).
- **Every item's Data grade, and the manifest,** come from one read-only pull from R2 at 02:37 UTC on 20 December: 748,826 mart rows and 4,644 buckets in 12 seconds (`pull`; estimated at about 400 Class B, not counted). The pulled rows stay on the laptop.
- **Everything else** is the code the feed runs: `anomaly.scan`, `anomaly_feed.gate` and `anomaly_feed.group_episodes`.

**Totals.**

- **Alerts.** 5,881 alert item-hours: grade A 3,120 and B 2,761; up 3,476 and down 2,405. With every item graded, the scan's own `grade_c` reason holds back the grade C hours, so the gate after it left out none.
- **Held back.** 18,488 item-hours. `grade_c` is the largest reason: 16,179 hours in all, 5,105 of them for no other reason.
- **Episodes.** 1,511, with 119 to 229 starting a day. By alert hours: 1 hour 597, 2 hours 294, 3 hours 155, 4 hours 92, 5 hours 78, 6 or more 295.
- **Size of move** against the median: 5th percentile 2.8%; quartiles 5.4%, 8.9% and 15.8%; 95th percentile 33.9%.
- **One hour's feed.** Over each 24-hour window ending on an hour (153 windows): 172 to 283 episodes (median 215), of which 0 to 76 are still going (median 34).

The Grade column and the A and B split above give the alert hour's own grade. The list was made before review round 3, which made a shown alert carry the worse of its two checked hours' grades, so some rows may now read B where they read A. Which alerts are shown, and the episodes, are unchanged.

**The list.** The episodes are in order of their first alert hour. I took 20 evenly spaced (index round(i x (n - 1) / 19) for i = 0 to 19) and show each at its first alert hour.

- **Moved hours:** how long the move had lasted by then (its persistence).
- **Alert hours:** how many hours the episode alerted.
- **Volume:** instant-buy / instant-sell in the hour.
- **Side z:** each side on its own history.
- **Buckets:** buckets traded, of 12 in the hour.
- **Minutes:** from each side's last trade to the hour's end.

| Item | First alert hour (UTC) | Move | Mid z | Moved hours | Alert hours | Volume | Grade | Side z (buy, sell) | Buckets | Minutes |
|---|---|---|---:|---:|---:|---:|---|---|---|---|
| Yew longbow (u) (66) | 12 Dec 00:00 | up 20.8% | +3.9 | 18 | 1 | 70,107 / 28,083 | B | +5.4, +3.6 | 11, 10 | 0, 0 |
| Air orb (573) | 12 Dec 06:00 | up 2.8% | +6.7 | 2 | 42 | 32,528 / 1,701 | A | +16.2, +2.8 | 9, 11 | 5, 5 |
| Toktz-xil-ak (6523) | 12 Dec 17:00 | down 4.3% | -5.0 | 15 | 2 | 15 / 5 | A | -3.5, -5.5 | 11, 4 | 0, 15 |
| Uncharged toxic trident (12900) | 13 Dec 02:00 | up 5.7% | +6.5 | 2 | 3 | 11 / 13 | A | +5.8, +6.0 | 8, 7 | 0, 0 |
| Tumeken's shadow (uncharged) (27277) | 13 Dec 11:00 | up 4.7% | +3.1 | 2 | 5 | 10 / 3 | B | +3.1, +3.0 | 8, 3 | 0, 20 |
| Soaked page (25578) | 13 Dec 20:00 | down 9.3% | -3.7 | 2 | 2 | 11,480 / 2,377 | B | -3.2, -4.4 | 9, 8 | 5, 0 |
| Lumberyard teleport (12642) | 14 Dec 03:00 | up 29.2% | +4.2 | 3 | 3 | 248 / 467 | B | +3.1, +6.2 | 12, 12 | 0, 0 |
| Camelot teleport (tablet) (8010) | 14 Dec 13:00 | up 6.0% | +4.8 | 6 | 1 | 2,693 / 470 | A | +21.8, +1.7 | 12, 5 | 0, 10 |
| Brine sabre (11037) | 14 Dec 21:00 | up 28.5% | +3.5 | 7 | 3 | 10 / 8 | B | +3.3, +3.2 | 6, 4 | 0, 0 |
| Extended stamina potion(3) (31641) | 15 Dec 08:00 | up 16.7% | +9.9 | 5 | 1 | 5 / 8 | B | +18.0, +7.6 | 2, 5 | 0, 15 |
| Ensouled bloodveld head (13496) | 15 Dec 18:00 | down 18.2% | -5.6 | 4 | 1 | 475 / 206 | B | -4.4, -7.1 | 3, 11 | 0, 0 |
| Superior dragon bones (22124) | 16 Dec 05:00 | up 2.6% | +4.5 | 5 | 6 | 15,567 / 4,004 | A | +5.0, +3.7 | 7, 12 | 5, 0 |
| Monkey nuts (4012) | 16 Dec 17:00 | down 15.7% | -4.3 | 2 | 1 | 6,096 / 2 | B | -1406.9, -2.3 | 9, 2 | 0, 5 |
| Monkey nuts (4012) | 17 Dec 03:00 | down 14.9% | -4.0 | 12 | 1 | 599 / 599 | B | -1272.7, -2.2 | 9, 3 | 10, 0 |
| Magic shortbow scroll (12786) | 17 Dec 13:00 | up 16.7% | +11.4 | 34 | 21 | 47 / 10 | B | +11.2, +9.6 | 12, 6 | 0, 0 |
| Spiked manacles (23389) | 17 Dec 22:00 | up 9.5% | +3.3 | 2 | 1 | 26 / 17 | B | +3.5, +3.1 | 6, 10 | 5, 0 |
| Kodai wand (21006) | 18 Dec 11:00 | up 5.1% | +5.1 | 19 | 1 | 3 / 3 | A | +5.2, +4.5 | 3, 2 | 0, 10 |
| Lantadyme (2481) | 18 Dec 21:00 | down 7.2% | -4.5 | 2 | 4 | 10,526 / 6,499 | A | -3.8, -3.0 | 9, 11 | 5, 0 |
| Limpwurt root (225) | 19 Dec 03:00 | down 5.8% | -5.1 | 2 | 5 | 31,030 / 35,375 | B | -3.2, -4.3 | 12, 12 | 0, 0 |
| Ascension crossbows (34681) | 19 Dec 07:00 | up 12.6% | +3.2 | 5 | 1 | 9 / 10 | B | +3.3, +3.0 | 7, 8 | 5, 0 |

What the list shows before anyone reviews it:

- **Thin markets still pass.** Several grade A or B items traded a handful of times a side: Kodai wand (3 and 3, grade A), Extended stamina potion(3) (5 and 8), Tumeken's shadow (10 and 3), Brine sabre (10 and 8), Ascension crossbows (9 and 10), Uncharged toxic trident (11 and 13), Toktz-xil-ak (15 and 5). The Data grade counts two-sided hours, not volume, so it does not remove thin markets. The reviewer should judge whether a move on a dozen trades is worth showing.
- **A side z far beyond the mid's.** Monkey nuts appears twice, with the buy side at z -1,407 and -1,273 against a sell side near -2. In the first hour the sell side traded twice. Its buy history is almost flat, so a small fall scores a huge z. It passes `one_sided` because both sides fell. It is the clearest case on the list for a person to decide.
- **Moves that began during a hold-back.** Some episodes start with a long persistence and alert for one hour: Kodai wand had moved for 19 hours, Yew longbow (u) for 18. Their earlier hours were held back, so the feed shows the move late and briefly. The card's "Moving for" gives the full length.
- **Long re-pricings.** Air orb alerted for 42 hours on a 2.8% move, and Magic shortbow scroll for 21. A re-priced item keeps moving against its 7-day median until the median catches up.

**Known limits for the reviewer.** The first and last come from the page's order, the middle one from the detector's measure; the detector is left as it is:

- **Coarse price ticks rank first.** The page sorts by the size of the robust z. On a very cheap item one coin is a large share of the price, and a history with almost no spread gives a tiny MAD, so a one-coin change scores a huge z. In a preview built from this period, the top card was Bronze bolts, a very cheap item down by the smallest price step with both sides flat, at z -77. It is a real change in the price, but not the strongest move in the market. Monkey nuts above is the same effect on one side.
- **"Moving for" counts held-back hours.** Persistence is the detector's run of moved hours, held back or not, so a card's "Moving for" can span an outage hour. When an outage splits a move, both of its cards give the same start (review round 3).
- **Every hour's list is cut at 100.** Every one of the 153 windows held more than 100 episodes. Moves still going never filled the cap (at most 76), so "Moving now" is always complete. "Earlier in the last 24 hours" lists the newest of the rest and leaves out the older ones, about 115 in a median hour. The page says when the list is cut and how many moves it leaves out, and the counts cover all of them.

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
- **The grade join.** The mart row with `price_window_start` T grades hour T (its `snapshot_at` is T + 1h). Today's partition comes from the table `publish` already reads; the hours before midnight UTC are read from the mart. An alert enters the feed only when both its checked hours are graded A or B, and carries the worse of the two. The scan's `grade_c` rule holds back a C. An hour with no grade is not "A or B", so it is left out of the feed and counted as `grade_unknown_hours`, not added as an eighth reason: the reason list stays fixed.
- **Episodes.** A run of feed alerts for one item, the same way, in consecutive hours. Only alert rows are read, so a held-back or gated hour can only end an episode, never extend it, supply a figure or mark it ongoing. An episode carries its first and latest alert hours, how many alert hours, whether it is ongoing (its latest alert is the newest hour), and its latest alert's figures. `moving_since` is the latest alert's hour less its run length (`persistence_hours`), so an episode that began before the window says so. At most 100 are listed (ongoing first, then the newest, then the largest robust z); the counts cover all.
- **Fail soft.** `publish` calls `feed` before it deploys, and `feed` never raises. Against R2 the reads and the scan run in a spawned child process stopped after 90 seconds, or at the run's budget if sooner (the deploy still follows it), and skipped when under 15 seconds are left. Any fault, duplicate price rows (review round 3), a timeout, a document the schema rejects, or the kill switch (`GE_ANOMALY_FEED=off`) publishes the feed as unavailable with its reason, and the hour goes live as before. The run log's `publish` row records `anomaly_feed` and `anomaly_feed_seconds`.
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

36 tests in `tests/test_anomaly_feed.py`, synthetic prices only, plus two end-to-end:

- **The grade join:** a clean move on grade B data is one episode; no grade, or no grade for the hour before, keeps it out and counts it; a C for the hour after does not hold the hour back, and a C for the hour itself does (the key is the window's start); of two rows for an hour, the worse counts; the card shows the worse of the two checked hours' grades.
- **Precision at the feed:** for each of the seven reasons, its fault injected into a clean move produces a valid document with no episode, the reason counted, and a test checks every reason has its case.
- **Episodes:** a six-hour move is one episode with its latest figures; an outage in the newest hour of a three-hour move leaves the hour before as the episode, not ongoing; an outage mid-move splits it in two; a gap or a change of direction starts a new one; the order and the cap.
- **Contract:** the document validates and carries the licence; each unavailable reason validates; the schema refuses grade C or `unknown`, a persistence of 1, a missing list or licence, and an unavailable document with episodes.
- **Fail soft:** a fault, a timeout, no time left and the kill switch each publish the feed as unavailable; a document the schema rejects is never published; `run_limited` stops a slow child; the child-process path reads and scans a lake and returns the same answer as in-process; the read covers exactly 193 hours; the child gets only the window's outages, and today's rows by file; duplicate price rows turn the feed off. End to end, a fault in the feed leaves the hour built, `snapshot.json` valid, and `anomalies.json` unavailable. `tests/test_anomaly.py`'s import test now checks that the scan reaches the hourly path only through `anomaly_feed.feed`.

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

## Review round 3 (20 December, the feed)

An independent reviewer was given the diff, not these notes. It tried three things: to make `publish` raise, hang or overrun its budget through the feed; to get a data fault or an ungraded hour into the published episodes; and to break the contract or the page. Each finding was reproduced before it was fixed.

| Finding | Outcome |
|---|---|
| **Duplicate price rows let faults through.** A bucket stored twice in `silver/prices_5m` counts as two trades in two buckets, because the scan counts rows. So a single-trade side passed `single_trade`, and a doubled spike bucket survived the one-bucket trim: published at +64.5% with "13 of 12 buckets". Ingest's replace-where and the daily `check_duplicates` make this unlikely, but that check runs after `publish`. | Fixed in the feed, and the detector is unchanged. `check_unique` turns the whole feed off (`failed`, with the count logged) when any item and bucket has two rows. Test: duplicate price rows. The reviewer's two reproductions now stop there. |
| **The time limit did not cover starting the child.** With spawn, `start()` blocks until the child has read its arguments, and the feed passed today's mart rows and the whole manifest as arguments. Measured with production-sized inputs, `feed` returned 1.3 seconds after the run's deadline. A child that stalled while starting could block for longer; this was simulated only, with no trigger found. | Fixed. Today's rows reach the child through a temporary parquet file, and the manifest is cut to its outage rows in the window, so the arguments are small. The limit is timed from before `start()`. With the same inputs `feed` now returns 0.04 to 0.07 seconds after the deadline. Tests: the child path through the file, and the window's outages. |
| **The card showed only the alert hour's grade.** With the hour before graded B and the alert hour A, the card read "Data A", though the gate relied on both hours. | Fixed. A shown alert carries the worse of its two grades, and its evidence names the hour before's grade when the two differ. Test: the worse of the two checked grades. |
| **A real move of a few coins on a very dear item read "Up 0.0%"** (a synthetic case). | Fixed on the page: a move under 0.05% reads "under 0.1%". The robust z still shows its size. |
| **Wrong words.** The schema said the list holds "the strongest", and the page printed item-hour counts as "hours". | Fixed. The schema now says those still moving come first, then the newest. The page says "item-hours". |
| **"Moving for" counts held-back hours.** The detector's persistence counts every moved hour, held back or not, an outage hour included. When an outage splits a move into two episodes, both cards give the same start. | Kept, with the reason. Persistence is the detector's measure (`anomaly.py`), and the definition on the page says it is the run of moved hours. Changing it would change which hours alert. Recorded under known limits. |

What held up, in brief:

- **Nothing escaped `feed()`.** The reviewer tried a fault inside the child, an answer that cannot be pickled, a child that exits without answering, a 200,000-entry answer, and a child that hangs after answering. `run_limited` behaved the same under Python 3.12, the runner's version.
- **The grade join** stayed keyed on `price_window_start`, and the worse of two rows won. Across midnight on a real Delta table, the first hour's grade came from the day before's partition.
- **The page** has no HTML sinks; an item name carrying markup renders as text. Every unavailable reason and a 404 render their messages.
- **Not verified:**
  - the runner's real time and memory;
  - whether a daily-compaction run plus the feed nears the guard's per-run cap of 5,000 Class B (today's typical run is about 1,171, the feed adds at most 452, and #48 at most 763);
  - whether `score_paper` is deferred more often once the feed uses part of the budget.

  The first live runs answer these: `anomaly_feed_seconds` and the guard's `previous_window`.

## Not done yet

- **The 20-alert human review** that AT6 asks for (see "20 alerts for review"). The list there is taken after the grade join, on every item's grade.
- **Spikes carried by two or more buckets.** The spike rule leaves out one bucket a side, as the spec sets it. A move carried by two heavy buckets an hour still alerts (review round 2). A volume-weighted median price per side would catch it, at the cost of changing what the move measures.
- **The first hours after a regime change** are silent: with no history in the new regime there is nothing to move against, so they are neither alerts nor held back, and for 72 hours after that a move is held back as `no_history`.
