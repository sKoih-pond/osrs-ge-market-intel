# Data contract v1

The dashboard reads these files, published hourly as Workers static assets beside the page (ADR-0012, ADR-0015). Both are validated against their JSON Schema (draft 2020-12) before every deploy, and the schemas ship with the data.

| File | URL | Schema |
|---|---|---|
| Screener snapshot | `https://kohstack.tech/ge/data/v1/snapshot.json` | `contracts/v1/snapshot.schema.json` (published at `/ge/data/v1/schema/`) |
| Pipeline status | `https://kohstack.tech/ge/data/v1/status.json` | `contracts/v1/status.schema.json` |

Version 1.2.0 since 20 December 2026 (the chance of profit, optional fields); 1.1.0 from 5 December (the Execution grade). Both files carry the same `contract_version`, so `status.json` says 1.2.0 too, unchanged in content. Validate a document against the schema published beside it (`/ge/data/v1/schema/`), which always matches its `contract_version`: the schemas reject unknown fields, so a 1.2.0 document fails the 1.1.0 schema although every field it adds is optional. A 1.1.x document still validates against the 1.2.0 schema. Conventions: prices and amounts are whole GP (integers); times are UTC, ISO 8601 with a `Z`; `contract_version` follows semantic versioning, and a `1.x` change only adds optional fields. Removing or renaming a field means `v2/` alongside `v1/`.

## `snapshot.json`

One closed hour (`data_as_of` is its end, exclusive) under one execution policy (`policy`, casual-v1 in M1).

