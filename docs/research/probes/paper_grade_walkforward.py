"""Walk-forward check of exec-grade-v1: grade each item at 00:00 UTC each day from its embargoed
14-day record, then score that day's ideas by the grade they carried.

Run from the repository root after `ge-intel paper pull` and `ge-intel paper score`:
  .venv/bin/python docs/research/probes/paper_grade_walkforward.py data/cache
"""
import sys
from datetime import datetime, timedelta, UTC
from pathlib import Path
import duckdb
from ge_intel import paper
cache = Path(sys.argv[1])
con = duckdb.connect(); con.sql("set TimeZone='UTC'")
con.sql(f"create view scored as select * from read_parquet('{cache}/paper_scored.parquet')")
parts = []
day = datetime(2026, 11, 3, tzinfo=UTC)
while day < datetime(2026, 12, 4, tzinfo=UTC):
    con.sql(f"create or replace temp table g_{day:%Y%m%d} as " + paper.grade_sql(day))
    parts.append(f"select * from g_{day:%Y%m%d}")
    day += timedelta(days=1)
con.sql("create table grades as " + " union all ".join(parts))
con.sql("""create table t as select s.*, coalesce(g.execution_grade, 'unrated') eg
  from scored s left join grades g on g.item_id = s.item_id and g.graded_at = date_trunc('day', s.snapshot_at)
  where s.snapshot_at >= '2026-11-03' and s.snapshot_at < '2026-12-04' and not s.not_flippable""")
print("ALL ideas 3 Nov - 3 Dec by grade carried")
con.sql("""select eg, count(*) ideas, count(distinct item_id) items, count(*) filter (where bought_qty>0) filled,
  round(count(*) filter (where outcome='win') / count(*) filter (where bought_qty>0), 3) win_of_filled,
  median(realised_gp) filter (where bought_qty>0)::bigint med_filled, quantile_cont(realised_gp, 0.05) filter (where bought_qty>0)::bigint p05,
  min(realised_gp) worst, sum(realised_gp) realised, sum(promised_gp) promised, round(sum(realised_gp)/sum(promised_gp),3) capture
  from t group by 1 order by 1""").show(max_width=250)
print("PUBLISHED ideas only")
con.sql("""select eg, count(*) ideas, count(distinct item_id) items, count(*) filter (where bought_qty>0) filled,
  round(count(*) filter (where outcome='win') / count(*) filter (where bought_qty>0), 3) win_of_filled,
  median(realised_gp) filter (where bought_qty>0)::bigint med_filled, quantile_cont(realised_gp, 0.05) filter (where bought_qty>0)::bigint p05,
  min(realised_gp) worst, sum(realised_gp) realised, sum(promised_gp) promised, round(sum(realised_gp)/sum(promised_gp),3) capture
  from t where published group by 1 order by 1""").show(max_width=250)
print("Grade A items: per-item test result (items with >=10 ideas)")
con.sql("""with x as (select item_id, count(*) n, sum(realised_gp) r from t where eg='A' group by 1 having count(*)>=10)
  select count(*) items, count(*) filter (where r>0) profitable, count(*) filter (where r<0) losing from x""").show()
print("Grade A by week")
con.sql("""select date_trunc('week', snapshot_at) wk, count(*) ideas, round(count(*) filter (where outcome='win') / count(*) filter (where bought_qty>0),3) wr,
  sum(realised_gp) realised, round(sum(realised_gp)/sum(promised_gp),3) capture from t where eg='A' group by 1 order by 1""").show()
print("Grade A by week: one-coin ideas (sell one coin above buy) and the rest")
con.sql("""select date_trunc('week', snapshot_at) wk, sell_price - buy_price = 1 as one_coin, count(*) ideas,
  round(count(*) filter (where outcome='win') / count(*) filter (where bought_qty>0), 3) wr,
  sum(realised_gp) realised, round(sum(realised_gp)/sum(promised_gp), 3) capture
  from t where eg='A' group by all order by 1, 2""").show(max_rows=20)
print("Grade A over the period: one-coin and the rest")
con.sql("""select sell_price - buy_price = 1 as one_coin, count(*) ideas, count(distinct item_id) items,
  sum(realised_gp) realised, round(sum(realised_gp)/sum(promised_gp), 3) capture,
  round(count(*) filter (where outcome='win') / count(*) filter (where bought_qty>0), 3) wr
  from t where eg='A' group by 1 order by 1""").show()
if "--hourly" in sys.argv:  # every idea graded at its own hour, as the page grades it
    hours = [r[0] for r in con.sql("select distinct snapshot_at from t order by 1").fetchall()]
    con.sql("create table gh as " + " union all ".join(
        f"select * from ({paper.grade_sql(h)})" for h in hours[:1]))
    for h in hours[1:]:
        con.sql(f"insert into gh select * from ({paper.grade_sql(h)})")
    print("Graded hourly instead of daily, every idea")
    con.sql("""select coalesce(g.execution_grade, 'unrated') eg, count(*) ideas,
      round(sum(s.realised_gp)/sum(s.promised_gp), 3) capture
      from t s left join gh g on g.item_id = s.item_id and g.graded_at = s.snapshot_at
      group by 1 order by 1""").show()
con.sql(f"copy grades to '{cache}/grades_daily.parquet'")
