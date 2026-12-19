"""The hourly `score_paper` task on a local lake: each idea hour is scored once, only when its
window is recorded and its horizon has closed, and the page publishes the grade it implies."""

from datetime import UTC, datetime, timedelta

import pyarrow as pa
from conftest import make_context

from ge_intel import ops, paper, publish
from ge_intel.build import SNAPSHOT
from ge_intel.ingest import BUCKETS, BUCKETS_SCHEMA, PRICES, PRICES_SCHEMA

H = datetime(2026, 11, 10, 10, tzinfo=UTC)
FIVE = timedelta(minutes=5)
HOUR = timedelta(hours=1)


def idea_rows(hour, items=(1,)):
    return [
        {
            "snapshot_at": hour,
            "snapshot_date": hour.date(),
            "policy_id": "casual-v1",
            "item_id": item,
            "name": f"item {item}",
            "members": True,
            "idea_rank": rank,
            "data_grade": "A",
            "buy_price": 100,
            "sell_price": 110,
            "feasible_quantity": 10,
            "tax_exempt": False,
            "net_gp": 80,
            "is_idea": True,
        }
        for rank, item in enumerate(items, start=1)
    ]


def grid(start, end):
    out, t = [], start
    while t < end:
        out.append(t)
        t += FIVE
    return out


def lake_with(tmp_path, hours, *, missing=(), published=None, prices_until=None, built=None):
    """Idea rows for `hours`, two-sided trading in every bucket that fills and sells everything,
    a full bucket manifest except `missing`, and each hour published 9.5 minutes after it."""
    ctx = make_context(tmp_path / "lake")
    rows = [r for h in hours for r in idea_rows(h)]
    ctx.lake.write(SNAPSHOT, pa.Table.from_pylist(rows), partition_by=["snapshot_date"])
    end = prices_until or hours[-1] + timedelta(hours=27)
    buckets = grid(hours[0], end)
    prices = [
        {
            "bucket_start": b,
            "bucket_date": b.date(),
            "item_id": 1,
            "avg_high_price": 110.0,
            "high_volume": 100,
            "avg_low_price": 100.0,
            "low_volume": 100,
            "regime_id": "jagex",
            "raw_sha256": "x",
        }
        for b in buckets
    ]
    ctx.lake.write(
        PRICES, pa.Table.from_pylist(prices, PRICES_SCHEMA), partition_by=["bucket_date"]
    )
    manifest = [
        {"bucket_start": b, "bucket_date": b.date(), "item_count": 1, "status": "ok"}
        for b in buckets
        if b not in missing
    ]
    ctx.lake.write(BUCKETS, pa.Table.from_pylist(manifest, BUCKETS_SCHEMA))
    published = published or {h: h + timedelta(minutes=9, seconds=30) for h in hours}
    ops.flush(
        ctx.lake,
        [
            {
                "run_id": "r",
                "task": "publish",
                "interval_start": h - HOUR,
                "interval_end": h,
                "started_at": at,
                "finished_at": at,
                "status": "success",
                "detail": {},
                "code_version": "t",
                "orchestrator": "local",
            }
            for h, at in published.items()
        ]
        + [
            {
                "run_id": "r",
                "task": "build_snapshot",
                "interval_start": h - HOUR,
                "interval_end": h,
                "started_at": h + FIVE,
                "finished_at": h + FIVE,
                "status": "success",
                "detail": {"ideas": 1},
                "code_version": "t",
                "orchestrator": "local",
            }
            for h in (built if built is not None else hours)
        ],
    )
    return ctx


def run(ctx, end):
    ctx.cache.clear()
    return paper.score_paper(ctx, end - HOUR, end)


def record(ctx):
    table = ctx.lake.read(paper.RECORD)
    return [] if table is None else table.to_pylist()


def test_an_hour_is_scored_once_its_horizon_closes_and_never_again(tmp_path):
    ctx = lake_with(tmp_path, [H])
    assert run(ctx, H + timedelta(hours=24))["hours_scored"] == 0  # too early
    out = run(ctx, H + timedelta(hours=25))
    assert out["hours_scored"] == 1 and out["ideas_scored"] == 1
    (row,) = record(ctx)
    # t0 10:10; 10 bought in the first bucket, all sold in the next: 10 x (110 - 2 - 100) = 80.
    assert row["entry_start"] == H + timedelta(minutes=10)
    assert (row["bought_qty"], row["sold_qty"], row["realised_gp"]) == (10, 10, 80)
    assert run(ctx, H + timedelta(hours=26))["hours_scored"] == 0
    assert len(record(ctx)) == 1


def test_an_hour_waits_while_a_bucket_of_its_window_is_unrecorded(tmp_path):
    gap = H + timedelta(hours=12)
    ctx = lake_with(tmp_path, [H], missing={gap})
    out = run(ctx, H + timedelta(hours=25))
    assert out["hours_scored"] == 0 and out["waiting"] == ["2026-11-10T10:00:00Z"]
    assert record(ctx) == []


def test_an_hour_that_went_live_late_waits_for_its_own_horizon(tmp_path):
    ctx = lake_with(tmp_path, [H], published={H: H + timedelta(minutes=70)})
    assert run(ctx, H + timedelta(hours=25))["hours_scored"] == 0
    assert run(ctx, H + timedelta(hours=26))["hours_scored"] == 1
    assert record(ctx)[0]["entry_start"] == H + timedelta(minutes=70)


