"""Anomaly scan v1 (AT6): market moves that persist, with data faults held back by reason.

The hourly path runs it only inside `anomaly_feed.feed` (tests/test_anomaly.py). The feed never
raises: a fault or a timeout publishes it as unavailable, and the hour still goes live.

An hour is labelled by its start, so hour `T` covers the buckets in [T, T + 1h). The mart's
`snapshot_at` is the end of its price hour, so its Data grade for hour `T` is the row with
`snapshot_at = T + 1h` (`price_window_start = T`).

Per item-hour: each side's VWAP, volume, traded buckets, and minutes from the end of its last
traded bucket to the hour's end. A side traded in a bucket when its price is set and its volume
is above zero. The mid is the mean of the two VWAPs, so an hour needs both sides. It is moved
when its robust z, (mid - median) / (1.4826 x MAD) over the item's hourly mids in the previous
168 hours of the same measurement regime, is at least 3 either way; on a flat history (MAD 0)
any departure counts as a move, and the `no_history` rule holds it back. A regime change restarts
the history, so a new source's level is never read as a move. A candidate has moved the same way
for at least two hours in a row. Its rules are checked on both of the last two hours; any hit
holds it back. An hour with fewer than 12 buckets recorded for the whole market is an outage.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime

import duckdb
import pyarrow as pa

from ge_intel.ingest import TRAILING_BUCKETS, classify
from ge_intel.timegrid import FIVE_MIN, grid, sql_ts

VERSION = "anomaly-v1"
Z_MIN = 3.0  # robust z for a move
OTHER_SIDE_Z_MIN = 1.5  # each side must also move this far on its own history
MAD_SCALE = 1.4826  # MAD to standard deviation under a normal distribution
HISTORY_HOURS = 168
MIN_HISTORY_HOURS = 72
PERSIST_HOURS = 2
STALE_MINUTES = 30

# (reason code, SQL over one checked hour); `checks` columns in SCAN_SQL. Order is fixed.
RULES = (
    ("outage", "outage_buckets > 0 or recorded_buckets < 12"),
    ("grade_c", "data_grade = 'C'"),
    ("single_trade", "least(high_buckets, low_buckets) = 1 or least(high_volume, low_volume) = 1"),
    ("stale_side", f"greatest(high_minutes, low_minutes) > {STALE_MINUTES}"),
    ("one_bucket_spike", "not trimmed_moved"),
    ("one_sided", "not (high_moved and low_moved)"),
    ("no_history", f"history_hours < {MIN_HISTORY_HOURS} or not mad_mid > 0"),
)
REASONS = tuple(code for code, _ in RULES)


def _moved(value: str, median: str, mad: str, z: float) -> str:
    """SQL: `value` sits at least `z` robust z from `median` in the move's direction (`dir`);
    on a flat history (MAD 0), any departure that way."""
    return (
        f"case when {mad} > 0 then dir * ({value} - {median}) >= {z} * {MAD_SCALE} * {mad} "
        f"else dir * ({value} - {median}) > 0 end"
    )


def _z(value: str, median: str, mad: str) -> str:
    return f"case when {mad} > 0 then ({value} - {median}) / ({MAD_SCALE} * {mad}) end"


# A side with a flat history (MAD 0) is measured on the mid's spread, so a 1 GP tick is no move.
MAD_HIGH = "coalesce(nullif(mad_high, 0), mad_mid)"
MAD_LOW = "coalesce(nullif(mad_low, 0), mad_mid)"


SCAN_SQL = f"""
with trades as (  -- a side's price and volume only where it traded in the bucket
    select
        item_id,
        bucket_start,
        regime_id,
        date_trunc('hour', bucket_start) as hour,
        case when avg_high_price is not null and high_volume > 0 then avg_high_price end as hp,
        case when avg_high_price is not null and high_volume > 0 then high_volume end as hv,
        case when avg_low_price is not null and low_volume > 0 then avg_low_price end as lp,
        case when avg_low_price is not null and low_volume > 0 then low_volume end as lv
    from prices
),

hours as (
    select
        item_id,
        hour,
        cast(epoch(hour) as bigint) // 3600 as h,
        max(regime_id) as regime_id,
        sum(hp * hv) / sum(hv) as high_vwap,
        sum(lp * lv) / sum(lv) as low_vwap,
        coalesce(sum(hv), 0) as high_volume,
        coalesce(sum(lv), 0) as low_volume,
        count(hp) as high_buckets,
        count(lp) as low_buckets,
        date_diff('minute', max(bucket_start) filter (where hp is not null) + interval 5 minute,
            hour + interval 1 hour) as high_minutes,
        date_diff('minute', max(bucket_start) filter (where lp is not null) + interval 5 minute,
            hour + interval 1 hour) as low_minutes
    from trades
    group by item_id, hour
),

