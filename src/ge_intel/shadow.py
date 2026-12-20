"""casual-v2's shadow week (ADR-0010, docs/registrations/casual-v2-shadow.md): every published
hour scored by the frozen casual-v2 model and logged to `gold/shadow_scores`. Nothing is shown.

The model is the artefact in `models/casual-v2.json`, fitted by `docs/research/probes/
prediction_gate.py --export-model`. The features are the gate's, computed for one hour the way
the probe computes them for every hour, so the two can be checked against each other:
- the item's record at the hour, exactly the Execution grade's window (`paper.grade_sql`), and
  its group (Execution grade x the idea's one-coin margin x members, each record idea in the
  group of its own margin, an item's side from its latest idea at or before the hour);
- prices from `silver/prices_5m`, the 7 days before the hour, for the hour's items only.

The task runs after `publish` and `score_paper` (the record at the hour includes the idea hour
25 hours back, which that run's `score_paper` writes) and is fail soft: any fault is logged as
`shadow_unavailable` and the task still succeeds, so the hour, the on-time record and alerting
are as they would be without it. Against R2 it runs in a child process stopped at its own time
limit, so a slow store cannot hold the run past its step's timeout. `GE_SHADOW_CASUAL_V2=off`
switches it off (docs/runbook.md).
"""

from __future__ import annotations

import bisect
import dataclasses
import hashlib
import json
import math
import multiprocessing
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc

from ge_intel import paper
from ge_intel.build import SNAPSHOT
from ge_intel.ingest import PRICES, Context
from ge_intel.lake import Lake
from ge_intel.policies import CASUAL_V1
from ge_intel.timegrid import iso

TABLE = "gold/shadow_scores"
MODEL = Path(__file__).parent / "models" / "casual-v2.json"
SWITCH = "GE_SHADOW_CASUAL_V2"  # "off" stops the task: the kill switch and the rollback
PRICE_WINDOW = timedelta(days=7)
# Ideas not scored yet still give an item's side at the hour: an idea hour enters the record
# about 25 hours later, an hour that went live late a little after that.
RECENT_IDEAS = timedelta(hours=26)
# Each R2 request gives up within about a minute (the client's defaults retry for 3 minutes).
R2_LIMITS = {"timeout": "30s", "connect_timeout": "5s", "max_retries": "2", "retry_timeout": "30s"}
# The whole task's time against R2, enforced by stopping its process (`run_limited`): 3 minutes,
# and never more than 2 past the run's budget (tasks.RUN_BUDGET). The step's 12-minute timeout
# leaves about 4 minutes after the budget, and a step it kills records nothing, the hour's
# publish included. A store that answers slowly then costs the shadow its hour, never the run.
LIMIT = timedelta(minutes=3)
PAST_BUDGET = timedelta(minutes=2)
TS = pa.timestamp("us", tz="UTC")
SCHEMA = pa.schema(
    [
        ("snapshot_at", TS),
        ("snapshot_date", pa.date32()),
        ("item_id", pa.int32()),
        ("idea_rank", pa.int64()),
        ("p_model", pa.float64()),
        ("p_baseline", pa.float64()),
        ("loss_size", pa.float64()),
        ("score", pa.float64()),
        ("candidate_rank", pa.int32()),
        ("model_version", pa.string()),
        ("artefact_sha256", pa.string()),
        ("logged_at", TS),
    ]
)


def load_model(path: Path = MODEL) -> dict:
    """The frozen artefact, with the SHA-256 of its bytes."""
    raw = path.read_bytes()
    return {**json.loads(raw), "sha256": hashlib.sha256(raw).hexdigest()}


# --- the hour's inputs, as the probe's tables at one hour (DuckDB) ----------------------------

