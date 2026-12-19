"""The casual-v2 gate (docs/registrations/casual-v2.md): an L2 logistic model of the chance an
idea makes money, its top 10 each hour by a cautious expected GP against casual-v1's top 10,
and its Brier score against prediction-baseline-v1's calibrated estimate (built here from that
registration, as a cross-check of the baseline's own probe). Read only.

Development mode walks forward over the Monday-start UTC weeks of 9 November to 7 December 2026
(the week of 10 November is the one starting Monday 9 November), using only what was observable
before 12 December 00:00. Test mode makes one fit, on published ideas whose horizon closed at
or before test-start minus 24 hours, and scores idea hours in [test-start, test-end).

usage: PYTHONPATH=src .venv/bin/python docs/research/probes/prediction_gate.py --data DIR
       --out OUT.json [--alpha A] [--test-start ISO --test-end ISO]
       or: --data DIR --export-model MODEL.json --cutoff ISO [--alpha A]
DIR holds paper_scored, market_snapshot, prices_5m and task_runs (.parquet). Without --alpha
every registered weight (5, 10, 20, 50, 100) is run. Per-idea scores go beside OUT.json as
OUT_ideas.parquet (licensed data: keep it out of git).

--export-model fits once, as test mode does for a test start at the cut-off (published ideas
from 3 November whose horizon closed at or before the cut-off minus 24 hours; a = 10 unless
--alpha), and writes the frozen model for the shadow week (docs/registrations/
casual-v2-shadow.md): standardisation, medians, coefficients at full precision, and the
baseline's calibration map of the Monday week holding the cut-off. Nothing else is written.

Readings of the registrations (each is printed in the output too):
- The Old school bond (not-flippable list) is left out everywhere, as in every paper summary;
  casual-v1's top 10 is idea_rank 1 to 10 as registered, so nine picks in an hour where the bond
  held one of those ranks (filling from rank 11 is reported as the other reading).
- A group is the item's Execution grade at the hour x the idea's own one-coin margin x members;
  a record idea counts towards the group of its own margin, and an item's side (members or
  free-to-play) is the one on its latest idea at or before the hour.
- The isotonic map pools ideas with equal p0 before merging blocks.
- The penalty is 0.5 * lambda * |b|^2 on the summed log loss (C = 1 / lambda).
- Hourly returns are between consecutive clock hours that both traded; sd is the sample sd.
- The baseline's isotonic map is fitted per Monday week of the idea hour, in both modes, and
  read as a step function (the value of the block at or below p0).
"""

import argparse
import bisect
import dataclasses
import hashlib
import json
import math
import random
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from ge_intel import paper
from ge_intel.policies import CASUAL_V1

ALPHAS = (5, 10, 20, 50, 100)
DEV_END = datetime(2026, 12, 12, tzinfo=UTC)
DEV_WEEKS = [datetime(2026, 11, 9, tzinfo=UTC) + timedelta(weeks=i) for i in range(5)]
TRAIN_FROM = datetime(2026, 11, 3, tzinfo=UTC)  # the first hour with a 14-day record
EMBARGO = timedelta(hours=24)
CAL_DAYS, CAL_MIN_DAYS = 21, 7
LAMBDA, TOL, MAX_ITER = 1.0, 1e-8, 100
TOP, REPS, SEED = 10, 2000, 20261219
FILES = ("paper_scored", "market_snapshot", "prices_5m", "task_runs")
FEATURES = (
    "p0", "log_n_filled", "capture", "log_margin", "margin_share", "log10_buy", "exit_load",
    "run_up", "volatility", "data_grade_a", "hour_sin", "hour_cos", "members", "one_coin",
    "missing_run_up", "missing_volatility", "missing_exit_load",
)
MISSING = {"run_up": "missing_run_up", "volatility": "missing_volatility",
           "exit_load": "missing_exit_load"}


def ts(t):
    return f"timestamptz '{t.isoformat()}'"


def monday(t):
    d = t - timedelta(days=t.weekday())
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- inputs, records and features (DuckDB) -----------------------------------------------------

def connect(data, cutoff):
    """The four inputs; in development mode nothing at or after `cutoff` is read."""
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    hz = f"where horizon < {ts(cutoff)}" if cutoff else ""
    bz = f"where bucket_start < {ts(cutoff)}" if cutoff else ""
    con.sql(f"create table scored as select * from read_parquet('{data}/paper_scored.parquet') {hz}")
    con.sql("create view prices as select bucket_start, item_id, avg_high_price, high_volume, "
            f"avg_low_price, low_volume from read_parquet('{data}/prices_5m.parquet') {bz}")
    con.sql(f"create view ideas as select * from read_parquet('{data}/market_snapshot.parquet') "
            "where is_idea")
    con.sql("create view publishes as select interval_end as snapshot_at, min(finished_at) as "
            f"published_at from read_parquet('{data}/task_runs.parquet') "
            "where task = 'publish' and status = 'success' group by 1")
    paper.register_not_flippable(con)
    return con


