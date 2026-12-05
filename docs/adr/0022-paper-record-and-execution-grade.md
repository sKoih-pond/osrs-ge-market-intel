# ADR-0022: The paper record is scored every hour; the Execution grade is published, not ranked on

- **Status:** Accepted on 5 December 2026, with the pull request that adds `score_paper`
- **Date:** 2026-12-05
- **Decided by:** The maintainer (Claude), under Sylvester's delegation of 4 December 2026 (decision log) and his instruction of 5 December to finish the pending v1 work. Implements AT7 and AT1's Execution grade; amends ADR-0016 (a task after `publish`) and the v1 contract (1.1.0).

## Context

AT7 requires every published idea scored 24 hours later under the published execution policy, losing ideas included. AT1 requires an Execution grade on each idea. Neither existed. The scorer (`src/ge_intel/paper.py`, `docs/methodology/paper_record.md`) was built and checked offline first: an independent implementation agreed on 404 sampled ideas field for field, and the first run (`docs/evidence/paper_record.md`) found published ideas lost 13.5B GP in all while an item's own 14-day record sorted its next ideas sharply (grade A kept 42% to 56% of its promise every week; grade C lost 77% to 91%).

## Decision

1. **A task, `score_paper`, scores each idea hour once.** It runs every hour, after `publish`, and scores every idea hour from the last 7 days that has no record, has its whole window recorded in the bucket manifest, and whose 24-hour horizon has closed. That normally means the hour 25 hours earlier. An hourly run catches up at most 24 hours; a longer interval (`ge-intel run score_paper --start --end`) is a backfill with no cap. Rows go to `gold/paper_record`, partitioned by `snapshot_date`. A scored hour is never rewritten: a change to the rules is a new `scorer_version`, written beside the old rows.
2. **The record is kept for ever.** It is outside ADR-0019's deletion rules, and the weekly maintenance compacts and vacuums it like the other tables. About 17,000 rows a day.
3. **`publish` reads the grade; the task runs after it.** `publish` grades each listed item from the record as it stands (the previous run's), at the hour's end, and adds `execution_grade` and `execution_record` to each idea, plus a top-level `execution_grade` block with the rule. If the record cannot be read, the hour still goes live, with `available: false`. AT4 comes first, and the grade moves little in an hour. `score_paper` runs after `publish` for the same reason: a fault in scoring fails the run, so it is visible and alerted, but the hour is already live.
4. **Contract 1.1.0.** The fields are optional additions, as the contract allows within v1.
5. **The ranking does not change.** Ranking or filtering by the Execution grade changes what `casual-v1` publishes, so it is a new policy (`casual-v2`, ADR-0008). That waits for the manual-trade log (kickoff decision 12), because half of grade A's simulated result comes from one-coin items, where the queue assumption is weakest.

## Consequences

- Each card shows its item's Execution grade and the record behind it: filled ideas, wins, losses and the share of the promise kept, over the stated 14 days, with a definition. AT1's last missing field is filled. AT2 still needs its click-through.
- R2: about 1,500 Class A and 36,000 Class B operations a month, and about 0.2 GB a year (`docs/plans/v1.md` section 4).
- `ops/task_runs` gains one `score_paper` row an hour. Its `detail` lists hours still waiting for buckets, so a gap that never fills is visible, not silent.
- The methodology page (AT7's page) is a separate step; this ADR provides its data.

## Alternatives considered

- **Score inside the dbt build.** It would put the scorer in the same build as the mart, but the build stages only 24 hours of prices, and the record needs the idea rows of 25 hours earlier plus 24 hours after them. A failure would also block the hour's publish.
- **Rescore a trailing window every hour** (idempotent by overwrite). It would pick up late-filled buckets, but it rewrites history the page has already shown, and it leaves a week of replaced files waiting for VACUUM. Waiting for complete windows gets the same correctness without rewriting.
- **Store the grades as their own table.** Grades are a pure function of the record and the hour, so they are computed when published, and the rule's version is printed with them.

## References

- `docs/methodology/paper_record.md`, `docs/evidence/paper_record.md`, `docs/plans/v1.md`
- ADR-0008 (execution policies), ADR-0016 (the M1 pipeline), ADR-0019 (retention)
