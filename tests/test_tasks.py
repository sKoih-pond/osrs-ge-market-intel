"""The scheduler's clock: which hour a run works on, its time budget (ADR-0019 amendment), and the
gap-fill window (ADR-0018): years of history in the live manifest, or a long pause, must never
turn the hourly run into a backfill."""

import dataclasses
import json
from datetime import UTC, datetime, timedelta

import pyarrow as pa
import pytest
from conftest import FIXTURE_END, FixtureTransport, make_context

from ge_intel import cli, ingest, maintain, ops, tasks, wiki
from ge_intel.timegrid import FIVE_MIN, HOUR, iso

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
    """A waiting :06 run hands its hour to the :26 run; if that hour never goes live, the next
    first-slot run names it in a `missed_hour` line and fails. No later run names it again."""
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
    task = dataclasses.replace(tasks.REGISTRY["build_snapshot"], fn=_upstream_incomplete)
    monkeypatch.setitem(tasks.REGISTRY, "build_snapshot", task)
    ctx = make_context(lake_root, now=FIXTURE_END - timedelta(minutes=20))  # --end in the future
    assert tasks.hourly(ctx, FIXTURE_END) == 1


class RustPanic(BaseException):
    """What pyo3 raises for a panic inside delta-rs: not an Exception."""


def _raises(exc):
    def fn(ctx, start, end):
        raise exc

    return fn


def events(capsys) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


@pytest.mark.parametrize("stop", [RustPanic("unwrap on None"), KeyboardInterrupt(), SystemExit(1)])
def test_a_task_stopped_by_a_panic_or_an_interrupt_is_recorded_as_failed(lake_root, stop):
    """A success row would make later runs skip the task as complete, and a publish row would
    count the hour as live, so no `missed_hour` line would follow."""
    publish = dataclasses.replace(tasks.REGISTRY["publish"], fn=_raises(stop))
    ctx = make_context(lake_root)
    rows: list[dict] = []
    with pytest.raises(type(stop)):
        tasks.run_task(
            ctx, "publish", FIXTURE_END - HOUR, FIXTURE_END, force=False, rows=rows,
            registry={"publish": publish},
        )  # fmt: skip
    assert rows[0]["status"] == "failed"
    assert rows[0]["detail"]["error"].startswith(type(stop).__name__)
    ops.flush(ctx.lake, rows)
    assert not ops.is_complete(ctx.lake, {}, "publish", FIXTURE_END - HOUR, FIXTURE_END)
    assert ops.first_publish_times(ops.runs(ctx.lake, {})) == {}


def test_a_panic_inside_a_task_fails_the_run(lake_root, monkeypatch):
    task = dataclasses.replace(tasks.REGISTRY["build_snapshot"], fn=_raises(RustPanic("boom")))
    monkeypatch.setitem(tasks.REGISTRY, "build_snapshot", task)
    ctx = make_context(lake_root)
    assert tasks.hourly(ctx, FIXTURE_END, only={"build_snapshot", "publish"}) == 1
    runs = {r["task"]: r for r in ctx.lake.read(ops.TASK_RUNS).to_pylist()}
    assert runs.keys() == {"build_snapshot", "hourly"}  # publish never started
    assert runs["build_snapshot"]["status"] == runs["hourly"]["status"] == "failed"
    assert json.loads(runs["hourly"]["detail"])["failed_task"] == "build_snapshot"


def test_an_interrupt_stops_the_run_and_its_record_says_failed(lake_root, monkeypatch, capsys):
    """A Ctrl+C at a terminal. A step timeout or cancel on GitHub's runner never reaches Python
    this way: the runner signals only the step's shell, and SIGKILLs the rest at the job's end."""
    task = dataclasses.replace(tasks.REGISTRY["build_snapshot"], fn=_raises(KeyboardInterrupt()))
    monkeypatch.setitem(tasks.REGISTRY, "build_snapshot", task)
    ctx = make_context(lake_root)
    with pytest.raises(KeyboardInterrupt):
        tasks.hourly(ctx, FIXTURE_END, only={"build_snapshot", "publish"})
    runs = {r["task"]: r for r in ctx.lake.read(ops.TASK_RUNS).to_pylist()}
    assert runs.keys() == {"build_snapshot", "hourly"}
    assert runs["build_snapshot"]["status"] == runs["hourly"]["status"] == "failed"
    assert json.loads(runs["hourly"]["detail"])["failed_task"] == "build_snapshot"
    finished = events(capsys)[-1]
    assert (finished["event"], finished["outcome"]) == ("run_finished", "failed")


