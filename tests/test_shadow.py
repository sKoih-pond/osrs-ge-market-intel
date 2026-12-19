"""casual-v2's shadow task (docs/registrations/casual-v2-shadow.md): the gate's features for one
hour, the frozen model, the logged table, and a task that can never fail the run."""

import dataclasses
import json
import math
import re
import statistics
import time
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest
from conftest import FIXTURE_END, make_context

from ge_intel import ops, paper, shadow, tasks
from ge_intel.build import SNAPSHOT
from ge_intel.ingest import PRICES, PRICES_SCHEMA

H = datetime(2026, 12, 20, 10, tzinfo=UTC)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
BOND = 13190  # the not-flippable list


def idea(item, rank, buy, sell, *, members=True, grade="A", qty=10, gp=None, at=H):
    return {
        "snapshot_at": at,
        "snapshot_date": at.date(),
        "policy_id": "casual-v1",
        "item_id": item,
        "idea_rank": rank,
        "members": members,
        "data_grade": grade,
        "buy_price": buy,
        "sell_price": sell,
        "feasible_quantity": qty,
        "net_gp": gp if gp is not None else (sell - buy) * qty,
        "is_idea": True,
    }


IDEAS = [
    idea(1, 1, 100, 110, qty=50, gp=400),
    idea(2, 2, 1000, 1001, members=False, grade="B", gp=10),  # one coin, no prices, no record
    idea(3, 3, 200, 220, qty=5, gp=90),
    idea(BOND, 4, 5_000_000, 5_100_000, qty=1, gp=100_000),  # never in the pool
    idea(4, 101, 10, 12, qty=1, gp=2),  # not published
    idea(1, 7, 100, 110, at=H - 2 * HOUR),  # an earlier hour: its side only
]


def rec(item, at, realised, promised, *, bought=10, buy=100, sell=110, members=True):
    outcome = "no_fill" if not bought else "win" if realised > 0 else "loss" if realised else "flat"
    return {
        "item_id": item,
        "snapshot_at": at,
        "snapshot_date": at.date(),
        "scorer_version": paper.SCORER_VERSION,
        "horizon": at + timedelta(hours=24, minutes=15),
        "members": members,
        "buy_price": buy,
        "sell_price": sell,
        "bought_qty": bought,
        "realised_gp": realised,
        "promised_gp": promised,
        "outcome": outcome,
        "not_flippable": item == BOND,
    }


RECORD = [
    rec(1, H - 2 * DAY, 100, 400),
    rec(1, H - 3 * DAY, -300, 400),
    rec(1, H - 4 * DAY, 0, 400, bought=0),
    rec(1, H - 15 * DAY, -1000, 400),  # before the 14-day window
    rec(1, H - 20 * HOUR, -9999, 400),  # horizon after the hour: not in the record yet
    rec(3, H - 5 * DAY, -5000, 1000, bought=5, buy=200, sell=220),  # capture -5, clipped
    rec(5, H - 6 * DAY, 5, 5, buy=50, sell=51, members=False),  # item 2's group: one coin, F2P
    rec(BOND, H - 2 * DAY, -(10**9), 100, buy=5_000_000, sell=5_100_000),  # never counted
]


def price(item, at, low, low_vol, high, high_vol):
    return {
        "bucket_start": at,
        "bucket_date": at.date(),
        "item_id": item,
        "avg_high_price": high,
        "high_volume": high_vol,
        "avg_low_price": low,
        "low_volume": low_vol,
        "regime_id": "jagex",
        "raw_sha256": "x",
    }


def prices():
    rows = []
    for k in range(1, 169):  # item 1: one bucket an hour for the 7 days before the hour
        at = H - k * HOUR
        rows.append(price(1, at, 110.0 if k <= 24 else 100.0, 10, 120.0, 5))
    rows += [
        price(1, H - HOUR + timedelta(minutes=5), None, 50, None, 50),  # one-sided: not counted
        price(1, H, 1.0, 10**6, 1.0, 10**6),  # the hour itself: after the idea
        price(1, H - 169 * HOUR, 1.0, 10**6, 1.0, 10**6),  # before the 7 days
        price(3, H - 2 * HOUR, 200.0, 4, 230.0, 20),  # one hour only: no returns
    ]
    return pa.Table.from_pylist(rows, PRICES_SCHEMA)


