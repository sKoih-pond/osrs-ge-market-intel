"""AT6: the published anomaly feed (synthetic prices only).

The feed adds three things to the scan (tests/test_anomaly.py): the Data grade join, one entry
per episode, and a fail-soft place in `publish`. Each fault the scan holds back is injected
again here and must not reach the feed's document.
"""

from __future__ import annotations

import copy
import json
import time
from datetime import UTC, datetime, timedelta

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from test_anomaly import (
    FIRST,
    FIVE_MIN,
    HOUR,
    TARGET,
    H,
    _drop_fillers_in,
    _low_side_only_in_last_bucket,
    chain,
    in_hours,
    make_prices,
    move,
)

from ge_intel import anomaly, anomaly_feed, publish
from ge_intel.anomaly import derive_outages
from ge_intel.ingest import PRICES
from ge_intel.lake import Lake
from ge_intel.objects import LocalStore

END = H + HOUR  # the feed for the hour ending here scans the 24 hours before it
GEN = END + timedelta(minutes=8)


def manifest_for(prices, end=END) -> pa.Table:
    """The bucket manifest ingest would have written: its outage rule over the prices."""
    out = derive_outages(prices, end).column("bucket_start").to_pylist()
    return pa.table(
        {"bucket_start": pa.array(out, anomaly.TS), "status": pa.array(["outage"] * len(out))}
    )


def mart(grades: dict[datetime, str], item=TARGET, name="Test item") -> list[dict]:
    """Mart rows keyed as the mart writes them: the row for hour T has snapshot_at T + 1h."""
    return [
        {
            "item_id": item,
            "snapshot_at": hour + HOUR,
            "price_window_start": hour,
            "data_grade": g,
            "name": name,
        }
        for hour, g in grades.items()
    ]


def graded(*hours, grade="B") -> list[dict]:
    return mart({h: grade for h in hours})


ALL_B = graded(*[END - k * HOUR for k in range(1, 27)])


def feed_body(prices, rows=ALL_B, end=END, manifest=None):
    return anomaly_feed.body(
        prices, rows, manifest_for(prices, end) if manifest is None else manifest, end
    )


def doc_for(body):
    return anomaly_feed.document(body, END, GEN, publish.ATTRIBUTION, publish.LICENCE)


# --- the grade join ---------------------------------------------------------------------------


def test_a_clean_move_on_grade_b_data_is_one_episode():
    body = feed_body(make_prices(move(1.2)))
    (e,) = body["episodes"]
    assert e["item_id"] == TARGET and e["name"] == "Test item" and e["direction"] == "up"
    assert e["data_grade"] == "B" and e["ongoing"] is True
    assert e["first_alert_hour"] == e["last_alert_hour"] == H and e["alert_hours"] == 1
    assert e["persistence_hours"] == 2 and e["moving_since"] == H - HOUR
    assert e["move_percent"] == pytest.approx(20, abs=1.5) and e["z"] >= 3
    assert "Data grade B" in e["evidence"]
    counts = body["counts"]
    assert counts["alert_hours"] == 1 and counts["episodes"] == counts["episodes_ongoing"] == 1
    assert counts["held_back_hours"] == 0 and counts["grade_unknown_hours"] == 0


def test_the_card_shows_the_worse_of_the_two_checked_grades():
    """The gate relied on both hours, so the card never shows a better grade than either."""
    rows = ALL_B + graded(H, grade="A")  # the alert hour has a B row and an A row: B, the worse
    assert feed_body(make_prices(move(1.2)), rows)["episodes"][0]["data_grade"] == "B"
    rows = [r for r in ALL_B if r["price_window_start"] != H] + graded(H, grade="A")
    (e,) = feed_body(make_prices(move(1.2)), rows)["episodes"]  # hour before B, alert hour A
    assert e["data_grade"] == "B"
    assert "Data grade A" in e["evidence"] and "Data grade B in the hour before" in e["evidence"]


def test_duplicate_price_rows_keep_the_whole_feed_off():
    """A bucket stored twice counts as two trades and two buckets in the scan, and a doubled
    spike survives its trim (review round 3), so duplicates publish no feed at all."""
    prices = make_prices(move(1.2))
    hour = pc_rows_in_hour(prices, H)
    doubled = pa.concat_tables([prices, hour.slice(0, 1)])
    with pytest.raises(anomaly_feed.FeedUnavailable, match="1 duplicate price rows"):
        feed_body(doubled)
    feed_body(prices)  # the same prices once each are fine