RECORD_SQL = """
create or replace temp table st as
select item_id, sell_price - buy_price = 1 as one_coin, count(*) as n,
    count(*) filter (where realised_gp > 0) as k,
    count(*) filter (where bought_qty > 0) as f,
    count(*) filter (where outcome = 'loss') as l,
    sum(realised_gp::double) as r, sum(promised_gp::double) as p,
    sum(case when outcome = 'loss' then -realised_gp else 0 end::double) as la
from record
where not not_flippable and horizon <= {h} and snapshot_at >= {h} - interval {days} day
group by all;

create or replace temp table item as
select item_id, sum(n) n, sum(k) k, sum(f) f, sum(r) r, sum(p) p, sum(l) l, sum(la) la,
    case when sum(f) < {min_filled} then 'U' when sum(r) <= 0 then 'C'
         when sum(r) >= {a_capture} * sum(p) then 'A' else 'B' end as grade
from st group by item_id;

create or replace temp table mem as
with m as (
    select item_id, snapshot_at, bool_or(members) as members
    from (select item_id, snapshot_at, members from record
          union all select item_id, snapshot_at, members from ideas)
    where snapshot_at <= {h} group by all)
select item_id, arg_max(members, snapshot_at) as members from m group by item_id;

create or replace temp table grp as
select i.grade, s.one_coin, m.members, sum(s.n) n, sum(s.k) k, sum(s.l) l, sum(s.la) la
from st s join item i using (item_id) join mem m using (item_id) group by all;

create or replace temp table pooled as
select sum(n) n, sum(k) k, sum(l) l, sum(la) la from st;
"""

PRICES_SQL = """
create or replace temp table hp as
select item_id, date_trunc('hour', bucket_start) hr,
    sum(avg_low_price * low_volume) filter (where avg_low_price is not null) lpv,
    sum(low_volume) filter (where avg_low_price is not null) lv,
    sum(high_volume) filter (where avg_high_price is not null) hv
from prices
where bucket_start >= {h} - interval 168 hour and bucket_start < {h}
group by all;

create or replace temp table pf as
with v as (select *, lpv / nullif(lv, 0) vw from hp),
q as (select *, lag(hr) over w prev_hr, lag(vw) over w prev_vw from v
      window w as (partition by item_id order by hr)),
hr as (select item_id, hr, lpv, lv, hv,
           case when prev_hr = hr - interval 1 hour and vw > 0 and prev_vw > 0
                then ln(vw / prev_vw) end ret
       from q)
select item_id,
    sum(lpv) filter (where hr >= {h} - interval 24 hour)
      / nullif(sum(lv) filter (where hr >= {h} - interval 24 hour), 0) vw24,
    sum(lpv) / nullif(sum(lv), 0) vw7,
    sum(hv) filter (where hr >= {h} - interval 24 hour) hv24,
    stddev_samp(ret) filter (where hr >= {h} - interval 167 hour) vol,
    count(ret) filter (where hr >= {h} - interval 167 hour) nret
from hr group by item_id;
"""

POOL_SQL = """
select s.snapshot_at, s.item_id, s.idea_rank, s.members, s.data_grade, s.buy_price,
    s.sell_price, s.feasible_quantity, s.net_gp as promised_gp,
    coalesce(i.n, 0) n, coalesce(i.k, 0) k, coalesce(i.f, 0) n_filled, i.r, i.p,
    coalesce(i.l, 0) l, i.la,
    coalesce(g.n, 0) gn, g.k gk, coalesce(g.l, 0) gl, g.la gla,
    coalesce(a.n, 0) an, a.k ak, coalesce(a.l, 0) al, a.la ala,
    pf.vw24, pf.vw7, pf.hv24, pf.vol, coalesce(pf.nret, 0) nret
from ideas s
left join item i using (item_id)
left join grp g on g.grade = coalesce(i.grade, 'U')
    and g.one_coin = (s.sell_price - s.buy_price = 1) and g.members = s.members
cross join pooled a
left join pf using (item_id)
left join not_flippable n using (item_id)
where s.snapshot_at = {h} and s.is_idea and s.idea_rank <= {published_rank}
    and n.item_id is null
order by s.item_id
"""