@pytest.fixture
def rows():
    by_item = shadow.hour_rows(
        H, pa.Table.from_pylist(IDEAS), pa.Table.from_pylist(RECORD), prices()
    )
    return {r["item_id"]: r for r in by_item}


def test_the_pool_is_the_hours_published_flippable_ideas(rows):
    assert sorted(rows) == [1, 2, 3]


def test_the_record_is_the_execution_grades_window(rows):
    r = rows[1]
    # Three ideas in the window: one win, one loss, one with no fill.
    assert (r["n"], r["k"], r["n_filled"], r["l"]) == (3, 1, 2, 1)
    assert (r["r"], r["p"], r["la"]) == (-200, 1200, 300)
    # Its group (unrated, wider margin, members) holds items 1 and 3.
    assert (r["gn"], r["gk"], r["gl"], r["gla"]) == (4, 1, 2, 5300)
    # Pooled over every flippable record: items 1, 3 and 5.
    assert (r["an"], r["ak"], r["al"], r["ala"]) == (5, 2, 2, 5300)


def test_each_feature_from_hand_built_prices_and_records(rows):
    x = shadow.raw_features(rows[1], 10)
    assert x["p0"] == pytest.approx((1 + 10 * (1 / 4)) / (3 + 10))
    assert x["log_n_filled"] == pytest.approx(math.log1p(2))
    assert x["capture"] == round(-200 / 1200, 3) == -0.167
    assert x["log_margin"] == pytest.approx(math.log1p(10))
    assert x["margin_share"] == pytest.approx(0.1)
    assert x["log10_buy"] == pytest.approx(2.0)
    assert x["exit_load"] == pytest.approx(50 / (24 * 5))  # the one-sided bucket is left out
    vw7 = (144 * 100 * 10 + 24 * 110 * 10) / (168 * 10)
    assert x["run_up"] == pytest.approx(110 / vw7 - 1)
    returns = [math.log(1.1)] + [0.0] * 166  # 167 hourly returns, one step up 24 hours back
    assert x["volatility"] == pytest.approx(statistics.stdev(returns))
    assert x["data_grade_a"] == 1.0 and x["members"] == 1.0 and x["one_coin"] == 0.0
    assert x["hour_sin"] == pytest.approx(math.sin(2 * math.pi * 10 / 24))
    assert x["hour_cos"] == pytest.approx(math.cos(2 * math.pi * 10 / 24))


def test_capture_is_clipped_and_one_traded_hour_gives_no_volatility(rows):
    x = shadow.raw_features(rows[3], 10)
    assert x["capture"] == -3.0
    assert x["volatility"] is None and x["run_up"] == 0.0
    assert x["exit_load"] == pytest.approx(5 / 20)


def test_no_record_and_no_prices(rows):
    r = rows[2]
    x = shadow.raw_features(r, 10)
    # No record of its own: p0 is its group's rate (item 5, one win in one idea).
    assert (r["n"], r["gn"], r["gk"]) == (0, 1, 1) and x["p0"] == 1.0
    assert x["capture"] == 0.0 and x["log_n_filled"] == 0.0
    assert x["exit_load"] is None and x["run_up"] is None and x["volatility"] is None
    assert x["one_coin"] == 1.0 and x["members"] == 0.0 and x["data_grade_a"] == 0.0


