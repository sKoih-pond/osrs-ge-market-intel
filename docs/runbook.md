# Runbook (M1)

How the hourly pipeline runs, what can go wrong, and what to do. Decisions behind it: ADR-0001, 0004, 0015 and 0016.

## What runs

| Workflow | When | Does |
|---|---|---|
| `hourly` | `:06` and `:26` every hour, or by hand | Cost guard, then every task in `ge_intel.tasks.REGISTRY` for the newest closed hour: `/mapping` (daily), `/5m` gap-fill, `/latest`, dbt mart, publish, duplicate check (daily), compaction of the bucket manifest, the run log and the paper record (daily), maintenance and retention (weekly, Monday 00:xx UTC; see below), paper scoring, casual-v2's shadow (logged, never shown; see below) |
| `watchdog` | `:13` and `:43` every hour | Reads the public `status.json` and the `hourly` workflow's state; opens one issue labelled `watchdog` when data is over 2 hours old or the schedule is off, and closes it on recovery |
| `ci` | Every pull request and push to `main` | Lint, unit, contract and end-to-end tests, Wrangler dry run; a separate `spark` job runs the batch engines' tests with Java 17 |
| `history` | By hand | The M2 history job on a throwaway runner (ADR-0020): restores the raw Wiki responses from R2, builds `history/`, runs one step, saves new responses; also the read-only PySpark rebuild with parity, and the engine benchmark; see "History (M2)" |
| `deploy-clock` | By hand | Deploys `ge-clock` (ADR-0017), the Cloudflare Worker whose Cron Triggers dispatch `hourly` (`:06`, `:26`) and `watchdog` (`:13`, `:43`) |

