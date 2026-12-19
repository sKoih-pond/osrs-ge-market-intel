"""Evaluate manual-trade sheet rules on a candidate file from picks_candidates.py. Read only.

A rule is a dict:
  name           label
  filter         SQL boolean over candidate columns (which ideas may be picked)
  score          SQL expression; picks are ranked by it, highest first (ties: item_id)
  members_slots  non-probe members picks per hour (picks-v1: 4)
  f2p_slots      non-probe free-to-play picks per hour (picks-v1: 2)
  size           must be 1 (the default). The candidate table also holds half and quarter-size
                 outcomes (gp_half, gp_quarter, gp_half_mf), but not their late readings.

Rules see only the columns known at the hour (ALLOWED); outcome columns are joined back after the
picks are made, and rule SQL cannot read files.

The sheet is the non-probe picks of one hour; probes (sell = buy + 1) are reported apart.

usage: .venv/bin/python docs/research/probes/picks_rules.py <cand.parquet> [rules.json] [first last]
prints one JSON object per rule; the first rule is the baseline every other is compared with.
`first` and `last` (optional, ISO hours, both included) keep only the candidates of those hours and
count every clock hour between them; without them the file's own first and last hours are used.
"""

import json
import random
import sys

import duckdb

BASELINE = {
    "name": "picks-v1",
    "filter": "execution_grade = 'A' and ideas_filled >= 100 and wins >= 0.9 * ideas_filled",
    "score": "round(net_gp * capture)",
    "members_slots": 4,
    "f2p_slots": 2,
}
READINGS = ("gp", "gp_mf", "gp_delay", "gp_shade_delay")


ALLOWED = (
    "snapshot_at item_id name members buy_price sell_price feasible_quantity net_gp tax_exempt "
    "idea_rank probe net_margin buy_limit quantity_limited_by instant_buy_volume_1h "
    "instant_sell_volume_1h instant_sell_volume_entry price_deviation_pct minutes_since_trade "
    "ideas_scored ideas_filled wins losses realised promised capture execution_grade worst "
    "loss_sum win_sum forced_share nofill_rate r7 p7 rprev pprev r3 losses7 days_active "
    "losing_days min_day sd_day last_outcome_gp ret_6h_24h ret_24h_7d ret_buy_24h hret_24h_7d "
    "vol_24h vol_7d low_vol_24h high_vol_24h qty_over_highvol24 spread_pct total_cost"
).split()
FORBIDDEN = (
    "bought_qty sold_qty forced_qty forced_price realised_gp outcome published gp_mf bought_mf "
    "gp_delay gp_shade_delay horizon_delay gp_half gp_quarter gp_half_mf"
).split()
HOURS = {}


def connect(path, first=None, last=None):
    """Rules see only the columns known at the hour (view `feat`); outcomes are joined back after
    the picks are made, and file access is switched off before any rule SQL runs. GP per hour
    counts every clock hour from the first to the last candidate hour (or of the window given), a
    sheetless hour as 0."""
    from datetime import timedelta

    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.sql(f"create table cand as select * from read_parquet('{path}')")
    if first is not None:
        con.sql(f"delete from cand where snapshot_at < timestamptz '{first}' "
                f"or snapshot_at > timestamptz '{last}'")
    con.sql(f"create view feat as select {', '.join(ALLOWED)} from cand")
    lo, hi = con.sql("select min(snapshot_at), max(snapshot_at) from cand").fetchone()
    if first is not None:
        lo, hi = con.sql(f"select timestamptz '{first}', timestamptz '{last}'").fetchone()
    hours, h = [], lo
    while h <= hi:
        hours.append(h)
        h += timedelta(hours=1)
    HOURS[id(con)] = hours
    con.sql("set enable_external_access = false")
    return con


def check(rule):
    import re

    text = " ".join(str(rule.get(k, "")) for k in ("filter", "score", "size"))
    bad = [c for c in FORBIDDEN if re.search(rf"\b{c}\b", text)]
    if bad:
        raise ValueError(f"rule {rule['name']} reads outcome columns {bad}")
    if str(rule.get("size", "1")).strip() not in ("1", "1.0"):
        raise ValueError("this run scores full-size picks only")


def picks(con, rule):
    check(rule)
    sql = f"""
    with c as (select * from feat where ({rule['filter']})),
    r as (select *, row_number() over (partition by snapshot_at, probe, members
                                       order by ({rule['score']}) desc nulls last, item_id) slot
          from c),
    p as (select snapshot_at, item_id from r
          where (probe and slot = 1)
             or (not probe and members and slot <= {rule['members_slots']})
             or (not probe and not members and slot <= {rule['f2p_slots']}))
    select k.snapshot_at, cast(k.snapshot_at as date) as d, k.item_id, k.name, k.members, k.probe,
        1.0 as sz, k.realised_gp as gp, k.gp_mf, k.gp_delay, k.gp_shade_delay,
        k.bought_qty * k.buy_price as capital, k.bought_qty, k.outcome
    from p join cand k using (snapshot_at, item_id)"""
    return con.sql(sql).to_arrow_table().to_pylist()


def hourly(con, rows, field, probe=False):
    hours = HOURS[id(con)]
    g = {h: 0 for h in hours}
    n = {h: 0 for h in hours}
    for r in rows:
        if r["probe"] == probe and r[field] is not None:
            g[r["snapshot_at"]] += r[field]
            n[r["snapshot_at"]] += 1
    return hours, g, n


