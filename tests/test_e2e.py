"""End to end on recorded fixtures: every task, dbt included, on a local Delta lake.

Runs the scheduler once for the fixture hour, then checks what M1's acceptance criteria and
the task contract (ADR-0004) promise: no duplicate (item, bucket) rows, an idempotent re-run,
a valid v1 contract, tables on the S1 protocol baseline.
"""

import copy
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import FIXTURE_END, make_context

from ge_intel import ingest, maintain, publish, tasks
from ge_intel.build import SNAPSHOT
from ge_intel.lake import content_hash
from ge_intel.ops import TASK_RUNS


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    root = tmp_path_factory.mktemp("e2e")
    dist = root / "dist"
    mp = pytest.MonkeyPatch()
    mp.setenv("GE_DIST_DIR", str(dist))
    mp.delenv("GE_DEPLOY", raising=False)
    ctx = make_context(root / "lake")
    code = tasks.hourly(ctx, FIXTURE_END)
    yield {"ctx": ctx, "code": code, "root": root / "lake", "dist": dist}
    mp.undo()


def test_hourly_run_succeeds(run):
    assert run["code"] == 0
    rows = run["ctx"].lake.read(TASK_RUNS).to_pylist()
    status = {r["task"]: r["status"] for r in rows}
    assert status == {
        "ingest_mapping": "success",
        "ingest_5m": "success",
        "ingest_latest": "success",
        "build_snapshot": "success",
        "publish": "built",  # no deploy outside the scheduled workflow
        "score_paper": "success",  # nothing to score yet: no idea's horizon has closed
        "shadow_casual_v2": "success",  # no record yet: logged as unavailable, never a failure
        "check_duplicates": "success",
        "compact_daily": "success",
        "maintain": "success",
        "hourly": "success",
    }


def test_every_fixture_row_landed_once(run):
    prices = run["ctx"].lake.read(ingest.PRICES)
    expected = sum(len(p["data"]) for p in run["ctx"].client.transport.buckets.values())
    assert prices.num_rows == expected
    assert maintain._dupes(prices, ["bucket_start", "item_id"]) == 0


