# AT6: anomaly scan v1, first offline run

**AT6:** the anomaly feed never presents a data-quality problem as a market anomaly, and every alert lists its evidence: size of move, persistence, volume, and data grade. Checked by an automated test on injected bad data and a manual review of 20 live alerts. Plan step 8 (`docs/plans/v1.md`) sets the rule: moves of at least 3 robust z against the 7-day median that persist two hours on grade A or B data, with data faults held back with their reason.

Run on 19 December 2026, read only, on the local development copy of `silver/prices_5m` (CC BY-NC-SA 3.0, ADR-0013; it stays out of git). Code: `src/ge_intel/anomaly.py` (`anomaly-v1`). Tests: `tests/test_anomaly.py`. Probe: `docs/research/probes/anomaly_scan.py`. The per-row output (`alerts.parquet`, `held_back.parquet`) stays on the laptop. This note holds totals and 20 alerts for review, with no prices.

## The rules

An hour is labelled by its start: hour `T` covers the twelve 5-minute buckets in [T, T + 1h). The mart's Data grade for hour `T` is the row with `price_window_start = T` (its `snapshot_at` is the hour's end). The probe checked that key on 37 sampled idea rows: the mart's instant-buy VWAP equals the scan's high-side VWAP to 2e-16.

Per item-hour, the scan takes each side's VWAP, volume, number of buckets traded and minutes from the end of its last traded bucket to the hour's end. A side traded in a bucket when its price is set and its volume is above zero.

- **Move.** The mid is the mean of the two sides' VWAPs, so one side alone is not enough. Its robust z is (mid - median) / (1.4826 x MAD) over the item's hourly mids in the previous 168 hours, not counting the current hour. An hour has moved at |z| of 3 or more. On a flat history (MAD 0) any departure counts as a move, so that `no_history` can hold it back instead of letting it disappear.
- **Candidate.** It moved the same way in this hour and the hour before. Persistence is the run length: hours in a row moved the same way.
- **Held back.** Each rule is checked on both of the candidate's last two hours, and any hit holds it back with its reason code. A row can carry several codes.

| Code | Holds back when, in either hour |
|---|---|
| `outage` | the hour has an outage bucket: from the ingest manifest when given, otherwise derived from the prices by the ingest rule (item count below 0.6 x the median of the `ok` buckets in the previous 24 hours, `ingest.classify`). A bucket with no rows counts zero items, as ingest records it. |
| `grade_c` | the mart's Data grade is C (when grades are given; of two rows for one item-hour, the worse) |
| `single_trade` | a side traded in only one bucket, or a side's volume is 1 |
| `stale_side` | a side's last trade ended more than 30 minutes before the hour's end |
| `one_bucket_spike` | without each side's single most extreme bucket (the one furthest the move's way from that side's own 7-day median; ties: the heavier, then the earlier), the mid no longer moves 3 robust z the same way. A one-bucket side keeps its bucket; that is `single_trade`'s case. |
| `one_sided` | either side, on its own 7-day history, moved less than 1.5 robust z the same way. A side with a flat history counts as moved if it moved at all. |
| `no_history` | fewer than 72 hourly mids in the 7 days, or MAD 0 |

An alert carries `item_id`, `hour`, `direction`, `move_percent` (mid against the 7-day median), `z`, `persistence_hours`, `high_volume` and `low_volume` (the hour), `data_grade` (`unknown` when not supplied) and `evidence`, a list of short strings: the move and its z, each side's own z, the run length, both volumes, buckets traded and minutes since each side's last trade, the history length and the Data grade. A held-back row is the same plus `reasons`.

## Tests on injected bad data

20 tests, all on synthetic prices: six items over eight days, both sides traded in every bucket with about 1% noise. Before the module existed the file failed to collect (`ModuleNotFoundError: No module named 'ge_intel.anomaly'`). The first version passed its 19 tests. A later review found that ranking both sides against the mid's median let a heavy bucket only 2% up (less than the spread) stay in the instant-sell VWAP; a new test showed it come out as an alert, and ranking each side against its own median fixed it (20 passed).

- **Recall.** A clean two-hour move of +20% on both sides at normal volume is an alert (up, persistence 2, z of 3 or more, about +20%), and its first hour alone is not. A -20% move is a down alert. A three-hour move reports persistence 3. The alert's evidence names the move, z, "2 hours", both volumes and "Data grade B" from a supplied grade; without grades it says `unknown`.
- **Persistence.** A one-hour move is neither an alert nor held back.
- **Precision.** Each fault is injected into the clean move and must be held back with that reason alone and never appear as an alert: an outage derived from the prices (most items missing in one bucket), a bucket missing outright, an outage from the manifest, grade C, a side traded in one bucket, a side with volume 1, a side whose trades stop 35 minutes before the hour's end, a heavy bucket at twice the price, or 2% up, in each hour, a move on one side only, an item with 48 hours of history, and a flat history (MAD 0; no z reported).
- The reason codes are a fixed list, and `cli.py`, `tasks.py`, `build.py` and `publish.py` never mention the module.

