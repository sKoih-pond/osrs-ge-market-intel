# ADR-0022: The paper record is scored every hour; the Execution grade is published, not ranked on

- **Status:** Accepted on 5 December 2026, with the pull request that adds `score_paper`
- **Date:** 2026-12-05
- **Decided by:** The maintainer (Claude), under Sylvester's delegation of 4 December 2026 (decision log) and his instruction of 5 December to finish the pending v1 work. Implements AT7 and AT1's Execution grade; amends ADR-0016 (a task after `publish`) and the v1 contract (1.1.0).

## Context

AT7 requires every published idea scored 24 hours later under the published execution policy, losing ideas included. AT1 requires an Execution grade on each idea. Neither existed. The scorer (`src/ge_intel/paper.py`, `docs/methodology/paper_record.md`) was built and checked offline first: an independent implementation agreed on 404 sampled ideas field for field, and the first run (`docs/evidence/paper_record.md`) found published ideas lost 13.5B GP in all while an item's own 14-day record sorted its next ideas sharply (grade A kept 42% to 56% of its promise every week; grade C lost 77% to 91%).

## Decision

1. **A task, `score_paper`, scores each idea hour once.** It runs every hour, last in the run. It scores every idea hour from the last 7 days that has no record under the current `scorer_version`, has its whole window recorded in the bucket manifest, and whose 24-hour horizon has closed: normally the hour 25 hours earlier. An hourly run finds idea hours from the run log it has already read (each `build_snapshot` row names its ideas), and scores at most 24 ready hours; hours still waiting for a bucket never hold up ready ones. A longer interval (`ge-intel run score_paper --start --end`) is a backfill: it reads the mart itself and has no cap. Rows go to `gold/paper_record`, partitioned by `snapshot_date`, each with the number of outage buckets in its window (`outage_buckets`), whose thin coverage the rules read as no trades. A scored hour is never rewritten: a change to the rules is a new `scorer_version`, scored beside the old rows, and the grade and the page read only the current version.
2. **The record is kept for ever.** It is outside ADR-0019's deletion rules. It is compacted daily (`compact_daily`), so each closed day is one file and the hourly reads stay small. About 17,000 rows a day.
3. **`publish` reads the grade; the task runs last.** `publish` grades each listed item from the record as it stands (earlier runs'), at the hour's end, and adds `execution_grade` and `execution_record` to each idea, plus a top-level `execution_grade` block with the rule. If the record cannot be read, or does not exist yet, the hour still goes live, with `available: false`. AT4 comes first, and the grade moves little in an hour. `score_paper` runs after every other task for the same reason: a fault in scoring fails the run, so it is visible and alerted, but the hour is already live and the daily and weekly maintenance has run.
4. **Contract 1.1.0.** The fields are optional additions, as the contract allows within v1.
5. **The ranking does not change.** Ranking or filtering by the Execution grade changes what `casual-v1` publishes, so it is a new policy (`casual-v2`, ADR-0008). That waits for the manual-trade log (kickoff decision 12), because half of grade A's simulated result comes from one-coin items, where the queue assumption is weakest.

## Consequences

- Each card shows its item's Execution grade and the record behind it: filled ideas, wins, losses and the share of the promise kept, over the stated 14 days, with a definition. AT1's last missing field is filled. AT2 still needs its click-through.
- R2, measured on a local lake with production's file layout (the pull request's review): finding the hours to score reads about 20 files, scoring one hour about 60 more (its ideas, 25 hours of prices, the manifest), and the grade about 80, so about 160 Class B operations an hour, 115,000 a month (1.2% of the free tier). The first version, which scanned 8 days of the mart and read an uncompacted record, measured about 1,000 an hour. Class A: one write an hour and the tables' log listings. About 0.2 GB a year. The guard's `previous_window` figure confirms the cost from the first day.
- `ops/task_runs` gains one `score_paper` row an hour. Its `detail` lists hours still waiting for buckets, so a gap that never fills is visible, not silent.
- The methodology page, `/ge/methodology/` (AT7), shows the published record: totals, weeks, and every published idea with its outcome, one file a UTC day, so anyone can trace any published idea to its row. A closed day's file never changes, so a deploy uploads only the newest day's; the files grow by about 0.9 MB a day (about 40 MB at 47 days), all rebuilt in the hourly build until step 12 of the plan. `publish` builds it from the record every hour (`paper.json`, `paper/<date>.json`), and a fault reading the record leaves the page saying so while the hour still goes live. That read covers every file of the table: one a day once compacted daily, plus the day's hourly files, at about two reads a file. That is about 100,000 Class B operations a month at today's 47 days (1% of the free tier), growing by about 1,400 a month for each further day of record. A weekly summary table, written by `score_paper`, replaces it before it reaches 2% (step 12 of `docs/plans/v1.md`).

## Alternatives considered

- **Score inside the dbt build.** It would put the scorer in the same build as the mart, but the build stages only 24 hours of prices, and the record needs the idea rows of 25 hours earlier plus 24 hours after them. A failure would also block the hour's publish.
- **Rescore a trailing window every hour** (idempotent by overwrite). It would pick up late-filled buckets, but it rewrites history the page has already shown, and it leaves a week of replaced files waiting for VACUUM. Waiting for complete windows gets the same correctness without rewriting.
- **Store the grades as their own table.** Grades are a pure function of the record and the hour, so they are computed when published, and the rule's version is printed with them.

## References

- `docs/methodology/paper_record.md`, `docs/evidence/paper_record.md`, `docs/plans/v1.md`
- ADR-0008 (execution policies), ADR-0016 (the M1 pipeline), ADR-0019 (retention)
