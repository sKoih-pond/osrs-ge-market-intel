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
| `grade_c` | the mart's Data grade is C (when grades are given) |
| `single_trade` | a side traded in only one bucket, or a side's volume is 1 |
| `stale_side` | a side's last trade ended more than 30 minutes before the hour's end |
| `one_bucket_spike` | without each side's single most extreme bucket (furthest from the median; ties: the heavier, then the earlier), the mid no longer moves 3 robust z the same way. A one-bucket side keeps its bucket; that is `single_trade`'s case. |
| `one_sided` | either side, on its own 7-day history, moved less than 1.5 robust z the same way. A side with a flat history counts as moved if it moved at all. |
| `no_history` | fewer than 72 hourly mids in the 7 days, or MAD 0 |

An alert carries `item_id`, `hour`, `direction`, `move_percent` (mid against the 7-day median), `z`, `persistence_hours`, `high_volume` and `low_volume` (the hour), `data_grade` (`unknown` when not supplied) and `evidence`, a list of short strings: the move and its z, each side's own z, the run length, both volumes, buckets traded and minutes since each side's last trade, the history length and the Data grade. A held-back row is the same plus `reasons`.

## Tests on injected bad data

19 tests, all on synthetic prices: six items over eight days, both sides traded in every bucket with about 1% noise. Before the module existed the file failed to collect (`ModuleNotFoundError: No module named 'ge_intel.anomaly'`); with it, 19 passed.

- **Recall.** A clean two-hour move of +20% on both sides at normal volume is an alert (up, persistence 2, z of 3 or more, about +20%), and its first hour alone is not. A -20% move is a down alert. A three-hour move reports persistence 3. The alert's evidence names the move, z, "2 hours", both volumes and "Data grade B" from a supplied grade; without grades it says `unknown`.
- **Persistence.** A one-hour move is neither an alert nor held back.
- **Precision.** Each fault is injected into the clean move and must be held back with that reason alone and never appear as an alert: an outage derived from the prices (most items missing in one bucket), a bucket missing outright, an outage from the manifest, grade C, a side traded in one bucket, a side with volume 1, a side whose trades stop 35 minutes before the hour's end, a heavy bucket at twice the price in each hour, a move on one side only, an item with 48 hours of history, and a flat history (MAD 0; no z reported).
- The reason codes are a fixed list, and `cli.py`, `tasks.py`, `build.py` and `publish.py` never mention the module.

### Mutation check (by hand)

Each rule in turn was replaced by `false`, the tests were run, and the file was restored with `git checkout`. Every rule broke at least one test, and with the rule off its fixture came out as an alert, so no rule is dead weight in the tests.

| Rule off | Tests that failed | Fixture with the rule off |
|---|---|---|
| `outage` | 3: derived, missing bucket, manifest | alert |
| `grade_c` | 1 | alert |
| `single_trade` | 2: one bucket, volume 1 | alert |
| `stale_side` | 1 | alert |
| `one_bucket_spike` | 1 | alert |
| `one_sided` | 1 | alert |
| `no_history` | 2: short history, flat history | alert (both) |

## The development run

Hours from 1 December 00:00 to 11 December 23:00 UTC (264 hours), reading prices from 22 November so the first hour has its 7-day history and the outage rule its trailing day: 9,414,523 price rows. The task named "the last 21 days" but gave these dates, which are 11 days; the dates were used. Outages were derived from the prices: 13 buckets in the window (1 December 10:00 to 10:25, 8 December 09:30 to 09:50, 9 December 12:00, 11 December 10:45).

The local snapshot holds idea rows only, all grade A or B, so `grade_c` could not fire here and most alerts carry grade `unknown`.

**Runtime:** 40 s (outage derivation 0.9 s, scan 39.1 s) on the laptop while it was shared with other jobs (load average 25 to 70); other runs of the same scan took 29 to 64 s. Most of it is the windowed medians and MADs over 1.49 million item-hours.

