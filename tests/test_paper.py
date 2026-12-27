"""The paper record (docs/methodology/paper_record.md): each rule on a hand-made idea whose
right answer is worked out in the comments, and the Execution grade's thresholds."""

from datetime import UTC, datetime, timedelta

import pyarrow as pa
import pytest

from ge_intel import paper, tax

H = datetime(2026, 11, 10, 10, tzinfo=UTC)  # the idea's hour end
PUBLISHED = H + timedelta(minutes=9, seconds=30)  # live at 10:09:30, so t0 = 10:10
T0 = H + timedelta(minutes=10)
END = H + timedelta(days=2)
M = timedelta(minutes=1)


def idea(item_id, buy, sell, qty, *, hour=H, rank=1, exempt=False, net_gp=None, policy="casual-v1"):
    return {
        "snapshot_at": hour,
        "policy_id": policy,
        "item_id": item_id,
        "name": f"item {item_id}",
        "members": True,
        "idea_rank": rank,
        "data_grade": "A",
        "buy_price": buy,
        "sell_price": sell,
        "feasible_quantity": qty,
        "tax_exempt": exempt,
        "net_gp": net_gp if net_gp is not None else qty,
        "is_idea": True,
    }


def bucket(item_id, at, *, high=None, high_volume=0, low=None, low_volume=0):
    return {
        "bucket_start": at,
        "item_id": item_id,
        "avg_high_price": high,
        "high_volume": high_volume,
        "avg_low_price": low,
        "low_volume": low_volume,
    }


IDEA_SCHEMA = pa.schema(
    [
        ("snapshot_at", pa.timestamp("us", "UTC")),
        ("policy_id", pa.string()),
        ("item_id", pa.int32()),
        ("name", pa.string()),
        ("members", pa.bool_()),
        ("idea_rank", pa.int64()),
        ("data_grade", pa.string()),
        ("buy_price", pa.int64()),
        ("sell_price", pa.int64()),
        ("feasible_quantity", pa.int64()),
        ("tax_exempt", pa.bool_()),
        ("net_gp", pa.int64()),
        ("is_idea", pa.bool_()),
    ]
)
PRICE_SCHEMA = pa.schema(
    [
        ("bucket_start", pa.timestamp("us", "UTC")),
        ("item_id", pa.int32()),
        ("avg_high_price", pa.float64()),
        ("high_volume", pa.int64()),
        ("avg_low_price", pa.float64()),
        ("low_volume", pa.int64()),
    ]
)
PUBLISH_SCHEMA = pa.schema(
    [
        ("snapshot_at", pa.timestamp("us", "UTC")),
        ("published_at", pa.timestamp("us", "UTC")),
    ]
)


def run(ideas, prices, publishes=((H, PUBLISHED),), end=END):
    con = paper.connect_tables(
        pa.Table.from_pylist(ideas, IDEA_SCHEMA),
        pa.Table.from_pylist(prices, PRICE_SCHEMA),
        pa.Table.from_pylist(
            [{"snapshot_at": h, "published_at": p} for h, p in publishes], PUBLISH_SCHEMA
        ),
    )
    rows = paper.score(con, end=end).to_arrow_table().to_pylist()
    return {(r["snapshot_at"], r["item_id"]): r for r in rows}


def test_a_full_fill_sold_at_target_only_counts_buckets_from_publication_on():
    prices = [
        bucket(1, H + 5 * M, low=90, low_volume=10_000),  # before t0: would fill, must not count
        bucket(1, T0, low=101, low_volume=1_000),  # above the buy price
        bucket(1, T0 + 5 * M, low=100, low_volume=300),  # 30 bought
        bucket(1, T0 + 10 * M, low=99, low_volume=300, high=120, high_volume=1_000),  # 60: done
        bucket(1, H + 60 * M, high=110, high_volume=200),  # 20 sold
        bucket(1, H + 120 * M, high=111, high_volume=400),  # 60 in all: the 50 are sold
    ]
    r = run([idea(1, 100, 110, 50, net_gp=400)], prices)[(H, 1)]
    assert r["entry_start"] == T0 and r["published"]
    assert r["bought_qty"] == 50
    # The bucket that completed the buy also had instant buys at 120; they came before the
    # buy was complete, so they do not sell anything.
    assert r["buy_completed_at"] == T0 + 15 * M
    assert r["sold_qty"] == 50 and r["forced_qty"] == 0 and r["forced_price"] is None
    # Tax on 110 is 2 (2%, rounded down): 50 x (110 - 2) - 50 x 100.
    assert r["realised_gp"] == 400 and r["outcome"] == "win"


