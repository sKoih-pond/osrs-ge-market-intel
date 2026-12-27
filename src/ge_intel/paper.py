"""The paper record (AT7) and the Execution grade (AT1): every idea scored under its execution
policy from the 5-minute prices that came after it. Rules: docs/methodology/paper_record.md.

Everything runs in DuckDB over four relations the caller registers on the connection:
- `ideas`: idea rows of gold/market_snapshot (`is_idea` true),
- `prices`: silver/prices_5m rows (bucket_start, item_id, avg_high_price, high_volume,
  avg_low_price, low_volume),
- `publishes`: one row per hour that went live (snapshot_at, published_at),
- `not_flippable`: the seed's item ids.
"""

from __future__ import annotations

import csv
import json
import math
from bisect import bisect_right
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa

from ge_intel import tax
from ge_intel.policies import CASUAL_V1, Policy
from ge_intel.timegrid import iso, sql_ts

SCORER_VERSION = "paper-v1"
GRADE_VERSION = "exec-grade-v1"
ACCURACY_VERSION = "accuracy-v1"
PUBLISHED_RANK = 100  # the page lists the top 100 ideas
UNPUBLISHED_START = timedelta(minutes=45)  # an hour that never went live: its AT4 deadline
GRADE_DAYS = 14
GRADE_MIN_FILLED = 30
GRADE_A_CAPTURE = 0.30
SEED = Path(__file__).parent / "seeds" / "not_flippable.csv"


def not_flippable_ids(path: Path = SEED) -> list[int]:
    with path.open(newline="") as f:
        return [int(row["item_id"]) for row in csv.DictReader(f)]


def _tax(price: str, exempt: str) -> str:
    # ADR-0007 from its one source, tax.py: the rate in force at the idea's hour (`snapshot_at`),
    # as the mart's macro reads it (dbt_plugin.py). A new era leaves the hours before it unchanged.
    rate = "0"
    for era in tax.TAX_ERAS:  # oldest first; each later era wraps the earlier ones
        since = f"timestamptz '{era.starts_at.isoformat()}'"
        rate = f"case when snapshot_at >= {since} then {era.rate_bp} else {rate} end"
    cap = tax.TAX_CAP_PER_ITEM
    return f"(case when {exempt} then 0 else least(({price} * ({rate})) // 10000, {cap}) end)"


