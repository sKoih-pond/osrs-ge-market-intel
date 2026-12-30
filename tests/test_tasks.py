"""The scheduler's clock: which hour a run works on, its time budget (ADR-0019 amendment), and the
gap-fill window (ADR-0018): years of history in the live manifest, or a long pause, must never
turn the hourly run into a backfill."""

import json
from datetime import UTC, datetime, timedelta

import pyarrow as pa
from conftest import FIXTURE_END, FixtureTransport, make_context

from ge_intel import cli, ingest, maintain, ops, tasks, wiki
from ge_intel.timegrid import FIVE_MIN

GAP_FILL = tasks.REGISTRY["ingest_5m"]


def record_bucket(ctx, start: datetime) -> None:
    row = {"bucket_start": start, "bucket_date": start.date(), "item_count": 1800, "status": "ok"}
    ctx.lake.write(ingest.BUCKETS, pa.Table.from_pylist([row], schema=ingest.BUCKETS_SCHEMA))
    ctx.cache.pop("manifest", None)


def test_history_in_the_live_manifest_cannot_start_a_backfill(lake_root):
    transport = FixtureTransport()
    ctx = make_context(lake_root, transport=transport, max_buckets=96)
    record_bucket(ctx, datetime(2021, 3, 8, 7, 35, tzinfo=UTC))  # the dump's first bucket

    start, end = tasks.interval_for(ctx, GAP_FILL, FIXTURE_END)
    assert (start, end) == (FIXTURE_END - tasks.LIVE_GAP_WINDOW, FIXTURE_END)
    assert len(ingest.missing_buckets(ctx, start, end)) == 7 * 288

    out = ingest.ingest_5m(ctx, start, end)
    asked = [int(u.rsplit("=", 1)[1]) for u in transport.urls]
    assert len(asked) == 96 and min(asked) >= int(start.timestamp())
    assert out["remaining_missing"] == 7 * 288 - 96  # bounded, not 600,000 buckets of history


def test_the_window_keeps_the_young_lake_behaviour(lake_root):
    ctx = make_context(lake_root)
    assert tasks.interval_for(ctx, GAP_FILL, FIXTURE_END)[0] == FIXTURE_END - timedelta(hours=24)
    record_bucket(ctx, FIXTURE_END - timedelta(days=3))
    assert tasks.interval_for(ctx, GAP_FILL, FIXTURE_END)[0] == FIXTURE_END - timedelta(days=3)


def test_a_run_in_the_first_minute_of_an_hour_works_on_the_hour_before():
    """A GitHub schedule fired at 17:00:16 (23 October 2026) and failed on the 16:00 hour,
    whose 16:55 bucket counts as published only from 17:01:00."""
    at = datetime(2026, 10, 23, 17, tzinfo=UTC)
    assert tasks.newest_closed_hour(at + timedelta(seconds=16)) == at - timedelta(hours=1)
    assert tasks.newest_closed_hour(at + timedelta(seconds=60)) == at
    assert tasks.newest_closed_hour(at + timedelta(minutes=6)) == at  # the :06 run
    last_bucket = at - FIVE_MIN
    for now in (at + timedelta(seconds=s) for s in range(0, 3600, 7)):
        end = tasks.newest_closed_hour(now)
        assert wiki.bucket_is_closed(end - FIVE_MIN, "5m", now)
        assert end == at or not wiki.bucket_is_closed(last_bucket, "5m", now)


def test_a_run_out_of_time_defers_its_remaining_tasks(lake_root, capsys):
    ctx = make_context(lake_root)
    assert tasks.hourly(ctx, FIXTURE_END, budget=timedelta(0)) == 0
    assert ctx.client.transport.urls == []  # nothing started, so nothing fetched
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    deferred = next(e for e in events if e["event"] == "tasks_deferred")
    assert deferred["tasks"] == list(tasks.REGISTRY) and deferred["reason"] == "run time budget"
    assert tasks.RUN_BUDGET == timedelta(minutes=7)  # leaves 4 of the step's 12 minutes


def test_a_run_whose_tasks_all_skip_as_complete_writes_nothing(lake_root):
    """ADR-0016 decision 2: a task that skips as complete queues no row, so a run that starts
    no task makes no run-log commit and writes no `hourly` row."""
    ctx = make_context(lake_root)
    assert tasks.hourly(ctx, FIXTURE_END, only={"ingest_latest"}) == 0
    rows = ctx.lake.read(ops.TASK_RUNS).to_pylist()
    assert sorted(r["task"] for r in rows) == ["hourly", "ingest_latest"]
    version = ctx.lake.table(ops.TASK_RUNS).version()
    ctx = make_context(lake_root)  # the next run, a new process
    assert tasks.hourly(ctx, FIXTURE_END, only={"ingest_latest"}) == 0
    assert ctx.lake.table(ops.TASK_RUNS).version() == version