stats as (  -- each hour against the item's previous 168 hours in the same measurement regime
    select
        *,
        (high_vwap + low_vwap) / 2 as mid,
        count(mid) over w as history_hours,
        median(mid) over w as median_mid,
        mad(mid) over w as mad_mid,
        median(high_vwap) over w as median_high,
        mad(high_vwap) over w as mad_high,
        median(low_vwap) over w as median_low,
        mad(low_vwap) over w as mad_low
    from hours
    window w as (partition by item_id, regime_id order by h
        range between {HISTORY_HOURS} preceding and 1 preceding)
),

moves as (
    select *, cast(sign(mid - median_mid) as integer) as dir
    from stats
    where mid is not null and median_mid is not null and mid <> median_mid
),

runs as materialized (  -- moved hours in a row the same way: h - row_number is constant
    select
        * exclude (island),
        row_number() over (partition by item_id, dir, island order by h) as run_hours
    from (
        select *, h - row_number() over (partition by item_id, dir order by h) as island
        from moves
        where {_moved("mid", "median_mid", "mad_mid", Z_MIN)}
    )
),

candidates as (
    select item_id, h
    from runs
    where run_hours >= {PERSIST_HOURS}
      and hour >= timestamptz '{{start}}' and hour < timestamptz '{{end}}'
),

checked as (  -- each candidate's last two hours
    select distinct r.*
    from runs r
    join candidates c on r.item_id = c.item_id and r.h between c.h - 1 and c.h
),

ranked as (  -- each side's buckets, the one whose removal pulls its VWAP back most first
    select
        *,
        row_number() over (partition by item_id, hour  -- ties: the heavier, then earlier
            order by dir * high_loo asc nulls last, hv desc, bucket_start) as high_rank,
        row_number() over (partition by item_id, hour
            order by dir * low_loo asc nulls last, lv desc, bucket_start) as low_rank
    from (  -- each side's VWAP without the bucket (leave one out)
        select
            t.*,
            k.dir,
            k.high_buckets,
            k.low_buckets,
            (sum(hp * hv) over s - hp * hv) / nullif(sum(hv) over s - hv, 0) as high_loo,
            (sum(lp * lv) over s - lp * lv) / nullif(sum(lv) over s - lv, 0) as low_loo
        from trades t
        join checked k using (item_id, hour)
        window s as (partition by item_id, hour)
    )
),

trimmed as (  -- the hour without each side's most extreme bucket (a one-bucket side is kept)
    select
        item_id,
        hour,
        (sum(hp * hv) filter (where high_rank > 1 or high_buckets < 2)
            / sum(hv) filter (where high_rank > 1 or high_buckets < 2)
        + sum(lp * lv) filter (where low_rank > 1 or low_buckets < 2)
            / sum(lv) filter (where low_rank > 1 or low_buckets < 2)) / 2 as trimmed_mid
    from ranked
    group by item_id, hour
),

outage_hours as (
    select date_trunc('hour', bucket_start) as hour, count(*) as outage_buckets
    from outages
    group by 1
),

recorded_hours as (  -- buckets with any rows: under 12 is a gap the manifest may not list yet
    select hour, count(distinct bucket_start) as recorded_buckets
    from trades
    where hour in (select hour from checked)
    group by 1
),

checks as materialized (
    select
        k.*,
        coalesce(o.outage_buckets, 0) as outage_buckets,
        coalesce(r.recorded_buckets, 0) as recorded_buckets,
        g.data_grade,
        coalesce({_moved("trimmed_mid", "median_mid", "mad_mid", Z_MIN)}, false) as trimmed_moved,
        {_moved("high_vwap", "median_high", MAD_HIGH, OTHER_SIDE_Z_MIN)} as high_moved,
        {_moved("low_vwap", "median_low", MAD_LOW, OTHER_SIDE_Z_MIN)} as low_moved,
        {_z("mid", "median_mid", "mad_mid")} as z,
        {_z("high_vwap", "median_high", MAD_HIGH)} as high_z,
        {_z("low_vwap", "median_low", MAD_LOW)} as low_z
    from checked k
    left join trimmed t using (item_id, hour)
    left join outage_hours o using (hour)
    left join recorded_hours r using (hour)
    left join (select item_id, hour, max(data_grade) as data_grade from grades group by all) g
        using (item_id, hour)
),

flags as (
    select
        c.item_id,
        c.h,
        {", ".join(f"bool_or(coalesce({sql}, false)) as {code}" for code, sql in RULES)}
    from candidates c
    join checks k on k.item_id = c.item_id and k.h between c.h - 1 and c.h
    group by c.item_id, c.h
)

