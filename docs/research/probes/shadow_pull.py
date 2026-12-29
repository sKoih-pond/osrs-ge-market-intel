"""Read-only pull of the lake tables that judge casual-v2's shadow week
(docs/registrations/casual-v2-shadow.md).

Every request is a signed GET to R2: a ListObjectsV2 page (Class A) or a GetObject (Class B).
Nothing is written to the bucket. For each table the tool mirrors the Delta log from its newest
checkpoint, opens the mirror with deltalake to learn the live data files, and projects the whole
pull against the caps before it fetches any data file. Each attempt goes in a ledger before it is
sent, so a resumed run spends from the same budget and a failed attempt still counts.

    PYTHONPATH=src python docs/research/probes/shadow_pull.py pull --out DIR [--plan-only]
        [--deadline 2026-12-29T06:03:00Z] [--need-scored-through 2026-12-27T23:00:00Z]
    PYTHONPATH=src python docs/research/probes/shadow_pull.py selftest

The pull reads CLOUDFLARE_ACCOUNT_ID, R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY from the
environment, never from the repo (ADR-0014). It prints no URL, and it masks any 32-hex string,
because the account ID is part of the R2 host name. The pulled data is CC BY-NC-SA: keep DIR out
of git (ADR-0013).

Exit codes: 0 done (or the plan printed), 2 a failed request or unsafe input, 3 the deadline
passed, 4 a cap would be passed, 5 the paper record is not yet scored through the needed hour.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from deltalake import DeltaTable

from ge_intel import cost_guard
from ge_intel.objects import sign_v4

BUCKET = "ge-intel-lake"
# Pulled in this order: the run log first, so the coverage check runs before the big tables.
TABLES: dict[str, list | None] = {
    "ops/task_runs": None,
    "gold/shadow_scores": None,
    "gold/paper_record": None,
    "silver/wiki_5m_buckets": None,
    "gold/market_snapshot": [("is_idea", "=", True)],
    "silver/prices_5m": None,
}
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
COMMIT = re.compile(r"^(\d{20})\.json$")
CHECKPOINT = re.compile(r"^(\d{20})\.checkpoint\.parquet$")
OTHER_CHECKPOINT = re.compile(r"^\d{20}\.checkpoint\..+$")  # multi-part or v2: not supported
SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9_=.-]+$")
HEX32 = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32}(?![0-9A-Fa-f])")
# Reader features that change which bytes or rows are live: the mirror would be wrong with them.
UNSUPPORTED_READER_FEATURES = {"deletionVectors", "columnMapping", "v2Checkpoint"}


class Stop(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def mask(text: str, secrets: tuple[str, ...] = ()) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "<masked>")
    return HEX32.sub("<masked>", text)


def safe_path(path: str) -> bool:
    """A data file's path as the log gives it: relative, plain characters, no `.` or `..`. The
    log is read from the bucket, so this is the trust boundary for every local file written."""
    parts = path.split("/")
    return all(p not in ("", ".", "..") and SAFE_SEGMENT.match(p) for p in parts)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect surfaces as an HTTPError and stops the pull


class Puller:
    def __init__(
        self,
        endpoint,
        bucket,
        key_id,
        secret,
        out: Path,
        max_a: int,
        max_b: int,
        deadline: datetime | None = None,
        page_size: int = 1000,
        secrets=(),
    ):
        self.endpoint, self.bucket = endpoint.rstrip("/"), bucket
        self.key_id, self.secret = key_id, secret
        self.out, self.max_a, self.max_b = out, max_a, max_b
        self.deadline, self.page_size = deadline, page_size
        self.secrets = tuple(secrets)
        # No proxy, even a system one: only R2 sees the account's host.
        self.opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
        out.mkdir(parents=True, exist_ok=True)
        self.ledger = out / "ledger.jsonl"
        self.counts: Counter = Counter()
        self.by_op: Counter = Counter()
        if self.ledger.exists():
            for line in self.ledger.read_text().splitlines():
                row = json.loads(line)
                self.counts[row["class"]] += 1
                self.by_op[row["op"]] += 1

    def say(self, text: str) -> None:
        print(mask(text, self.secrets), flush=True)

    # One request function, GET only. The cap and deadline are checked, and the attempt written
    # to the ledger, before anything is sent.
    def _charge(self, op: str, what: str) -> None:
        if self.deadline is not None and datetime.now(UTC) >= self.deadline:
            raise Stop(3, f"the deadline passed before {op} {what}")
        cls = cost_guard.op_class(op)
        cap = {"A": self.max_a, "B": self.max_b}[cls]
        if self.counts[cls] + 1 > cap:
            raise Stop(4, f"the Class {cls} cap of {cap} would be passed by {op} {what}")
        with self.ledger.open("a") as f:
            row = {"at": datetime.now(UTC).isoformat(), "op": op, "class": cls, "what": what}
            f.write(json.dumps(row) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.counts[cls] += 1
        self.by_op[op] += 1

    def get(
        self,
        op: str,
        key: str = "",
        query: str = "",
        dest: Path | None = None,
        size: int | None = None,
        allow_404: bool = False,
    ) -> bytes | None:
        assert op in ("GetObject", "ListObjectsV2")
        path = f"/{self.bucket}" + (f"/{urllib.parse.quote(key, safe='/~')}" if key else "")
        url = self.endpoint + path + (f"?{query}" if query else "")
        what = key or f"list {urllib.parse.parse_qs(query).get('prefix', [''])[0]}"
        for attempt in range(3):  # the first try and at most two retries, all counted
            self._charge(op, what)
            now = datetime.now(UTC)
            headers = {
                "host": urllib.parse.urlsplit(self.endpoint).netloc,
                "x-amz-date": now.strftime("%Y%m%dT%H%M%SZ"),
                "x-amz-content-sha256": EMPTY_SHA256,
            }
            headers["authorization"] = sign_v4(
                "GET", url, headers, EMPTY_SHA256, self.key_id, self.secret, "auto", now
            )
            request = urllib.request.Request(url, headers=headers, method="GET")
            assert request.get_method() == "GET"
            try:
                with self.opener.open(request, timeout=120) as reply:
                    if reply.status != 200:
                        raise Stop(2, f"{op} {what}: HTTP {reply.status}")
                    if dest is None:
                        return reply.read()
                    part = dest.with_name(dest.name + ".part")
                    part.parent.mkdir(parents=True, exist_ok=True)
                    with part.open("wb") as f:
                        shutil.copyfileobj(reply, f, 1 << 20)
                    got = part.stat().st_size
                    length = reply.headers.get("Content-Length")
                    if length is not None and got != int(length):  # a short body: retry
                        raise http.client.IncompleteRead(b"", int(length) - got)
                    if size is not None and got != size:
                        raise Stop(2, f"{what}: {got} bytes arrived, the log says {size}")
                    os.replace(part, dest)
                    return None
            except urllib.error.HTTPError as exc:
                if exc.code == 404 and allow_404:
                    return None
                if exc.code >= 500 and attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                code = re.search(rb"<Code>([A-Za-z]+)</Code>", exc.read()[:2000] or b"")
                name = code[1].decode() if code else ""
                raise Stop(2, f"{op} {what}: HTTP {exc.code} {name}".rstrip()) from None
            except (
                urllib.error.URLError,
                TimeoutError,
                ConnectionError,
                http.client.HTTPException,
            ) as exc:
                if attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise Stop(2, f"{op} {what}: {type(exc).__name__}: {exc}") from None
        raise AssertionError("unreachable")

    def list_keys(self, prefix: str, start_after: str | None) -> list[str]:
        keys, token = [], None
        while True:
            q = {"list-type": "2", "prefix": prefix, "max-keys": str(self.page_size)}
            if start_after:
                q["start-after"] = start_after
            if token:
                q["continuation-token"] = token
            query = urllib.parse.urlencode(sorted(q.items()), quote_via=urllib.parse.quote)
            body = self.get("ListObjectsV2", query=query)
            fields: dict[str, list[str]] = {}
            for el in _xml(body).iter():
                fields.setdefault(el.tag.rsplit("}", 1)[-1], []).append(el.text or "")
            keys += fields.get("Key", [])
            if fields.get("IsTruncated", ["false"])[0] != "true":
                return keys
            token = fields["NextContinuationToken"][0]

    def mirror_log(self, table: str) -> Path:
        """The table's log from its newest checkpoint, copied to `mirror/<table>/_delta_log`. A
        finished mirror is reused, so a resumed pull reads the same pinned version."""
        root = self.out / "mirror" / table
        done = root / ".log_complete"
        if done.exists():
            return root
        log = root / "_delta_log"
        if log.exists():
            shutil.rmtree(log)  # an unfinished mirror from an earlier run: start it again
        log.mkdir(parents=True)
        prefix = f"{table}/_delta_log/"
        hint = self.get("GetObject", prefix + "_last_checkpoint", allow_404=True)
        checkpoints, after = set(), None
        if hint is not None:
            meta = json.loads(hint)
            if meta.get("parts"):
                raise Stop(2, f"{table}: a multi-part checkpoint, not supported")
            checkpoints.add(int(meta["version"]))
            after = f"{prefix}{int(meta['version']):020d}.checkpoint.parquet"
        names = [k[len(prefix) :] for k in self.list_keys(prefix, after) if k.startswith(prefix)]
        commits = []
        for name in names:
            if m := CHECKPOINT.match(name):
                checkpoints.add(int(m[1]))
            elif OTHER_CHECKPOINT.match(name):
                raise Stop(2, f"{table}: checkpoint {name} is multi-part or v2, not supported")
            elif m := COMMIT.match(name):
                commits.append(int(m[1]))
        base = max(checkpoints) if checkpoints else None
        start = 0 if base is None else base + 1
        need = sorted(v for v in commits if v >= start)
        if need != list(range(start, start + len(need))) or (base is None and not need):
            raise Stop(2, f"{table}: the log is not whole from version {start}")
        if base is not None:
            name = f"{base:020d}.checkpoint.parquet"
            self.get("GetObject", prefix + name, dest=log / name)
        for v in need:
            name = f"{v:020d}.json"
            self.get("GetObject", prefix + name, dest=log / name)
        done.write_text(
            json.dumps({"checkpoint": base, "commits": need, "at": datetime.now(UTC).isoformat()})
        )
        return root

    def live_files(self, table: str, root: Path) -> tuple[DeltaTable, list[tuple[str, int]]]:
        dt = DeltaTable(str(root))
        protocol = dt.protocol()
        features = set(protocol.reader_features or ())
        if protocol.min_reader_version == 2 or features & UNSUPPORTED_READER_FEATURES:
            raise Stop(2, f"{table}: reader protocol {protocol} is not supported")
        adds = pa.table(dt.get_add_actions(flatten=True))
        files = list(
            zip(adds.column("path").to_pylist(), adds.column("size_bytes").to_pylist(), strict=True)
        )
        for path, _ in files:
            if not safe_path(path):
                raise Stop(2, f"{table}: unsafe data file path {path!r}")
        return dt, files

    def missing(self, root: Path, files) -> list[tuple[str, int]]:
        return [
            (p, n)
            for p, n in files
            if not ((root / p).is_file() and (root / p).stat().st_size == n)
        ]

    def fetch(self, table: str, root: Path, files) -> None:
        base = root.resolve()
        for path, size in self.missing(root, files):
            dest = root / path
            if not dest.resolve().is_relative_to(base):
                raise Stop(2, f"unsafe path {path}")
            self.get("GetObject", f"{table}/{path}", dest=dest, size=size)

    def materialise(self, table: str, root: Path, filters, n_files: int) -> dict:
        """The table as deltalake's `to_pyarrow_table(filters=...)` gives it (the way
        `paper.pull` writes its cache), streamed in batches to keep memory low."""
        dt = DeltaTable(str(root))
        dataset = dt.to_pyarrow_dataset()
        expr = pq.filters_to_expression(filters) if filters else None
        dest = self.out / f"{table.replace('/', '__')}.parquet"
        part = dest.with_name(dest.name + ".part")
        rows = 0
        with pq.ParquetWriter(str(part), dataset.schema) as writer:
            for batch in dataset.to_batches(filter=expr):
                if batch.num_rows:
                    writer.write_batch(batch)
                    rows += batch.num_rows
        os.replace(part, dest)
        digest = hashlib.sha256()
        with dest.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                digest.update(chunk)
        return {
            "version": dt.version(),
            "files": n_files,
            "rows": rows,
            "sha256": digest.hexdigest(),
        }


def _xml(body: bytes):
    import xml.etree.ElementTree as ET

    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        raise Stop(2, "a listing reply carried a DTD")
    return ET.fromstring(body)


def scored_through(task_runs: Path) -> datetime | None:
    """The newest hour any successful score_paper run reports in `$.last_hour`."""
    t = pq.read_table(task_runs, columns=["task", "status", "detail"])
    best = None
    for task, status, detail in zip(
        *(t.column(c).to_pylist() for c in t.column_names), strict=True
    ):
        if task != "score_paper" or status != "success" or not detail:
            continue
        last = json.loads(detail).get("last_hour")
        if last:
            hour = datetime.fromisoformat(last.replace("Z", "+00:00"))
            hour = hour.replace(tzinfo=UTC) if hour.tzinfo is None else hour.astimezone(UTC)
            best = hour if best is None or hour > best else best
    return best


def tool_commit() -> str | None:
    try:
        here = Path(__file__).resolve().parent
        return subprocess.run(
            ["git", "-C", str(here), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def pull(
    p: Puller, plan_only: bool, need_scored_through: datetime | None, tables: dict = TABLES
) -> int:
    mirrors = {t: p.mirror_log(t) for t in tables}
    # The versions are pinned when the last log mirror completes (in this run or a resumed one).
    pinned = max(json.loads((r / ".log_complete").read_text())["at"] for r in mirrors.values())
    log_b, log_a = p.counts["B"], p.counts["A"]
    plan, total_files, total_bytes, todo = {}, 0, 0, 0
    live = {}
    for table, root in mirrors.items():
        dt, files = p.live_files(table, root)
        live[table] = files
        need = p.missing(root, files)
        todo += len(need)
        size = sum(n for _, n in files)
        total_files += len(files)
        total_bytes += size
        plan[table] = {
            "version": dt.version(),
            "files": len(files),
            "to_fetch": len(need),
            "bytes": size,
            "partitions": dt.metadata().partition_columns,
            "reader": dt.protocol().min_reader_version,
        }
    projected_b = p.counts["B"] + todo
    p.say(
        json.dumps(
            {
                "log_requests": {"A": log_a, "B": log_b},
                "tables": plan,
                "projected": {
                    "A": p.counts["A"],
                    "B": projected_b,
                    "data_files": total_files,
                    "bytes": total_bytes,
                },
                "caps": {"A": p.max_a, "B": p.max_b},
            },
            indent=1,
        )
    )
    if projected_b > p.max_b or p.counts["A"] > p.max_a:
        raise Stop(4, f"the projection ({projected_b} Class B) is over the cap, nothing fetched")
    if plan_only:
        return 0
    meta = {}
    for table, root in mirrors.items():
        p.fetch(table, root, live[table])
        meta[table] = p.materialise(table, root, tables[table], len(live[table]))
        p.say(f"{table}: {meta[table]['rows']} rows from {meta[table]['files']} files")
        if table == "ops/task_runs" and need_scored_through is not None:
            through = scored_through(p.out / "ops__task_runs.parquet")
            if through is None or through < need_scored_through:
                raise Stop(
                    5,
                    f"the record is scored through {through}, not yet "
                    f"{need_scored_through.isoformat()}",
                )
    (p.out / "pull.json").write_text(
        json.dumps(
            {
                "pulled_at": pinned,
                "finished_at": datetime.now(UTC).isoformat(),
                "tool_commit": tool_commit(),
                "requests": {
                    "class_a": p.counts["A"],
                    "class_b": p.counts["B"],
                    "by_operation": dict(p.by_op),
                },
                "tables": meta,
            },
            indent=1,
        )
    )
    p.say(json.dumps({"class_a": p.counts["A"], "class_b": p.counts["B"]}))
    return 0


def parse_time(text: str) -> datetime:
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise argparse.ArgumentTypeError("give a UTC offset, e.g. 2026-12-29T06:03:00Z")
    return t.astimezone(UTC)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("pull")
    pp.add_argument("--out", type=Path, required=True)
    pp.add_argument("--plan-only", action="store_true")
    pp.add_argument("--max-class-a", type=int, default=50)
    pp.add_argument("--max-class-b", type=int, default=2000)
    pp.add_argument("--deadline", type=parse_time)
    pp.add_argument("--need-scored-through", type=parse_time)
    sub.add_parser("selftest")
    args = ap.parse_args(argv)
    if args.cmd == "selftest":
        return selftest()
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "")
    key_id = os.environ.get("R2_ACCESS_KEY_ID", "")
    secret = os.environ.get("R2_SECRET_ACCESS_KEY", "")
    if not (account and key_id and secret):
        print(
            "CLOUDFLARE_ACCOUNT_ID, R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY must be set",
            file=sys.stderr,
        )
        return 2
    secrets = (account, key_id, secret)
    try:
        p = Puller(
            f"https://{account}.r2.cloudflarestorage.com",
            BUCKET,
            key_id,
            secret,
            args.out,
            args.max_class_a,
            args.max_class_b,
            args.deadline,
            secrets=secrets,
        )
        code = pull(p, args.plan_only, args.need_scored_through)
        p.say(json.dumps({"requests": {"A": p.counts["A"], "B": p.counts["B"]}}))
        return code
    except Stop as stop:
        print(mask(f"stopped: {stop}", secrets), file=sys.stderr)
        return stop.code
    except BaseException as exc:  # never a traceback: it could carry the host name
        print(mask(f"failed: {type(exc).__name__}: {exc}", secrets), file=sys.stderr)
        return 2


# The runnable check: a small local lake served by the counting server from shadow_r2_cost.py.


def _lake(root: Path) -> dict[str, Path]:
    from deltalake import write_deltalake

    def write(name, batches, partition_by=None, checkpoint_at=(), hint=None):
        path = root / name
        for i, rows in enumerate(batches):
            write_deltalake(str(path), pa.table(rows), mode="append", partition_by=partition_by)
            if i in checkpoint_at:
                DeltaTable(str(path)).create_checkpoint()
        if hint is not None:  # a stale `_last_checkpoint`, as a crashed writer could leave
            text = (path / "_delta_log" / "_last_checkpoint").read_text()
            meta = json.loads(text)
            meta["version"] = hint
            (path / "_delta_log" / "_last_checkpoint").write_text(json.dumps(meta))
        return path

    hour = datetime(2026, 12, 20, tzinfo=UTC)
    runs = [
        {
            "task": ["score_paper", "publish"],
            "status": ["success", "success"],
            "detail": [json.dumps({"last_hour": (hour + timedelta(hours=i)).isoformat()}), "{}"],
            "interval_end": [hour + timedelta(hours=i)] * 2,
        }
        for i in range(13)
    ]
    shadow = [
        {
            "snapshot_at": [hour + timedelta(hours=i)] * 3,
            "item": [1, 2, 3],
            "p_model": [0.1 * i, 0.2, 0.3],
            "snapshot_date": [(hour + timedelta(hours=i)).date()] * 3,
        }
        for i in range(23)
    ]
    ideas = [
        {
            "item": [1, 2],
            "is_idea": [True, False],
            "snapshot_date": [(hour + timedelta(days=i)).date()] * 2,
        }
        for i in range(4)
    ]
    return {
        "ops/task_runs": write("ops/task_runs", runs, checkpoint_at=(10,)),
        "gold/shadow_scores": write(
            "gold/shadow_scores", shadow, ["snapshot_date"], checkpoint_at=(10, 20), hint=10
        ),
        "gold/paper_record": write("gold/paper_record", [{"x": [1]}, {"x": [2]}]),
        "silver/wiki_5m_buckets": write("silver/wiki_5m_buckets", [{"b": [1]}], checkpoint_at=(0,)),
        "gold/market_snapshot": write("gold/market_snapshot", ideas, ["snapshot_date"]),
        "silver/prices_5m": write("silver/prices_5m", [{"p": list(range(50))}] * 3),
    }


def selftest() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import shadow_r2_cost as cost

    assert safe_path("snapshot_date=2026-12-21/part-00000-a1.c000.snappy.parquet")
    for bad in ("../x", "a/../b", "/abs", "s3://b/k", "a//b", "a/./b", "a b", "a%2Fb", ""):
        assert not safe_path(bad), bad
    host = "https://" + "0123456789abcdef" * 2 + ".r2.example"
    assert "0123456789abcdef" * 2 not in mask(host)
    assert mask("abc", ("abc",)) == "<masked>"

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        tables = _lake(tmp / "lake")
        proc, port, ops = cost.serve(tmp / "lake")
        try:
            ops.take()
            endpoint = f"http://127.0.0.1:{port}"

            def puller(out, max_a=50, max_b=2000, deadline=None):
                return Puller(
                    endpoint, "lake", "x", "x", tmp / out, max_a, max_b, deadline, page_size=4
                )

            need = datetime(2026, 12, 20, 12, tzinfo=UTC)
            # 1. A whole pull: the files equal direct reads, the ledger equals the server.
            p = puller("one")
            assert pull(p, False, need) == 0
            seen = cost.classes(ops.take())
            assert (seen["class_a"], seen["class_b"]) == (p.counts["A"], p.counts["B"]), seen
            rows = [json.loads(x) for x in p.ledger.read_text().splitlines()]
            data_gets = [
                r for r in rows if r["op"] == "GetObject" and "_delta_log" not in r["what"]
            ]
            n_files = 0
            for name, path in tables.items():
                want = DeltaTable(str(path)).to_pyarrow_table(filters=TABLES[name])
                got = pq.read_table(tmp / "one" / f"{name.replace('/', '__')}.parquet")
                assert got.schema == want.schema, name
                key = lambda r: json.dumps(r, sort_keys=True, default=str)  # noqa: E731
                assert sorted(map(key, got.to_pylist())) == sorted(map(key, want.to_pylist()))
                n_files += pa.table(DeltaTable(str(path)).get_add_actions(flatten=True)).num_rows
            assert len(data_gets) == n_files, (len(data_gets), n_files)
            meta = json.loads((tmp / "one" / "pull.json").read_text())
            assert meta["requests"]["class_b"] == p.counts["B"]
            assert meta["tables"]["gold/market_snapshot"]["rows"] == 4  # ideas only
            # The stale hint was followed by the listing to the newer checkpoint.
            done = json.loads((tmp / "one/mirror/gold/shadow_scores/.log_complete").read_text())
            assert done["checkpoint"] == 20 and done["commits"] == [21, 22], done
            # The table with no checkpoint was mirrored from version 0.
            done = json.loads((tmp / "one/mirror/gold/paper_record/.log_complete").read_text())
            assert done == {**done, "checkpoint": None, "commits": [0, 1]}

            # 2. Resuming a finished pull sends nothing.
            p2 = puller("one")
            before = dict(p2.counts)
            assert pull(p2, False, need) == 0
            assert sum(ops.take().values()) == 0 and dict(p2.counts) == before

            # 3. A projection over the cap stops before any data file is fetched.
            p3 = puller("cap", max_b=40)
            try:
                pull(p3, False, need)
                raise AssertionError("no stop")
            except Stop as stop:
                assert stop.code == 4, stop
            seen = cost.classes(ops.take())
            assert seen["class_b"] == p3.counts["B"] <= 40, seen
            rows = [json.loads(x) for x in p3.ledger.read_text().splitlines()]
            assert all("_delta_log" in r["what"] or r["op"] == "ListObjectsV2" for r in rows)

            # 4. A passed deadline stops before any request.
            p4 = puller("late", deadline=datetime.now(UTC) - timedelta(seconds=1))
            try:
                pull(p4, False, need)
                raise AssertionError("no stop")
            except Stop as stop:
                assert stop.code == 3, stop
            assert sum(ops.take().values()) == 0 and not p4.ledger.exists()

            # 5. A record not scored far enough stops after the run log, before the rest.
            p5 = puller("early")
            try:
                pull(p5, False, need + timedelta(days=1))
                raise AssertionError("no stop")
            except Stop as stop:
                assert stop.code == 5, stop
            ops.take()
            assert not (tmp / "early" / "gold__shadow_scores.parquet").exists()

            # 6. A missing key is a stop, except `_last_checkpoint`; the attempt is counted.
            p6 = puller("missing")
            try:
                p6.get("GetObject", "gold/nothing/here.parquet")
                raise AssertionError("no stop")
            except Stop as stop:
                assert stop.code == 2 and "404" in str(stop), stop
            assert p6.counts["B"] == 1 and ops.take()["GetObject|gold/nothing"] == 1
        finally:
            proc.terminate()
    print("selftest passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