def test_a_partial_fill_with_a_forced_exit_at_the_last_hours_vwap():
    horizon = T0 + timedelta(hours=24)
    prices = [
        bucket(2, T0 + 30 * M, low=1_000, low_volume=500),  # 10% of 500: 50 of the 100
        bucket(2, T0 + 6 * 60 * M, high=1_100, high_volume=200),  # 20 sold at the target
        bucket(2, horizon - 50 * M, low=950, low_volume=100),
        bucket(2, horizon - 10 * M, low=960, low_volume=300),  # VWAP 957.5, rounded down
        bucket(2, horizon, low=10, low_volume=10_000),  # after the horizon: ignored
    ]
    r = run([idea(2, 1_000, 1_100, 100)], prices)[(H, 2)]
    assert (r["bought_qty"], r["sold_qty"], r["forced_qty"]) == (50, 20, 30)
    assert r["forced_price"] == 957 and r["forced_price_source"] == "horizon_vwap"
    # 20 x (1,100 - 22) + 30 x (957 - 19) - 50 x 1,000
    assert r["realised_gp"] == 21_560 + 28_140 - 50_000 == -300
    assert r["outcome"] == "loss"


def test_a_forced_exit_with_no_instant_sell_in_the_last_hour_uses_the_last_one_before():
    prices = [
        bucket(3, T0, low=1_000, low_volume=1_000),
        bucket(3, T0 + 5 * 60 * M, low=940, low_volume=5),  # the last instant sell
    ]
    r = run([idea(3, 1_000, 1_100, 10)], prices)[(H, 3)]
    assert r["bought_qty"] == 10 and r["sold_qty"] == 0
    assert r["forced_price"] == 940 and r["forced_price_source"] == "last_trade"
    assert r["realised_gp"] == 10 * (940 - 18) - 10 * 1_000


def test_no_fill_when_every_instant_sell_is_above_the_buy_price():
    prices = [bucket(4, T0 + 5 * M * k, low=101, low_volume=1_000) for k in range(48)]
    r = run([idea(4, 100, 110, 10)], prices)[(H, 4)]
    assert r["bought_qty"] == 0 and r["outcome"] == "no_fill" and r["realised_gp"] == 0
    assert r["forced_qty"] == 0 and r["forced_price_source"] is None


def test_the_entry_window_closes_after_four_hours():
    prices = [bucket(5, T0 + timedelta(hours=4), low=90, low_volume=1_000)]
    assert run([idea(5, 100, 110, 10)], prices)[(H, 5)]["outcome"] == "no_fill"


def test_an_hour_that_never_went_live_starts_at_its_at4_deadline_and_is_not_published():
    later = H + timedelta(hours=1)
    prices = [
        bucket(6, later + 40 * M, low=100, low_volume=1_000),  # before the deadline
        bucket(6, later + 45 * M, low=100, low_volume=50),  # 5 bought
    ]
    r = run([idea(6, 100, 110, 10, hour=later)], prices)[(later, 6)]
    assert r["entry_start"] == later + 45 * M and not r["published"]
    assert r["bought_qty"] == 5


def test_only_the_top_100_of_a_live_hour_count_as_published():
    rows = run([idea(7, 100, 110, 10, rank=100), idea(8, 100, 110, 10, rank=101)], [])
    assert rows[(H, 7)]["published"] and not rows[(H, 8)]["published"]


def test_an_idea_is_scored_only_once_its_horizon_has_passed():
    horizon = T0 + timedelta(hours=24)
    assert run([idea(9, 100, 110, 10)], [], end=horizon - M) == {}
    assert (H, 9) in run([idea(9, 100, 110, 10)], [], end=horizon)


def test_items_that_cannot_be_resold_as_bought_are_flagged_not_dropped():
    r = run([idea(13190, 100, 110, 10)], [])[(H, 13190)]
    assert r["not_flippable"]


def test_other_policies_are_left_alone():
    assert run([idea(10, 100, 110, 10, policy="flipper-v1")], []) == {}


