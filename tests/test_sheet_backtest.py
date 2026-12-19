"""The prospects sheet back-test (docs/methodology/sheet_backtest.md): each rule on a hand-made
pick whose right answer is worked out in the comments, the official check, parity with the
paper record's own scorer, and the two commands. Synthetic prices only."""

import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta

import pyarrow as pa
import pytest
from test_paper import IDEA_SCHEMA, PRICE_SCHEMA, PUBLISH_SCHEMA, bucket, idea

from ge_intel import cli, paper
from ge_intel import sheet_backtest as sb
from ge_intel.tax import tax_per_item
from ge_intel.timegrid import iso

H = datetime(2026, 11, 10, 10, tzinfo=UTC)  # the sheet's hour
PUBLISHED = H + timedelta(minutes=9, seconds=30)  # live at 10:09:30, so the listed start is 10:10
T0 = H + timedelta(minutes=10)
SENT = H + timedelta(minutes=19)  # sent at 10:19, so the sent start is 10:20
T_SENT = H + timedelta(minutes=20)
M = timedelta(minutes=1)
DAY = timedelta(hours=24)
FAR = H + timedelta(days=2)  # a bucket of another item here keeps every window complete

RUN_SCHEMA = pa.schema(
    [
        ("task", pa.string()),
        ("status", pa.string()),
        ("interval_end", pa.timestamp("us", "UTC")),
        ("finished_at", pa.timestamp("us", "UTC")),
    ]
)


def runs(*rows):
    """Publish runs as (hour, finished_at, status)."""
    return pa.Table.from_pylist(
        [
            {"task": "publish", "status": s, "interval_end": h, "finished_at": at}
            for h, at, s in rows
        ],
        RUN_SCHEMA,
    )


def connect(prices, publishes=((H, PUBLISHED, "success"),), official=None, far=True):
    prices = [*prices, bucket(999, FAR)] if far else prices
    return sb.connect_tables(
        pa.Table.from_pylist(prices, PRICE_SCHEMA),
        runs(*publishes),
        None if official is None else pa.Table.from_pylist(official),
    )


def pick(item_id, buy, sell, qty, sent=None):
    listed = {"buy": buy, "sell": sell, "qty": qty}
    return {"item_id": item_id, "name": f"item {item_id}", "listed": listed, "sent": sent or listed}


def plans(*picks, hour=H, sent_at=SENT):
    return {
        "sheets": [
            {"sheet": "test", "hour": iso(hour), "sent_at": iso(sent_at), "picks": list(picks)}
        ]
    }


def play(con, buy, sell, qty, reading="screener", item=1, t0=T0):
    def tax(price):
        return tax_per_item(int(price), H)

    return sb.play(con, item, buy, sell, qty, t0, reading, sb.data_end(con), tax)


# --- Starts ------------------------------------------------------------------------------------


def test_the_listed_start_follows_the_first_successful_publish_and_the_sent_start_sent_at():
    con = connect(
        [],
        publishes=[
            (H, H + 4 * M, "failed"),  # finished first, but failed
            (H, H + 22 * M, "success"),  # live at 10:22: the listed start is 10:25
            (H, H + 50 * M, "success"),
            (H, H + 2 * M, "built"),
        ],
    )
    live, listed, sent = sb.starts(con, plans()["sheets"][0])
    assert (live, listed, sent) == (H + 22 * M, H + 25 * M, T_SENT)


def test_an_hour_that_never_went_live_starts_45_minutes_after_it():
    con = connect([], publishes=[(H, H + 9 * M, "failed")])
    live, listed, _ = sb.starts(con, plans()["sheets"][0])
    assert live is None and listed == H + 45 * M


def test_fractional_seconds_count_and_an_exact_boundary_stays():
    exact = H + 10 * M
    con = connect([], publishes=[(H, exact + timedelta(microseconds=12_768), "success")])
    sheet = plans(sent_at=exact)["sheets"][0]
    _, listed, sent = sb.starts(con, sheet)
    assert listed == H + 15 * M  # 10:10:00.012768 is after 10:10
    assert sent == exact  # 10:10:00 exactly stays


# --- One plan, one reading -----------------------------------------------------------------