def build_records(con, last_hour):
    """Each item's record at every hour, exactly the Execution grade's window: ideas with
    snapshot_at >= h - 14 days and horizon <= h. An idea enters at the first whole hour at or
    after its horizon and leaves 14 days and 1 hour after its idea hour, so a running sum of
    those steps is the window. Split by the record idea's own one-coin margin for the groups."""
    con.sql(f"""create table steps as
    with r as (
        select item_id, sell_price - buy_price = 1 as one_coin,
            case when horizon = date_trunc('hour', horizon) then horizon
                 else date_trunc('hour', horizon) + interval 1 hour end as h_in,
            snapshot_at + interval {paper.GRADE_DAYS} day + interval 1 hour as h_out,
            (bought_qty > 0)::int as f, (realised_gp > 0)::int as k,
            (outcome = 'loss')::int as l,
            realised_gp::double as r, promised_gp::double as p,
            case when outcome = 'loss' then -realised_gp else 0 end::double as la
        from scored where not not_flippable)
    select item_id, one_coin, h, sum(dn) dn, sum(dk) dk, sum(df) df, sum(dr) dr, sum(dp) dp,
        sum(dl) dl, sum(dla) dla
    from (select item_id, one_coin, h_in h, 1 dn, k dk, f df, r dr, p dp, l dl, la dla from r
          union all
          select item_id, one_coin, h_out, -1, -k, -f, -r, -p, -l, -la from r)
    group by all""")
    first = con.sql("select min(h) from steps").fetchone()[0]
    con.sql(f"""create table st as
    with pairs as (select distinct item_id, one_coin from steps),
    hours as (select unnest(generate_series({ts(first)}, {ts(last_hour)}, interval 1 hour)) h),
    g as (select p.item_id, p.one_coin, t.h from pairs p cross join hours t),
    c as (
        select g.item_id, g.one_coin, g.h,
            sum(coalesce(s.dn, 0)) over w as n, sum(coalesce(s.dk, 0)) over w as k,
            sum(coalesce(s.df, 0)) over w as f, sum(coalesce(s.dr, 0)) over w as r,
            sum(coalesce(s.dp, 0)) over w as p, sum(coalesce(s.dl, 0)) over w as l,
            sum(coalesce(s.dla, 0)) over w as la
        from g left join steps s using (item_id, one_coin, h)
        window w as (partition by g.item_id, g.one_coin order by g.h
                     rows between unbounded preceding and current row))
    select item_id, one_coin, h, n::bigint n, k::bigint k, f::bigint f, r, p, l::bigint l, la
    from c where n > 0""")
    # members as of the hour: the flag on the item's latest idea at or before h (an item can
    # change sides, and a flag from a later idea would look ahead)
    con.sql("""create table mem as select item_id, snapshot_at, bool_or(members) members
               from scored group by all""")
    con.sql(f"""create table item_h as
    select item_id, h, sum(n) n, sum(k) k, sum(f) f, sum(r) r, sum(p) p, sum(l) l, sum(la) la,
        case when sum(f) < {paper.GRADE_MIN_FILLED} then 'U' when sum(r) <= 0 then 'C'
             when sum(r) >= {paper.GRADE_A_CAPTURE} * sum(p) then 'A' else 'B' end grade
    from st group by item_id, h""")
    con.sql("""create table grp_h as
    select s.h, i.grade, s.one_coin, m.members, sum(s.n) n, sum(s.k) k, sum(s.l) l, sum(s.la) la
    from st s join item_h i using (item_id, h)
    asof join mem m on m.item_id = s.item_id and m.snapshot_at <= s.h group by all""")
    con.sql("create table all_h as select h, sum(n) n, sum(k) k, sum(l) l, sum(la) la "
            "from st group by h")


def check_records(con, hours):
    """Self-check: the running sums give grade_sql's record and grade at sampled hours."""
    for h in hours:
        con.sql("create or replace temp table g_ref as " + paper.grade_sql(h))
        bad = con.sql(f"""select count(*) from g_ref g full join
            (select * from item_h where h = {ts(h)}) i using (item_id)
            where g.ideas_scored is distinct from i.n or g.ideas_filled is distinct from i.f
               or g.wins is distinct from i.k or g.losses is distinct from i.l
               or g.realised_gp is distinct from i.r::bigint
               or coalesce(g.execution_grade, 'U') is distinct from i.grade""").fetchone()[0]
        assert bad == 0, (h, bad)


def build_features(con):
    """Hourly per-item price aggregates once, then the windows before each published idea."""
    con.sql("""create table need as select distinct snapshot_at, item_id from scored
               where published and not not_flippable""")
    con.sql("""create table hp as
    select item_id, date_trunc('hour', bucket_start) hr,
        sum(avg_low_price * low_volume) filter (where avg_low_price is not null) lpv,
        sum(low_volume) filter (where avg_low_price is not null) lv,
        sum(high_volume) filter (where avg_high_price is not null) hv
    from prices where item_id in (select item_id from need) group by all""")
    con.sql("""create table hr as
    with v as (select *, lpv / nullif(lv, 0) vw from hp),
    q as (select *, lag(hr) over w prev_hr, lag(vw) over w prev_vw from v
          window w as (partition by item_id order by hr))
    select item_id, hr, lpv, lv, hv,
        case when prev_hr = hr - interval 1 hour and vw > 0 and prev_vw > 0
             then ln(vw / prev_vw) end ret
    from q""")
    con.sql("""create table pf as
    select n.snapshot_at, n.item_id,
        sum(h.lpv) filter (where h.hr >= n.snapshot_at - interval 24 hour)
          / nullif(sum(h.lv) filter (where h.hr >= n.snapshot_at - interval 24 hour), 0) vw24,
        sum(h.lpv) / nullif(sum(h.lv), 0) vw7,
        sum(h.hv) filter (where h.hr >= n.snapshot_at - interval 24 hour) hv24,
        stddev_samp(h.ret) filter (where h.hr >= n.snapshot_at - interval 167 hour) vol,
        count(h.ret) filter (where h.hr >= n.snapshot_at - interval 167 hour) nret
    from need n join hr h
      on h.item_id = n.item_id and h.hr >= n.snapshot_at - interval 168 hour
     and h.hr < n.snapshot_at
    group by all""")
    con.sql("""create table feat as
    select s.snapshot_at, s.item_id, s.idea_rank, s.members, s.data_grade, s.buy_price,
        s.sell_price, s.feasible_quantity, s.promised_gp, s.realised_gp, s.horizon, s.bought_qty,
        (s.realised_gp > 0)::int y, s.sell_price - s.buy_price = 1 one_coin,
        coalesce(i.n, 0) n, coalesce(i.k, 0) k, coalesce(i.f, 0) n_filled, i.r, i.p,
        coalesce(i.l, 0) l, i.la, coalesce(i.grade, 'U') grade,
        coalesce(g.n, 0) gn, g.k gk, coalesce(g.l, 0) gl, g.la gla,
        coalesce(a.n, 0) an, a.k ak, coalesce(a.l, 0) al, a.la ala,
        pf.vw24, pf.vw7, pf.hv24, pf.vol, coalesce(pf.nret, 0) nret
    from scored s
    left join item_h i on i.item_id = s.item_id and i.h = s.snapshot_at
    left join grp_h g on g.h = s.snapshot_at and g.grade = coalesce(i.grade, 'U')
        and g.one_coin = (s.sell_price - s.buy_price = 1) and g.members = s.members
    left join all_h a on a.h = s.snapshot_at
    left join pf on pf.snapshot_at = s.snapshot_at and pf.item_id = s.item_id
    where s.published and not s.not_flippable
    order by s.snapshot_at, s.item_id""")