### Candidates

| | Item-hours |
|---|---:|
| Candidates | 33,797 |
| Alerts | 16,045 |
| Held back | 17,752 (52.5%) |

Held back by reason (a row can have several, so these sum to more than 17,752):

| Reason | Item-hours | By this reason alone |
|---|---:|---:|
| `outage` | 768 | 351 |
| `grade_c` | 0 | 0 |
| `single_trade` | 9,871 | 1,925 |
| `stale_side` | 7,613 | 962 |
| `one_bucket_spike` | 3,074 | 1,354 |
| `one_sided` | 6,301 | 1,808 |
| `no_history` | 4,905 | 1,853 |

### Alerts per day

An alert is an item-hour, so a move that lasts a day gives up to 23 alerts. A run counts on the day it reaches two hours.

| Day (UTC) | Alert item-hours | Runs reaching two hours | Items |
|---|---:|---:|---:|
| 1 December | 1,290 | 163 | 214 |
| 2 December | 1,504 | 186 | 234 |
| 3 December | 1,317 | 199 | 242 |
| 4 December | 1,269 | 219 | 255 |
| 5 December | 1,712 | 238 | 273 |
| 6 December | 1,959 | 249 | 315 |
| 7 December | 1,607 | 182 | 260 |
| 8 December | 1,287 | 177 | 225 |
| 9 December | 1,229 | 203 | 238 |
| 10 December | 1,517 | 209 | 258 |
| 11 December | 1,354 | 195 | 242 |

Of the 16,045 alert item-hours, 10,820 were up and 5,225 down. Data grade: A 3,199, B 3,745, `unknown` 9,101 (no idea row that hour). Persistence: 2 hours 2,220; 3 hours 1,695; 4 hours 1,270; 5 hours 1,026; 6 or more 9,834. A re-priced item keeps moving against its 7-day median until the median catches up, so most alert hours belong to long runs. Absolute move against the median: 5th percentile 3.6%, quartiles 7.9%, 16.1% and 36.2%, 95th percentile 169%.

### 20 alerts for review

The first alert hour of every run (persistence 2), in time order, taking 20 evenly spaced (index round(i x (n - 1) / 19) for i = 0 to 19). Names from the snapshot. Volumes are instant-buy / instant-sell in the hour; side z is each side on its own history; buckets are of 12 in the hour; minutes are from each side's last trade to the hour's end.

