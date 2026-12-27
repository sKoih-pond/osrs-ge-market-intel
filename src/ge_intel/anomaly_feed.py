"""The anomaly feed (AT6, plan step 8): `anomaly-v1` alerts on grade A or B data, one entry per
episode, published with the hour as `ge/data/v1/anomalies.json`.

`publish` calls `feed` before it deploys. The feed is optional, and `feed` never raises:
- a fault, a broken contract, a timeout or the kill switch all publish an unavailable document;
- the hour still goes live (AT4), as with the Execution grade and the paper record.

**Reads.** The scan needs each item's previous 7 days of 5-minute prices, which the build never
reads (dbt reads 24 hours). So the feed reads 193 hours of `silver/prices_5m`: the feed's 24
hours, the hour before them, and 168 hours of history. It also reads the mart's Data grades for
the hours before today's partition, which `publish` already holds. Outages come from the bucket
manifest `publish` reads. Nothing is written and no state is carried between runs, so a re-run
gives the same feed. The cost is counted in `docs/research/probes/anomaly_r2_cost.py`.

**Time.** Against R2 the reads and the scan run in a spawned child process, stopped at a time
limit (`run_limited`) that never passes the run's budget, so a slow store or a slow scan costs
the feed its hour, never the hour's deploy.
The child also holds the prices, so their memory is freed when it exits.

**Gate.** An alert enters the feed only when the mart graded both of its checked hours A or B.
The scan's `grade_c` rule already holds back C. An hour with no grade is not "A or B", so it is
left out too and counted as `grade_unknown_hours`. The scan's seven reasons are unchanged.

**Episodes.** An episode is a run of feed alerts for one item, the same way, in consecutive
hours. A held-back or gated hour ends it, and the next alert starts a new one, as in
`docs/evidence/anomaly_v1.md`. Its figures are its latest alert's; held-back rows never supply
a figure, extend an episode or mark it ongoing.
"""

from __future__ import annotations

import dataclasses
import json
import multiprocessing
import os
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from ge_intel import anomaly
from ge_intel.build import SNAPSHOT
from ge_intel.ingest import PRICES
from ge_intel.policies import CASUAL_V1
from ge_intel.timegrid import HOUR, iso

CONTRACT_VERSION = "1.0.0"
FEED_HOURS = 24  # alerts from the last 24 hours
# Prices for the feed's first hour, the hour before it and their 7-day history: 193 hours.
READ_WINDOW = timedelta(hours=anomaly.HISTORY_HOURS + FEED_HOURS + 1)
MAX_EPISODES = 100  # the strongest are listed; the counts cover every episode
GRADED = ("A", "B")
SWITCH = "GE_ANOMALY_FEED"  # "off" publishes the feed as unavailable: the kill switch
# The reads and the scan, stopped after this long: measured at about 10 to 12 s in all on a
# laptop over production's file layout. Never past the run's budget (tasks.RUN_BUDGET): the
# feed runs before the deploy, and the deploy needs the minutes the budget leaves before the
# step's 12-minute timeout, or the hour itself is lost.
LIMIT = timedelta(seconds=90)
MIN_SECONDS = 15  # less time than this left: the feed skips its hour
PRICE_COLUMNS = [
    "bucket_start",
    "item_id",
    "avg_high_price",
    "high_volume",
    "avg_low_price",
    "low_volume",
    "regime_id",
]
MART_COLUMNS = ["item_id", "snapshot_at", "price_window_start", "data_grade", "name"]


class FeedUnavailable(RuntimeError):
    """The feed is not published this hour; `reason` is the published code."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(detail or reason)
        self.reason = reason


# --------------------------------------------------------------------------- reads


def _dates(first: datetime, last: datetime) -> list:
    return [first.date() + timedelta(days=d) for d in range((last.date() - first.date()).days + 1)]


def read_prices(lake, end: datetime) -> pa.Table:
    first = end - READ_WINDOW
    table = lake.read(
        PRICES,
        columns=PRICE_COLUMNS,
        filters=[
            ("bucket_date", "in", _dates(first, end - timedelta(microseconds=1))),
            ("bucket_start", ">=", first),
            ("bucket_start", "<", end),
        ],
    )
    if table is None:
        raise FeedUnavailable("failed", "no prices table")
    return table


def mart_window(end: datetime) -> tuple[datetime, datetime]:
    """The mart rows that grade the feed's checked hours: `snapshot_at` from the end of the
    hour before the feed's first hour to the end of its last."""
    return end - timedelta(hours=FEED_HOURS), end