def check_volume(con, hour):
    """Self-check: the 24-hour instant-buy volume equals picks-v2's `hour_volume` at one hour."""
    ref = dict(con.sql(
        "select item_id, cast(sum(high_volume) filter (where avg_high_price is not null) as bigint) "
        f"from prices where bucket_start >= {ts(hour - paper.EXIT_LOAD_WINDOW)} "
        f"and bucket_start < {ts(hour)} group by item_id").fetchall())
    mine = con.sql(f"select item_id, hv24 from pf where snapshot_at = {ts(hour)}").fetchall()
    assert mine and all(ref.get(i) == v for i, v in mine), hour


# --- the baseline (prediction-baseline-v1) and the candidate's features ------------------------

def p0_of(r, a):
    mg = r["gk"] / r["gn"] if r["gn"] else (r["ak"] / r["an"] if r["an"] else None)
    if mg is None:
        return None  # no record at all at this hour (the first day of the record)
    return (r["k"] + a * mg) / (r["n"] + a)


def loss_size(r):
    """L: the item's mean loss, else its group's, else the pooled mean of the window."""
    for n, s in (("l", "la"), ("gl", "gla"), ("al", "ala")):
        if r[n]:
            return r[s] / r[n]
    return 0.0


def raw_features(r, a):
    margin = r["sell_price"] - r["buy_price"]
    cap = 0.0
    if r["n"] and r["p"]:
        cap = max(-3.0, min(3.0, round(r["r"] / r["p"], 3)))
    exit_load = r["feasible_quantity"] / r["hv24"] if r["hv24"] else None
    run_up = r["vw24"] / r["vw7"] - 1 if r["vw24"] and r["vw7"] else None
    vol = r["vol"] if r["nret"] >= 2 else None
    hour = r["snapshot_at"].hour
    return {
        "p0": p0_of(r, a), "log_n_filled": math.log1p(r["n_filled"]), "capture": cap,
        "log_margin": math.log1p(margin), "margin_share": margin / r["buy_price"],
        "log10_buy": math.log10(r["buy_price"]), "exit_load": exit_load, "run_up": run_up,
        "volatility": vol, "data_grade_a": 1.0 if r["data_grade"] == "A" else 0.0,
        "hour_sin": math.sin(2 * math.pi * hour / 24), "hour_cos": math.cos(2 * math.pi * hour / 24),
        "members": 1.0 if r["members"] else 0.0, "one_coin": 1.0 if margin == 1 else 0.0,
    }


def median(xs):
    xs = sorted(xs)
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def prepare(train):
    """Median-impute the three gappy features (with their flags) and standardise, both from the
    training rows; returns the training matrix and a function for other rows."""
    med = {f: median([x[f] for x in train if x[f] is not None]) for f in MISSING}

    def fill(x):
        v = dict(x)
        for f, flag in MISSING.items():
            v[flag] = 1.0 if v[f] is None else 0.0
            if v[f] is None:
                v[f] = med[f]
        return [float(v[f]) for f in FEATURES]

    rows = [fill(x) for x in train]
    n = len(rows)
    mu = [sum(c) / n for c in zip(*rows)]
    sd = [math.sqrt(sum((v - m) ** 2 for v in c) / n) for c, m in zip(zip(*rows), mu)]
    sd = [s if s > 0 else None for s in sd]  # a constant column becomes 0

    def z(x):
        return [(v - m) / s if s else 0.0 for v, m, s in zip(fill(x), mu, sd)]

    zt = [[(v - m) / s if s else 0.0 for v, m, s in zip(r, mu, sd)] for r in rows]
    return zt, z, {"median": med, "mean": dict(zip(FEATURES, mu)),
                   "sd": dict(zip(FEATURES, [s or 0.0 for s in sd]))}


# --- the model: L2 logistic regression by Newton's method (IRLS) -------------------------------