def pc_rows_in_hour(prices, hour):
    import pyarrow.compute as pc

    starts = prices["bucket_start"]
    keep = pc.and_(
        pc.greater_equal(starts, pa.scalar(hour, starts.type)),
        pc.less(starts, pa.scalar(hour + HOUR, starts.type)),
    )
    return prices.filter(keep)


def test_no_grade_is_not_grade_a_or_b():
    body = feed_body(make_prices(move(1.2)), rows=[])
    assert body["episodes"] == [] and body["counts"]["alert_hours"] == 0
    assert body["counts"]["grade_unknown_hours"] == 1


def test_both_checked_hours_need_a_grade():
    body = feed_body(make_prices(move(1.2)), rows=graded(H))  # the hour before has none
    assert body["episodes"] == [] and body["counts"]["grade_unknown_hours"] == 1


def test_the_grade_is_keyed_on_the_hour_s_start_not_the_snapshot_time():
    prices = make_prices(move(1.2))
    # Grade C for the hour after the alert (snapshot_at H + 2h) does not touch hour H ...
    rows = graded(H - HOUR, H) + mart({H + HOUR: "C"})
    assert len(feed_body(prices, rows)["episodes"]) == 1
    # ... while grade C for hour H itself (snapshot_at H + 1h) holds it back.
    body = feed_body(prices, graded(H - HOUR) + mart({H: "C"}))
    assert body["episodes"] == [] and body["counts"]["held_back_by_reason"]["grade_c"] == 1


def test_of_two_rows_for_an_hour_the_worse_grade_counts():
    rows = graded(H - HOUR, H, grade="A") + mart({H: "C"})
    assert feed_body(make_prices(move(1.2)), rows)["episodes"] == []


# --- precision: every hold-back reason keeps its fault out of the feed -------------------------


def _stops_early(item, b, row):
    if item == TARGET and in_hours(b, H) and b >= H + 5 * FIVE_MIN:
        row["avg_high_price"], row["high_volume"] = None, 0
    return row


def _spike(item, b, row):
    if item == TARGET and b in (H - HOUR + 6 * FIVE_MIN, H + 6 * FIVE_MIN):
        row["avg_high_price"] *= 2
        row["avg_low_price"] *= 2
        row["high_volume"] = row["low_volume"] = 500
    return row


def _young(item, b, row):
    return None if item == TARGET and b < H - timedelta(days=2) else row


FAULTS = {
    "outage": (chain(move(1.2), _drop_fillers_in(H - HOUR + 3 * FIVE_MIN)), ALL_B),
    "grade_c": (move(1.2), graded(H - HOUR) + mart({H: "C"})),
    "single_trade": (chain(move(1.2), _low_side_only_in_last_bucket), ALL_B),
    "stale_side": (chain(move(1.2), _stops_early), ALL_B),
    "one_bucket_spike": (_spike, ALL_B),
    "one_sided": (move(1.2, low=False), ALL_B),
    "no_history": (chain(move(1.2), _young), ALL_B),
}


def test_every_reason_has_a_feed_level_fault():
    assert tuple(FAULTS) == anomaly.REASONS


@pytest.mark.parametrize("reason", anomaly.REASONS)
def test_no_data_fault_reaches_the_feed(reason):
    edit, rows = FAULTS[reason]
    body = feed_body(make_prices(edit), rows)
    doc = doc_for(body)
    publish.validate("anomalies", doc)
    assert doc["episodes"] == [] and doc["counts"]["alert_hours"] == 0
    assert TARGET not in {e["item_id"] for e in doc["episodes"]}
    assert doc["counts"]["held_back_by_reason"][reason] >= 1
    assert doc["counts"]["held_back_hours"] >= 1


# --- episodes ---------------------------------------------------------------------------------


def test_a_long_move_is_one_episode_with_its_latest_figures():
    hours = tuple(H - k * HOUR for k in range(5, -1, -1))  # six hours moved, five alert hours
    body = feed_body(make_prices(move(1.2, hours=hours)))
    (e,) = body["episodes"]
    assert e["alert_hours"] == 5 and e["first_alert_hour"] == H - 4 * HOUR
    assert e["last_alert_hour"] == H and e["ongoing"] is True
    assert e["persistence_hours"] == 6 and e["moving_since"] == H - 5 * HOUR
    assert body["counts"]["alert_hours"] == 5 and body["counts"]["episodes"] == 1