def test_tax_follows_adr_0007_exemption_and_cap():
    exempt = [
        bucket(11, T0, low=100, low_volume=1_000, high=110, high_volume=0),
        bucket(11, T0 + 5 * M, high=110, high_volume=1_000),
    ]
    r = run([idea(11, 100, 110, 10, exempt=True)], exempt)[(H, 11)]
    assert r["realised_gp"] == 10 * (110 - 100)
    big = 300_000_000  # 2% would be 6M; the cap is 5M an item
    capped = [
        bucket(12, T0, low=big, low_volume=10),
        bucket(12, T0 + 5 * M, high=big + 6_000_000, high_volume=10),
    ]
    r = run([idea(12, big, big + 6_000_000, 1)], capped)[(H, 12)]
    assert r["realised_gp"] == 1_000_000


@pytest.mark.parametrize(
    "hour", [e.starts_at + d for e in tax.TAX_ERAS for d in (-timedelta(hours=1), timedelta(0))]
)
def test_tax_is_tax_pys_rate_for_the_ideas_hour(hour):
    # The last hour before each era and its first: a new era in tax.py moves only the hours from
    # its start on, so a past hour keeps the score it was given.
    t0 = hour + timedelta(minutes=10)
    ideas, prices, want = [], [], {}
    # The second item pays the 5M cap at 2% but not at 1%.
    for item_id, buy, sell in ((14, 1_000, 1_100), (15, 300_000_000, 306_000_000)):
        ideas.append(idea(item_id, buy, sell, 1, hour=hour))
        prices += [
            bucket(item_id, t0, low=buy, low_volume=10),
            bucket(item_id, t0 + 5 * M, high=sell, high_volume=10),
        ]
        want[(hour, item_id)] = sell - tax.tax_per_item(sell, hour) - buy
    live = ((hour, hour + timedelta(minutes=9, seconds=30)),)
    got = run(ideas, prices, publishes=live, end=hour + timedelta(days=2))
    assert {k: r["realised_gp"] for k, r in got.items()} == want


# --- Execution grade -------------------------------------------------------------------------

AS_OF = datetime(2026, 11, 30, tzinfo=UTC)


def scored_row(item_id, realised, promised, *, bought=1, age=timedelta(days=2), flag=False):
    at = AS_OF - age
    return {
        "item_id": item_id,
        "snapshot_at": at,
        "horizon": at + timedelta(hours=24, minutes=15),
        "bought_qty": bought,
        "realised_gp": realised,
        "promised_gp": promised,
        "outcome": "no_fill" if not bought else ("win" if realised > 0 else "loss"),
        "not_flippable": flag,
    }


def grades(rows):
    import duckdb

    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.register("scored", pa.Table.from_pylist(rows))
    out = con.sql(paper.grade_sql(AS_OF)).to_arrow_table().to_pylist()
    return {r["item_id"]: r for r in out}


@pytest.mark.parametrize(
    ("realised", "grade"),
    [(50, "A"), (30, "A"), (29, "B"), (1, "B"), (0, "C"), (-10, "C")],
)
def test_grade_thresholds_on_the_share_of_promised_gp_realised(realised, grade):
    # 30 filled ideas promising 100 GP in all; the realised total sits on idea 1.
    rows = [scored_row(1, realised, 100)] + [scored_row(1, 0, 0) for _ in range(29)]
    assert grades(rows)[1]["execution_grade"] == grade


def test_fewer_than_30_filled_ideas_are_not_rated_and_no_fills_do_not_count():
    rows = [scored_row(1, 10, 10) for _ in range(29)] + [scored_row(1, 0, 10, bought=0)] * 5
    g = grades(rows)[1]
    assert g["ideas_filled"] == 29 and g["ideas_scored"] == 34
    assert g["execution_grade"] is None


def test_the_grade_uses_only_ideas_scored_by_then_from_the_last_14_days():
    good = [scored_row(1, 10, 10) for _ in range(30)]
    unscored = [scored_row(1, -1_000, 10, age=timedelta(hours=20)) for _ in range(5)]
    too_old = [scored_row(1, -1_000, 10, age=timedelta(days=15)) for _ in range(5)]
    flagged = [scored_row(2, 10, 10, flag=True) for _ in range(30)]
    g = grades(good + unscored + too_old + flagged)
    assert g[1]["ideas_scored"] == 30 and g[1]["execution_grade"] == "A"
    assert 2 not in g


# --- Rules the first tests left open (owner review, 5 December 2026) --------------------------


