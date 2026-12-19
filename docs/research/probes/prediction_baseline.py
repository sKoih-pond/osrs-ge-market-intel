"""prediction-baseline-v1: the chance that an idea makes money, built and measured exactly as the
registration docs/registrations/prediction-baseline-v1.md says (commit 4d17af7). Read only.

For each idea at hour h for item i (not on the not-flippable list):
  n, k      the item's ideas with snapshot_at >= h - 14 days and horizon <= h; k has realised GP > 0
  grade     the item's Execution grade at h, as paper.grade_sql computes it (checked against it)
  group     grade x one-coin (sell - buy = 1) x members, from the idea at h; its rate m_g is pooled
            k / n over the records of every item whose idea at h falls in the group
  p0        (k + a * m_g) / (n + a); with no group rate, the pooled rate of all records at h
  p         a step map from p0 to y by pool-adjacent-violators, fitted for each UTC week (Monday
            start) on published ideas whose horizon closed before the week and whose hour is within
            the 21 days before it, clipped to [0.01, 0.99]. A week is evaluated only when those
            ideas span at least 7 days. Between and outside the fitted blocks, p0 takes the value of
            the last block that starts at or below it (the first block below the first).

Development mode (no --eval-start): reads only ideas whose horizon closed before 12 December 00:00
UTC, picks a from ALPHAS by the lowest Brier over every published idea of the development weeks, and
reports every week for every a. Test mode: --eval-start, --eval-end and --alpha fix the window and a.
Per-idea predictions go beside --out as <out stem>_predictions.parquet.

usage: .venv/bin/python docs/research/probes/prediction_baseline.py --data DIR --out OUT.json
         [--eval-start ISO --eval-end ISO --alpha A] [--params-out PARAMS.json]
"""

import argparse
import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from ge_intel import paper

ALPHAS = (5, 10, 20, 50, 100)
DEV_END = datetime(2026, 12, 12, tzinfo=UTC)
CAL_DAYS = 21
MIN_CAL_SPAN = timedelta(days=7)
CLIP = (0.01, 0.99)
INPUTS = ("paper_scored.parquet", "market_snapshot.parquet", "prices_5m.parquet", "task_runs.parquet")


def ts(t: datetime) -> str:
    return f"timestamptz '{t.isoformat()}'"


def pav(points):
    """Pool-adjacent-violators over (x, sum_y, count) sorted by x with equal x already pooled.
    Returns blocks [lo, hi, sum_y, count] whose means rise strictly."""
    blocks = []
    for x, s, c in points:
        blocks.append([x, x, s, c])
        while len(blocks) > 1 and blocks[-2][2] / blocks[-2][3] >= blocks[-1][2] / blocks[-1][3]:
            lo, _, s0, c0 = blocks[-2]
            _, hi, s1, c1 = blocks.pop()
            blocks[-1] = [lo, hi, s0 + s1, c0 + c1]
    return blocks


def clip(v: float) -> float:
    return min(max(v, CLIP[0]), CLIP[1])


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def r6(v):
    return None if v is None else round(float(v), 6)