def boot_ci(days_of, values_by_day, reps=2000, seed=7):
    rnd = random.Random(seed)
    days = list(days_of)
    stats = []
    for _ in range(reps):
        tot = cnt = 0
        for _ in days:
            d = days[rnd.randrange(len(days))]
            s, c = values_by_day[d]
            tot += s
            cnt += c
        stats.append(tot / cnt)
    stats.sort()
    return round(stats[int(0.05 * reps)]), round(stats[int(0.95 * reps)])


def metrics(con, rule):
    rows = picks(con, rule)
    hours, g, n = hourly(con, rows, "gp")
    nonempty = [g[h] for h in hours if n[h]]
    srt = sorted(nonempty)
    k = max(1, len(srt) // 20)
    by_day = {}
    for h in hours:
        d = h.date()
        s, c = by_day.get(d, (0, 0))
        by_day[d] = (s + g[h], c + 1)
    np_rows = [r for r in rows if not r["probe"]]
    filled = [r for r in np_rows if r["bought_qty"]]
    items = {}
    for r in np_rows:
        items[r["name"]] = items.get(r["name"], 0) + 1
    out = {
        "name": rule["name"],
        "hours": len(hours),
        "hours_with_sheet": len(nonempty),
        "picks": len(np_rows),
        "gp_per_hour": round(sum(g.values()) / len(hours)),
        "gp_per_hour_ci90_dayblock": boot_ci(by_day.keys(), by_day),
        "sheet_mean": round(sum(nonempty) / len(nonempty)) if nonempty else None,
        "sheet_median": srt[len(srt) // 2] if srt else None,
        "sheet_loss_share": round(sum(1 for x in nonempty if x < 0) / len(nonempty), 3)
        if nonempty else None,
        "sheet_cvar5": round(sum(srt[:k]) / k) if srt else None,
        "worst_sheet": srt[0] if srt else None,
        "losing_days": sum(1 for s, _ in by_day.values() if s < 0),
        "days": len(by_day),
        "pick_win_rate": round(sum(1 for r in filled if r["outcome"] == "win") / len(filled), 3)
        if filled else None,
        "pick_nofill_rate": round(1 - len(filled) / len(np_rows), 3) if np_rows else None,
        "pick_mean_gp": round(sum(r["gp"] for r in np_rows) / len(np_rows)) if np_rows else None,
        "pick_worst_gp": min((r["gp"] for r in np_rows), default=None),
        "loss_gp_total": sum(r["gp"] for r in np_rows if r["gp"] < 0),
        "win_gp_total": sum(r["gp"] for r in np_rows if r["gp"] > 0),
        "capital_mean_per_pick": round(sum(r["capital"] for r in filled) / len(filled))
        if filled else None,
        "return_on_capital": round(sum(r["gp"] for r in np_rows) / sum(r["capital"] for r in filled), 4)
        if filled and sum(r["capital"] for r in filled) else None,
        "distinct_items": len(items),
        "top_item_share": round(max(items.values()) / len(np_rows), 3) if items else None,
    }
    for f in READINGS[1:]:
        _, gf, _ = hourly(con, rows, f)
        miss = sum(1 for r in np_rows if r[f] is None)
        out[f"{f}_per_hour"] = round(sum(gf.values()) / len(hours))
        out[f"{f}_missing_picks"] = miss
    ph, pg, pn = hourly(con, rows, "gp", probe=True)
    pr = [r for r in rows if r["probe"]]
    out["probe_picks"] = len(pr)
    out["probe_gp_per_hour"] = round(sum(pg.values()) / len(ph))
    out["probe_worst_gp"] = min((r["gp"] for r in pr), default=None)
    out["_g"] = g
    return out


def compare(a, b, reps=2000, seed=11):
    """Paired day-block bootstrap of b's gp_per_hour minus a's."""
    hours = sorted(a["_g"])
    by_day = {}
    for h in hours:
        d = h.date()
        s, c = by_day.get(d, (0, 0))
        by_day[d] = (s + b["_g"][h] - a["_g"][h], c + 1)
    rnd = random.Random(seed)
    days = list(by_day)
    stats = []
    for _ in range(reps):
        tot = cnt = 0
        for _ in days:
            s, c = by_day[days[rnd.randrange(len(days))]]
            tot += s
            cnt += c
        stats.append(tot / cnt)
    stats.sort()
    point = sum(s for s, _ in by_day.values()) / sum(c for _, c in by_day.values())
    return {
        "diff_gp_per_hour": round(point),
        "diff_ci90_dayblock": (round(stats[int(0.05 * reps)]), round(stats[int(0.95 * reps)])),
        "share_of_resamples_better": round(sum(1 for x in stats if x > 0) / reps, 3),
        "days_better": sum(1 for s, _ in by_day.values() if s > 0),
        "days_worse": sum(1 for s, _ in by_day.values() if s < 0),
    }


def main():
    con = connect(sys.argv[1], *sys.argv[3:5]) if len(sys.argv) > 4 else connect(sys.argv[1])
    rules = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else []
    if not rules or rules[0].get("name") != BASELINE["name"]:
        rules = [BASELINE] + rules
    base = metrics(con, rules[0])
    res = [base]
    for r in rules[1:]:
        m = metrics(con, r)
        m["vs_baseline"] = compare(base, m)
        res.append(m)
    for m in res:
        m.pop("_g")
        print(json.dumps(m, default=str))


if __name__ == "__main__":
    main()
