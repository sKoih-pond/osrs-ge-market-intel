"""Candidate table for tuning the manual-trade sheet (docs/evidence/picks_tuning.md): one row per
Data grade A idea on a rated item, per hour, with features known at that hour and its outcome
under seven readings (paper-v1; matched first; an hour late; an hour late and one coin lower;
half and quarter size; half size matched first). Read only, local cache only.

Run from the repository root after `ge-intel paper pull` and `ge-intel paper score`:
  .venv/bin/python docs/research/probes/picks_candidates.py data/cache data/tune 2026-11-27T00:00:00+00:00
It writes <out>/cand_tune.parquet (hours up to a day before the holdout start) and
<out>/cand_hold.parquet (hours from it). Both stay out of git (CC BY-NC-SA, ADR-0013).
"""

import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import dataclasses

import duckdb

from ge_intel import paper
from ge_intel.policies import CASUAL_V1

cache, out, hold = Path(sys.argv[1]), Path(sys.argv[2]), datetime.fromisoformat(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
t = time.time()
con = paper.connect_cache(cache)
con.sql("set threads = 8")
con.sql(f"create table scored as select * from read_parquet('{cache}/paper_scored.parquet')")
end = paper.data_end(con)
first, last = con.sql("select min(snapshot_at), max(snapshot_at) from scored").fetchone()
start = first + timedelta(days=14)
hours = [r[0] for r in con.sql(
    f"select distinct snapshot_at from scored where snapshot_at >= timestamptz '{start.isoformat()}' "
    "order by 1").fetchall()]
print("data_end", end, "hours", len(hours), hours[0], hours[-1], flush=True)

# --- record features at each hour (same window and rules as grade_sql, plus extras) ----------
con.sql("""create table rec (snapshot_at timestamptz, item_id integer, ideas_scored bigint,
  ideas_filled bigint, wins bigint, losses bigint, realised bigint, promised bigint,
  capture double, execution_grade varchar, worst bigint, loss_sum bigint, win_sum bigint,
  forced_share double, nofill_rate double, r7 bigint, p7 bigint, rprev bigint, pprev bigint,
  r3 bigint, losses7 bigint, days_active bigint, losing_days bigint, min_day bigint,
  sd_day double, last_outcome_gp bigint)""")
for i, h in enumerate(hours):
    H = f"timestamptz '{h.isoformat()}'"
    con.sql(f"""insert into rec
    with w as (
        select * from scored
        where not not_flippable and horizon <= {H} and snapshot_at >= {H} - interval 14 day
          and item_id in (select item_id from scored where snapshot_at = {H} and data_grade = 'A')
    ),
    r as (
        select item_id,
            count(*) ideas_scored,
            count(*) filter (where bought_qty > 0) ideas_filled,
            count(*) filter (where outcome = 'win') wins,
            count(*) filter (where outcome = 'loss') losses,
            sum(realised_gp) realised,
            sum(promised_gp) promised,
            min(realised_gp) filter (where bought_qty > 0) worst,
            coalesce(sum(realised_gp) filter (where outcome = 'loss'), 0) loss_sum,
            coalesce(sum(realised_gp) filter (where outcome = 'win'), 0) win_sum,
            avg(forced_qty::double / bought_qty) filter (where bought_qty > 0) forced_share,
            count(*) filter (where bought_qty = 0)::double / count(*) nofill_rate,
            coalesce(sum(realised_gp) filter (where snapshot_at >= {H} - interval 7 day), 0) r7,
            coalesce(sum(promised_gp) filter (where snapshot_at >= {H} - interval 7 day), 0) p7,
            coalesce(sum(realised_gp) filter (where snapshot_at < {H} - interval 7 day), 0) rprev,
            coalesce(sum(promised_gp) filter (where snapshot_at < {H} - interval 7 day), 0) pprev,
            coalesce(sum(realised_gp) filter (where snapshot_at >= {H} - interval 3 day), 0) r3,
            count(*) filter (where outcome = 'loss' and snapshot_at >= {H} - interval 7 day) losses7,
            arg_max(realised_gp, snapshot_at) last_outcome_gp
        from w group by item_id
    ),
    d as (
        select item_id, count(*) days_active, count(*) filter (where g < 0) losing_days,
            min(g) min_day, stddev_samp(g) sd_day
        from (select item_id, cast(snapshot_at as date) dd, sum(realised_gp) g from w group by 1, 2)
        group by 1
    )
    select {H}, r.item_id, ideas_scored, ideas_filled, wins, losses, realised, promised,
        round(realised / nullif(promised, 0), 3) capture,
        case when ideas_filled < {paper.GRADE_MIN_FILLED} then null
             when realised <= 0 then 'C'
             when realised >= {paper.GRADE_A_CAPTURE} * promised then 'A' else 'B' end,
        worst, loss_sum, win_sum, forced_share, nofill_rate, r7, p7, rprev, pprev, r3, losses7,
        days_active, losing_days, min_day, sd_day, last_outcome_gp
    from r join d using (item_id)""")
    if i % 100 == 0:
        print("rec", i, h, round(time.time() - t), flush=True)

# --- price features known at each hour (buckets strictly before it) -------------------------
con.sql("""create table hv as select item_id, date_trunc('hour', bucket_start) hour_start,
    sum(avg_low_price * low_volume) filter (where avg_low_price is not null) low_pv,
    coalesce(sum(low_volume) filter (where avg_low_price is not null), 0) low_v,
    sum(avg_high_price * high_volume) filter (where avg_high_price is not null) high_pv,
    coalesce(sum(high_volume) filter (where avg_high_price is not null), 0) high_v
  from prices group by 1, 2""")
con.sql("""create table hf as
  with b as (select *, ln(low_pv / nullif(low_v, 0)) - lag(ln(low_pv / nullif(low_v, 0)))
               over (partition by item_id order by hour_start) as r1 from hv)
  select item_id, hour_start + interval 1 hour as at_hour,
    sum(low_pv) over w6 / nullif(sum(low_v) over w6, 0) low_vwap_6h,
    sum(low_pv) over w24 / nullif(sum(low_v) over w24, 0) low_vwap_24h,
    sum(low_pv) over w168 / nullif(sum(low_v) over w168, 0) low_vwap_7d,
    sum(high_pv) over w24 / nullif(sum(high_v) over w24, 0) high_vwap_24h,
    sum(high_pv) over w168 / nullif(sum(high_v) over w168, 0) high_vwap_7d,
    sum(low_v) over w24 low_vol_24h,
    sum(high_v) over w24 high_vol_24h,
    stddev_samp(r1) over w24 vol_24h,
    stddev_samp(r1) over w168 vol_7d
  from b
  window w6 as (partition by item_id order by hour_start range between interval 5 hour preceding and current row),
         w24 as (partition by item_id order by hour_start range between interval 23 hour preceding and current row),
         w168 as (partition by item_id order by hour_start range between interval 167 hour preceding and current row)""")
print("price features", round(time.time() - t), flush=True)

# --- candidates -----------------------------------------------------------------------------
con.sql("""create table cand as
  select s.snapshot_at, s.item_id, s.name, s.members, s.buy_price, s.sell_price,
    s.feasible_quantity, s.promised_gp as net_gp, s.tax_exempt, s.idea_rank, s.published,
    s.sell_price - s.buy_price = 1 as probe,
    m.net_margin, m.buy_limit, m.quantity_limited_by, m.instant_buy_volume_1h,
    m.instant_sell_volume_1h, m.instant_sell_volume_entry, m.price_deviation_pct,
    m.minutes_since_trade,
    r.* exclude (snapshot_at, item_id),
    ln(f.low_vwap_6h / f.low_vwap_24h) ret_6h_24h,
    ln(f.low_vwap_24h / f.low_vwap_7d) ret_24h_7d,
    ln(s.buy_price / f.low_vwap_24h) ret_buy_24h,
    ln(f.high_vwap_24h / f.high_vwap_7d) hret_24h_7d,
    f.vol_24h, f.vol_7d, f.low_vol_24h, f.high_vol_24h,
    s.feasible_quantity::double / nullif(f.high_vol_24h, 0) qty_over_highvol24,
    (s.sell_price - s.buy_price)::double / s.buy_price spread_pct,
    s.buy_price * s.feasible_quantity as total_cost,
    s.bought_qty, s.sold_qty, s.forced_qty, s.forced_price, s.realised_gp, s.outcome
  from scored s
  join ideas m using (snapshot_at, item_id)
  join rec r using (snapshot_at, item_id)
  left join hf f on f.item_id = s.item_id and f.at_hour = s.snapshot_at
  where not s.not_flippable and s.data_grade = 'A' and r.ideas_filled >= 30""")
print("cand", con.sql("select count(*) from cand").fetchone(), round(time.time() - t), flush=True)

# --- outcome variants: re-score the candidates ------------------------------------------------
con.sql("create view cand_ideas as select m.* from ideas m join cand c using (snapshot_at, item_id)")
con.sql("""create view cand_ideas_shade as select m.* replace (m.buy_price - 1 as buy_price,
    m.sell_price - 1 as sell_price) from ideas m join cand c using (snapshot_at, item_id)""")
for k, d in (("half", 2), ("quarter", 4)):
    con.sql(f"""create view cand_ideas_{k} as select m.* replace (greatest(1, m.feasible_quantity // {d})
        as feasible_quantity) from ideas m join cand c using (snapshot_at, item_id)""")
con.sql("create view publishes_d as select snapshot_at, published_at + interval 1 hour as "
        "published_at from publishes")


def sub(sql, old, new):
    assert sql.count(old) == 1, (old, sql.count(old))
    return sql.replace(old, new)


def rescore(view, share=CASUAL_V1.queue_share, strict=False, delay=False):
    pol = dataclasses.replace(CASUAL_V1, queue_share=share)
    sql = sub(paper.score_sql(pol, end), "from ideas i", f"from {view} i")
    if strict:
        sql = sub(sql, "p.avg_low_price <= s.buy_price", "p.avg_low_price < s.buy_price")
        sql = sub(sql, "p.avg_high_price >= h.sell_price", "p.avg_high_price > h.sell_price")
    if delay:
        sql = sub(sql, "left join publishes u", "left join publishes_d u")
        sql = sub(sql, "interval 2700 second", "interval 6300 second")
    return sql


variants = {
    "base": rescore("cand_ideas"),
    "mf": rescore("cand_ideas", share=1.0, strict=True),
    "delay": rescore("cand_ideas", delay=True),
    "shade_delay": rescore("cand_ideas_shade", delay=True),
    "half": rescore("cand_ideas_half"),
    "quarter": rescore("cand_ideas_quarter"),
    "half_mf": rescore("cand_ideas_half", share=1.0, strict=True),
}
for k, sql in variants.items():
    con.sql(f"create table v_{k} as select snapshot_at, item_id, realised_gp as gp_{k}, "
            f"bought_qty as bought_{k}, forced_qty as forced_{k}, horizon as horizon_{k} from ({sql})")
    print("variant", k, con.sql(f"select count(*) from v_{k}").fetchone(), round(time.time() - t),
          flush=True)

bad = con.sql("""select count(*) from cand c join v_base v using (snapshot_at, item_id)
                 where c.realised_gp is distinct from v.gp_base""").fetchone()[0]
missing = con.sql("select count(*) from cand c anti join v_base v using (snapshot_at, item_id)").fetchone()[0]
print("self-check: base rescore differs on", bad, "rows; missing", missing, flush=True)
assert bad == 0

con.sql("""create table cand_full as select c.*, m.gp_mf, m.bought_mf, d.gp_delay,
    s.gp_shade_delay, d.horizon_delay, h.gp_half, q.gp_quarter, hm.gp_half_mf
  from cand c
  left join v_mf m using (snapshot_at, item_id)
  left join v_delay d using (snapshot_at, item_id)
  left join v_shade_delay s using (snapshot_at, item_id)
  left join v_half h using (snapshot_at, item_id)
  left join v_quarter q using (snapshot_at, item_id)
  left join v_half_mf hm using (snapshot_at, item_id)""")
emb = hold - timedelta(days=1)
con.sql(f"copy (select * from cand_full where snapshot_at < timestamptz '{emb.isoformat()}' "
        f"order by snapshot_at, item_id) to '{out}/cand_tune.parquet' (format parquet)")
con.sql(f"copy (select * from cand_full where snapshot_at >= timestamptz '{hold.isoformat()}' "
        f"order by snapshot_at, item_id) to '{out}/cand_hold.parquet' (format parquet)")
for f in ("cand_tune", "cand_hold"):
    print(f, con.sql(f"select count(*), min(snapshot_at), max(snapshot_at), count(*) filter "
                     f"(where gp_delay is null) from read_parquet('{out}/{f}.parquet')").fetchone())
print("done", round(time.time() - t))