| Item | Hour (UTC) | Move | Mid z | Hours | Volume | Grade | Side z (buy, sell) | Buckets | Minutes |
|---|---|---|---:|---:|---:|---|---|---|---|
| Green d'hide vambraces (1065) | 1 Dec 00:00 | up 44.0% | +13.2 | 2 | 12 / 22 | unknown | +5.8, +12.5 | 6, 8 | 5, 5 |
| Gianne dough (2171) | 1 Dec 18:00 | up 343.8% | +14.5 | 2 | 17 / 300 | unknown | +13.6, flat | 6, 3 | 0, 15 |
| Knife (946) | 2 Dec 11:00 | down 12.4% | -4.8 | 2 | 173 / 7 | unknown | -7.7, -8.1 | 12, 2 | 0, 5 |
| Knife (946) | 3 Dec 00:00 | down 11.7% | -6.3 | 2 | 183 / 15 | unknown | -20.7, -6.9 | 11, 5 | 0, 20 |
| Obsidian platebody (21301) | 3 Dec 14:00 | up 3.9% | +3.3 | 2 | 5 / 11 | A | +2.6, +3.5 | 3, 7 | 20, 5 |
| White bead (1476) | 4 Dec 04:00 | up 72.3% | +3.4 | 2 | 26 / 16 | unknown | +3.5, +2.5 | 11, 6 | 0, 0 |
| Dark crab (11936) | 4 Dec 17:00 | down 4.7% | -6.4 | 2 | 12,816 / 9,668 | unknown | -5.3, -4.7 | 12, 12 | 0, 0 |
| Iron kiteshield (1191) | 5 Dec 05:00 | up 75.7% | +3.7 | 2 | 29 / 181 | unknown | +2.6, +5.5 | 9, 12 | 5, 0 |
| Iron shortsword (1279) | 5 Dec 17:00 | up 63.6% | +6.4 | 2 | 226 / 36 | unknown | +4.0, flat | 3, 6 | 30, 10 |
| Mithril crossbow (9181) | 6 Dec 04:00 | up 224.1% | +11.5 | 2 | 17 / 7 | unknown | +10.9, flat | 6, 2 | 0, 0 |
| Tinderbox (590) | 6 Dec 16:00 | down 29.5% | -3.6 | 2 | 272 / 31 | unknown | -4.1, -3.5 | 11, 4 | 0, 10 |
| Goat horn dust (9736) | 7 Dec 03:00 | up 38.8% | +3.8 | 2 | 3,354 / 400 | unknown | +3.3, +5.3 | 8, 3 | 0, 0 |
| Mithril warhammer (1343) | 7 Dec 19:00 | down 31.3% | -5.5 | 2 | 506 / 4 | unknown | -5.9, -4.0 | 6, 4 | 20, 0 |
| Bronze dart (806) | 8 Dec 13:00 | down 32.7% | -4.8 | 2 | 7,100 / 3,669 | unknown | -3.0, -8.7 | 3, 2 | 15, 25 |
| Initiate sallet (5574) | 9 Dec 02:00 | up 55.0% | +13.0 | 2 | 2 / 4 | unknown | +10.7, flat | 2, 4 | 10, 5 |
| Raw swordfish (371) | 9 Dec 17:00 | up 6.1% | +3.6 | 2 | 20,046 / 8,902 | unknown | +3.3, +3.8 | 10, 12 | 5, 0 |
| Rune platelegs (1079) | 10 Dec 05:00 | down 1.8% | -6.9 | 2 | 2,861 / 3,824 | A | -2.0, -13.8 | 12, 12 | 0, 0 |
| Camphor repair kit (31976) | 10 Dec 20:00 | up 4.5% | +3.5 | 2 | 733 / 190 | unknown | +2.3, +3.7 | 7, 3 | 0, 5 |
| Ruby dragon bolts (e) (21944) | 11 Dec 08:00 | down 2.7% | -3.4 | 2 | 18,191 / 5,962 | A | -2.8, -3.9 | 12, 9 | 0, 5 |
| Elemental amulet (34428) | 11 Dec 23:00 | up 8.8% | +4.3 | 2 | 9 / 9 | unknown | +3.6, +4.2 | 5, 6 | 0, 5 |

What the list already shows, before anyone reviews it: most of the 20 are thin items with grade `unknown`, several with a handful of trades a side (Initiate sallet: volume 2 and 4). They pass every rule above but would likely be grade C in the mart (fewer than 16 two-sided hours in 24), so the Data grade join is likely to be the largest single filter once wired. Four of the 20 have a flat instant-sell history, where the side's own z is undefined and any move counts.

## Not done yet

- **Wiring into the build.** The module is offline: nothing in the hourly path imports it, and a test keeps it that way.
- **The Data grade join.** The live mart grades every item-hour, but only idea rows were available locally, so the run could not test `grade_c` on real data and 9,101 of 16,045 alerts have no grade. The plan's "grade A or B data" is not yet met in practice.
- **The feed page.** No page shows alerts or the held-back counts. It should probably show one entry per run rather than one per hour.
- **A contract** for the alert and held-back records (`contracts/`).
- **The 20-alert human review** that AT6 asks for. The list above is ready for it; nobody has reviewed it yet.
- **Runtime in the hourly path.** One hour still needs the 7-day windows for every item. That cost has not been measured inside a build.
