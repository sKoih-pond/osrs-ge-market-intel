# Registration: casual-v2's shadow week (scores logged, not shown)

Written 19 December 2026, before any code for the shadow exists and before any shadow score is logged. Under ADR-0010 a model that passes its gate "still runs a shadow week (scores logged, not shown) before display, and keeps a one-step rollback". `casual-v2` passed its gate on 19 December (`docs/evidence/prediction_gate.md`), so this file fixes, in advance, what runs in that week and how the week is judged. Changing anything here after a shadow score is seen needs a new registration with new, later shadow days.

**Amended 19 December 2026, before the merge, with no shadow row logged and nothing evaluated:** after review, the counting of rows and days, check (a)2 and the inputs of check (b) were made exact, and the task gained its own time limit (see "Amendment" at the end).

## What runs

- **The model:** `casual-v2` exactly as registered in `docs/registrations/casual-v2.md` (17 features, L2 logistic regression with λ = 1.0, the cautious expected GP `p * promised_gp - (1 - p) * L`, the top 10 of each hour's published ideas), frozen in one artefact:
  - **file:** `src/ge_intel/models/casual-v2.json`, shipped inside the installed package;
  - **version:** `casual-v2/2026-12-19`;
  - **SHA-256:** `49a4590e388b1892da0b2ee061fe18ec5d141fa168373350c291101da1a95ca4`. It was added to this file in the commit that adds the artefact, before the pull request is merged and so before any shadow score exists. Every logged row carries the hash, and a row with any other hash is not part of this week.
  - **Fit:** 102,280 training rows, 10 Newton steps, final gradient norm 9.7e-12; the calibration map has 538 blocks from 46,346 ideas over 20 days. Command, from the repository root: `PYTHONPATH=src .venv/bin/python docs/research/probes/prediction_gate.py --data <sealed folder> --export-model src/ge_intel/models/casual-v2.json --cutoff 2026-12-19T08:00:00+00:00`, on the sealed inputs listed in `docs/evidence/prediction_gate.md` (their hashes are in the artefact). The export sums on one DuckDB thread, so the same inputs give the same bytes: two runs gave this hash.
- **How the artefact is made:** `docs/research/probes/prediction_gate.py --export-model`. It fits once, as the gate's test mode does: published ideas from 3 November 2026 whose horizon closed at or before the cut-off minus 24 hours. The cut-off is the end of the sealed data used for the gate: the newest 5-minute bucket ends at 19 December 2026 08:00 UTC, so training takes every idea whose horizon closed by 18 December 08:00. The baseline weight is `a = 10`, the gate's. The baseline's calibration map is the one `prediction-baseline-v1` uses at the cut-off: the map of the Monday week holding it, the week of 14 December. The artefact holds the feature list in order, the standardisation means and sds, the imputation medians, the coefficients (intercept first), λ, `a`, that map, the loss-size rule, the training window and row count, and the fit's iterations and gradient norm. It is not refitted during the week.
- **Where:** a task, `shadow_casual_v2`, runs in every hourly run after `publish` and after `score_paper`. It runs after `score_paper` because the model reads the record at the hour: every idea whose horizon has closed, including the idea hour 25 hours back, which that run's `score_paper` writes. For the hour just published it computes the 17 features from the paper record, the mart's idea rows and the 5-minute prices, then `p_model`, `L`, the score and the candidate's top 10. It appends them to `gold/shadow_scores`: one row per published idea, with the hour, item, `idea_rank`, `p_model`, `p_baseline` (the artefact's calibrated baseline), `loss_size`, `score`, `candidate_rank` (1 to 10, or null), `model_version`, `artefact_sha256` and `logged_at` (when the task started for the hour, before it read its inputs). An hour already logged is never rewritten.
- **What is shown:** nothing. `snapshot.json`, `status.json`, the page and the ranking are unchanged; `casual-v1` stays the published policy throughout.
- **Fail soft:** any fault in the task is caught inside it and logged as `shadow_unavailable`. The task and the run still succeed, so the on-time record (AT4), `status.json` and alerting are as they would be without it.
- **Time limit:** against R2 the task runs in a child process that is stopped after 3 minutes, or 2 minutes past the run's 7-minute budget if that comes first (`shadow.LIMIT`, `shadow.PAST_BUDGET`). A slow store then costs the shadow its hour, never the run.
- **Off switch:** the repository variable `GE_SHADOW_CASUAL_V2` set to `off` stops the task with no code change (`docs/runbook.md`). Hours with the switch off count as hours not logged.