def load(con, data: Path, test: bool):
    """`base`: every scorable idea; `ideas`: base with n, k, grade, group, m and p0 for each a."""
    end = con.sql(
        f"select max(bucket_start) + interval 5 minute from read_parquet('{data}/prices_5m.parquet')"
    ).fetchone()[0]
    if not test:
        end = min(end, DEV_END)
    cut = "" if test else f"and horizon < {ts(end)}"
    con.sql(f"""create table scored as select * from read_parquet('{data}/paper_scored.parquet')
      where true {cut}""")
    con.sql("""create table base as select item_id, snapshot_at, horizon, members, published,
      idea_rank, sell_price - buy_price = 1 as one_coin, (realised_gp > 0)::int as y,
      (bought_qty > 0)::int as filled, realised_gp, promised_gp
      from scored where not not_flippable""")
    days = paper.GRADE_DAYS
    for key, col in (("h", "horizon"), ("s", "snapshot_at")):
        con.sql(f"""create table cum_{key} as select distinct item_id, {col} as t,
          count(*) over w as n, sum(y) over w as k, sum(filled) over w as f,
          sum(realised_gp) over w as r, sum(promised_gp) over w as pr
          from base window w as (partition by item_id order by {col})""")
        con.sql(f"""create table all_{key} as select distinct {col} as t,
          count(*) over w as n, sum(y) over w as k from base window w as (order by {col})""")
    # Every (item, hour) the record is needed at: each idea's own hour, and every item at the end.
    con.sql(f"""create table q as
      select item_id, snapshot_at as h, snapshot_at - interval {days} day as h0 from base
      union select distinct item_id, {ts(end)}, {ts(end)} - interval {days} day from base""")
    con.sql(f"""create table st as
      select q.item_id, q.h,
        coalesce(a.n, 0) - coalesce(b.n, 0) as n, coalesce(a.k, 0) - coalesce(b.k, 0) as k,
        coalesce(a.f, 0) - coalesce(b.f, 0) as f, coalesce(a.r, 0) - coalesce(b.r, 0) as r,
        coalesce(a.pr, 0) - coalesce(b.pr, 0) as pr
      from q
      asof left join cum_h a on q.item_id = a.item_id and q.h >= a.t
      asof left join cum_s b on q.item_id = b.item_id and q.h0 > b.t""")
    con.sql(f"""alter table st add column grade varchar;
      update st set grade = case
        when f < {paper.GRADE_MIN_FILLED} then 'unrated'
        when r <= 0 then 'C'
        when r >= {paper.GRADE_A_CAPTURE} * pr then 'A'
        else 'B' end""")
    con.sql(f"""create table allr as
      select q.h, (coalesce(a.k, 0) - coalesce(b.k, 0)) / nullif(coalesce(a.n, 0) - coalesce(b.n, 0), 0)
        as m_all
      from (select distinct h, h0 from q) q
      asof left join all_h a on q.h >= a.t
      asof left join all_s b on q.h0 > b.t""")
    con.sql("""create table pre as
      select b.*, st.n, st.k, st.grade,
        st.grade || '|' || case when b.one_coin then 'one-coin' else 'wider' end || '|'
          || case when b.members then 'members' else 'f2p' end as grp
      from base b join st on st.item_id = b.item_id and st.h = b.snapshot_at""")
    con.sql("""create table grp as select snapshot_at, grp, sum(k) / nullif(sum(n), 0) as m_g
      from pre group by all""")
    p0 = ", ".join(f"(k + {a} * m) / (n + {a}) as p0_{a}" for a in ALPHAS)
    con.sql(f"""create table ideas as select *, {p0} from (
      select pre.*, g.m_g, coalesce(g.m_g, allr.m_all) as m
      from pre join grp g using (snapshot_at, grp) join allr on allr.h = pre.snapshot_at)""")
    return end