def score_sql(policy: Policy, data_end: datetime) -> str:
    """One row per scorable idea: its entry, exit and realised GP after tax."""
    share_bp = round(policy.queue_share * 10_000)
    entry_h, exit_h = policy.entry_window_hours, policy.exit_horizon_hours
    end = f"timestamptz '{data_end.isoformat()}'"
    start_fallback = int(UNPUBLISHED_START.total_seconds())
    return f"""
with base as (
    select
        i.*,
        u.published_at,
        u.published_at is not null and i.idea_rank <= {PUBLISHED_RANK} as published,
        n.item_id is not null as not_flippable,
        to_timestamp(ceil(epoch_us(coalesce(u.published_at,
            i.snapshot_at + interval {start_fallback} second)) / 300000000.0) * 300) as t0
    from ideas i
    left join publishes u using (snapshot_at)
    left join not_flippable n using (item_id)
    where i.is_idea and i.policy_id = '{policy.id}'
),

scorable as (
    select *, t0 + interval {exit_h} hour as horizon
    from base
    where t0 + interval {exit_h} hour <= {end}
),

entry as (  -- buckets where an instant sell met our buy price
    select
        s.snapshot_at, s.item_id, p.bucket_start,
        sum(p.low_volume) over (
            partition by s.snapshot_at, s.item_id order by p.bucket_start
            rows between unbounded preceding and current row) as cum_volume
    from scorable s
    join prices p
      on p.item_id = s.item_id
     and p.bucket_start >= s.t0 and p.bucket_start < s.t0 + interval {entry_h} hour
    where p.avg_low_price is not null and p.avg_low_price <= s.buy_price
),

bought as (
    select
        s.snapshot_at, s.item_id,
        least(s.feasible_quantity,
              (coalesce(max(e.cum_volume), 0) * {share_bp}) // 10000)::bigint as bought_qty
    from scorable s
    left join entry e using (snapshot_at, item_id)
    group by s.snapshot_at, s.item_id, s.feasible_quantity
),

completed as (
    select e.snapshot_at, e.item_id, min(e.bucket_start) + interval 5 minute as buy_completed_at
    from entry e
    join bought b using (snapshot_at, item_id)
    where b.bought_qty > 0 and (e.cum_volume * {share_bp}) // 10000 >= b.bought_qty
    group by 1, 2
),

held as (
    select s.*, b.bought_qty, c.buy_completed_at
    from scorable s
    join bought b using (snapshot_at, item_id)
    left join completed c using (snapshot_at, item_id)
),

target as (  -- instant buys at or above our sell price after the buy completed
    select h.snapshot_at, h.item_id, sum(p.high_volume) as target_volume
    from held h
    join prices p
      on p.item_id = h.item_id
     and p.bucket_start >= h.buy_completed_at and p.bucket_start < h.horizon
    where h.bought_qty > 0 and p.avg_high_price is not null and p.avg_high_price >= h.sell_price
    group by 1, 2
),

last_hour as (
    select h.snapshot_at, h.item_id,
        -- An exact sum first: a float sum depends on row order, which moved some floors by 1 GP.
        floor(cast(sum(cast(p.avg_low_price as decimal(38, 6)) * p.low_volume) as double)
              / nullif(sum(p.low_volume), 0))::bigint as vwap
    from held h
    join prices p
      on p.item_id = h.item_id
     and p.bucket_start >= h.horizon - interval 1 hour and p.bucket_start < h.horizon
    where h.bought_qty > 0 and p.avg_low_price is not null
    group by 1, 2
),

sold as (
    select h.*,
        least(h.bought_qty,
              (coalesce(t.target_volume, 0) * {share_bp}) // 10000)::bigint as sold_qty,
        l.vwap as horizon_vwap
    from held h
    left join target t using (snapshot_at, item_id)
    left join last_hour l using (snapshot_at, item_id)
),

fallback as (  -- forced exit with no instant sell in the last hour: the last one before it
    select s.snapshot_at, s.item_id,
        floor(arg_max(p.avg_low_price, p.bucket_start))::bigint as last_price
    from sold s
    join prices p on p.item_id = s.item_id and p.bucket_start < s.horizon
    where s.bought_qty > s.sold_qty and s.horizon_vwap is null and p.avg_low_price is not null
    group by 1, 2
),

priced as (
    select s.*,
        s.bought_qty - s.sold_qty as forced_qty,
        case when s.bought_qty > s.sold_qty then coalesce(s.horizon_vwap, f.last_price) end
            as forced_price,
        case
            when s.bought_qty <= s.sold_qty then null
            when s.horizon_vwap is not null then 'horizon_vwap'
            when f.last_price is not null then 'last_trade'
            else 'none'
        end as forced_price_source
    from sold s
    left join fallback f using (snapshot_at, item_id)
),

result as (
    select *,
        sold_qty * (sell_price - {_tax("sell_price", "tax_exempt")})
          + forced_qty * (coalesce(forced_price, 0)
                          - {_tax("coalesce(forced_price, 0)", "tax_exempt")})
          - bought_qty * buy_price as realised_gp
    from priced
)

select
    policy_id,
    '{SCORER_VERSION}' as scorer_version,
    snapshot_at,
    cast(snapshot_at as date) as snapshot_date,
    item_id,
    name,
    members,
    idea_rank,
    data_grade,
    published,
    published_at,
    not_flippable,
    t0 as entry_start,
    horizon,
    buy_price,
    sell_price,
    feasible_quantity,
    tax_exempt,
    net_gp as promised_gp,
    bought_qty,
    buy_completed_at,
    sold_qty,
    forced_qty,
    forced_price,
    forced_price_source,
    cast(realised_gp as bigint) as realised_gp,
    case when bought_qty = 0 then 'no_fill' when realised_gp > 0 then 'win'
         when realised_gp < 0 then 'loss' else 'flat' end as outcome
from result
order by snapshot_at, item_id
"""


