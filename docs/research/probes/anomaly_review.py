"""The anomaly feed over a past week, for AT6's manual review (docs/evidence/anomaly_v1.md).

Two steps, run from the repository root:

  pull: read only, one pass over R2 (inside the permitted minutes): the mart's grade columns
        (every item, not just ideas) and the bucket manifest for the dates given, written as
        parquet under <out> (CC BY-NC-SA, ADR-0013: never committed). R2 key, secret and
        CLOUDFLARE_ACCOUNT_ID come from the environment.
    PYTHONPATH=src .venv/bin/python docs/research/probes/anomaly_review.py pull <out>
  list: the feed's own code (scan, grade gate, episodes) over the hours in [START, END), with the
        sealed prices, the pulled grades and the manifest's outages. Prints totals and 20
        episodes evenly spaced in time order, each at its first alert hour, with no prices.
    PYTHONPATH=src .venv/bin/python docs/research/probes/anomaly_review.py list <out> <prices>
"""

import os
import re
import sys
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from ge_intel import anomaly, anomaly_feed
from ge_intel.build import SNAPSHOT
from ge_intel.ingest import BUCKETS
from ge_intel.policies import CASUAL_V1

START = datetime(2026, 12, 12, tzinfo=UTC)
END = datetime(2026, 12, 19, 8, tzinfo=UTC)  # the sealed prices end at 07:55
HOUR = timedelta(hours=1)


def pull(out: Path) -> None:
    from deltalake import DeltaTable

    from ge_intel.lake import r2_storage_options

    options = r2_storage_options(
        os.environ["CLOUDFLARE_ACCOUNT_ID"],
        os.environ["R2_ACCESS_KEY_ID"],
        os.environ["R2_SECRET_ACCESS_KEY"],
    )
    root = "s3://ge-intel-lake"
    first = START - HOUR  # the mart row for the hour before START
    days = [first.date() + timedelta(days=d) for d in range((END.date() - first.date()).days + 1)]
    out.mkdir(parents=True, exist_ok=True)
    t = time.time()
    mart = DeltaTable(f"{root}/{SNAPSHOT}", storage_options=options).to_pyarrow_table(
        columns=anomaly_feed.MART_COLUMNS,
        filters=[
            ("snapshot_date", "in", days),
            ("snapshot_at", ">=", START),
            ("snapshot_at", "<=", END),
            ("policy_id", "=", CASUAL_V1.id),
        ],
    )
    pq.write_table(mart, out / "mart_grades.parquet")
    manifest = DeltaTable(f"{root}/{BUCKETS}", storage_options=options).to_pyarrow_table(
        columns=["bucket_start", "status"],
        filters=[("bucket_start", ">=", START - anomaly_feed.READ_WINDOW)],
    )
    pq.write_table(manifest, out / "manifest.parquet")
    seconds = time.time() - t
    print(f"pulled {mart.num_rows:,} mart rows, {manifest.num_rows:,} buckets in {seconds:.0f} s")


def side(evidence: list[str]) -> dict:
    text = " | ".join(evidence)
    sides = re.search(r"own history: (.*?) \|", text).group(1)
    buckets = re.search(r"traded in (\d+) and (\d+) of 12 buckets", text).groups()
    minutes = re.search(r"last trades (\d+) and (\d+) minutes", text).groups()
    zs = []
    for part in sides.split(", instant-sell"):
        m = re.search(r"z ([+-][\d.]+)", part)
        zs.append((m.group(1) if m else "flat") + (" (flat)" if "own history flat" in part else ""))
    return {"side_z": ", ".join(zs), "buckets": ", ".join(buckets), "minutes": ", ".join(minutes)}