def tiny_model():
    features = [
        "p0",
        "log_n_filled",
        "capture",
        "log_margin",
        "margin_share",
        "log10_buy",
        "exit_load",
        "run_up",
        "volatility",
        "data_grade_a",
        "hour_sin",
        "hour_cos",
        "members",
        "one_coin",
        "missing_run_up",
        "missing_volatility",
        "missing_exit_load",
    ]
    mean = dict.fromkeys(features, 0.0) | {"p0": 0.5, "exit_load": 0.1}
    sd = dict.fromkeys(features, 1.0) | {"p0": 0.25, "missing_run_up": 0.0}
    return {
        "features": features,
        "missing_flags": {
            "run_up": "missing_run_up",
            "volatility": "missing_volatility",
            "exit_load": "missing_exit_load",
        },
        "imputation_medians": {"run_up": 0.02, "volatility": 0.03, "exit_load": 0.3},
        "standardisation": {"mean": mean, "sd": sd},
        "coefficients": {"values": [0.1, 2.0] + [0.0] * 5 + [1.0, 0.5] + [0.0] * 9},
        "baseline": {
            "alpha": 10,
            "calibration": {"p0_lower": [0.2, 0.5], "p": [0.0, 0.7], "clip": [0.01, 0.99]},
        },
        "top": 10,
    }


def test_missing_values_take_the_median_and_set_their_flag():
    m = tiny_model()
    x = dict.fromkeys(m["features"][:14], 1.0) | {"p0": 0.75, "exit_load": None, "run_up": None}
    z = shadow.standardised(m, x)
    f = m["features"]
    assert z[f.index("p0")] == pytest.approx((0.75 - 0.5) / 0.25)
    assert z[f.index("exit_load")] == pytest.approx(0.3 - 0.1)  # the median, standardised
    assert z[f.index("run_up")] == pytest.approx(0.02)
    assert z[f.index("missing_exit_load")] == 1.0 and z[f.index("missing_volatility")] == 0.0
    assert z[f.index("missing_run_up")] == 0.0  # its training sd was 0: the column is 0


def test_the_logistic_with_frozen_coefficients():
    m = tiny_model()
    z = [0.0] * 17
    z[0], z[6], z[7] = 1.0, 0.5, -1.0
    eta = 0.1 + 2.0 * 1.0 + 1.0 * 0.5 + 0.5 * -1.0
    assert shadow.predict(m, z) == pytest.approx(1 / (1 + math.exp(-eta)))
    z[0] = 100.0  # eta is clipped at 35, as in the probe
    assert shadow.predict(m, z) == 1 / (1 + math.exp(-35.0))


def test_the_baseline_map_is_a_clipped_step_function():
    m = tiny_model()
    assert shadow.calibrated(m, 0.1) == 0.01  # below every block: the first, clipped
    assert shadow.calibrated(m, 0.5) == 0.7
    assert shadow.calibrated(m, 0.49) == 0.01


def test_loss_size_falls_back_from_the_item_to_its_group_to_the_pool_to_zero():
    base = {"l": 0, "la": None, "gl": 0, "gla": None, "al": 0, "ala": None}
    assert shadow.loss_size(base | {"l": 2, "la": 300.0, "gl": 1, "gla": 9.0}) == 150.0
    assert shadow.loss_size(base | {"gl": 4, "gla": 100.0, "al": 1, "ala": 9.0}) == 25.0
    assert shadow.loss_size(base | {"al": 2, "ala": 5300.0}) == 2650.0
    assert shadow.loss_size(base) == 0.0


def test_the_loss_size_of_each_hand_built_idea(rows):
    assert shadow.loss_size(rows[1]) == 300.0  # its own loss
    assert shadow.loss_size(rows[3]) == 5000.0
    assert shadow.loss_size(rows[2]) == 2650.0  # no loss in its group: the pooled mean