def test_an_hourly_run_catches_up_at_most_24_hours_and_a_backfill_has_no_cap(tmp_path):
    hours = [H + k * HOUR for k in range(30)]
    ctx = lake_with(tmp_path, hours)
    end = hours[-1] + timedelta(hours=25)
    assert run(ctx, end)["hours_scored"] == 24
    assert run(ctx, end)["hours_scored"] == 6
    ctx2 = lake_with(tmp_path / "b", hours)
    ctx2.cache.clear()
    assert paper.score_paper(ctx2, hours[0] + timedelta(hours=25), end)["hours_scored"] == 30


def test_the_snapshot_carries_the_grade_and_its_record(tmp_path):
    hours = [H + k * HOUR for k in range(31)]
    ctx = lake_with(tmp_path, hours)
    end = hours[-1] + timedelta(hours=25)
    ctx.cache.clear()
    paper.score_paper(ctx, hours[0] + timedelta(hours=25), end)
    grades = paper.grades_for(ctx.lake, end)
    g = grades[1]
    assert (g["ideas_filled"], g["wins"], g["execution_grade"]) == (31, 31, "A")
    mart = [{**r, **MART_EXTRA} for r in idea_rows(end - HOUR, items=(1, 2))]
    doc = publish.snapshot_document(mart, end - HOUR, end, grades)
    publish.validate("snapshot", doc)
    first, second = doc["ideas"]
    assert first["execution_grade"] == "A"
    assert first["execution_record"]["wins"] == 31
    assert first["execution_record"]["share_kept_percent"] == 100.0  # 80 of 80 promised
    assert second["execution_grade"] is None and second["execution_record"] is None
    assert doc["execution_grade"]["available"] is True


def test_without_a_readable_record_the_snapshot_says_the_grade_is_unavailable(tmp_path):
    mart = [{**r, **MART_EXTRA} for r in idea_rows(H)]
    doc = publish.snapshot_document(mart, H, H + timedelta(minutes=9))
    publish.validate("snapshot", doc)
    assert doc["execution_grade"]["available"] is False
    assert doc["ideas"][0]["execution_grade"] is None


MART_EXTRA = {
    "regime_id": "jagex",
    "tax_per_item": 2,
    "net_margin": 8,
    "quantity_limited_by": "volume",
    "buy_limit": 100,
    "data_grade_reason": "both sides traded in all 24 of the last 24 hours",
    "two_sided_hours_24h": 24,
    "instant_buy_volume_1h": 1200,
    "instant_sell_volume_1h": 1200,
    "instant_sell_volume_entry": 4800,
    "minutes_since_trade": 1,
    "last_instant_buy_at": H,
    "last_instant_sell_at": H,
    "price_window_start": H - HOUR,
    "price_window_end": H,
}


def test_an_hourly_run_finds_hours_from_the_run_log_and_a_backfill_from_the_mart(tmp_path):
    # The build of H was not logged (a run killed before it wrote its log): an hourly run
    # cannot see it, a backfill does.
    ctx = lake_with(tmp_path, [H], built=[])
    assert run(ctx, H + timedelta(hours=25))["hours_scored"] == 0
    ctx.cache.clear()
    assert paper.score_paper(ctx, H, H + timedelta(hours=25))["hours_scored"] == 1


def test_before_the_record_exists_the_grade_is_unavailable(tmp_path):
    ctx = make_context(tmp_path / "lake")
    assert paper.grades_for(ctx.lake, H) is None


def test_hours_stuck_on_a_missing_bucket_never_starve_ready_ones(tmp_path):
    # One bucket missing at H+12h: the 12 hours whose window holds it wait; the 18 after
    # them are scored, though the 24-hour cap would otherwise fill with the waiting ones.
    hours = [H + k * HOUR for k in range(30)]
    ctx = lake_with(tmp_path, hours, missing={H + timedelta(hours=12)})
    out = run(ctx, hours[-1] + timedelta(hours=25))
    assert out["hours_scored"] == 18 and len(out["waiting"]) == 12


def test_each_row_counts_the_outage_buckets_in_its_window(tmp_path):
    ctx = lake_with(tmp_path, [H])
    manifest = ctx.lake.read(BUCKETS).to_pylist()
    for m in manifest:
        if m["bucket_start"] in (H + timedelta(hours=2), H + timedelta(hours=30)):
            m["status"] = "outage"  # the first is inside the window, the second after it
    ctx.lake.write(BUCKETS, pa.Table.from_pylist(manifest, BUCKETS_SCHEMA))
    run(ctx, H + timedelta(hours=25))
    assert record(ctx)[0]["outage_buckets"] == 1


def test_a_new_scorer_version_scores_beside_the_old_rows(tmp_path, monkeypatch):
    ctx = lake_with(tmp_path, [H])
    run(ctx, H + timedelta(hours=25))
    monkeypatch.setattr(paper, "SCORER_VERSION", "paper-v2")
    assert run(ctx, H + timedelta(hours=25))["hours_scored"] == 1
    assert sorted(r["scorer_version"] for r in record(ctx)) == ["paper-v1", "paper-v2"]
    assert paper.grades_for(ctx.lake, H + timedelta(days=2))[1]["ideas_scored"] == 1


def test_scoring_runs_last_so_a_fault_skips_no_maintenance():
    from ge_intel import tasks

    # Only casual-v2's shadow comes after it, and that task cannot fail the run (test_shadow.py).
    assert list(tasks.REGISTRY)[-2:] == ["score_paper", "shadow_casual_v2"]
