"""Anomaly scan v1 over development data (docs/evidence/anomaly_v1.md). Read only, local only.

Run from the repository root:
  PYTHONPATH=src .venv/bin/python docs/research/probes/anomaly_scan.py <dev dir> <out dir>
<dev dir> holds prices_5m.parquet and market_snapshot.parquet (idea rows only). It scans the
hours from 1 Dec 00:00 to 11 Dec 23:00 UTC with outages derived from the prices, writes
<out>/alerts.parquet and <out>/held_back.parquet (CC BY-NC-SA, ADR-0013: never committed), and
prints the aggregates the evidence note quotes.
"""

import sys
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from ge_intel import anomaly

dev, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
START, END = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 12, tzinfo=UTC)
LOAD = START - timedelta(days=9)  # 7 days of history for the hour before START, plus the outage day

con = duckdb.connect()
con.sql("set TimeZone = 'UTC'")
t = time.time()
prices = con.sql(
    f"select * from read_parquet('{dev}/prices_5m.parquet') "
    f"where bucket_start >= timestamptz '{LOAD.isoformat()}' "
    f"and bucket_start < timestamptz '{END.isoformat()}'"
).to_arrow_table()
snap = f"read_parquet('{dev}/market_snapshot.parquet')"
grades = con.sql(
    f"select distinct item_id, price_window_start as hour, data_grade from {snap} "
    f"where price_window_end - price_window_start = interval 1 hour "
    f"and price_window_start >= timestamptz '{START.isoformat()}' "
    f"and price_window_start < timestamptz '{END.isoformat()}'"
).to_arrow_table()
print(f"read {prices.num_rows:,} price rows, {grades.num_rows:,} graded idea rows "
      f"in {time.time() - t:.1f}s")

# The grade's hour key: the mart's instant-buy VWAP must equal the scan's high-side VWAP.
con.register("prices", prices)
check = con.sql(f"""
    with s as (select * from (select * from {snap}
                   where price_window_start >= timestamptz '{START.isoformat()}'
                   and price_window_start < timestamptz '{END.isoformat()}')
               using sample reservoir(200 rows) repeatable (1)),
    v as (select s.item_id, s.instant_buy_vwap,
                 sum(p.avg_high_price * p.high_volume) / sum(p.high_volume) as high_vwap
          from s join prices p on p.item_id = s.item_id
           and p.bucket_start >= s.price_window_start and p.bucket_start < s.price_window_end
           and p.avg_high_price is not null and p.high_volume > 0
          group by all)
    select count(*), max(abs(high_vwap / instant_buy_vwap - 1)) from v
""").fetchone()
print(f"hour key check: {check[0]} sampled idea rows, max relative VWAP difference {check[1]:.2e}")

t = time.time()
outages = anomaly.derive_outages(prices, END)
t_out = time.time() - t
t = time.time()
alerts, held = anomaly.scan(prices, START, END, outages=outages, grades=grades)
t_scan = time.time() - t
print(f"derive outages {t_out:.1f}s, scan {t_scan:.1f}s (total {t_out + t_scan:.1f}s)")
pq.write_table(alerts, out / "alerts.parquet")
pq.write_table(held, out / "held_back.parquet")

in_window = [b for b in outages.column("bucket_start").to_pylist() if START <= b < END]
print(f"outage buckets derived in the window: {len(in_window)}",
      sorted({b.strftime('%d %b %H:%M') for b in in_window})[:20])

A, Hb = alerts.to_pylist(), held.to_pylist()
n = len(A) + len(Hb)
print(f"candidates {n:,}: alerts {len(A):,}, held back {len(Hb):,} ({100 * len(Hb) / n:.1f}%)")
reasons = Counter(code for r in Hb for code in r["reasons"])
print("held back by reason (a row can have several):")
for code in anomaly.REASONS:
    print(f"  {code}: {reasons[code]:,}")
only = Counter(r["reasons"][0] for r in Hb if len(r["reasons"]) == 1)
print("  held back by that reason alone:", dict(only))

# An episode starts at an alert whose item did not alert the same way in the hour before.
seen = {(r["item_id"], r["hour"], r["direction"]) for r in A}
runs = [r for r in A if (r["item_id"], r["hour"] - timedelta(hours=1), r["direction"]) not in seen]
days = Counter(r["hour"].date() for r in A)
new = Counter(r["hour"].date() for r in runs)
items = {}
for r in A:
    items.setdefault(r["hour"].date(), set()).add(r["item_id"])
print("day | alert item-hours | alert episodes starting | items")
for d in sorted(days):
    print(f"  {d} | {days[d]:,} | {new[d]:,} | {len(items[d]):,}")
print(f"alert episodes {len(runs):,}; alerts with a flat side history (MAD 0): "
      f"{sum('flat' in r['evidence'][1] for r in A):,}")
graded = Counter(r["data_grade"] for r in A)
print("alert Data grades:", dict(graded))
up = sum(r["direction"] == "up" for r in A)
print(f"direction: up {up:,}, down {len(A) - up:,}")
moves = sorted(abs(r["move_percent"]) for r in A)
q = {p: moves[int(p / 100 * (len(moves) - 1))] for p in (5, 25, 50, 75, 95)}
print("absolute move % quantiles:", q)
pers = Counter(min(r["persistence_hours"], 6) for r in A)
print("persistence (6 = 6 or more):", dict(sorted(pers.items())))

names = dict(con.sql(f"select item_id, any_value(name) from {snap} group by 1").fetchall())
runs.sort(key=lambda r: (r["hour"], r["item_id"]))
pick = [runs[round(i * (len(runs) - 1) / 19)] for i in range(20)] if len(runs) >= 20 else runs
print("20 alerts: the first hour of every alert episode, evenly spaced in time order")
for r in pick:
    name = names.get(r["item_id"], f"item {r['item_id']}")
    print(f"| {name} ({r['item_id']}) | {r['hour']:%d %b %H:%M} | {r['direction']} | "
          f"{r['move_percent']:+.1f}% | {r['z']:+.1f} | {r['persistence_hours']} | "
          f"{r['high_volume']:,} / {r['low_volume']:,} | {r['data_grade']} | "
          f"{'; '.join(r['evidence'][1:2] + r['evidence'][4:5])} |")
