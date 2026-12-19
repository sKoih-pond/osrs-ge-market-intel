"""Each edge of data-grade-v2, through the real dbt mart on a small synthetic lake.

Every item is grade A on all inputs but one, which sits on one side of a threshold. The window
rules need a different bucket manifest each: dbt builds the mart once, then its own compiled
SQL runs again after each manifest change (a dbt build per manifest costs about 15 s). The
edge values are written out rather than read from `DATA_GRADE_V2`, so a retune fails here
until the tests are updated with docs/methodology/data_grade.md.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import duckdb
import pyarrow as pa
import pytest

from ge_intel import ingest
from ge_intel.build import run_dbt
from ge_intel.dbt_plugin import tax_macro_sql
from ge_intel.lake import Lake
from ge_intel.objects import LocalStore
from ge_intel.timegrid import HOUR, grid

END = datetime(2026, 11, 20, 12, tzinfo=UTC)
FETCHED = END + timedelta(minutes=8)  # /latest is fetched a few minutes after the hour
BUCKETS = grid(END - 24 * HOUR, END)
PRICE_HOUR = BUCKETS[-12:]
INCOMPLETE = "source data incomplete for the last 24 hours"
PRICE_HOUR_BAD = "price hour incomplete or hit a source outage"

# item: (edge, expected grade, hours each side traded in the last 24, minutes since each side
# last traded, each side's price-hour price), each pair as (instant buy, instant sell). The
# 24-hour medians are 1,200 and 1,000.
ITEMS = {
    101: ("every input inside A", "A", (24, 24), (5, 5), (1200, 1000)),
    102: ("23 two-sided hours", "B", (24, 23), (5, 5), (1200, 1000)),
    103: ("10 minutes since trade", "A", (24, 24), (10, 10), (1200, 1000)),
    104: ("11 minutes since trade", "B", (24, 24), (11, 11), (1200, 1000)),
    105: ("5.0% from the median", "A", (24, 24), (5, 5), (1200, 1050)),
    106: ("5.1% from the median", "B", (24, 24), (5, 5), (1200, 1051)),
    107: ("30 minutes since trade", "B", (24, 24), (30, 30), (1200, 1000)),
    108: ("31 minutes since trade", "C", (24, 24), (31, 31), (1200, 1000)),
    109: ("10.0% from the median", "B", (24, 24), (5, 5), (1200, 1100)),
    110: ("10.1% from the median", "C", (24, 24), (5, 5), (1200, 1101)),
    111: ("16 two-sided hours", "B", (24, 16), (5, 5), (1200, 1000)),
    112: ("15 two-sided hours", "C", (24, 15), (5, 5), (1200, 1000)),
    # The inputs are worst-of-two-sides, so each side must be able to set them on its own.
    113: ("instant sell staler, 11 minutes", "B", (24, 24), (5, 11), (1200, 1000)),
    114: ("instant buy staler, 11 minutes", "B", (24, 24), (11, 5), (1200, 1000)),
    115: ("instant buy 5.5% below its median", "B", (24, 24), (5, 5), (1137, 1000)),
    116: ("instant sell 5.3% below its median", "B", (24, 24), (5, 5), (1200, 950)),
    117: ("instant buy in 23 hours only", "B", (23, 24), (5, 5), (1200, 1000)),
}
# Manifests: (buckets not recorded, buckets recorded as an outage). The edges build holds
# 259 of 288, one of them an outage outside the price hour, so it pins the passing side too.
MANIFESTS = {
    "edges": (BUCKETS[:29], [BUCKETS[100]]),
    "258 recorded": (BUCKETS[:30], []),
    "price hour missing a bucket": ([PRICE_HOUR[5]], []),
    "outage in the price hour": ([], [PRICE_HOUR[5]]),
}


def write_lake(root) -> Lake:
    lake = Lake(root=str(root), store=LocalStore(root))
    prices, latest, items = [], [], []
    for item, (edge, _, (buy_hours, sell_hours), (buy_min, sell_min), now) in ITEMS.items():
        for i, b in enumerate(BUCKETS):
            buys, sells = (i // 12 >= 24 - h for h in (buy_hours, sell_hours))  # last N hours
            buy, sell = now if b in PRICE_HOUR else (1200, 1000)
            prices.append(
                {
                    "bucket_start": b,
                    "bucket_date": b.date(),
                    "item_id": item,
                    "avg_high_price": float(buy) if buys else None,
                    "high_volume": 10 if buys else 0,
                    "avg_low_price": float(sell) if sells else None,
                    "low_volume": 10 if sells else 0,
                    "regime_id": "measurement-jagex",
                }
            )
        latest.append(
            {
                "snapshot_at": END,
                "snapshot_date": END.date(),
                "fetched_at": FETCHED,
                "item_id": item,
                "high": now[0],
                "high_time": FETCHED - timedelta(minutes=buy_min),
                "low": now[1],
                "low_time": FETCHED - timedelta(minutes=sell_min),
            }
        )
        items.append(
            {
                "item_id": item,
                "name": edge,
                "members": False,
                "buy_limit": 1000,
                "valid_from": date(2026, 1, 1),
                "is_current": True,
            }
        )
    for name, rows, schema in [
        (ingest.PRICES, prices, ingest.PRICES_SCHEMA),
        (ingest.LATEST, latest, ingest.LATEST_SCHEMA),
        (ingest.ITEMS, items, ingest.ITEMS_SCHEMA),
    ]:
        lake.write(name, pa.Table.from_pylist(rows, schema=schema))
    return lake


def write_manifest(lake, missing, outage) -> None:
    manifest = [
        {
            "bucket_start": b,
            "bucket_date": b.date(),
            "item_count": len(ITEMS),
            "status": "outage" if b in outage else "ok",
        }
        for b in BUCKETS
        if b not in missing
    ]
    lake.write(ingest.BUCKETS, pa.Table.from_pylist(manifest, schema=ingest.BUCKETS_SCHEMA))


def by_item(table) -> dict[int, dict]:
    if hasattr(table, "read_all"):
        table = table.read_all()
    return {r["item_id"]: r for r in table.to_pylist()}


@pytest.fixture(scope="module")
def marts(tmp_path_factory):
    root = tmp_path_factory.mktemp("grade")
    lake = write_lake(root / "lake")
    write_manifest(lake, *MANIFESTS["edges"])
    db = run_dbt(str(root / "lake"), END, root)
    mart = (root / "target/compiled/ge_intel/models/marts/market_snapshot.sql").read_text()
    with duckdb.connect(str(db)) as con:
        con.execute("SET TimeZone = 'UTC'")
        con.execute(tax_macro_sql())
        out = {"edges": by_item(con.sql("select * from main.market_snapshot").arrow())}
        for name, (missing, outage) in MANIFESTS.items():
            if name != "edges":  # the staging views read the lake, so the rerun sees the change
                write_manifest(lake, missing, outage)
                out[name] = by_item(con.sql(mart).arrow())
    return out


@pytest.mark.parametrize("item", ITEMS, ids=[v[0] for v in ITEMS.values()])
def test_each_threshold_edge_lands_on_its_side(marts, item):
    edge, grade, hours, minutes, (buy, sell) = ITEMS[item]
    row = marts["edges"][item]
    # The lake puts the item exactly on the edge, so a pass is not a near miss. Each input is
    # the worse side: fewer hours, the older trade, the larger move either way.
    assert row["two_sided_hours_24h"] == min(hours)
    assert row["minutes_since_trade"] == max(minutes)
    moves = (buy / 1200, 1200 / buy, sell / 1000, 1000 / sell)
    assert row["price_deviation_pct"] == round((max(moves) - 1) * 100, 1)
    assert row["data_grade"] == grade, row["data_grade_reason"]


def test_259_recorded_buckets_one_an_outage_still_grade(marts):
    row = marts["edges"][101]
    assert (row["buckets_ok_24h"], row["outage_buckets_24h"]) == (258, 1)
    assert row["data_grade"] == "A"


@pytest.mark.parametrize(
    "build, reason, buckets",
    [
        ("258 recorded", INCOMPLETE, (258, 0)),
        ("price hour missing a bucket", PRICE_HOUR_BAD, (287, 0)),
        ("outage in the price hour", PRICE_HOUR_BAD, (287, 1)),
    ],
)
def test_an_incomplete_window_withholds_every_row(marts, build, reason, buckets):
    rows = marts[build]
    assert len(rows) == len(ITEMS) and {r["data_grade"] for r in rows.values()} == {"C"}
    # The rerun read this manifest, not the one before it.
    assert {(r["buckets_ok_24h"], r["outage_buckets_24h"]) for r in rows.values()} == {buckets}
    # An item already C on its own input keeps that reason after the 24-hour window check.
    otherwise = {i for i, v in ITEMS.items() if v[1] != "C" or reason == INCOMPLETE}
    assert {rows[i]["data_grade_reason"] for i in otherwise} == {reason}