def test_a_fault_in_the_latest_hour_ends_the_episode_before_it():
    # Moved for three hours; the newest hour has an outage. Its alert hour before still shows,
    # with that hour's figures, and the episode is not ongoing.
    hours = (H - 2 * HOUR, H - HOUR, H)
    prices = make_prices(chain(move(1.2, hours=hours), _drop_fillers_in(H + 3 * FIVE_MIN)))
    body = feed_body(prices)
    (e,) = body["episodes"]
    assert e["last_alert_hour"] == H - HOUR and e["alert_hours"] == 1
    assert e["ongoing"] is False and e["persistence_hours"] == 2
    assert e["moving_since"] == H - 2 * HOUR
    assert body["counts"]["held_back_by_reason"]["outage"] == 1


def test_a_held_back_hour_splits_a_move_into_two_episodes():
    # Moved from H - 3h to H + 1h; an outage in H - 1h holds back H - 1h and H (each checks it).
    end = H + 2 * HOUR
    hours = tuple(H + k * HOUR for k in range(-3, 2))
    prices = make_prices(
        chain(move(1.2, hours=hours), _drop_fillers_in(H - HOUR + 3 * FIVE_MIN)), end=end
    )
    rows = graded(*[end - k * HOUR for k in range(1, 27)])
    body = feed_body(prices, rows, end=end)
    first, second = sorted(body["episodes"], key=lambda e: e["last_alert_hour"])
    assert (first["first_alert_hour"], first["last_alert_hour"]) == (H - 2 * HOUR, H - 2 * HOUR)
    assert (second["first_alert_hour"], second["last_alert_hour"]) == (H + HOUR, H + HOUR)
    assert first["ongoing"] is False and second["ongoing"] is True
    assert body["counts"]["held_back_hours"] == 2


def alert(item, hour, direction="up", z=4.0):
    return {
        "item_id": item,
        "hour": hour,
        "direction": direction,
        "move_percent": 10.0 if direction == "up" else -10.0,
        "z": z if direction == "up" else -z,
        "persistence_hours": 2,
        "high_volume": 10,
        "low_volume": 10,
        "data_grade": "A",
        "evidence": ["x"],
    }


def test_episodes_break_on_a_gap_or_a_change_of_direction():
    alerts = [
        alert(1, H - 3 * HOUR),
        alert(1, H - 2 * HOUR),  # one episode: 2 hours
        alert(1, H, "down"),  # the other way: a new one
        alert(2, H - 3 * HOUR),
        alert(2, H - HOUR),  # a gap: a new one
    ]
    eps = anomaly_feed.group_episodes(alerts, END)
    assert [(e["item_id"], e["direction"], e["alert_hours"]) for e in eps] == [
        (1, "down", 1),
        (1, "up", 2),
        (2, "up", 1),
        (2, "up", 1),
    ]


def test_ongoing_first_then_newest_then_strongest_and_the_list_is_capped(monkeypatch):
    monkeypatch.setattr(anomaly_feed, "MAX_EPISODES", 3)
    alerts = [
        alert(1, H - 5 * HOUR, z=9),
        alert(2, H, z=3.5),
        alert(3, H, z=8),
        alert(4, H - HOUR, z=20),
    ]
    grades = mart({h: "A" for h in (H - 6 * HOUR, H - 5 * HOUR, H - 2 * HOUR, H - HOUR, H)})
    rows = [dict(r, item_id=i) for i in (1, 2, 3, 4) for r in grades]
    body = anomaly_feed.summarise(alerts, [], rows, {}, END)
    assert [e["item_id"] for e in body["episodes"]] == [3, 2, 4]
    assert body["counts"]["episodes"] == 4 and body["counts"]["episodes_listed"] == 3
    assert body["episodes"][0]["name"] == "Item 3"  # no name in the mart: the id


# --- the document and its contract ------------------------------------------------------------