def test_target_sales_count_only_after_the_buy_completed_and_before_the_horizon():
    horizon = T0 + timedelta(hours=24)
    prices = [
        bucket(13, T0, low=100, low_volume=50, high=120, high_volume=1_000),  # before: no
        bucket(13, T0 + 5 * M, low=100, low_volume=50, high=120, high_volume=1_000),  # completes
        bucket(13, horizon, high=120, high_volume=1_000),  # at the horizon: too late
        bucket(13, horizon - 30 * M, low=95, low_volume=10),
    ]
    r = run([idea(13, 100, 110, 10)], prices)[(H, 13)]
    assert r["bought_qty"] == 10 and r["buy_completed_at"] == T0 + 10 * M
    assert r["sold_qty"] == 0 and r["forced_qty"] == 10 and r["forced_price"] == 95


def test_the_forced_exit_reads_only_the_last_hour():
    horizon = T0 + timedelta(hours=24)
    prices = [
        bucket(14, T0, low=100, low_volume=100),
        bucket(14, horizon - 70 * M, low=10, low_volume=10_000),  # outside the last hour
        bucket(14, horizon - 20 * M, low=90, low_volume=10),
    ]
    r = run([idea(14, 100, 110, 10)], prices)[(H, 14)]
    assert r["forced_price"] == 90 and r["forced_price_source"] == "horizon_vwap"


def test_the_10_percent_shares_round_down():
    prices = [
        bucket(15, T0, low=100, low_volume=59),  # 5.9: 5 bought
        bucket(15, T0 + 10 * M, high=110, high_volume=39),  # 3.9: 3 sold
        bucket(15, T0 + timedelta(hours=23, minutes=30), low=100, low_volume=1),
    ]
    r = run([idea(15, 100, 110, 10)], prices)[(H, 15)]
    assert (r["bought_qty"], r["sold_qty"], r["forced_qty"]) == (5, 3, 2)


def test_a_round_trip_that_only_pays_the_tax_back_is_flat():
    prices = [  # tax on 102 is 2, so 102 - 2 - 100 = 0
        bucket(16, T0, low=100, low_volume=100),
        bucket(16, T0 + 10 * M, high=102, high_volume=100),
    ]
    r = run([idea(16, 100, 102, 10)], prices)[(H, 16)]
    assert r["bought_qty"] == r["sold_qty"] == 10
    assert r["realised_gp"] == 0 and r["outcome"] == "flat"


def test_rows_that_are_not_ideas_are_not_scored():
    row = idea(17, 100, 110, 10) | {"is_idea": False}
    assert run([row], []) == {}


def test_the_cache_reads_the_first_successful_publish_only(tmp_path):
    import pyarrow.parquet as pq

    pq.write_table(
        pa.Table.from_pylist([idea(18, 100, 110, 10)], IDEA_SCHEMA),
        tmp_path / "gold__market_snapshot.parquet",
    )
    pq.write_table(pa.Table.from_pylist([], PRICE_SCHEMA), tmp_path / "silver__prices_5m.parquet")
    runs = [  # a failed publish finished first; the hour went live at 10:22
        ("failed", H + 4 * M),
        ("success", H + 22 * M),
        ("success", H + 50 * M),
    ]
    pq.write_table(
        pa.Table.from_pylist(
            [
                {"task": "publish", "status": s, "interval_end": H, "finished_at": at}
                for s, at in runs
            ]
            + [{"task": "hourly", "status": "success", "interval_end": H, "finished_at": H}],
            pa.schema(
                [
                    ("task", pa.string()),
                    ("status", pa.string()),
                    ("interval_end", pa.timestamp("us", "UTC")),
                    ("finished_at", pa.timestamp("us", "UTC")),
                ]
            ),
        ),
        tmp_path / "ops__task_runs.parquet",
    )
    con = paper.connect_cache(tmp_path)
    rows = paper.score(con, end=END).to_arrow_table().to_pylist()
    assert rows[0]["entry_start"] == H + 25 * M


# --- The manual-trade sheet (picks-v2) ------------------------------------------------------


def record_rows(item_id, *, ideas=100, wins=95, gp=60, promised=100, age=timedelta(days=2)):
    """`ideas` filled ideas of one item, `wins` of them winning `gp` each, the rest losing 1."""
    return [
        scored_row(item_id, gp if k < wins else -1, promised, age=age + k * timedelta(minutes=1))
        for k in range(ideas)
    ]


