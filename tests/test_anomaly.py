"""AT6: the anomaly scan never shows a data fault as a market move (synthetic prices only).

Each fault test injects one fault into an otherwise clean two-hour move and checks the move is
held back with that reason alone and is not an alert.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pytest

from ge_intel.anomaly import REASONS, derive_outages, scan
from ge_intel.ingest import PRICES_SCHEMA
from ge_intel.timegrid import FIVE_MIN, HOUR, grid

H = datetime(2026, 12, 9, 12, tzinfo=UTC)  # the hour under test (labelled by its start)
FIRST = H - timedelta(days=8)
TARGET = 100
FILLERS = (1, 2, 3, 4, 5)  # other items, so each bucket has a normal item count
BASE = 10_000.0
TS = pa.timestamp("us", tz="UTC")


def _noise(k: int, item: int) -> float:
    """About +-1%, deterministic, so the history has a small non-zero MAD."""
    return ((k * 7919 + item * 104729) % 21 - 10) / 1000


def make_prices(edit=None, first=FIRST, end=H + HOUR, flat=False) -> pa.Table:
    """Five-minute rows for the target and fillers; `edit(item, bucket, row)` changes or drops
    (returns None) a row before it is stored."""
    rows = []
    for k, b in enumerate(grid(first, end)):
        for item in (TARGET, *FILLERS):
            n = 0.0 if flat and item == TARGET else _noise(k, item)
            row = {
                "bucket_start": b,
                "bucket_date": b.date(),
                "item_id": item,
                "avg_high_price": BASE * (1 + n),
                "high_volume": 50,
                "avg_low_price": BASE * 0.98 * (1 - n),
                "low_volume": 50,
                "regime_id": "test",
                "raw_sha256": "x",
            }
            if edit is not None:
                row = edit(item, b, row)
            if row is not None:
                rows.append(row)
    return pa.Table.from_pylist(rows, schema=PRICES_SCHEMA)


def in_hours(b: datetime, *hours: datetime) -> bool:
    return any(h <= b < h + HOUR for h in hours)


def move(factor: float, hours=(H - HOUR, H), high=True, low=True):
    """Scale the target's prices in the given hours."""

    def edit(item, b, row):
        if item == TARGET and in_hours(b, *hours):
            if high:
                row["avg_high_price"] *= factor
            if low:
                row["avg_low_price"] *= factor
        return row

    return edit


def chain(*edits):
    def edit(item, b, row):
        for e in edits:
            if row is None:
                return None
            row = e(item, b, row)
        return row

    return edit


def run(prices, start=H, end=H + HOUR, **kw):
    alerts, held = scan(prices, start, end, **kw)
    return alerts.to_pylist(), held.to_pylist()


def target(rows, hour=H):
    return [r for r in rows if r["item_id"] == TARGET and r["hour"] == hour]


def assert_held(prices, reason, **kw):
    alerts, held = run(prices, **kw)
    assert target(alerts) == []
    (row,) = target(held)
    assert row["reasons"] == [reason]
    return row


# --- recall ---------------------------------------------------------------------------------


def test_clean_two_hour_move_is_an_alert():
    alerts, held = run(make_prices(move(1.2)), start=H - 2 * HOUR)
    (row,) = target(alerts)
    assert row["direction"] == "up"
    assert row["persistence_hours"] == 2
    assert row["z"] >= 3
    assert row["move_percent"] == pytest.approx(20, abs=1.5)
    assert row["hour"] == H and row["hour"].utcoffset() == timedelta(0)
    assert target(alerts, H - HOUR) == []  # one hour alone is not yet persistent
    assert held == []
    assert {r["item_id"] for r in alerts} == {TARGET}  # fillers are quiet


def test_down_move_is_an_alert():
    alerts, _ = run(make_prices(move(0.8)))
    (row,) = target(alerts)
    assert row["direction"] == "down"
    assert row["move_percent"] == pytest.approx(-20, abs=1.5)
    assert row["z"] <= -3


def test_run_length_is_reported():
    alerts, _ = run(make_prices(move(1.2, hours=(H - 2 * HOUR, H - HOUR, H))))
    (row,) = target(alerts)
    assert row["persistence_hours"] == 3


def test_one_hour_move_is_not_an_alert():
    alerts, held = run(make_prices(move(1.2, hours=(H,))))
    assert target(alerts) == []
    assert target(held) == []