def test_the_document_meets_its_contract_and_carries_the_licence():
    doc = doc_for(feed_body(make_prices(move(1.2))))
    publish.validate("anomalies", doc)
    assert doc["available"] is True and doc["contract"] == "ge-intel/v1/anomalies"
    assert doc["licence"]["name"] == "CC BY-NC-SA 3.0" and "CC BY-NC-SA" in doc["attribution"]
    assert doc["window"] == {"start": "2026-12-08T13:00:00Z", "end": "2026-12-09T13:00:00Z"}
    assert doc["episodes"][0]["last_alert_hour"] == "2026-12-09T12:00:00Z"
    assert doc["detector"]["reasons"] == list(anomaly.REASONS)
    json.dumps(doc, allow_nan=False)


@pytest.mark.parametrize("reason", ["switched_off", "out_of_time", "timed_out", "failed"])
def test_an_unavailable_feed_meets_the_contract(reason):
    doc = anomaly_feed.document(None, END, GEN, publish.ATTRIBUTION, publish.LICENCE, reason)
    publish.validate("anomalies", doc)
    assert doc["available"] is False and doc["unavailable_reason"] == reason
    assert "episodes" not in doc and "counts" not in doc and doc["licence"]


def test_the_contract_refuses_what_the_feed_must_never_show():
    doc = doc_for(feed_body(make_prices(move(1.2))))
    for change in (
        lambda d: d["episodes"][0].update(data_grade="C"),
        lambda d: d["episodes"][0].update(data_grade="unknown"),
        lambda d: d["episodes"][0].update(persistence_hours=1),
        lambda d: d.pop("episodes"),
        lambda d: d.pop("licence"),
        lambda d: d.update(available=False),  # unavailable with episodes and no reason
    ):
        broken = copy.deepcopy(doc)
        change(broken)
        with pytest.raises(publish.ContractViolation):
            publish.validate("anomalies", broken)


# --- fail soft: the hour goes live whatever the feed does ------------------------------------


def remote_lake() -> Lake:  # storage options set: the feed takes the child-process path
    return Lake(root="s3://none", store=None, storage_options={"AWS_ENDPOINT_URL": "http://x"})


class FakeCtx:
    def __init__(self, lake=None, deadline=None):
        self.lake = lake or remote_lake()
        self.deadline = deadline


EMPTY_MANIFEST = pa.table(
    {"bucket_start": pa.array([], anomaly.TS), "status": pa.array([], pa.string())}
)


def run_feed(ctx, manifest=EMPTY_MANIFEST):
    return anomaly_feed.feed(
        ctx, END, GEN, manifest, None, publish.ATTRIBUTION, publish.LICENCE, publish.validate
    )


def test_a_fault_publishes_the_feed_as_unavailable(monkeypatch, capsys):
    def boom(*a, **k):
        raise ValueError("bad prices")

    monkeypatch.setattr(anomaly_feed, "compute", boom)
    lake = Lake(root="/nonexistent", store=None)  # local: runs in this process
    doc = run_feed(FakeCtx(lake))
    assert doc["available"] is False and doc["unavailable_reason"] == "failed"
    assert "anomaly_feed_unavailable" in capsys.readouterr().out


def test_a_timeout_publishes_the_feed_as_unavailable(monkeypatch):
    def slow(seconds, fn, *args):
        raise TimeoutError("no answer within 90 s; stopped")

    monkeypatch.setattr(anomaly_feed, "run_limited", slow)
    doc = run_feed(FakeCtx())
    assert doc["available"] is False and doc["unavailable_reason"] == "timed_out"


def test_the_feed_skips_its_hour_when_the_run_has_no_time_left():
    soon = datetime.now(UTC) + timedelta(seconds=anomaly_feed.MIN_SECONDS - 5)
    assert run_feed(FakeCtx(deadline=soon))["unavailable_reason"] == "out_of_time"


def test_the_feed_never_runs_past_the_run_s_budget():
    """The deploy comes after the feed, so the feed's limit ends at the budget, not after it."""
    deadline = datetime.now(UTC) + timedelta(seconds=40)
    assert 30 < anomaly_feed.time_limit(FakeCtx(deadline=deadline)) <= 40
    assert anomaly_feed.time_limit(FakeCtx()) == anomaly_feed.LIMIT.total_seconds()


def test_the_kill_switch(monkeypatch):
    monkeypatch.setenv(anomaly_feed.SWITCH, "off")
    assert run_feed(FakeCtx())["unavailable_reason"] == "switched_off"