def hour_rows(hour: datetime, ideas: pa.Table, record: pa.Table, prices: pa.Table) -> list[dict]:
    """The hour's published ideas (rank 1 to 100, not on the not-flippable list), each with
    its record, group and price inputs. `ideas`: mart idea rows of the hour and the hours
    before it not yet in the record; `record`: `gold/paper_record` rows of the 14 days before
    the hour and more; `prices`: 5-minute rows of the 7 days before the hour, the hour's items
    at least."""
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    for name, table in (("ideas", ideas), ("record", record), ("prices", prices)):
        con.register(name, table)
    paper.register_not_flippable(con)
    h = f"timestamptz '{hour.isoformat()}'"
    con.execute(
        RECORD_SQL.format(
            h=h,
            days=paper.GRADE_DAYS,
            min_filled=paper.GRADE_MIN_FILLED,
            a_capture=paper.GRADE_A_CAPTURE,
        )
    )
    con.execute(PRICES_SQL.format(h=h))
    rel = con.sql(POOL_SQL.format(h=h, published_rank=paper.PUBLISHED_RANK))
    rows = [dict(zip(rel.columns, t, strict=True)) for t in rel.fetchall()]
    con.close()
    return rows


# --- the model, as the probe applies it ------------------------------------------------------


def p0_of(r: dict, a: float) -> float | None:
    """prediction-baseline-v1 before calibration: the item's record rate shrunk towards its
    group's (or, with no group record, the pooled rate)."""
    mg = r["gk"] / r["gn"] if r["gn"] else (r["ak"] / r["an"] if r["an"] else None)
    if mg is None:
        return None
    return (r["k"] + a * mg) / (r["n"] + a)


def loss_size(r: dict) -> float:
    """L: the item's mean loss, else its group's, else the pooled mean of the window, else 0."""
    for n, s in (("l", "la"), ("gl", "gla"), ("al", "ala")):
        if r[n]:
            return r[s] / r[n]
    return 0.0


def raw_features(r: dict, a: float) -> dict:
    margin = r["sell_price"] - r["buy_price"]
    cap = 0.0
    if r["n"] and r["p"]:
        cap = max(-3.0, min(3.0, round(r["r"] / r["p"], 3)))
    hour = r["snapshot_at"].hour
    return {
        "p0": p0_of(r, a),
        "log_n_filled": math.log1p(r["n_filled"]),
        "capture": cap,
        "log_margin": math.log1p(margin),
        "margin_share": margin / r["buy_price"],
        "log10_buy": math.log10(r["buy_price"]),
        "exit_load": r["feasible_quantity"] / r["hv24"] if r["hv24"] else None,
        "run_up": r["vw24"] / r["vw7"] - 1 if r["vw24"] and r["vw7"] else None,
        "volatility": r["vol"] if r["nret"] >= 2 else None,
        "data_grade_a": 1.0 if r["data_grade"] == "A" else 0.0,
        "hour_sin": math.sin(2 * math.pi * hour / 24),
        "hour_cos": math.cos(2 * math.pi * hour / 24),
        "members": 1.0 if r["members"] else 0.0,
        "one_coin": 1.0 if margin == 1 else 0.0,
    }


def standardised(model: dict, x: dict) -> list[float]:
    """Missing values take the training median and set their flag; then z-scores (0 where
    the training sd was 0)."""
    v = dict(x)
    for f, flag in model["missing_flags"].items():
        v[flag] = 1.0 if v[f] is None else 0.0
        if v[f] is None:
            v[f] = model["imputation_medians"][f]
    mean, sd = model["standardisation"]["mean"], model["standardisation"]["sd"]
    return [(float(v[f]) - mean[f]) / sd[f] if sd[f] else 0.0 for f in model["features"]]


def predict(model: dict, z: list[float]) -> float:
    beta = model["coefficients"]["values"]
    eta = beta[0] + sum(b * v for b, v in zip(beta[1:], z, strict=True))
    return 1 / (1 + math.exp(-max(-35.0, min(35.0, eta))))