def listing(out: Path, prices_path: Path) -> None:
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    first = START - anomaly_feed.READ_WINDOW + timedelta(hours=anomaly_feed.FEED_HOURS)
    prices = con.sql(
        "select bucket_start, item_id, avg_high_price, high_volume, avg_low_price, low_volume, "
        f"'measurement-jagex' regime_id from read_parquet('{prices_path}') "
        f"where bucket_start >= timestamptz '{first.isoformat()}' "
        f"and bucket_start < timestamptz '{END.isoformat()}'"
    ).to_arrow_table()
    mart = pq.read_table(out / "mart_grades.parquet").to_pylist()
    manifest = pq.read_table(out / "manifest.parquet")
    t = time.time()
    grades = anomaly_feed.grades_from(mart)
    alerts, held = anomaly.scan(
        prices, START, END, outages=anomaly_feed.outages_from(manifest), grades=grades
    )
    alerts, held = alerts.to_pylist(), held.to_pylist()
    shown, unknown = anomaly_feed.gate(alerts, mart)
    episodes = anomaly_feed.group_episodes(shown, END)
    print(f"scan {time.time() - t:.0f} s over {prices.num_rows:,} price rows")
    names = {r["item_id"]: r["name"] for r in mart if r["name"]}
    by_key = {(a["item_id"], a["hour"], a["direction"]): a for a in shown}
    reasons = Counter(code for h in held for code in h["reasons"])
    alone = Counter(h["reasons"][0] for h in held if len(h["reasons"]) == 1)
    print(
        f"hours {START:%d %b %H:%M} to {END:%d %b %H:%M}: alerts before the gate {len(alerts):,}, "
        f"shown {len(shown):,}, left out with no grade A or B {unknown:,}; "
        f"episodes {len(episodes):,}; held back {len(held):,}"
    )
    print("held back by reason (any, alone):", {c: (reasons[c], alone[c]) for c in anomaly.REASONS})
    print("shown by grade:", dict(Counter(a["data_grade"] for a in shown)))
    print("shown by direction:", dict(Counter(a["direction"] for a in shown)))
    lengths = Counter(min(e["alert_hours"], 6) for e in episodes)
    print("episodes by alert hours (6 = 6 or more):", dict(sorted(lengths.items())))
    per_day = Counter(e["first_alert_hour"].date() for e in episodes)
    print("episodes starting per day:", {str(d): n for d, n in sorted(per_day.items())})
    moves = sorted(abs(a["move_percent"]) for a in shown)
    q = [moves[round(p * (len(moves) - 1))] for p in (0.05, 0.25, 0.5, 0.75, 0.95)]
    print("absolute move, 5th/25th/50th/75th/95th percentile:", q)
    # What one hour's feed would list: each 24-hour window ending on the hour, grouped as the feed
    # groups it (the scan is the same; only the window's edges differ).
    windows = []
    for k in range(anomaly_feed.FEED_HOURS, int((END - START) / HOUR) + 1):
        end = START + k * HOUR
        inside = [a for a in shown if end - HOUR * anomaly_feed.FEED_HOURS <= a["hour"] < end]
        eps_w = anomaly_feed.group_episodes(inside, end)
        windows.append((len(eps_w), sum(e["ongoing"] for e in eps_w)))
    for label, i in (("episodes", 0), ("ongoing", 1)):
        v = sorted(w[i] for w in windows)
        print(f"per 24-hour window, {label}: min {v[0]}, median {v[len(v) // 2]}, max {v[-1]}")
    over = sum(w[0] > anomaly_feed.MAX_EPISODES for w in windows)
    full = sum(w[1] >= anomaly_feed.MAX_EPISODES for w in windows)
    print(f"windows {len(windows)}: over the cap {over}, ongoing alone filling it {full}")
    eps = sorted(episodes, key=lambda e: (e["first_alert_hour"], e["item_id"]))
    pick = [eps[round(i * (len(eps) - 1) / 19)] for i in range(20)]
    print(
        "| Item | First alert hour (UTC) | Move | Mid z | Moved hours | Alert hours | Volume | "
        "Grade | Side z (buy, sell) | Buckets | Minutes |"
    )
    print("|---|---|---|---:|---:|---:|---:|---|---|---|---|")
    for e in pick:
        a = by_key[(e["item_id"], e["first_alert_hour"], e["direction"])]
        s = side(a["evidence"])
        name = names.get(e["item_id"]) or f"Item {e['item_id']}"
        print(
            f"| {name} ({e['item_id']}) | {a['hour']:%-d %b %H:%M} | {a['direction']} "
            f"{abs(a['move_percent']):.1f}% | {a['z']:+.1f} | {a['persistence_hours']} | "
            f"{e['alert_hours']} | {a['high_volume']:,} / {a['low_volume']:,} | "
            f"{a['data_grade']} | {s['side_z']} | {s['buckets']} | {s['minutes']} |"
        )


if __name__ == "__main__":
    if sys.argv[1] == "pull":
        pull(Path(sys.argv[2]))
    else:
        listing(Path(sys.argv[2]), Path(sys.argv[3]))
    sys.exit(0)
