"""Back-test of a sent prospects sheet: each pick replayed over the 24 hours after it, and the
screener's own reading checked against the official paper record. Rules and commands:
docs/methodology/sheet_backtest.md.

Plans per pick:
- `as_listed`: the screener's plan, from when its hour went live (the paper record's t0).
- `as_sent`: the sheet's prices and quantity, from the first 5-minute bucket at or after it was
  sent.
- `as_sent_listed_size`: only where a checker cut the quantity: the sent start at the listed
  size, so the cut's effect is replayed, not scaled (a smaller stack finishes buying sooner).

Readings per plan:
- `screener`: the paper record's rules (paper-v1, casual-v1): a 10% share and tests at the price.
- `matched_first`: a resting offer is matched before trades at worse prices, so every unit traded
  strictly past our price could have been ours (a 100% share); trades exactly at the price are
  left out, because queue position there is unknown.

The rules are re-implemented here on purpose, not read from `paper.score_sql`: the `as_listed`
screener reading must equal the official `gold/paper_record` row, and that check only means
something if the two are built separately. Only t0 (`paper.entry_start`) and the tax
(`reference.item_tax_per_item`, with the exemptions seed the mart uses) are shared.

Inputs are the three files `pull` writes, read through a DuckDB connection (`connect`):
`prices_day.parquet` (silver/prices_5m rows of the plans' items), `publish_runs.parquet`
(ops/task_runs rows of the publish task) and `official_record.parquet` (the sheets' rows of
gold/paper_record).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import duckdb

from ge_intel.paper import FIVE_MINUTES, entry_start
from ge_intel.policies import CASUAL_V1
from ge_intel.reference import item_tax_per_item
from ge_intel.timegrid import parse_utc

PRICES, PUBLISH_RUNS, OFFICIAL = "prices_day", "publish_runs", "official_record"
FILES = tuple(f"{name}.parquet" for name in (PRICES, PUBLISH_RUNS, OFFICIAL))
ENTRY_WINDOW = timedelta(hours=CASUAL_V1.entry_window_hours)
HORIZON = timedelta(hours=CASUAL_V1.exit_horizon_hours)
# reading -> (share in basis points, strict price tests)
READINGS = {
    "screener": (round(CASUAL_V1.queue_share * 10_000), False),
    "matched_first": (10_000, True),
}
PLANS = ("as_listed", "as_sent", "as_sent_listed_size")
CHECKED = ["bought", "sold_at_target", "forced_out", "forced_price", "gp"]


SHEET_KEYS, PICK_KEYS = ("sheet", "hour", "sent_at", "picks"), ("item_id", "name", "listed", "sent")


def load_plans(path: Path) -> dict:
    """The plans file, or a ValueError saying in plain words why it is not one."""
    plans = json.loads(Path(path).read_text())
    sheets = plans.get("sheets") if isinstance(plans, dict) else None
    if not isinstance(sheets, list) or not sheets:
        raise ValueError(f"{path}: no sheets")
    for s in sheets:
        if not isinstance(s, dict) or any(not s.get(k) for k in SHEET_KEYS):
            raise ValueError(f"{path}: every sheet needs {', '.join(SHEET_KEYS)}")
        if any(not isinstance(p, dict) or any(k not in p for k in PICK_KEYS) for p in s["picks"]):
            raise ValueError(f"{path}: every pick needs {', '.join(PICK_KEYS)}")
    return plans


def connect(folder: Path) -> duckdb.DuckDBPyConnection:
    """A connection over the files `pull` wrote. The official record may be missing: the
    check then says it was not read."""
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    for name in (PRICES, PUBLISH_RUNS, OFFICIAL):
        path = Path(folder) / f"{name}.parquet"
        if path.exists():
            con.sql(f"create view {name} as select * from read_parquet('{path}')")
    return con


def connect_tables(prices, publish_runs, official=None) -> duckdb.DuckDBPyConnection:
    """A connection over in-memory Arrow tables of the same three inputs (tests)."""
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    for name, table in ((PRICES, prices), (PUBLISH_RUNS, publish_runs), (OFFICIAL, official)):
        if table is not None:
            con.register(name, table)
    return con


def data_end(con: duckdb.DuckDBPyConnection) -> datetime:
    """End of the newest bucket in the prices."""
    return con.sql(f"select max(bucket_start) + interval 5 minute from {PRICES}").fetchone()[0]


def _ts(moment: datetime) -> str:
    return f"timestamptz '{moment.isoformat()}'"


def published_at(con: duckdb.DuckDBPyConnection, hour: datetime) -> datetime | None:
    """The hour's first successful publish; every row of the file is a publish run."""
    return con.sql(
        f"select min(finished_at) from {PUBLISH_RUNS} "
        f"where status = 'success' and interval_end = {_ts(hour)}"
    ).fetchone()[0]


