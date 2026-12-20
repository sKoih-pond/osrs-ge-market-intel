"""R2 operations, time and memory of one hourly anomaly feed (plan step 8, AT6), counted on a
local lake with production's file layout. Read only on the sealed data; writes only under --work.

The counting S3 server is the one from `shadow_r2_cost.py` (PR #48), copied so this probe runs
on its own: it serves the lake folder on 127.0.0.1 and counts every request the read sends
through delta-rs, by R2 operation class (`cost_guard.op_class`). Nothing leaves the machine.

Layout, as the writers and the maintenance run in production: `silver/prices_5m` gets one commit
per hourly run, partitioned by `bucket_date`, and the weekly maintenance (Monday 00:xx) compacts
each day to one file. Each table checkpoints every 10th version, as `Lake.write` does.

usage: PYTHONPATH=src .venv/bin/python docs/research/probes/anomaly_r2_cost.py --data DIR
       --work DIR [--hours ISO,ISO,...]
DIR holds prices_5m.parquet, market_snapshot.parquet and wiki_5m_buckets.parquet (the
bucket manifest).
"""

import argparse
import email.utils
import hashlib
import json
import multiprocessing
import resource
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape

import duckdb

from ge_intel import anomaly_feed, cost_guard
from ge_intel.build import SNAPSHOT
from ge_intel.ingest import PRICES
from ge_intel.lake import Lake
from ge_intel.objects import LocalStore

BUCKET = "lake"
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


class Store(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    root: Path
    ops: Counter
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def count(self, op):
        url = urllib.parse.urlsplit(self.path)
        where = urllib.parse.unquote(url.path).lstrip("/").split("/")[1:3]
        if not where:
            where = urllib.parse.parse_qs(url.query).get("prefix", [""])[0].split("/")[:2]
        with self.lock:
            self.ops[f"{op}|{'/'.join(where)}"] += 1

    def path_key(self):
        url = urllib.parse.urlsplit(self.path)
        parts = urllib.parse.unquote(url.path).lstrip("/").split("/", 1)
        assert parts[0] == BUCKET, parts
        return (parts[1] if len(parts) > 1 else ""), urllib.parse.parse_qs(url.query)

    def reply(self, code, body=b"", headers=None):
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def meta(self, f):
        data = f.read_bytes()
        st = f.stat()
        return data, {
            "ETag": f'"{hashlib.md5(data).hexdigest()}"',
            "Last-Modified": email.utils.formatdate(st.st_mtime, usegmt=True),
        }

    def do_HEAD(self):
        key, _ = self.path_key()
        self.count("HeadObject")
        f = self.root / key
        if not f.is_file():
            return self.reply(404)
        data, h = self.meta(f)
        self.send_response(200)
        for k, v in h.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()

    def do_GET(self):
        key, q = self.path_key()
        if key == "" and q.get("list-type") == ["2"]:
            return self.list_v2(q)
        self.count("GetObject")
        f = self.root / key
        if not f.is_file():
            return self.reply(404, b"<Error><Code>NoSuchKey</Code></Error>")
        data, h = self.meta(f)
        rng = self.headers.get("Range")
        if not rng:
            return self.reply(200, data, h)
        a, b = rng.removeprefix("bytes=").split("-")
        if a == "":
            start, end = max(0, len(data) - int(b)), len(data) - 1
        else:
            start, end = int(a), min(int(b) if b else len(data) - 1, len(data) - 1)
        h["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
        return self.reply(206, data[start : end + 1], h)

    def list_v2(self, q):
        self.count("ListObjectsV2")
        prefix = q.get("prefix", [""])[0]
        delim = q.get("delimiter", [None])[0]
        after = q.get("start-after", [""])[0]
        token = q.get("continuation-token", [""])[0]
        limit = min(int(q.get("max-keys", ["1000"])[0]), 1000)
        keys = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.is_file())
        keys = [k for k in keys if k.startswith(prefix) and k > after and k > token]
        contents, prefixes = [], []
        for k in keys:
            rest = k[len(prefix) :]
            if delim and delim in rest:
                p = prefix + rest.split(delim, 1)[0] + delim
                if p not in prefixes:
                    prefixes.append(p)
            else:
                contents.append(k)
        items = sorted(
            [("c", k) for k in contents] + [("p", p) for p in prefixes], key=lambda t: t[1]
        )
        page, more = items[:limit], len(items) > limit
        body = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">',
            f"<Name>{BUCKET}</Name><Prefix>{escape(prefix)}</Prefix>",
            f"<KeyCount>{len(page)}</KeyCount><MaxKeys>{limit}</MaxKeys>",
            f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>",
        ]
        if more:
            body.append(f"<NextContinuationToken>{escape(page[-1][1])}</NextContinuationToken>")
        for kind, k in page:
            if kind == "p":
                body.append(f"<CommonPrefixes><Prefix>{escape(k)}</Prefix></CommonPrefixes>")
                continue
            f = self.root / k
            data, h = self.meta(f)
            modified = datetime.fromtimestamp(f.stat().st_mtime, UTC).strftime(
                "%Y-%m-%dT%H:%M:%S.000Z"
            )
            body.append(
                f"<Contents><Key>{escape(k)}</Key><LastModified>{modified}</LastModified>"
                f"<ETag>{escape(h['ETag'])}</ETag><Size>{len(data)}</Size>"
                "<StorageClass>STANDARD</StorageClass></Contents>"
            )
        body.append("</ListBucketResult>")
        return self.reply(200, "".join(body).encode(), {"Content-Type": "application/xml"})

    def do_PUT(self):  # the read path must never write
        self.count("PutObject")
        return self.reply(403, b"<Error><Code>AccessDenied</Code></Error>")

    def do_POST(self):  # /__ops: the counts so far, then zero (not an S3 call, not counted)
        assert self.path == "/__ops", self.path
        with self.lock:
            body = json.dumps(dict(self.ops)).encode()
            self.ops.clear()
        return self.reply(200, body, {"Content-Type": "application/json"})