def grade_sql(as_of: datetime, days: int = GRADE_DAYS) -> str:
    """Each item's Execution grade at `as_of`, from ideas of the `days` before it that were
    already scored then. Reads a relation `scored` (the output of `score_sql`)."""
    t = f"timestamptz '{as_of.isoformat()}'"
    return f"""
with rec as (
    select
        item_id,
        count(*) as ideas_scored,
        count(*) filter (where bought_qty > 0) as ideas_filled,
        count(*) filter (where outcome = 'win') as wins,
        count(*) filter (where outcome = 'loss') as losses,
        sum(realised_gp) as realised_gp,
        sum(promised_gp) as promised_gp
    from scored
    where not not_flippable
      and horizon <= {t}
      and snapshot_at >= {t} - interval {days} day
    group by item_id
)
select
    {t} as graded_at,
    '{GRADE_VERSION}' as grade_version,
    item_id,
    ideas_scored,
    ideas_filled,
    wins,
    losses,
    cast(realised_gp as bigint) as realised_gp,
    cast(promised_gp as bigint) as promised_gp,
    round(realised_gp / nullif(promised_gp, 0), 3) as capture,
    case
        when ideas_filled < {GRADE_MIN_FILLED} then null
        when realised_gp <= 0 then 'C'
        when realised_gp >= {GRADE_A_CAPTURE} * promised_gp then 'A'
        else 'B'
    end as execution_grade
from rec
order by item_id
"""


def connect_cache(cache: Path) -> duckdb.DuckDBPyConnection:
    """A connection over a local copy of the four inputs (data/cache, git-ignored)."""
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.sql(
        f"create view ideas as select * from read_parquet('{cache}/gold__market_snapshot.parquet')"
    )
    con.sql(
        "create view prices as select bucket_start, item_id, avg_high_price, high_volume, "
        f"avg_low_price, low_volume from read_parquet('{cache}/silver__prices_5m.parquet')"
    )
    con.sql(
        "create view publishes as select interval_end as snapshot_at, min(finished_at) as "
        f"published_at from read_parquet('{cache}/ops__task_runs.parquet') "
        "where task = 'publish' and status = 'success' group by 1"
    )
    register_not_flippable(con)
    return con


def connect_tables(
    ideas: pa.Table, prices: pa.Table, publishes: pa.Table
) -> duckdb.DuckDBPyConnection:
    """A connection over in-memory inputs (tests, and the hourly task once it reads the lake)."""
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    for name, table in (("ideas", ideas), ("prices", prices), ("publishes", publishes)):
        con.register(name, table)
    register_not_flippable(con)
    return con


def register_not_flippable(con: duckdb.DuckDBPyConnection, path: Path = SEED) -> None:
    ids = pa.table({"item_id": pa.array(not_flippable_ids(path), pa.int32())})
    con.register("not_flippable", ids)


def data_end(con: duckdb.DuckDBPyConnection) -> datetime:
    """End of the newest ingested bucket."""
    return con.sql("select max(bucket_start) + interval 5 minute from prices").fetchone()[0]


def score(con: duckdb.DuckDBPyConnection, policy: Policy = CASUAL_V1, end: datetime | None = None):
    return con.sql(score_sql(policy, end or data_end(con)))


# --- Manual-trade check (kickoff decision 12): which live ideas to try in game ----------------

PICKS_VERSION = "picks-v2"
PICK_MIN_FILLED = 100  # a deep record, well past the grade's floor of 30
PICK_MIN_WIN_SHARE = 0.9  # of filled ideas
# picks-v2 (12 Dec 2026): the stack must be under 5% of the item's instant-buy volume in the 24
# hours before the hour. A bigger stack waits for buyers until most of it is forced out at the
# horizon. Tuned on 2 to 25 Nov, checked once on 27 Nov to 11 Dec (docs/evidence/picks_tuning.md);
# not confirmed on 12 to 17 Dec, but kept: docs/evidence/out_of_sample_1217.md.
PICK_MAX_EXIT_LOAD_BP = 500
EXIT_LOAD_WINDOW = timedelta(hours=24)


def picks_sql(
    members_slots: int = 4, f2p_slots: int = 2, max_exit_load_bp: int | None = PICK_MAX_EXIT_LOAD_BP
) -> str:
    """Ideas of the hour in relation `hour_ideas` to try in game, using grades in relation
    `grades` (the output of `grade_sql`) and each item's instant-buy volume over the 24 hours
    before the hour in relation `hour_volume`. Probes are one-coin ideas (a sell price one coin
    above the buy price, possible only where the sale pays no tax): they test the fill assumption
    where it is weakest, against very large queues. The others need at least two coins.
    `max_exit_load_bp=None` gives picks-v1, which had no exit-load condition."""
    exit_load = (
        ""
        if max_exit_load_bp is None  # whole numbers: stack / volume < bp / 10000
        else f"and h.feasible_quantity * 10000 < {max_exit_load_bp} * v.instant_buy_volume_24h"
    )
    return f"""
with cand as (
    select
        h.*,
        g.execution_grade, g.ideas_filled, g.wins, g.losses, g.capture,
        cast(round(h.net_gp * g.capture) as bigint) as expected_gp,
        h.buy_price * h.feasible_quantity as total_cost,
        h.sell_price - h.buy_price = 1 as probe,
        coalesce(v.instant_buy_volume_24h, 0) as instant_buy_volume_24h
    from hour_ideas h
    join grades g using (item_id)
    left join hour_volume v using (item_id)
    left join not_flippable n using (item_id)
    where h.is_idea and n.item_id is null
      and h.data_grade = 'A' and g.execution_grade = 'A'
      and g.ideas_filled >= {PICK_MIN_FILLED}
      and g.wins >= {PICK_MIN_WIN_SHARE} * g.ideas_filled
      {exit_load}
),
ranked as (
    select *, row_number() over (partition by probe, members order by expected_gp desc, item_id)
        as slot
    from cand
)
select * from ranked
where (probe and slot = 1)
   or (not probe and members and slot <= {members_slots})
   or (not probe and not members and slot <= {f2p_slots})
order by probe, members desc, expected_gp desc
"""