def test_alert_lists_its_evidence():
    grades = pa.table(
        {"item_id": [TARGET, TARGET], "hour": [H - HOUR, H], "data_grade": ["A", "B"]},
        schema=pa.schema(
            [
                ("item_id", pa.int32()),
                ("hour", pa.timestamp("us", tz="UTC")),
                ("data_grade", pa.string()),
            ]
        ),
    )
    alerts, _ = run(make_prices(move(1.2)), grades=grades)
    (row,) = target(alerts)
    for field in (
        "item_id",
        "hour",
        "direction",
        "move_percent",
        "z",
        "persistence_hours",
        "high_volume",
        "low_volume",
        "data_grade",
        "evidence",
    ):
        assert row[field] is not None, field
    assert row["high_volume"] == 600 and row["low_volume"] == 600
    assert row["data_grade"] == "B"
    text = " ".join(row["evidence"])
    for word in ("20", "z", "2 hours", "600", "Data grade B"):
        assert word in text, word


def test_grade_unknown_when_not_supplied():
    alerts, _ = run(make_prices(move(1.2)))
    (row,) = target(alerts)
    assert row["data_grade"] == "unknown"


# --- precision: every fault is held back with its reason, never an alert ---------------------


def _drop_fillers_in(bucket):
    def edit(item, b, row):
        return None if item != TARGET and b == bucket else row

    return edit


def test_outage_derived_from_prices():
    # One bucket in the run's first hour lost most items: the ingest outage rule.
    prices = make_prices(chain(move(1.2), _drop_fillers_in(H - HOUR + 3 * FIVE_MIN)))
    assert_held(prices, "outage")


def test_missing_bucket_is_an_outage():
    prices = make_prices(chain(move(1.2), lambda i, b, r: None if b == H + 7 * FIVE_MIN else r))
    assert_held(prices, "outage")


def test_outage_from_manifest():
    outages = pa.table({"bucket_start": pa.array([H + 4 * FIVE_MIN], pa.timestamp("us", tz="UTC"))})
    assert_held(make_prices(move(1.2)), "outage", outages=outages)


def test_missing_buckets_at_the_end_of_the_range():
    # The feed published nothing for the newest hour's last two buckets, and the prices end there.
    prices = make_prices(chain(move(1.2), lambda i, b, r: None if b >= H + 10 * FIVE_MIN else r))
    assert_held(prices, "outage")


def test_derived_outages_run_to_the_end():
    prices = make_prices(end=H + 10 * FIVE_MIN)
    tail = [H + 10 * FIVE_MIN, H + 11 * FIVE_MIN]
    assert derive_outages(prices).column("bucket_start").to_pylist() == []
    assert derive_outages(prices, H + HOUR).column("bucket_start").to_pylist() == tail


def test_short_final_hour_is_an_outage():
    # The prices stop after 7 of the newest hour's 12 buckets: the hour is not complete yet.
    assert_held(make_prices(move(1.2), end=H + 7 * FIVE_MIN), "outage")


def test_missing_bucket_with_a_manifest():
    # A bucket the manifest has no record of (not fetched yet) is still an outage.
    prices = make_prices(chain(move(1.2), lambda i, b, r: None if b == H + 3 * FIVE_MIN else r))
    assert_held(prices, "outage", outages=pa.table({"bucket_start": pa.array([], TS)}))


def test_grade_c():
    grades = pa.table(
        {
            "item_id": pa.array([TARGET], pa.int32()),
            "hour": pa.array([H], pa.timestamp("us", tz="UTC")),
            "data_grade": ["C"],
        }
    )
    row = assert_held(make_prices(move(1.2)), "grade_c", grades=grades)
    assert row["data_grade"] == "C"


def _low_side_only_in_last_bucket(item, b, row):
    if item == TARGET and in_hours(b, H) and b != H + 11 * FIVE_MIN:
        row["avg_low_price"], row["low_volume"] = None, 0
    return row


def test_single_trade():
    assert_held(make_prices(chain(move(1.2), _low_side_only_in_last_bucket)), "single_trade")


def test_single_trade_volume_of_one():
    def one_trade(item, b, row):
        row = _low_side_only_in_last_bucket(item, b, row)
        if item == TARGET and b == H + 11 * FIVE_MIN:
            row["low_volume"] = 1
        return row

    assert_held(make_prices(chain(move(1.2), one_trade)), "single_trade")