def solve(a, b):
    """Gaussian elimination with partial pivoting."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda i: abs(m[i][c]))
        m[c], m[p] = m[p], m[c]
        for i in range(c + 1, n):
            f = m[i][c] / m[c][c]
            if f:
                for j in range(c, n + 1):
                    m[i][j] -= f * m[c][j]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (m[i][n] - sum(m[i][j] * x[j] for j in range(i + 1, n))) / m[i][i]
    return x


def fit(zrows, ys):
    """Maximise the log-likelihood minus 0.5 * lambda * |b|^2 (no penalty on the intercept).
    X'WX and X'(y - p) are summed in DuckDB on one thread, in a fixed order."""
    d = len(FEATURES)
    con = duckdb.connect()
    con.sql("set threads = 1")
    cols = {f"x{j + 1}": [r[j] for r in zrows] for j in range(d)}
    cols["y"] = [float(y) for y in ys]
    con.register("train_z", pa.table(cols))
    xs = ["1.0"] + [f"x{j + 1}" for j in range(d)]
    pairs = [(i, j) for i in range(d + 1) for j in range(i, d + 1)]
    sums = [f"sum(w * {xs[i]} * {xs[j]})" for i, j in pairs] + [f"sum(res * {x})" for x in xs]

    def step(beta):
        eta = " + ".join([repr(beta[0])] + [f"{beta[j + 1]!r} * x{j + 1}" for j in range(d)])
        row = con.sql(f"""with e as (select *, least(greatest({eta}, -35), 35) eta from train_z),
            q as (select *, 1 / (1 + exp(-eta)) p from e)
            select {', '.join(sums)}, sum(y * ln(p) + (1 - y) * ln(1 - p))
            from (select *, p * (1 - p) w, y - p res from q)""").fetchone()
        h = [[0.0] * (d + 1) for _ in range(d + 1)]
        for (i, j), v in zip(pairs, row):
            h[i][j] = h[j][i] = v
        g = list(row[len(pairs):len(pairs) + d + 1])
        for j in range(1, d + 1):
            h[j][j] += LAMBDA
            g[j] -= LAMBDA * beta[j]
        return h, g, row[-1]

    beta = [0.0] * (d + 1)
    for it in range(1, MAX_ITER + 1):
        h, g, _ = step(beta)
        delta = solve(h, g)
        beta = [b + e for b, e in zip(beta, delta)]
        if max(abs(e) for e in delta) < TOL:
            break
    _, g, ll = step(beta)
    con.close()
    return beta, {"iterations": it, "converged": max(abs(e) for e in delta) < TOL,
                  "gradient_norm": math.sqrt(sum(v * v for v in g)), "log_likelihood": ll}


def predict(beta, z):
    eta = beta[0] + sum(b * v for b, v in zip(beta[1:], z))
    return 1 / (1 + math.exp(-max(-35.0, min(35.0, eta))))


# --- the baseline's calibration: isotonic regression by pool-adjacent-violators -----------------

def pav(pairs):
    """Blocks of (lowest p0, mean y) from (p0, y) pairs; ties in p0 are pooled before any
    merging, so they always share a block."""
    agg = {}
    for x, y in pairs:
        s = agg.setdefault(x, [0.0, 0])
        s[0] += y
        s[1] += 1
    blocks = []  # [x_low, sum_y, weight]
    for x in sorted(agg):
        blocks.append([x, agg[x][0], agg[x][1]])
        while len(blocks) > 1 and blocks[-2][1] / blocks[-2][2] > blocks[-1][1] / blocks[-1][2]:
            x2, s2, w2 = blocks.pop()
            blocks[-1][1] += s2
            blocks[-1][2] += w2
    return [b[0] for b in blocks], [b[1] / b[2] for b in blocks]


def calibrators(rows, weeks, a):
    """One isotonic map per Monday week W, from published ideas with horizon before W and idea
    hour in the 21 days before W; None if fewer than 7 days of such ideas exist."""
    out = {}
    for w in weeks:
        lo = w - timedelta(days=CAL_DAYS)
        pts = [(r["_p0"][a], r["y"]) for r in rows
               if r["horizon"] < w and r["snapshot_at"] >= lo and r["_p0"][a] is not None]
        days = {r["snapshot_at"].date() for r in rows
                if r["horizon"] < w and r["snapshot_at"] >= lo and r["_p0"][a] is not None}
        if len(days) < CAL_MIN_DAYS:
            out[w] = None
            continue
        xs, vs = pav(pts)
        rate = sum(y for _, y in pts) / len(pts)
        out[w] = (xs, vs, rate, len(pts), len(days))
    return out


def calibrate(cal, p0):
    xs, vs = cal[0], cal[1]
    i = max(0, bisect.bisect_right(xs, p0) - 1)
    return min(0.99, max(0.01, vs[i]))


# --- measures ----------------------------------------------------------------------------------

def brier(ps, ys):
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / len(ys) if ys else None


def log_loss(ps, ys):
    e = 1e-15
    return -sum(y * math.log(max(e, p)) + (1 - y) * math.log(max(e, 1 - p))
                for p, y in zip(ps, ys)) / len(ys) if ys else None


def auc(ps, ys):
    order = sorted(range(len(ps)), key=ps.__getitem__)
    ranks = [0.0] * len(ps)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and ps[order[j + 1]] == ps[order[i]]:
            j += 1
        for t in range(i, j + 1):
            ranks[order[t]] = (i + j) / 2 + 1
        i = j + 1
    pos = sum(ys)
    neg = len(ys) - pos
    if not pos or not neg:
        return None
    return (sum(r for r, y in zip(ranks, ys) if y) - pos * (pos + 1) / 2) / (pos * neg)


def bands(ps, ys):
    out = []
    for b in range(10):
        sel = [(p, y) for p, y in zip(ps, ys) if min(int(p * 10), 9) == b]
        out.append({"band": f"{b / 10:.1f}-{(b + 1) / 10:.1f}", "n": len(sel),
                    "mean_p": round(sum(p for p, _ in sel) / len(sel), 4) if sel else None,
                    "observed": round(sum(y for _, y in sel) / len(sel), 4) if sel else None})
    return out


def boot(gain_by_day):
    """Day-block bootstrap of the mean daily gain: 2,000 resamples of whole UTC days, seed
    20261219 (fresh for every interval), 5th and 95th percentiles, as picks_rules.compare."""
    rnd = random.Random(SEED)
    days = sorted(gain_by_day)
    stats = sorted(sum(gain_by_day[days[rnd.randrange(len(days))]] for _ in days) / len(days)
                   for _ in range(REPS))
    q = lambda f: round(stats[int(f * REPS)])  # noqa: E731
    return {"ci90": [q(0.05), q(0.95)],
            "distribution": {"p05": q(0.05), "p25": q(0.25), "p50": q(0.5), "p75": q(0.75),
                             "p95": q(0.95)},
            "share_of_resamples_above_0": round(sum(1 for s in stats if s > 0) / REPS, 3)}


def rankings(ev):
    """Per hour, from the same pool: the candidate's top 10 by score, casual-v1's idea_rank 1 to
    10 (nine where the not-flippable bond held one of those ranks), and, as the other reading,
    casual-v1's ten best flippable ranks (filled from rank 11)."""
    by_hour = {}
    for r in ev:
        by_hour.setdefault(r["snapshot_at"], []).append(r)
    cand, base, fill = {}, {}, {}
    for h, rs in by_hour.items():
        cand[h] = sorted(rs, key=lambda r: (-r["_score"], r["item_id"]))[:TOP]
        fill[h] = sorted(rs, key=lambda r: (r["idea_rank"], r["item_id"]))[:TOP]
        base[h] = [r for r in fill[h] if r["idea_rank"] <= TOP]
    return cand, base, fill


