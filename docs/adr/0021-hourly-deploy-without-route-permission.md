# ADR-0021: The hourly job deploys a Worker version and never touches routes

- **Status:** Accepted on 2 December 2026, when PR #28 merged
- **Date:** 2026-12-02
- **Decided by:** Proposed by the agent from the 2026-12-02 security review; Sylvester authorised the review's fixes that day ("everything that you can do without my intervention"), and the agent merged PR #28 under that go. Amends ADR-0012 and ADR-0014 (the deploy token's scope); each carries a note.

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