def test_stale_side():
    # The instant-buy side stops after 00:20; its last trade ends 35 minutes before 01:00.
    def stops_early(item, b, row):
        if item == TARGET and in_hours(b, H) and b >= H + 5 * FIVE_MIN:
            row["avg_high_price"], row["high_volume"] = None, 0
        return row

    assert_held(make_prices(chain(move(1.2), stops_early)), "stale_side")


@pytest.mark.parametrize("factor", [2, 1.02])  # 1.02: smaller than the spread
def test_one_bucket_spike(factor):
    # Prices are normal except one heavy bucket at a higher price in each hour.
    def spike(item, b, row):
        if item == TARGET and b in (H - HOUR + 6 * FIVE_MIN, H + 6 * FIVE_MIN):
            row["avg_high_price"] *= factor
            row["avg_low_price"] *= factor
            row["high_volume"] = row["low_volume"] = 500
        return row

    assert_held(make_prices(spike), "one_bucket_spike")


def test_one_bucket_spike_behind_a_decoy():
    # A heavy bucket at +20% carries each hour; a 1-unit bucket at +25% is further out by price
    # but barely moves the VWAP. Leaving out the decoy would keep the spike.
    def spike(item, b, row):
        if item == TARGET:
            row["avg_low_price"] = row["avg_high_price"] * 0.98
            for hr in (H - HOUR, H):
                for at, factor, volume in ((6, 1.2, 5000), (8, 1.25, 1)):
                    if b == hr + at * FIVE_MIN:
                        row["avg_high_price"] *= factor
                        row["avg_low_price"] *= factor
                        row["high_volume"] = row["low_volume"] = volume
        return row

    assert_held(make_prices(spike), "one_bucket_spike")


def test_one_sided():
    assert_held(make_prices(move(1.2, low=False)), "one_sided")


def test_one_sided_on_a_flat_side():
    # The instant-sell side sat at 9,800 GP for 8 days and ticks up 1 GP as the instant-buy side
    # rises 40%: only one side moved, though any departure from a flat history is "up".
    def flat_low(item, b, row):
        if item == TARGET:
            row["avg_low_price"] = BASE * 0.98 + in_hours(b, H - HOUR, H)
            if in_hours(b, H - HOUR, H):
                row["avg_high_price"] *= 1.4
        return row

    assert_held(make_prices(flat_low), "one_sided")


def test_regime_change_is_not_a_move():
    # The measurement source changes at H - 1h and reads 20% higher: the history restarts.
    def regime(item, b, row):
        if b >= H - HOUR:
            row["regime_id"] = "new"
            if item == TARGET:
                row["avg_high_price"] *= 1.2
                row["avg_low_price"] *= 1.2
        return row

    alerts, held = run(make_prices(regime))
    assert target(alerts) == []
    assert target(held) == []  # no history in the new regime yet, so not even a candidate


def test_no_history():
    # The item first traded two days ago: 48 hourly mids, fewer than 72.
    def young(item, b, row):
        return None if item == TARGET and b < H - timedelta(days=2) else row

    assert_held(make_prices(chain(move(1.2), young)), "no_history")


def test_flat_history():
    row = assert_held(make_prices(move(1.2), flat=True), "no_history")
    assert row["z"] is None  # MAD 0: no robust z


def test_reason_codes_are_fixed():
    assert REASONS == (
        "outage",
        "grade_c",
        "single_trade",
        "stale_side",
        "one_bucket_spike",
        "one_sided",
        "no_history",
    )


def test_hourly_path_reaches_the_scan_only_through_the_fail_soft_feed():
    """The scan runs in the hourly path only inside `anomaly_feed.feed`, which never raises
    (tests/test_anomaly_feed.py checks a fault and a timeout still publish the hour)."""
    src = Path(__file__).resolve().parents[1] / "src" / "ge_intel"
    for name in ("cli.py", "tasks.py", "build.py"):
        assert "anomaly" not in (src / name).read_text(), name
    publish = (src / "publish.py").read_text()
    calls = [line.strip() for line in publish.splitlines() if "anomaly_feed." in line]
    assert calls == ["anomalies = anomaly_feed.feed("], calls