def test_the_top_10_breaks_ties_by_item_id(monkeypatch):
    m = tiny_model()
    monkeypatch.setattr(shadow, "raw_features", lambda r, a: {"p0": 0.5})
    monkeypatch.setattr(shadow, "standardised", lambda m, x: [])
    monkeypatch.setattr(shadow, "predict", lambda m, z: 0.5)
    hour_rows = [
        {
            "snapshot_at": H,
            "item_id": i,
            "idea_rank": i,
            "promised_gp": 100,
            "l": 0,
            "gl": 0,
            "al": 0,
        }
        for i in (12, 3, 7, 1, 11, 5, 9, 2, 10, 4, 8, 6)
    ]
    hour_rows[0]["promised_gp"] = 102  # item 12 scores highest
    out = {o["item_id"]: o["candidate_rank"] for o in shadow.score_hour(m, hour_rows)}
    ranked = sorted((r, i) for i, r in out.items() if r)
    assert [i for _, i in ranked] == [12, 1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert out[10] is None and out[11] is None


def test_the_frozen_artefact_scores_the_hand_built_hour(rows):
    """Pinned with the committed artefact (its SHA-256 is in the registration): a change to the
    features, the standardisation or the coefficients moves these."""
    out = {o["item_id"]: o for o in shadow.score_hour(shadow.load_model(), list(rows.values()))}
    expected = {  # p_model, p_baseline, loss_size, score, candidate_rank
        1: (0.13137078723114157, 0.2274741506646972, 300.0, -208.04044893820088, 2),
        2: (0.9995305280619887, 0.99, 2650.0, 8.751204644889997, 1),
        3: (0.14690595927451985, 0.17482517482517482, 5000.0, -4252.248667292693, 3),
    }
    for item, (p, pb, big_l, score, rank) in expected.items():
        o = out[item]
        assert o["p_model"] == pytest.approx(p, rel=1e-9)
        assert o["p_baseline"] == pytest.approx(pb, rel=1e-12)
        assert o["loss_size"] == big_l and o["candidate_rank"] == rank
        assert o["score"] == pytest.approx(score, rel=1e-9)


def lake_with_inputs(root):
    ctx = make_context(root, now=H + timedelta(minutes=12))
    ctx.lake.write(SNAPSHOT, pa.Table.from_pylist(IDEAS), partition_by=["snapshot_date"])
    ctx.lake.write(paper.RECORD, pa.Table.from_pylist(RECORD), partition_by=["snapshot_date"])
    ctx.lake.write(PRICES, prices(), partition_by=["bucket_date"])
    return ctx


def logged_rows(ctx):
    table = ctx.lake.read(shadow.TABLE)
    return [] if table is None else table.to_pylist()


def test_an_hour_is_logged_once_with_the_artefacts_hash(tmp_path):
    ctx = lake_with_inputs(tmp_path / "lake")
    model = shadow.load_model()
    first = shadow.shadow_casual_v2(ctx, H - HOUR, H)
    assert first["logged"] == 3
    rows = logged_rows(ctx)
    assert sorted(r["item_id"] for r in rows) == [1, 2, 3]
    assert {r["artefact_sha256"] for r in rows} == {model["sha256"]}
    assert {r["model_version"] for r in rows} == {"casual-v2/2026-12-19"}
    assert sorted(r["candidate_rank"] for r in rows) == [1, 2, 3]
    assert all(0 < r["p_model"] < 1 and 0.01 <= r["p_baseline"] <= 0.99 for r in rows)
    ctx.now.now = H + timedelta(minutes=32)  # the :26 run, or a forced re-run
    again = shadow.shadow_casual_v2(ctx, H - HOUR, H)
    assert again == {"hour": "2026-12-20T10:00:00Z", "logged": 0, "reason": "already logged"}
    assert len(logged_rows(ctx)) == 3  # no duplicates, and the first scores stand
    assert {r["logged_at"] for r in logged_rows(ctx)} == {H + timedelta(minutes=12)}


def test_a_fault_is_logged_and_the_task_still_succeeds(tmp_path, capsys):
    ctx = make_context(tmp_path / "lake", now=H + timedelta(minutes=12))  # an empty lake
    out = shadow.shadow_casual_v2(ctx, H - HOUR, H)
    assert "no idea rows" in out["unavailable"]
    event = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert event["event"] == "shadow_unavailable" and "no idea rows" in event["error"]
    assert logged_rows(ctx) == []


def _raise(*args, **kwargs):
    raise MemoryError("the shadow blew up")


def _publish(ctx, start, end):
    return {"status": "success", "deployed": True}


def test_a_raising_shadow_cannot_fail_the_run_or_delay_the_publish(lake_root, monkeypatch, capsys):
    monkeypatch.setattr(shadow, "shadow_hour", _raise)
    publish = dataclasses.replace(tasks.REGISTRY["publish"], fn=_publish)
    monkeypatch.setitem(tasks.REGISTRY, "publish", publish)
    ctx = make_context(lake_root)
    code = tasks.hourly(ctx, FIXTURE_END, only={"publish", "shadow_casual_v2"})
    assert code == 0
    runs = {r["task"]: r for r in ctx.lake.read(ops.TASK_RUNS).to_pylist()}
    assert runs["hourly"]["status"] == "success"
    assert json.loads(runs["hourly"]["detail"])["failed_task"] is None
    assert runs["shadow_casual_v2"]["status"] == "success"
    assert "MemoryError" in json.loads(runs["shadow_casual_v2"]["detail"])["unavailable"]
    # The publish had finished before the shadow started.
    assert runs["publish"]["finished_at"] <= runs["shadow_casual_v2"]["started_at"]
    assert '"event": "shadow_unavailable"' in capsys.readouterr().out


def test_r2_requests_are_bounded_and_a_local_lake_is_left_as_it_is(tmp_path):
    from ge_intel.lake import Lake
    from ge_intel.objects import LocalStore

    local = Lake(root=str(tmp_path), store=LocalStore(tmp_path))
    assert shadow.bounded(local) is local
    r2 = Lake(root="s3://b", store=LocalStore(tmp_path), storage_options={"AWS_REGION": "auto"})
    limited = shadow.bounded(r2)
    assert limited.storage_options == {"AWS_REGION": "auto", **shadow.R2_LIMITS}
    assert r2.storage_options == {"AWS_REGION": "auto"}  # the run's own lake is unchanged
    assert limited.commits is r2.commits  # the shadow's commit is in the run's record


class RustPanic(BaseException):
    """What pyo3 raises for a panic inside delta-rs: not an Exception."""


def _panic(*args, **kwargs):
    raise RustPanic("called `Option::unwrap()` on a `None` value")


def test_a_panic_inside_the_engine_cannot_fail_the_run(lake_root, monkeypatch, capsys):
    monkeypatch.setattr(shadow, "shadow_hour", _panic)
    publish = dataclasses.replace(tasks.REGISTRY["publish"], fn=_publish)
    monkeypatch.setitem(tasks.REGISTRY, "publish", publish)
    ctx = make_context(lake_root)
    assert tasks.hourly(ctx, FIXTURE_END, only={"publish", "shadow_casual_v2"}) == 0
    runs = {r["task"]: r for r in ctx.lake.read(ops.TASK_RUNS).to_pylist()}
    assert runs["hourly"]["status"] == runs["shadow_casual_v2"]["status"] == "success"
    assert "RustPanic" in capsys.readouterr().out


def test_an_interrupt_still_stops_the_task(tmp_path, monkeypatch):
    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(shadow, "shadow_hour", interrupt)
    with pytest.raises(KeyboardInterrupt):
        shadow.shadow_casual_v2(make_context(tmp_path), H - HOUR, H)


def test_the_shadow_runs_after_publish_and_score_paper():
    names = list(tasks.REGISTRY)
    assert names[-2:] == ["score_paper", "shadow_casual_v2"]
    task = tasks.REGISTRY["shadow_casual_v2"]
    assert task.cadence == "hourly" and task.writes == (shadow.TABLE,)
    assert set(task.upstream) == {"publish", "score_paper"}


def test_the_kill_switch_turns_the_task_off(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(shadow, "shadow_hour", lambda *a: called.append(a) or {})
    monkeypatch.setenv(shadow.SWITCH, "off")
    assert shadow.shadow_casual_v2(None, H - HOUR, H) == {"skipped": "GE_SHADOW_CASUAL_V2=off"}
    assert called == []
    for value in ("", "on"):  # unset in the workflow: the variable arrives empty
        monkeypatch.setenv(shadow.SWITCH, value)
        shadow.shadow_casual_v2(make_context(tmp_path), H - HOUR, H)
    assert len(called) == 2


def _stall(*args):
    time.sleep(60)


def test_the_task_has_its_own_time_limit(tmp_path):
    ctx = make_context(tmp_path)
    assert shadow.time_limit(ctx) == pytest.approx(180, abs=1)  # no run budget: 3 minutes
    ctx.deadline = datetime.now(UTC) + timedelta(seconds=10)
    assert shadow.time_limit(ctx) == pytest.approx(130, abs=1)  # 2 minutes past the budget
    ctx.deadline = datetime.now(UTC) - timedelta(minutes=5)
    assert shadow.time_limit(ctx) == 0.0


def test_a_child_process_answers_and_carries_its_fault():
    assert shadow.run_limited(60, math.sqrt, 4.0) == 2.0
    with pytest.raises(RuntimeError, match="ValueError"):
        shadow.run_limited(60, math.sqrt, -1.0)


def test_a_child_past_its_limit_is_stopped():
    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        shadow.run_limited(1, time.sleep, 60)
    assert time.monotonic() - t0 < 30  # stopped, not waited for


def test_the_child_process_logs_the_hour_and_hands_back_its_commit(tmp_path):
    ctx = lake_with_inputs(tmp_path / "lake")
    child_lake = dataclasses.replace(ctx.lake, store=None, commits=[])
    meta = ctx.metadata("shadow_casual_v2", H - HOUR, H)
    out = shadow.run_limited(120, shadow._in_child, child_lake, H, ctx.now(), meta)
    assert out["logged"] == 3
    assert [c["table"] for c in out["commits"]] == [shadow.TABLE]
    assert len(logged_rows(ctx)) == 3


def test_a_stalled_shadow_against_r2_is_stopped_and_the_run_succeeds(
    lake_root, monkeypatch, capsys
):
    """A store that answers, but slowly: the task is stopped at its limit, and the publish, the
    run's record and its exit code are as they would be without it."""
    r2 = dataclasses.replace  # the R2 path: a lake with storage options
    monkeypatch.setattr(shadow, "bounded", lambda lake: r2(lake, storage_options={"x": "y"}))
    monkeypatch.setattr(shadow, "_in_child", _stall)
    monkeypatch.setattr(shadow, "time_limit", lambda ctx: 2.0)
    publish = dataclasses.replace(tasks.REGISTRY["publish"], fn=_publish)
    monkeypatch.setitem(tasks.REGISTRY, "publish", publish)
    ctx = make_context(lake_root)
    t0 = time.monotonic()
    assert tasks.hourly(ctx, FIXTURE_END, only={"publish", "shadow_casual_v2"}) == 0
    assert time.monotonic() - t0 < 30
    runs = {r["task"]: r for r in ctx.lake.read(ops.TASK_RUNS).to_pylist()}
    assert runs["hourly"]["status"] == runs["publish"]["status"] == "success"
    assert runs["shadow_casual_v2"]["status"] == "success"
    assert "TimeoutError" in json.loads(runs["shadow_casual_v2"]["detail"])["unavailable"]
    assert '"event": "shadow_unavailable"' in capsys.readouterr().out


def test_the_weekly_maintenance_leaves_the_shadow_log_alone(tmp_path, monkeypatch):
    """A broken shadow log cannot fail the run through `maintain`, switched on or off."""
    from ge_intel import maintain

    assert shadow.TABLE not in maintain.TABLES + maintain.DAILY_TABLES
    ctx = lake_with_inputs(tmp_path / "lake")
    assert shadow.shadow_casual_v2(ctx, H - HOUR, H)["logged"] == 3
    lost = next((tmp_path / "lake" / shadow.TABLE).rglob("*.parquet"))
    one = pa.Table.from_pylist(logged_rows(ctx)[:1], schema=shadow.SCHEMA)
    ctx.lake.write(shadow.TABLE, one, mode="append", partition_by=["snapshot_date"])
    lost.unlink()  # a live file lost: compacting the day would fail
    monday = datetime(2026, 12, 21, 1, tzinfo=UTC)
    for value in ("off", ""):
        monkeypatch.setenv(shadow.SWITCH, value)
        run = make_context(tmp_path / "lake", now=monday + timedelta(minutes=12))
        assert tasks.hourly(run, monday, only={"maintain", "shadow_casual_v2"}, force=True) == 0
        runs = {
            r["task"]: r
            for r in run.lake.read(ops.TASK_RUNS).to_pylist()
            if r["run_id"] == run.run_id
        }
        assert runs["maintain"]["status"] == runs["hourly"]["status"] == "success"


def test_the_workflow_passes_the_kill_switch_to_the_run():
    workflow = Path(__file__).parents[1] / ".github" / "workflows" / "hourly.yml"
    assert "GE_SHADOW_CASUAL_V2: ${{ vars.GE_SHADOW_CASUAL_V2 }}" in workflow.read_text()


def test_the_artefact_loads_from_the_installed_package():
    raw = resources.files("ge_intel").joinpath("models/casual-v2.json").read_bytes()
    model = shadow.load_model()
    assert json.loads(raw)["model_version"] == model["model_version"] == "casual-v2/2026-12-19"
    registration = Path(__file__).parents[1] / "docs" / "registrations" / "casual-v2-shadow.md"
    registered = re.search(r"\*\*SHA-256:\*\* `([0-9a-f]{64})`", registration.read_text())[1]
    assert model["sha256"] == registered
    assert len(model["features"]) == 17
    assert model["coefficients"]["names"] == ["intercept", *model["features"]]
    assert len(model["coefficients"]["values"]) == 18
    assert model["baseline"]["alpha"] == 10 and model["lambda"] == 1.0


def test_the_registered_shadow_days_query_counts_only_main_rows_logged_in_their_hour():
    """The registration's query, run as written in a session on Sydney time: the first shadow
    day is a UTC day, and rows from a branch, a late backfill or another artefact never count."""

    def t(day, hour, minute=0):
        return datetime(2026, 12, day, hour, minute, tzinfo=UTC)

    registration = Path(__file__).parents[1] / "docs" / "registrations" / "casual-v2-shadow.md"
    sql = re.search(
        r"```sql\n(create or replace temp view counted.*?)```", registration.read_text(), re.S
    )[1]
    sha = shadow.load_model()["sha256"]
    rows = [  # snapshot_at, logged_at, artefact, the logging run's code and orchestrator
        (t(21, 5), t(21, 5, 10), sha, "branch", "github-actions"),  # a dispatch from the branch
        (t(20, 10), t(21, 20), sha, "main", "github-actions"),  # an older hour, backfilled
        (t(21, 22), t(21, 22, 10), sha, "main", "local"),  # `ge-intel run` by hand
        (t(21, 6), t(21, 6, 10), "another", "main", "github-actions"),  # another artefact
        (t(22, 3), t(22, 3, 10), sha, "main", "github-actions"),  # the first counted row
        (t(22, 4), t(22, 4, 30), sha, "main", "github-actions"),
    ]
    scores = pa.Table.from_pylist(
        [{"snapshot_at": s, "logged_at": lg, "artefact_sha256": a} for s, lg, a, _, _ in rows]
    )
    runs = pa.Table.from_pylist(
        [
            {
                "task": "shadow_casual_v2",
                "status": "success",
                "interval_end": s,
                "detail": json.dumps({"logged": 100}),
                "orchestrator": o,
                "code_version": c,
            }
            for s, _, _, c, o in rows
        ]
    )
    con = duckdb.connect()
    con.sql("set TimeZone = 'Australia/Sydney'")
    con.register("shadow_scores", scores)
    con.register("task_runs", runs)
    con.register("main_commits", pa.table({"sha": ["main"]}))
    *views, query = [q for q in sql.split(";") if q.strip()]
    for q in views:
        con.execute(q)
    assert con.sql("select count(*) from counted").fetchone()[0] == 2
    first = con.sql(query).fetchone()[0]
    assert first == datetime(2026, 12, 23, tzinfo=UTC)
    # The day in the session's time zone, as first registered, would have been 13:00 UTC.
    naive = con.sql("select date_trunc('day', min(logged_at)) + interval 1 day from counted")
    assert naive.fetchone()[0] == datetime(2026, 12, 22, 13, tzinfo=UTC)