select k.*, {", ".join(f"f.{code}" for code in REASONS)}
from checks k
join flags f using (item_id, h)
order by k.hour, k.item_id
"""

TS = pa.timestamp("us", tz="UTC")
ALERT_SCHEMA = pa.schema(
    [
        ("item_id", pa.int32()),
        ("hour", TS),
        ("direction", pa.string()),
        ("move_percent", pa.float64()),
        ("z", pa.float64()),
        ("persistence_hours", pa.int32()),
        ("high_volume", pa.int64()),
        ("low_volume", pa.int64()),
        ("data_grade", pa.string()),
        ("evidence", pa.list_(pa.string())),
    ]
)
HELD_SCHEMA = ALERT_SCHEMA.append(pa.field("reasons", pa.list_(pa.string())))
OUTAGES_SCHEMA = pa.schema([("bucket_start", TS)])
GRADES_SCHEMA = pa.schema([("item_id", pa.int32()), ("hour", TS), ("data_grade", pa.string())])


def derive_outages(prices: pa.Table, end: datetime | None = None) -> pa.Table:
    """Outage buckets by the ingest rule, for when no manifest is at hand: a bucket whose item
    count is below 0.6 x the median of the `ok` buckets in the previous 24 hours. A bucket with
    no rows at all, up to `end` when given, counts zero items, as ingest records it."""
    con = duckdb.connect()
    con.register("prices", prices)
    counts = dict(
        con.sql("select bucket_start, count(distinct item_id) from prices group by 1").fetchall()
    )
    if not counts:
        return OUTAGES_SCHEMA.empty_table()
    trailing: deque[tuple[datetime, int]] = deque()
    out = []
    for bucket in grid(min(counts), max(max(counts) + FIVE_MIN, end or min(counts))):
        while trailing and trailing[0][0] < bucket - TRAILING_BUCKETS * FIVE_MIN:
            trailing.popleft()
        n = counts.get(bucket, 0)
        status, _ = classify(n, [c for _, c in trailing])
        if status == "ok":
            trailing.append((bucket, n))
        else:
            out.append(bucket)
    return pa.table({"bucket_start": pa.array(out, TS)})


def _evidence(r: dict, grade: str) -> list[str]:
    word = "up" if r["dir"] > 0 else "down"
    pct = 100 * (r["mid"] / r["median_mid"] - 1)
    z = f"robust z {r['z']:+.1f}" if r["z"] is not None else "no robust z: flat history"
    sides = ", ".join(
        f"{name} history flat (MAD 0)"
        if v is None
        else f"{name} z {v:+.1f}" + (" on the mid's spread (own history flat)" if not mad else "")
        for name, v, mad in (
            ("instant-buy", r["high_z"], r["mad_high"]),
            ("instant-sell", r["low_z"], r["mad_low"]),
        )
    )
    return [
        f"mid {word} {abs(pct):.1f}% on its 7-day median of {r['median_mid']:,.0f} GP ({z})",
        f"each side on its own history: {sides}",
        f"moved {r['run_hours']} hours in a row",
        f"volume {r['high_volume']:,} instant-buy and {r['low_volume']:,} instant-sell in the hour",
        f"traded in {r['high_buckets']} and {r['low_buckets']} of 12 buckets; last trades "
        f"{r['high_minutes']} and {r['low_minutes']} minutes before the hour's end",
        f"{r['history_hours']} hourly mids in the 7-day history",
        f"Data grade {grade}",
    ]


def scan(
    prices: pa.Table,
    start: datetime,
    end: datetime,
    outages: pa.Table | None = None,
    grades: pa.Table | None = None,
) -> tuple[pa.Table, pa.Table]:
    """Alerts and held-back candidates for the hours in [start, end), in one DuckDB pass.

    `prices` is silver `prices_5m` and should start at least `HISTORY_HOURS` + 1 hours before
    `start` (7 days of history for the hour before `start`), as the feed reads it. With
    `outages`, an earlier start changes only `run_hours`. Without them, the trailing day the
    outage rule needs falls inside that history.
    `outages` holds the manifest's outage bucket starts; without it they are derived from the
    prices. `grades` holds (item_id, hour, data_grade) with the hour labelled by its start.
    """
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.register("prices", prices)
    con.register("outages", derive_outages(prices, end) if outages is None else outages)
    con.register("grades", GRADES_SCHEMA.empty_table() if grades is None else grades)
    rel = con.sql(SCAN_SQL.replace("{start}", sql_ts(start)).replace("{end}", sql_ts(end)))
    alerts, held = [], []
    for values in rel.fetchall():
        r = dict(zip(rel.columns, values, strict=True))
        grade = r["data_grade"] or "unknown"
        record = {
            "item_id": r["item_id"],
            "hour": r["hour"],
            "direction": "up" if r["dir"] > 0 else "down",
            "move_percent": round(100 * (r["mid"] / r["median_mid"] - 1), 2),
            "z": None if r["z"] is None else round(r["z"], 2),
            "persistence_hours": r["run_hours"],
            "high_volume": r["high_volume"],
            "low_volume": r["low_volume"],
            "data_grade": grade,
            "evidence": _evidence(r, grade),
        }
        reasons = [code for code in REASONS if r[code]]
        if reasons:
            held.append({**record, "reasons": reasons})
        else:
            alerts.append(record)
    return (
        pa.Table.from_pylist(alerts, schema=ALERT_SCHEMA),
        pa.Table.from_pylist(held, schema=HELD_SCHEMA),
    )