- `ideas`: at most 100, ranked by `net_gp` (net margin after tax times feasible quantity, ADR-0008). Only grade A or B data, positive net margin and a feasible quantity of at least 1. Items that cannot be bought and re-sold as bought (`src/ge_intel/seeds/not_flippable.csv`, today the Old school bond) are never ideas (ADR-0008 amendment). Each idea carries the inputs behind its numbers: the price window, last trade times, volumes, the Data grade and its one-line reason.
- `counts`: how many items were priced (`items_priced`); how many are ideas (`ideas`: they clear the tax with sound data, have a feasible quantity of at least 1 and can be re-sold as bought) and how many of those are listed (`ideas_published`); the rows per Data grade; and `withheld_grade_c_with_margin`, the items that showed a margin but whose data was grade C. An item on the not-flippable list is in neither `ideas` nor `withheld_grade_c_with_margin`.
- `tax`, `data_grade`: the rule and thresholds in force, so a reader can check any number.
- `execution_grade` (1.1.0): the Execution grade's rule (`exec-grade-v1`: the window in days, the minimum filled ideas, grade A's minimum share of the promise kept), when it was graded, and `available`, which is false when the paper record could not be read that hour. Each idea then carries `execution_grade` (`A`, `B`, `C`, or null when not rated) and `execution_record` (null when the item has no scored idea in the window): ideas scored and filled, wins, losses, realised and promised GP, and the share kept in percent. Rules: `docs/methodology/paper_record.md` (ADR-0022).
- `prediction` (1.2.0): the chance of profit (`prediction-baseline-v1`, ADR-0009's Prediction dimension): its version, `available`, when it was computed (`predicted_at`), a one-sentence `definition`, and, when available, the frozen parameters' `params_version`, `fitted_through` and `calibration_days`. When available, each idea carries `prediction`: either `available` true with `p_profit` (0.01 to 0.99), its `band` of ten (`"0.5-0.6"`), that band's observed `band_hit_rate` and `band_n` over the published ideas of the 21 days to `fitted_through`, `band_p10_kept` (the 10th percentile of realised over promised GP in the band) and `params_version`; or `available` false with `reason` `insufficient_history` (fewer than 30 filled ideas, unrated for the Execution grade). When the top-level block is unavailable (the record could not be read, or any fault building it), no idea carries the object. Ranking is unchanged. Rules and every field: `docs/methodology/prediction.md`.
- `attribution`, `licence`: the data is CC BY-NC-SA 3.0 (ADR-0013).

## `paper.json` and `paper/<date>.json` (paper record 1.1.0 since 19 December 2026; 1.0.0 from 5 December)

The paper record (AT7, ADR-0022): every published idea scored 24 hours after it went live, under the rules in `docs/methodology/paper_record.md`. Items that cannot be re-sold as bought are left out.

- `paper.json` (`contracts/v1/paper.schema.json`): `available` (false when the record could not be read that hour), the scorer version and policy, `graded_at` (the hour it was built for), the first and last scored hours, `totals` (ideas, those that bought anything, wins, losses, flat, no fill, realised and promised GP, the median result of an idea that bought, and the share of the promise kept) and the same figures per UTC week from Monday (`weeks`), and `days`, the dates that have a day file.
- `accuracy` (1.1.0, optional): how often the published ideas paid off and how far they missed their promise (`definitions_version` `accuracy-v1`), in all (`overall`) and per UTC week from Monday (`weeks`): ideas, filled, the fill rate, the share that made money, the share of filled ideas that won, the top 10 ideas of each hour and the share of them that made money, the mean absolute gap between realised and promised GP, and the median share of the promise kept. Left out when the record is empty or the figures could not be computed that hour. Definitions: `docs/methodology/paper_record.md`. The day files carry the same `contract_version` and are unchanged.
- `paper/<date>.json` (`contracts/v1/paper_day.schema.json`): for every UTC day with scored ideas, every published idea of the day: its hour, rank, item, prices, whether its sale is tax exempt, its quantity, what it promised, when its entry opened, what it bought and when, what sold at the target, what was forced out at 24 hours and at what price (and where that price came from), the realised GP and the outcome. A day file carries no generation time, so a closed day's file never changes.

## `status.json`

- `data_as_of` and `stale_after_minutes` (120): a page shows its staleness warning when now minus `data_as_of` exceeds the limit (AT3).
- `freshness_30d`: hours due in the last 30 days, and how many were published (deployed) within 45 minutes of closing (AT4: target 95%). Counting starts at the first deployed hour.
- `completeness_30d`: 5-minute buckets expected vs recorded, and how many were source outages (`docs/methodology/outage_rule.md`).
- `days`: the same figures per UTC day.
- `last_successful_run`: the newest `hourly` run that finished successfully.

## Not published: `gold/shadow_scores`

A lake table, not part of the v1 contract: nothing in it reaches a published file. `casual-v2`'s shadow week (ADR-0010, `docs/registrations/casual-v2-shadow.md`) appends one row per published idea each hour, scored by the frozen model. Partitioned by `snapshot_date`, one commit an hour, never deleted or compacted, and an hour already logged is never rewritten. Columns:

| Column | Type | Meaning |
|---|---|---|
| `snapshot_at` | timestamp (UTC) | the idea hour, as in `gold/market_snapshot` |
| `snapshot_date` | date | partition |
| `item_id` | int32 | |
| `idea_rank` | int64 | `casual-v1`'s rank (1 to 100) |
| `p_model` | float64 | `casual-v2`'s chance of profit |
| `p_baseline` | float64 | `prediction-baseline-v1`, calibrated by the artefact's map (week of 14 December 2026) |
| `loss_size` | float64 | `L`, the item's (else its group's, else the pooled) mean loss in the grade's window |
| `score` | float64 | `p_model * promised_gp - (1 - p_model) * loss_size` |
| `candidate_rank` | int32 | 1 to 10 for `casual-v2`'s top 10 of the hour, else null |
| `model_version` | string | `casual-v2/2026-12-19` |
| `artefact_sha256` | string | SHA-256 of `src/ge_intel/models/casual-v2.json` |
| `logged_at` | timestamp (UTC) | when the hourly run's task started for the hour, before it read its inputs |

## Field definitions

The page's "Definitions" section explains each number in plain words; `dbt/models/marts/market_snapshot.yml` and the schemas define them precisely.