def gains(cand, base, field):
    days = {}
    for h in cand:
        d = h.date()
        c = sum(r[field] or 0 for r in cand[h])
        b = sum(r[field] or 0 for r in base[h])
        s = days.setdefault(d, [0, 0])
        s[0] += c
        s[1] += b
    return {d: c - b for d, (c, b) in days.items()}, days


def evaluate(ev):
    """Every measure for one block of evaluated ideas (a week, development or the test days)."""
    cand, base, fill = rankings(ev)
    gain, net = gains(cand, base, "realised_gp")
    gain_fill, _ = gains(cand, fill, "realised_gp")
    picks_c = [r for h in cand for r in cand[h]]
    picks_b = [r for h in base for r in base[h]]
    both = [r for r in ev if r["_pcal"] is not None]
    ys = [r["y"] for r in both]
    pm = [r["_p"] for r in both]
    pb = [r["_pcal"] for r in both]
    bm, bb = brier(pm, ys), brier(pb, ys)
    ci = boot(gain)
    out = {
        "ideas": len(ev), "hours": len(cand), "days": len(gain),
        "ideas_with_baseline": len(both),
        "brier_model": round(bm, 5) if both else None,
        "brier_baseline_calibrated": round(bb, 5) if both else None,
        "brier_baseline_p0": round(brier([r["_p0v"] for r in both], ys), 5) if both else None,
        "baseline_brier_skill": round(1 - bb / brier([r["_rate"] for r in both], ys), 4)
        if both else None,
        "brier_all_ideas_model": round(brier([r["_p"] for r in ev], [r["y"] for r in ev]), 5),
        "auc_model": round(auc(pm, ys), 4) if both else None,
        "auc_baseline": round(auc(pb, ys), 4) if both else None,
        "log_loss_model": round(log_loss(pm, ys), 5) if both else None,
        "log_loss_baseline": round(log_loss(pb, ys), 5) if both else None,
        "base_rate": round(sum(ys) / len(ys), 4) if ys else None,
        "mean_daily_net_gp_candidate": round(sum(c for c, _ in net.values()) / len(net)),
        "mean_daily_net_gp_casual_v1": round(sum(b for _, b in net.values()) / len(net)),
        "mean_daily_gain": round(sum(gain.values()) / len(gain)),
        "gain_ci90": ci["ci90"],
        "bootstrap": ci,
        "daily_gains": {str(d): g for d, g in sorted(gain.items())},
        "precision_at_10_candidate": round(sum(r["y"] for r in picks_c) / len(picks_c), 4),
        "precision_at_10_casual_v1": round(sum(r["y"] for r in picks_b) / len(picks_b), 4),
        "picks_in_common_share": round(
            sum(len({r["item_id"] for r in cand[h]} & {r["item_id"] for r in base[h]})
                for h in cand) / len(picks_c), 4),
        "calibration_model": bands([r["_p"] for r in ev], [r["y"] for r in ev]),
        "interval_coverage": "not applicable: the candidate gives no interval",
        "casual_v1_filled_from_rank_11": {
            "hours_short_of_10": sum(1 for h in base if len(base[h]) < TOP),
            "mean_daily_gain": round(sum(gain_fill.values()) / len(gain_fill)),
            "gain_ci90": boot(gain_fill)["ci90"]},
    }
    out["gate"] = {
        "gain_lower_end_above_0": ci["ci90"][0] > 0,
        "brier_no_worse": bool(both) and bm <= bb,
    }
    out["gate"]["pass"] = out["gate"]["gain_lower_end_above_0"] and out["gate"]["brier_no_worse"]
    keys = {h: ([(r["snapshot_at"], r["item_id"]) for r in cand[h]],
                [(r["snapshot_at"], r["item_id"]) for r in base[h]]) for h in cand}
    return out, keys