def test_a_failed_read_of_the_bucket_manifest_fails_the_run(lake_root, monkeypatch, capsys):
    """The gap-fill task's interval comes from the manifest (`ingest.first_bucket`)."""

    def unreadable(ctx):
        raise OSError("manifest read failed")

    monkeypatch.setattr(ingest, "first_bucket", unreadable)
    ctx = make_context(lake_root)
    assert tasks.hourly(ctx, FIXTURE_END, only={"ingest_5m", "publish"}) == 1
    finished = events(capsys)[-1]
    assert (finished["event"], finished["outcome"]) == ("run_finished", "failed")
    assert finished["failed_task"] == "ingest_5m"
    rows = ctx.lake.read(ops.TASK_RUNS).to_pylist()
    assert [(r["task"], r["status"]) for r in rows] == [("hourly", "failed")]


def missed(capsys) -> list[str]:
    return [e["hour"] for e in events(capsys) if e["event"] == "missed_hour"]


def _slow(ctx, start, end):
    ctx.now.now += timedelta(minutes=25)  # the run's tasks end after 20 past


@pytest.mark.parametrize("fn", [_slow, _raises(ValueError("broken"))], ids=["slow", "failed"])
def test_a_first_slot_run_names_a_lost_hour_if_it_ends_late_or_fails(
    lake_root, monkeypatch, capsys, fn
):
    """The slot is the run's, read when it starts: on 21 December no run for the hours ending
    03:00 and 04:00 ended before 20 past, so nothing checked the hours before them. And a run
    that fails for its own reason still names the lost hour."""
    task = dataclasses.replace(tasks.REGISTRY["build_snapshot"], fn=fn)
    monkeypatch.setitem(tasks.REGISTRY, "build_snapshot", task)
    ctx = make_context(lake_root, now=FIXTURE_END + timedelta(minutes=7))
    ops.flush(ctx.lake, [publish_row(FIXTURE_END - 2 * HOUR)])  # the hour after never went live
    assert tasks.hourly(ctx, FIXTURE_END, only={"build_snapshot"}) == 1
    assert missed(capsys) == [iso(FIXTURE_END - HOUR)]


def hourly_row(hour, checked_through):
    """The `hourly` row of a :06 run that checked the hours up to `checked_through`, then waited
    on the hour ending `hour`."""
    detail = {"checked_through": iso(checked_through)}
    return {**publish_row(hour), "task": "hourly", "status": "waiting", "detail": detail}


def test_the_next_first_slot_names_every_lost_hour_since_the_last_check(
    lake_root, monkeypatch, capsys
):
    """The hour ending END - 2 h never went live: its :06 run waited and its :26 run did not
    publish. The cost guard stopped the :06 run for END - 1 h, and the :26 run that published
    END - 1 h is not in a first slot, so no run checked END - 2 h. The next first-slot run names
    it, once, from the run log the guard read: the look-back reads nothing more from storage."""
    ctx = make_context(lake_root, now=FIXTURE_END + timedelta(minutes=7))
    ops.flush(
        ctx.lake,
        [
            publish_row(FIXTURE_END - 3 * HOUR),
            hourly_row(FIXTURE_END - 2 * HOUR, checked_through=FIXTURE_END - 3 * HOUR),
            publish_row(FIXTURE_END - HOUR),
        ],
    )
    cli.previous_run(ctx)  # the guard's read of the run log, before the run
    reads = []
    read = ctx.lake.read
    monkeypatch.setattr(
        ctx.lake, "read", lambda name, *a, **k: reads.append(name) or read(name, *a, **k)
    )
    assert tasks.hourly(ctx, FIXTURE_END, only={"none"}) == 1
    assert missed(capsys) == [iso(FIXTURE_END - 2 * HOUR)]
    assert reads == []
    ctx.cache.clear()
    assert tasks.hourly(ctx, FIXTURE_END, only={"none"}) == 0  # a second run in the slot
    assert missed(capsys) == []


def test_with_no_earlier_check_only_the_hour_before_is_checked(lake_root):
    """The first run with the look-back does not name every hour lost since go-live."""
    ctx = make_context(lake_root, now=FIXTURE_END + timedelta(minutes=7))
    ops.flush(ctx.lake, [publish_row(FIXTURE_END - 3 * HOUR), publish_row(FIXTURE_END - HOUR)])
    assert tasks.hourly(ctx, FIXTURE_END, only={"none"}) == 0  # END - 2 h was lost before