def test_the_guard_knows_when_the_previous_run_worked_on_maintenance(lake_root):
    ctx = make_context(lake_root)
    t0 = datetime(2026, 10, 26, 0, 26, tzinfo=UTC)

    def row(run, task, status, minute):
        at = t0 + timedelta(minutes=minute)
        return {
            "run_id": run,
            "task": task,
            "interval_start": t0,
            "interval_end": t0,
            "started_at": at,
            "finished_at": at + timedelta(minutes=5),
            "status": status,
            "detail": {},
            "code_version": "test",
            "orchestrator": "test",
        }

    ops.flush(
        ctx.lake, [row("gha-1-1", "maintain", "partial", 0), row("gha-1-1", "hourly", "success", 0)]
    )
    assert cli.previous_run(ctx).maintenance
    ops.flush(
        ctx.lake,
        [row("gha-2-1", "ingest_5m", "success", 40), row("gha-2-1", "hourly", "success", 40)],
    )
    ctx.cache.clear()
    previous = cli.previous_run(ctx)
    assert previous.run_id == "gha-2-1" and not previous.maintenance


def test_daily_compaction_runs_after_the_checks_and_before_the_weekly_pass():
    names = list(tasks.REGISTRY)
    order = [names.index(n) for n in ("publish", "check_duplicates", "compact_daily", "maintain")]
    assert order == sorted(order)  # never delays the page; the weekly pass then finds them small
    task = tasks.REGISTRY["compact_daily"]
    assert task.cadence == "daily" and task.writes == maintain.DAILY_TABLES
    assert set(maintain.DAILY_TABLES) <= set(maintain.TABLES)


def _upstream_incomplete(ctx, start, end):
    from ge_intel.build import UpstreamIncomplete

    raise UpstreamIncomplete("1 buckets of the hour not recorded")


def test_a_first_slot_wait_for_the_last_bucket_is_not_a_failure(lake_root, monkeypatch):
    """Three :06 runs on 24 November 2026 failed this way and the :26 runs published on time."""
    import dataclasses

    task = dataclasses.replace(tasks.REGISTRY["build_snapshot"], fn=_upstream_incomplete)
    monkeypatch.setitem(tasks.REGISTRY, "build_snapshot", task)
    ctx = make_context(lake_root, now=FIXTURE_END + timedelta(minutes=7))  # the :06 run
    assert tasks.hourly(ctx, FIXTURE_END) == 0
    rows = ctx.lake.read(ops.TASK_RUNS).to_pylist()
    hourly = [r for r in rows if r["task"] == "hourly"][-1]
    assert hourly["status"] == "waiting"
    assert json.loads(hourly["detail"])["failed_task"] == "build_snapshot"
    assert not any(r["task"] == "publish" for r in rows)  # left for the :26 run
    ctx.cache.clear()
    assert cli.previous_run(ctx) is not None  # the guard still checks this run's operations


def test_the_same_wait_in_the_last_slot_is_a_failure(lake_root, monkeypatch):
    import dataclasses

    task = dataclasses.replace(tasks.REGISTRY["build_snapshot"], fn=_upstream_incomplete)
    monkeypatch.setitem(tasks.REGISTRY, "build_snapshot", task)
    ctx = make_context(lake_root, now=FIXTURE_END + timedelta(minutes=27))  # the :26 run
    assert tasks.hourly(ctx, FIXTURE_END) == 1


def publish_row(hour):
    at = hour + timedelta(minutes=9)
    return {
        "run_id": "r",
        "task": "publish",
        "interval_start": hour - timedelta(hours=1),
        "interval_end": hour,
        "started_at": at,
        "finished_at": at,
        "status": "success",
        "detail": {},
        "code_version": "t",
        "orchestrator": "t",
    }


def test_the_next_first_slot_alerts_on_an_hour_that_never_went_live(lake_root):
    """A waiting :06 run hands its hour to the :26 run; if that hour never goes live, the
    next hour's :06 run fails, once, so the miss still alerts."""
    before = FIXTURE_END - timedelta(hours=2)
    ctx = make_context(lake_root, now=FIXTURE_END + timedelta(minutes=7))
    ops.flush(ctx.lake, [publish_row(before)])  # live before; FIXTURE_END - 1 h never was
    assert tasks.hourly(ctx, FIXTURE_END, only={"none"}) == 1
    ctx.cache.clear()
    ctx.now.now = FIXTURE_END + timedelta(minutes=27)  # the :26 run: no second alert
    assert tasks.hourly(ctx, FIXTURE_END, only={"none"}) == 0
    ops.flush(ctx.lake, [publish_row(FIXTURE_END - timedelta(hours=1))])
    ctx.cache.clear()
    ctx.now.now = FIXTURE_END + timedelta(minutes=7)
    assert tasks.hourly(ctx, FIXTURE_END, only={"none"}) == 0


def test_no_missed_hour_before_the_pipeline_first_went_live(lake_root):
    ctx = make_context(lake_root, now=FIXTURE_END + timedelta(minutes=7))
    assert tasks.hourly(ctx, FIXTURE_END, only={"none"}) == 0


def test_a_wait_for_an_hour_not_closed_yet_is_a_failure(lake_root, monkeypatch):
    import dataclasses

    task = dataclasses.replace(tasks.REGISTRY["build_snapshot"], fn=_upstream_incomplete)
    monkeypatch.setitem(tasks.REGISTRY, "build_snapshot", task)
    ctx = make_context(lake_root, now=FIXTURE_END - timedelta(minutes=20))  # --end in the future
    assert tasks.hourly(ctx, FIXTURE_END) == 1
