"""The task registry and the Phase B scheduler (ADR-0004).

The registry is the single list of tasks, their upstream tasks and their cadence. The
`hourly` entry point (GitHub Actions now) and the Airflow DAGs (Phase C) both read it; each
task runs through `run_task`, which skips an interval already recorded as complete, times
the task and queues its `ops.task_runs` row.
"""

from __future__ import annotations

import json
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ge_intel import ingest, maintain, ops, paper, publish, shadow, wiki
from ge_intel.build import UpstreamIncomplete, build_snapshot, refuse_old_rebuild
from ge_intel.ingest import Context
from ge_intel.timegrid import DAY, HOUR, floor, iso, parse_utc

# How far back the scheduler heals the live 5-minute series by itself (ADR-0018): 2,016
# buckets, cleared in about 11 hours at 96 a run and two runs an hour. An older gap is a
# backfill, which a person starts (`ge-intel run ingest_5m --start --end`); history before
# go-live lives in its own tables and never reaches this manifest.
LIVE_GAP_WINDOW = timedelta(days=7)
# A run starts no new task, and the table maintenance no new step (a table's compaction or its
# VACUUM), once this long has passed since the run began. The `ge-intel hourly` step times out
# at 12 minutes (hourly.yml) and the cost guard runs for about a minute first, which leaves
# about 4 minutes for the last step and the run's record. A run the step timeout kills records
# nothing, so the next run's guard cannot count its operations: the first full weekly
# maintenance (26 October 2026) needed about 12 minutes and was killed that way. Work left over
# continues in the next run; `compact_daily` keeps the slowest step to about a minute.
RUN_BUDGET = timedelta(minutes=7)
# The :06 run can find the hour's last 5-minute bucket not published yet (six times since go-live,
# three on 24 November 2026), and the :26 run then publishes well inside the 45-minute deadline.
# In a run that starts within this long of the hour's end, that wait ends the run as `waiting`,
# exit 0, so it does not alert; in a later run, it is a failure as before. The run that starts
# in this first slot also names the hours that never went live (`missed_hours`).
FIRST_SLOT_GRACE = timedelta(minutes=20)


@dataclass(frozen=True)
class Task:
    name: str
    fn: Callable[[Context, datetime, datetime], dict]
    upstream: tuple[str, ...]
    cadence: str  # gap-fill | hourly | daily | weekly
    writes: tuple[str, ...]
    skip_if_complete: bool = True
    # Runs before a forced run of an interval that ends before the newest closed hour, and
    # raises to refuse it. Never runs for an unforced task or for the newest closed hour.
    refuse_old: Callable[[Context, datetime, datetime], None] | None = None


REGISTRY: dict[str, Task] = {
    t.name: t
    for t in (
        Task("ingest_mapping", ingest.ingest_mapping, (), "daily", (ingest.ITEMS,)),
        Task(
            "ingest_5m",
            ingest.ingest_5m,
            (),
            "gap-fill",
            (ingest.PRICES, ingest.BUCKETS),
            skip_if_complete=False,  # completeness comes from the bucket manifest
        ),
        Task("ingest_latest", ingest.ingest_latest, (), "hourly", (ingest.LATEST,)),
        Task(
            "build_snapshot",
            build_snapshot,
            ("ingest_mapping", "ingest_5m", "ingest_latest"),
            "hourly",
            ("gold/market_snapshot",),
            refuse_old=refuse_old_rebuild,  # ADR-0019 amendment of 12 November 2026
        ),
        Task("publish", publish.publish, ("build_snapshot",), "hourly", ()),
        Task("check_duplicates", maintain.check_duplicates, ("ingest_5m",), "daily", ()),
        Task(
            "compact_daily",
            maintain.compact_daily,
            ("publish", "check_duplicates"),
            "daily",
            maintain.DAILY_TABLES,
        ),
        Task("maintain", maintain.maintain, ("publish", "check_duplicates"), "weekly", ()),
        # Last of the tasks that can fail the run: a fault here never holds up the hour going
        # live (AT4) or the maintenance. The page reads the grade from the record earlier runs
        # wrote (ADR-0022).
        Task("score_paper", paper.score_paper, ("ingest_5m", "publish"), "hourly", (paper.RECORD,)),
        # casual-v2's shadow week (ADR-0010): after score_paper, whose newest scored hour is part
        # of the record at the hour. Fail soft: it never fails the run or touches the page.
        Task(
            "shadow_casual_v2",
            shadow.shadow_casual_v2,
            ("publish", "score_paper"),
            "hourly",
            (shadow.TABLE,),
        ),
    )
}