def mf_gain(keys, mf):
    """The daily gain of the same picks under the matched-first reading."""
    days, missing = {}, 0
    for h, (c, b) in keys.items():
        missing += sum(1 for k in c + b if k not in mf)
        g = sum(mf.get(k, 0) for k in c) - sum(mf.get(k, 0) for k in b)
        days[h.date()] = days.get(h.date(), 0) + g
    return {"mean_daily_gain": round(sum(days.values()) / len(days)),
            "gain_ci90": boot(days)["ci90"], "picks_missing": missing}


def matched_first(con, keys):
    """Rescore the picked ideas under the generous reading (a 100% share, matched before trades
    at worse prices), by substitution in paper.score_sql as picks_candidates.py does."""
    con.register("pick_keys", pa.table({"snapshot_at": [k[0] for k in keys],
                                        "item_id": pa.array([k[1] for k in keys], pa.int32())}))
    con.sql("create or replace temp view pick_ideas as select m.* from ideas m "
            "semi join pick_keys using (snapshot_at, item_id)")
    end = paper.data_end(con)

    def sub(sql, old, new):
        assert sql.count(old) == 1, old
        return sql.replace(old, new)

    out = {}
    for share, strict in ((CASUAL_V1.queue_share, False), (1.0, True)):
        sql = sub(paper.score_sql(dataclasses.replace(CASUAL_V1, queue_share=share), end),
                  "from ideas i", "from pick_ideas i")
        if strict:
            sql = sub(sql, "p.avg_low_price <= s.buy_price", "p.avg_low_price < s.buy_price")
            sql = sub(sql, "p.avg_high_price >= h.sell_price", "p.avg_high_price > h.sell_price")
        out[strict] = {(a, b): g for a, b, g in con.sql(
            f"select snapshot_at, item_id, realised_gp from ({sql})").fetchall()}
    ref = {(a, b): g for a, b, g in con.sql(
        "select snapshot_at, item_id, realised_gp from scored "
        "semi join pick_keys using (snapshot_at, item_id)").fetchall()}
    bad = sum(1 for k, g in ref.items() if out[False].get(k) != g)
    assert bad == 0, f"base rescore differs on {bad} picks"
    return out[True], len(ref)


# --- the frozen model for the shadow week ------------------------------------------------------

MODEL_VERSION = "casual-v2/2026-12-19"
LOSS_SIZE_RULE = (
    "L is the item's mean loss size (absolute realised GP) over its losing ideas in the "
    "Execution grade's window at the hour (snapshot_at >= hour - 14 days, horizon <= hour, not "
    "on the not-flippable list); with none, the mean over its group (Execution grade at the "
    "hour x the idea's one-coin margin x members, each record idea in the group of its own "
    "margin, an item's side from its latest idea at or before the hour); with none there, the "
    "pooled mean of every record in the window; with none at all, 0.")


def export_model(args):
    """Fit once on published ideas with horizon <= cutoff - 24 hours and write the model."""
    t0 = time.time()
    a = args.alpha or 10
    train_to = args.cutoff - EMBARGO
    week = monday(args.cutoff)
    shas = {f: sha256(args.data / f"{f}.parquet") for f in FILES}
    con = connect(args.data, None)
    con.sql("set threads = 1")  # float sums in a fixed order, so the file is the same each run
    build_records(con, args.cutoff - timedelta(hours=1))
    build_features(con)
    cols = [c[0] for c in con.sql("describe feat").fetchall()]
    rows = [dict(zip(cols, t)) for t in con.sql("select * from feat").fetchall()]
    for r in rows:
        r["_p0"] = {a: p0_of(r, a)}
    tr = [r for r in rows if r["snapshot_at"] >= TRAIN_FROM and r["horizon"] <= train_to]
    zt, _, scale = prepare([raw_features(r, a) for r in tr])
    beta, info = fit(zt, [r["y"] for r in tr])
    cal = calibrators(rows, [week], a)[week]
    assert cal is not None, f"no calibration map for the week of {week.date()}"
    model = {
        "model_version": MODEL_VERSION,
        "registrations": ["docs/registrations/casual-v2.md",
                          "docs/registrations/casual-v2-shadow.md"],
        "features": list(FEATURES),
        "standardisation": {"mean": scale["mean"], "sd": scale["sd"],
                            "rule": "z = (x - mean) / sd; 0 where sd is 0"},
        "imputation_medians": scale["median"],
        "missing_flags": MISSING,
        "coefficients": {"names": ["intercept", *FEATURES], "values": beta},
        "lambda": LAMBDA,
        "link": "p = 1 / (1 + exp(-eta)), eta clipped to [-35, 35]",
        "baseline": {
            "version": "prediction-baseline-v1", "alpha": a,
            "p0_rule": "(k + a * m_g) / (n + a); m_g the group's rate, else the pooled rate",
            "calibration": {"week_start": str(week.date()), "ideas": cal[3], "days": cal[4],
                            "p0_lower": cal[0], "p": cal[1], "clip": [0.01, 0.99],
                            "rule": "step function: the p of the last block whose p0_lower "
                                    "is at or below p0 (the first block below them all)"},
        },
        "loss_size_rule": LOSS_SIZE_RULE,
        "score_rule": "p * promised_gp - (1 - p) * L; the top 10 by score, ties by item_id",
        "top": TOP,
        "training": {"cutoff": str(args.cutoff), "horizon_to": str(train_to),
                     "snapshot_from": str(TRAIN_FROM), "rows": len(tr),
                     "base_rate": sum(r["y"] for r in tr) / len(tr)},
        "fit": {"method": "Newton (IRLS), largest step below 1e-8", "tolerance": TOL, **info},
        "inputs_sha256": shas,
    }
    args.export_model.parent.mkdir(parents=True, exist_ok=True)
    args.export_model.write_text(json.dumps(model, indent=1, sort_keys=True) + "\n")
    print(f"wrote {args.export_model}: {len(tr)} training rows, {info['iterations']} steps, "
          f"|g| {info['gradient_norm']:.2e}, map of {week.date()} with {len(cal[0])} blocks, "
          f"sha256 {sha256(args.export_model)} ({time.time() - t0:.0f}s)")