def read_earlier_grades(lake, end: datetime) -> pa.Table | None:
    """The mart rows of the window that sit before `end`'s day partition, which `publish` has
    already read (`snapshot_date` is the date of `snapshot_at`)."""
    first, _ = mart_window(end)
    days = [d for d in _dates(first, end) if d < end.date()]
    if not days:
        return None
    return lake.read(
        SNAPSHOT,
        columns=MART_COLUMNS,
        filters=[
            ("snapshot_date", "in", days),
            ("snapshot_at", ">=", first),
            ("policy_id", "=", CASUAL_V1.id),
        ],
    )


def mart_rows(today: pa.Table | None, end: datetime) -> pa.Table:
    """The window's rows of today's partition, from the table `publish` read."""
    first, last = mart_window(end)
    if today is None or today.num_rows == 0:
        return pa.table({c: pa.array([], t) for c, t in _MART_TYPES.items()})
    keep = pc.and_(
        pc.and_(
            pc.greater_equal(today["snapshot_at"], pa.scalar(first, anomaly.TS)),
            pc.less_equal(today["snapshot_at"], pa.scalar(last, anomaly.TS)),
        ),
        pc.equal(today["policy_id"], CASUAL_V1.id),
    )
    return today.filter(keep).select(MART_COLUMNS)


_MART_TYPES = {
    "item_id": pa.int32(),
    "snapshot_at": anomaly.TS,
    "price_window_start": anomaly.TS,
    "data_grade": pa.string(),
    "name": pa.string(),
}


def outages_from(manifest: pa.Table) -> pa.Table:
    """The manifest's outage bucket starts, as `anomaly.scan` takes them."""
    rows = manifest.filter(pc.equal(manifest["status"], "outage"))
    return pa.table({"bucket_start": rows["bucket_start"].cast(anomaly.TS)})


def grades_from(mart: list[dict]) -> pa.Table:
    """(item_id, hour, data_grade), the hour keyed on the price window's start: the mart row
    whose `snapshot_at` is T + 1h grades hour T (docs/evidence/anomaly_v1.md)."""
    rows = [
        {"item_id": r["item_id"], "hour": r["price_window_start"], "data_grade": r["data_grade"]}
        for r in mart
    ]
    return pa.Table.from_pylist(rows, schema=anomaly.GRADES_SCHEMA)


# --------------------------------------------------------------------------- the feed body


def check_unique(prices: pa.Table) -> None:
    """One row per item and bucket, or no feed: the scan counts rows, so a bucket stored twice
    would count as two trades and two buckets, and a doubled spike would survive the trim
    (review round 3). The daily duplicate check comes after `publish`, so the feed checks."""
    keys = prices.group_by(["item_id", "bucket_start"]).aggregate([([], "count_all")])
    if keys.num_rows != prices.num_rows:
        raise FeedUnavailable("failed", f"{prices.num_rows - keys.num_rows} duplicate price rows")


def body(prices: pa.Table, mart: list[dict], manifest: pa.Table, end: datetime) -> dict:
    """The scan over the feed's hours, gated and grouped into episodes."""
    check_unique(prices)
    grades = grades_from(mart)
    alerts, held = anomaly.scan(
        prices,
        end - timedelta(hours=FEED_HOURS),
        end,
        outages=outages_from(manifest),
        grades=grades,
    )
    names = {r["item_id"]: r["name"] for r in mart if r["name"]}
    return summarise(alerts.to_pylist(), held.to_pylist(), mart, names, end)


def gate(alerts: list[dict], mart: list[dict]) -> tuple[list[dict], int]:
    """The alerts whose two checked hours are both graded A or B, and how many were left out.
    A C never reaches here (the scan's `grade_c` rule holds it back), so what is left out had
    no grade. A shown alert carries the worse of its two grades, and names the hour before's
    when it differs, so the card never shows a better grade than the gate relied on."""
    grade: dict = {}
    for r in mart:  # of two rows for one item-hour, the worse, as the scan takes it
        key = (r["item_id"], r["price_window_start"])
        grade[key] = max(grade.get(key) or "", r["data_grade"] or "") or None
    shown = []
    for a in alerts:
        before = grade.get((a["item_id"], a["hour"] - HOUR))
        now = grade.get((a["item_id"], a["hour"]))
        if before not in GRADED or now not in GRADED:
            continue
        if before == now:
            shown.append(a)
        else:
            evidence = [*a["evidence"], f"Data grade {before} in the hour before"]
            shown.append({**a, "data_grade": max(before, now), "evidence": evidence})
    return shown, len(alerts) - len(shown)