def log(event: str, **fields) -> None:
    print(json.dumps({"event": event, "at": iso(datetime.now(UTC)), **fields}, default=str))
    sys.stdout.flush()


def run_task(
    ctx: Context,
    name: str,
    start: datetime,
    end: datetime,
    *,
    force: bool,
    rows: list,
    registry: dict[str, Task] = REGISTRY,
    newest: datetime | None = None,
) -> dict:
    """`newest`: the run's newest closed hour, fixed when the run started (`hourly`); a forced
    task of an hour before it is checked by `task.refuse_old`. Without it, the clock now."""
    task = registry[name]
    if end <= start:
        raise ValueError(f"empty interval {iso(start)} to {iso(end)}")
    if (
        task.skip_if_complete
        and not force
        and ops.is_complete(ctx.lake, ctx.cache, name, start, end)
    ):
        log("task_skipped", task=name, start=iso(start), end=iso(end), reason="already complete")
        return {"status": "complete"}
    started = datetime.now(UTC)
    t0 = time.monotonic()
    log("task_started", task=name, start=iso(start), end=iso(end))
    status, detail = "success", {}
    try:
        if force and task.refuse_old and end < (newest or newest_closed_hour(ctx.now())):
            task.refuse_old(ctx, start, end)
        detail = task.fn(ctx, start, end) or {}
        status = detail.pop("status", "success")
        return {"status": status, **detail}
    except BaseException as exc:  # a panic inside delta-rs is not an Exception (pyo3)
        status, detail = "failed", {"error": f"{type(exc).__name__}: {exc}"}
        raise
    finally:
        detail["duration_s"] = round(time.monotonic() - t0, 2)
        log("task_finished", task=name, status=status, **detail)
        rows.append(
            {
                "run_id": ctx.run_id,
                "task": name,
                "interval_start": start,
                "interval_end": end,
                "started_at": started,
                "finished_at": datetime.now(UTC),
                "status": status,
                "detail": detail,
                "code_version": ops.code_version(),
                "orchestrator": ops.orchestrator(),
            }
        )


def newest_closed_hour(now: datetime) -> datetime:
    """The end of the newest hour whose last 5-minute bucket counts as published, by the same
    rule the gap-fill uses (`wiki.bucket_is_closed`). A run that starts in the first minute of
    an hour (a GitHub schedule fired 33 minutes late, at 17:00:16 on 23 October 2026) works on
    the hour before instead of failing on an hour it cannot complete yet."""
    return floor(now - wiki.PUBLICATION_DELAY, HOUR)


def interval_for(ctx: Context, task: Task, end_hour: datetime) -> tuple[datetime, datetime]:
    """The interval the scheduler gives a task for the run whose newest closed hour ends at
    `end_hour`."""
    if task.cadence == "hourly":
        return end_hour - HOUR, end_hour
    if task.cadence == "daily":
        day = floor(end_hour, DAY)
        return day - DAY, day
    if task.cadence == "weekly":
        monday = floor(end_hour, DAY) - timedelta(days=end_hour.weekday())
        return monday - timedelta(days=7), monday
    if task.cadence == "gap-fill":
        # Everything since the first recorded bucket (the trailing day on a fresh lake, so the
        # first snapshot has its full 24-hour window), but never more than LIVE_GAP_WINDOW back.
        first = ingest.first_bucket(ctx)
        start = end_hour - timedelta(hours=24)
        if first is not None:
            start = min(first, start)
        return max(start, end_hour - LIVE_GAP_WINDOW), end_hour
    raise ValueError(task.cadence)


def first_slot(ctx: Context, end_hour: datetime) -> bool:
    """The run is in its hour's first slot: up to `FIRST_SLOT_GRACE` after the hour closed (never
    before it, as a dispatch with `end` set to an hour not closed yet would be)."""
    return timedelta(0) <= ctx.now() - end_hour < FIRST_SLOT_GRACE


