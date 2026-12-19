"""Validate data-grade-v2 (ADR-0009): regrade every item-hour from the 5-minute buckets as
dbt/models/marts/market_snapshot.sql does, then measure the next hour by grade.

For each snapshot hour from 1 November to 10 December 2026 (snapshot_at 1 Nov 00:00 to 10 Dec
23:00 UTC), every item seen in the trailing 24 hours gets the mart's inputs and grade. The one
input the 5-minute buckets cannot give exactly is the staleness, which the mart reads from
/latest about 8 minutes after the hour; here it is the midpoint of the last bucket with a trade
on each side, up to that hour's own fetch time (taken from the mart where it has the hour).
Outcomes are the derivation's (docs/methodology/data_grade.md): next-hour drift, the larger
of the two sides' moves from the quoted VWAP, and whether both sides trade again next hour.

Run from the repository root (prints Markdown; per-row grades go to OUT, never to git):
  PYTHONPATH=src .venv/bin/python docs/research/probes/data_grade_validation.py DEV OUT
DEV holds prices_5m.parquet and market_snapshot.parquet.
"""
import statistics
import sys
from collections import deque
from datetime import UTC, datetime, timedelta

import duckdb

from ge_intel.ingest import OUTAGE_MIN_HISTORY, OUTAGE_RATIO, TRAILING_BUCKETS, classify
from ge_intel.policies import CASUAL_V1, DATA_GRADE_V2

DEV, OUT = sys.argv[1], sys.argv[2]
S0, S1 = datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 11, tzinfo=UTC)  # snapshot_at
g = DATA_GRADE_V2.as_vars()
assert CASUAL_V1.price_window_hours == 1  # the price window is the hour before the snapshot
con = duckdb.connect()
con.sql("set TimeZone='UTC'")
con.sql(f"create view p as select * from read_parquet('{DEV}/prices_5m.parquet')")
con.sql(f"""create view mart as select * from read_parquet('{DEV}/market_snapshot.parquet')
  where data_grade_version = '{g['version']}'""")


def ts(x: datetime) -> str:
    return f"timestamptz '{x.isoformat()}'"


# 1. Bucket manifest, replayed oldest first with the ingest rule (`ingest.classify`): a bucket
# is an outage when its item count is below 0.6 of the median of the ok buckets in the 24 hours
# before it. A bucket with no rows in prices_5m is taken as recorded empty, so an outage: the
# mart's own window counts agree (cross-check below).
counts = dict(con.sql("select bucket_start, count(*) from p group by 1").fetchall())
first, last = min(counts), max(counts)
history, manifest, bucket = deque(), [], first
while bucket <= last:
    while history and history[0][0] < bucket - TRAILING_BUCKETS * timedelta(minutes=5):
        history.popleft()
    n = counts.get(bucket, 0)
    status, _ = classify(n, [c for _, c in history])
    if status == "ok":
        history.append((bucket, n))
    manifest.append((bucket, n, status))
    bucket += timedelta(minutes=5)
con.sql("create table bk (bucket_start timestamptz, item_count int, status varchar)")
con.executemany("insert into bk values (?, ?, ?)", manifest)
print(f"Buckets {first:%-d %b %H:%M} to {last:%-d %b %H:%M} UTC: {len(manifest):,}, of which "
      f"{len(manifest) - len(counts)} have no rows; "
      f"{sum(s == 'outage' for _, _, s in manifest)} are outages by the rule "
      f"(ratio {OUTAGE_RATIO}, at least {OUTAGE_MIN_HISTORY} buckets of history).\n")

# 2. Window health per snapshot hour, as the mart's window_health CTE.
con.sql(f"""create table snaps as select unnest(generate_series({ts(S0)}, {ts(S1)} - interval 1 hour,
  interval 1 hour)) as snapshot_at""")
con.sql("""create table health as select s.snapshot_at,
  count(*) filter (where b.status = 'ok') as buckets_ok_24h,
  count(*) filter (where b.status = 'outage') as outage_buckets_24h,
  count(*) filter (where b.status = 'outage' and b.bucket_start >= s.snapshot_at - interval 1 hour)
    as outage_buckets_price_window,
  count(b.bucket_start) filter (where b.bucket_start >= s.snapshot_at - interval 1 hour)
    as buckets_recorded_price_window
  from snaps s left join bk b on b.bucket_start >= s.snapshot_at - interval 24 hour
    and b.bucket_start < s.snapshot_at
  group by 1""")

