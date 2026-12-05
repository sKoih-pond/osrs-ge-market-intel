# AT4: the first full 30-day window

**AT4:** over any 30-day window, at least 95% of hours are published within 45 minutes of the hour closing, at a running cost of $0. Scored on 5 December 2026 from `ops/task_runs` (read only), by the same rule as `status.json` (`src/ge_intel/ops.py`, `freshness`): an hour counts as on time when its first successful `publish` (a deploy, not a build) finished within 45 minutes of the hour's end.

## The window

The first hour that went live ended 20 October 2026 02:00 UTC, so the first full window is the 720 hour-ends from 20 October 02:00 to 19 November 01:00 UTC.

| | Hours |
|---|---|
| Due | 720 |
| Published within 45 minutes | 715 (99.3%) |
| Published late | 0 |
| Never published | 5 |

The five hours that never went live:

| Hour ending (UTC) | Cause |
|---|---|
| 20 October 04:00, 05:00, 12:00 | No run recorded them. GitHub's own schedule, then the only clock, ran late or not at all that day (`docs/runbook.md`). `ge-clock` (ADR-0017) has dispatched the runs since 21 October, with GitHub's schedule kept as a second clock. |
| 29 October 09:00, 10:00 | Each hour's snapshot built, but its deploy failed twice (the `:06` and `:26` runs), with Wrangler exiting with status 1. The next hour deployed normally. |

The most recent 30 days, to the hour ending 5 December 02:00 UTC, had 720 of 720 hours on time.

## Cost

| Service | Evidence on 5 December 2026 | Who confirms the bill |
|---|---|---|
| GitHub Actions | The repository is public and the jobs use GitHub-hosted standard runners (`ubuntu-latest`), which are free for public repositories. | Sylvester: the account's billing page |
| Cloudflare R2 | Every hourly run reads its usage before it starts (ADR-0015). On 5 December 03:26 UTC: 9,202 Class A and 97,023 Class B operations this month and 2.571 GB stored, against free tiers of 1M, 10M and 10 GB. | Sylvester: the account's billing page |
| Cloudflare Workers | Static assets and the `ge-clock` Cron Triggers on the free plan. | Sylvester: the account's billing page |

## Result

AT4's availability half passes on the first full window, with 99.3% against the 95% target. The $0 half rests on the evidence above. The pass is complete once Sylvester confirms the two billing pages show nothing owed for the window; the account pages are his (decision log, 4 December 2026).