def calibrated(model: dict, p0: float) -> float:
    cal = model["baseline"]["calibration"]
    i = max(0, bisect.bisect_right(cal["p0_lower"], p0) - 1)
    lo, hi = cal["clip"]
    return min(hi, max(lo, cal["p"][i]))


def score_hour(model: dict, rows: list[dict]) -> list[dict]:
    """p_model, the calibrated baseline, L and the score for each of the hour's ideas, and the
    candidate's top 10 by score (ties by item_id)."""
    a = model["baseline"]["alpha"]
    out = []
    for r in rows:
        x = raw_features(r, a)
        if x["p0"] is None:
            raise ValueError(f"item {r['item_id']}: no record at {iso(r['snapshot_at'])}")
        p = predict(model, standardised(model, x))
        big_l = loss_size(r)
        out.append(
            {
                "snapshot_at": r["snapshot_at"],
                "item_id": r["item_id"],
                "idea_rank": r["idea_rank"],
                "p_model": p,
                "p_baseline": calibrated(model, x["p0"]),
                "loss_size": big_l,
                "score": p * r["promised_gp"] - (1 - p) * big_l,
                "candidate_rank": None,
            }
        )
    top = sorted(out, key=lambda o: (-o["score"], o["item_id"]))[: model["top"]]
    for rank, o in enumerate(top, start=1):
        o["candidate_rank"] = rank
    return out


# --- the hourly task ---------------------------------------------------------------------------


def _dates(first: datetime, last: datetime) -> list:
    return [first.date() + timedelta(days=d) for d in range((last.date() - first.date()).days + 1)]


def read_inputs(lake, hour: datetime) -> tuple[pa.Table, pa.Table, pa.Table]:
    """The mart's idea rows of the last 26 hours, the record's 14 days and the hour's items'
    prices for 7 days, each read once."""
    ideas = lake.read(
        SNAPSHOT,
        columns=[
            "snapshot_at",
            "item_id",
            "idea_rank",
            "members",
            "data_grade",
            "buy_price",
            "sell_price",
            "feasible_quantity",
            "net_gp",
            "is_idea",
        ],
        filters=[
            ("snapshot_date", "in", _dates(hour - RECENT_IDEAS, hour)),
            ("snapshot_at", ">", hour - RECENT_IDEAS),
            ("snapshot_at", "<=", hour),
            ("is_idea", "=", True),
            ("policy_id", "=", CASUAL_V1.id),
        ],
    )
    items = (
        []
        if ideas is None
        else sorted(set(ideas.filter(pc.equal(ideas["snapshot_at"], hour))["item_id"].to_pylist()))
    )
    if not items:
        raise RuntimeError(f"no idea rows for {iso(hour)}")
    start = hour - timedelta(days=paper.GRADE_DAYS)
    record = lake.read(
        paper.RECORD,
        columns=[
            "item_id",
            "snapshot_at",
            "horizon",
            "members",
            "buy_price",
            "sell_price",
            "bought_qty",
            "realised_gp",
            "promised_gp",
            "outcome",
            "not_flippable",
        ],
        filters=[
            ("snapshot_date", ">=", start.date()),
            ("snapshot_at", ">=", start),
            ("scorer_version", "=", paper.SCORER_VERSION),
        ],
    )
    if record is None:
        raise RuntimeError("no paper record yet")
    prices = lake.read(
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
            ("bucket_date", "in", _dates(hour - PRICE_WINDOW, hour)),
            ("bucket_start", ">=", hour - PRICE_WINDOW),
            ("bucket_start", "<", hour),
            ("item_id", "in", items),
        ],
    )
    if prices is None:
        raise RuntimeError("no 5-minute prices")
    return ideas, record, prices