def check(con, end: datetime, a: int):
    """Blocking checks: the grade equals paper.grade_sql at five hours, p0 matches a brute-force
    count at one hour, and PAV pools a tiny tied case as it should."""
    hours = [r[0] for r in con.sql("select distinct snapshot_at from base order by 1").fetchall()]
    mondays = [h for h in hours if h.weekday() == 0 and h.hour == 0]
    picks = sorted({hours[24], mondays[len(mondays) // 2], hours[len(hours) // 2], hours[-1], end})
    for h in picks:
        con.sql("create or replace temp table g as " + paper.grade_sql(h))
        bad = con.sql(f"""select count(*) from st
          left join g using (item_id)
          where st.h = {ts(h)} and (st.n <> coalesce(g.ideas_scored, 0)
            or st.k <> coalesce(g.wins, 0) or st.grade <> coalesce(g.execution_grade, 'unrated'))""").fetchone()[0]
        extra = con.sql(f"""select count(*) from g where item_id not in
          (select item_id from st where h = {ts(h)})""").fetchone()[0]
        n_items = con.sql(f"select count(*) from st where h = {ts(h)}").fetchone()[0]
        if h != end:  # at an idea hour only items with an idea are in st
            extra = 0
        assert bad == 0 and extra == 0, f"grade check failed at {h}: {bad} differ, {extra} missing"
        print(f"grade check {h:%Y-%m-%d %H:%M}: {n_items} items agree with paper.grade_sql")
    h = hours[len(hours) // 2]
    brute = con.sql(f"""
      with rec as (select item_id, count(*) n, sum(y) k from base
        where horizon <= {ts(h)} and snapshot_at >= {ts(h)} - interval {paper.GRADE_DAYS} day
        group by 1),
      x as (select i.item_id, p.grp, coalesce(r.n, 0) n, coalesce(r.k, 0) k from base i
        left join rec r using (item_id) join pre p using (item_id, snapshot_at)
        where i.snapshot_at = {ts(h)}),
      g as (select grp, sum(k) / nullif(sum(n), 0) m from x group by 1)
      select x.item_id, (x.k + {a} * coalesce(g.m, (select sum(k) / sum(n) from rec)))
        / (x.n + {a}) as p0 from x join g using (grp)""")
    diff = con.sql(f"""select count(*), max(abs(b.p0 - i.p0_{a})) from brute b
      join ideas i on i.item_id = b.item_id and i.snapshot_at = {ts(h)}""").fetchone()
    assert diff[0] > 0 and diff[1] < 1e-12, f"p0 check failed at {h}: {diff}"
    print(f"p0 check {h:%Y-%m-%d %H:%M}: {diff[0]} ideas, largest difference {diff[1]:.1e}")
    assert pav([(0.1, 1, 2), (0.2, 0, 1), (0.3, 1, 1)]) == [[0.1, 0.2, 1, 3], [0.3, 0.3, 1, 1]]
    print("PAV check: ok")


def fit(con, a: int, start: datetime, before: datetime):
    """The map from published ideas with snapshot_at >= start whose horizon closed before `before`.
    Returns (blocks, pooled rate, n, span) or None when there are no such ideas."""
    where = f"published and horizon < {ts(before)} and snapshot_at >= {ts(start)} and p0_{a} is not null"
    n, ybar, lo, hi = con.sql(
        f"select count(*), avg(y), min(snapshot_at), max(snapshot_at) from ideas where {where}"
    ).fetchone()
    if not n:
        return None
    pts = con.sql(f"select p0_{a}, sum(y), count(*) from ideas where {where} group by 1 order by 1")
    return pav(pts.fetchall()), ybar, n, hi - lo + timedelta(hours=1)


def murphy_auc(rows):
    """Exact Murphy split over the distinct values of p, and the rank AUC with ties averaged.
    rows: (p, count, positives) sorted by p."""
    N = sum(c for _, c, _ in rows)
    P = sum(s for _, _, s in rows)
    obar = P / N
    rel = sum(c * (p - s / c) ** 2 for p, c, s in rows) / N
    res = sum(c * (s / c - obar) ** 2 for p, c, s in rows) / N
    neg_below, u = 0, 0.0
    for _, c, s in rows:
        u += s * neg_below + 0.5 * s * (c - s)
        neg_below += c - s
    auc = u / (P * (N - P)) if 0 < P < N else None
    return {"reliability": r6(rel), "resolution": r6(res), "uncertainty": r6(obar * (1 - obar)),
            "auc": r6(auc)}


def measures(con):
    """Every measure for each (a, scope, population) of table `ev`."""
    con.sql("""create or replace temp table ev3 as
      with e2 as (select *, strftime(wk, '%Y-%m-%d') as scope from ev
                  union all select *, 'overall' from ev)
      select *, 'published' as pop from e2 where published union all select *, 'all' from e2""")
    out = {}
    for row in con.sql("""select a, scope, pop, count(*) n, avg((p - y) ^ 2) brier,
        avg((ref - y) ^ 2) brier_ref, -avg(y * ln(p) + (1 - y) * ln(1 - p)) log_loss,
        avg(filled) fill_rate, avg(y) profit_rate, avg(y) filter (where filled = 1) win_rate_filled,
        avg(abs(realised_gp - promised_gp)) promise_mae,
        median(realised_gp / promised_gp) median_realised_over_promised,
        null precision_at_10, count(*) filter (where published and idea_rank <= 10) n_top10,
        min(snapshot_at) first_hour, max(snapshot_at) last_hour, avg(ref) ref_rate
        from ev3 group by all""").fetchall():
        a, scope, pop, n, brier, bref, *rest = row
        d = {"n": n, "brier": r6(brier), "brier_ref": r6(bref), "brier_skill": r6(1 - brier / bref)}
        for k, v in zip(["log_loss", "fill_rate", "profit_rate", "win_rate_filled", "promise_mae",
                         "median_realised_over_promised", "precision_at_10"], rest[:7]):
            d[k] = r6(v)
        d["n_top10"], d["first_hour"], d["last_hour"] = rest[7], str(rest[8]), str(rest[9])
        d["ref_rate_mean"] = r6(rest[10])
        out.setdefault(a, {}).setdefault(scope, {})[pop] = d
    for a, scope, pop, prec in con.sql("""select a, scope, pop, avg(hit) from (
        select a, scope, pop, avg(y) as hit from ev3 where published and idea_rank <= 10
        group by a, scope, pop, snapshot_at) group by all""").fetchall():
        out[a][scope][pop]["precision_at_10"] = r6(prec)  # the mean of each hour's share
    rows = {}
    for a, scope, pop, p, c, s in con.sql("""select a, scope, pop, p, count(*), sum(y) from ev3
        group by all order by a, scope, pop, p""").fetchall():
        rows.setdefault((a, scope, pop), []).append((p, c, s))
    for (a, scope, pop), r in rows.items():
        d = out[a][scope][pop]
        d.update(murphy_auc(r))
        assert abs(d["reliability"] - d["resolution"] + d["uncertainty"] - d["brier"]) < 1e-5
    for a, scope, pop, band, n, mp, obs, pf, ppf in con.sql("""select a, scope, pop,
        least(floor(p * 10), 9)::int band, count(*), avg(p), avg(y), avg(filled),
        avg(y) filter (where filled = 1) from ev3 group by all order by band""").fetchall():
        out[a][scope][pop].setdefault("bands", []).append({
            "band": f"{band / 10:.1f}-{(band + 1) / 10:.1f}", "n": n, "mean_p": r6(mp),
            "observed": r6(obs), "p_fill": r6(pf), "p_profit_given_fill": r6(ppf)})
    return out


def band_rule(bands):
    """Rule 2: every band with n of at least 200 has mean p within 5 points of its observed rate."""
    big = [b for b in bands if b["n"] >= 200]
    return all(abs(b["mean_p"] - b["observed"]) <= 0.05 for b in big), len(big)


def params(con, a: int, end: datetime):
    """Live parameters at the data's end: the map from the 21 days before it, the group rates
    (each item placed by its latest idea), and per band of p the hit rate and the 10th percentile
    of realised over promised (no fill counts as 0)."""
    blocks, ybar, n, span = fit(con, a, end - timedelta(days=CAL_DAYS), end)
    lo_first = blocks[0][0]
    con.sql("create or replace temp table m (lo double, p double)")
    con.executemany("insert into m values (?, ?)", [(b[0], clip(b[2] / b[3])) for b in blocks])
    window = f"published and horizon < {ts(end)} and snapshot_at >= {ts(end)} - interval {CAL_DAYS} day"
    bands = [{"band": f"{b / 10:.1f}-{(b + 1) / 10:.1f}", "n": c, "observed": r6(o), "p10_realised_over_promised": r6(q)}
             for b, c, o, q in con.sql(f"""
      with x as (select i.y, i.realised_gp / i.promised_gp as ratio,
          coalesce(m.p, (select p from m where lo = {lo_first})) as p
        from (select * from ideas where {window}) i asof left join m on i.p0_{a} >= m.lo)
      select least(floor(p * 10), 9)::int b, count(*), avg(y), quantile_cont(ratio, 0.1)
      from x group by 1 order by 1""").fetchall()]
    groups = [{"group": g, "items": c, "n": nn, "k": kk, "rate": r6(rt)} for g, c, nn, kk, rt in con.sql(f"""
      with last as (select item_id, arg_max(one_coin, snapshot_at) oc, arg_max(members, snapshot_at) mem
          from base group by 1)
      select st.grade || '|' || case when oc then 'one-coin' else 'wider' end || '|'
          || case when mem then 'members' else 'f2p' end g,
        count(*), sum(n), sum(k), sum(k) / nullif(sum(n), 0)
      from st join last using (item_id) where st.h = {ts(end)} group by 1 order by 1""").fetchall()]
    m_all = con.sql(f"select m_all from allr where h = {ts(end)}").fetchone()[0]
    return {
        "registration": "prediction-baseline-v1",
        "data_end": str(end),
        "alpha": a,
        "record_days": paper.GRADE_DAYS,
        "calibration_days": CAL_DAYS,
        "clip": CLIP,
        "map": {"fitted_on": n, "pooled_rate": r6(ybar), "span_days": r6(span / timedelta(days=1)),
                "rule": "p = the block with the largest lo at or below p0; the first block below it",
                "blocks": [{"lo": b[0], "hi": b[1], "n": b[3], "p": r6(clip(b[2] / b[3]))} for b in blocks]},
        "pooled_rate_all_records": r6(m_all),
        "groups": groups,
        "bands": bands,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--eval-start")
    ap.add_argument("--eval-end")
    ap.add_argument("--alpha", type=int)
    ap.add_argument("--params-out", type=Path)
    args = ap.parse_args()
    test = args.eval_start is not None
    if test and (args.eval_end is None or args.alpha is None):
        ap.error("test mode needs --eval-start, --eval-end and --alpha")
    t0 = time.monotonic()
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    files = {}
    for name in INPUTS:
        path = args.data / name
        if path.exists():
            files[name] = {"sha256": sha256(path), "rows": pq.ParquetFile(path).metadata.num_rows}
            print(f"{name}: {files[name]['rows']:,} rows, sha256 {files[name]['sha256']}")
    end = load(con, args.data, test)
    alphas = (args.alpha,) if test else ALPHAS
    check(con, end, alphas[0])
    used = con.sql("""select count(*), count(*) filter (where published), min(snapshot_at),
      max(snapshot_at), max(horizon) from ideas""").fetchone()
    print(f"ideas used: {used[0]:,} ({used[1]:,} published), hours {used[2]} to {used[3]}; data end {end}")

    if test:
        lo, hi = datetime.fromisoformat(args.eval_start), datetime.fromisoformat(args.eval_end)
    else:
        lo, hi = con.sql("select min(snapshot_at) from ideas").fetchone()[0], end
    span = f"snapshot_at >= {ts(lo)} and snapshot_at < {ts(hi)}"
    weeks = [r[0] for r in con.sql(f"""select distinct date_trunc('week', snapshot_at) from ideas
      where {span} order by 1""").fetchall()]
    con.sql("create table maps (a int, wk timestamptz, lo double, p double, first boolean)")
    con.sql("create table refs (a int, wk timestamptz, ref double)")
    week_info = {}
    for wk in weeks:
        for a in alphas:
            got = fit(con, a, wk - timedelta(days=CAL_DAYS), wk)
            if got is None or got[3] < MIN_CAL_SPAN:
                week_info[wk] = {"evaluated": False, "calibration_span_days": r6(got[3] / timedelta(days=1)) if got else 0}
                break
            blocks, ybar, n, cal_span = got
            con.executemany("insert into maps values (?, ?, ?, ?, ?)",
                            [(a, wk, b[0], clip(b[2] / b[3]), i == 0) for i, b in enumerate(blocks)])
            con.execute("insert into refs values (?, ?, ?)", (a, wk, ybar))
            week_info.setdefault(wk, {"evaluated": True, "calibration_span_days": r6(cal_span / timedelta(days=1)),
                                      "calibration_ideas": n, "blocks": {}})["blocks"][a] = len(blocks)
    evaluated = [wk for wk in weeks if week_info[wk]["evaluated"]]
    print("weeks:", ", ".join(f"{wk:%d %b}{'' if week_info[wk]['evaluated'] else ' (not evaluable)'}" for wk in weeks))
    union = " union all ".join(f"select {a} as a, *, p0_{a} as p0 from ideas" for a in alphas)
    con.sql(f"""create table ev as
      with x as (select *, date_trunc('week', snapshot_at) as wk from ({union}) where {span})
      select x.*, least(greatest(coalesce(m.p, f.p), {CLIP[0]}), {CLIP[1]}) as p, r.ref
      from x join refs r using (a, wk)
      join (select a, wk, p from maps where first) f using (a, wk)
      asof left join maps m on m.a = x.a and m.wk = x.wk and x.p0 >= m.lo""")
    assert con.sql("select count(*) from ev where p is null or p0 is null").fetchone()[0] == 0
    res = measures(con)

    pub = lambda a, s: res[a][s]["published"]  # noqa: E731
    wk_keys = [f"{wk:%Y-%m-%d}" for wk in evaluated]
    if test:
        chosen = args.alpha
    else:
        chosen = min(alphas, key=lambda a: (pub(a, "overall")["brier"], a))
    skill_ok = {k: pub(chosen, k)["brier_skill"] > 0 for k in wk_keys}
    bands_ok, n_big = band_rule(pub(chosen, "overall")["bands"])
    report = {
        "registration": "docs/registrations/prediction-baseline-v1.md (commit 4d17af7)",
        "mode": "test" if test else "development",
        "inputs": files,
        "ideas_used": {"ideas": used[0], "published": used[1], "first_hour": str(used[2]),
                       "last_hour": str(used[3])},
        "data_end": str(end),
        "eval_window": [str(lo), str(hi)],
        "alphas": list(alphas),
        "chosen_alpha": chosen,
        "weeks": {f"{wk:%Y-%m-%d}": week_info[wk] for wk in weeks},
        "display_rule": {
            "skill_above_0_by_week": skill_ok,
            "skill_above_0_every_week": all(skill_ok.values()),
            "skill_above_0_overall": pub(chosen, "overall")["brier_skill"] > 0,
            "bands_within_5_points": bands_ok,
            "bands_with_n_200": n_big,
        },
        "results": {str(a): res[a] for a in alphas},
    }
    if not test and len(wk_keys) > 1:  # the same choice with the first development week left out
        rest = wk_keys[1:]
        con.sql(f"""create or replace temp table rest as select a, avg((p - y) ^ 2) b from ev
          where published and strftime(wk, '%Y-%m-%d') in ({", ".join(f"'{k}'" for k in rest)})
          group by 1""")
        by_a = dict(con.sql("select a, b from rest").fetchall())
        alt = min(alphas, key=lambda a: (by_a[a], a))
        report["without_first_week"] = {
            "weeks": rest, "brier_by_alpha": {str(a): r6(by_a[a]) for a in alphas}, "chosen_alpha": alt,
            "skill_above_0_every_week": all(pub(alt, k)["brier_skill"] > 0 for k in rest)}
    pred = args.out.with_name(args.out.stem + "_predictions.parquet")
    con.sql(f"""copy (select item_id, snapshot_at, published, idea_rank, p0, p, y, grp as "group"
      from ev where a = {chosen} order by snapshot_at, item_id) to '{pred}' (format parquet)""")
    if args.params_out:
        args.params_out.write_text(json.dumps(params(con, chosen, end), indent=1) + "\n")
    report["runtime_seconds"] = round(time.monotonic() - t0, 1)
    args.out.write_text(json.dumps(report, indent=1, default=str) + "\n")

    print(f"\nchosen a = {chosen}" + ("" if test else " (lowest Brier over the development weeks, published)"))
    print("a     " + "  ".join(f"{a:>8}" for a in alphas))
    print("Brier " + "  ".join(f"{pub(a, 'overall')['brier']:8.5f}" for a in alphas))
    print("\nweek        n_pub    Brier  skill    AUC   logloss  prec@10  fill  profit  all:Brier  all:skill")
    for k in wk_keys + ["overall"]:
        d, al = pub(chosen, k), res[chosen][k]["all"]
        print(f"{k:10} {d['n']:7,} {d['brier']:8.4f} {d['brier_skill']:6.3f} {d['auc']:6.3f} {d['log_loss']:8.4f}"
              f" {d['precision_at_10']:8.3f} {d['fill_rate']:5.3f} {d['profit_rate']:6.3f}"
              f" {al['brier']:10.4f} {al['brier_skill']:10.3f}")
    print("\nreliability, published, overall:  band  n  mean p  observed  P(fill)  P(profit|fill)")
    for b in pub(chosen, "overall")["bands"]:
        print(f"  {b['band']}  {b['n']:7,}  {b['mean_p']:.3f}  {b['observed']:.3f}  {b['p_fill']:.3f}"
              f"  {b['p_profit_given_fill']}")
    print("\ndisplay rule:", json.dumps(report["display_rule"]))
    if "without_first_week" in report:
        print("without the first week:", json.dumps(report["without_first_week"]))
    print(f"wrote {args.out}, {pred}" + (f", {args.params_out}" if args.params_out else ""))
    print(f"runtime {report['runtime_seconds']} s")


if __name__ == "__main__":
    main()