# 3. Item-hours: each side's hourly VWAP as in the mart's `hours` CTE, on a dense item x hour
# grid so a 24-row frame is the trailing 24 hours. The price hour is the row's hour; the
# snapshot is the hour after; lead() is the next hour, the outcome.
con.sql("""create table h as select item_id, date_trunc('hour', bucket_start) as hour_start,
  bool_or(avg_high_price is not null) as buy_side, bool_or(avg_low_price is not null) as sell_side,
  sum(avg_high_price * high_volume) filter (where avg_high_price is not null)
    / nullif(sum(high_volume) filter (where avg_high_price is not null), 0) as buy_vwap,
  sum(avg_low_price * low_volume) filter (where avg_low_price is not null)
    / nullif(sum(low_volume) filter (where avg_low_price is not null), 0) as sell_vwap
  from p group by 1, 2""")
con.sql(f"""create table w as
  with grid as (
    select i.item_id, t.hour_start from (select distinct item_id from h) i
    cross join (select unnest(generate_series({ts(S0)} - interval 24 hour, {ts(S1)},
      interval 1 hour)) as hour_start) t),
  dense as (select grid.item_id, grid.hour_start, h.buy_side, h.sell_side, h.buy_vwap, h.sell_vwap
    from grid left join h using (item_id, hour_start)),
  framed as (select *,
    count(buy_side) over win as hours_seen,
    count(*) filter (where buy_side and sell_side) over win as two_sided_hours_24h,
    median(buy_vwap) over win as median_buy_24h,
    median(sell_vwap) over win as median_sell_24h,
    lead(buy_vwap) over (partition by item_id order by hour_start) as next_buy_vwap,
    lead(sell_vwap) over (partition by item_id order by hour_start) as next_sell_vwap
    from dense
    window win as (partition by item_id order by hour_start rows between 23 preceding and current row))
  select hour_start + interval 1 hour as snapshot_at, item_id, buy_vwap, sell_vwap,
    two_sided_hours_24h, median_buy_24h, median_sell_24h, next_buy_vwap, next_sell_vwap,
    round(100 * (exp(greatest(abs(ln(buy_vwap / median_buy_24h)),
      abs(ln(sell_vwap / median_sell_24h)))) - 1), 1) as price_deviation_pct
  from framed
  where hours_seen > 0 and hour_start + interval 1 hour >= {ts(S0)}
    and hour_start + interval 1 hour < {ts(S1)}""")

# 4. Staleness. Live: date_diff('minute', least(high_time, low_time), fetched_at) from /latest.
# Proxy: each side's last trade is the midpoint of its newest bucket that starts in the price
# hour or before the fetch, capped at the fetch; the fetch is the mart's own for the hour, else
# the median delay. Also, as the derivation measured it: at the hour boundary, price hour only.
delay = con.sql("""select median(latest_fetched_at - snapshot_at) from mart""").fetchone()[0]
con.sql(f"""create table fetches as select s.snapshot_at,
  coalesce(m.f, s.snapshot_at + interval {int(delay.total_seconds())} second) as fetched_at,
  m.f is not null as fetch_from_mart
  from snaps s left join (select snapshot_at, any_value(latest_fetched_at) as f from mart group by 1) m
  using (snapshot_at)""")
con.sql(f"""create table stale as
  with r as (
    select f.snapshot_at, f.fetched_at, p.item_id, p.bucket_start, p.avg_high_price, p.avg_low_price
    from p join fetches f on p.bucket_start >= {ts(S0)} - interval 1 hour and p.bucket_start >= f.snapshot_at - interval 1 hour
      and p.bucket_start + interval 150 second <= f.fetched_at),
  last as (
    select snapshot_at, item_id, any_value(fetched_at) as fetched_at,
      max(bucket_start) filter (where avg_high_price is not null) as last_buy,
      max(bucket_start) filter (where avg_low_price is not null) as last_sell,
      max(bucket_start) filter (where avg_high_price is not null and bucket_start < snapshot_at) as hour_buy,
      max(bucket_start) filter (where avg_low_price is not null and bucket_start < snapshot_at) as hour_sell
    from r group by 1, 2)
  select snapshot_at, item_id,
    date_diff('minute', least(least(last_buy, last_sell) + interval 150 second, fetched_at),
      fetched_at) as minutes_since_trade,
    epoch(snapshot_at - least(hour_buy, hour_sell)) / 60 - 2.5 as minutes_at_hour
  from last""")