def logged(lake, hour: datetime, sha: str) -> bool:
    table = lake.read(
        TABLE,
        columns=["item_id"],
        filters=[
            ("snapshot_date", "=", hour.date()),
            ("snapshot_at", "=", hour),
            ("artefact_sha256", "=", sha),
        ],
    )
    return table is not None and table.num_rows > 0


def bounded(lake: Lake) -> Lake:
    """The lake with each R2 request bounded (`R2_LIMITS`); a local lake as it is."""
    if not lake.storage_options:
        return lake
    return dataclasses.replace(lake, storage_options={**lake.storage_options, **R2_LIMITS})


def shadow_hour(lake: Lake, end: datetime, now: datetime, metadata: dict) -> dict:
    """Score the hour ending at `end` and append it to the shadow table, once."""
    model = load_model()
    if logged(lake, end, model["sha256"]):
        return {"hour": iso(end), "logged": 0, "reason": "already logged"}
    rows = score_hour(model, hour_rows(end, *read_inputs(lake, end)))
    for r in rows:
        r |= {
            "snapshot_date": r["snapshot_at"].date(),
            "model_version": model["model_version"],
            "artefact_sha256": model["sha256"],
            "logged_at": now,
        }
    lake.write(
        TABLE,
        pa.Table.from_pylist(rows, schema=SCHEMA),
        mode="append",
        partition_by=["snapshot_date"],
        metadata=metadata,
    )
    return {"hour": iso(end), "logged": len(rows), "model_version": model["model_version"]}


def time_limit(ctx: Context) -> float:
    """Seconds the task may take (`LIMIT`, `PAST_BUDGET`)."""
    now = datetime.now(UTC)
    until = now + LIMIT
    if ctx.deadline is not None:
        until = min(until, ctx.deadline + PAST_BUDGET)
    return max(0.0, (until - now).total_seconds())


def _answer(conn, fn, *args) -> None:
    try:
        out = (True, fn(*args))
    except BaseException as exc:
        out = (False, repr(exc))
    conn.send(out)


def run_limited(seconds: float, fn, *args):
    """`fn(*args)` in a new process, stopped after `seconds` (TimeoutError); a fault in it comes
    back as a RuntimeError with its repr. A thread could not be stopped, and one left inside
    delta-rs when the run exits can abort the interpreter, and the exit code with it. Spawned,
    never forked: the run's own process holds delta-rs's threads."""
    mp = multiprocessing.get_context("spawn")
    receive, send = mp.Pipe(duplex=False)
    child = mp.Process(target=_answer, args=(send, fn, *args), daemon=True)
    child.start()
    send.close()
    try:
        if not receive.poll(seconds):
            raise TimeoutError(f"no answer within {seconds:.0f} s; stopped")
        ok, value = receive.recv()  # EOFError if the process died without answering
    finally:
        child.kill()
        child.join()
        receive.close()
    if not ok:
        raise RuntimeError(value)
    return value


def _in_child(lake: Lake, *args) -> dict:
    return {**shadow_hour(lake, *args), "commits": lake.commits}


def shadow_casual_v2(ctx: Context, start: datetime, end: datetime) -> dict:
    """The hourly task: fail soft, so a fault here never fails the run (ADR-0010 shadow).
    Against R2 it runs in a child process stopped at `time_limit`; a local lake, which cannot
    stall, in this one."""
    if os.environ.get(SWITCH, "").strip().lower() == "off":
        return {"skipped": f"{SWITCH}=off"}
    try:
        lake = bounded(ctx.lake)
        args = (end, ctx.now(), ctx.metadata("shadow_casual_v2", start, end))
        if not lake.storage_options:
            return shadow_hour(lake, *args)
        child_lake = dataclasses.replace(lake, store=None, commits=[])
        out = run_limited(time_limit(ctx), _in_child, child_lake, *args)
        ctx.lake.commits.extend(out.pop("commits"))
        return out
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:  # a panic inside delta-rs is a BaseException (pyo3)
        print(json.dumps({"event": "shadow_unavailable", "error": repr(exc)}), flush=True)
        return {"unavailable": repr(exc)}