## The shadow days

**The first seven whole UTC days that start after the pull request is merged and the first counted shadow row is logged.** They are read from the logged table and the run log, not chosen.

A row **counts** only if all of these hold, so no row can be written before the merge, or after its outcome is known, and still count:
- it carries the SHA-256 above;
- it was logged within the hour after its idea hour (`logged_at < snapshot_at + 1 hour`, which covers the `:06` and `:26` runs of the hour; a backfill of an older hour never counts). On the run log from 20 October to 19 December 2026, the first publishing run of every one of the 1,442 published hours had finished its last task within 35 minutes of the hour's end, so a shadow after it would have logged in time;
- the run that logged it is a GitHub Actions run of `main` from the merge on: the `shadow_casual_v2` row in `ops/task_runs` with `interval_end = snapshot_at`, status `success` and `logged` above 0 in its `detail`, with `orchestrator = 'github-actions'` and a `code_version` among `git rev-list --first-parent <merge commit>~1..origin/main` (the merge commit and the commits of `main` after it). A dispatch from another branch, a dispatch of an older hour and `ge-intel run` by hand all fail this test.

The query, with `shadow_scores` (`gold/shadow_scores`), `task_runs` (`ops/task_runs`) and `main_commits(sha)` (the `git rev-list` above) loaded. It gives the same answer in any session time zone (`tests/test_shadow.py` runs it under Sydney's):

```sql
create or replace temp view counted as
select s.*
from shadow_scores s
where s.artefact_sha256 = '49a4590e388b1892da0b2ee061fe18ec5d141fa168373350c291101da1a95ca4'
  and s.logged_at < s.snapshot_at + interval 1 hour
  and exists (
    select 1 from task_runs r
    where r.task = 'shadow_casual_v2' and r.status = 'success'
      and r.interval_end = s.snapshot_at
      and try_cast(json_extract_string(r.detail, '$.logged') as integer) > 0
      and r.orchestrator = 'github-actions'
      and r.code_version in (select sha from main_commits));

select (date_trunc('day', min(logged_at) at time zone 'UTC') + interval 1 day) at time zone 'UTC'
    as first_shadow_day
from counted;
```

The shadow days are `first_shadow_day` and the six days after it. The days count by `snapshot_at`, the idea hour, and never move: a pause, the off switch or a fault inside the week does not shift them. The week is judged once the last shadow day's ideas are all scored, normally 25 hours after its last hour.

## The checks (all decided now)

The shadow passes only if (a), (b) and (c) all hold.

**(a) Operations.**

1. **Logged hours:** at least 95% of the published hours of the shadow days are logged. A published hour is an hour end with a successful `publish` row in `ops/task_runs`; it is logged when `gold/shadow_scores` holds counted rows for it.
2. **Never delaying a publish.** The shadow runs after `publish` in its own run, so it can delay a publish only by holding the next run in the queue (`concurrency` in `hourly.yml`: runs wait, they never overlap). A run's **hold** is the time from the later of the next scheduled slot (`:06` or `:26`) after the run's start and its `shadow_casual_v2` row's `started_at`, to the run's end (its `hourly` row's `finished_at`), when that is positive: the longest the next run waited because of the shadow. The check fails if, over the shadow days:
   - any hold is longer than 4 minutes (the task's limit of 3 minutes, plus the run's record); or
   - an hour went live more than 45 minutes after its end (AT4), or never, and a run with a hold ended in the 10 minutes before the run that first published it started (for an hour never published, in the 10 minutes before its 45-minute deadline).
   - Replayed on the run log from 20 October to 19 December 2026 (1,442 publishing runs, no shadow), with a shadow of 45, 90 or 180 seconds added after each run's last task: 8 to 10 runs would have had a hold, the longest being the shadow's own length, and no hour missed AT4, so neither rule fails without a fault.
   - Reported beside these, not deciding: the share of hours live within 45 minutes (AT4) and the median publish delay after the hour's end, for the shadow days and the seven days before; the median from a run's start to its publish; the shadow task's median, 95th percentile and longest duration. Week-to-week medians move by more than 40 seconds with no shadow (189 and 231 seconds from start to publish in the weeks of 30 November and 7 December), so they cannot decide.

**(b) Online and offline parity.** For every logged row, an offline recomputation of `p_model` from the record must agree with the logged value to within 1e-6. The recomputation uses the artefact and `prediction_gate.py`'s own record and feature code, not `src/ge_intel/shadow.py`. It uses the inputs as they stood when the row was logged:
- **record rows:** those whose idea hour a `score_paper` run had covered by then (a run covers the hours from its `first_hour` to its `last_hour` that are not in its `waiting` list);
- **mart idea rows:** `casual-v1`'s idea rows of `gold/market_snapshot` for the hours after the hour minus 26 hours, up to the hour, of hours whose `build_snapshot` had succeeded by then;
- **price rows:** those whose 5-minute bucket the manifest had recorded by then (`fetched_at`).

An item's side (members or free-to-play), which picks its group, comes from its latest idea at or before the hour in the record rows and the mart idea rows together, as `shadow.py` reads it and as the gate's full record gives it. The record alone lags the hour by about 25 hours and would put an item that changed sides in the wrong group (item 28177, at 30 November 10:00). Online and offline with the full record agree over that change (28 hours from 30 November 03:00, 2,772 ideas, largest difference in `p_model` 2.2e-16).

One row outside 1e-6 fails the shadow as a skew fault (the live scorer and the gate's code disagree). The score and the top 10 are reported beside it.

**(c) The gate, re-run on the shadow days exactly as `docs/registrations/casual-v2.md`.** The candidate is the frozen artefact as logged: its picks are the rows with `candidate_rank` 1 to 10. It is not refitted. `casual-v1`'s top 10 is `idea_rank` 1 to 10 of the same hour's published ideas (nine where the Old school bond held a rank, as in the gate). Realised GP and `y` come from `gold/paper_record` (`paper-v1`). Only logged hours (counted rows) count, on both sides; an unlogged hour counts against (a) only.
1. **Gain:** the lower end of the 90% interval of the mean daily gain is above 0. The gain is the candidate's summed realised GP minus `casual-v1`'s, summed per UTC day. The interval is a day-block bootstrap: 2,000 resamples of the seven days, seed 20261219, percentile interval.
2. **Brier:** the model's Brier score (logged `p_model` against `y`) on the logged hours' published ideas is no worse than `prediction-baseline-v1`'s calibrated Brier on the same ideas. The baseline is computed offline exactly as that registration says, with its map refitted for each Monday week, by `prediction_gate.py`. The logged `p_baseline` uses the artefact's frozen map of the week of 14 December; its Brier is reported beside, but does not decide.

The secondary measures of `casual-v2.md` are reported as well: precision at 10, the calibration table, AUC and log loss, the daily gains, and the matched-first reading where it can be computed.

**(d) What follows.**
- **Pass:** a later pull request may propose showing `casual-v2`, with a one-step rollback to `casual-v1` (one switch back to the published policy, documented in the runbook) and a statement of what the page will say. Logging continues until that pull request is decided. Nothing is shown by this registration.
- **Fail** (any of (a), (b) or (c)): the result is published on the methodology page with its figures, `casual-v1` stays, and the task is switched off. A later attempt needs a fix, a new registration and new shadow days.

## Amendment (19 December 2026, before the merge)

Made after review, with no shadow row logged and nothing evaluated; the artefact and its SHA-256 are unchanged.
- **Counted rows** (the shadow days, (a)1, (b), (c)): the earlier text said a row could only be logged by an hourly run of `main`. A dispatch from a branch, a dispatch of an older hour or `ge-intel run` can log rows too, and a missed hour could have been backfilled after its outcome was known. Rows now count only as set out under "The shadow days".
- **The shadow-days query** took the day in the session's time zone; it now takes the UTC day.
- **(a)2:** the earlier rules failed on history with no shadow: five late-started GitHub runs in seven weeks finished after the next slot, and the weekly median from start to publish moved by 42 seconds between two weeks. They are replaced by the hold rules above, which pass on the same history.
- **(b):** the inputs now include the mart's idea rows, which give an item's side at the hour as `shadow.py` and the gate do.
- **Time limit:** the task gained a hard limit (a child process, stopped), so a slow store cannot hold the run past its step's timeout.

## Registered by / date

The maintainer (Claude), under Sylvester's delegation of 4 December 2026; 19 December 2026.

## Result (29 December 2026): pass

Added after the judgement. Nothing above this heading has changed: the text judged is every line above it, the file as at commit 4291d03, SHA-256 `3d1dac6855e3ffd5641319d35b0f3a9900e60eba91217c53bc1cc33778946071`.

- **How it was judged:** once, from 16:01 UTC on 29 December 2026, by `docs/research/probes/shadow_verdict.py` at commit `121822b616b12f155626cac83c1b403bb246643d`. It read a pull of the lake taken from 14:36 to 14:39 UTC by `docs/research/probes/shadow_pull.py` at commit `e6435253954f2384b2978aa093befc98c3ead898`, which only read (6 Class A and 606 Class B operations). The full report is `docs/evidence/casual_v2_shadow.md`.
- **Two readings, fixed before the judge ran on the shadow days.** Both were settled after the shadow days ended and after the pull, and committed in `121822b616b12f155626cac83c1b403bb246643d`, pushed at 16:00:41 UTC. Both are the stricter reading, and the verdict is the same under either.
  - (a)1: a published hour with no ideas to score counts as not logged. The share without such hours is reported, but does not decide.
  - (b): "every logged row" includes the counted rows logged before and after the shadow days. Each of those two spans passes only if every row is compared and none is outside 1e-6, and a fault in either fails (b).
- **Shadow days:** 21 to 27 December 2026 (UTC). 16,600 counted rows fall in them, 22,200 with the rows logged before and after.
- **(a)1, pass:** 166 of 168 published hours logged, a share of 0.9881 (0.95 needed). Not logged: 21 December 00:00, which has no shadow row, and 23 December 12:00, which published no ideas, so its shadow task had nothing to score. Without that hour the share is 0.994 (reported, not deciding).
- **(a)2, pass:** 3 runs had a hold, the time the next run waited because of the shadow: 83.7 seconds (27 December 13:00), 60.1 seconds (22 December 02:00), 58.9 seconds (25 December 22:00). None was over 4 minutes. No hour went live more than 45 minutes after its end, so no late hour is linked to a hold. Reported, not deciding: all 168 hours went live within 45 minutes (AT4), in the shadow days and in the seven days before. The median publish delay after the hour's end was 705 seconds, against 674 the week before; from a run's start to its publish, 271 seconds against 237. The shadow task took 66 seconds at the median, 84 at the 95th percentile and 94 at the longest.
- **(b), pass:** all 16,600 counted rows of the shadow days were recomputed offline and agree with the logged `p_model` to within 1e-6 (largest difference 4.4e-16). So do the 1,800 counted rows of the hours before them (from 20 December 06:00) and the 3,800 of the hours after them, up to the pull. Logging continues; rows logged after the pull are not covered.
- **(c)1, pass:** the candidate's mean daily gain over `casual-v1` was 22,884,750 GP, with a 90% interval of 19,496,756 to 26,356,933 GP (2,000 resamples of the seven days, seed 20261219). Every day gained, from 13,136,564 GP (23 December) to 31,089,633 GP (26 December). The Old school bond held no rank in `casual-v1`'s top 10 in any logged hour, so every hour compared ten picks with ten.
- **(c)2, pass:** the model's Brier score was 0.22149, against 0.22638 for `prediction-baseline-v1`, calibrated as its registration says (its map refitted for the Monday week), on 16,600 ideas. The logged `p_baseline`, from the artefact's frozen map of the week of 14 December, scored 0.22608 (reported, not deciding).
- **Reported beside the checks, not deciding:**
  - Precision at 10: 0.6163 for the candidate, 0.4319 for `casual-v1`. AUC 0.6875 against the baseline's 0.6674; log loss 0.63055 against 0.64147.
  - Realised GP a day: 3,862,484 for the candidate's picks, against a loss of 19,022,266 a day for `casual-v1`'s; the gain in (c)1 is the difference.
  - The generous fill reading ("matched first"): a mean daily gain of 11,121,379 GP, 90% interval 7,414,604 to 14,602,823, about half the figure that decides (c)1, and still above 0.
  - Calibration: the model overstates the chance of profit in its 0.0 to 0.1 band (mean 0.08, observed 0.02, 110 ideas) and its 0.8 to 0.9 band (mean 0.82, observed 0.70, 63 ideas). The full table is in the evidence note.
- **Checked a second way:** a separate implementation of (a)1, (a)2, (c)1 and (c)2, written from this text, the tables' schemas and `prediction_gate.py` without the probe, gave the same deciding figures on the same pull. It is not kept in the repository. (b) rests on the probe alone.
- **What follows ((d), pass):** a later pull request may propose showing `casual-v2`, with a one-step rollback to `casual-v1` and a statement of what the page will say. Logging continues until that pull request is decided. Nothing is shown by this result.