def test_snapshot_mart_applies_tax_and_limits(run):
    rows = {r["item_id"]: r for r in run["ctx"].lake.read(SNAPSHOT).to_pylist()}
    bond, lobster, tbow = rows[13190], rows[379], rows.get(20997)
    assert bond["tax_exempt"] and bond["tax_per_item"] == 0
    assert lobster["tax_exempt"]
    if tbow and tbow["sell_price"]:
        assert tbow["tax_per_item"] == min(tbow["sell_price"] * 2 // 100, 5_000_000)
    for r in rows.values():
        if r["feasible_quantity"] is not None and r["buy_limit"] is not None:
            assert r["feasible_quantity"] <= r["buy_limit"]
        if r["net_margin"] is not None:
            assert r["net_margin"] <= r["sell_price"] - r["buy_price"]
        assert r["data_grade"] in "ABC" and r["data_grade_reason"]
        if r["is_idea"]:
            assert r["data_grade"] in "AB" and r["net_gp"] > 0


def test_bond_keeps_its_row_and_grade_but_is_never_an_idea(run):
    rows = {r["item_id"]: r for r in run["ctx"].lake.read(SNAPSHOT).to_pylist()}
    bond = rows[13190]
    # The fixture hour reproduces the live case: grade A, untaxed, a large positive net GP.
    assert bond["data_grade"] == "A" and bond["tax_per_item"] == 0 and bond["net_gp"] > 0
    assert bond["is_idea"] is False and bond["idea_rank"] is None
    ranks = sorted(r["idea_rank"] for r in rows.values() if r["is_idea"])
    assert ranks == list(range(1, len(ranks) + 1))
    assert all(r["idea_rank"] is None for r in rows.values() if not r["is_idea"])
    snapshot = json.loads((run["dist"] / "ge" / "data" / "v1" / "snapshot.json").read_text())
    assert 13190 not in {i["item_id"] for i in snapshot["ideas"]}
    assert snapshot["counts"]["ideas"] == len(ranks)


def test_rerun_is_a_no_op(run):
    ctx = make_context(run["root"])
    versions = {t: ctx.lake.table(t).version() for t in (ingest.PRICES, ingest.BUCKETS, SNAPSHOT)}
    assert tasks.hourly(ctx, FIXTURE_END) == 0
    assert ctx.client.transport.urls == []  # nothing missing, nothing re-fetched
    assert {t: ctx.lake.table(t).version() for t in versions} == versions


def test_forced_rebuild_reproduces_the_same_snapshot(run, monkeypatch):
    monkeypatch.setenv("GE_DIST_DIR", str(run["dist"]))
    ctx = make_context(run["root"])
    keys = ["snapshot_at", "item_id"]
    before = content_hash(ctx.lake.read(SNAPSHOT), keys)
    rows: list = []
    tasks.run_task(
        ctx, "build_snapshot", FIXTURE_END - timedelta(hours=1), FIXTURE_END, force=True, rows=rows
    )
    assert content_hash(ctx.lake.read(SNAPSHOT), keys) == before


def test_published_files_meet_the_v1_contract(run):
    data = run["dist"] / "ge" / "data" / "v1"
    snapshot = json.loads((data / "snapshot.json").read_text())
    status = json.loads((data / "status.json").read_text())
    publish.validate("snapshot", snapshot)
    publish.validate("status", status)
    assert snapshot["data_as_of"] == "2026-10-19T22:00:00Z"
    assert [i["rank"] for i in snapshot["ideas"]] == list(range(1, len(snapshot["ideas"]) + 1))
    assert all(
        a["net_gp"] >= b["net_gp"]
        for a, b in zip(snapshot["ideas"], snapshot["ideas"][1:], strict=False)
    )
    assert status["stale_after_minutes"] == 120
    assert (run["dist"] / "_headers").exists() and (run["dist"] / "ge" / "404.html").exists()
    assert "static.cloudflareinsights.com" in (run["dist"] / "_headers").read_text()


def test_contract_violations_are_refused(run):
    snapshot = json.loads((run["dist"] / "ge" / "data" / "v1" / "snapshot.json").read_text())
    broken = copy.deepcopy(snapshot)
    broken["ideas"][0]["data_grade"] = "C"  # grade C ideas are never published
    with pytest.raises(publish.ContractViolation):
        publish.validate("snapshot", broken)
    broken = copy.deepcopy(snapshot)
    broken["data_as_of"] = "2026-10-19 22:00"  # not UTC ISO 8601
    with pytest.raises(publish.ContractViolation):
        publish.validate("snapshot", broken)


def test_weekly_maintenance_applies_the_accepted_retention(run):
    rows = run["ctx"].lake.read(TASK_RUNS).to_pylist()
    detail = json.loads(next(r["detail"] for r in rows if r["task"] == "maintain"))
    assert all(rule["applied"] for rule in detail["retention"].values())  # ADR-0019, accepted
    assert detail["tables"][SNAPSHOT]["files"] >= 1 and detail["tables"][SNAPSHOT]["bytes"] > 0


def test_tables_stay_on_the_s1_protocol_baseline(run):
    for name in (ingest.PRICES, ingest.BUCKETS, ingest.LATEST, ingest.ITEMS, SNAPSHOT, TASK_RUNS):
        protocol = run["ctx"].lake.table(name).protocol()
        assert (protocol.min_reader_version, protocol.min_writer_version) == (1, 2), name
        assert not protocol.reader_features and not protocol.writer_features, name


def test_the_paper_record_page_data_ships_with_the_site(run):
    data = run["dist"] / "ge" / "data" / "v1"
    doc = json.loads((data / "paper.json").read_text())
    publish.validate("paper", doc)
    # The fixture lake has no idea whose 24 hours are over, so nothing is scored yet.
    assert doc["available"] is True and doc["totals"] is None and doc["days"] == []
    assert (data / "schema" / "paper.schema.json").exists()
    assert (run["dist"] / "ge" / "methodology" / "index.html").exists()


def test_the_anomaly_feed_ships_with_the_site(run):
    data = run["dist"] / "ge" / "data" / "v1"
    doc = json.loads((data / "anomalies.json").read_text())
    publish.validate("anomalies", doc)
    # The fixture lake holds one day of prices, short of the 72 hours a move needs, so the
    # feed is live and empty.
    assert doc["available"] is True and doc["episodes"] == []
    assert doc["data_as_of"] == "2026-10-19T22:00:00Z"
    assert (data / "schema" / "anomalies.schema.json").exists()
    assert (run["dist"] / "ge" / "anomalies" / "index.html").exists()
    rows = run["ctx"].lake.read(TASK_RUNS).to_pylist()
    detail = json.loads(next(r["detail"] for r in rows if r["task"] == "publish"))
    assert detail["anomaly_feed"] == "published" and detail["anomaly_feed_seconds"] >= 0


def test_a_failing_anomaly_feed_never_stops_the_hour(run, monkeypatch, tmp_path):
    from ge_intel import anomaly_feed

    def boom(*args):
        raise RuntimeError("injected")

    monkeypatch.setattr(anomaly_feed, "compute", boom)
    monkeypatch.setenv("GE_DIST_DIR", str(tmp_path / "dist"))
    out = publish.publish(make_context(run["root"]), FIXTURE_END - timedelta(hours=1), FIXTURE_END)
    assert out["status"] == "built" and out["anomaly_feed"] == "failed"
    data = tmp_path / "dist" / "ge" / "data" / "v1"
    publish.validate("snapshot", json.loads((data / "snapshot.json").read_text()))
    doc = json.loads((data / "anomalies.json").read_text())
    assert doc["available"] is False and doc["unavailable_reason"] == "failed"


def test_publish_hands_the_run_budget_to_the_deploy(run, monkeypatch, tmp_path):
    # The deploy's retries stop at the run's budget, so the 12-minute step keeps its worst case.
    deadlines = []
    monkeypatch.setattr(publish, "deploy", lambda dist, deadline: deadlines.append(deadline))
    monkeypatch.setenv("GE_DEPLOY", "1")
    monkeypatch.setenv("GE_DIST_DIR", str(tmp_path / "dist"))
    ctx = make_context(run["root"])
    ctx.deadline = datetime.now(UTC) + tasks.RUN_BUDGET
    out = publish.publish(ctx, FIXTURE_END - timedelta(hours=1), FIXTURE_END)
    assert out["status"] == "success" and deadlines == [ctx.deadline]


def test_every_page_carries_the_attribution():
    # ADR-0013 puts the attribution on the site. Each page has its own copy, as there is no
    # build step to share one, so every copy must use the words the published files use.
    pages = sorted((publish.ROOT / "site/src/ge").rglob("index.html"))
    for phrase in (
        "(RuneLite data before 30 September 2026, Jagex data after)",
        "CC BY-NC-SA 3.0",
        "Old School RuneScape is a trademark of Jagex Ltd",
    ):
        assert phrase in publish.ATTRIBUTION
        for page in pages:
            assert phrase in page.read_text(), (page, phrase)
