"""R2 operations of one `shadow_casual_v2` run, counted on a local lake with production's file
layout (docs/registrations/casual-v2-shadow.md; ADR-0015 caps of 500 Class A and 5,000 Class B a
run). Read only on the sealed data; writes only under --work.

A small S3-compatible server on 127.0.0.1 serves the lake folder and counts every request the
task's own engines send (delta-rs and the pyarrow reads through it), by R2 operation class, so
the count is of the real code path, not an estimate from file counts. Nothing leaves the
machine.

The layout follows the writers and the maintenance as they run in production:
- silver/prices_5m: one commit per hourly run, partitioned by bucket_date, compacted weekly
  (Monday 00:xx) to one file a day;
- gold/market_snapshot (idea rows only here; production also holds the hour's other items):
  one commit per hour, partitioned by snapshot_date, compacted weekly;
- gold/paper_record: one commit per hourly run, partitioned by snapshot_date, compacted daily;
- gold/shadow_scores: one commit per hour, compacted weekly, with a week of it before the hour.
Each table checkpoints every 10th version (lake.CHECKPOINT_EVERY), as Lake.write does.

usage: PYTHONPATH=src .venv/bin/python docs/research/probes/shadow_r2_cost.py --data DIR
       --work DIR [--hours ISO,ISO,...]   (the installed artefact is used)
DIR holds paper_scored, market_snapshot and prices_5m (.parquet).
"""

import argparse
import email.utils
import hashlib
import json
import multiprocessing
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
import pyarrow as pa

from ge_intel import cost_guard, paper, shadow
from ge_intel.build import SNAPSHOT
from ge_intel.ingest import PRICES, Context
from ge_intel.lake import Lake
from ge_intel.objects import LocalStore

BUCKET = "lake"
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