### Mutation check (by hand)

On the final module, each rule in turn was replaced by `false`, the tests were run, each of that rule's fixtures was scanned, and the file was restored with `git checkout`. Every rule broke at least one test, and with the rule off every one of its fixtures came out as an alert, so each test needs its rule.

| Rule off | Tests that failed | Fixture with the rule off |
|---|---|---|
| `outage` | 3: derived, missing bucket, manifest | alert (all three) |
| `grade_c` | 1 | alert |
| `single_trade` | 2: one bucket, volume 1 | alert |
| `stale_side` | 1 | alert |
| `one_bucket_spike` | 2: twice the price, 2% up | alert (both) |
| `one_sided` | 1 | alert |
| `no_history` | 2: short history, flat history | alert (both) |

## The development run

Hours from 1 December 00:00 to 11 December 23:00 UTC (264 hours), reading prices from 22 November so the first hour has its 7-day history and the outage rule its trailing day: 9,414,523 price rows. The task named "the last 21 days" but gave these dates, which are 11 days; the dates were used. Outages were derived from the prices: 13 buckets in the window (1 December 10:00 to 10:25, 8 December 09:30 to 09:50, 9 December 12:00, 11 December 10:45).

The local snapshot holds idea rows only, all grade A or B, so `grade_c` could not fire here and most alerts carry grade `unknown`.

**Runtime:** 39 s (outage derivation 1.0 s, scan 38.0 s) on the laptop while it was shared with other jobs (load average 11 to 20), so treat it as an upper bound. Most of it is the windowed medians and MADs over 1.49 million item-hours.

### Candidates

| | Item-hours |
|---|---:|
| Candidates | 33,797 |
| Alerts | 16,016 |
| Held back | 17,781 (52.6%) |

Held back by reason (a row can have several, so these sum to more than 17,781):

| Reason | Item-hours | By this reason alone |
|---|---:|---:|
| `outage` | 768 | 351 |
| `grade_c` | 0 | 0 |
| `single_trade` | 9,871 | 1,924 |
| `stale_side` | 7,613 | 961 |
| `one_bucket_spike` | 3,260 | 1,383 |
| `one_sided` | 6,301 | 1,760 |
| `no_history` | 4,905 | 1,826 |

### Alerts per day

An alert is an item-hour, so a move that lasts a day gives up to 23 alerts. An episode starts at an alert whose item did not alert the same way in the hour before: after a held-back hour, a run's next alert starts a new episode. On 1 December 00:00 every alert starts one, as the scan shows nothing earlier.

| Day (UTC) | Alert item-hours | Episodes starting | Items |
|---|---:|---:|---:|
| 1 December | 1,289 | 363 | 214 |
| 2 December | 1,504 | 325 | 234 |
| 3 December | 1,317 | 327 | 242 |
| 4 December | 1,267 | 335 | 255 |
| 5 December | 1,707 | 385 | 272 |
| 6 December | 1,954 | 409 | 314 |
| 7 December | 1,604 | 335 | 260 |
| 8 December | 1,283 | 331 | 224 |
| 9 December | 1,226 | 368 | 238 |
| 10 December | 1,514 | 354 | 258 |
| 11 December | 1,351 | 371 | 242 |

In all, 3,903 episodes. Of the 16,016 alert item-hours, 10,804 were up and 5,212 down. Data grade: A 3,196, B 3,737, `unknown` 9,083 (no idea row that hour). Persistence: 2 hours 2,207; 3 hours 1,690; 4 hours 1,269; 5 hours 1,024; 6 or more 9,826. A re-priced item keeps moving against its 7-day median until the median catches up, so most alert hours belong to long runs. Absolute move against the median: 5th percentile 3.6%, quartiles 7.9%, 16.1% and 36.2%, 95th percentile 169%. 1,500 alert item-hours (9.4%) passed `one_sided` on a side whose own history is flat (MAD 0), where any move that way counts.

### 20 alerts for review

The first hour of every episode, in time order, taking 20 evenly spaced (index round(i x (n - 1) / 19) for i = 0 to 19). Names from the snapshot. Volumes are instant-buy / instant-sell in the hour; side z is each side on its own history ("flat" for MAD 0); buckets are of 12 in the hour; minutes are from each side's last trade to the hour's end.