def summarise(
    alerts: list[dict], held: list[dict], mart: list[dict], names: dict[int, str], end: datetime
) -> dict:
    shown, unknown = gate(alerts, mart)
    episodes = group_episodes(shown, end)
    for e in episodes:
        e["name"] = names.get(e["item_id"]) or f"Item {e['item_id']}"
    by_reason = Counter(code for h in held for code in h["reasons"])
    return {
        "counts": {
            "alert_hours": len(shown),
            "episodes": len(episodes),
            "episodes_ongoing": sum(e["ongoing"] for e in episodes),
            "episodes_listed": min(len(episodes), MAX_EPISODES),
            "held_back_hours": len(held),
            "held_back_by_reason": {code: by_reason.get(code, 0) for code in anomaly.REASONS},
            "grade_unknown_hours": unknown,
        },
        "episodes": order(episodes)[:MAX_EPISODES],
    }


def group_episodes(alerts: list[dict], end: datetime) -> list[dict]:
    """Runs of alerts for one item, the same way, in consecutive hours. Only alert rows are
    read, so a held-back hour can only end an episode."""
    episodes: list[dict] = []
    current: dict | None = None
    for a in sorted(alerts, key=lambda r: (r["item_id"], r["direction"], r["hour"])):
        same = (
            current is not None
            and current["item_id"] == a["item_id"]
            and current["direction"] == a["direction"]
            and a["hour"] == current["_last"] + HOUR
        )
        if not same:
            current = {"item_id": a["item_id"], "direction": a["direction"], "_first": a["hour"]}
            current["alert_hours"] = 0
            episodes.append(current)
        current["_last"] = a["hour"]
        current["alert_hours"] += 1
        current["_latest"] = a
    out = []
    for e in episodes:
        a = e["_latest"]
        out.append(
            {
                "item_id": e["item_id"],
                "direction": e["direction"],
                "first_alert_hour": e["_first"],
                "last_alert_hour": e["_last"],
                "alert_hours": e["alert_hours"],
                "ongoing": e["_last"] == end - HOUR,
                "moving_since": e["_last"] - (a["persistence_hours"] - 1) * HOUR,
                "move_percent": a["move_percent"],
                "z": a["z"],
                "persistence_hours": a["persistence_hours"],
                "high_volume": a["high_volume"],
                "low_volume": a["low_volume"],
                "data_grade": a["data_grade"],
                "evidence": a["evidence"],
            }
        )
    return out


def order(episodes: list[dict]) -> list[dict]:
    """Ongoing first, then the most recent; within an hour, the largest robust z."""
    return sorted(
        episodes,
        key=lambda e: (not e["ongoing"], -e["last_alert_hour"].timestamp(), -abs(e["z"] or 0)),
    )


# --------------------------------------------------------------------------- the document


def detector() -> dict:
    return {
        "version": anomaly.VERSION,
        "z_min": anomaly.Z_MIN,
        "side_z_min": anomaly.OTHER_SIDE_Z_MIN,
        "history_hours": anomaly.HISTORY_HOURS,
        "min_history_hours": anomaly.MIN_HISTORY_HOURS,
        "persist_hours": anomaly.PERSIST_HOURS,
        "stale_minutes": anomaly.STALE_MINUTES,
        "reasons": list(anomaly.REASONS),
    }


def document(
    feed_body: dict | None,
    end: datetime,
    generated_at: datetime,
    attribution: str,
    licence: dict,
    reason: str | None = None,
) -> dict:
    doc = {
        "contract": "ge-intel/v1/anomalies",
        "contract_version": CONTRACT_VERSION,
        "generated_at": iso(generated_at),
        "data_as_of": iso(end),
        "available": feed_body is not None,
        "detector": detector(),
        "window": {"start": iso(end - timedelta(hours=FEED_HOURS)), "end": iso(end)},
    }
    if feed_body is None:
        doc["unavailable_reason"] = reason or "failed"
    else:
        doc["counts"] = feed_body["counts"]
        doc["episodes"] = [
            {k: iso(v) if isinstance(v, datetime) else v for k, v in e.items()}
            for e in feed_body["episodes"]
        ]
    doc["attribution"] = attribution
    doc["licence"] = licence
    return doc


# --------------------------------------------------------------------------- running it