def test_the_buy_is_10_percent_of_the_qualifying_volume_rounded_down_once():
    con = connect(
        [
            bucket(1, T0 - 5 * M, low=90, low_volume=10_000),  # before the start: not counted
            bucket(1, T0, low=101, low_volume=10_000),  # above the buy price
            bucket(1, T0 + 5 * M, low=100, low_volume=335),  # 33.5 so far
            bucket(1, T0 + 10 * M, low=99, low_volume=335),  # 67 in all
            bucket(1, T0 + 4 * 60 * M, low=90, low_volume=10_000),  # the window has closed
        ]
    )
    r = play(con, 100, 110, 1_000)
    # floor(0.1 x 670) = 67, not 33 + 33 bucket by bucket; complete at the end of 10:20.
    assert r["bought"] == 67 and r["buy_done"] == "10 Nov 10:25" and r["cost"] == 6_700


def test_a_smaller_stack_completes_at_the_first_bucket_whose_running_share_reaches_it():
    con = connect(
        [
            bucket(1, T0, low=100, low_volume=300),  # 30
            bucket(1, T0 + 5 * M, low=100, low_volume=300),  # 60
            bucket(1, T0 + 10 * M, low=100, low_volume=300),  # 90
        ]
    )
    r = play(con, 100, 110, 50)
    assert r["bought"] == 50 and r["buy_done"] == "10 Nov 10:20"


def test_target_sales_count_only_after_the_buy_completed_and_before_the_horizon():
    con = connect(
        [
            bucket(1, T0, low=100, low_volume=500, high=120, high_volume=1_000),  # 50 bought
            bucket(1, T0 + 5 * M, high=110, high_volume=200),  # 20 sold
            bucket(1, T0 + 10 * M, high=109, high_volume=1_000),  # under the target
            bucket(1, T0 + DAY - 5 * M, high=110, high_volume=100),  # 30 in all
            bucket(1, T0 + DAY, high=200, high_volume=10_000),  # at the horizon: too late
            bucket(1, T0 + DAY - 30 * M, low=99, low_volume=10),  # forced exit at 99
        ]
    )
    r = play(con, 100, 110, 50)
    assert (r["bought"], r["sold_at_target"], r["forced_out"]) == (50, 30, 20)
    assert r["forced_price"] == 99 and r["forced_price_source"] == "last hour's VWAP"
    # 30 x (110 - 2 - 100) + 20 x (99 - 1 - 100)
    assert r["gp"] == 240 - 40


def test_the_forced_exit_is_the_last_hours_vwap_summed_exactly():
    horizon = T0 + DAY
    con = connect(
        [
            bucket(1, T0, low=100, low_volume=100),  # 10 bought, never sold
            bucket(1, horizon - 65 * M, low=50, low_volume=1_000),  # before the last hour
            bucket(1, horizon - 50 * M, low=91.32, low_volume=8),
            bucket(1, horizon - 10 * M, low=93.96, low_volume=14),
        ]
    )
    r = play(con, 100, 110, 10)
    # (91.32 x 8 + 93.96 x 14) / 22 is exactly 93; a float sum gives 92.999... and floors to 92.
    assert r["forced_out"] == 10 and r["forced_price"] == 93
    assert r["gp"] == 10 * (93 - 1 - 100)


def test_with_no_instant_sell_in_the_last_hour_the_last_one_before_is_used():
    con = connect(
        [
            bucket(1, T0, low=1_000, low_volume=100),
            bucket(1, T0 + 5 * 60 * M, low=940.6, low_volume=5),  # the last instant sell
        ]
    )
    r = play(con, 1_000, 1_100, 10)
    assert r["forced_price"] == 940 and r["forced_price_source"] == "last trade before"
    assert r["gp"] == 10 * (940 - 18 - 1_000)


def test_nothing_bought_means_nothing_sold_and_no_completion():
    con = connect([bucket(1, T0, low=101, low_volume=10_000, high=200, high_volume=10_000)])
    r = play(con, 100, 110, 10)
    assert r == r | {"bought": 0, "buy_done": None, "sold_at_target": 0, "forced_out": 0}
    assert r["forced_price"] is None and r["forced_price_source"] is None and r["gp"] == 0


def test_no_tax_under_50_gp_and_the_tax_is_capped_at_5m_an_item():
    con = connect(
        [
            bucket(1, T0, low=40, low_volume=100),
            bucket(1, T0 + 5 * M, high=49, high_volume=100),
        ]
    )
    assert play(con, 40, 49, 10)["gp"] == 10 * (49 - 40)  # 2% of 49 rounds down to 0
    big = 300_000_000
    con = connect(
        [
            bucket(2, T0, low=big, low_volume=10),
            bucket(2, T0 + 5 * M, high=big + 6_000_000, high_volume=10),
        ]
    )
    assert play(con, big, big + 6_000_000, 1, item=2)["gp"] == 1_000_000  # not 6M of tax


