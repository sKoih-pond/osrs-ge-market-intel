# ADR-0021: The hourly job deploys a Worker version and never touches routes

- **Status:** Accepted on 2 December 2026, when PR #28 merged
- **Date:** 2026-12-02
- **Decided by:** Proposed by the agent from the 2026-12-02 security review; Sylvester authorised the review's fixes that day ("everything that you can do without my intervention"), and the agent merged PR #28 under that go. Amends ADR-0012 and ADR-0014 (the deploy token's scope); each carries a note.

> **A failed deploy is tried again in the run (2026-12-31):** when `wrangler versions deploy` fails or times out after a good upload, `publish` deploys the same version id again 10 s and then 30 s after the try before it failed, and stops 120 s after the first failure or at the run's budget (`tasks.RUN_BUDGET`), whichever comes first. Each try writes a `deploy_attempt` log line; if none works, the run fails with the first error, as before, and the `:26` run is still the backstop. Three deploys failed after a good upload on 28 and 29 December 2026 (Cloudflare error 100146 twice, a network "fetch failed" once), and each of those hours went live only from its `:26` run. This reverses finding O7 of the codebase audit of 24 to 28 December 2026, which kept the `:26` run as the only retry: failures were rare, and a retry would spend the run budget that `score_paper` and the shadow need. Failures are no longer rare, and the cost is gone: in an hour whose deploy fails, those tasks wait for the `:26` run anyway, as a run stops at its first failed task, and the retries never pass the budget. On the client side, repeating a deploy is harmless: Wrangler sends the request `wrangler rollback` sends, with no check of what is live, so a deploy that Cloudflare took before reporting an error would show twice in `wrangler deployments list`. Two points are untested: how Cloudflare treats a second deployment of the version it already serves, and whether a retry 10 to about 40 seconds later clears error 100146. Either way a retry that fails leaves the hour to the `:26` run, as before, and the `deploy_attempt` lines of the first real failure will show which holds.

## Context

`publish` ran `wrangler deploy --config site/wrangler.jsonc` every hour. That command also writes the Worker's four routes on `kohstack.tech`, so the `CLOUDFLARE_API_TOKEN` secret had to hold the zone permission Workers Routes: Edit (ADR-0012, 0014). The token reaches the whole Python pipeline of the hourly job in a public repository. If it leaked, its holder could point any path on `kohstack.tech` at a Worker of their own.

The data changes every hour; `site/wrangler.jsonc` and its routes have not changed since they were added on 20 October 2026 (PR #4).

## Decision

- `publish` deploys in two steps with the pinned Wrangler (4.150.0): `wrangler versions upload --config site/wrangler.jsonc`, then `wrangler versions deploy <that version id>@100 --yes`. The version id comes from Wrangler's output file (`WRANGLER_OUTPUT_FILE_PATH`), not from "the latest version": a bare `versions deploy --yes` selects no version and fails, and an explicit id never deploys someone else's upload.
- Both commands call only account-level Workers Scripts endpoints (version upload, asset upload, deployments, script settings), so the deploy token needs no zone permission. Routes, `workers_dev` and preview URLs stay as the last full deploy set them.
- `site/wrangler.jsonc` keeps its `routes`: `versions upload` ignores them (its dry run passes with them), and a manual `wrangler deploy` still declares them.
- CI dry-runs both `deploy` and `versions upload` on the config.

## Consequences

- Once the token loses Workers Routes: Edit, a route change, a deleted and re-created Worker, or any first deploy needs a manual `wrangler deploy` from a credential that can edit routes (`versions upload` refuses a Worker that does not exist yet).
- The hourly job no longer re-asserts `workers_dev: false` and `preview_urls: false` every hour; a change made in the dashboard stays until the next manual deploy.
- A publish is still `success` only after the deploy returns (ADR-0016, decision 17); rollback is unchanged (`wrangler rollback`).

## Alternatives considered

- **Keep `wrangler deploy`:** keeps a zone-write credential in the hourly job.
- **A second, route-capable token used only by a manual deploy workflow:** possible if routes start changing often; while they do not, no zone-write credential needs to live in GitHub at all.
- **`versions deploy --yes` without an id:** fails in 4.150.0, as above.

## References

- Wrangler 4.150.0 `versions upload` and `versions deploy`: `--help`, and the source in `site/node_modules/wrangler` (`uploadWorkerVersion`, `versionsDeployHandler`, `triggersDeploy`).