# --- Local runs: a read-only copy of the inputs in a git-ignored folder ----------------------

PULL = {  # table -> filter; the cache file is the table name with "/" as "__"
    "gold/market_snapshot": [("is_idea", "=", True)],
    "silver/prices_5m": None,
    "ops/task_runs": None,
}


def pull(cache: Path, root: str, storage_options: dict[str, str] | None) -> dict[str, int]:
    """Copy the inputs from the lake (read only). About 170 data files and their logs."""
    import pyarrow.parquet as pq
    from deltalake import DeltaTable

    cache.mkdir(parents=True, exist_ok=True)
    rows = {}
    for name, filters in PULL.items():
        dt = DeltaTable(f"{root}/{name}", storage_options=storage_options)
        table = dt.to_pyarrow_table(filters=filters)
        pq.write_table(table, cache / f"{name.replace('/', '__')}.parquet")
        rows[name] = table.num_rows
    return rows


def newest_hour(con: duckdb.DuckDBPyConnection) -> datetime:
    return con.sql("select max(snapshot_at) from ideas").fetchone()[0]


def picks(
    con: duckdb.DuckDBPyConnection,
    hour: datetime | None = None,
    max_exit_load_bp: int | None = PICK_MAX_EXIT_LOAD_BP,
) -> list[dict]:
    """The manual-trade sheet for one hour of `ideas` (the newest by default), each item graded
    at that hour from `scored`, as the page grades it (`grades_for`), and its exit load read from
    the `prices` before the hour: the same inputs always give the same sheet, whenever it is run."""
    hour = hour or newest_hour(con)
    con.sql("create or replace temp table grades as " + grade_sql(hour))
    con.sql(
        "create or replace temp view hour_ideas as select * from ideas "
        f"where snapshot_at = timestamptz '{hour.isoformat()}'"
    )
    con.sql(
        "create or replace temp table hour_volume as select item_id, "
        "cast(sum(high_volume) filter (where avg_high_price is not null) as bigint) "
        "as instant_buy_volume_24h "
        f"from prices where bucket_start >= timestamptz '{(hour - EXIT_LOAD_WINDOW).isoformat()}' "
        f"and bucket_start < timestamptz '{hour.isoformat()}' group by item_id"
    )
    return con.sql(picks_sql(max_exit_load_bp=max_exit_load_bp)).to_arrow_table().to_pylist()


# --- The hourly task and the grade the page publishes ------------------------------------------

RECORD = "gold/paper_record"
# An idea's horizon closes at most 24 h 45 min after its hour (t0 is at most 45 minutes in), so
# the newest idea hour a run can score is 25 hours before the run's hour end.
SCORE_DELAY = timedelta(hours=25)
# Hours missed by earlier runs (a failed run, buckets filled late) are picked up within this,
# as the 5-minute gap-fill does (ADR-0018); an older hour is a backfill.
SCORE_LOOKBACK = timedelta(days=7)
MAX_HOURS_PER_RUN = 24  # an hourly run's catch-up; a backfill interval has no cap


def _hours(table: pa.Table | None) -> set[datetime]:
    return set() if table is None else set(table.column("snapshot_at").to_pylist())


def _dates(first: datetime, last: datetime) -> list:
    days = (last.date() - first.date()).days
    return [first.date() + timedelta(days=d) for d in range(days + 1)]


FIVE_MINUTES = timedelta(minutes=5)