def starts(
    con: duckdb.DuckDBPyConnection, sheet: dict
) -> tuple[datetime | None, datetime, datetime]:
    """The hour's first publish, the listed start and the sent start. The listed start is the
    paper record's t0 (the first 5-minute bucket at or after the first publish, or 45 minutes
    after the hour if it never went live); the sent start is the first bucket at or after
    `sent_at`. Fractional seconds count: 09:10:00.01 starts at 09:15."""
    hour, sent_at = parse_utc(sheet["hour"]), parse_utc(sheet["sent_at"])
    pub = published_at(con, hour)
    return pub, entry_start(hour, pub), entry_start(hour, sent_at)


def _buckets(con, item: int, lo: datetime, hi: datetime, cols: str) -> list[tuple]:
    return con.sql(
        f"select bucket_start, {cols} from {PRICES} where item_id = {int(item)} "
        f"and bucket_start >= {_ts(lo)} and bucket_start < {_ts(hi)} order by bucket_start"
    ).fetchall()


def forced_price(con, item: int, horizon: datetime) -> tuple[int | None, str]:
    """The last hour's instant-sell VWAP, rounded down from an exact sum, or the last instant
    sell before the horizon."""
    v = con.sql(
        "select floor(cast(sum(cast(avg_low_price as decimal(38, 6)) * low_volume) as double) "
        f"/ nullif(sum(low_volume), 0)) from {PRICES} where item_id = {int(item)} "
        f"and avg_low_price is not null and bucket_start >= {_ts(horizon - timedelta(hours=1))} "
        f"and bucket_start < {_ts(horizon)}"
    ).fetchone()[0]
    if v is not None:
        return int(v), "last hour's VWAP"
    v = con.sql(
        f"select floor(arg_max(avg_low_price, bucket_start)) from {PRICES} "
        f"where item_id = {int(item)} and avg_low_price is not null "
        f"and bucket_start < {_ts(horizon)}"
    ).fetchone()[0]
    return (None, "none") if v is None else (int(v), "last trade before")


