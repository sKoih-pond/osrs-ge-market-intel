# ADR-0017: The hourly clock is a Cloudflare Cron Trigger, not GitHub's scheduler

- **Status:** Accepted; deployed 2026-10-20 13:29 UTC
- **Date:** 2026-10-20
- **Decided by:** Sylvester (fall back to a Cloudflare cron trigger if re-registering the GitHub schedule failed); amends ADR-0001

> **GitHub's schedule fires after all, late (2026-12-27):** the first `schedule` run of `hourly` came at 11:55:56 UTC on 20 October, 5.6 hours after the cron lines changed (PR #6) and about an hour before this clock was merged. By 13:26 UTC on 24 December GitHub had started 223 `hourly` runs this way, about 3 or 4 a day at irregular, late times: 15 of the latest 200 (20 to 24 December), against 185 dispatched by `ge-clock`. The decision holds and the overlap is harmless, but a second run in the same hour is not empty: `ingest_5m` never skips as complete (ADR-0016, decision 2), so the run still commits its run-log rows.

> **A stopped ge-clock does not silence the watchdog (2026-12-27):** two consequences below say that if ge-clock stops, neither workflow runs, no issue opens and no alert comes. GitHub's schedules start `watchdog` as well as `hourly` (16 of the latest 200 `watchdog` runs, 20 to 24 December, came from `schedule`), and the watchdog uses the workflow's own token, not ge-clock's. With ge-clock stopped, both workflows still run a few times a day, late. A scheduled `hourly` run that ends within 20 minutes of the close of the hour it works on can fail with `missed_hour`, because the hour before it never went live. The watchdog issue can open hours late, rather than never. The decision and the persistent token stand. The M3 alert that depends on neither clock is still worth adding, since GitHub's schedule is late and irregular.

## Context

ADR-0001 made GitHub Actions scheduled workflows the Phase B clock. After `hourly.yml` and `watchdog.yml` reached `main` on 20 October 2026 (02:20 UTC), GitHub fired **no `schedule` event for either workflow**: none in the first four hours, and none in the two hours after the cron lines were changed to make GitHub register the schedule again (sKoih-pond/osrs-ge-market-intel#6). GitHub reported no incident; the repository is public, Actions is enabled, `main` is the default branch, both workflows are `active`, and manual `workflow_dispatch` runs work every time. The repository was created the evening before, which may be why; GitHub does not say.

A clock that never ticks fails AT4 (95% of hours published within 45 minutes) outright. Compute on Actions works, so only the trigger needs replacing.

## Decision

- **ge-clock**, a Cloudflare Worker with two Cron Triggers (`6,26 * * * *` for `hourly.yml`, `13,43 * * * *` for `watchdog.yml`), calls GitHub's `workflow_dispatch` API for the matching workflow on `main`. Code: `clock/src/index.js`; config: `clock/wrangler.jsonc`.
- **No HTTP surface.** No `fetch` handler, no route, `workers_dev: false`, no preview URLs, no bindings. It does not touch R2 or `kohstack.tech`.
- **One secret:** `GITHUB_DISPATCH_TOKEN`, a fine-grained GitHub personal access token (`ge-clock dispatch`) limited to this repository with **Actions: read and write** and nothing else, with **no expiry date** (Sylvester, 2026-10-20). Sylvester creates it and stores it as the repository secret `GH_DISPATCH_TOKEN`; the `deploy-clock` workflow pipes it into the Worker secret, so the value never appears in a file, log or chat.
- **The GitHub schedules stay.** If GitHub starts firing them, the two clocks overlap harmlessly: runs queue on the `ge-intel-lake-writer` concurrency group and a second run in the same hour finds every task complete.
- A dispatch that GitHub refuses throws, so it shows as a failed invocation in the Worker's logs (observability on).
- **Prerequisite found at deploy:** Cloudflare refuses Cron Triggers on an account without a `workers.dev` subdomain (API error 10063), even for a Worker with `workers_dev: false`. Sylvester approved creating it; the account subdomain is `kohstack.workers.dev`. Both `ge-dashboard` and `ge-clock` keep `workers_dev` and preview URLs off (checked through the API after creation), so neither is served there.

## Consequences

- Cost: 96 invocations a day of the free plan's 100,000, 2 of the account's 5 free Cron Triggers, CPU well under the 10 ms limit (the time spent waiting on GitHub does not count). $0.
- The clock now has two dependencies: Cloudflare Cron Triggers and the token.
- **The token does not expire, by choice.** An expiring token would stop the clock on a fixed date with no alert (see the next point), and the scope is narrow. If it leaked, its holder could start, cancel, re-run or disable this repository's workflow runs and delete their logs, but could not read or change code or secrets, deploy, or reach R2 or Cloudflare; the cost guard bounds what extra runs can spend. It exists in two places only: the repository secret `GH_DISPATCH_TOKEN` and ge-clock's Worker secret. On any suspicion of exposure, revoke and replace it (runbook).
- The watchdog shares the clock it watches. If ge-clock stops (token revoked, Worker deleted), neither workflow runs and no issue opens; the page's own staleness warning (AT3) is then the only signal. Accepted for M1; M3 should add an alert that does not depend on either clock.
- ADR-0012's "assets only, no per-request script" still holds for `/ge/`: ge-clock is a separate Worker with no route.
- Phase C (M7) replaces both clocks with Airflow's scheduler; ge-clock is then deleted.

## Alternatives considered

- **Keep waiting for GitHub's scheduler:** no evidence it will start, and every hour waiting is a late hour.
- **The laptop (launchd):** it sleeps, which is why ADR-0001 rejected it.
- **A third-party cron service:** another account and another credential holder, for no gain over Cloudflare, which already hosts the dashboard.
- **Cloudflare Workflows with schedules:** more machinery than one `fetch` per tick needs.

## References

- Cloudflare Cron Triggers: https://developers.cloudflare.com/workers/configuration/cron-triggers/
- Workers limits (Cron Triggers per account, CPU time): https://developers.cloudflare.com/workers/platform/limits/
- GitHub, create a workflow dispatch event: https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event