def _serve(root, port_out):
    handler = type("Handler", (Store,), {"root": root, "ops": Counter()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port_out.put(server.server_address[1])
    server.serve_forever()


def take(port):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/__ops", method="POST")
    with urllib.request.urlopen(req) as r:
        return Counter(json.loads(r.read()))


def classes(ops):
    out, by_op = Counter(), Counter()
    for key, n in ops.items():
        op = key.split("|")[0]
        out[cost_guard.op_class(op)] += n
        by_op[op] += n
    return {"class_a": out["A"], "class_b": out["B"], "by_operation": dict(by_op)}


def monday(t):
    d = t - timedelta(days=t.weekday())
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def build_layout(con, lake, end):
    """The two tables the feed reads, as they stand when the run for the hour ending `end`
    publishes: one file a day before this week's Monday compaction, then one commit per hour.
    The mart copy holds idea rows only (production also holds every other item's row), so its
    files are smaller than production's but as many."""

    def put(table, sql, part):
        t = con.sql(sql).to_arrow_table()
        if t.num_rows:
            lake.write(table, t, mode="append", partition_by=[part])

    def ts(t):
        return f"timestamptz '{t.isoformat()}'"

    weekly = monday(end - HOUR)
    for table, view, col, part, first in (
        (PRICES, "prices", "bucket_start", "bucket_date", end - anomaly_feed.READ_WINDOW),
        (SNAPSHOT, "mart", "snapshot_at", "snapshot_date", end - timedelta(hours=25)),
    ):
        d = first.replace(hour=0)
        while d < weekly:
            upto = min(d + DAY, weekly)
            put(table, f"select * from {view} where {col} >= {ts(d)} and {col} < {ts(upto)}", part)
            d += DAY
        t = max(weekly, first.replace(hour=0))
        while t <= end:
            put(
                table,
                f"select * from {view} where {col} >= {ts(t)} and {col} < {ts(t + HOUR)}",
                part,
            )
            t += HOUR


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument(
        "--hours",
        default="2026-12-14T00:00:00+00:00,2026-12-14T03:00:00+00:00,2026-12-17T14:00:00+00:00",
    )
    args = ap.parse_args()
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.sql(
        "create view prices as select bucket_start, cast(bucket_start as date) bucket_date, "
        "item_id, avg_high_price, high_volume, avg_low_price, low_volume, "
        "'measurement-jagex' regime_id, 'x' raw_sha256 "
        f"from read_parquet('{args.data}/prices_5m.parquet')"
    )
    con.sql(
        f"create view mart as select * from read_parquet('{args.data}/market_snapshot.parquet')"
    )
    manifest = con.sql(
        f"select bucket_start, status from read_parquet('{args.data}/wiki_5m_buckets.parquet')"
    ).to_arrow_table()
    results = []
    for end in [datetime.fromisoformat(x) for x in args.hours.split(",")]:
        root = args.work / end.strftime("%Y%m%dT%H")
        shutil.rmtree(root, ignore_errors=True)
        build_layout(con, Lake(root=str(root), store=LocalStore(root)), end)
        files = {t: sum(1 for _ in (root / t).rglob("*.parquet")) for t in (PRICES, SNAPSHOT)}
        q = multiprocessing.Queue()
        proc = multiprocessing.Process(target=_serve, args=(root, q), daemon=True)
        proc.start()
        port = q.get(timeout=30)
        options = {
            "AWS_ENDPOINT_URL": f"http://127.0.0.1:{port}",
            "AWS_REGION": "auto",
            "AWS_ACCESS_KEY_ID": "x",
            "AWS_SECRET_ACCESS_KEY": "x",
            "AWS_ALLOW_HTTP": "true",
            "aws_conditional_put": "etag",
        }
        lake = Lake(root=f"s3://{BUCKET}", store=None, storage_options=options)
        # today's partition, as `publish` has already read it (not counted: no new read)
        today = Lake(root=str(root), store=None).read(
            SNAPSHOT, filters=[("snapshot_date", "=", end.date())]
        )
        rows = anomaly_feed.mart_rows(today, end).to_pylist()
        take(port)
        anomaly_feed.read_prices(lake, end)
        prices_ops = classes(take(port))
        anomaly_feed.read_earlier_grades(lake, end)
        grades_ops = classes(take(port))
        t0 = time.time()
        body = anomaly_feed.run_limited(600, anomaly_feed.compute, lake, end, manifest, rows)
        seconds = time.time() - t0
        child_ops = classes(take(port))
        proc.terminate()
        line = {
            "end": str(end),
            "weekday": (end - HOUR).strftime("%A"),
            "files_in_table": files,
            "prices_ops": prices_ops,
            "grades_ops": grades_ops,
            "child_run": {"ops": child_ops, "seconds": round(seconds, 1)},
            "episodes": body["counts"]["episodes"],
            # macOS reports bytes; the largest child so far
            "child_peak_rss_mb": round(
                resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 2**20
            ),
        }
        print(json.dumps(line), flush=True)
        results.append(line)
    b = [r["child_run"]["ops"]["class_b"] for r in results]
    a = [r["child_run"]["ops"]["class_a"] for r in results]
    print(
        json.dumps(
            {
                "class_b": {"min": min(b), "max": max(b)},
                "class_a": {"min": min(a), "max": max(a)},
                "per_month_at_744_runs_max": {"class_a": max(a) * 744, "class_b": max(b) * 744},
                "share_of_free_tier_at_max": {
                    "class_a": round(max(a) * 744 / cost_guard.FREE_CLASS_A, 4),
                    "class_b": round(max(b) * 744 / cost_guard.FREE_CLASS_B, 4),
                },
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