| Item | Hour (UTC) | Move | Mid z | Hours | Volume | Grade | Side z (buy, sell) | Buckets | Minutes |
|---|---|---|---:|---:|---:|---|---|---|---|
| Maple longbow (u) (62) | 1 Dec 00:00 | up 35.0% | +9.3 | 43 | 93,269 / 40,538 | unknown | +11.9, +9.0 | 10, 10 | 0, 5 |
| Trailblazer reloaded blowpipe ornament kit (28690) | 1 Dec 12:00 | down 18.0% | -4.5 | 19 | 2 / 3 | B | -5.1, -3.6 | 2, 2 | 0, 0 |
| Chocolate cake (1897) | 2 Dec 03:00 | down 13.0% | -19.7 | 17 | 15 / 226 | B | -251.5, flat | 8, 6 | 0, 5 |
| Raw swordfish (371) | 2 Dec 19:00 | up 3.7% | +3.3 | 2 | 6,834 / 23,254 | A | +3.2, +2.2 | 11, 12 | 0, 0 |
| Chinchompa (10033) | 3 Dec 09:00 | down 6.4% | -3.2 | 2 | 6,660 / 2,021 | B | -3.1, -2.4 | 6, 7 | 0, 0 |
| Dragonfire ward (22003) | 4 Dec 00:00 | up 9.7% | +4.8 | 2 | 3 / 9 | unknown | +5.0, +4.9 | 2, 5 | 10, 25 |
| Green d'hide chaps (1099) | 4 Dec 16:00 | down 28.4% | -8.2 | 2 | 3,801 / 40 | unknown | -5.1, -12.3 | 12, 8 | 0, 0 |
| Uncut opal (1625) | 5 Dec 06:00 | down 36.5% | -9.6 | 2 | 13,041 / 1,593 | unknown | -13.0, -9.2 | 6, 7 | 10, 5 |
| Tome of Fire (empty) (20716) | 5 Dec 18:00 | up 18.1% | +3.7 | 2 | 41 / 37 | A | +3.6, +3.7 | 12, 12 | 0, 0 |
| Aquanite hopper (32879) | 6 Dec 05:00 | up 27.7% | +8.2 | 4 | 2 / 2 | unknown | +7.0, +5.8 | 2, 2 | 0, 15 |
| Crushed infernal shale (30848) | 6 Dec 18:00 | up 8.6% | +11.3 | 2 | 11,455 / 7,156 | B | +7.7, +7.0 | 3, 4 | 10, 0 |
| Wizard hat (1017) | 7 Dec 08:00 | up 130.9% | +8.2 | 2 | 33 / 18 | unknown | +4.5, +29.7 | 3, 8 | 15, 5 |
| Snakeskin chaps (6324) | 7 Dec 22:00 | up 70.4% | +4.8 | 3 | 11 / 12 | unknown | +3.7, +3.8 | 8, 6 | 10, 20 |
| Ring of pursuit (21126) | 8 Dec 13:00 | up 228.1% | +20.0 | 3 | 138 / 333 | unknown | +33.3, +13.1 | 3, 9 | 20, 0 |
| Anchovies (319) | 9 Dec 04:00 | down 6.3% | -3.9 | 2 | 325 / 242 | B | -50.6, flat | 4, 4 | 0, 0 |
| Obsidian platelegs (21304) | 9 Dec 17:00 | up 9.3% | +3.3 | 2 | 13 / 21 | A | +3.2, +3.6 | 8, 10 | 0, 0 |
| Yew sapling (5373) | 10 Dec 06:00 | up 9.0% | +3.1 | 2 | 480 / 671 | unknown | +3.9, +2.1 | 12, 7 | 0, 10 |
| Sapphire bolt tips (9189) | 10 Dec 21:00 | up 62.7% | +3.4 | 2 | 11,200 / 7,359 | B | +14.5, +4.1 | 2, 11 | 0, 0 |
| Marigold seed (5096) | 11 Dec 12:00 | down 43.0% | -19.3 | 7 | 4,458 / 408 | unknown | flat, flat | 12, 3 | 0, 10 |
| Elemental amulet (34428) | 11 Dec 23:00 | up 8.8% | +4.3 | 2 | 9 / 9 | unknown | +3.6, +4.2 | 5, 6 | 0, 5 |

What the list already shows, before anyone reviews it: many of the 20 are thin items with a handful of trades a side (Aquanite hopper: volume 2 and 2; Dragonfire ward: 3 and 9). They pass every rule above. Most of these are grade `unknown` and would likely be grade C in the mart (fewer than 16 two-sided hours in 24), so the Data grade join is likely to be the largest single filter once wired; but one thin item (Trailblazer reloaded blowpipe ornament kit, volume 2 and 3) is grade B, so the grade alone will not remove every thin market. Three of the 20 rest on a flat side history. Episodes that start after a held-back hour carry their full run length (Trailblazer: 19 hours).

## Not done yet

- **Wiring into the build.** The module is offline: nothing in the hourly path imports it, and a test keeps it that way.
- **The Data grade join.** The live mart grades every item-hour, but only idea rows were available locally, so the run could not test `grade_c` on real data and 9,083 of 16,016 alerts have no grade. The plan's "grade A or B data" is not yet met in practice.
- **The feed page.** No page shows alerts or the held-back counts. It should probably show one entry per run rather than one per hour.
- **A contract** for the alert and held-back records (`contracts/`).
- **The 20-alert human review** that AT6 asks for. The list above is ready for it; nobody has reviewed it yet.
- **Runtime in the hourly path.** One hour still needs the 7-day windows for every item. That cost has not been measured inside a build.
