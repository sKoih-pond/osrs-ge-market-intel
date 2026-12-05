"""The headline figures of docs/evidence/paper_record.md, from the scored file.

Run from the repository root after `ge-intel paper pull` and `ge-intel paper score`:
  .venv/bin/python docs/research/probes/paper_evidence.py data/cache
"""
import sys

import duckdb

cache = sys.argv[1]
c = duckdb.connect()
c.sql("set TimeZone='UTC'")
c.sql(f"create view s as select * from read_parquet('{cache}/paper_scored.parquet')")
c.sql("create view pub as select * from s where published and not not_flippable")
q = lambda title, sql: (print(title), c.sql(sql).show(max_width=200))  # noqa: E731
q("Scored ideas, hours, published, bond", """select count(*) as ideas, count(distinct snapshot_at) as hours,
  min(snapshot_at) as first_hour, max(snapshot_at) as last_hour, count(*) filter (where published) as published,
  count(*) filter (where published and not_flippable) as bond_published,
  sum(realised_gp) filter (where published and not_flippable) as bond_realised from s""")
q("Published record (bond excluded)", """select count(*) as ideas, count(*) filter (where outcome='no_fill') as no_fill,
  count(*) filter (where outcome='win') as won, count(*) filter (where outcome='loss') as lost,
  count(*) filter (where outcome='flat') as flat, median(realised_gp) filter (where bought_qty>0) as median_filled,
  sum(realised_gp) as realised, sum(promised_gp) as promised from pub""")
q("Where the result comes from (published, bought anything)", """select
  sum(sold_qty*(sell_price - buy_price - case when tax_exempt then 0 else least((sell_price*200)//10000, 5000000) end)) as target_sales,
  sum(forced_qty*(forced_price - buy_price)) as forced_price_change,
  -sum(forced_qty*(case when tax_exempt then 0 else least((forced_price*200)//10000, 5000000) end)) as forced_tax,
  sum(realised_gp) as total from pub where bought_qty > 0""")
q("Entry start after the hour", """select published_at is not null as went_live, count(distinct snapshot_at) as hours,
  min(entry_start - snapshot_at) as earliest, median(entry_start - snapshot_at) as median, max(entry_start - snapshot_at) as latest
  from s group by 1""")
q("Forced-exit price source (published)", "select forced_price_source, count(*) from pub where forced_qty > 0 group by 1")
q("One-coin ideas (sell one coin above buy), every idea, bond excluded", """select sell_price - buy_price = 1 as one_coin,
  count(*) as ideas, round(avg((bought_qty > 0)::int), 3) as bought_any, round(avg((realised_gp = promised_gp)::int), 3) as exact,
  round(sum(realised_gp) / sum(promised_gp), 3) as kept from s where not not_flippable group by 1 order by 1""")
q("Price band of the published result", """select case when buy_price < 1000 then 'a under 1k' when buy_price < 100000 then 'b 1k-100k'
  when buy_price < 1000000 then 'c 100k-1M' when buy_price < 10000000 then 'd 1M-10M' else 'e 10M+' end as band,
  count(*) as ideas, sum(realised_gp) as realised from pub group by 1 order by 1""")