def test_the_matched_first_reading_takes_everything_strictly_past_the_price():
    con = connect(
        [
            bucket(1, T0, low=100, low_volume=1_000),  # at the price: screener only
            bucket(1, T0 + 5 * M, low=99, low_volume=40),  # below it: both
            bucket(1, T0 + 10 * M, high=110, high_volume=1_000),  # at the target: screener only
            bucket(1, T0 + 15 * M, high=111, high_volume=25),  # above it: both
            bucket(1, T0 + DAY - 10 * M, low=95, low_volume=10),
        ]
    )
    s = play(con, 100, 110, 100)
    # 10% of the 1,000 at the price completes the 100 in the first bucket.
    assert (s["bought"], s["buy_done"], s["sold_at_target"]) == (100, "10 Nov 10:15", 100)
    m = play(con, 100, 110, 100, reading="matched_first")
    # 100% of the 40 below the price, done at 10:20; 25 sold above the target, 15 forced at 95.
    assert (m["bought"], m["buy_done"], m["sold_at_target"]) == (40, "10 Nov 10:20", 25)
    assert (m["forced_out"], m["forced_price"]) == (15, 95)
    assert m["gp"] == 25 * (110 - 2 - 100) + 15 * (95 - 1 - 100)


def test_a_window_past_the_data_is_cut_and_marked_incomplete():
    con = connect([bucket(1, T0, low=100, low_volume=100)], far=False)
    r = play(con, 100, 110, 10)
    assert not r["window_complete"] and r["horizon"] == "11 Nov 10:10 UTC"
    # Forced out at the data's end, from what there is.
    assert r["forced_out"] == 10 and r["forced_price"] == 100
    out = sb.run(con, plans(pick(1, 100, 110, 10)))
    assert out["window_complete"] is False


# --- A whole sheet -----------------------------------------------------------------------------


def test_a_cut_quantity_is_also_replayed_at_the_listed_size_from_the_sent_start():
    prices = [
        bucket(1, T0, low=100, low_volume=10_000),  # before the sent start
        bucket(1, T_SENT, low=99, low_volume=600),  # 60 from the sent start
        bucket(2, T0, low=50, low_volume=100),
    ]
    sheet = plans(
        pick(1, 100, 110, 100, sent={"buy": 99, "sell": 109, "qty": 40}), pick(2, 50, 60, 5)
    )
    out = sb.run(connect(prices), sheet)
    cut, same = out["sheets"][0]["items"]
    assert (cut["as_sent"]["qty"], cut["as_sent"]["t0"]) == (40, "10:20")
    assert cut["as_sent"]["screener"]["bought"] == 40
    extra = cut["as_sent_listed_size"]
    assert (extra["buy"], extra["sell"], extra["qty"], extra["t0"]) == (99, 109, 100, "10:20")
    assert extra["screener"]["bought"] == 60
    assert "as_sent_listed_size" not in same
    totals = out["sheets"][0]["totals"]
    assert set(totals) == {"as_listed", "as_sent"}  # the extra plan is not in the totals
    assert totals["as_sent"]["screener"] == sum(
        i["as_sent"]["screener"]["gp"] for i in out["sheets"][0]["items"]
    )


def official_row(**changes):
    row = {
        "bought": 10,
        "sold_at_target": 10,
        "forced_out": 0,
        "forced_price": None,
        "gp": 80,
        "outcome": "win",
        "entry_start": T0,
        "buy": 100,
        "sell": 110,
        "qty": 10,
    }
    return row | changes


MINE = {"bought": 10, "sold_at_target": 10, "forced_out": 0, "forced_price": None, "gp": 80}
LISTED = {"buy": 100, "sell": 110, "qty": 10}


def test_the_official_check_matches_a_row_that_agrees():
    assert sb.check_official([official_row()], MINE, T0, LISTED) == "match"


@pytest.mark.parametrize(
    ("field", "value", "named"),
    [
        ("bought", 9, "bought"),
        ("sold_at_target", 9, "sold_at_target"),
        ("forced_out", 1, "forced_out"),
        ("forced_price", 95, "forced_price"),
        ("gp", 79, "gp"),
        ("entry_start", T0 + 5 * M, "entry_start"),
        ("buy", 99, "plan buy"),
        ("sell", 111, "plan sell"),
        ("qty", 11, "plan qty"),
    ],
)
def test_the_official_check_names_each_field_that_differs(field, value, named):
    verdict = sb.check_official([official_row(**{field: value})], MINE, T0, LISTED)
    assert verdict == f"DIFFERS on {named}"