# --- the run -----------------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--alpha", type=int, choices=ALPHAS)
    ap.add_argument("--test-start", type=datetime.fromisoformat)
    ap.add_argument("--test-end", type=datetime.fromisoformat)
    ap.add_argument("--export-model", type=Path)
    ap.add_argument("--cutoff", type=datetime.fromisoformat)
    args = ap.parse_args()
    if args.export_model:
        assert args.cutoff is not None, "--export-model needs --cutoff"
        return export_model(args)
    assert args.out is not None, "give --out"
    test = args.test_start is not None
    assert test == (args.test_end is not None), "give both --test-start and --test-end"
    assert not test or args.alpha, "the test days are run once, with the baseline's chosen --alpha"
    alphas = (args.alpha,) if args.alpha else ALPHAS
    t0 = time.time()

    shas = {f: sha256(args.data / f"{f}.parquet") for f in FILES}
    for f, h in shas.items():
        print(f"sha256 {f}.parquet {h}", flush=True)
    con = connect(args.data, None if test else DEV_END)
    if test:
        blocks = [("test", args.test_start, args.test_end, args.test_start - EMBARGO)]
    else:
        blocks = [(f"week of {w.date()}", w, min(w + timedelta(weeks=1), DEV_END), w - EMBARGO)
                  for w in DEV_WEEKS]
    last = max(b[2] for b in blocks) - timedelta(hours=1)
    build_records(con, last)
    check_records(con, [datetime(2026, 11, 9, tzinfo=UTC), datetime(2026, 11, 25, 13, tzinfo=UTC),
                        datetime(2026, 12, 10, 23, tzinfo=UTC)])
    build_features(con)
    check_volume(con, datetime(2026, 11, 30, 17, tzinfo=UTC))
    print(f"records and features {time.time() - t0:.0f}s", flush=True)

    cols = [c[0] for c in con.sql("describe feat").fetchall()]
    rows = [dict(zip(cols, t)) for t in con.sql("select * from feat").fetchall()]
    for r in rows:
        r["_p0"] = {a: p0_of(r, a) for a in alphas}
        r["_L"] = loss_size(r)
    counts = {
        "scored_rows": con.sql("select count(*) from scored").fetchone()[0],
        "published_flippable": len(rows),
        "published_not_flippable": con.sql(
            "select count(*) from scored where published and not_flippable").fetchone()[0],
        "prices_5m_rows": con.sql("select count(*) from prices").fetchone()[0],
        "idea_hours_with_bond_in_top_10": con.sql(
            "select count(distinct snapshot_at) from scored where published and not_flippable "
            "and idea_rank <= 10").fetchone()[0],
    }
    for f, c in (("exit_load", "hv24"), ("run_up", "vw24 is null or vw7"), ("volatility", "vol")):
        counts[f"rows_from_3_nov_missing_{f}"] = con.sql(
            f"select count(*) from feat where snapshot_at >= {ts(TRAIN_FROM)} and ({c} is null "
            f"{'or hv24 = 0' if f == 'exit_load' else ''})").fetchone()[0]
    print(json.dumps(counts), flush=True)

    results, picked, per_idea = {}, set(), []
    light = ("snapshot_at", "item_id", "idea_rank", "y", "realised_gp", "_p", "_p0v", "_pcal",
             "_rate", "_score")
    for a in alphas:
        cal_weeks = sorted({monday(r["snapshot_at"]) for r in rows
                            if any(b[1] <= r["snapshot_at"] < b[2] for b in blocks)})
        cals = calibrators(rows, cal_weeks, a)
        res = {"calibration_maps": {str(w.date()): None if c is None else
                                    {"ideas": c[3], "days": c[4], "blocks": len(c[0])}
                                    for w, c in cals.items()}, "blocks": {}, "_keys": {}}
        pooled = []
        for name, lo, hi, train_to in blocks:
            tr = [r for r in rows if r["snapshot_at"] >= TRAIN_FROM and r["horizon"] <= train_to]
            ev = [r for r in rows if lo <= r["snapshot_at"] < hi and (test or r["horizon"] < DEV_END)]
            zt, z, scale = prepare([raw_features(r, a) for r in tr])
            beta, info = fit(zt, [r["y"] for r in tr])
            for r in ev:
                p = predict(beta, z(raw_features(r, a)))
                c = cals.get(monday(r["snapshot_at"]))
                r["_p"] = p
                r["_p0v"] = r["_p0"][a]
                r["_score"] = p * r["promised_gp"] - (1 - p) * r["_L"]
                r["_pcal"] = calibrate(c, r["_p0v"]) if c and r["_p0v"] is not None else None
                r["_rate"] = c[2] if c else None
            m, keys = evaluate(ev)
            m.update({"train_rows": len(tr), "train_horizon_to": str(train_to),
                      "train_base_rate": round(sum(r["y"] for r in tr) / len(tr), 4),
                      "fit": info, "coefficients_standardised": dict(
                          zip(("intercept",) + FEATURES, [round(b, 5) for b in beta])),
                      "imputation_medians": scale["median"]})
            res["blocks"][name] = m
            res["_keys"][name] = keys
            pooled += [{k: r[k] for k in light} for r in ev]
            for c, b in keys.values():
                picked |= set(c) | set(b)
            cs = {k for c, _ in keys.values() for k in c}
            bs = {k for _, b in keys.values() for k in b}
            per_idea += [{"alpha": a, "block": name, "snapshot_at": r["snapshot_at"],
                          "item_id": r["item_id"], "idea_rank": r["idea_rank"], "y": r["y"],
                          "p0": r["_p0v"], "p_baseline": r["_pcal"], "p_model": r["_p"],
                          "loss_size": r["_L"], "score": r["_score"],
                          "candidate_top10": (r["snapshot_at"], r["item_id"]) in cs,
                          "casual_v1_top10": (r["snapshot_at"], r["item_id"]) in bs} for r in ev]
            print(f"alpha {a} {name}: brier {m['brier_model']} vs {m['brier_baseline_calibrated']}"
                  f", gain {m['mean_daily_gain']} {m['gain_ci90']}, p@10 "
                  f"{m['precision_at_10_candidate']} vs {m['precision_at_10_casual_v1']}, "
                  f"gate {m['gate']}, iters {info['iterations']} |g| {info['gradient_norm']:.2e} "
                  f"({time.time() - t0:.0f}s)", flush=True)
        if not test:  # every development week pooled, each week's ideas from its own fit
            res["development_pooled"], res["_keys"]["development_pooled"] = evaluate(pooled)
        results[a] = res

    try:  # optional reading: a failure here must not cost the gate figures
        mf, n_mf = matched_first(con, sorted(picked))
        print(f"matched first rescored {n_mf} picks ({time.time() - t0:.0f}s)", flush=True)
    except Exception as e:  # noqa: BLE001
        mf = None
        print(f"matched first not computed: {e!r}", flush=True)
    for a in alphas:
        res = results[a]
        for name, keys in res.pop("_keys").items():
            target = res["development_pooled"] if name == "development_pooled" else res["blocks"][name]
            target["matched_first"] = mf_gain(keys, mf) if mf is not None else "not computed"

    out = {
        "probe": "prediction_gate", "registration": "casual-v2 (with prediction-baseline-v1)",
        "mode": "test" if test else "development",
        "test_start": str(args.test_start) if test else None,
        "test_end": str(args.test_end) if test else None,
        "data_cutoff": None if test else str(DEV_END),
        "inputs_sha256": shas, "row_counts": counts, "alphas": list(alphas),
        "lambda": LAMBDA, "tolerance": TOL, "bootstrap": {"reps": REPS, "seed": SEED},
        "features": list(FEATURES),
        "readings": [
            "Weeks are Monday-start UTC; the week of 10 November starts Monday 9 November.",
            "Not-flippable ideas (Old school bond) are left out of records, groups, training, the "
            "pool and both rankings; casual-v1's top 10 is idea_rank 1 to 10 of the hour's "
            "flippable published ideas, so nine picks where the bond held one of those ranks "
            "(filling from rank 11 is reported as the other reading).",
            "A group is the item's Execution grade at the hour x the idea's own one-coin margin x "
            "members; record ideas count towards the group of their own margin, and an item's "
            "side is the one on its latest idea at or before the hour. With an empty group, m_g "
            "is the pooled rate at the hour.",
            "The baseline's isotonic map is fitted per Monday week of the idea hour (horizon "
            "before the week, idea hour in the 21 days before), pools equal p0 before merging, "
            "and is read as a step function.",
            "Calibration rows have no 3 November floor; ideas with no record anywhere (the first "
            "day) have no p0 and are left out of the maps.",
            "Penalty 0.5 * lambda * |b|^2 on the summed log loss; the gradient norm includes it.",
            "Hourly returns are between consecutive clock hours that both traded; sample sd; "
            "missing with fewer than 2 returns.",
            "Capture is summed realised over summed promised in the window (rounded to 3 places "
            "as grade_sql does), clipped to [-3, 3].",
            "Score ties and idea_rank ties break by item_id.",
        ],
        "results": {str(a): results[a] for a in alphas},
        "runtime_seconds": round(time.time() - t0),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1, default=str))
    ideas_path = args.out.with_name(args.out.stem + "_ideas.parquet")
    pq.write_table(pa.Table.from_pylist(per_idea), ideas_path)
    for a in alphas:
        last = {"development pooled": results[a]["development_pooled"]} if not test else {}
        for name, m in {**results[a]["blocks"], **last}.items():
            print(f"alpha {a} {name}: brier {m['brier_model']} vs "
                  f"{m['brier_baseline_calibrated']}, gain {m['mean_daily_gain']} "
                  f"{m['gain_ci90']}, matched first {m['matched_first']}, "
                  f"gate {'PASS' if m['gate']['pass'] else 'FAIL'}"
                  f"{' (development: for information)' if not test else ''}")
    print(f"wrote {args.out} and {ideas_path} in {out['runtime_seconds']}s")


if __name__ == "__main__":
    main()