Repository settings the workflows read: secrets `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ANALYTICS_TOKEN`, `GH_DISPATCH_TOKEN` (`deploy-clock` only; see "ge-clock: setting up and rotating its token"); variables `CLOUDFLARE_ACCOUNT_ID`, `GE_DEPLOY_ENABLED` (`true` to deploy to `kohstack.tech/ge/`), `GE_GUARD_ACK_RUN_ID` (see below), `GE_SHADOW_CASUAL_V2` (`off` stops casual-v2's shadow; see below), `GE_ANOMALY_FEED` (`off` switches the anomaly feed off; see "Unusual price moves").

## Exit codes

`0` committed success (whatever casual-v2's shadow did: it is fail soft), or a `:06` run that found the hour's last bucket not published yet and left the hour to the `:26` run (its log says `upstream_waiting`; it does not alert, and the `hourly` row in `ops/task_runs` says `waiting`; if that hour then never goes live, the next hour's `:06` run fails with a `missed_hour` line, so the miss still alerts once); `1` a task failed (the log names it, and the rest of the run stops); `2` R2 usage unreadable, run not started; `3` halted by the cost guard, run not started.

## A run failed

1. Open the run's log. Each line is JSON; find `"status": "failed"` and its `error`.
2. Nothing needs undoing. Every task is idempotent and catch-up comes from storage, so the next scheduled run retries and fills any gap. Re-run by hand from the Actions tab (`hourly`, Run workflow) if you do not want to wait.
3. If the same task fails twice in a row, it is not transient. Common causes:
   - `UpstreamIncomplete`: the hour's 5-minute buckets are not all recorded, usually because the Wiki API failed for those buckets. Check `prices.runescape.wiki` responds, then re-run. A run that starts in the first minute of an hour works on the hour before (`tasks.newest_closed_hour`), so a late GitHub schedule no longer fails this way; before 23 October 2026 it could.
   - `ContractViolation`: the published files would break the v1 contract. Nothing was deployed; the page keeps serving the last good data. Fix the code and add a test.
   - `ContractError` from the Wiki client: the API's response shape changed. Do not loosen the parser blindly; read what changed first.

## The cost guard stopped a run (exit 2 or 3)

- **Exit 2, usage unreadable:** the analytics API refused or timed out (it rate-limits after about six heavy queries in five minutes). The next run retries. If it persists, check the `CLOUDFLARE_ANALYTICS_TOKEN` secret.
- **Exit 3, month-to-date operations at 50% of a free allowance:** stop and investigate before anything else runs. Read usage in the Cloudflare dashboard (R2, Metrics). Nothing restarts on its own until the counts reset at the start of next month or the cause is fixed.
- **Exit 3, 6 GB stored:** storage does not reset with the month, so runs stay halted until stored bytes fall below 6 GB. Check the last weekly `maintain` line (retention applied, VACUUM ran) and `storage_gb` in the guard lines; free space by fixing whatever stopped retention or VACUUM, or by a reviewed change to the retention rules (ADR-0019), then let the next run start. The guard warns from 4 GB (`warnings` in its line), well before this.
- **Exit 3, no storage reading for `ge-intel-lake` in the last 7 days:** Cloudflare's analytics returned no storage figure for the project's bucket, so storage is unknown and the guard fails closed. Check R2's Metrics page in the dashboard; runs resume on their own once a reading comes back.
- **Exit 3, previous run over its per-run budget:** the log names the run id and its counts (caps 500 Class A and 5,000 Class B; 1,000 and 15,000 for a run that worked on the weekly maintenance, ADR-0019). Look at that run: what did it do differently (a large catch-up, maintenance, a bug)? When satisfied, set the repository variable `GE_GUARD_ACK_RUN_ID` to that run id. Runs resume on the next slot. The acknowledgement covers that one run only.

## The watchdog opened an issue

- **Data is stale:** look at the latest `hourly` runs. If they are failing, see above. If they are not running at all, check the schedule (next item) and the Actions status page.
- **Schedule disabled (`disabled_inactivity` or `disabled_manually`):** GitHub switches scheduled workflows off after 60 days without repository activity. Re-enable `hourly` (and `watchdog`) in the Actions tab, workflow page, Enable workflow. A commit to `main` resets the 60-day clock.
- The issue closes itself once data is fresh and the schedule is active.

## The schedule never fires

Seen on 20 October 2026: after `hourly.yml` and `watchdog.yml` first landed on `main`, GitHub ran no `schedule` event for either workflow for four hours, with no GitHub incident open and manual runs working. Check with `gh api "repos/sKoih-pond/osrs-ge-market-intel/actions/runs?event=schedule&per_page=1" --jq .total_count`.

1. Keep the data fresh by hand meanwhile: Actions tab, `hourly`, Run workflow (each run catches up every missed bucket).
2. Make GitHub register the schedule again by changing the `cron:` line itself (a different minute is enough) in a pull request and merging it. Changes elsewhere in the repository do not re-register it.
3. On 20 October no `schedule` event came in the two hours after that change, so the clock is now `ge-clock` (ADR-0017). `hourly`'s first `schedule` run came 5.6 hours after the change, and since then GitHub has fired only a few a day, at irregular, late times. The GitHub schedules stay as a second clock.

## ge-clock: setting up and rotating its token

1. Sylvester creates a fine-grained personal access token on GitHub (Settings, Developer settings, Fine-grained tokens): resource owner `sKoih-pond`, repository access **only** `osrs-ge-market-intel`, repository permission **Actions: Read and write** (Metadata read-only comes with it), nothing else. No expiry date: a persistent token is the accepted choice (ADR-0017), so there is no renewal deadline.
2. Store it as the repository secret `GH_DISPATCH_TOKEN` (repository Settings, Secrets and variables, Actions). Never paste it anywhere else.
3. Run the `deploy-clock` workflow (Actions tab). It deploys `ge-clock` and pipes the secret into the Worker, so the value never appears in a log. Cron Triggers need the account's `workers.dev` subdomain to exist (`kohstack.workers.dev`, created 20 October); if Cloudflare answers error 10063, it has been deleted. Neither Worker is served on it: both keep `workers_dev` and preview URLs off.
4. Check: within 20 minutes an `hourly` run with event `workflow_dispatch` appears at `:06` or `:26`. In the Cloudflare dashboard, Workers & Pages, `ge-clock`, Logs, each tick logs `dispatched`.

To replace it (on any suspicion of exposure, or if it is revoked): create a new token with the same settings, replace the repository secret, re-run `deploy-clock`, then delete the old token on GitHub. A revoked token stops both workflows and no watchdog issue opens; the page's staleness warning is the signal (ADR-0017).

## Pausing the pipeline

Disable the `hourly` workflow in the Actions tab. The page keeps serving the last published data, and after 2 hours every page shows the staleness warning (computed in the browser, no deploy needed). The watchdog will open an issue; that is expected. Re-enable the workflow to resume: the first run catches up up to 8 hours of buckets, newest first, and later runs fill the rest, up to 7 days back (ADR-0018).

## A live gap older than 7 days

The scheduler heals the live 5-minute series 7 days back and no further, so a longer outage leaves older buckets missing (the status page's completeness shows them). Filling them is a backfill, started by hand:

1. List them: `ge-intel gaps --start <UTC ISO-8601>`.
2. Disable the `hourly` workflow (one writer at a time).
3. From the laptop, with the R2 keys in the environment: `ge-intel run ingest_5m --start <UTC> --end <UTC>`. Each run fetches at most 96 buckets, newest first; repeat until `gaps` reports none.
4. Re-enable `hourly`.

## Storage and retention (ADR-0019)

Stored bytes are in every run's `guard` line (`storage_gb`). The weekly `maintain` task (Monday 00:xx UTC) logs, in its `task_finished` line and in `ops/task_runs`:
- `tables`: each table's live files and bytes after compaction (from the Delta log; replaced files and checkpoints are not counted, so the bucket total is larger);
- `retention`: for each rule, whether it is on (`applied`) and what is in scope: days, files, bytes and rows. While a rule is off, that is what it would remove.

Expected around the first weekly runs: a step **up** after compaction (26 October: the compacted copies sit beside the hourly files) and the take-back a week later (2 November), when VACUUM deletes the replaced files.

**The weekly maintenance may take more than one run.** A run starts no new task, and the table maintenance no new step (a table's compaction or its VACUUM), after 7 minutes (`tasks.RUN_BUDGET`), so the 12-minute step does not kill it unless a single step takes more than about 4 minutes. When time runs out, `maintain`'s `task_finished` line says `status: partial` and lists the tables left in `deferred`, a half-done table first with `stopped_after: compact`; the next run carries on (the :26 run has most of its budget free). The run's own line says `tasks_deferred` for any task it did not start. Neither is a failure. Each table logs `compact_s`, `vacuum_s` and `seconds`; a step near 4 minutes risks the step timeout and needs a look. Retention runs before the first time check (seconds, about a minute on a month's rewrite).

**Daily compaction of the bucket manifest, the run log and the paper record** (`compact_daily`, `maintain.DAILY_TABLES`; ADR-0019 amendment of 3 November, and ADR-0022 for the paper record since 5 December). Each gains one small file per commit and is read every hour. The manifest and the run log have no partitions, so a week of them took 163 and 365 seconds in one step each; daily, a day's files take about a minute for the run log and under half a minute for the manifest. Its `task_finished` line has the same per-table fields. A pause leaves nothing to catch up: nothing writes to these tables while `hourly` is off or the guard halts it. A backlog builds only when runs keep committing without finishing `compact_daily` (an earlier task failing in every run, or `compact_daily` in `tasks_deferred` run after run), and the first run that reaches it compacts the backlog in one step, which the time budget cannot split. If `compact_daily`'s last `task_finished` line with `status: success` is more than about four days old while `hourly` kept running, disable `hourly`, run `ge-intel run compact_daily --start <yesterday>T00:00:00Z --end <today>T00:00:00Z` from the laptop with the R2 keys, then re-enable `hourly` (one writer per table).

**All four rules are on** since 24 October 2026 (ADR-0019 accepted; `RETENTION = PROPOSED`, `CHECKPOINT_EVERY = 10`). The first run to apply them is Monday 26 October; the first rows are deleted by the run of Monday 23 November (days before 24 October), and October's 5-minute month is rewritten by the run of 9 November. **Changing a rule** (Sylvester's decision):
1. In a pull request that updates ADR-0019, set `RETENTION` in `src/ge_intel/maintain.py` to a `Retention` with only the chosen rules (or `KEEP_ALL`), or `CHECKPOINT_EVERY` in `src/ge_intel/lake.py`. Merge.
2. The next Monday run applies the rules; its `retention` block shows rows deleted and files rewritten. The run after it logs that run's operations in `previous_window` (caps 1,000 Class A, 15,000 Class B for a run that worked on the maintenance).
3. Storage falls at the following Monday's VACUUM, not at once.

**Undoing:** set the rule back. Rows a rule deleted can still be read from the previous table version (Delta time travel) until the VACUUM a week later deletes the files; after that they are gone. The zstd rewrite of a month changes no rows.

**Forced rebuilds of old hours are refused** (ADR-0019 amendment of 12 November 2026). `ge-intel run build_snapshot --force`, or an `hourly` dispatch with `end` set to an hour before the newest closed hour and `force` on, stops with `RebuildRefused` when that hour's /latest rows are gone (rule B1 drops them after 30 days) or the hour already holds idea rows. Why: /latest has no timestamp parameter, so a rebuild without it has no minutes since the last trade and silently regrades the hour, and the idea rows are the paper record (AT7), kept for ever while the hour's other rows go (rule A1). A refused dispatch shows as a red run whose last line says `failed_task: build_snapshot`; nothing is written to gold or published, and the task's row in `ops/task_runs` gives the reason. The newest closed hour, as fixed when the run starts, still rebuilds with `force` as before, and an old hour with its /latest kept and no idea rows (a build that failed at the time) still builds. There is no override: regrading an old hour is a new grade or policy version, written beside its rows in a reviewed pull request. The check runs only with `force`: an old hour that `ops/task_runs` does not record as complete (a run killed after the build wrote it) is built again without it, so do not dispatch `end` for an hour older than 30 days.

**After a pause of more than five weeks** with rule A on, older mart days keep their full rows until one wider run: disable `hourly`, then from the laptop with the R2 keys, `ge-intel run maintain --start <UTC: the oldest mart day still in full, plus 30 days> --end <the latest Monday>`, then re-enable `hourly`. The other rules catch up by themselves.

## History (M2)

The history job (`ge-intel history`, ADR-0018, `docs/plans/M2.md`) writes only the `history/` tables. Downloads, Wiki requests and the upload are Sylvester's to start, or an agent's he has asked to run it (ADR-0020); the note in the Wiki's Discord channel comes before the first Wiki request either way. It runs on a GitHub runner, so the MacBook needs no disk:

1. Actions tab, `history`, Run workflow (an agent dispatches the same workflow through the API). Pick the step: `plan` (a dry run of everything; downloads nothing), `build` (download and build only), `check-1h`, `fill` (optional `limit`), `check-and-fill` (both, in one run) or `upload`. `dry_run` is on by default: turn it off to send the Wiki requests or write to R2. An agent reports each run's outcome and stops where a person would: a quarantined month or a revision.
2. Each run restores the raw Wiki responses from R2 (`history pull`), takes the Kaggle dump from the Actions cache (or downloads and caches it), builds `history/` on the runner, runs the step, and saves any new responses to `history/raw_wiki` (`history push`, also when the step stopped partway). Runs queue one at a time (`ge-intel-history-writer`) and never wait on `hourly`.
3. **Time the upload clear of the hourly runs.** The cost guard counts every R2 operation on the bucket during the previous hourly run's window, whoever made it, and blocks the next hourly run if that passes one run's caps (500 Class A); a full upload is about 690 Class A. Start `upload` at about :28, just after the :26 run: its upload step begins about 8 minutes later and has until :05. The first full upload (65 months, 1.35 GB) took 21.5 minutes, so a full upload fits that gap with a few minutes to spare. If it overlaps anyway, the next hourly run stops with exit 3 naming the run; review it, then set `GE_GUARD_ACK_RUN_ID` (see "The cost guard stopped a run"). A repeat upload writes only months that are new or changed in R2's `history/months` (a month validated since, for example), so it costs a fraction of the first.

4. **`reprocess` and `benchmark` only read** (ADR-0011, amended). `reprocess` rebuilds `history/prices_1h` with PySpark from the same inputs on the runner and runs `ge-intel history parity --r2-files`: the PySpark build against this run's DuckDB build, and both against R2's Delta log, the months manifest and a copy of R2's files (about one GET per file, about 80 Class B in all). It exits 1 when the builds are not equivalent; a price one rounding step apart is reported, not failed. `benchmark` times the same job in DuckDB, Polars and PySpark, three times each. Both keep their reports as a run artifact (`evidence-...`, counts and timings only). Start them at about :28 too, so the pull and the R2 reads land outside an hourly run's window.

5. **`airflow` runs the history DAG** (ADR-0004, amended): Airflow 3.3.2 with Postgres on the runner, `ge_history_reprocess` over all 68 months (download, pull, then per month the DuckDB build, the PySpark build and their parity, then the counts against R2), triggered twice; the second run finds every month recorded complete and skips it. The job keeps both runs, their task instances, the grid view and the tasks' run records as its artifact. On a laptop: `orchestration/ci/run_airflow.sh` expects a runner (Postgres, `RUNNER_TEMP`); `airflow standalone` with the same `GE_*` settings works for a few months.

On a laptop instead: the same commands from the repository root, `history pull` first and `history push` last, with the R2 keys (and, for `push` and `upload`, the analytics token) in the environment. Files live under `GE_HISTORY_DIR` (default `data/history`, git-ignored); delete them after a run if disk is short, since everything is restored or rebuilt. Exit code 4: a step's inputs are not ready; the log says which.

- **A month is quarantined** (`build` or `check-1h` reports it; details in `history/months.check_detail`): it stays out of R2. Look at the mismatching items before deciding on a fallback (plan, section 5.1).
- **`RevisionFound`:** two different Wiki bodies are stored for one bucket (under `data/history/bronze/`, and in `history/raw_wiki` once pushed). Compare them and decide which stands; removing the other from `history/raw_wiki` is a delete in R2, so it is Sylvester's call. Then `build` again.
- **`PinMismatch`:** a downloaded or local file differs from its pin. Do not edit the pin to make it pass; a changed file is a new source. On a runner, a cached dump that fails its pin also stops the run: delete the `kaggle-osrs-ge-5m-v1` entry (Actions tab, Caches) and run again.
- **The download fails with HTTP 401 or 403** on a runner: Kaggle wants a login from that address. Add a Kaggle API token as repository secrets and basic authentication in `kaggle.download` (ADR-0020), or run `download` and `build` on the laptop.

## Deploying and rolling back the page

- **Hourly deploys** (ADR-0021): `publish` runs `wrangler versions upload`, then `wrangler versions deploy <that version id>@100`. Neither writes routes, so `CLOUDFLARE_API_TOKEN` needs no zone permission (no Workers Routes: Edit). The log shows `Worker Version ID:` and `Deployed ge-dashboard version <id> at 100%`.
- **First deploy, a re-created Worker, a route change, or after editing the Worker in the dashboard:** from a machine with a credential that can edit routes on `kohstack.tech` (the hourly token cannot), run `npx --prefix site wrangler deploy --config site/wrangler.jsonc`. It applies everything in `site/wrangler.jsonc` (assets only, four routes on `kohstack.tech/ge` and `www.kohstack.tech/ge`, `404-page` mode, `workers_dev` and preview URLs off). `versions upload` refuses a Worker that does not exist yet. Then set `GE_DEPLOY_ENABLED` to `true`; the next `hourly` run deploys a new version.
- **Stop deploying** without stopping ingestion: set `GE_DEPLOY_ENABLED` to anything else. Publishes are then recorded as `built`, not `success`, so the freshness figure stays honest.
- **Roll back:** from a machine with the deploy token, `npx --prefix site wrangler deployments list --config site/wrangler.jsonc`, then `npx --prefix site wrangler rollback <version-id> --config site/wrangler.jsonc` (about 6 seconds, measured in S2). The next hourly deploy rolls forward again, so set `GE_DEPLOY_ENABLED` off first if the problem is in the code.

## Running locally

```bash
.venv/bin/uv sync --locked --extra dev
.venv/bin/uv run pytest
```

A local run against a local lake, no credentials needed (writes to `data/lake`, builds `site/dist`):

```bash
GE_LAKE_ROOT=data/lake .venv/bin/uv run ge-intel hourly --skip-guard
```

Against the real lake, read the R2 key and secret from the Keychain into the command's environment (never into a file), set `CLOUDFLARE_ACCOUNT_ID`, and use `ge-intel run <task> --start ... --end ...`. `ge-intel hourly` against R2 requires the analytics token, which lives only in GitHub; check usage first through the Cloudflare dashboard when running tasks by hand.

## Paper record (ADR-0022)

`score_paper` runs after every other task that can fail the run (only casual-v2's fail-soft shadow follows it) and scores, once, each idea hour whose 24-hour horizon has closed and whose buckets are all recorded: normally the hour 25 hours back. Its `task_finished` line gives `hours_scored`, `ideas_scored`, `waiting` (the hours still missing a bucket) and `deferred` (ready hours past the 24-hour catch-up cap, scored by the next runs). An hour that stays in `waiting` for more than a day has a gap the 5-minute gap-fill has not healed: check `ge-intel gaps`. A failure here fails the run (so it alerts), but the hour has already gone live and the maintenance has run. An hourly run finds idea hours in the run log; an hour whose `build_snapshot` row was lost is scored only by a backfill. `publish` then shows the grade from the record as it stood. If the record cannot be read, the page says the grade is unavailable and the log has an `execution_grade_unavailable` line.

- **Backfill** (one writer per table: only before the task is live, or with `hourly` disabled): `ge-intel run score_paper --start <first idea hour + 25 h> --end <a closed hour>`. An interval longer than an hour has no 24-hour cap.
- **Never rewrite scored rows.** A rule change is a new `scorer_version` in `src/ge_intel/paper.py`, written beside the old rows in a reviewed pull request.
- **Locally, read only:** `ge-intel paper pull`, `score` and `picks` (`docs/evidence/paper_record.md`). A sent sheet is back-tested with `ge-intel paper backtest-pull` and `backtest` (`docs/methodology/sheet_backtest.md`).

## casual-v2's shadow week (ADR-0010)

`shadow_casual_v2` runs after `score_paper` in every run. It scores the hour just published with the frozen `casual-v2` model (`src/ge_intel/models/casual-v2.json`) and appends the scores to `gold/shadow_scores`, one row per published idea. Nothing it computes reaches the page. The week and its checks are fixed in `docs/registrations/casual-v2-shadow.md`.

- **It cannot fail the run.** Any fault inside the task is caught: the log has a `shadow_unavailable` line with the error, the task's row says `success` with `unavailable` in its `detail`, and the exit code, `status.json`, the on-time record and the watchdog are as they would be without it. A missed hour counts against the shadow's own operations check, nothing else. Its `task_finished` line gives `logged` (rows written) or `reason: already logged`.
- **Off switch, which is also the one-step rollback:** set the repository variable `GE_SHADOW_CASUAL_V2` to `off` (Settings, Secrets and variables, Actions, Variables). The next run skips the task (`skipped` in its line) with no code change and no deploy. Nothing is shown and no other task reads or tidies the shadow's table, so off is exactly the pipeline without the shadow. Delete the variable, or set it to anything else, to turn it back on. Hours while it is off are not logged, and they count against the week.
- **Cost**, measured on a local lake with production's file layout and a week of the shadow's own commits (`docs/research/probes/shadow_r2_cost.py`):
  - **per run:** 16 Class A (19 in the one run in ten whose commit is a tenth version and writes a checkpoint), and 324 Class B on Monday 02:00 after the compaction, 536 on Thursday 13:00, rising to 763 at Sunday 23:00. The rise comes from hourly files of `silver/prices_5m` and the mart building up until the Monday compaction. A run that finds the hour already logged costs 2 Class A and about 20 Class B. The `:26` run of an hour the `:06` run finished skips the task, so about 744 runs a month do the work.
  - **per month:** about 12,100 Class A (1.2% of the free tier) and, on the week's average of about 520 a run, 390,000 Class B (3.9%). Every run costing as much as the Sunday-night one would be 568,000 (5.7%).
  - A run stays far inside the caps of 500 and 5,000. If the weekly maintenance is left unfinished, a Monday run sees eight days of hourly files and costs a little more than the Sunday one.
- **Time:** about 7 seconds locally (one of them starting the child process); in production probably tens of seconds to about a minute and a half, as `score_paper`'s reads take about 45 seconds. It starts only if the run's 7-minute budget is not used up, like every task, and only the runs for the hour it scores (normally `:06` and `:26`) try it: an hour they all put off is not logged, and it counts against the week. That happened to the snapshot of 00:00 UTC on Monday 21 December 2026: the 00:06 run reached the budget after the publish and the daily tasks, and the 00:26 run after `compact_daily`, the weekly maintenance (5.1 minutes) and `score_paper`. Against R2 it runs in a child process that is stopped after 3 minutes, or 2 minutes past the run's budget if that comes first (`shadow.LIMIT`, `shadow.PAST_BUDGET`): the step's 12-minute timeout would kill the run before it records anything, its publish included, and a slow store answering every request still adds up (275 seconds a run per second of delay per request, measured). With half a second or two seconds added to every request and a 20-second limit, the task was stopped at 20.0 seconds and logged `shadow_unavailable` with a `TimeoutError`. Each request also gives up within about a minute (`shadow.R2_LIMITS`).
- **The table is never deleted**, like the paper record, and never compacted: the maintenance leaves it alone, so a fault in it cannot fail `maintain` and the run, switched on or off. It gains one small file an hour; the task reads only its own day's files, and every tenth commit writes a checkpoint. A child process stopped mid-write can leave a data file no commit lists, which is harmless (a few kilobytes). A logged hour is never rewritten: a re-run of the hour (`:26`, or `--force`) finds it logged and writes nothing.
- **Checking it:** the parity probe `docs/research/probes/shadow_parity.py` scores hours twice, with `src/ge_intel/shadow.py` and with the gate probe's own tables, and compares.

## Unusual price moves (AT6)

`publish` builds `anomalies.json` before it deploys (`src/ge_intel/anomaly_feed.py`). It reads 193 hours of `silver/prices_5m` and the mart's Data grades for the hours before today's partition. Against R2 it runs in a spawned child process, stopped after 90 seconds, or at the run's budget if that comes first, so the deploy after it keeps its time. Any fault, a timeout or a document the schema rejects publishes the feed as unavailable, logs an `anomaly_feed_unavailable` line with the reason, and the hour still goes live. The `publish` row in the run log records `anomaly_feed` (`published` or the reason) and `anomaly_feed_seconds`. The cost and time below were measured on the first live runs, 20 to 22 December, against the laptop's estimates.

- **Switch it off** without a code change: set the repository variable `GE_ANOMALY_FEED` to `off`. The page then says the moves are switched off for now. Delete the variable (or set anything else) to switch it back on from the next run.
- **Cost:** 58 to 452 Class B and 4 Class A (listings) a run: 36 to 352 for the prices and 22 to 100 for the grades, rising through the week until Monday's compaction. That is at most 3.4% of the free Class B tier a month and 0.3% of Class A, inside the per-run caps (`docs/research/probes/anomaly_r2_cost.py`; plan section 4). The cost guard counts them like any other read. Before the merge the worst case against the caps was estimated at about 203 of 500 Class A and 3,342 of 5,000 Class B: the heaviest of 150 runs from 17 to 20 December (a 00:06 run with the daily compaction, 180 and 2,127 by the guard's `previous_window`) plus this feed's highest (4 and 452) and the casual-v2 shadow's (19 and 763). Measured from 20 December 07:06 to 22 December 14:26 UTC, with both running: the heaviest run was Sunday 20 December's 23:06, at 115 Class A and 2,754 Class B (55% of the cap). The runs either side of the merge, 06:06 and 07:06 on 20 December, went from 1,824 to 2,220 Class B, about 400 more, inside the probe's 58 to 452. The most Class A was 262, in Monday's 00:26 maintenance run, whose caps are 1,000 and 15,000. These highs come from one weekend only: read `previous_window` again after later Sunday nights. Longer runs make the guard's "ended under 6 minutes ago; counts may be low" warning more common (9 times in those runs, against 4 in the 106 runs of the two days before), so a few windows read low; the 2,754 was not one of them.
- **Time and memory:** on the runner, 17 to 53 seconds in the child (spawning it, the reads and the scan; median 29, p90 44) over the 56 hours published from 20 December 07:00 to 22 December 14:00 UTC. That is 2 to 4 times the 10 to 12 seconds measured on a laptop over production's file layout, before review round 3 (which left the reads unchanged and added the duplicate check, under 1 second). The time follows the week's file count: the slowest so far, 53 seconds, was Monday 21 December's 00:06 run, the last before the weekly compaction; after it about 20 seconds, rising to about 30 by Tuesday. That is 59% of the 90-second limit, from one weekend only: read `anomaly_feed_seconds` on later Sunday nights and Monday 00:06 runs. The deploy waits for the feed, so `publish` took a median of 105 seconds (80 in the two days before) and at most 147. The 00:06 runs of Monday 21 and Tuesday 22 December, which also run the daily tasks, reached the run's 7-minute budget (`tasks.RUN_BUDGET`) and logged `tasks_deferred` for `maintain`, `score_paper` and `shadow_casual_v2` (on the Monday `publish` took 147 seconds, `check_duplicates` 20 and `compact_daily` 103). The list names every task left when the budget ran out, due or not. The 00:26 runs did the tasks still due but one: Monday's ran `compact_daily`, the weekly maintenance and `score_paper`, then put the shadow off again, so the shadow's hour of 00:00 UTC on 21 December was not logged (see "casual-v2's shadow week"). Peak memory, 1.7 GB, is still the laptop's figure; the run log does not record the runner's.
- **Unavailable with "duplicate price rows"** in the `anomaly_feed_unavailable` line: the feed refuses to scan a window where an item and bucket has two rows, since the scan would count it as two trades. `ge-intel run check_duplicates` for the days in the window (see "Useful commands") names the rows but does not remove them; removing them is a repair of `silver/prices_5m` done by hand. The feed comes back by itself the hour after the rows are clean. On the sealed copy of 12 to 19 December no window had a duplicate, and the check took under 1 second.
- **A move looks wrong on the page:** read its evidence lines, then check the hour's buckets in `status.json` and the item's Data grade on the screener. A data fault shown as a move breaks AT6: switch the feed off, add the case as an injected-fault test in `tests/test_anomaly_feed.py`, and fix the rule in a new detector version.

## Useful commands

- `ge-intel gaps`: how many 5-minute buckets are missing since the first recorded bucket.
- `ge-intel tasks`: the registry, as JSON.
- `ge-intel run check_duplicates --start <day> --end <next day>`: re-check one day's partition for duplicate (item, bucket) rows.