def sheet(hour_ideas, scored, hour=AS_OF, prices=None, **kw):
    """By default every item has ample instant-buy volume, so the exit load never binds."""
    import duckdb

    if prices is None:
        prices = [
            bucket(i["item_id"], hour - timedelta(hours=1), high=1, high_volume=10**9)
            for i in hour_ideas
        ]
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.register("scored", pa.Table.from_pylist(scored))
    con.register("ideas", pa.Table.from_pylist(hour_ideas))
    con.register("prices", pa.Table.from_pylist(prices, schema=PRICE_SCHEMA))
    paper.register_not_flippable(con)
    return {r["item_id"]: r for r in paper.picks(con, hour, **kw)}


def live(item_id, buy, sell, *, members=True, grade="A", hour=AS_OF, net_gp=10):
    row = idea(item_id, buy, sell, 10, hour=hour, net_gp=net_gp)
    return row | {"members": members, "data_grade": grade}


def test_the_sheet_takes_deep_winning_records_and_labels_one_coin_ideas_probes():
    scored = (
        record_rows(1)  # qualifies
        + record_rows(2)  # qualifies as a probe (one coin)
        + record_rows(3, wins=85)  # under 90% won
        + record_rows(4, ideas=99)  # under 100 filled
        + record_rows(5)  # Data grade B this hour
        + record_rows(6, gp=20)  # 19% of the promise kept: Execution grade B
        + record_rows(13190)  # cannot be re-sold as bought
        + record_rows(7)  # free-to-play
    )
    hour = [
        live(1, 100, 110),
        live(2, 13, 14),
        live(3, 100, 110),
        live(4, 100, 110),
        live(5, 100, 110, grade="B"),
        live(6, 100, 110),
        live(13190, 100, 110),
        live(7, 100, 110, members=False),
    ]
    got = sheet(hour, scored)
    assert set(got) == {1, 2, 7}
    assert got[2]["probe"] and not got[1]["probe"] and not got[7]["probe"]


def test_the_sheet_grades_at_the_ideas_hour_not_when_it_is_run():
    # 40 losing ideas whose horizon closes after the hour: unknown at the hour, so they must
    # not count, however late the sheet is printed.
    later = [scored_row(1, -1_000, 100, age=timedelta(hours=10)) for _ in range(40)]
    got = sheet([live(1, 100, 110)], record_rows(1) + later)
    assert 1 in got and got[1]["ideas_filled"] == 100


def test_the_sheet_keeps_four_members_and_two_free_to_play_slots():
    scored, hour = [], []
    for k in range(1, 9):
        scored += record_rows(k)
        hour.append(live(k, 100, 110, members=k <= 5, net_gp=1_000 * k))  # ranked by item id
    got = sheet(hour, scored)
    assert sorted(i for i, r in got.items() if r["members"]) == [2, 3, 4, 5]
    assert sorted(i for i, r in got.items() if not r["members"]) == [7, 8]


def test_a_stack_must_be_under_5_percent_of_the_last_days_instant_buy_volume():
    # Each item lists 10; 5% of the volume must exceed it, so 200 is out and 201 is in.
    scored = record_rows(1) + record_rows(2) + record_rows(3) + record_rows(4)
    hour = [live(k, 100, 110) | {"feasible_quantity": 10} for k in (1, 2, 3, 4)]
    day = AS_OF - timedelta(hours=24)
    prices = [
        bucket(1, day, high=110, high_volume=200),  # load exactly 5%: out
        bucket(2, day, high=110, high_volume=150),  # first bucket of the window counts
        bucket(2, AS_OF - 5 * M, high=110, high_volume=51),  # last bucket too: 201 in all
        bucket(3, day - 5 * M, high=110, high_volume=10**6),  # before the window: no volume
        bucket(3, AS_OF, high=110, high_volume=10**6),  # the hour itself is not known yet
        bucket(4, day, high=None, high_volume=10**6),  # volume without a price does not count
    ]
    got = sheet(hour, scored, prices=prices)
    assert set(got) == {2}
    assert got[2]["instant_buy_volume_24h"] == 201


def test_picks_v1_had_no_exit_load_condition():
    scored = record_rows(1)
    hour = [live(1, 100, 110) | {"feasible_quantity": 10}]
    assert sheet(hour, scored, prices=[]) == {}
    assert set(sheet(hour, scored, prices=[], max_exit_load_bp=None)) == {1}