def _answer(conn, fn, *args) -> None:
    try:
        out = (True, fn(*args))
    except BaseException as exc:  # a panic inside delta-rs is a BaseException (pyo3)
        out = (False, repr(exc))
    conn.send(out)


def run_limited(seconds: float, fn, *args):
    """`fn(*args)` in a new process, stopped after `seconds` (TimeoutError); a fault in it comes
    back as a RuntimeError with its repr. A thread could not be stopped, and one left inside
    delta-rs when the run exits can abort the interpreter, and the exit code with it. Spawned,
    never forked: the run's own process holds delta-rs's threads."""
    stop = time.monotonic() + seconds  # the limit covers starting the child too
    mp = multiprocessing.get_context("spawn")
    receive, send = mp.Pipe(duplex=False)
    child = mp.Process(target=_answer, args=(send, fn, *args), daemon=True)
    child.start()  # keep `args` small: start() blocks until the child has read them
    send.close()
    try:
        if not receive.poll(max(0.0, stop - time.monotonic())):
            raise TimeoutError(f"no answer within {seconds:.0f} s; stopped")
        ok, value = receive.recv()  # EOFError if the process died without answering
    finally:
        child.kill()
        child.join()
        receive.close()
    if not ok:
        raise RuntimeError(value)
    return value


def compute(lake, end: datetime, manifest: pa.Table, today: list[dict]) -> dict:
    """The reads and the scan; in the child process against R2."""
    earlier = read_earlier_grades(lake, end)
    mart = (earlier.to_pylist() if earlier is not None else []) + today
    return body(read_prices(lake, end), mart, manifest, end)


def compute_from_file(lake, end: datetime, outages: pa.Table, today_path: str) -> dict:
    """The child's entry. Today's mart rows come through a file and the manifest as its outage
    rows in the window only, so what `start()` hands the child stays small (review round 3)."""
    return compute(lake, end, outages, pq.read_table(today_path).to_pylist())


def window_outages(manifest: pa.Table, end: datetime) -> pa.Table:
    """The manifest's outage rows the scan can use: those from the read window's start on."""
    since = pa.scalar(end - READ_WINDOW, manifest.schema.field("bucket_start").type)
    keep = pc.and_(
        pc.equal(manifest["status"], "outage"),
        pc.greater_equal(manifest["bucket_start"], since),
    )
    return manifest.filter(keep)


def time_limit(ctx) -> float:
    now = datetime.now(UTC)
    until = now + LIMIT
    if ctx.deadline is not None:
        until = min(until, ctx.deadline)
    return max(0.0, (until - now).total_seconds())


def feed(
    ctx,
    end: datetime,
    generated_at: datetime,
    manifest: pa.Table | None,
    today: pa.Table | None,
    attribution: str,
    licence: dict,
    validate=None,
) -> dict:
    """The feed's document for the hour ending `end`; never raises. `today` is the mart's day
    partition `publish` read; `manifest` the bucket manifest it read; `validate(name, doc)` the
    contract check, so a document the contract rejects is never published."""
    try:
        if os.environ.get(SWITCH, "").strip().lower() == "off":
            raise FeedUnavailable("switched_off")
        if manifest is None:
            raise FeedUnavailable("failed", "no bucket manifest")
        rows = mart_rows(today, end)
        if not ctx.lake.storage_options:  # a local lake cannot stall: in this process
            out = compute(ctx.lake, end, manifest, rows.to_pylist())
        else:
            seconds = time_limit(ctx)
            if seconds < MIN_SECONDS:
                raise FeedUnavailable("out_of_time", f"{seconds:.0f} s left")
            child_lake = dataclasses.replace(ctx.lake, store=None, commits=[])
            outages = window_outages(manifest, end)
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "today.parquet")
                pq.write_table(rows, path)
                try:
                    out = run_limited(seconds, compute_from_file, child_lake, end, outages, path)
                except TimeoutError as exc:
                    raise FeedUnavailable("timed_out", str(exc)) from exc
        doc = document(out, end, generated_at, attribution, licence)
        if validate is not None:
            validate("anomalies", doc)
        json.dumps(doc, allow_nan=False)  # NaN passes the schema but is not JSON
        return doc
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as exc:
        reason = exc.reason if isinstance(exc, FeedUnavailable) else "failed"
        print(
            json.dumps({"event": "anomaly_feed_unavailable", "reason": reason, "error": repr(exc)}),
            flush=True,
        )
        return document(None, end, generated_at, attribution, licence, reason)