def test_the_official_check_needs_exactly_one_row():
    assert sb.check_official([], MINE, T0, LISTED) == "0 official rows (expected 1)"
    two = [official_row(), official_row()]
    assert sb.check_official(two, MINE, T0, LISTED) == "2 official rows (expected 1)"


def record(item_id, **changes):
    row = {
        "snapshot_at": H,
        "item_id": item_id,
        "bought_qty": 10,
        "sold_qty": 10,
        "forced_qty": 0,
        "forced_price": None,
        "realised_gp": 80,
        "outcome": "win",
        "entry_start": T0,
        "buy_price": 100,
        "sell_price": 110,
        "feasible_quantity": 10,
    }
    return row | changes


ROUND_TRIP = [
    bucket(1, T0, low=100, low_volume=100),
    bucket(1, T0 + 5 * M, high=110, high_volume=100),
]


def test_a_sheet_is_matched_against_the_official_record():
    sheet = plans(pick(1, 100, 110, 10))
    out = sb.run(connect(ROUND_TRIP, official=[record(1)]), sheet)
    item = out["sheets"][0]["items"][0]
    assert out["official_check"] == item["official_check"] == "match"
    assert item["official"][0]["entry_start"] == T0.isoformat()
    out = sb.run(connect(ROUND_TRIP, official=[record(1, realised_gp=81)]), sheet)
    assert out["official_check"] == "NOT MATCHED: see items"
    assert out["sheets"][0]["items"][0]["official_check"] == "DIFFERS on gp"


def test_without_an_official_record_the_check_says_it_was_not_read():
    out = sb.run(connect(ROUND_TRIP), plans(pick(1, 100, 110, 10)))
    item = out["sheets"][0]["items"][0]
    assert item["official_check"] == "official record not read"
    assert item["official"].startswith("not read: ")
    assert out["official_check"] == "NOT MATCHED: see items"


# --- Parity with the paper record's own scorer -------------------------------------------------

LATE = H + timedelta(hours=1)  # an hour that never went live: it starts at 11:45
PARITY_PRICES = [
    # 1: a full fill sold at the target.
    bucket(1, T0, low=100, low_volume=300),
    bucket(1, T0 + 5 * M, low=99, low_volume=300, high=120, high_volume=1_000),
    bucket(1, H + 2 * 60 * M, high=110, high_volume=600),
    # 2: a partial fill, a few sales and a forced exit at the last hour's VWAP.
    bucket(2, T0 + 30 * M, low=1_000, low_volume=500),
    bucket(2, T0 + 6 * 60 * M, high=1_100, high_volume=200),
    bucket(2, T0 + DAY - 50 * M, low=91.32, low_volume=8),
    bucket(2, T0 + DAY - 10 * M, low=93.96, low_volume=14),
    # 3: no instant sell in the last hour: the last one before.
    bucket(3, T0, low=1_000, low_volume=1_000),
    bucket(3, T0 + 5 * 60 * M, low=940.5, low_volume=5),
    # 4: never fills.
    bucket(4, T0, low=101, low_volume=10_000),
    # 5, in the hour that never went live.
    bucket(5, LATE + 40 * M, low=100, low_volume=1_000),
    bucket(5, LATE + 45 * M, low=100, low_volume=50),
    bucket(5, LATE + 50 * M, high=115, high_volume=100),
]
PARITY_IDEAS = [
    ((H, 1), (100, 110, 50)),
    ((H, 2), (1_000, 1_100, 100)),
    ((H, 3), (1_000, 1_100, 10)),
    ((H, 4), (100, 110, 10)),
    ((LATE, 5), (100, 110, 10)),
]
SOURCES = {"horizon_vwap": "last hour's VWAP", "last_trade": "last trade before", None: None}