def grade_sql(minutes: str) -> str:
    """The mart's `graded` CASE, word for word, on the columns built above."""
    return f"""case
      when buy_vwap is null or sell_vwap is null then 'C'
      when buckets_ok_24h + outage_buckets_24h < {g['min_window_buckets']} then 'C'
      when buckets_recorded_price_window < 12 or outage_buckets_price_window > 0 then 'C'
      when two_sided_hours_24h < {g['c_below_two_sided_hours']} then 'C'
      when {minutes} is not null and {minutes} > {g['c_above_minutes_since_trade']} then 'C'
      when price_deviation_pct > {g['c_above_price_deviation_pct']} then 'C'
      when two_sided_hours_24h >= {g['a_min_two_sided_hours']}
           and price_deviation_pct <= {g['a_max_price_deviation_pct']}
           and {minutes} is not null
           and {minutes} <= {g['a_max_minutes_since_trade']} then 'A'
      else 'B' end"""


con.sql(f"""create table graded as select w.*, h.buckets_ok_24h, h.outage_buckets_24h,
  h.outage_buckets_price_window, h.buckets_recorded_price_window,
  s.minutes_since_trade, s.minutes_at_hour,
  {grade_sql('s.minutes_since_trade')} as data_grade,
  buy_vwap is not null and sell_vwap is not null as priced,
  case
    when buy_vwap is null or sell_vwap is null then 'one side did not trade in the price hour'
    when buckets_ok_24h + outage_buckets_24h < {g['min_window_buckets']} then 'window incomplete'
    when buckets_recorded_price_window < 12 or outage_buckets_price_window > 0
      then 'price hour incomplete or outage'
    when two_sided_hours_24h < {g['c_below_two_sided_hours']} then 'two-sided hours under 16'
    when s.minutes_since_trade > {g['c_above_minutes_since_trade']} then 'staler side over 30 min'
    when price_deviation_pct > {g['c_above_price_deviation_pct']} then 'over 10% from median'
  end as c_rule,
  next_buy_vwap is not null and next_sell_vwap is not null as both_next,
  -- greatest() skips nulls, so the drift is set only when both sides are quoted and trade again
  case when buy_vwap is not null and sell_vwap is not null
    and next_buy_vwap is not null and next_sell_vwap is not null then
    greatest(abs(next_buy_vwap / buy_vwap - 1), abs(next_sell_vwap / sell_vwap - 1)) end as drift,
  cast(floor((epoch(w.snapshot_at) - {S0.timestamp()}) / 604800) as int) as week
  from w join health h using (snapshot_at) left join stale s using (snapshot_at, item_id)""")
con.sql(f"copy graded to '{OUT}/data_grade_validation.parquet' (format parquet)")

pct = lambda x: "" if x is None else f"{x * 100:.2f}%"  # noqa: E731
share = lambda x: "" if x is None else f"{x * 100:.1f}%"  # noqa: E731


def row(*cells) -> None:
    print("| " + " | ".join(str(c) for c in cells) + " |")


OUTCOME = """count(*) as n, median(drift) as med, quantile_cont(drift, 0.9) as p90,
  avg(both_next::int) as both"""

# 5. Outcome by grade, whole period and by week.
total = con.sql("select count(*), count(*) filter (where priced) from graded").fetchone()
print(f"Item-hours graded: {total[0]:,} ({total[1]:,} with both sides quoted)\n")
row("Grade", "Item-hours", "Share", "Median next-hour drift", "90th percentile drift",
    "Both sides trade next hour")
print("|---|---:|---:|---:|---:|---:|")
for label, where in [("A", "data_grade = 'A'"), ("B", "data_grade = 'B'"),
                     ("C, both sides quoted", "data_grade = 'C' and priced"),
                     ("C, one side missing in the price hour", "not priced"),
                     ("C, all", "data_grade = 'C'")]:
    n, med, p90, both = con.sql(f"select {OUTCOME} from graded where {where}").fetchone()
    row(label, f"{n:,}", share(n / total[0]), pct(med), pct(p90), share(both))

print("\nBy week (7-day blocks from 1 November; the last block is 6 to 10 December, 5 days):\n")
row("Week from", "Grade", "Item-hours", "Share of week", "Median drift", "90th pct drift",
    "Both sides next hour")
print("|---|---|---:|---:|---:|---:|---:|")
weeks = con.sql(f"""select week, case when data_grade = 'C' and not priced then 'C1' else data_grade end k,
  {OUTCOME}, n / sum(n) over (partition by week) as sh from graded group by 1, 2 order by 1, 2""").fetchall()
verdicts = []
by_week: dict[int, dict] = {}
for wk, k, n, med, p90, both, sh in weeks:
    by_week.setdefault(wk, {})[k] = (med, p90, both)
    start = S0 + timedelta(days=7 * wk)
    label = {"C": "C, both sides quoted", "C1": "C, one side missing"}.get(k, k)
    row(f"{start:%-d %b}", label, f"{n:,}", share(sh), pct(med), pct(p90), share(both))
