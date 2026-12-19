# Registration: casual-v2's shadow week (scores logged, not shown)

Written 19 December 2026, before any code for the shadow exists and before any shadow score is logged. Under ADR-0010 a model that passes its gate "still runs a shadow week (scores logged, not shown) before display, and keeps a one-step rollback". `casual-v2` passed its gate on 19 December (`docs/evidence/prediction_gate.md`), so this file fixes, in advance, what runs in that week and how the week is judged. Changing anything here after a shadow score is seen needs a new registration with new, later shadow days.

## What runs

- **The model:** `casual-v2` exactly as registered in `docs/registrations/casual-v2.md` (17 features, L2 logistic regression with λ = 1.0, the cautious expected GP `p * promised_gp - (1 - p) * L`, the top 10 of each hour's published ideas), frozen in one artefact:
  - **file:** `src/ge_intel/models/casual-v2.json`, shipped inside the installed package;
  - **version:** `casual-v2/2026-12-19`;
  - **SHA-256:** `49a4590e388b1892da0b2ee061fe18ec5d141fa168373350c291101da1a95ca4`. It was added to this file in the commit that adds the artefact, before the pull request is merged and so before any shadow score exists. Every logged row carries the hash, and a row with any other hash is not part of this week.
  - **Fit:** 102,280 training rows, 10 Newton steps, final gradient norm 9.7e-12; the calibration map has 538 blocks from 46,346 ideas over 20 days. Command, from the repository root: `PYTHONPATH=src .venv/bin/python docs/research/probes/prediction_gate.py --data <sealed folder> --export-model src/ge_intel/models/casual-v2.json --cutoff 2026-12-19T08:00:00+00:00`, on the sealed inputs listed in `docs/evidence/prediction_gate.md` (their hashes are in the artefact). The export sums on one DuckDB thread, so the same inputs give the same bytes: two runs gave this hash.
- **How the artefact is made:** `docs/research/probes/prediction_gate.py --export-model`. It fits once, as the gate's test mode does: published ideas from 3 November 2026 whose horizon closed at or before the cut-off minus 24 hours. The cut-off is the end of the sealed data used for the gate: the newest 5-minute bucket ends at 19 December 2026 08:00 UTC, so training takes every idea whose horizon closed by 18 December 08:00. The baseline weight is `a = 10`, the gate's. The baseline's calibration map is the one `prediction-baseline-v1` uses at the cut-off: the map of the Monday week holding it, the week of 14 December. The artefact holds the feature list in order, the standardisation means and sds, the imputation medians, the coefficients (intercept first), λ, `a`, that map, the loss-size rule, the training window and row count, and the fit's iterations and gradient norm. It is not refitted during the week.
- **Where:** a task, `shadow_casual_v2`, runs in every hourly run after `publish` and after `score_paper`. It runs after `score_paper` because the model reads the record at the hour: every idea whose horizon has closed, including the idea hour 25 hours back, which that run's `score_paper` writes. For the hour just published it computes the 17 features from the paper record, the mart's idea rows and the 5-minute prices, then `p_model`, `L`, the score and the candidate's top 10. It appends them to `gold/shadow_scores`: one row per published idea, with the hour, item, `idea_rank`, `p_model`, `p_baseline` (the artefact's calibrated baseline), `loss_size`, `score`, `candidate_rank` (1 to 10, or null), `model_version`, `artefact_sha256` and `logged_at`. An hour already logged is never rewritten.
- **What is shown:** nothing. `snapshot.json`, `status.json`, the page and the ranking are unchanged; `casual-v1` stays the published policy throughout.
- **Fail soft:** any fault in the task is caught inside it and logged as `shadow_unavailable`. The task and the run still succeed, so the on-time record (AT4), `status.json` and alerting are as they would be without it.
- **Off switch:** the repository variable `GE_SHADOW_CASUAL_V2` set to `off` stops the task with no code change (`docs/runbook.md`). Hours with the switch off count as hours not logged.

## The shadow days

**The first seven whole UTC days that start after the pull request is merged and the first shadow row is logged.** They are read from the logged table, not chosen:

```sql
select date_trunc('day', min(logged_at)) + interval 1 day as first_shadow_day
from gold/shadow_scores where artefact_sha256 = '<the SHA-256 above>'
```

The shadow days are `first_shadow_day` and the six days after it. A row can only be logged by an hourly run of `main`, so the first row comes after the merge. The days count by `snapshot_at`, the idea hour, and never move: a pause, the off switch or a fault inside the week does not shift them. The week is judged once the last shadow day's ideas are all scored, normally 25 hours after its last hour.

## The checks (all decided now)

The shadow passes only if (a), (b) and (c) all hold.

**(a) Operations.**

1. **Logged hours:** scores are logged for at least 95% of the published hours of the shadow days. A published hour is an hour end with a successful `publish` row in `ops/task_runs`; it is logged when `gold/shadow_scores` holds its rows under this artefact's hash.
2. **Never delaying a publish:**
   - No `hourly` run that ran `shadow_casual_v2` finished after the next scheduled slot (`:06` or `:26`) following its start. Such a run would have held the next run in the queue.
   - The median time from a run's start (its `hourly` row) to its successful `publish` finishing, over the shadow days, is at most 30 seconds above the same median over the seven days before the first shadow day.
   - Reported beside these: the share of hours live within 45 minutes (AT4) and the median publish delay after the hour's end, for both weeks, and the shadow task's median, 95th percentile and longest duration.

**(b) Online and offline parity.** For every logged row, an offline recomputation of `p_model` from the record must agree with the logged value to within 1e-6. The recomputation uses the artefact and `prediction_gate.py`'s own record and feature code, not `src/ge_intel/shadow.py`. It uses the inputs as they stood when the row was logged:
- **record rows:** those whose idea hour a `score_paper` run had covered by then (a run covers the hours from its `first_hour` to its `last_hour` that are not in its `waiting` list);
- **price rows:** those whose 5-minute bucket the manifest had recorded by then (`fetched_at`).

One row outside 1e-6 fails the shadow as a skew fault (the live scorer and the gate's code disagree). The score and the top 10 are reported beside it.

**(c) The gate, re-run on the shadow days exactly as `docs/registrations/casual-v2.md`.** The candidate is the frozen artefact as logged: its picks are the rows with `candidate_rank` 1 to 10. It is not refitted. `casual-v1`'s top 10 is `idea_rank` 1 to 10 of the same hour's published ideas (nine where the Old school bond held a rank, as in the gate). Realised GP and `y` come from `gold/paper_record` (`paper-v1`). Only logged hours count, on both sides; an unlogged hour counts against (a) only.
1. **Gain:** the lower end of the 90% interval of the mean daily gain is above 0. The gain is the candidate's summed realised GP minus `casual-v1`'s, summed per UTC day. The interval is a day-block bootstrap: 2,000 resamples of the seven days, seed 20261219, percentile interval.
2. **Brier:** the model's Brier score (logged `p_model` against `y`) on the logged hours' published ideas is no worse than `prediction-baseline-v1`'s calibrated Brier on the same ideas. The baseline is computed offline exactly as that registration says, with its map refitted for each Monday week, by `prediction_gate.py`. The logged `p_baseline` uses the artefact's frozen map of the week of 14 December; its Brier is reported beside, but does not decide.

The secondary measures of `casual-v2.md` are reported as well: precision at 10, the calibration table, AUC and log loss, the daily gains, and the matched-first reading where it can be computed.

**(d) What follows.**
- **Pass:** a later pull request may propose showing `casual-v2`, with a one-step rollback to `casual-v1` (one switch back to the published policy, documented in the runbook) and a statement of what the page will say. Logging continues until that pull request is decided. Nothing is shown by this registration.
- **Fail** (any of (a), (b) or (c)): the result is published on the methodology page with its figures, `casual-v1` stays, and the task is switched off. A later attempt needs a fix, a new registration and new shadow days.

## Registered by / date

The maintainer (Claude), under Sylvester's delegation of 4 December 2026; 19 December 2026.