def test_the_listed_screener_reading_equals_the_paper_records_own_scorer():
    ideas = [idea(item, b, s, q, hour=h) for (h, item), (b, s, q) in PARITY_IDEAS]
    prices = [*PARITY_PRICES, bucket(999, FAR)]
    con = paper.connect_tables(
        pa.Table.from_pylist(ideas, IDEA_SCHEMA),
        pa.Table.from_pylist(prices, PRICE_SCHEMA),
        pa.Table.from_pylist([{"snapshot_at": H, "published_at": PUBLISHED}], PUBLISH_SCHEMA),
    )
    official = {
        (r["snapshot_at"], r["item_id"]): r
        for r in paper.score(con, end=FAR).to_arrow_table().to_pylist()
    }
    assert len(official) == len(PARITY_IDEAS)
    sheets = {"sheets": []}
    for hour in (H, LATE):
        picks = [pick(i, b, s, q) for (h, i), (b, s, q) in PARITY_IDEAS if h == hour]
        sheets["sheets"] += plans(*picks, hour=hour)["sheets"]
    rows = [
        record(r["item_id"], snapshot_at=r["snapshot_at"], **{k: r[k] for k in RECORD_COLUMNS})
        for r in official.values()
    ]
    out = sb.run(connect(PARITY_PRICES, official=rows), sheets)
    assert out["official_check"] == "match" and out["window_complete"]
    for s, hour in zip(out["sheets"], (H, LATE), strict=True):
        for item in s["items"]:
            o, mine = official[(hour, item["item_id"])], item["as_listed"]["screener"]
            assert (mine["bought"], mine["sold_at_target"], mine["forced_out"]) == (
                o["bought_qty"],
                o["sold_qty"],
                o["forced_qty"],
            )
            assert mine["forced_price"] == o["forced_price"]
            assert mine["forced_price_source"] == SOURCES[o["forced_price_source"]]
            assert mine["gp"] == o["realised_gp"]
            done = o["buy_completed_at"]
            assert mine["buy_done"] == (done and done.strftime("%d %b %H:%M"))
            assert item["as_listed"]["t0"] == o["entry_start"].strftime("%H:%M")
    # Each case did what it was built for.
    sources = {k[1]: r["forced_price_source"] for k, r in official.items()}
    assert sources == {1: None, 2: "horizon_vwap", 3: "last_trade", 4: None, 5: None}
    assert official[(H, 4)]["outcome"] == "no_fill" and not official[(LATE, 5)]["published"]


RECORD_COLUMNS = (
    "bought_qty",
    "sold_qty",
    "forced_qty",
    "forced_price",
    "realised_gp",
    "outcome",
    "entry_start",
    "buy_price",
    "sell_price",
    "feasible_quantity",
)


# --- The commands ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["paper", "backtest", "plans.json", "dir"],
        ["paper", "backtest-pull", "plans.json"],
        ["paper", "backtest-pull", "plans.json", "dir", "out.json"],
        ["paper", "pull", "extra"],
    ],
)
def test_each_paper_step_takes_its_own_number_of_paths(argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2


def test_the_other_paper_steps_still_read_their_cache(tmp_path):
    # An empty cache is not ready, as before, with --cache on either side of the step.
    assert cli.main(["paper", "score", "--cache", str(tmp_path)]) == 4
    assert cli.main(["paper", "--cache", str(tmp_path), "score"]) == 4


def test_the_backtest_waits_for_its_inputs(tmp_path, capsys):
    path = tmp_path / "plans.json"
    path.write_text(json.dumps(plans(pick(1, 100, 110, 10))))
    code = cli.main(["paper", "backtest", str(path), str(tmp_path), str(tmp_path / "out.json")])
    assert code == 4 and "prices_day.parquet" in capsys.readouterr().out


def test_the_hourly_cli_does_not_import_the_backtest():
    code = "import sys, ge_intel.cli; print('ge_intel.sheet_backtest' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_backtest_pull_reads_a_local_lake_and_the_backtest_matches_its_record(
    tmp_path, monkeypatch, capsys
):
    from test_paper_task import lake_with

    ctx = lake_with(tmp_path, [H])
    end = H + timedelta(hours=25)
    ctx.cache.clear()
    assert paper.score_paper(ctx, end - timedelta(hours=1), end)["hours_scored"] == 1
    monkeypatch.setenv("GE_LAKE_ROOT", ctx.lake.root)
    monkeypatch.delenv("GE_EXIT_HARD", raising=False)
    path, folder, out = tmp_path / "plans.json", tmp_path / "sheet", tmp_path / "result.json"
    path.write_text(json.dumps(plans(pick(1, 100, 110, 10))))
    assert cli.main(["paper", "backtest-pull", str(path), str(folder)]) == 0
    assert sorted(p.name for p in folder.iterdir()) == sorted(sb.FILES)
    capsys.readouterr()
    assert cli.main(["paper", "backtest", str(path), str(folder), str(out)]) == 0
    printed = capsys.readouterr().out
    result = json.loads(out.read_text())
    assert result["official_check"] == "match" and result["window_complete"]
    # t0 10:10; 10 bought in the first bucket, all sold in the next: 10 x (110 - 2 - 100).
    assert result["sheets"][0]["totals"]["as_listed"]["screener"] == 80
    assert "   official: match" in printed.splitlines()
    assert printed.splitlines()[0].startswith("data_end ")