for wk, d in sorted(by_week.items()):
    a, b, c = d["A"], d["B"], d["C"]
    c_all = con.sql(f"select avg(both_next::int) from graded where week = {wk} and data_grade = 'C'").fetchone()[0]
    verdicts.append(
        f"{S0 + timedelta(days=7 * wk):%-d %b}: median A<B<C {a[0] < b[0] < c[0]}, "
        f"p90 A<B<C {a[1] < b[1] < c[1]}, both-next A>B>C {a[2] > b[2] > c[2]}, "
        f"A median under 2% {a[0] < 0.02}, C both-next under 2/3 (quoted {c[2] < 2 / 3}, all {c_all < 2 / 3})")
print("\n" + "\n".join(verdicts))

print("\nWhy priced item-hours are C (first rule that fires, as the mart's CASE):\n")
row("Rule", "Item-hours", "Median drift", "Both sides next hour")
print("|---|---:|---:|---:|")
for r in con.sql(f"""select c_rule, {OUTCOME} from graded where data_grade = 'C' and priced
  group by 1 order by 2 desc""").fetchall():
    row(r[0], f"{r[1]:,}", pct(r[2]), share(r[4]))

# 6. The October tables, recomputed on this sample (priced item-hours only, as derived).
OCT_COV = {12: ("4.03%", "52.2%"), 14: ("3.98%", "61.3%"), 15: ("3.64%", "64.9%"),
           16: ("3.28%", "69.1%"), 18: ("3.27%", "75.2%"), 20: ("3.21%", "83.5%"),
           22: ("3.01%", "91.2%"), 23: ("2.05%", "95.6%"), 24: ("1.28%", "99.1%")}
print("\nInput 1, two-sided hours in the last 24 (October | now):\n")
row("Two-sided hours", "Oct median drift", "Oct both next", "Item-hours", "Median drift",
    "Both next")
print("|---:|---:|---:|---:|---:|---:|")
for cov, n, med, _, both in con.sql(f"""select two_sided_hours_24h, {OUTCOME} from graded
  where priced and two_sided_hours_24h in (12, 14, 15, 16, 18, 20, 22, 23, 24) group by 1 order by 1""").fetchall():
    row(cov, *OCT_COV[cov], f"{n:,}", pct(med), share(both))

OCT_MIN = {0: ("1.33%", "97.8%"), 5: ("1.99%", "93.4%"), 10: ("2.21%", "86.9%"),
           15: ("2.40%", "81.0%"), 20: ("2.96%", "74.9%"), 30: ("3.41%", "63.8%"),
           45: ("4.14%", "55.5%")}
print("\nInput 2, minutes since the staler side traded, at the hour boundary as derived:\n")
row("Minutes", "Oct median drift", "Oct both next", "Item-hours", "Median drift", "Both next")
print("|---|---:|---:|---:|---:|---:|")
bands = [(0, 5), (5, 10), (10, 15), (15, 20), (20, 30), (30, 45), (45, 61)]
for lo, hi in bands:
    n, med, _, both = con.sql(f"""select {OUTCOME} from graded where priced
      and minutes_at_hour >= {lo} and minutes_at_hour < {hi}""").fetchone()
    row(f"{lo} to {min(hi, 60)}", *OCT_MIN[lo], f"{n:,}", pct(med), share(both))

OCT_DEV = [(0, 2, "0.69%"), (2, 5, "1.76%"), (5, 10, "3.98%"), (10, 15, "6.97%"),
           (15, 25, "10.50%"), (25, 50, "16.67%"), (50, 100, "24.85%"), (100, 200, "33.29%"),
           (200, 1e12, "50.36%")]
print("\nInput 3, price hour vs own 24-hour median (16 or more two-sided hours):\n")
row("Deviation", "Oct median drift", "Item-hours", "Median drift", "Both next")
print("|---|---:|---:|---:|---:|")
for lo, hi, oct_med in OCT_DEV:
    n, med, _, both = con.sql(f"""select {OUTCOME} from graded where priced
      and two_sided_hours_24h >= 16 and price_deviation_pct >= {lo} and price_deviation_pct < {hi}""").fetchone()
    row(f"{lo}% to {hi}%" if hi < 1e12 else "over 200%", oct_med, f"{n:,}", pct(med), share(both))