def test_a_document_the_contract_rejects_is_never_published(monkeypatch):
    bad = {"counts": {"alert_hours": -1}, "episodes": []}
    monkeypatch.setattr(anomaly_feed, "compute", lambda *a: bad)
    lake = Lake(root="/nonexistent", store=None)
    assert run_feed(FakeCtx(lake))["unavailable_reason"] == "failed"


def test_run_limited_stops_a_slow_child():
    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        anomaly_feed.run_limited(1, time.sleep, 30)
    assert time.monotonic() - t0 < 20


def test_run_limited_answers_and_carries_a_fault_back():
    assert anomaly_feed.run_limited(60, int, "2") == 2
    with pytest.raises(RuntimeError, match="ValueError"):
        anomaly_feed.run_limited(60, int, "x")


def test_the_child_process_path_reads_and_scans_a_lake(tmp_path):
    """The spawned child gets its arguments and returns its answer intact (pickling, imports)."""
    lake = Lake(root=str(tmp_path), store=LocalStore(tmp_path))
    prices = make_prices(move(1.2))
    lake.write(PRICES, prices, mode="append", partition_by=["bucket_date"])
    child_lake = Lake(root=str(tmp_path), store=None)
    today = tmp_path / "today.parquet"  # as `feed` hands the child today's rows: by file
    pq.write_table(pa.Table.from_pylist(ALL_B, schema=pa.schema(anomaly_feed._MART_TYPES)), today)
    outages = anomaly_feed.window_outages(manifest_for(prices), END)
    out = anomaly_feed.run_limited(
        120, anomaly_feed.compute_from_file, child_lake, END, outages, str(today)
    )
    assert out == anomaly_feed.compute(child_lake, END, manifest_for(prices), ALL_B)
    (e,) = out["episodes"]
    assert e["item_id"] == TARGET and e["last_alert_hour"] == H


def test_the_child_gets_only_the_window_s_outages():
    old = END - anomaly_feed.READ_WINDOW - HOUR
    manifest = pa.table(
        {
            "bucket_start": pa.array([old, H, H + FIVE_MIN], anomaly.TS),
            "status": pa.array(["outage", "outage", "ok"]),
        }
    )
    got = anomaly_feed.window_outages(manifest, END).column("bucket_start").to_pylist()
    assert got == [H]


def test_the_read_covers_the_history_the_scan_needs(tmp_path):
    lake = Lake(root=str(tmp_path), store=LocalStore(tmp_path))
    lake.write(PRICES, make_prices(first=FIRST), mode="append", partition_by=["bucket_date"])
    got = anomaly_feed.read_prices(lake, END).column("bucket_start").to_pylist()
    assert min(got) == END - anomaly_feed.READ_WINDOW and max(got) == END - FIVE_MIN
    assert anomaly_feed.READ_WINDOW == timedelta(hours=193)


def test_the_page_states_the_detectors_own_figures():
    # The page's definitions are static text, so they read without JavaScript and while the
    # feed is unavailable; each restates a figure of the detector, so a retune that misses the
    # page fails here.
    text = (publish.ROOT / "site/src/ge/anomalies/index.html").read_text()
    z, side = f"{anomaly.Z_MIN:g}", f"{anomaly.OTHER_SIDE_Z_MIN:g}"
    for words in (
        f"Detector {anomaly.VERSION}.",
        f"from the last {anomaly_feed.FEED_HOURS} hours",
        f"previous {anomaly.HISTORY_HOURS // 24} days ({anomaly.HISTORY_HOURS} hourly mids)",
        f"divided by {anomaly.MAD_SCALE} times",
        f"at least {z} either way",
        f"needs at least {side} the same way",
        f"moved at least {z} robust z the same way",
        f"the {anomaly_feed.READ_WINDOW.days} days of prices the feed reads",
        f"more than {anomaly.STALE_MINUTES} minutes",
        f"the move is no longer {z} robust z",
        f"less than {side} robust z",
        f"Fewer than {anomaly.MIN_HISTORY_HOURS} hourly mids",
    ):
        assert words in text, words
    assert anomaly.PERSIST_HOURS == 2 and "at least two hours" in text
    assert "recorded_buckets < 12" in dict(anomaly.RULES)["outage"]
    assert "fewer than 12 buckets recorded" in text