def missed_hours(ctx: Context, end_hour: datetime) -> tuple[datetime | None, list[datetime]]:
    """The last hour checked, and the hours that never went live (AT4).

    Checks every hour from go-live on whose deadline has passed, after the last hour an earlier
    run checked (its `hourly` row's `checked_through`) and up to the hour before `end_hour`: an
    hour lost while the cost guard stopped runs, or while none ran in a first slot, is still
    named, and named once. With no earlier check, only the hour before. It reads the run log the
    cost guard already read (`ops.runs`), so nothing more from storage."""
    rows = ops.runs(ctx.lake, ctx.cache)
    published = ops.first_publish_times([r for r in rows if r["task"] == "publish"])
    checks = [json.loads(r["detail"] or "{}") for r in rows if r["task"] == "hourly"]
    after = max(
        (parse_utc(c["checked_through"]) for c in checks if c.get("checked_through")),
        default=end_hour - 2 * HOUR,
    )
    due = ops.due_hour_ends(min(published, default=None), ctx.now(), after, end_hour - HOUR)
    return (due[-1] if due else None), [h for h in due if h not in published]


def hourly(
    ctx: Context,
    end_hour: datetime,
    *,
    force: bool = False,
    only: set[str] | None = None,
    budget: timedelta = RUN_BUDGET,
    newest: datetime | None = None,
) -> int:
    """Run every task in registry order for the hour ending at `end_hour`, starting none after
    `budget` (tasks left over are deferred to the next run). Exit code.

    `newest` is the run's newest closed hour, fixed once (the CLI passes the one it chose
    `end_hour` from): a forced task is checked as old against it, not against a clock that can
    pass the next hour while the forced ingest tasks work."""
    if force and newest is None:
        newest = newest_closed_hour(ctx.now())
    rows: list[dict] = []
    started = datetime.now(UTC)
    ctx.deadline = started + budget
    # The run's slot is the one it starts in: a :06 run whose tasks end after 20 past is still
    # the hour's first run.
    in_first_slot = first_slot(ctx, end_hour)
    outcome, failed_task, deferred, checked, missed = "success", None, [], None, []
    try:
        for name, task in REGISTRY.items():
            if only and name not in only:
                continue
            if ctx.out_of_time():
                deferred.append(name)
                continue
            try:
                start, end = interval_for(ctx, task, end_hour)
                run_task(ctx, name, start, end, force=force, rows=rows, newest=newest)
            except UpstreamIncomplete as exc:
                if in_first_slot:
                    log("upstream_waiting", task=name, reason=str(exc), retry="the :26 run")
                    outcome, failed_task = "waiting", name
                else:
                    traceback.print_exc()
                    outcome, failed_task = "failed", name
                break
            except (KeyboardInterrupt, SystemExit):
                failed_task = name
                raise
            except BaseException:  # a panic inside delta-rs is not an Exception (pyo3)
                traceback.print_exc()
                outcome, failed_task = "failed", name
                break
        # The alert a waiting run hands on (AT4): a first-slot run names every hour that never
        # went live since the last check, whatever its own outcome, so a run the cost guard
        # stopped, or one that failed or ran late, cannot hide a lost hour. After the tasks, so
        # it never delays the page.
        if in_first_slot:
            checked, missed = missed_hours(ctx, end_hour)
            for hour in missed:
                log("missed_hour", hour=iso(hour), reason="never published; its deadline passed")
            if missed:
                outcome = "failed"
    except BaseException:
        outcome = "failed"
        raise
    finally:
        if deferred:
            log("tasks_deferred", tasks=deferred, reason="run time budget")
        # A failed run is recorded even when it started no task, so later runs see the failure.
        worked = [r for r in rows if r["status"] != "complete"]
        if worked or outcome == "failed":
            rows.append(
                {
                    "run_id": ctx.run_id,
                    "task": "hourly",
                    "interval_start": end_hour - HOUR,
                    "interval_end": end_hour,
                    "started_at": started,
                    "finished_at": datetime.now(UTC),
                    "status": outcome,
                    "detail": {
                        "failed_task": failed_task,
                        "missed_hours": [iso(h) for h in missed],
                        "checked_through": iso(checked) if checked else None,
                        "deferred": deferred,
                        "commits": ctx.lake.commits,
                    },
                    "code_version": ops.code_version(),
                    "orchestrator": ops.orchestrator(),
                }
            )
            ops.flush(ctx.lake, rows)
        log("run_finished", outcome=outcome, end=iso(end_hour), failed_task=failed_task)
    return 0 if outcome in ("success", "waiting") else 1