# 7. Cross-check against the mart's own rows (ideas only, so grades A and B).
con.sql(f"""create table x as select m.snapshot_at, m.item_id, m.data_grade as mart_grade,
  m.minutes_since_trade as mart_minutes, m.two_sided_hours_24h as mart_two_sided,
  m.price_deviation_pct as mart_dev, m.buckets_ok_24h as mart_ok, m.outage_buckets_24h as mart_out,
  m.instant_buy_vwap, m.instant_sell_vwap, r.* exclude (snapshot_at, item_id)
  from mart m left join graded r using (snapshot_at, item_id)
  where m.snapshot_at >= {ts(S0)} and m.snapshot_at < {ts(S1)}""")
con.sql(f"""create table x2 as select *, {grade_sql('mart_minutes')} as grade_mart_minutes from x
  where data_grade is not null""")
nx, missing = con.sql("select count(*), count(*) filter (where data_grade is null) from x").fetchone()
print(f"\nCross-check: {nx:,} mart idea rows in the period, {missing} not found in the regrade.\n")
row("Check", "Agreement")
print("|---|---:|")
for label, cond in [
    ("Two-sided hours in the last 24", "mart_two_sided = two_sided_hours_24h"),
    ("Price deviation (1 dp)", "abs(mart_dev - price_deviation_pct) < 0.05"),
    ("Buckets ok and outage in the window", "mart_ok = buckets_ok_24h and mart_out = outage_buckets_24h"),
    ("Price-hour VWAPs (within 1e-6)", "abs(instant_buy_vwap / buy_vwap - 1) < 1e-6 and abs(instant_sell_vwap / sell_vwap - 1) < 1e-6"),
    ("Grade, with the mart's own minutes since trade", "grade_mart_minutes = mart_grade"),
    ("Minutes since trade, proxy equal to live", "minutes_since_trade = mart_minutes"),
    ("Minutes since trade, proxy within 2 of live", "abs(minutes_since_trade - mart_minutes) <= 2"),
    ("Proxy and live on the same side of 10 minutes", "(minutes_since_trade <= 10) = (mart_minutes <= 10)"),
    ("Proxy and live on the same side of 30 minutes", "(minutes_since_trade > 30) = (mart_minutes > 30)"),
    ("Grade, with the 5-minute staleness proxy", "data_grade = mart_grade"),
]:
    v = con.sql(f"select avg(({cond})::int), count(*) filter (where not ({cond})) from x2").fetchone()
    row(label, f"{v[0] * 100:.2f}% ({v[1]:,} differ)")
print("\nMart grade (rows) by regraded grade with the proxy (columns):\n")
row("Mart", "A", "B", "C")
print("|---|---:|---:|---:|")
for mg in "AB":
    c = dict(con.sql(f"select data_grade, count(*) from x2 where mart_grade = '{mg}' group by 1").fetchall())
    row(mg, *(f"{c.get(k, 0):,}" for k in "ABC"))
print("\nMart rows whose grade differs even with the mart's own minutes, by input:\n")
diffs = con.sql("""select mart_two_sided = two_sided_hours_24h, abs(mart_dev - price_deviation_pct) < 0.05,
  mart_ok = buckets_ok_24h and mart_out = outage_buckets_24h, count(*), count(distinct snapshot_at)
  from x2 where grade_mart_minutes <> mart_grade group by all order by 4 desc""").fetchall()
for r in diffs:
    print(f"- two-sided equal {r[0]}, deviation equal {r[1]}, buckets equal {r[2]}: {r[3]:,} rows in {r[4]} hours")
if not diffs:
    print("- none")
print("\nOutcome by the mart's own grade on its idea rows (no staleness proxy), by week:\n")
row("Week from", "Mart grade", "Idea rows", "Median drift", "90th pct drift", "Both sides next hour")
print("|---|---|---:|---:|---:|---:|")
for wk, k, n, med, p90, both in con.sql(f"""select week, mart_grade, {OUTCOME} from x2
  group by grouping sets ((week, mart_grade), (mart_grade)) order by week nulls last, 2""").fetchall():
    label = "All" if wk is None else f"{S0 + timedelta(days=7 * wk):%-d %b}"
    row(label, k, f"{n:,}", pct(med), pct(p90), share(both))
gone = con.sql("""select count(distinct snapshot_at), count(distinct snapshot_at) filter (where
  outage_buckets_price_window > 0), count(*) filter (where data_grade <> 'C') from graded
  where snapshot_at not in (select snapshot_at from mart)""").fetchone()
print(f"\nSnapshot hours in the period with no mart rows: {gone[0]}, of which {gone[1]} have an "
      f"outage bucket in the price hour; A or B rows the regrade finds in them: {gone[2]}. "
      f"Their fetch time is the median delay ({delay}).")