def play(
    con,
    item: int,
    buy: int,
    sell: int,
    qty: int,
    t0: datetime,
    reading: str,
    end: datetime,
    tax,
) -> dict:
    """One plan under one reading, from prices up to `end` (the data's end). `tax(price)` is
    the tax on one unit. A window past `end` is cut there and the row says so."""
    share_bp, strict = READINGS[reading]
    horizon = t0 + HORIZON
    buy_ok = (lambda lo: lo < buy) if strict else (lambda lo: lo <= buy)
    sell_ok = (lambda hi: hi > sell) if strict else (lambda hi: hi >= sell)
    entry = [
        (b, v)
        for b, lo, v in _buckets(
            con, item, t0, min(t0 + ENTRY_WINDOW, end), "avg_low_price, low_volume"
        )
        if lo is not None and buy_ok(lo)
    ]
    bought = min(qty, sum(v for _, v in entry) * share_bp // 10_000)
    done, cum = None, 0
    for b, v in entry:
        cum += v
        if bought and cum * share_bp // 10_000 >= bought:
            done = b + FIVE_MINUTES
            break
    sold = 0
    if bought:
        exits = _buckets(con, item, done, min(horizon, end), "avg_high_price, high_volume")
        volume = sum(v for _, hi, v in exits if hi is not None and sell_ok(hi))
        sold = min(bought, volume * share_bp // 10_000)
    left = bought - sold
    fp, source = forced_price(con, item, min(horizon, end)) if left else (None, None)
    gp = sold * (sell - tax(sell) - buy)
    if left:
        gp += left * ((fp or 0) - tax(fp or 0) - buy)
    return {
        "bought": bought,
        "buy_done": None if not done else done.strftime("%d %b %H:%M"),
        "sold_at_target": sold,
        "forced_out": left,
        "forced_price": fp,
        "forced_price_source": source,
        "gp": gp,
        "cost": bought * buy,
        "window_complete": end >= horizon,
        "horizon": horizon.strftime("%d %b %H:%M UTC"),
    }


def official_rows(con) -> dict | str:
    """The official rows by (hour, item), or why they could not be read."""
    try:
        rows = con.sql(
            "select snapshot_at, item_id, bought_qty, sold_qty, forced_qty, forced_price, "
            "realised_gp, outcome, entry_start, buy_price, sell_price, feasible_quantity "
            f"from {OFFICIAL}"
        ).fetchall()
    except duckdb.Error as exc:
        return f"not read: {exc}"
    keys = [*CHECKED, "outcome", "entry_start", "buy", "sell", "qty"]
    official: dict = {}
    for r in rows:
        official.setdefault((r[0], r[1]), []).append(dict(zip(keys, r[2:], strict=True)))
    return official


def check_official(offs: list[dict], mine: dict, t_listed: datetime, listed: dict) -> str:
    """'match', or the fields on which the official row differs from the `as_listed` screener
    reading: the five results, the start, and the plan's buy, sell and quantity."""
    if len(offs) != 1:
        return f"{len(offs)} official rows (expected 1)"
    o = offs[0]
    diffs = [f for f in CHECKED if o[f] != mine[f]]
    if o["entry_start"] != t_listed:
        diffs.append("entry_start")
    diffs += [f"plan {k}" for k in ("buy", "sell", "qty") if o[k] != listed[k]]
    return "match" if not diffs else "DIFFERS on " + ", ".join(diffs)


def _jsonable(row: dict) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()}


def run(con, plans: dict) -> dict:
    """Every sheet, pick, plan and reading, with the official check and per-sheet totals."""
    end = data_end(con)
    official = official_rows(con)
    out = {"data_end": end.isoformat(), "sheets": [], "official_check": "match"}
    for s in plans["sheets"]:
        hour = parse_utc(s["hour"])
        pub, t_listed, t_sent = starts(con, s)
        sheet = {
            "sheet": s["sheet"],
            "hour": hour.isoformat(),
            "live_at": pub and pub.isoformat(),
            "t0_listed": t_listed.strftime("%H:%M"),
            "t0_sent": t_sent.strftime("%H:%M"),
            "items": [],
        }
        for pk in s["picks"]:
            listed, sent = pk["listed"], pk["sent"]
            chosen = {
                "as_listed": (listed["buy"], listed["sell"], listed["qty"], t_listed),
                "as_sent": (sent["buy"], sent["sell"], sent["qty"], t_sent),
            }
            if sent["qty"] != listed["qty"]:
                chosen["as_sent_listed_size"] = (sent["buy"], sent["sell"], listed["qty"], t_sent)
            entry = {"item_id": pk["item_id"], "name": pk["name"]}

            def tax(price, item=pk["item_id"], hour=hour):  # exempt items pay none
                return item_tax_per_item(item, int(price), hour)

            for name, (b, sl, q, t0) in chosen.items():
                entry[name] = {"buy": b, "sell": sl, "qty": q, "t0": t0.strftime("%H:%M")}
                for reading in READINGS:
                    entry[name][reading] = play(con, pk["item_id"], b, sl, q, t0, reading, end, tax)
            if isinstance(official, str):
                entry["official"], verdict = official, "official record not read"
            else:
                offs = official.get((hour, pk["item_id"]), [])
                verdict = check_official(offs, entry["as_listed"]["screener"], t_listed, listed)
                entry["official"] = [_jsonable(o) for o in offs]
            entry["official_check"] = verdict
            if verdict != "match":
                out["official_check"] = "NOT MATCHED: see items"
            sheet["items"].append(entry)
        sheet["totals"] = {
            plan: {r: sum(i[plan][r]["gp"] for i in sheet["items"]) for r in READINGS}
            for plan in ("as_listed", "as_sent")
        }
        out["sheets"].append(sheet)
    out["window_complete"] = all(
        i[plan][r]["window_complete"]
        for s in out["sheets"]
        for i in s["items"]
        for plan in PLANS
        if plan in i
        for r in READINGS
    )
    return out


def report(result: dict) -> list[str]:
    """The result as lines: one per pick, plan and reading, then each sheet's totals."""
    lines = [
        f"data_end {result['data_end']} | window_complete {result['window_complete']} "
        f"| official_check {result['official_check']}"
    ]
    for s in result["sheets"]:
        lines.append(
            f"== {s['sheet']}: live at {s['live_at']}, "
            f"t0 listed {s['t0_listed']}, sent {s['t0_sent']}"
        )
        for it in s["items"]:
            for plan in PLANS:
                if plan not in it:
                    continue
                p = it[plan]
                for reading in READINGS:
                    r = p[reading]
                    lines.append(
                        f"{it['name'][:19]:19s} {plan:19s} {reading:13s} "
                        f"{p['buy']}/{p['sell']} x{p['qty']} from {p['t0']}: "
                        f"bought {r['bought']} ({r['buy_done']}), sold {r['sold_at_target']}, "
                        f"forced {r['forced_out']} at {r['forced_price']} -> {r['gp']:+,} GP  "
                        f"complete={r['window_complete']}"
                    )
            lines.append(f"   official: {it['official_check']}")
        lines.append(f"   totals: {s['totals']}")
    return lines


def pull(plans: dict, out: Path, root: str, storage_options: dict[str, str] | None) -> dict:
    """Read only, from the lake: the plans' 5-minute prices (from the day before the first
    sheet's hour to the day after the last), the publish runs, and the official paper-record
    rows of each sheet's hour and items."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from deltalake import DeltaTable

    from ge_intel.paper import RECORD, _dates

    hours = [parse_utc(s["hour"]) for s in plans["sheets"]]
    items = sorted({p["item_id"] for s in plans["sheets"] for p in s["picks"]})
    dates = _dates(min(hours) - timedelta(days=1), max(hours) + timedelta(days=1))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)

    def read(table, **kw):
        return DeltaTable(f"{root}/{table}", storage_options=storage_options).to_pyarrow_table(**kw)

    prices = read(
        "silver/prices_5m",
        filters=[("bucket_date", "in", dates), ("item_id", "in", items)],
        columns=[
            "bucket_start",
            "item_id",
            "avg_high_price",
            "high_volume",
            "avg_low_price",
            "low_volume",
        ],
    )
    pq.write_table(prices, out / FILES[0])
    runs = read("ops/task_runs", columns=["task", "status", "interval_end", "finished_at"])
    runs = runs.filter(pc.equal(runs["task"], "publish"))
    pq.write_table(runs, out / FILES[1])
    record = read(
        RECORD,
        filters=[
            ("snapshot_date", "in", sorted({h.date() for h in hours})),
            ("snapshot_at", "in", hours),
            ("item_id", "in", items),
        ],
    )
    pq.write_table(record, out / FILES[2])
    newest = pc.max(prices["bucket_start"]).as_py()
    return {
        "prices": prices.num_rows,
        "first_date": dates[0].isoformat(),
        "last_date": dates[-1].isoformat(),
        "newest_bucket": newest and newest.isoformat(),
        "publish_runs": runs.num_rows,
        "official_rows": record.num_rows,
    }