# --- a counting S3 server over a folder --------------------------------------------------------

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
        if not where:  # a listing: its prefix names the table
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
        return data, {"ETag": f'"{hashlib.md5(data).hexdigest()}"',
                      "Last-Modified": email.utils.formatdate(st.st_mtime, usegmt=True)}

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
        spec = rng.removeprefix("bytes=")
        a, b = spec.split("-")
        if a == "":
            start, end = max(0, len(data) - int(b)), len(data) - 1
        else:
            start, end = int(a), min(int(b) if b else len(data) - 1, len(data) - 1)
        h["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
        return self.reply(206, data[start:end + 1], h)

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
            rest = k[len(prefix):]
            if delim and delim in rest:
                p = prefix + rest.split(delim, 1)[0] + delim
                if p not in prefixes:
                    prefixes.append(p)
            else:
                contents.append(k)
        items = [("c", k) for k in contents] + [("p", p) for p in prefixes]
        items.sort(key=lambda t: t[1])
        page, more = items[:limit], len(items) > limit
        body = ['<?xml version="1.0" encoding="UTF-8"?>',
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">',
                f"<Name>{BUCKET}</Name><Prefix>{escape(prefix)}</Prefix>",
                f"<KeyCount>{len(page)}</KeyCount><MaxKeys>{limit}</MaxKeys>",
                f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>"]
        if more:
            body.append(f"<NextContinuationToken>{escape(page[-1][1])}</NextContinuationToken>")
        for kind, k in page:
            if kind == "p":
                body.append(f"<CommonPrefixes><Prefix>{escape(k)}</Prefix></CommonPrefixes>")
                continue
            f = self.root / k
            data, h = self.meta(f)
            modified = datetime.fromtimestamp(f.stat().st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            body.append(f"<Contents><Key>{escape(k)}</Key><LastModified>{modified}</LastModified>"
                        f"<ETag>{escape(h['ETag'])}</ETag><Size>{len(data)}</Size>"
                        "<StorageClass>STANDARD</StorageClass></Contents>")
        body.append("</ListBucketResult>")
        return self.reply(200, "".join(body).encode(), {"Content-Type": "application/xml"})

    def do_PUT(self):
        key, q = self.path_key()
        assert "partNumber" not in q, "multipart upload: not expected for these small writes"
        n = int(self.headers.get("Content-Length", "0"))
        data = self.rfile.read(n)
        f = self.root / key
        src = self.headers.get("x-amz-copy-source")
        self.count("CopyObject" if src else "PutObject")
        if self.headers.get("If-None-Match") == "*" and f.exists():
            return self.reply(412, b"<Error><Code>PreconditionFailed</Code></Error>")
        if src:
            data = (self.root / urllib.parse.unquote(src).split("/", 2)[-1]).read_bytes()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return self.reply(200, b"", {"ETag": f'"{hashlib.md5(data).hexdigest()}"'})

    def do_POST(self):  # /__ops: the counts so far, then zero (not an S3 call, not counted)
        assert self.path == "/__ops", self.path
        with self.lock:
            body = json.dumps(dict(self.ops)).encode()
            self.ops.clear()
        return self.reply(200, body, {"Content-Type": "application/json"})

    def do_DELETE(self):
        key, _ = self.path_key()
        self.count("DeleteObject")
        (self.root / key).unlink(missing_ok=True)
        return self.reply(204)


class Ops:
    """The server's counts, read and reset over HTTP: delta-rs holds the GIL in some calls
    (`DeltaTable.is_deltatable`), so the server runs in its own process."""

    def __init__(self, port):
        self.url = f"http://127.0.0.1:{port}/__ops"

    def take(self):
        with urllib.request.urlopen(urllib.request.Request(self.url, method="POST")) as r:
            return Counter(json.loads(r.read()))


def _serve(root, port_out):
    handler = type("Handler", (Store,), {"root": root, "ops": Counter()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port_out.put(server.server_address[1])
    server.serve_forever()


def serve(root):
    q = multiprocessing.Queue()
    proc = multiprocessing.Process(target=_serve, args=(root, q), daemon=True)
    proc.start()
    port = q.get(timeout=30)
    return proc, port, Ops(port)


def classes(ops):
    out, by_op, by_table = Counter(), Counter(), {}
    for key, n in ops.items():
        op, table = key.split("|")
        cls = cost_guard.op_class(op)
        out[cls] += n
        by_op[op] += n
        by_table.setdefault(table, Counter())[cls] += n
    return {"class_a": out["A"], "class_b": out["B"], "free": out["free"],
            "by_operation": dict(by_op), "by_table": {t: dict(c) for t, c in by_table.items()}}


# --- production's file layout, from the sealed copy --------------------------------------------

def monday(t):
    d = t - timedelta(days=t.weekday())
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def build_layout(con, lake, hour):
    """Files as they stand when the run for `hour` reaches the shadow task."""
    weekly = monday(hour)  # the weekly compaction ran at the start of this Monday
    daily = hour.replace(hour=0)  # the daily compaction ran at the start of this day
    p_from = hour - shadow.PRICE_WINDOW - DAY
    s_from = hour - timedelta(days=2)
    r_from = hour - timedelta(days=paper.GRADE_DAYS + 2)

    def put(name, sql, part):
        t = con.sql(sql).to_arrow_table()
        if t.num_rows:
            lake.write(name, t, mode="append", partition_by=[part])

    def ts(t):
        return f"timestamptz '{t.isoformat()}'"

    # prices: one file a day before the weekly compaction, then one per hour
    d = p_from.replace(hour=0)
    while d < weekly:
        put(PRICES, f"select * from prices where bucket_start >= {ts(d)} and bucket_start < "
            f"{ts(min(d + DAY, weekly))}", "bucket_date")
        d += DAY
    t = weekly
    while t < hour:
        put(PRICES, f"select * from prices where bucket_start >= {ts(t)} and bucket_start < "
            f"{ts(t + HOUR)}", "bucket_date")
        t += HOUR
    # the mart's idea rows: by day before the weekly compaction, then one commit per hour
    d = s_from.replace(hour=0)
    while d < min(weekly, hour):
        e = min(d + DAY, weekly)
        put(SNAPSHOT, f"select * from ideas where snapshot_at >= {ts(d)} and snapshot_at < "
            f"{ts(e)}", "snapshot_date")
        d = e
    t = max(weekly, s_from.replace(hour=0))
    while t <= hour:
        put(SNAPSHOT, f"select * from ideas where snapshot_at = {ts(t)}", "snapshot_date")
        t += HOUR
    # the record: compacted by day up to today's compaction, then one commit per run
    first_hourly = daily - timedelta(hours=25)  # score_paper runs after compact_daily
    d = r_from.replace(hour=0)
    while d < first_hourly:
        e = min(d + DAY, first_hourly)
        put(paper.RECORD, f"select * from scored where snapshot_at >= {ts(d)} and snapshot_at < "
            f"{ts(e)}", "snapshot_date")
        d = e
    t = first_hourly
    while t <= hour - timedelta(hours=25):
        put(paper.RECORD, f"select * from scored where snapshot_at = {ts(t)}", "snapshot_date")
        t += HOUR


def shadow_rows(hours, sha):
    """A logged hour's shape: 100 rows per hour (synthetic values; only the files matter)."""
    rows = [{"snapshot_at": h, "snapshot_date": h.date(), "item_id": i, "idea_rank": i,
             "p_model": 0.5, "p_baseline": 0.5, "loss_size": 1.0, "score": 1.0,
             "candidate_rank": i if i <= 10 else None, "model_version": "casual-v2/2026-12-19",
             "artefact_sha256": sha, "logged_at": h + timedelta(minutes=12)}
            for h in hours for i in range(1, 101)]
    return pa.Table.from_pylist(rows, schema=shadow.SCHEMA)


def build_shadow_log(lake, hour, sha):
    """A week and more of the shadow's own commits: one file a day before the weekly
    compaction, one per hour since, up to the hour before."""
    weekly = monday(hour)
    d = weekly - timedelta(days=7)
    while d < weekly:
        lake.write(shadow.TABLE, shadow_rows([d + k * HOUR for k in range(24)], sha),
                   mode="append", partition_by=["snapshot_date"])
        d += DAY
    t = weekly
    while t < hour:
        lake.write(shadow.TABLE, shadow_rows([t], sha), mode="append",
                   partition_by=["snapshot_date"])
        t += HOUR


def files(root, table):
    return sum(1 for p in (root / table).rglob("*.parquet") if "_delta_log" not in str(p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--hours", default="2026-12-14T01:00:00+00:00,2026-12-17T12:00:00+00:00,"
                                        "2026-12-13T23:00:00+00:00")
    args = ap.parse_args()
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.sql(f"create view scored as select * from read_parquet('{args.data}/paper_scored.parquet')")
    con.sql(f"create view ideas as select * from read_parquet('{args.data}/market_snapshot.parquet') "
            "where is_idea")
    con.sql("create view prices as select bucket_start, cast(bucket_start as date) bucket_date, "
            "item_id, avg_high_price, high_volume, avg_low_price, low_volume, 'jagex' regime_id, "
            f"'x' raw_sha256 from read_parquet('{args.data}/prices_5m.parquet')")
    results = []
    for h in [datetime.fromisoformat(x) for x in args.hours.split(",")]:
        root = args.work / h.strftime("%Y%m%dT%H")
        shutil.rmtree(root, ignore_errors=True)
        local = Lake(root=str(root), store=LocalStore(root))
        t0 = time.time()
        build_layout(con, local, h)
        build_shadow_log(local, h, shadow.load_model()["sha256"])
        # the hour before was logged by the run before (one shadow file in the table already)
        proc, port, ops = serve(root)
        options = {"AWS_ENDPOINT_URL": f"http://127.0.0.1:{port}",
                   "AWS_REGION": "auto", "AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "x",
                   "AWS_ALLOW_HTTP": "true", "aws_conditional_put": "etag"}
        lake = Lake(root=f"s3://{BUCKET}", store=LocalStore(root), storage_options=options)
        ctx = Context(lake=lake, client=None, now=lambda: datetime.now(UTC), run_id="cost")
        before = shadow.shadow_casual_v2(ctx, h - 2 * HOUR, h - HOUR)  # the run before
        ops.take()
        t1 = time.time()
        out = shadow.shadow_casual_v2(ctx, h - HOUR, h)
        seconds = time.time() - t1
        counted = classes(ops.take())
        again = shadow.shadow_casual_v2(ctx, h - HOUR, h)  # the :26 run of the same hour
        rerun = classes(ops.take())
        proc.terminate()
        line = {"hour": str(h), "weekday": h.strftime("%A"),
                "files": {t: files(root, t) for t in (PRICES, SNAPSHOT, paper.RECORD, shadow.TABLE)},
                "previous_hour": before, "run": out, "ops": counted, "seconds": round(seconds, 1),
                "rerun_same_hour": {"result": again, "ops": rerun},
                "layout_seconds": round(t1 - t0)}
        print(json.dumps(line, default=str), flush=True)
        results.append(line)
    a = [r["ops"]["class_a"] for r in results]
    b = [r["ops"]["class_b"] for r in results]
    print(json.dumps({"class_a": {"min": min(a), "max": max(a)},
                      "class_b": {"min": min(b), "max": max(b)},
                      "per_month_at_744_runs": {"class_a_max": max(a) * 744,
                                                "class_b_max": max(b) * 744},
                      "share_of_free_tier_at_max": {
                          "class_a": round(max(a) * 744 / cost_guard.FREE_CLASS_A, 4),
                          "class_b": round(max(b) * 744 / cost_guard.FREE_CLASS_B, 4)}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