def entry_start(hour: datetime, published_at: datetime | None) -> datetime:
    """t0 in Python, by the same rule as `score_sql`: the first 5-minute bucket at or after the
    hour went live, or at or after its AT4 deadline if it never did."""
    at = published_at or hour + UNPUBLISHED_START
    step = int(FIVE_MINUTES.total_seconds())
    seconds = at.timestamp()
    whole = -(-int(seconds * 1_000_000) // (step * 1_000_000)) * step
    return datetime.fromtimestamp(whole, tz=UTC)


def built_idea_hours(run_rows: list[dict], oldest: datetime, newest: datetime) -> set[datetime]:
    """Hour ends in [oldest, newest] whose snapshot build succeeded with at least one idea, from
    the run log. An hour whose build row was lost (a run killed before it wrote its log) is
    found only by a backfill, which reads the mart itself."""
    import json

    hours = set()
    for r in run_rows:
        if r["task"] != "build_snapshot" or r["status"] != "success":
            continue
        end = r["interval_end"]
        if oldest <= end <= newest and (json.loads(r["detail"] or "{}").get("ideas") or 0) > 0:
            hours.add(end)
    return hours


def score_paper(ctx, start: datetime, end: datetime) -> dict:
    """Score every idea hour whose horizon has closed by `end` and that has no record under this
    scorer version yet, from `end - 25 h` back to `start - 25 h` or the lookback, whichever is
    earlier. An hour is scored once and never rewritten (docs/methodology/paper_record.md). One
    whose window is not all recorded yet, or whose horizon is still open (an hour that went
    live late), waits; an hourly run scores at most 24 ready hours, oldest first."""
    from ge_intel.build import SNAPSHOT
    from ge_intel.ingest import BUCKETS, PRICES
    from ge_intel.ops import first_publish_times, runs

    newest = end - SCORE_DELAY
    oldest = min(start - SCORE_DELAY, newest - SCORE_LOOKBACK)
    window = [
        ("snapshot_date", "in", _dates(oldest, newest)),
        ("snapshot_at", ">=", oldest),
        ("snapshot_at", "<=", newest),
    ]
    hourly = end - start <= timedelta(hours=1)  # a longer interval is a backfill
    run_rows = runs(ctx.lake, ctx.cache)
    if hourly:
        # The run log is read once a run already; the mart is compacted only weekly, so a
        # week of its hourly files would cost about 340 reads a run to list the same hours.
        idea_hours = built_idea_hours(run_rows, oldest, newest)
    else:
        idea_hours = _hours(
            ctx.lake.read(
                SNAPSHOT,
                columns=["snapshot_at"],
                filters=[*window, ("is_idea", "=", True), ("policy_id", "=", CASUAL_V1.id)],
            )
        )
    done = _hours(
        ctx.lake.read(
            RECORD,
            columns=["snapshot_at"],
            filters=[*window, ("scorer_version", "=", SCORER_VERSION)],
        )
    )
    todo = sorted(idea_hours - done)
    if not todo:
        return {"hours_scored": 0, "ideas_scored": 0, "waiting": [], "deferred": 0}

    published = first_publish_times([r for r in run_rows if r["task"] == "publish"])
    horizon = timedelta(hours=CASUAL_V1.exit_horizon_hours)
    starts = {h: entry_start(h, published.get(h)) for h in todo}
    manifest = ctx.lake.read(
        BUCKETS,
        columns=["bucket_start", "status"],
        filters=[
            ("bucket_start", ">=", min(starts.values())),
            ("bucket_start", "<", max(starts.values()) + horizon),
        ],
    )
    status = {}
    if manifest is not None:
        status = dict(
            zip(
                manifest.column("bucket_start").to_pylist(),
                manifest.column("status").to_pylist(),
                strict=True,
            )
        )
    steps = int(horizon / FIVE_MINUTES)
    ready, waiting, outages = [], [], {}
    for hour in todo:  # readiness first, so hours stuck on a missing bucket never starve the rest
        window_buckets = [starts[hour] + k * FIVE_MINUTES for k in range(steps)]
        if starts[hour] + horizon <= end and all(b in status for b in window_buckets):
            ready.append(hour)
            outages[hour] = sum(status[b] == "outage" for b in window_buckets)
        else:
            waiting.append(hour)
    deferred = 0
    if hourly and len(ready) > MAX_HOURS_PER_RUN:
        deferred = len(ready) - MAX_HOURS_PER_RUN
        ready = ready[:MAX_HOURS_PER_RUN]
    if not ready:
        return {
            "hours_scored": 0,
            "ideas_scored": 0,
            "waiting": [iso(h) for h in waiting],
            "deferred": 0,
        }

    first, last = min(starts[h] for h in ready), max(starts[h] for h in ready) + horizon
    ideas = ctx.lake.read(
        SNAPSHOT,
        filters=[
            ("snapshot_date", "in", sorted({h.date() for h in ready})),
            ("snapshot_at", "in", ready),
            ("is_idea", "=", True),
            ("policy_id", "=", CASUAL_V1.id),
        ],
    )
    prices = ctx.lake.read(
        PRICES,
        columns=[
            "bucket_start",
            "item_id",
            "avg_high_price",
            "high_volume",
            "avg_low_price",
            "low_volume",
        ],
        filters=[
            ("bucket_date", "in", _dates(first, last)),
            ("bucket_start", ">=", first),
            ("bucket_start", "<", last),
        ],
    )
    live = [h for h in ready if h in published]
    pub = pa.table(
        {
            "snapshot_at": pa.array(live, pa.timestamp("us", "UTC")),
            "published_at": pa.array([published[h] for h in live], pa.timestamp("us", "UTC")),
        }
    )
    record = score(connect_tables(ideas, prices, pub), end=end).to_arrow_table()
    # Outage buckets (docs/methodology/outage_rule.md) hold thin coverage, which the rules read
    # as no trade: each row says how many its window held.
    record = record.append_column(
        "outage_buckets",
        pa.array([outages[h] for h in record.column("snapshot_at").to_pylist()], pa.int32()),
    )
    days = ", ".join(f"'{d.isoformat()}'" for d in sorted({h.date() for h in ready}))
    hours = ", ".join(f"'{sql_ts(h)}'" for h in ready)
    ctx.lake.write(
        RECORD,
        record,
        predicate=(
            f"snapshot_date IN ({days}) AND snapshot_at IN ({hours}) "
            f"AND scorer_version = '{SCORER_VERSION}'"
        ),
        partition_by=["snapshot_date"],
        metadata=ctx.metadata("score_paper", start, end),
        schema_mode="merge",  # the record may gain columns, as the mart does
    )
    return {
        "hours_scored": len(ready),
        "ideas_scored": record.num_rows,
        "first_hour": iso(ready[0]),
        "last_hour": iso(ready[-1]),
        "waiting": [iso(h) for h in waiting],
        "deferred": deferred,
    }


def grades_for(lake, as_of: datetime) -> dict[int, dict] | None:
    """Each item's Execution grade at `as_of`, from the record already in the lake; None while
    the record does not exist yet, so the page says the grade is unavailable."""
    record = lake.read(
        RECORD,
        columns=[
            "item_id",
            "snapshot_at",
            "horizon",
            "bought_qty",
            "realised_gp",
            "promised_gp",
            "outcome",
            "not_flippable",
        ],
        filters=[
            ("snapshot_date", ">=", (as_of - timedelta(days=GRADE_DAYS + 1)).date()),
            ("scorer_version", "=", SCORER_VERSION),
        ],
    )
    return grades_from(record, as_of)


# --- The methodology page's data (AT7): the published record, by week and idea by idea -------

PAGE_COLUMNS = [
    "snapshot_at",
    "snapshot_date",
    "item_id",
    "name",
    "idea_rank",
    "published",
    "not_flippable",
    "entry_start",
    "horizon",
    "buy_price",
    "sell_price",
    "feasible_quantity",
    "promised_gp",
    "bought_qty",
    "buy_completed_at",
    "sold_qty",
    "forced_qty",
    "forced_price",
    "forced_price_source",
    "realised_gp",
    "outcome",
    "tax_exempt",
]


def read_published(lake):
    """The published ideas' rows of the whole record, for the methodology page. Reads every
    file of the table each hour, about 1% of the Class B free tier at 47 days of record and
    growing with it; a weekly summary table replaces this read before 2% (ADR-0022)."""
    return lake.read(
        RECORD,
        columns=PAGE_COLUMNS,
        filters=[("published", "=", True), ("scorer_version", "=", SCORER_VERSION)],
    )


def grades_from(record: pa.Table | None, as_of: datetime) -> dict[int, dict] | None:
    if record is None:
        return None
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.register("scored", record)
    rows = con.sql(grade_sql(as_of)).to_arrow_table().to_pylist()
    return {r["item_id"]: r for r in rows}


# --- The chance of profit (ADR-0009's Prediction dimension) ------------------------------------

PREDICTION_VERSION = "prediction-baseline-v1"  # docs/registrations/prediction-baseline-v1.md
PREDICTION_PARAMS = Path(__file__).parent / "seeds" / "prediction_baseline_v1.json"


def prediction_params(path: Path = PREDICTION_PARAMS) -> dict:
    """The frozen weight, map and bands (`scripts/build_prediction_params.py`)."""
    return json.loads(path.read_text())


def chance_map(params: dict, p0: float) -> float:
    """p from p0 by the map's step rule: the block with the largest `lo` at or below p0, the
    first block below them all, clipped."""
    blocks = params["map"]["blocks"]
    i = max(bisect_right([b["lo"] for b in blocks], p0) - 1, 0)
    low, high = params["clip"]
    return min(max(blocks[i]["p"], low), high)


def band_of(p: float) -> str:
    """One of ten equal bands of p, "0.0-0.1" to "0.9-1.0"; a band includes its lower edge."""
    b = min(math.floor(p * 10), 9)
    return f"{b / 10:.1f}-{(b + 1) / 10:.1f}"


def predictions_from(
    grades: dict[int, dict] | None, rows: list[dict], params: dict
) -> dict[int, dict] | None:
    """Each idea's chance of profit at the hour its `grades` were read for (`grades_from`), as
    docs/methodology/prediction.md defines it. `rows` are the hour's snapshot rows: every idea of
    the hour, not only the published ones, sets its group's rate. From the grade: n is
    `ideas_scored` and k is `wins` (an idea wins exactly when its realised GP is above 0). An item
    with no grade row has n = k = 0 and is unrated. None without grades."""
    if grades is None:
        return None
    a = params["alpha"]
    skip = set(not_flippable_ids())
    out: dict[int, dict] = {}
    pooled: dict[str, list[int]] = {}  # group -> [k, n] over the hour's ideas
    for r in rows:
        if not r["is_idea"] or r["item_id"] in skip:
            continue
        g = grades.get(r["item_id"]) or {}
        n, k = g.get("ideas_scored") or 0, g.get("wins") or 0
        grade = g.get("execution_grade") or "unrated"
        coin = "one-coin" if r["sell_price"] - r["buy_price"] == 1 else "wider"
        group = f"{grade}|{coin}|{'members' if r['members'] else 'f2p'}"
        out[r["item_id"]] = {"n": n, "k": k, "grade": grade, "group": group}
        totals = pooled.setdefault(group, [0, 0])
        totals[0] += k
        totals[1] += n
    all_n = sum(g["ideas_scored"] for g in grades.values())
    m_all = sum(g["wins"] for g in grades.values()) / all_n if all_n else None
    bands = {b["band"]: b for b in params["bands"]}
    for x in out.values():
        k_g, n_g = pooled[x["group"]]
        m = k_g / n_g if n_g else m_all
        x["m_g"] = m
        x["p0"] = None if m is None else (x["k"] + a * m) / (x["n"] + a)
        x["p"] = x["band"] = None
        if x["p0"] is not None:
            x["p"] = chance_map(params, x["p0"])
            x["band"] = band_of(x["p"])
            x.update(
                band_n=bands[x["band"]]["n"],
                band_hit_rate=bands[x["band"]]["observed"],
                band_p10_kept=bands[x["band"]]["p10_realised_over_promised"],
            )
    return out


def _iso(value) -> str | None:
    return None if value is None else iso(value)


def record_documents(
    record: pa.Table | None, as_of: datetime, *, available: bool = True
) -> tuple[dict, dict[str, dict]]:
    """`paper.json` (totals and weeks of the published record) and one document for every UTC
    day with scored published ideas, keyed by date, so any published idea can be traced (AT7).
    A closed day's document never changes, so a deploy uploads only the newest day's file."""
    summary = {
        "available": available,
        "scorer_version": SCORER_VERSION,
        "policy": CASUAL_V1.id,
        "graded_at": iso(as_of),
        "first_hour": None,
        "last_hour": None,
        "totals": None,
        "weeks": [],
        "days": [],
    }
    if record is None or record.num_rows == 0:
        return summary, {}
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.register("rec", record)
    con.sql(
        "create temp view pub as select * from rec "
        f"where published and not not_flippable and horizon <= timestamptz '{as_of.isoformat()}'"
    )
    figures = """
        count(*) as ideas,
        count(*) filter (where bought_qty > 0) as filled,
        count(*) filter (where outcome = 'win') as wins,
        count(*) filter (where outcome = 'loss') as losses,
        count(*) filter (where outcome = 'flat') as flat,
        count(*) filter (where outcome = 'no_fill') as no_fill,
        cast(sum(realised_gp) as bigint) as realised_gp,
        cast(sum(promised_gp) as bigint) as promised_gp,
        cast(median(realised_gp) filter (where bought_qty > 0) as bigint) as median_filled_gp,
        round(100 * sum(realised_gp) / nullif(sum(promised_gp), 0), 1) as share_kept_percent
    """
    totals = con.sql(f"select min(snapshot_at), max(snapshot_at), {figures} from pub").fetchone()
    if not totals[2]:
        return summary, {}
    keys = [
        "ideas",
        "filled",
        "wins",
        "losses",
        "flat",
        "no_fill",
        "realised_gp",
        "promised_gp",
        "median_filled_gp",
        "share_kept_percent",
    ]
    summary["first_hour"], summary["last_hour"] = _iso(totals[0]), _iso(totals[1])
    summary["totals"] = dict(zip(keys, totals[2:], strict=True))
    weeks = con.sql(
        f"select date_trunc('week', snapshot_at) as week_start, {figures} "
        "from pub group by 1 order by 1"
    ).fetchall()
    summary["weeks"] = [
        {"week_start": iso(w[0]), **dict(zip(keys, w[1:], strict=True))} for w in weeks
    ]
    try:
        summary["accuracy"] = accuracy_figures(con)
    except Exception as exc:  # optional: a fault here leaves the rest of the page as it is
        print(json.dumps({"event": "paper_accuracy_unavailable", "error": repr(exc)}), flush=True)
    rows = (
        con.sql(
            """select snapshot_at, idea_rank as rank, item_id, name, buy_price, sell_price,
            tax_exempt, feasible_quantity, promised_gp, entry_start, bought_qty, buy_completed_at,
            sold_qty, forced_qty, forced_price, forced_price_source, realised_gp, outcome
        from pub order by snapshot_at, idea_rank"""
        )
        .to_arrow_table()
        .to_pylist()
    )
    days: dict[str, dict] = {}
    for r in rows:
        key = r["snapshot_at"].date().isoformat()
        for k in ("snapshot_at", "entry_start", "buy_completed_at"):
            r[k] = _iso(r[k])
        days.setdefault(key, {"date": key, "scorer_version": SCORER_VERSION, "ideas": []})
        days[key]["ideas"].append(r)
    summary["days"] = sorted(days)
    return summary, days


ACCURACY_SQL = """
    count(*) as ideas,
    count(*) filter (where bought_qty > 0) as filled,
    round(100 * count(*) filter (where bought_qty > 0) / count(*), 1) as fill_rate_percent,
    round(100 * count(*) filter (where realised_gp > 0) / count(*), 1) as profit_rate_percent,
    round(100 * count(*) filter (where outcome = 'win')
        / nullif(count(*) filter (where bought_qty > 0), 0), 1) as win_rate_of_filled_percent,
    count(*) filter (where idea_rank <= 10) as top10_ideas,
    round(100 * count(*) filter (where idea_rank <= 10 and realised_gp > 0)
        / nullif(count(*) filter (where idea_rank <= 10), 0), 1) as top10_profit_rate_percent,
    cast(round(avg(abs(coalesce(realised_gp, 0) - promised_gp))) as bigint) as promise_mae_gp,
    round(median(100 * coalesce(realised_gp, 0) / promised_gp) filter (where promised_gp > 0), 1)
        as median_kept_percent
"""


def accuracy_figures(con: duckdb.DuckDBPyConnection) -> dict | None:
    """How often the published ideas paid off and how far each missed its promise
    (`accuracy-v1`, docs/methodology/paper_record.md), over the view `pub` that
    `record_documents` registers: in all, and per UTC week from Monday. None when it is empty."""
    overall = con.sql(f"select {ACCURACY_SQL} from pub")
    keys = overall.columns
    values = overall.fetchone()
    if not values[0]:
        return None
    weeks = con.sql(
        f"select date_trunc('week', snapshot_at) as week_start, {ACCURACY_SQL} "
        "from pub group by 1 order by 1"
    ).fetchall()
    return {
        "definitions_version": ACCURACY_VERSION,
        "overall": dict(zip(keys, values, strict=True)),
        "weeks": [{"week_start": iso(w[0]), **dict(zip(keys, w[1:], strict=True))} for w in weeks],
    }
