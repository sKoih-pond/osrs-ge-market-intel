"""casual-v2's shadow week, judged exactly as docs/registrations/casual-v2-shadow.md says (with
docs/registrations/casual-v2.md for check c). Read only: it reads a pulled copy of the lake and
writes nothing but OUTDIR/verdict.json and OUTDIR/verdict.md, aggregates only (no item-level
row, no item id): every figure, each clause's pass or fail, the verdict by the registration's
(d), the SHA-256 of every input and the probe's git commit.

Run it at 4291d03, or at any commit where src/ge_intel/shadow.py, src/ge_intel/ops.py,
src/ge_intel/paper.py, src/ge_intel/seeds/not_flippable.csv,
docs/research/probes/prediction_gate.py and docs/research/probes/shadow_parity.py are unchanged
from 4291d03: the verdict leans on all six.

usage: PYTHONPATH=src .venv/bin/python docs/research/probes/shadow_verdict.py judge --cache DIR
       --main-commits FILE --model src/ge_intel/models/casual-v2.json --out OUTDIR [--days 7]
       or: PYTHONPATH=src .venv/bin/python docs/research/probes/shadow_verdict.py selftest
DIR holds gold__shadow_scores, ops__task_runs, gold__paper_record, silver__wiki_5m_buckets
(every row and column), gold__market_snapshot (every column of the is_idea rows) and
silver__prices_5m (.parquet), and pull.json: {"pulled_at": ISO, "tables": {"gold/shadow_scores":
{"version", "files", "rows", "sha256"}, ...}}. Every file's SHA-256 and row count is checked
against pull.json first. FILE holds the full SHAs of `git rev-list --first-parent
<merge commit>~1..github/main` (the remote that is GitHub; fetch it first, as a stale main
drops rows through the code_version clause), one per line. --days other than 7 is a rehearsal:
the output says so and it is never the registered verdict.

Exit codes: 0 the shadow passes ((a)1, (a)2, (b), (c)1 and (c)2 all hold), 1 it fails, 2
refused or crashed (a trap, a contract fault, a week that cannot be judged yet or an error; no
verdict file is left in OUTDIR).

Readings of the registration (each is printed in the output too):
- The counted view and the first-day query run verbatim: the probe's copy must equal the
  registration's block byte for byte, and the first day must be the same under Sydney's time.
- An hour is the idea hour, `snapshot_at`, which is the run's `interval_end`; the shadow days
  are the hours with snapshot_at in [first day, first day + days).
- (a)2: a run is one `run_id`; its start and end are its `hourly` row's `started_at` and
  `finished_at`, linked to its `shadow_casual_v2` row by run_id and interval_end. The next
  scheduled slot is the first :06:00 or :26:00 strictly after the start (hourly.yml's cron).
  "Over the shadow days" takes the runs whose shadow row is for a shadow-day hour and the
  shadow-day hours that were late; a holding run of any hour can be the one that held a late
  hour. Every orchestrator counts, as the text has no exception; each hold names its own.
- The run that first published an hour is the run of its earliest successful `publish` row
  (`ops.first_publish_times`); "in the 10 minutes before" it started is [start - 10 min,
  start]. Late is AT4's rule: first publish more than `ops.ON_TIME` after the hour's end.
- The seven days before are seven days whatever --days is.
- (a)1's published hours are every hour end with a successful publish row, as written, so an
  outage hour published with no ideas (which the shadow cannot log) counts as not logged; the
  share without such hours is printed beside it, not deciding.
- "Fails" in the exclusion table: rows failing a clause (inside the exists: rows whose hour has
  no shadow_casual_v2 run row passing it); "admitted if dropped": rows the view gains when that
  clause alone is dropped. Neither column adds up across clauses.
- A shadow-day github-actions shadow row whose run has no single hourly row refuses, as (a)2
  could not see that run; other orchestrators' such rows are counted and reported.
- Every shadow-day hour with casual-v1 idea rows must hold paper-v1 record rows and be covered
  by a successful score_paper run (first_hour to last_hour, less its waiting list), or the
  week cannot be judged yet and the probe refuses.
- (b) recomputes every counted row of the shadow days with prediction_gate.py's build_records
  and build_features and the artefact (shadow_parity.offline_p), not with shadow.py, on the
  inputs there at the row's logged_at:
  record rows of an hour a successful score_paper run had covered (first_hour to last_hour,
  less its waiting list) by finished_at <= logged_at; mart casual-v1 idea rows of hours in
  (hour - 26 h, hour] whose first successful build_snapshot finished <= logged_at; price rows
  of a bucket whose manifest row (the earliest, if several) has fetched_at <= logged_at. A row
  of these windows that never became available (no covering score_paper run, no successful
  build_snapshot, or a price row with no manifest row, which ingest re-fetches with one) means
  the pull is not whole, and (b) refuses. logged_at is stamped when the task starts, before it
  reads, so an input landing during the task was visible online yet is not there by this rule;
  the count of late price rows is printed. A mart hour built again after logged_at is warned
  about: the cache holds the later rows (a backfill or forced rebuild replaces the hour).
- (b)'s offline record is the as-of record rows and mart rows in one table: the mart rows have no
  horizon, so they add no steps, and they carry the side (members from the latest idea at or
  before the hour across both) and the pool (mart rows at the hour, rank <= 100, not on the
  not_flippable seed, net_gp as promised_gp). The record is cut to [hour - 14 d, hour] and the
  prices to [hour - 7 d, hour) for the pool's items before the gate runs; the gate's own record
  window must equal the direct count at every hour or the probe refuses.
- (b) is decided by logged against offline: one counted row more than 1e-6 apart, or missing,
  fails it. ge_intel.shadow scoring the same inputs is printed against both as a diagnostic
  only, as are score and top 10 differences.
- (c) is prediction_gate.py's own code on the shadow days: build_records and build_features over
  the whole paper-v1 casual-v1 record give `feat` (the record's published ideas not on the
  not_flippable seed, with y = realised GP above 0), and the evaluated ideas are the feat rows
  at the counted rows' keys, with the logged p_model and candidate_rank. The two sets must be
  equal, with the same idea_rank, one record row a key and no null GP, or (c) cannot be
  judged. Only logged hours count, on both sides: an hour with no counted row is in neither.
- (c)'s candidate is candidate_rank 1 to 10, checked to be 1 to min(10, ideas) once each an
  hour; casual-v1 is idea_rank 1 to 10 of the same feat rows, so an hour where the bond held a
  rank gives nine picks (prediction_gate.rankings). The gain, its interval
  (prediction_gate.boot: 2,000 day-block resamples of the days with a counted hour, seed
  20261219) and the Brier scores are prediction_gate.evaluate's; the clauses are its gate
  result ((c)1 the rounded lower end above 0, as the gate decided). The registration resamples
  the seven days, so a shadow day with no counted hour leaves (c) not judgeable: fewer days than
  --days refuses (or, when (a) or (b) fails, leaves (c) not judged). The daily gains are
  recomputed by plain SQL over the counted rows and the record, and must agree.
- (c)2's baseline is prediction-baseline-v1 at the artefact's alpha, calibrated by
  prediction_gate.calibrators' map for each idea's Monday week. Every evaluated idea needs a
  calibrated baseline ("on the same ideas"), or (c) cannot be judged. The logged p_baseline's
  Brier is reported, not deciding.
- A week that cannot be judged on (b) refuses when (a) passes, and one that cannot be judged on
  (c) refuses when (a) and (b) pass; when they fail, the verdict fails on them and the clause
  that could not be judged is reported as not judgeable ("; (b) not judged").
- Every table of the pull must hold rows: an empty one is an incomplete pull and refuses.
- A shadow-day (snapshot_at, item_id) counted twice refuses (an hour is never rewritten), as
  does a counted hour with a logged_at inside no qualifying run row's start and end, or with a
  row count that is not its qualifying run rows' `logged`.
- Matched first (prediction_gate.matched_first) and a cross-check (the shadow days' record
  rows against paper.score run here on the cache, rows differing on bought_qty, realised_gp,
  outcome or horizon) are reported only; neither chooses a figure, and either may read "not
  computed". score_paper scored each hour once with the prices it had and its run's end as the
  data end, so late price rows can make rows differ without a fault.
"""

import argparse
import json
import math
import re
import statistics
import subprocess
import sys
import tempfile
import traceback
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa

sys.path.insert(0, str(Path(__file__).parent))
import prediction_gate as gate  # noqa: E402
import shadow_parity  # noqa: E402

from ge_intel import ingest, ops, paper, shadow  # noqa: E402
from ge_intel.policies import CASUAL_V1  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
REGISTRATION = REPO / "docs/registrations/casual-v2-shadow.md"
WORKFLOW = REPO / ".github/workflows/hourly.yml"
REGISTERED_VERSION = "casual-v2/2026-12-19"
DAYS = 7
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
CRON = "6,26 * * * *"  # hourly.yml: the scheduled slots
SLOTS = (6, 26)
HOLD_MAX = timedelta(minutes=4)
BEFORE = timedelta(minutes=10)
LOGGED_SHARE = 0.95
SHA40 = re.compile(r"[0-9a-f]{40}")
ITEM = re.compile(r"\bitem \d+")  # item-level data: never printed or written

# table -> the view it is loaded as; the file is the table name with "/" as "__"
TABLES = {
    "gold/shadow_scores": "shadow_scores",
    "ops/task_runs": "task_runs",
    "gold/paper_record": "paper_record",
    "silver/wiki_5m_buckets": "buckets",
    "gold/market_snapshot": "market_snapshot",
    "silver/prices_5m": "prices",
}
TS = "TIMESTAMP WITH TIME ZONE"
# Columns each view must have; a timestamp must carry its time zone (a naive one would compare
# in the session's zone and shift `logged_at < snapshot_at + 1 hour` silently).
COLUMNS = {
    "shadow_scores": {f.name: str(f.type) for f in shadow.SCHEMA},
    "task_runs": {f.name: str(f.type) for f in ops.RUNS_SCHEMA},
    "buckets": {f.name: str(f.type) for f in ingest.BUCKETS_SCHEMA},
    "prices": {f.name: str(f.type) for f in ingest.PRICES_SCHEMA},
    "paper_record": {
        "snapshot_at": "timestamp[us, tz=UTC]",
        "snapshot_date": "date32[day]",
        "item_id": "int32",
        "policy_id": "string",
        "scorer_version": "string",
        "horizon": "timestamp[us, tz=UTC]",
        "members": "bool",
        "idea_rank": "int64",
        "data_grade": "string",
        "published": "bool",
        "buy_price": "int64",
        "sell_price": "int64",
        "feasible_quantity": "int64",
        "promised_gp": "int64",
        "bought_qty": "int64",
        "realised_gp": "int64",
        "outcome": "string",
        "not_flippable": "bool",
    },
    "market_snapshot": {
        "snapshot_at": "timestamp[us, tz=UTC]",
        "snapshot_date": "date32[day]",
        "item_id": "int32",
        "policy_id": "string",
        "is_idea": "bool",
        "members": "bool",
        "idea_rank": "int64",
        "data_grade": "string",
        "buy_price": "int64",
        "sell_price": "int64",
        "feasible_quantity": "int64",
        "net_gp": "int64",
    },
}

# The registration's block, byte for byte (checked against the file at every run).
COUNTED_SQL = """create or replace temp view counted as
select s.*
from shadow_scores s
where s.artefact_sha256 = '49a4590e388b1892da0b2ee061fe18ec5d141fa168373350c291101da1a95ca4'
  and s.logged_at < s.snapshot_at + interval 1 hour
  and exists (
    select 1 from task_runs r
    where r.task = 'shadow_casual_v2' and r.status = 'success'
      and r.interval_end = s.snapshot_at
      and try_cast(json_extract_string(r.detail, '$.logged') as integer) > 0
      and r.orchestrator = 'github-actions'
      and r.code_version in (select sha from main_commits));

select (date_trunc('day', min(logged_at) at time zone 'UTC') + interval 1 day) at time zone 'UTC'
    as first_shadow_day
from counted;
"""
ROW_CLAUSES = ("s.logged_at < s.snapshot_at + interval 1 hour",)  # the SHA clause is found below
RUN_CLAUSES = (  # inside the exists, in the registration's order
    "r.task = 'shadow_casual_v2'",
    "r.status = 'success'",
    "r.interval_end = s.snapshot_at",
    "try_cast(json_extract_string(r.detail, '$.logged') as integer) > 0",
    "r.orchestrator = 'github-actions'",
    "r.code_version in (select sha from main_commits)",
)
# Detail keys the code writes (duration_s is added by tasks.run_task to every row).
SHADOW_DETAILS = {
    ("success", ("hour", "logged", "model_version")),  # shadow.shadow_hour, rows written
    ("success", ("hour", "logged", "reason")),  # already logged
    ("success", ("skipped",)),  # the off switch
    ("success", ("unavailable",)),  # fail soft
    ("failed", ("error",)),  # run_task's own catch (should never happen: fail soft)
}


class Refused(Exception):
    """A contract or trap fault: no verdict."""


def say(*lines):
    """Print, naming no item: the output holds aggregates only."""
    for line in lines:
        print(ITEM.sub("an item", str(line)), flush=True)


def warn(notes, text):
    notes.append(text)
    say(f"  WARNING: {text}")


def iso(t):
    return t.astimezone(UTC).isoformat().replace("+00:00", "Z") if t else None


def secs(d):
    return round(d.total_seconds(), 3)


def median(xs):
    return round(statistics.median(xs), 3) if xs else None


def p95(xs):
    if len(xs) < 2:
        return round(xs[0], 3) if xs else None
    return round(statistics.quantiles(xs, n=100, method="inclusive")[94], 3)


def next_slot(t):
    """The first scheduled slot (:06:00 or :26:00) strictly after `t`."""
    base = t.replace(minute=0, second=0, microsecond=0)
    return next(
        base + timedelta(minutes=m)
        for m in (*SLOTS, SLOTS[0] + 60)
        if base + timedelta(minutes=m) > t
    )


def prev_slot(t):
    """The last scheduled slot (:06:00 or :26:00) at or before `t`."""
    base = t.replace(minute=0, second=0, microsecond=0)
    return max(
        base + timedelta(minutes=m)
        for m in (SLOTS[-1] - 60, *SLOTS)
        if base + timedelta(minutes=m) <= t
    )


# --- inputs ------------------------------------------------------------------------------------


def load(cache):
    """A DuckDB session in UTC with each pulled table as a view, after checking every file's
    SHA-256 and row count against pull.json, and its columns and time zones."""
    path = cache / "pull.json"
    if not path.exists():
        raise Refused(f"{path} is missing")
    pull = json.loads(path.read_text())
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    say(f"pull.json: pulled_at {pull['pulled_at']}")
    for name, view in TABLES.items():
        f = cache / f"{name.replace('/', '__')}.parquet"
        entry = pull["tables"].get(name)
        if entry is None or not f.exists():
            raise Refused(f"{name}: no file {f.name} or no entry in pull.json")
        digest = gate.sha256(f)
        rows = con.sql(f"select count(*) from read_parquet('{f}')").fetchone()[0]
        say(
            f"  {name}: version {entry['version']}, files {entry['files']}, rows {rows:,}, "
            f"sha256 {digest}"
        )
        if digest != entry["sha256"]:
            raise Refused(f"{name}: SHA-256 {digest} is not pull.json's {entry['sha256']}")
        if rows != entry["rows"]:
            raise Refused(f"{name}: {rows} rows, pull.json says {entry['rows']}")
        if not rows:
            raise Refused(f"{name}: no rows: an empty table is an incomplete pull")
        con.sql(f"create view {view} as select * from read_parquet('{f}')")
        types = dict(con.sql(f"select column_name, column_type from (describe {view})").fetchall())
        for col, arrow in COLUMNS[view].items():
            if col not in types:
                raise Refused(f"{name}: no column {col}")
            if arrow.startswith("timestamp") and types[col] != TS:
                raise Refused(f"{name}.{col} is {types[col]}, not {TS}: a time zone was lost")
    if con.sql("select count(*) from market_snapshot where not is_idea").fetchone()[0]:
        raise Refused("gold/market_snapshot holds rows that are not ideas: not the pull's filter")
    return con, pull


def main_commits(path):
    shas = [line.strip() for line in Path(path).read_text().splitlines() if line.strip()]
    bad = [s for s in shas if not SHA40.fullmatch(s)]
    if bad or not shas:
        raise Refused(f"{path}: every line must be a full 40-hex SHA (bad: {bad[:3]})")
    if len(set(shas)) != len(shas):
        raise Refused(f"{path}: a SHA is listed twice")
    return shas


def registered_sql():
    """The view and the query from the registration, after checking the probe's copy."""
    text = REGISTRATION.read_text()
    block = re.search(r"```sql\n(create or replace temp view counted.*?)```", text, re.S)
    if not block or block[1] != COUNTED_SQL:
        raise Refused("the registration's counted query is not the probe's copy")
    view, query = (s.strip() for s in COUNTED_SQL.split(";") if s.strip())
    sha = re.search(r"s\.artefact_sha256 = '([0-9a-f]{64})'", view)[1]
    if f"**SHA-256:** `{sha}`" not in text:
        raise Refused("the SHA-256 in the query is not the one the registration names")
    if f"**version:** `{REGISTERED_VERSION}`" not in text:
        raise Refused(f"the registration does not name the version {REGISTERED_VERSION}")
    return view, query, sha


def runs_of(con):
    rows = con.sql("select * from task_runs").to_arrow_table().to_pylist()
    for r in rows:
        r["d"] = json.loads(r["detail"]) if r["detail"] else {}
        r["d"] = r["d"] if isinstance(r["d"], dict) else {}
    return rows


def logged_value(d):
    """`logged` as the registered try_cast reads it (an integer, or None)."""
    v = d.get("logged")
    if isinstance(v, bool) or v is None:
        return None
    try:
        return int(str(v))
    except ValueError:
        return None


# --- traps -------------------------------------------------------------------------------------


def traps(con, runs, shas, notes):
    """The ways a check could count zero, or the wrong rows, without saying so."""
    say("traps:")
    out = {}
    shadow_rows = [r for r in runs if r["task"] == "shadow_casual_v2"]
    lengths = Counter(len(r["code_version"] or "") for r in runs)
    say(f"  code_version lengths over all task rows: {dict(sorted(lengths.items()))}")
    short = []
    for r in shadow_rows:
        cv = r["code_version"] or ""
        if not SHA40.fullmatch(cv):
            prefix_of = [s for s in shas if cv and s.startswith(cv)]
            short.append({"run_id": r["run_id"], "hour": iso(r["interval_end"]), "code": cv})
            warn(
                notes,
                f"shadow row of {r['run_id']} for {iso(r['interval_end'])} has code_version "
                f"{cv!r}, not a full SHA"
                + (f" (a short form of main commit {prefix_of[0]}): " if prefix_of else ": ")
                + "the registered query excludes it",
            )
    out["short_code_versions"] = short
    seen = {r["code_version"] for r in shadow_rows}
    foreign = Counter(
        r["code_version"] for r in shadow_rows if SHA40.fullmatch(r["code_version"] or "")
    )
    out["full_shas_not_in_file"] = {c: n for c, n in foreign.items() if c not in shas}
    for c, n in sorted(out["full_shas_not_in_file"].items()):
        say(f"  shadow code_version {c} is not in FILE: {n} rows (a branch, or a stale FILE)")
    out["main_commits_seen"] = [s for s in shas if s in seen]
    say(f"  main commits with shadow rows: {len(out['main_commits_seen'])} of {len(shas)}")

    # Detail keys of the shadow and score_paper rows.
    shapes = Counter(
        (r["status"], tuple(sorted(set(r["d"]) - {"duration_s"}))) for r in shadow_rows
    )
    out["shadow_detail_shapes"] = [
        {"status": s, "keys": list(k), "rows": n} for (s, k), n in sorted(shapes.items())
    ]
    for (s, k), n in sorted(shapes.items()):
        say(f"  shadow_casual_v2 {s} detail keys {list(k)}: {n} rows")
        if (s, k) not in SHADOW_DETAILS:
            warn(notes, f"shadow_casual_v2 detail keys {list(k)} ({s}) are not the code's")
    for r in shadow_rows:
        if "logged" in r["d"] and logged_value(r["d"]) is None:
            warn(notes, f"{r['run_id']}: logged {r['d']['logged']!r} does not cast to an integer")
    paper_rows = [r for r in runs if r["task"] == "score_paper"]
    pshapes = Counter(
        (r["status"], tuple(sorted(set(r["d"]) - {"duration_s"}))) for r in paper_rows
    )
    for (s, k), n in sorted(pshapes.items()):
        say(f"  score_paper {s} detail keys {list(k)}: {n} rows")
    for r in paper_rows:
        if r["status"] != "success":
            continue
        has = "first_hour" in r["d"] and "last_hour" in r["d"]
        if has != bool(r["d"].get("hours_scored")):
            warn(notes, f"{r['run_id']}: score_paper first/last hour do not match hours_scored")

    # Units and zones: idea hours on the hour, logged_at after the hour's end.
    off = con.sql(
        "select count(*) from shadow_scores where snapshot_at <> date_trunc('hour', snapshot_at)"
    ).fetchone()[0]
    if off:
        raise Refused(f"{off} shadow rows have a snapshot_at off the hour: a unit or zone shift")
    lag = con.sql(
        "select min(epoch(logged_at) - epoch(snapshot_at)), median(epoch(logged_at) - "
        "epoch(snapshot_at)), max(epoch(logged_at) - epoch(snapshot_at)), count(*) filter "
        "(where logged_at < snapshot_at), count(*) filter (where logged_at >= snapshot_at + "
        "interval 1 hour) from shadow_scores"
    ).fetchone()
    out["lag_s"] = {"min": lag[0], "median": lag[1], "max": lag[2], "an_hour_or_more": lag[4]}
    say(
        f"  logged_at - snapshot_at (s): min {lag[0]}, median {lag[1]}, max {lag[2]}; "
        f"{lag[4]} rows an hour or more late"
    )
    if lag[3]:
        warn(notes, f"{lag[3]} shadow rows were logged before their hour ended")

    # Each shadow row has exactly one hourly row of its run and hour.
    hourly = Counter((r["run_id"], r["interval_end"]) for r in runs if r["task"] == "hourly")
    unlinked = [r for r in shadow_rows if hourly[(r["run_id"], r["interval_end"])] != 1]
    out["shadow_rows_without_one_hourly_row"] = len(unlinked)
    say(f"  shadow rows: {len(shadow_rows)}, without exactly one hourly row: {len(unlinked)}")
    for r in unlinked[:10]:
        warn(
            notes,
            f"{r['run_id']} ({r['orchestrator']}) for {iso(r['interval_end'])}: no hourly row",
        )
    return out


def link_counted(con, runs, shas, notes, hi):
    """Each counted hour against the run that logged it: one qualifying run row, one logged_at
    inside that row's start and end, and as many rows as its `logged`. A logged_at inside no
    qualifying run row's start and end, or a row count that is not the qualifying rows' `logged`,
    means the counted rows are not the rows a run logged: the probe refuses, for an hour before
    the end of the shadow days (later hours decide nothing, so they are warned about). More than
    one qualifying row or logged_at is warned about."""
    main = set(shas)
    qualifying = {}
    for r in runs:
        if (
            r["task"] == "shadow_casual_v2"
            and r["status"] == "success"
            and (logged_value(r["d"]) or 0) > 0
            and r["orchestrator"] == "github-actions"
            and r["code_version"] in main
        ):
            qualifying.setdefault(r["interval_end"], []).append(r)
    hours = con.sql(
        "select snapshot_at, count(*), min(logged_at), list(distinct logged_at), "
        "count(distinct logged_at) from counted group by 1 order by 1"
    ).fetchall()
    faults, fatal = [], []
    for h, n, lo, ts, k in hours:
        rs = qualifying.get(h, [])
        r = rs[0] if len(rs) == 1 else None
        inside = all(any(q["started_at"] <= t <= q["finished_at"] for q in rs) for t in ts)
        if h < hi and (not inside or sum(logged_value(q["d"]) for q in rs) != n):
            fatal.append(iso(h))
        ok = (
            r is not None
            and k == 1
            and r["started_at"] <= lo <= r["finished_at"]
            and logged_value(r["d"]) == n
        )
        if not ok:
            faults.append(iso(h))
            warn(
                notes,
                f"counted hour {iso(h)}: {n} rows, {k} logged_at, {len(rs)} qualifying run rows"
                + (
                    f", run logged {logged_value(r['d'])} in [{iso(r['started_at'])}, "
                    f"{iso(r['finished_at'])}], rows at {iso(lo)}"
                    if r
                    else ""
                ),
            )
    say(
        f"  counted hours linked to the run that logged them: {len(hours) - len(faults)} of "
        f"{len(hours)}"
    )
    if fatal:
        raise Refused(
            f"{len(fatal)} counted hours (first {fatal[0]}) have a logged_at inside no qualifying "
            "run row, or rows the run did not log: the counted rows are not a run's"
        )
    return {"counted_hours": len(hours), "link_faults": faults}


# --- the shadow days and the exclusion table ---------------------------------------------------


def exclusion(con, view, sha, lo, hi):
    """What each clause of the registered view excludes. "fails": rows failing that clause; for
    a clause inside the exists, rows whose hour has no shadow_casual_v2 run row passing it (the
    task line: no shadow_casual_v2 row for the hour; the interval_end line: no run row of any
    task for the hour). "Admitted if dropped": rows the view gains when that clause alone is
    dropped from its text (replaced by true). Neither adds up across clauses: inside the exists a
    row can fail one clause on one run row and another on another."""
    sha_clause = f"s.artefact_sha256 = '{sha}'"
    exists = view[view.index("exists (") :]
    clauses = [("artefact_sha256", sha_clause), ("logged_at within the hour", ROW_CLAUSES[0])]
    clauses += [("exists (any run row)", exists)]
    clauses += [(f"exists: {c}", c) for c in RUN_CLAUSES]
    scopes = {
        "all": "true",
        "shadow_days": f"snapshot_at >= {gate.ts(lo)} and snapshot_at < {gate.ts(hi)}",
    }

    def n(sql, where):
        return con.sql(
            f"select count(*), count(distinct snapshot_at) from ({sql}) where {where}"
        ).fetchone()

    table = {}
    for scope, where in scopes.items():
        total = n("select * from shadow_scores", where)
        counted = n("select * from counted", where)
        rows = []
        for name, clause in clauses:
            if view.count(clause) != 1:
                raise Refused(f"clause {clause!r} is not once in the registered view")
            relaxed = view.replace(clause, "true", 1).replace("view counted", "view relaxed", 1)
            if relaxed == view:
                raise Refused(f"dropping {clause!r} changed nothing")
            con.sql(relaxed)
            alone = n("select * from relaxed except all select * from counted", where)
            if name.startswith("exists: "):
                hour, task = RUN_CLAUSES[2], RUN_CLAUSES[0]
                cond = hour if clause in (hour, task) else f"{hour} and {task}"
                cond = cond if clause == hour else f"{cond} and {clause}"
                fails = n(
                    "select * from shadow_scores s where not exists (select 1 from task_runs r "
                    f"where {cond})",
                    where,
                )
            elif name.startswith("exists"):
                fails = n(f"select * from shadow_scores s where not {exists}", where)
            else:
                fails = n(f"select * from shadow_scores s where not ({clause})", where)
            rows.append(
                {
                    "clause": name,
                    "fails_rows": fails[0],
                    "fails_hours": fails[1],
                    "admitted_if_dropped_rows": alone[0],
                    "admitted_if_dropped_hours": alone[1],
                }
            )
        recomposed = n(
            f"select * from shadow_scores s where not ({sha_clause} and {ROW_CLAUSES[0]} and "
            f"{exists})",
            where,
        )
        if recomposed[0] != total[0] - counted[0]:
            raise Refused(
                f"exclusion ({scope}): the three clauses exclude {recomposed[0]} rows, the view "
                f"{total[0] - counted[0]}: the view is not the clauses the probe reads"
            )
        table[scope] = {
            "rows": total[0],
            "hours": total[1],
            "counted_rows": counted[0],
            "counted_hours": counted[1],
            "excluded_rows": total[0] - counted[0],
            "excluded_rows_by_the_three_clauses": recomposed[0],
            "clauses": rows,
        }
    con.sql("drop view if exists relaxed")
    for scope, t in table.items():
        say(
            f"exclusion ({scope}): {t['rows']:,} rows in {t['hours']} hours = "
            f"{t['counted_rows']:,} counted ({t['counted_hours']} hours) + "
            f"{t['excluded_rows']:,} excluded"
        )
        say(
            f"  {'clause':<75} {'fails rows/hours':>17} {'admitted if dropped':>20}"
            " (neither column adds up)"
        )
        for c in t["clauses"]:
            say(
                f"  {c['clause']:<75} {c['fails_rows']:>10,}/{c['fails_hours']:<6} "
                f"{c['admitted_if_dropped_rows']:>13,}/{c['admitted_if_dropped_hours']:<6}"
            )
    return table


def covers(r, hours):
    """The hours of `hours` a successful score_paper run covered: its first_hour to its
    last_hour, less its waiting list (paper.score_paper's detail)."""
    if r["task"] != "score_paper" or r["status"] != "success" or "first_hour" not in r["d"]:
        return set()
    first = datetime.fromisoformat(r["d"]["first_hour"])
    last = datetime.fromisoformat(r["d"]["last_hour"])
    waiting = {datetime.fromisoformat(w) for w in r["d"].get("waiting", [])}
    return {h for h in hours if first <= h <= last and h not in waiting}


def coverage(con, runs, hours, notes):
    """Every shadow-day hour with idea rows is in the paper record and covered by a successful
    score_paper run; otherwise the week cannot be judged yet."""
    covered = set()
    for r in runs:
        covered |= covers(r, hours)
    lo, hi = gate.ts(hours[0]), gate.ts(hours[-1])
    mart = dict(
        con.sql(
            "select snapshot_at, count(*) from market_snapshot where policy_id = 'casual-v1' and "
            f"is_idea and snapshot_at between {lo} and {hi} group by 1"
        ).fetchall()
    )
    rec = dict(
        con.sql(
            "select snapshot_at, count(*) from paper_record where policy_id = 'casual-v1' and "
            f"scorer_version = 'paper-v1' and snapshot_at between {lo} and {hi} group by 1"
        ).fetchall()
    )
    no_ideas = [h for h in hours if h not in mart]
    unscored = [h for h in hours if h in mart and (h not in rec or h not in covered)]
    differ = [h for h in hours if h in mart and h in rec and mart[h] != rec[h]]
    for h in no_ideas:
        warn(notes, f"hour {iso(h)} has no casual-v1 idea rows in the mart")
    for h in differ:
        warn(notes, f"hour {iso(h)}: {mart[h]} idea rows in the mart, {rec[h]} in the record")
    say(
        f"coverage: {len(hours)} shadow-day hours, {len(mart)} with idea rows, "
        f"{len(hours) - len(no_ideas) - len(unscored)} scored and covered by score_paper"
    )
    if unscored:
        raise Refused(
            f"{len(unscored)} shadow-day hours are not yet scored or not covered by a score_paper "
            f"run (first {iso(unscored[0])}): the week cannot be judged yet"
        )
    return {"hours": len(hours), "with_ideas": len(mart), "no_ideas": [iso(h) for h in no_ideas]}


# --- check (a) ---------------------------------------------------------------------------------


def check_a1(con, runs, hours, no_ideas, notes):
    """(a)1: at least 95% of the published hours of the shadow days are logged. A published hour
    with no ideas (an outage hour: `publish` succeeds with nothing to show) has nothing to log,
    as shadow.read_inputs stops on it; the registration counts it as published all the same, so
    it counts against the share here, and the share without such hours is reported beside it,
    not deciding."""
    hs = set(hours)
    published = {
        r["interval_end"] for r in runs if r["task"] == "publish" and r["status"] == "success"
    } & hs
    logged = {h for (h,) in con.sql("select distinct snapshot_at from counted").fetchall()} & hs
    share = len(published & logged) / len(published) if published else None
    out = {
        "published_hours": len(published),
        "logged_published_hours": len(published & logged),
        "share": round(share, 4) if share is not None else None,
        "logged_hours_not_published": sorted(iso(h) for h in logged - published),
        "published_hours_not_logged": sorted(iso(h) for h in published - logged),
        "pass": bool(published) and 20 * len(published & logged) >= 19 * len(published),
    }
    empty = {datetime.fromisoformat(h) for h in no_ideas} & published
    rest = published - empty
    out["published_hours_with_no_ideas"] = sorted(iso(h) for h in empty)
    out["share_without_no_idea_hours_not_deciding"] = (
        round(len(rest & logged) / len(rest), 4) if rest else None
    )
    why = {}
    for r in runs:
        if r["task"] == "shadow_casual_v2" and r["interval_end"] in published - logged:
            d = {k: v for k, v in r["d"].items() if k != "duration_s"}
            why.setdefault(iso(r["interval_end"]), []).append(
                f"{r['run_id']} {r['orchestrator']} {(r['code_version'] or '')[:12]} {r['status']} "
                + json.dumps(d)[:160]
            )
    out["why_not_logged"] = {
        h: why.get(h, ["no shadow_casual_v2 row"]) for h in out["published_hours_not_logged"]
    }
    if empty:
        warn(
            notes,
            f"{len(empty)} published shadow-day hours had no ideas, so nothing to log; they count "
            f"as not logged (share without them, not deciding: "
            f"{out['share_without_no_idea_hours_not_deciding']})",
        )
    say(
        f"(a)1 logged hours: {out['logged_published_hours']} of {out['published_hours']} published "
        f"hours = {out['share']} (needs >= {LOGGED_SHARE}): {'PASS' if out['pass'] else 'FAIL'}; "
        f"{len(empty)} published with no ideas, share without them (not deciding) "
        f"{out['share_without_no_idea_hours_not_deciding']}"
    )
    if out["published_hours_not_logged"]:
        say("  published, not logged:")
        for h, rs in out["why_not_logged"].items():
            say(f"    {h}{' (no ideas)' if h in out['published_hours_with_no_ideas'] else ''}:")
            for x in rs:
                say(f"      {x}")
    return out


def holds(runs):
    """Each run with a shadow row: its hold (ADR text in (a)2), with what it was built from."""
    hourly = {}
    for r in runs:
        if r["task"] == "hourly":
            hourly.setdefault((r["run_id"], r["interval_end"]), []).append(r)
    out, unlinked = [], []
    for s in runs:
        if s["task"] != "shadow_casual_v2":
            continue
        hs = hourly.get((s["run_id"], s["interval_end"]), [])
        if len(hs) != 1:
            unlinked.append(s)
            continue
        h = hs[0]
        start = max(next_slot(h["started_at"]), s["started_at"])
        hold = h["finished_at"] - start
        out.append(
            {
                "run_id": s["run_id"],
                "hour": s["interval_end"],
                "orchestrator": s["orchestrator"],
                "run_start": h["started_at"],
                "shadow_start": s["started_at"],
                "run_end": h["finished_at"],
                "hold": max(hold, timedelta(0)),
            }
        )
    return out, unlinked


def first_runs(runs):
    """Hour end -> (first publish time, the start of the run that first published it)."""
    pub = [r for r in runs if r["task"] == "publish" and r["status"] == "success"]
    first = ops.first_publish_times(pub)
    starts = {
        (r["run_id"], r["interval_end"]): r["started_at"] for r in runs if r["task"] == "hourly"
    }
    out = {}
    for r in pub:
        h = r["interval_end"]
        if r["finished_at"] == first[h] and h not in out:
            out[h] = (first[h], starts.get((r["run_id"], h)), r["run_id"])
    return out


def check_a2(runs, hours, before):
    """(a)2: no hold over 4 minutes, and no AT4 miss next to a run with a hold."""
    hs = set(hours)
    all_holds, unlinked = holds(runs)
    unlinked = [x for x in unlinked if x["interval_end"] in hs]
    gha = [x for x in unlinked if x["orchestrator"] == "github-actions"]
    if gha:
        raise Refused(
            f"{len(gha)} shadow-day github-actions shadow rows have no single hourly row (first "
            f"{gha[0]['run_id']} for {iso(gha[0]['interval_end'])}): (a)2 cannot see those runs"
        )
    week = [x for x in all_holds if x["hour"] in hs]
    long = [x for x in week if x["hold"] > HOLD_MAX]
    held = [x for x in all_holds if x["hold"] > timedelta(0)]
    firsts = first_runs(runs)
    late, blamed, notes, anchors = [], [], [], []
    for h in hours:
        fp = firsts.get(h)
        if fp is not None and fp[0] - h <= ops.ON_TIME:
            continue
        if fp is None:
            anchor, kind = h + ops.ON_TIME, "never published"
        elif fp[1] is None:
            anchor, kind = fp[0], "published by a run with no hourly row (its publish time used)"
            notes.append(f"{iso(h)}: {kind}")
        else:
            anchor, kind = fp[1], f"first published {secs(fp[0] - h)} s after its end"
        anchors.append(anchor)
        near = [x for x in held if anchor - BEFORE <= x["run_end"] <= anchor]
        late.append({"hour": iso(h), "kind": kind, "anchor": iso(anchor), "held_by": len(near)})
        for x in near:
            blamed.append(
                {"late_hour": iso(h), "run_id": x["run_id"], "run_end": iso(x["run_end"])}
            )

    def period(hrs):
        first_pub = {h: f[0] for h, f in firsts.items()}
        fresh = ops.freshness(hrs, first_pub)
        delays = [secs(first_pub[h] - h) for h in hrs if h in first_pub]
        to_pub = [secs(firsts[h][0] - firsts[h][1]) for h in hrs if h in firsts and firsts[h][1]]
        return {
            **fresh,
            "median_publish_delay_s": median(delays),
            "median_run_start_to_publish_s": median(to_pub),
        }

    durations = {}
    for name, keep in (("all", lambda r: True), ("logging", lambda r: logged_value(r["d"]))):
        ds = [
            secs(r["finished_at"] - r["started_at"])
            for r in runs
            if r["task"] == "shadow_casual_v2" and r["interval_end"] in hs and keep(r)
        ]
        durations[name] = {
            "rows": len(ds),
            "median_s": median(ds),
            "p95_s": p95(ds),
            "max_s": max(ds, default=None),
        }
    # Not deciding: how far (a)2 leans on the hourly row's started_at being after the slot it
    # was scheduled for. A run that started a little after a slot is read as waiting for the
    # next one; if its started_at was stamped late, it was the slot just passed it waited on.
    soon = [x for x in week if x["run_start"] - prev_slot(x["run_start"]) <= timedelta(minutes=2)]
    alt = [x["run_end"] - max(prev_slot(x["run_start"]), x["shadow_start"]) for x in soon]
    sensitivity = {
        "runs_started_within_2_min_after_a_slot": len(soon),
        "their_longest_hold_from_that_slot_s": secs(max([*alt, timedelta(0)])),
        "longest_run_end_after_shadow_start_s": secs(
            max([x["run_end"] - x["shadow_start"] for x in week] + [timedelta(0)])
        ),
        "late_hours_with_a_shadow_run_ending_in_the_10_min_before": sum(
            any(a - BEFORE <= x["run_end"] <= a for x in all_holds) for a in anchors
        ),
    }
    out = {
        "runs_with_a_shadow_row": len(week),
        "other_orchestrator_shadow_rows_without_one_hourly_row": [
            f"{x['run_id']} ({x['orchestrator']}) {iso(x['interval_end'])}" for x in unlinked
        ],
        "runs_with_a_hold": sum(x["hold"] > timedelta(0) for x in week),
        "longest_hold_s": secs(max((x["hold"] for x in week), default=timedelta(0))),
        "holds": [
            {
                **{
                    k: iso(v) if isinstance(v, datetime) else v for k, v in x.items() if k != "hold"
                },
                "hold_s": secs(x["hold"]),
            }
            for x in week
            if x["hold"] > timedelta(0)
        ],
        "holds_over_4_min": len(long),
        "late_hours": late,
        "late_hours_next_to_a_hold": blamed,
        "pass": not long and not blamed,
        "reported": {
            "shadow_days": period(hours),
            "seven_days_before": period(before),
            "shadow_task_duration": durations,
            "start_time_sensitivity_not_deciding": sensitivity,
        },
        "notes": notes,
    }
    say(
        f"(a)2 holds: {out['runs_with_a_hold']} of {out['runs_with_a_shadow_row']} runs held the "
        f"next slot, longest {out['longest_hold_s']} s, {len(long)} over 4 min; {len(late)} hours "
        f"missed AT4, {len(blamed)} next to a hold: {'PASS' if out['pass'] else 'FAIL'}"
        f"{f'; {len(unlinked)} non-GHA shadow rows had no hourly row' if unlinked else ''}"
    )
    for x in out["holds"]:
        say(f"  hold {x['hold_s']} s: {x['run_id']} ({x['orchestrator']}) for {x['hour']}")
    for x in late:
        say(
            f"  AT4 miss {x['hour']}: {x['kind']}; holding runs ended in the 10 min before: "
            f"{x['held_by']}"
        )
    for k, v in out["reported"].items():
        say(f"  reported, {k}: {json.dumps(v)}")
    return out


# --- check (b) ---------------------------------------------------------------------------------

TOL = 1e-6
WORST = 10
ARROW_TS = pa.timestamp("us", tz="UTC")
# shadow.read_inputs's columns; the gate's feat reads idea_rank, data_grade and
# feasible_quantity too (of published rows, none of which comes from the record here)
RECORD_COLS = (
    "item_id",
    "snapshot_at",
    "horizon",
    "members",
    "buy_price",
    "sell_price",
    "bought_qty",
    "realised_gp",
    "promised_gp",
    "outcome",
    "not_flippable",
    "idea_rank",
    "data_grade",
    "feasible_quantity",
)
MART_COLS = (
    "snapshot_at",
    "item_id",
    "idea_rank",
    "members",
    "data_grade",
    "buy_price",
    "sell_price",
    "feasible_quantity",
    "net_gp",
    "is_idea",
)
PRICE_COLS = ("bucket_start", "item_id", "avg_high_price", "high_volume", "avg_low_price")
PRICE_COLS += ("low_volume",)


def available(con, runs, lo, hi, notes):
    """The inputs the shadow days' hours could read, each row with when it became available
    (`avail_at`): a record row when the first successful score_paper run covering its idea
    hour finished, a mart idea row when its hour's first successful build_snapshot finished, a
    price row at its bucket's manifest `fetched_at`. Rows never covered, built or recorded have
    none. Returns the counts of those and each hour's build_snapshot finishes."""
    start = lo - timedelta(days=paper.GRADE_DAYS)
    rec_where = (
        f"r.scorer_version = '{paper.SCORER_VERSION}' and r.snapshot_at >= {gate.ts(start)} "
        f"and r.snapshot_at < {gate.ts(hi)}"
    )
    rec_hours = [
        h
        for (h,) in con.sql(
            f"select distinct snapshot_at from paper_record r where {rec_where}"
        ).fetchall()
    ]
    cover = {}
    for r in runs:
        for h in covers(r, rec_hours):
            cover[h] = min(cover.get(h, r["finished_at"]), r["finished_at"])
    builds = {}
    for r in runs:
        if r["task"] == "build_snapshot" and r["status"] == "success":
            builds.setdefault(r["interval_end"], []).append(r["finished_at"])
    for name, d in (("cover_at", cover), ("built_at", {h: min(v) for h, v in builds.items()})):
        t = pa.table(
            {"h": pa.array(list(d), ARROW_TS), "avail_at": pa.array(list(d.values()), ARROW_TS)}
        )
        con.register(f"{name}_arrow", t)
        con.sql(f"create or replace temp table {name} as select * from {name}_arrow")
    cols = ", ".join(f"r.{c}" for c in RECORD_COLS)
    con.sql(f"""create or replace temp table rec_av as
        select {cols}, c.avail_at from paper_record r left join cover_at c on c.h = r.snapshot_at
        where {rec_where}""")
    cols = ", ".join(f"m.{c}" for c in MART_COLS)
    con.sql(f"""create or replace temp table mart_av as
        select {cols}, b.avail_at from market_snapshot m left join built_at b on b.h = m.snapshot_at
        where m.policy_id = '{CASUAL_V1.id}' and m.is_idea
          and m.snapshot_at > {gate.ts(lo - shadow.RECENT_IDEAS)}
          and m.snapshot_at < {gate.ts(hi)}""")
    dup = con.sql(
        "select count(*) from (select bucket_start from buckets group by 1 having count(*) > 1)"
    ).fetchone()[0]
    if dup:
        warn(
            notes, f"{dup} buckets have more than one manifest row: the earliest fetched_at counts"
        )
    cols = ", ".join(f"p.{c}" for c in PRICE_COLS)
    con.sql(f"""create or replace temp table price_av as
        with b as (select bucket_start, min(fetched_at) fetched_at from buckets group by 1)
        select {cols}, b.fetched_at avail_at from prices p left join b using (bucket_start)
        where p.bucket_start >= {gate.ts(lo - shadow.PRICE_WINDOW)}
          and p.bucket_start < {gate.ts(hi)}
          and p.item_id in (select item_id from mart_av where snapshot_at >= {gate.ts(lo)})""")
    out = {}
    for name, label in (
        (
            "rec_av",
            "record rows of the 14 days before and the shadow days no score_paper run covered",
        ),
        (
            "mart_av",
            "mart idea rows of the 26 hours before and the shadow days whose hour never built",
        ),
        ("price_av", "price rows of the 7 days before and the shadow days with no manifest record"),
    ):
        n, never = con.sql(
            f"select count(*), count(*) filter (where avail_at is null) from {name}"
        ).fetchone()
        out[name] = {"rows": n, "never_available": never}
        say(f"  {label}: {never:,} of {n:,}")
    return out, builds


def offline_hour(model, h, rec, mart, prices):
    """p_model and the score of the hour's published ideas from prediction_gate.py's own record
    and feature tables over the as-of inputs, the artefact applied as shadow_parity.offline_p
    does. The mart rows join `scored` with no horizon and no outcome, so they add no step to
    the record (an idea enters at its horizon) and give the side (`mem`) and the hour's pool;
    no record row is published here. Returns item -> (p, score) or (None, reason), and the
    record window's size at the hour by the gate and by a direct count."""
    c = duckdb.connect()
    c.sql("set TimeZone = 'UTC'")
    for name, table in (("rec", rec), ("mart", mart), ("prices", prices)):
        c.register(name, table)
    paper.register_not_flippable(c)
    hh = gate.ts(h)
    c.sql(f"""create table scored as
    select item_id, snapshot_at, members, idea_rank, data_grade, buy_price, sell_price,
        feasible_quantity, promised_gp, horizon, bought_qty, realised_gp, outcome, not_flippable,
        false as published
    from rec
    union all
    select m.item_id, m.snapshot_at, m.members, m.idea_rank, m.data_grade, m.buy_price,
        m.sell_price, m.feasible_quantity, m.net_gp, null::timestamptz, null::bigint,
        null::bigint, null::varchar, n.item_id is not null,
        m.snapshot_at = {hh} and m.idea_rank <= {paper.PUBLISHED_RANK}
    from mart m left join not_flippable n using (item_id)""")
    direct = c.sql(
        f"select count(*) from rec where not not_flippable and horizon <= {hh} and "
        f"snapshot_at >= {gate.ts(h - timedelta(days=paper.GRADE_DAYS))}"
    ).fetchone()[0]
    out, window = {}, 0
    if c.sql("select count(*) from scored where not not_flippable").fetchone()[0]:
        gate.build_records(c, h)
        window = c.sql(f"select coalesce(sum(n), 0) from all_h where h = {hh}").fetchone()[0]
        gate.build_features(c)
        cols = [d[0] for d in c.sql("describe feat").fetchall()]
        a = model["baseline"]["alpha"]
        for t in c.sql(f"select * from feat where snapshot_at = {hh}").fetchall():
            r = dict(zip(cols, t, strict=True))
            if gate.p0_of(r, a) is None:
                out[r["item_id"]] = (None, "no record at the hour")
            else:
                out[r["item_id"]] = shadow_parity.offline_p(model, r)
    c.close()
    return out, (window, direct)


class Pair:
    """One comparison of p_model: rows, missing values, mismatches and the worst rows."""

    def __init__(self, name):
        self.name, self.rows, self.missing, self.mismatches = name, 0, 0, 0
        self.max_abs, self.worst = 0.0, []

    def add(self, h, item, a, b):
        self.rows += 1
        if a is None or b is None or not (math.isfinite(a) and math.isfinite(b)):
            self.missing += 1
            self.mismatches += 1
            self.worst.append((float("inf"), iso(h), item, a, b))
        else:
            d = abs(a - b)
            self.max_abs = max(self.max_abs, d)
            self.mismatches += d > TOL
            self.worst.append((d, iso(h), item, a, b))
        self.worst = sorted(self.worst, key=lambda w: -w[0])[:WORST]

    def report(self):
        return {
            "rows": self.rows,
            "max_abs_diff": self.max_abs,
            "mismatches": self.mismatches,
            "missing": self.missing,
            "worst": [
                {
                    "hour": h,
                    "item_id": i,
                    "a": a,
                    "b": b,
                    "abs_diff": None if d == float("inf") else d,
                }
                for d, h, i, a, b in self.worst
            ],
        }


def check_b(con, runs, model, lo, hi, notes):
    """Every counted row of the shadow days against p_model recomputed offline from the inputs
    as they stood at its logged_at (deciding), with ge_intel.shadow's online scoring of the same
    inputs beside it (diagnostic only)."""
    say("check (b): online and offline parity")
    inputs, builds = available(con, runs, lo, hi, notes)
    never = {k: v["never_available"] for k, v in inputs.items() if v["never_available"]}
    if never:
        raise Refused(
            f"(b): input rows that never became available {never} (no covering score_paper run, "
            "no successful build_snapshot or no manifest record): the pull is not whole"
        )
    logged = {}
    dups = 0
    rel = con.sql(
        "select snapshot_at, logged_at, item_id, p_model, score, candidate_rank from counted "
        f"where snapshot_at >= {gate.ts(lo)} and snapshot_at < {gate.ts(hi)} order by 1, 3"
    )
    n_counted = 0
    for h, t, item, p, s, rank in rel.fetchall():
        n_counted += 1
        g = logged.setdefault((h, t), {})
        dups += item in g
        g[item] = (p, s, rank)
    pairs = {k: Pair(k) for k in ("logged_vs_offline", "online_vs_logged", "online_vs_offline")}
    late_rows, late_hours, unrecorded, rebuilt, errors, faults = 0, [], 0, [], [], []
    not_logged, score_max, top_differ = 0, 0.0, []
    for k, ((h, t), rows) in enumerate(sorted(logged.items())):
        hh, tt = gate.ts(h), gate.ts(t)
        rec = con.sql(
            f"select * exclude (avail_at) from rec_av where avail_at <= {tt} and snapshot_at >= "
            f"{gate.ts(h - timedelta(days=paper.GRADE_DAYS))} and snapshot_at <= {hh}"
        ).to_arrow_table()
        mart = con.sql(
            f"select * exclude (avail_at) from mart_av where avail_at <= {tt} and snapshot_at > "
            f"{gate.ts(h - shadow.RECENT_IDEAS)} and snapshot_at <= {hh}"
        ).to_arrow_table()
        span = f"bucket_start >= {gate.ts(h - shadow.PRICE_WINDOW)} and bucket_start < {hh}"
        items = f"select item_id from mart_av where snapshot_at = {hh}"
        prices = con.sql(
            f"select * exclude (avail_at) from price_av where avail_at <= {tt} and {span} and "
            f"item_id in ({items} and avail_at <= {tt})"
        ).to_arrow_table()
        late, none = con.sql(
            f"select count(*) filter (where avail_at > {tt}), count(*) filter (where avail_at is "
            f"null) from price_av where {span} and item_id in ({items})"
        ).fetchone()
        late_rows += late
        unrecorded += none
        if late:
            late_hours.append({"hour": iso(h), "rows": late})
        for b in sorted(builds):
            if h - shadow.RECENT_IDEAS < b <= h and min(builds[b]) <= t < max(builds[b]):
                rebuilt.append({"hour": iso(h), "mart_hour": iso(b)})
        off, (win_gate, win_direct) = offline_hour(model, h, rec, mart, prices)
        if win_gate != win_direct:
            faults.append(f"{iso(h)}: the gate's record window holds {win_gate}, {win_direct} rows")
        try:
            on = {
                o["item_id"]: o["p_model"]
                for o in shadow.score_hour(model, shadow.hour_rows(h, mart, rec, prices))
            }
        except (ValueError, RuntimeError) as exc:
            on = {}
            errors.append(f"{iso(h)}: {exc}")
        for item, (p, s, _rank) in rows.items():
            q, qs = off.get(item, (None, None))
            pairs["logged_vs_offline"].add(h, item, p, q)
            pairs["online_vs_logged"].add(h, item, on.get(item), p)
            pairs["online_vs_offline"].add(h, item, on.get(item), q)
            if q is not None:
                score_max = max(score_max, abs(s - qs))
        not_logged += len(set(off) - set(rows))
        ranked = sorted(
            ((i, v[1]) for i, v in off.items() if v[0] is not None), key=lambda x: (-x[1], x[0])
        )
        mine = {i for i, _ in ranked[: model["top"]]}
        theirs = {i for i, v in rows.items() if v[2] is not None and v[2] <= model["top"]}
        if mine != theirs:
            top_differ.append(iso(h))
        if (k + 1) % 24 == 0:
            say(f"  {k + 1} of {len(logged)} hours")
    if faults:
        raise Refused(f"the offline record window is not the record's: {faults[:3]}")
    for e in errors[:10]:
        warn(notes, f"(b) online diagnostic: {e}")
    for r in rebuilt[:10]:
        warn(
            notes,
            f"(b) mart hour {r['mart_hour']} was built again after hour {r['hour']} was "
            "logged: the cache holds the later rows",
        )
    compared = pairs["logged_vs_offline"].rows
    passed = compared == n_counted > 0 and not dups and pairs["logged_vs_offline"].mismatches == 0
    out = {
        "pass": passed,
        "tolerance": TOL,
        "hours": len(logged),
        "counted_rows_in_shadow_days": n_counted,
        "rows_compared": compared,
        "duplicate_logged_rows": dups,
        "pairs": {k: v.report() for k, v in pairs.items()},
        "offline_rows_not_logged": not_logged,
        "score_max_abs_diff_logged_vs_offline": score_max,
        "top_hours_differing_logged_vs_offline": top_differ,
        "inputs": inputs,
        "price_rows_fetched_after_logged_at": late_rows,
        "hours_with_price_rows_fetched_after_logged_at": late_hours,
        "price_rows_with_no_manifest_record_in_logged_hours": unrecorded,
        "mart_hours_built_again_after_logged_at": rebuilt,
        "online_errors": errors,
    }
    say(
        f"  hours {len(logged)}, counted rows {n_counted:,}, compared {compared:,}, duplicates "
        f"{dups}, offline rows not logged {not_logged}"
    )
    say(
        f"  price rows of the logged hours fetched after logged_at though their bucket is before "
        f"the hour: {late_rows:,} (in {len(late_hours)} hours); with no manifest record: "
        f"{unrecorded:,}"
    )
    for k, v in pairs.items():
        say(
            f"  {k}{' (deciding)' if k == 'logged_vs_offline' else ' (diagnostic)'}: rows "
            f"{v.rows:,}, max |diff| {v.max_abs:.3g}, mismatches {v.mismatches} "
            f"(missing {v.missing})"
        )
        for d, wh, _item, _a, _b in v.worst[:3]:
            say(f"    worst: hour {wh}, |diff| {d:.3g}")
    say(
        f"  reported: score max |diff| logged vs offline {score_max:.3g}; hours whose top "
        f"{model['top']} differ: {len(top_differ)}"
    )
    say(f"(b): {'PASS' if passed else 'FAIL'}")
    return out


def b_outside(con, runs, model, lo, hi, notes):
    """Not deciding: (b)'s comparison of the counted rows before and after the shadow days (the
    registration's "every logged row"; the verdict judges the shadow days). Nothing here can
    raise or change (b); a mismatch, or a span that cannot be compared, is warned about."""
    first, last = con.sql("select min(snapshot_at), max(snapshot_at) from counted").fetchone()
    spans = {"before": (first, lo), "after": (hi, last + HOUR)}
    out = {}
    for name, (a, z) in spans.items():
        if a >= z:
            out[name] = {"counted_rows": 0}
            continue
        say(f"reported, not deciding: (b) on the counted rows {name} the shadow days")
        try:
            r = check_b(con, runs, model, a, z, [])
            lv = r["pairs"]["logged_vs_offline"]
            out[name] = {
                "from": iso(a),
                "to": iso(z),
                "counted_rows": r["counted_rows_in_shadow_days"],
                "rows_compared": r["rows_compared"],
                "mismatches": lv["mismatches"],
                "missing": lv["missing"],
                "max_abs_diff": lv["max_abs_diff"],
            }
            if lv["mismatches"] or r["rows_compared"] != r["counted_rows_in_shadow_days"]:
                warn(
                    notes,
                    f"(b), not deciding: {lv['mismatches']} mismatches, {r['rows_compared']} of "
                    f"{r['counted_rows_in_shadow_days']} rows compared, {name} the shadow days",
                )
        except Exception as exc:  # noqa: BLE001
            out[name] = f"not computed: {exc!r}"
            warn(notes, f"(b), not deciding, {name} the shadow days: {out[name]}")
    return out


# --- check (c) ---------------------------------------------------------------------------------

C_COLS = ("bought_qty", "realised_gp", "outcome", "horizon")  # the cross-check's columns


class NotJudgeable(Refused):
    """(c) cannot be computed as registered on these inputs."""


def c_connect(cache, lo, hi):
    """prediction_gate.connect's inputs over the pulled files: `scored` is the whole paper-v1
    casual-v1 record (the baseline's record windows and calibration maps reach weeks back),
    `ideas` the mart's casual-v1 idea rows of the shadow days only (matched first and the
    cross-check rescore nothing else), `publishes` and `prices` as paper.connect_cache has them."""
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    path = {n: cache / f"{n.replace('/', '__')}.parquet" for n in TABLES}
    con.sql(
        f"create table scored as select * from read_parquet('{path['gold/paper_record']}') "
        f"where scorer_version = '{paper.SCORER_VERSION}' and policy_id = '{CASUAL_V1.id}'"
    )
    con.sql(
        "create view prices as select bucket_start, item_id, avg_high_price, high_volume, "
        f"avg_low_price, low_volume from read_parquet('{path['silver/prices_5m']}')"
    )
    con.sql(
        f"create view ideas as select * from read_parquet('{path['gold/market_snapshot']}') "
        f"where is_idea and policy_id = '{CASUAL_V1.id}' and snapshot_at >= {gate.ts(lo)} "
        f"and snapshot_at < {gate.ts(hi)}"
    )
    con.sql(
        "create view publishes as select interval_end as snapshot_at, min(finished_at) as "
        f"published_at from read_parquet('{path['ops/task_runs']}') "
        "where task = 'publish' and status = 'success' group by 1"
    )
    paper.register_not_flippable(con)
    return con


def c_pool(con, logged, alpha, last_hour):
    """The evaluated ideas: the gate's own `feat` rows (the record's published ideas not on the
    not_flippable seed, with y, realised GP, horizon and the baseline's record) at the counted
    rows' keys, each with its logged p_model, p_baseline and candidate_rank, and
    prediction-baseline-v1 calibrated by the map of its Monday week (prediction_gate). `logged`:
    (snapshot_at, item_id) -> (p_model, p_baseline, candidate_rank, idea_rank) of the counted
    shadow-day rows. The candidate's picks come from candidate_rank: `_score` is set so that the
    gate's ranking by score is the logged rank."""
    dup = con.sql(
        "select count(*) from (select snapshot_at, item_id from scored group by all "
        "having count(*) > 1)"
    ).fetchone()[0]
    if dup:
        raise NotJudgeable(f"{dup} (snapshot_at, item_id) keys are in the paper-v1 record twice")
    gate.build_records(con, last_hour)
    gate.build_features(con)
    cols = [c[0] for c in con.sql("describe feat").fetchall()]
    rows = [dict(zip(cols, t, strict=True)) for t in con.sql("select * from feat").fetchall()]
    for r in rows:
        r["_p0"] = {alpha: gate.p0_of(r, alpha)}
    hours = {h for h, _ in logged}
    weeks = sorted({gate.monday(h) for h in hours})
    cals = gate.calibrators(rows, weeks, alpha)
    ev = [r for r in rows if r["snapshot_at"] in hours]
    mine = {(r["snapshot_at"], r["item_id"]) for r in ev}
    if mine != set(logged):
        raise NotJudgeable(
            f"the counted rows and the record's published flippable ideas of the counted hours "
            f"differ: {len(set(logged) - mine)} counted rows have no such record row, "
            f"{len(mine - set(logged))} record rows have no counted row"
        )
    bad_rank, null = 0, 0
    for r in ev:
        p, pb, rank, logged_rank = logged[(r["snapshot_at"], r["item_id"])]
        bad_rank += logged_rank != r["idea_rank"]
        null += r["realised_gp"] is None or p is None or not math.isfinite(p)
        c = cals.get(gate.monday(r["snapshot_at"]))
        r["_p"], r["_p_logged_baseline"], r["_rank"] = p, pb, rank
        r["_score"] = -rank if rank is not None else float("-inf")
        r["_p0v"] = r["_p0"][alpha]
        r["_pcal"] = gate.calibrate(c, r["_p0v"]) if c and r["_p0v"] is not None else None
        r["_rate"] = c[2] if c else None
    if bad_rank:
        raise NotJudgeable(f"{bad_rank} counted rows' idea_rank is not the record's")
    if null:
        raise NotJudgeable(
            f"{null} evaluated ideas have no realised GP or no finite logged p_model"
        )
    in_top = con.sql(
        "select count(distinct snapshot_at) from scored where published and not_flippable and "
        f"idea_rank <= {gate.TOP} and snapshot_at in (select unnest(?))",
        params=[sorted(hours)],
    ).fetchone()[0]
    maps = {
        str(w.date()): None if c is None else {"ideas": c[3], "days": c[4], "blocks": len(c[0])}
        for w, c in cals.items()
    }
    return ev, {"calibration_maps": maps, "hours_with_bond_in_top_10": in_top}


def c_measures(ev, days):
    """Every measure of casual-v2.md's gate on the evaluated ideas, by prediction_gate.evaluate,
    and the two clauses from its unrounded gate result, after checking what evaluate cannot
    see: the candidate's picks are exactly the logged ranks 1 to 10, and every idea has a
    calibrated baseline (so the two Brier scores are on the same ideas)."""
    if not ev:
        raise NotJudgeable("no evaluated ideas")
    by_hour = {}
    for r in ev:
        by_hour.setdefault(r["snapshot_at"], []).append(r)
    bad = [
        iso(h)
        for h, rs in by_hour.items()
        if sorted(r["_rank"] for r in rs if r["_rank"] is not None)
        != list(range(1, min(gate.TOP, len(rs)) + 1))
    ]
    if bad:
        raise NotJudgeable(f"{len(bad)} hours' candidate_rank is not 1 to 10 once each: {bad[:3]}")
    short = sum(1 for r in ev if r["_pcal"] is None)
    if short:
        raise NotJudgeable(
            f"(c)2: {short} of {len(ev)} ideas have no calibrated baseline (no map for their "
            "week, or no record at their hour)"
        )
    out, keys = gate.evaluate(ev)
    if out["days"] < days:
        raise NotJudgeable(
            f"(c)1: {out['days']} of {days} shadow days have a counted hour; the registration "
            "resamples all of them"
        )
    for h, (cand, _base) in keys.items():
        picked = {(h, r["item_id"]) for r in by_hour[h] if r["_rank"] is not None}
        if set(cand) != picked:
            raise NotJudgeable(f"{iso(h)}: the gate's top 10 is not the logged candidate_rank")
    pb = [(r["_p_logged_baseline"], r["y"]) for r in ev if r["_p_logged_baseline"] is not None]
    g = out["gate"]
    c1 = {
        "pass": g["gain_lower_end_above_0"],
        "mean_daily_gain": out["mean_daily_gain"],
        "ci90": out["gain_ci90"],
        "lower_end": out["gain_ci90"][0],
        "lower_end_rule": "prediction_gate's own: the lower end rounded to whole GP, above 0",
        "share_of_resamples_above_0": out["bootstrap"]["share_of_resamples_above_0"],
        "days": out["days"],
        "days_expected": days,
        "resamples": gate.REPS,
        "seed": gate.SEED,
    }
    c2 = {
        "pass": g["brier_no_worse"],
        "brier_model": out["brier_model"],
        "brier_baseline_calibrated": out["brier_baseline_calibrated"],
        "ideas": out["ideas_with_baseline"],
    }
    reported = {
        "brier_logged_p_baseline_not_deciding": round(
            gate.brier([p for p, _ in pb], [y for _, y in pb]), 5
        )
        if pb
        else None,
        "logged_p_baseline_null": len(ev) - len(pb),
        "brier_baseline_p0": out["brier_baseline_p0"],
        "baseline_brier_skill": out["baseline_brier_skill"],
        "precision_at_10_candidate": out["precision_at_10_candidate"],
        "precision_at_10_casual_v1": out["precision_at_10_casual_v1"],
        "auc_model": out["auc_model"],
        "auc_baseline": out["auc_baseline"],
        "log_loss_model": out["log_loss_model"],
        "log_loss_baseline": out["log_loss_baseline"],
        "base_rate": out["base_rate"],
        "casual_v1_hours_short_of_10": out["casual_v1_filled_from_rank_11"]["hours_short_of_10"],
    }
    return {"c1": c1, "c2": c2, "pass": g["pass"], "reported": reported, "measures": out}, keys


def plain_gains(con, lo, hi):
    """The daily gains again, by plain SQL over the counted rows and the record: the candidate's
    candidate_rank 1 to 10 against casual-v1's idea_rank 1 to 10 of the same counted rows."""
    return {
        str(d): g
        for d, g in con.sql(
            f"""select c.snapshot_at::date d,
                sum(case when c.candidate_rank <= {gate.TOP} then r.realised_gp else 0 end)
                - sum(case when r.idea_rank <= {gate.TOP} then r.realised_gp else 0 end)
            from counted c join paper_record r using (snapshot_at, item_id)
            where r.scorer_version = '{paper.SCORER_VERSION}' and r.policy_id = '{CASUAL_V1.id}'
              and c.snapshot_at >= {gate.ts(lo)} and c.snapshot_at < {gate.ts(hi)}
            group by 1"""
        ).fetchall()
    }


def cross_check(con, lo, hi, ev):
    """Reported only: the shadow days' record rows against paper.score run here on the cache's
    mart rows, publish times and prices. score_paper scored each hour once, with the prices it
    had and its run's end as the data end; here the data end is the cache's newest bucket."""
    end = paper.data_end(con)
    con.sql(
        "create temp table local_score as select snapshot_at, item_id, "
        f"{', '.join(C_COLS)} from ({paper.score_sql(CASUAL_V1, end)})"
    )
    con.register(
        "c_keys",
        pa.table(
            {
                "snapshot_at": pa.array([r["snapshot_at"] for r in ev], ARROW_TS),
                "item_id": pa.array([r["item_id"] for r in ev], pa.int32()),
            }
        ),
    )
    differ = " or ".join(f"r.{c} is distinct from l.{c}" for c in C_COLS)
    per_col = ", ".join(
        f"count(*) filter (where r.item_id is not null and l.item_id is not null and "
        f"r.{c} is distinct from l.{c}) {c}"
        for c in C_COLS
    )
    q = f"""
    with r as (select * from scored
               where snapshot_at >= {gate.ts(lo)} and snapshot_at < {gate.ts(hi)})
    select count(*) filter (where r.item_id is not null) record_rows,
        count(*) filter (where l.item_id is not null) local_rows,
        count(*) filter (where l.item_id is null) only_in_record,
        count(*) filter (where r.item_id is null) only_in_local,
        count(*) filter (where r.item_id is not null and l.item_id is not null and ({differ}))
            rows_differing,
        count(*) filter (where k.item_id is not null and l.item_id is not null and ({differ}))
            evaluated_ideas_differing,
        count(*) filter (where k.item_id is not null and l.item_id is null)
            evaluated_ideas_not_rescored,
        {per_col}
    from r full join local_score l on l.snapshot_at = r.snapshot_at and l.item_id = r.item_id
    left join c_keys k on k.snapshot_at = r.snapshot_at and k.item_id = r.item_id
    """
    rel = con.sql(q)
    vals = dict(zip(rel.columns, rel.fetchone(), strict=True))
    by_col = {c: vals.pop(c) for c in C_COLS}
    return {
        **vals,
        "rows_differing_by_column": by_col,
        "data_end": iso(end),
        "note": "reported only, it chooses no figure; score_paper scored each hour once with "
        "the prices it had and its run's end as the data end, the cache's data end is later",
    }


def check_c(con, cache, lo, hi, model, days, notes):
    """(c) on the counted rows of the shadow days, as casual-v2.md's gate (prediction_gate.py):
    (c)1 the day-block bootstrap's lower end of the mean daily gain above 0, (c)2 the model's
    Brier no worse than the baseline's calibrated Brier, with the secondary measures, matched
    first and the cross-check reported beside them."""
    say("check (c): the gate on the shadow days")
    logged = {
        (h, i): (p, pb, rank, ir)
        for h, i, p, pb, rank, ir in con.sql(
            "select snapshot_at, item_id, p_model, p_baseline, candidate_rank, idea_rank "
            f"from counted where snapshot_at >= {gate.ts(lo)} and snapshot_at < {gate.ts(hi)}"
        ).fetchall()
    }
    if not logged:
        raise NotJudgeable("no counted row in the shadow days")
    c2con = c_connect(cache, lo, hi)
    ev, info = c_pool(c2con, logged, model["baseline"]["alpha"], hi - HOUR)
    res, keys = c_measures(ev, days)
    plain = plain_gains(con, lo, hi)
    if plain != res["measures"]["daily_gains"]:
        raise Refused(
            f"the gate's daily gains {res['measures']['daily_gains']} are not the plain SQL's "
            f"{plain}"
        )
    try:  # optional readings: a failure here costs no figure
        picks = sorted({k for c, b in keys.values() for k in c + b})
        mf, n_mf = gate.matched_first(c2con, picks)
        res["matched_first"] = {**gate.mf_gain(keys, mf), "picks_rescored": n_mf}
    except Exception as exc:  # noqa: BLE001
        res["matched_first"] = f"not computed: {exc!r}"
    try:
        res["cross_check"] = cross_check(c2con, lo, hi, ev)
    except Exception as exc:  # noqa: BLE001
        res["cross_check"] = f"not computed: {exc!r}"
    c2con.close()
    res.update(
        {
            "judgeable": True,
            "hours": res["measures"]["hours"],
            "ideas": res["measures"]["ideas"],
            "plain_sql_daily_gains_agree": True,
            "alpha": model["baseline"]["alpha"],
            **info,
        }
    )
    c1, c2, rp = res["c1"], res["c2"], res["reported"]
    say(
        f"  hours {res['hours']}, ideas {res['ideas']}, days {c1['days']}; hours with the bond in "
        f"casual-v1's top 10: {info['hours_with_bond_in_top_10']}; maps {info['calibration_maps']}",
        f"(c)1 mean daily gain {c1['mean_daily_gain']:,} GP, 90% interval {c1['ci90']}, share of "
        f"resamples above 0 {c1['share_of_resamples_above_0']} (rule: {c1['lower_end_rule']}): "
        f"{'PASS' if c1['pass'] else 'FAIL'}",
        f"(c)2 Brier model {c2['brier_model']} vs baseline calibrated "
        f"{c2['brier_baseline_calibrated']} on {c2['ideas']:,} ideas: "
        f"{'PASS' if c2['pass'] else 'FAIL'}",
        f"  reported: {json.dumps(rp)}",
        f"  daily gains: {res['measures']['daily_gains']} (plain SQL agrees)",
        f"  matched first: {res['matched_first']}",
        f"  cross-check: {res['cross_check']}",
        f"(c): {'PASS' if res['pass'] else 'FAIL'}",
    )
    return res


# --- the reports -------------------------------------------------------------------------------

OUTPUTS = ("verdict.json", "verdict.md", "shadow_verdict.json")  # the last: stage 2's name
LEANS_ON = (  # must be as at BASE_COMMIT (the docstring's run rule)
    "docs/research/probes/prediction_gate.py",
    "docs/research/probes/shadow_parity.py",
    "src/ge_intel/shadow.py",
    "src/ge_intel/ops.py",  # ON_TIME, first_publish_times, freshness
    "src/ge_intel/paper.py",  # PUBLISHED_RANK, GRADE_DAYS, SCORER_VERSION, score_sql
    "src/ge_intel/seeds/not_flippable.csv",  # paper.register_not_flippable
)
PROBE = "docs/research/probes/shadow_verdict.py"
BASE_COMMIT = "4291d03"
CONSEQUENCE = {  # docs/registrations/casual-v2-shadow.md (d)
    True: "pass: a later pull request may propose showing casual-v2, with a one-step rollback to "
    "casual-v1; logging continues until that pull request is decided; nothing is shown",
    False: "fail: the result is published on the methodology page with its figures, casual-v1 "
    "stays and the shadow task is switched off; a later attempt needs a fix, a new registration "
    "and new shadow days",
}


def git(*args):
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def provenance(cache, commits, model_path, days, notes):
    """The SHA-256 of every input and of the files the verdict leans on, and the probe's commit.
    The LEANS_ON files must be as at BASE_COMMIT: a registered run refuses if one changed, a
    rehearsal warns; a tree with uncommitted changes, or no git, is warned about."""
    tables = json.loads((cache / "pull.json").read_text())["tables"]
    changed = git("diff", "--name-only", BASE_COMMIT, "--", *LEANS_ON)
    status = git("status", "--porcelain")
    if changed:
        if days == DAYS:
            raise Refused(f"{changed.split()} changed since {BASE_COMMIT}: run at {BASE_COMMIT}")
        warn(notes, f"{changed.split()} changed since {BASE_COMMIT}: not the registered code")
    if changed is None or status is None:
        warn(notes, f"git could not say whether {LEANS_ON} are as at {BASE_COMMIT}")
    elif status:
        warn(notes, "the working tree has uncommitted changes: the commit is not the whole probe")
    return {
        "inputs_sha256": {
            **{f"{n.replace('/', '__')}.parquet": e["sha256"] for n, e in sorted(tables.items())},
            "pull.json": gate.sha256(cache / "pull.json"),
            "main_commits": gate.sha256(Path(commits)),
            "model": gate.sha256(Path(model_path)),
            "registration": gate.sha256(REGISTRATION),
        },
        "probe": {
            "git_commit": git("rev-parse", "HEAD"),
            "uncommitted_changes": None if status is None else bool(status),
            f"files_changed_since_{BASE_COMMIT}": None if changed is None else changed.split(),
            "files_sha256": {f: gate.sha256(REPO / f) for f in (PROBE, *LEANS_ON)},
        },
    }


def aggregates(x):
    """`x` without item-level data: no `worst` lists, no item_id, no item named in a text."""
    if isinstance(x, dict):
        return {k: aggregates(v) for k, v in x.items() if k not in ("worst", "item_id")}
    if isinstance(x, list | tuple):
        return [aggregates(v) for v in x]
    if isinstance(x, str):
        return ITEM.sub("an item", x)
    return x


def outside(o):
    """b_outside's result in a line."""
    return "; ".join(
        f"{k} {v}"
        if isinstance(v, str)
        else f"{k} {v.get('rows_compared', 0):,} of {v['counted_rows']:,} compared, "
        f"{v.get('mismatches', 0)} over {TOL}"
        for k, v in o.items()
    )


def markdown(r):
    c = r["c"]
    yes = {True: "pass", False: "FAIL", None: "not judgeable"}
    lines = [
        "# casual-v2 shadow week: verdict",
        "",
        f"**Verdict:** {r['verdict']}" + ("" if r["registered_verdict"] else " (REHEARSAL)"),
        "",
        f"**Consequence:** {r['consequence']}",
        "",
        "Shadow days: " + (f"{r['shadow_days'][0][:10]} to {r['shadow_days'][-1][:10]} (UTC)"),
        f"Counted rows: {r['counted_rows']:,}. Warnings: {len(r['warnings'])}.",
        "",
        "| clause | result | figures |",
        "|---|---|---|",
        f"| (a)1 logged share | {yes[r['clauses']['(a)1']]} | {r['a1']['logged_published_hours']}"
        f" of {r['a1']['published_hours']} published hours = {r['a1']['share']} (needs >= 0.95); "
        f"{len(r['a1']['published_hours_with_no_ideas'])} of them published no ideas (nothing to "
        f"log); share without those, not deciding: "
        f"{r['a1']['share_without_no_idea_hours_not_deciding']} |",
        f"| (a)2 holds | {yes[r['clauses']['(a)2']]} | {r['a2']['holds_over_4_min']} holds over "
        f"4 min, longest {r['a2']['longest_hold_s']} s, "
        f"{len(r['a2']['late_hours_next_to_a_hold'])} late hours next to a hold |",
    ]
    if r["b"].get("judgeable", True):
        lines += [
            f"| (b) parity | {yes[r['clauses']['(b)']]} | {r['b']['rows_compared']:,} of "
            f"{r['b']['counted_rows_in_shadow_days']:,} rows compared, "
            f"{r['b']['pairs']['logged_vs_offline']['mismatches']} over {TOL}; outside the "
            f"shadow days, not deciding: {outside(r['b_outside_shadow_days_not_deciding'])} |",
        ]
    else:
        lines += [f"| (b) | not judgeable | {r['b']['reason']} |"]
    if c.get("judgeable"):
        c1, c2, rp, m = c["c1"], c["c2"], c["reported"], c["measures"]
        lines += [
            f"| (c)1 gain | {yes[c1['pass']]} | mean daily gain {c1['mean_daily_gain']:,} GP, "
            f"90% interval {c1['ci90']} over {c1['days']} days ({c1['lower_end_rule']}) |",
            f"| (c)2 Brier | {yes[c2['pass']]} | model {c2['brier_model']} vs baseline "
            f"calibrated {c2['brier_baseline_calibrated']} on {c2['ideas']:,} ideas |",
            "",
            "## Secondary measures (reported, not deciding)",
            "",
            f"- Brier of the logged p_baseline (the frozen map): "
            f"{rp['brier_logged_p_baseline_not_deciding']}; uncalibrated p0: "
            f"{rp['brier_baseline_p0']}; baseline Brier skill: {rp['baseline_brier_skill']}",
            f"- Precision at 10: candidate {rp['precision_at_10_candidate']}, casual-v1 "
            f"{rp['precision_at_10_casual_v1']}",
            f"- AUC: model {rp['auc_model']}, baseline {rp['auc_baseline']}; log loss: model "
            f"{rp['log_loss_model']}, baseline {rp['log_loss_baseline']}; base rate "
            f"{rp['base_rate']}",
            f"- Mean daily net GP: candidate {m['mean_daily_net_gp_candidate']:,}, casual-v1 "
            f"{m['mean_daily_net_gp_casual_v1']:,}; picks in common {m['picks_in_common_share']}",
            f"- Bootstrap distribution: {m['bootstrap']['distribution']}, share of resamples "
            f"above 0 {m['bootstrap']['share_of_resamples_above_0']}",
            f"- Hours with the bond in casual-v1's top 10 (nine picks): "
            f"{c['hours_with_bond_in_top_10']}",
            f"- casual-v1 filled from rank 11 (the other reading): "
            f"{m['casual_v1_filled_from_rank_11']}",
            f"- Matched first: {c['matched_first']}",
            f"- Interval coverage: {m['interval_coverage']}",
            "",
            "Daily gains (GP):",
            "",
            "| day | gain |",
            "|---|---|",
            *[f"| {d} | {g:,} |" for d, g in m["daily_gains"].items()],
            "",
            "Calibration of p_model (ten bands):",
            "",
            "| band | n | mean p | observed |",
            "|---|---|---|---|",
            *[
                f"| {b['band']} | {b['n']} | {b['mean_p']} | {b['observed']} |"
                for b in m["calibration_model"]
            ],
            "",
            "## Cross-check (reported, chooses no figure)",
            "",
            f"{c['cross_check']}",
        ]
    else:
        lines += [f"| (c) | not judgeable | {c['reason']} |"]
    p = r["provenance"]
    lines += [
        "",
        "## Inputs and probe",
        "",
        "| file | SHA-256 |",
        "|---|---|",
        *[f"| {f} | `{h}` |" for f, h in p["inputs_sha256"].items()],
        "",
        f"Probe commit `{p['probe']['git_commit']}`, uncommitted changes: "
        f"{p['probe']['uncommitted_changes']}, files changed since {BASE_COMMIT}: "
        f"{p['probe'][f'files_changed_since_{BASE_COMMIT}']}.",
        "",
        "## Warnings",
        "",
        *[f"- {w}" for w in r["warnings"]],
        "",
    ]
    return ITEM.sub("an item", "\n".join(lines))


# --- judge -------------------------------------------------------------------------------------


def judge(cache, commits, model_path, out_dir, days=DAYS):
    cache, out_dir = Path(cache), Path(out_dir)
    for name in OUTPUTS:  # a refusal or a crash leaves no old verdict
        (out_dir / name).unlink(missing_ok=True)
    if days < 1:
        raise Refused(f"--days {days}: needs at least one day")
    notes = []
    model = shadow.load_model(Path(model_path))
    view, query, sha = registered_sql()
    if model["sha256"] != sha or model["model_version"] != REGISTERED_VERSION:
        raise Refused(f"{model_path}: SHA-256 {model['sha256']}, not the registered artefact")
    if f'cron: "{CRON}"' not in WORKFLOW.read_text():
        raise Refused(f"{WORKFLOW.name} no longer runs at {CRON}: the slots of (a)2 moved")
    shas = main_commits(commits)
    say(f"model {model['model_version']} sha256 {sha}", f"main commits: {len(shas)}")
    for s in shas:
        say(f"  {s}")
    con, pull = load(cache)
    prov = provenance(cache, commits, model_path, days, notes)  # before judging: the code run
    con.sql("create table main_commits (sha varchar)")
    con.executemany("insert into main_commits values (?)", [(s,) for s in shas])
    runs = runs_of(con)
    trap = traps(con, runs, shas, notes)

    con.sql(view)
    first = con.sql(query).fetchone()[0]
    counted = con.sql("select count(*) from counted").fetchone()[0]
    if first is None or not counted:
        raise Refused("no row counts: no counted shadow row, so no shadow days")
    con.sql("set TimeZone = 'Australia/Sydney'")
    con.sql(view)
    sydney = con.sql(query).fetchone()[0]
    con.sql("set TimeZone = 'UTC'")
    con.sql(view)
    if sydney != first:
        raise Refused(f"the first shadow day is {sydney} under Sydney's time, {first} under UTC")
    if first.hour or first.minute or first.second or first.microsecond:
        raise Refused(f"first_shadow_day {first} is not a UTC midnight")
    lo, hi = first, first + days * DAY
    hours = [lo + k * HOUR for k in range(24 * days)]
    before = [lo - 7 * DAY + k * HOUR for k in range(24 * 7)]
    say(
        f"first shadow day {iso(first)}; shadow days {lo.date()} to {(hi - DAY).date()} "
        f"({len(hours)} hours){'' if days == DAYS else ' REHEARSAL: --days is not 7'}"
    )
    pulled = datetime.fromisoformat(pull["pulled_at"])
    if pulled.tzinfo is None:
        raise Refused("pull.json's pulled_at has no time zone")
    say(f"  pulled {secs(pulled - hours[-1]) / 3600:.1f} hours after the last shadow-day hour")
    if pulled < hours[-1] + ops.ON_TIME:
        raise Refused("pulled before the last shadow-day hour's 45-minute deadline")
    dup = con.sql(
        "select count(*), min(snapshot_at) from (select snapshot_at from counted where "
        f"snapshot_at >= {gate.ts(lo)} and snapshot_at < {gate.ts(hi)} "
        "group by snapshot_at, item_id having count(*) > 1)"
    ).fetchone()
    if dup[0]:
        raise Refused(
            f"{dup[0]} shadow-day (snapshot_at, item_id) keys are counted more than once (first "
            f"{iso(dup[1])}): an hour logged twice cannot be judged"
        )
    link = link_counted(con, runs, shas, notes, hi)
    excl = exclusion(con, view, sha, lo, hi)
    cover = coverage(con, runs, hours, notes)
    a1 = check_a1(con, runs, hours, cover["no_ideas"], notes)
    a2 = check_a2(runs, hours, before)
    passed = a1["pass"] and a2["pass"]
    try:  # a refusal here leaves no verdict, unless (a) has failed already
        b = check_b(con, runs, model, lo, hi, notes)
    except Refused as exc:
        if passed:
            raise
        warn(notes, f"(b) cannot be judged ({exc}); the verdict stands on the failing (a)")
        b = {"judgeable": False, "reason": str(exc), "pass": None}
    try:
        c = check_c(con, cache, lo, hi, model, days, notes)
    except Refused as exc:
        if passed and b["pass"]:
            raise Refused(f"(c) cannot be judged: {exc}") from exc
        warn(notes, f"(c) cannot be judged ({exc}); the verdict stands on the failing (a) or (b)")
        c = {"judgeable": False, "reason": str(exc), "pass": False}
    b_out = b_outside(con, runs, model, lo, hi, notes)
    clauses = {
        "(a)1": a1["pass"],
        "(a)2": a2["pass"],
        "(b)": b["pass"],
        "(c)1": c["c1"]["pass"] if c["judgeable"] else None,
        "(c)2": c["c2"]["pass"] if c["judgeable"] else None,
    }
    ok, text = verdict_of(clauses)
    result = {
        "probe": "shadow_verdict",
        "registration": "docs/registrations/casual-v2-shadow.md (check c: casual-v2.md's gate)",
        "registered_verdict": days == DAYS,
        "rehearsal": days != DAYS,
        "verdict": text,
        "consequence": CONSEQUENCE[ok],
        "pass": ok,
        "clauses": clauses,
        "a_pass": passed,
        "b_pass": b["pass"],
        "c_pass": c["pass"],
        "provenance": prov,
        "pull": pull,
        "model": {"version": model["model_version"], "sha256": sha},
        "main_commits": shas,
        "first_shadow_day": iso(first),
        "shadow_days": [iso(lo + k * DAY) for k in range(days)],
        "counted_rows": counted,
        "traps": {**trap, **link},
        "exclusion": excl,
        "coverage": cover,
        "a1": a1,
        "a2": a2,
        "b": b,
        "b_outside_shadow_days_not_deciding": b_out,
        "c": c,
        "warnings": notes,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(aggregates(result), indent=2, default=str) + "\n"
    (out_dir / "verdict.json").write_text(text)
    (out_dir / "verdict.md").write_text(markdown(aggregates(result)))
    say(
        f"(a)1 {yes(clauses['(a)1'])}, (a)2 {yes(clauses['(a)2'])}, (b) {yes(clauses['(b)'])}, "
        f"(c)1 {yes(clauses['(c)1'])}, (c)2 {yes(clauses['(c)2'])}",
        f"VERDICT: {result['verdict']}"
        f"{'' if days == DAYS else ' (REHEARSAL, not the registered verdict)'}",
        f"  {result['consequence']}",
        f"  {len(notes)} warnings; written {out_dir / 'verdict.json'} and {out_dir / 'verdict.md'}",
        f"  probe commit {result['provenance']['probe']['git_commit']}",
    )
    return result


def verdict_of(clauses):
    """(d): the shadow passes only if every clause holds; a fail names the clauses that failed,
    and says so when (b) or (c) could not be judged (its clauses are None)."""
    if all(v is True for v in clauses.values()):
        return True, "pass"
    failed = [k for k, v in clauses.items() if v is False]
    unjudged = sorted({k[:3] for k, v in clauses.items() if v is None})  # "(b)", "(c)"
    return False, "fail" + (f" on {', '.join(failed)}" if failed else "") + "".join(
        f"; {u} not judged" for u in unjudged
    )


def yes(v):
    return {True: "PASS", False: "FAIL", None: "NOT JUDGEABLE"}[v]


# --- selftest: synthetic fixtures through the code's own writers -------------------------------

ST_SHA = "49a4590e388b1892da0b2ee061fe18ec5d141fa168373350c291101da1a95ca4"
MAIN = ["a" * 40, "b" * 40]
BRANCH = "c" * 40
PRE = datetime(2026, 12, 11, tzinfo=UTC)  # the first idea hour, scored by one backfill run
# (from 11 December: the baseline's map for the week of 21 December needs 7 days of record)
T0 = datetime(2026, 12, 20, 18, tzinfo=UTC)  # first hourly run; the first shadow day is 21 December
LAST = datetime(2026, 12, 24, 0, tzinfo=UTC)  # covers the record of 22 December's hours
D1 = datetime(2026, 12, 21, tzinfo=UTC)
FIVE = timedelta(minutes=5)
SIDE = D1 + 6 * HOUR  # item 2 changes sides here: the record lags, the mart gives the side
LATE_HOUR = D1 + 15 * HOUR  # the bucket before it is fetched after this hour and the next log
LATE_BUCKET = LATE_HOUR - FIVE
LATE_FETCH = LATE_HOUR + HOUR + timedelta(minutes=30)
WAIT_HOUR = D1 + 20 * HOUR  # its run leaves hour - 25 h waiting; the next run covers it
REBUILT = D1 + 30 * HOUR  # built again 2 hours later, after two logged hours that read it
_WORLD = []


def st_idea(h, n, item):
    """A casual-v1 idea row of the mart with every column the shadow and the gate read."""
    buy = {1: 1000 + n % 7, 2: 50_000 + 10 * (n % 5), 3: 200}[item]
    sell = buy + {1: 30 + n % 3, 2: 900, 3: 1}[item]
    qty = 100 * item + n % 11
    return {
        "snapshot_at": h,
        "snapshot_date": h.date(),
        "item_id": item,
        "policy_id": "casual-v1",
        "is_idea": True,
        "idea_rank": (item + n) % 3 + 1,
        "members": {1: True, 2: h < SIDE, 3: False}[item],
        "data_grade": "A" if (n + item) % 2 else "B",
        "buy_price": buy,
        "sell_price": sell,
        "feasible_quantity": qty,
        "net_gp": (sell - buy) * qty // 2,
        "tax_exempt": item == 3,
        "name": f"Item {item}",
    }


def st_record(i, n):
    """The record row paper.score_paper would write for idea `i`."""
    bought = i["feasible_quantity"] if (n * i["item_id"]) % 4 else 0
    gp = ((n * 7 + i["item_id"] * 3) % 5 - 1) * 100 if bought else 0
    return {
        **{k: i[k] for k in ("snapshot_at", "snapshot_date", "item_id", "policy_id")},
        **{k: i[k] for k in ("idea_rank", "members", "data_grade", "buy_price", "sell_price")},
        "scorer_version": "paper-v1",
        "published": i["idea_rank"] <= 100,
        "not_flippable": False,
        "horizon": i["snapshot_at"] + timedelta(hours=24, minutes=15),
        "feasible_quantity": i["feasible_quantity"],
        "promised_gp": i["net_gp"],
        "bought_qty": bought,
        "realised_gp": gp,
        "outcome": "loss" if gp < 0 else ("win" if gp > 0 else "flat"),
        "outage_buckets": 0,
    }


def st_scores(model, h, w, skip_record=None, skip_bucket=None):
    """Hour h scored by ge_intel.shadow on the inputs the fixture states were there: the mart's
    26 hours, the record to h - 25 h and the prices before h, less one record hour or bucket."""
    ideas = [i for i in w["ideas"] if h - shadow.RECENT_IDEAS < i["snapshot_at"] <= h]
    record = [r for r in w["record"] if r["snapshot_at"] <= h - 25 * HOUR]
    prices = [p for p in w["prices"] if p["bucket_start"] < h]
    return shadow.score_hour(
        model,
        shadow.hour_rows(
            h,
            pa.Table.from_pylist(ideas),
            pa.Table.from_pylist([r for r in record if r["snapshot_at"] != skip_record]),
            pa.Table.from_pylist([p for p in prices if p["bucket_start"] != skip_bucket]),
        ),
    )


def st_world():
    """Hourly runs from T0 to LAST shaped as tasks.hourly writes them (build_snapshot,
    publish, score_paper, shadow_casual_v2), three ideas an hour from PRE with their record
    rows, 5-minute prices and manifest buckets from 7 days before T0, and the shadow rows
    ge_intel.shadow scores for every hour. Late inputs: one bucket, one record hour (a waiting
    hour) and a mart hour built twice. Built once; each call returns a copy."""
    import copy

    if not _WORLD:
        _WORLD.append(st_build())
    return copy.deepcopy(_WORLD[0])


def st_build():
    import math

    model = shadow.load_model()
    runs, rows, ideas, record = [], [], [], []

    def run(rid, task, h, start, end, detail, n=0):
        runs.append(
            {
                "run_id": rid,
                "task": task,
                "interval_start": h - HOUR,
                "interval_end": h,
                "started_at": start,
                "finished_at": end,
                "status": "success",
                "detail": detail,
                "code_version": MAIN[n % 2],
                "orchestrator": "github-actions",
            }
        )

    h, n = PRE, 0
    while h <= LAST:
        n += 1
        ideas += [st_idea(h, n, item) for item in (1, 2, 3)]
        if h <= LAST - 25 * HOUR:
            record += [st_record(i, n) for i in ideas[-3:]]
        if h < T0:
            run(
                f"pre-{n}",
                "build_snapshot",
                h,
                h + 2 * timedelta(minutes=1),
                h + FIVE,
                {"ideas": 3},
            )
        h += HOUR
    first_hour = T0 - 25 * HOUR
    run(
        "pre-score",
        "score_paper",
        T0 - HOUR,
        T0 - timedelta(minutes=40),
        T0 - timedelta(minutes=30),
        {"hours_scored": 1, "first_hour": iso(PRE), "last_hour": iso(first_hour - HOUR)},
    )
    buckets, prices = [], []
    b, k = T0 - 7 * DAY, 0
    while b < LAST:
        fetched = LATE_FETCH if b == LATE_BUCKET else b + FIVE + timedelta(minutes=3)
        buckets.append(
            {
                "bucket_start": b,
                "bucket_date": b.date(),
                "item_count": 3,
                "trailing_median_items": 3.0,
                "status": "ok",
                "regime_id": "x",
                "raw_key": "k",
                "raw_sha256": "x",
                "fetched_at": fetched,
            }
        )
        for item in (1, 2, 3):
            if item == 3 and k % 2:
                continue
            base = {1: 1015.0, 2: 50_400.0, 3: 200.5}[item]
            wave = 1 + 0.01 * math.sin(k / 7 + item) + 0.002 * math.sin(k / 3)
            prices.append(
                {
                    "bucket_start": b,
                    "bucket_date": b.date(),
                    "item_id": item,
                    "avg_high_price": base * wave * 1.01,
                    "high_volume": 1 + (k * item) % 5,
                    "avg_low_price": None if item == 2 and k % 13 == 0 else base * wave,
                    "low_volume": 1 + (k + item) % 4,
                    "regime_id": "x",
                    "raw_sha256": "x",
                }
            )
        b, k = b + FIVE, k + 1
    h, n = T0, 0
    while h <= LAST:
        n += 1
        rid = f"gha-{n}-1"
        s0 = h + timedelta(minutes=10, seconds=1)
        m = timedelta(minutes=1)
        build_end = h + 7 * m + timedelta(seconds=50)
        run(rid, "build_snapshot", h, h + 7 * m + timedelta(seconds=10), build_end, {"ideas": 3}, n)
        if h == REBUILT:
            run("rebuild", "build_snapshot", h, h + 2 * HOUR, h + 2 * HOUR + m, {"ideas": 3})
        run(rid, "publish", h, h + 8 * m, h + 9 * m, {"deployed": True}, n)
        p = h - 25 * HOUR
        scored = {"hours_scored": 1, "ideas_scored": 3, "first_hour": iso(p), "last_hour": iso(p)}
        if h == WAIT_HOUR:
            scored = {"hours_scored": 0, "ideas_scored": 0}
        if h == WAIT_HOUR + HOUR:
            scored["first_hour"] = iso(p - HOUR)
        run(rid, "score_paper", h, h + 9 * m, s0, {**scored, "waiting": [], "deferred": 0}, n)
        if h == WAIT_HOUR:
            runs[-1]["detail"]["waiting"] = [iso(p)]
        logged_at = s0 + timedelta(seconds=0.1)
        for r in st_scores(
            model,
            h,
            {"ideas": ideas, "record": record, "prices": prices},
            skip_record=p if h == WAIT_HOUR else None,
            skip_bucket=LATE_BUCKET if logged_at < LATE_FETCH else None,
        ):
            rows.append(
                r
                | {
                    "snapshot_date": h.date(),
                    "model_version": model["model_version"],
                    "artefact_sha256": model["sha256"],
                    "logged_at": logged_at,
                }
            )
        run(
            rid,
            "shadow_casual_v2",
            h,
            s0,
            s0 + timedelta(seconds=30),
            {"hour": iso(h), "logged": 3, "model_version": REGISTERED_VERSION},
            n,
        )
        run(
            rid,
            "hourly",
            h,
            h + 7 * m,
            s0 + timedelta(seconds=31),
            {"failed_task": None, "missed_hour": None, "deferred": [], "commits": []},
            n,
        )
        h += HOUR
    # The fixture's late inputs matter: scored with them, these hours' p_model would move.
    late = []
    for h in (LATE_HOUR, LATE_HOUR + HOUR, WAIT_HOUR):
        full = st_scores(model, h, {"ideas": ideas, "record": record, "prices": prices})
        mine = {r["item_id"]: r["p_model"] for r in rows if r["snapshot_at"] == h}
        late.append(max(abs(mine[r["item_id"]] - r["p_model"]) for r in full))
    return {
        "runs": runs,
        "rows": rows,
        "ideas": ideas,
        "record": record,
        "buckets": buckets,
        "prices": prices,
        "late_effect": late,
    }


def st_write(w, root):
    """Write the world through a local Lake as the code does, then pull it as paper.pull does:
    each table read whole (partition columns included) into one parquet file, plus pull.json."""
    import pyarrow.parquet as pq
    from deltalake import DeltaTable

    from ge_intel.build import SNAPSHOT
    from ge_intel.lake import Lake
    from ge_intel.objects import LocalStore
    from ge_intel.paper import RECORD

    lake = Lake(root=str(root / "lake"), store=LocalStore(root / "lake"))
    ops.flush(lake, w["runs"])
    lake.write(
        shadow.TABLE,
        pa.Table.from_pylist(w["rows"], schema=shadow.SCHEMA),
        mode="append",
        partition_by=["snapshot_date"],
    )
    day, i64, s = pa.date32(), pa.int64(), pa.string()
    key = [("snapshot_at", ARROW_TS), ("snapshot_date", day), ("item_id", pa.int32())]
    key += [("policy_id", s), ("idea_rank", i64), ("members", pa.bool_()), ("data_grade", s)]
    key += [("buy_price", i64), ("sell_price", i64), ("feasible_quantity", i64)]
    ideas = pa.schema(
        [*key, ("is_idea", pa.bool_()), ("net_gp", i64), ("tax_exempt", pa.bool_()), ("name", s)]
    )
    record = pa.schema(
        [
            *key,
            ("scorer_version", s),
            ("published", pa.bool_()),
            ("not_flippable", pa.bool_()),
            ("horizon", ARROW_TS),
            ("promised_gp", i64),
            ("bought_qty", i64),
            ("realised_gp", i64),
            ("outcome", s),
            ("outage_buckets", pa.int32()),
        ]
    )
    lake.write(SNAPSHOT, pa.Table.from_pylist(w["ideas"], ideas), partition_by=["snapshot_date"])
    lake.write(RECORD, pa.Table.from_pylist(w["record"], record), partition_by=["snapshot_date"])
    lake.write(
        ingest.BUCKETS,
        pa.Table.from_pylist(w["buckets"], ingest.BUCKETS_SCHEMA),
        partition_by=["bucket_date"],
    )
    lake.write(
        ingest.PRICES,
        pa.Table.from_pylist(w["prices"], ingest.PRICES_SCHEMA),
        partition_by=["bucket_date"],
    )
    cache = root / "cache"
    cache.mkdir()
    tables = {}
    for name in TABLES:
        dt = DeltaTable(lake.uri(name))
        table = dt.to_pyarrow_table(filters=[("is_idea", "=", True)] if name == SNAPSHOT else None)
        f = cache / f"{name.replace('/', '__')}.parquet"
        pq.write_table(table, f)
        tables[name] = {
            "version": dt.version(),
            "files": len(dt.file_uris()),
            "rows": table.num_rows,
            "sha256": gate.sha256(f),
        }
    pull = {"pulled_at": iso(datetime(2026, 12, 24, 3, tzinfo=UTC)), "tables": tables}
    (cache / "pull.json").write_text(json.dumps(pull))
    (root / "main.txt").write_text("\n".join(MAIN) + "\n")
    return cache


def st_judge(w, days=2):
    """judge on the world, with the two reports it wrote kept as `_json` and `_md`."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        cache = st_write(w, root)
        res = judge(cache, root / "main.txt", shadow.MODEL, root / "out", days=days)
        res["_json"] = (root / "out" / "verdict.json").read_text()
        res["_md"] = (root / "out" / "verdict.md").read_text()
        return res


def keys_in(x):
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in keys_in(v)}
    if isinstance(x, list):
        return {k for v in x for k in keys_in(v)}
    return set()


BOND = 13190
C_DAY = datetime(2026, 12, 22, tzinfo=UTC)  # a Tuesday: the week of 21 December


def st_c_scored(hours_from):
    """A paper record in prediction_gate's shape: 12 flippable items an hour and the bond at
    idea_rank 1 (not flippable), from `hours_from` to C_DAY + 2 h. Item i has idea_rank i + 1;
    from C_DAY on the high items win big and the low ones lose."""
    rows, h, n = [], hours_from, 0
    while h <= C_DAY + 2 * HOUR:
        for item in [BOND, *range(1, 13)]:
            if h >= C_DAY:
                gp = 1000 * item - 6000
            else:
                gp = ((n + 3 * item) % 5 - 2) * 100
            rows.append(
                {
                    "snapshot_at": h,
                    "item_id": item,
                    "idea_rank": 1 if item == BOND else item + 1,
                    "members": item % 2 == 0,
                    "data_grade": "B",
                    "buy_price": 100,
                    "sell_price": 120,
                    "feasible_quantity": 50,
                    "promised_gp": 500,
                    "realised_gp": gp,
                    "bought_qty": 50,
                    "outcome": "loss" if gp < 0 else ("win" if gp > 0 else "flat"),
                    "horizon": h + timedelta(hours=24, minutes=15),
                    "published": True,
                    "not_flippable": item == BOND,
                }
            )
        h, n = h + HOUR, n + 1
    return rows


def st_c_pool(rows, logged, perfect=True, days=1):
    """c_pool on `rows`, an empty price table and `logged`, then c_measures over `days`."""
    con = duckdb.connect()
    con.sql("set TimeZone = 'UTC'")
    con.register("scored_rows", pa.Table.from_pylist(rows))
    con.sql("create table scored as select * from scored_rows")
    con.sql(
        "create table prices (bucket_start timestamptz, item_id integer, avg_high_price bigint, "
        "high_volume bigint, avg_low_price bigint, low_volume bigint)"
    )
    y = {(r["snapshot_at"], r["item_id"]): r["realised_gp"] > 0 for r in st_c_scored(C_DAY)}
    full = {k: ((y[k] if perfect else 1 - y[k]) * 0.98 + 0.01, 0.5, *v) for k, v in logged.items()}
    ev, info = c_pool(con, full, 10, C_DAY + 2 * HOUR)
    return (ev, info, *c_measures(ev, days))


def st_c_unit(check):
    """(c)'s rules on a small record: the bond rule, logged hours only on both sides, the
    candidate from candidate_rank, the bootstrap through prediction_gate.boot and the Brier
    clause both ways, and the refusals."""
    rows = st_c_scored(C_DAY - 10 * DAY)
    logged = {}  # hours C_DAY and C_DAY + 1 h are logged; C_DAY + 2 h is not
    for h in (C_DAY, C_DAY + HOUR):
        for item in range(1, 13):  # candidate_rank: items 12 down to 3, items 2 and 1 unranked
            rank = 13 - item if item >= 3 else None
            logged[(h, item)] = (rank, item + 1)
    ev, info, res, keys = st_c_pool(rows, logged)
    cand = sum(1000 * i - 6000 for i in range(3, 13))
    base = sum(1000 * i - 6000 for i in range(1, 10))  # nine: the bond held rank 1
    check(
        "(c): the bond at rank 1 leaves casual-v1 nine picks; the candidate has its ten",
        all(len(b) == 9 and len(c) == 10 for c, b in keys.values())
        and info["hours_with_bond_in_top_10"] == 2,
    )
    check(
        "(c): only the two logged hours count, on both sides",
        res["measures"]["hours"] == 2
        and res["measures"]["ideas"] == 24
        and res["measures"]["daily_gains"] == {str(C_DAY.date()): 2 * (cand - base)},
    )
    check(
        "(c)1: the interval is prediction_gate.boot's over the daily gains, and passes above 0",
        res["c1"]["ci90"] == gate.boot({C_DAY.date(): 2 * (cand - base)})["ci90"]
        and res["c1"]["lower_end"] > 0
        and res["c1"]["pass"],
    )
    check(
        "(c)2: a p_model at y passes, the baseline calibrated by a map of 7 days",
        res["c2"]["pass"]
        and res["c2"]["ideas"] == 24
        and info["calibration_maps"][str(gate.monday(C_DAY).date())]["days"] == 7,
    )
    _, _, res, _ = st_c_pool(rows, logged, perfect=False)
    check("(c)2: a p_model at 1 - y fails", not res["c2"]["pass"] and res["c1"]["pass"])
    lost = [r for r in rows if not (r["snapshot_at"] == C_DAY and r["item_id"] == 5)]
    check(
        "(c): a counted row with no record row cannot be judged",
        refuses(lambda: st_c_pool(lost, logged), "1 counted rows have no such record row"),
    )
    wrong = {**logged, (C_DAY, 5): (8, 7)}
    check(
        "(c): a counted row whose idea_rank is not the record's cannot be judged",
        refuses(lambda: st_c_pool(rows, wrong), "idea_rank is not the record's"),
    )
    gap = {**logged, (C_DAY, 3): (None, 4)}
    check(
        "(c): an hour whose candidate_rank is not 1 to 10 once each cannot be judged",
        refuses(lambda: st_c_pool(rows, gap), "candidate_rank is not 1 to 10"),
    )
    check(
        "(c)1: a shadow day with no counted hour cannot be judged",
        refuses(lambda: st_c_pool(rows, logged, days=2), "1 of 2 shadow days"),
    )
    short = st_c_scored(C_DAY - 5 * DAY)
    check(
        "(c)2: no baseline map (5 days of record) cannot be judged",
        refuses(lambda: st_c_pool(short, logged), "no calibrated baseline"),
    )


def st_runs_of(w, h, task):
    return [r for r in w["runs"] if r["interval_end"] == h and r["task"] == task]


def selftest():
    import copy

    fails = []

    def check(name, cond):
        say(f"SELFTEST {'ok  ' if cond else 'FAIL'} {name}")
        if not cond:
            fails.append(name)

    # The slot rule.
    t = datetime(2026, 12, 21, 10, tzinfo=UTC)
    m = timedelta(minutes=1)
    check("slot after :03 is :06", next_slot(t + 3 * m) == t + 6 * m)
    check("slot after :07 is :26", next_slot(t + 7 * m) == t + 26 * m)
    check("slot after :27 is next hour's :06", next_slot(t + 27 * m) == t + 66 * m)
    check("slot after exactly :06:00 is :26", next_slot(t + 6 * m) == t + 26 * m)
    check(
        "slot at or before :03 is the hour before's :26, at :06:00 is :06, at :30 is :26",
        prev_slot(t + 3 * m) == t - 34 * m
        and prev_slot(t + 6 * m) == t + 6 * m
        and prev_slot(t + 30 * m) == t + 26 * m,
    )

    # The counted view's clauses, one fault an hour on the first shadow day.
    w = st_world()
    d1 = datetime(2026, 12, 21, tzinfo=UTC)
    x = {k: d1 + k * HOUR for k in range(1, 14)}
    for r in w["rows"]:
        if r["snapshot_at"] == x[1]:
            r["artefact_sha256"] = "0" * 64  # another artefact
        if r["snapshot_at"] == x[2]:
            r["logged_at"] = x[2] + HOUR  # exactly an hour late: not within the hour
        if r["snapshot_at"] == x[12]:
            r["logged_at"] = x[12] + HOUR - timedelta(microseconds=1)  # just inside
    # x[2] and x[12]: shadows that started late in their run, so the run held the next slot.
    for k, start in ((2, HOUR - timedelta(seconds=1)), (12, HOUR - m)):
        st_runs_of(w, x[k], "shadow_casual_v2")[0]["started_at"] = x[k] + start
        st_runs_of(w, x[k], "shadow_casual_v2")[0]["finished_at"] = x[k] + HOUR + m
        st_runs_of(w, x[k], "hourly")[0]["finished_at"] = x[k] + HOUR + 2 * m
    sr = {k: st_runs_of(w, x[k], "shadow_casual_v2")[0] for k in range(3, 10)}
    sr[3]["status"], sr[3]["detail"] = "failed", {"error": "RuntimeError: x", "logged": 3}
    sr[4]["detail"] = {"hour": iso(x[4]), "logged": 0, "reason": "already logged"}
    sr[5]["orchestrator"] = "local"
    sr[6]["code_version"] = MAIN[0][:7]  # a short SHA
    sr[7]["code_version"] = BRANCH  # a branch dispatch
    sr[8]["task"] = "shadow_casual_v1"  # no shadow_casual_v2 row for the hour
    sr[9]["detail"] = {"unavailable": "TimeoutError('no answer within 180 s; stopped')"}
    w["rows"] = [r for r in w["rows"] if r["snapshot_at"] != x[9]]  # unavailable: no rows
    # x[11]: an outage hour, published with no ideas, so the shadow has nothing to log.
    st_runs_of(w, x[11], "shadow_casual_v2")[0]["detail"] = {
        "unavailable": f"RuntimeError('no idea rows for {iso(x[11])}')"
    }
    for k in ("rows", "ideas", "record"):
        w[k] = [r for r in w[k] if r["snapshot_at"] != x[11]]
    # (b) fails in this world from x[11] + 25 h on: its rows were scored with x[11]'s record.
    res = st_judge(copy.deepcopy(w))
    cl = {c["clause"]: c for c in res["exclusion"]["shadow_days"]["clauses"]}
    alone = {k: v["admitted_if_dropped_hours"] for k, v in cl.items()}
    check("artefact_sha256 excludes the other artefact's hour alone", alone["artefact_sha256"] == 1)
    check("a logged_at exactly an hour late is excluded", alone["logged_at within the hour"] == 1)
    check(
        "the exists excludes failed, logged 0, local, short SHA, branch and no-row hours",
        alone["exists (any run row)"] == 6,
    )
    check(
        "task clause alone excludes the hour with no shadow_casual_v2 row",
        alone["exists: r.task = 'shadow_casual_v2'"] == 1,
    )
    check("status clause alone excludes the failed run", alone["exists: r.status = 'success'"] == 1)
    check(
        "interval_end alone lets every one-off fault in",
        alone["exists: r.interval_end = s.snapshot_at"] == 6,
    )
    check(
        "logged alone excludes logged 0 and the failed run's logged 3 is not enough",
        alone[f"exists: {RUN_CLAUSES[3]}"] == 1,
    )
    check(
        "orchestrator alone excludes the local run",
        alone["exists: r.orchestrator = 'github-actions'"] == 1,
    )
    check(
        "code_version alone excludes the short SHA and the branch",
        alone[f"exists: {RUN_CLAUSES[5]}"] == 2,
    )
    fh = {k: v["fails_hours"] for k, v in cl.items()}
    check(
        "fails: x8 (no shadow row) fails every run clause but interval_end, with failed x3, "
        "logged 0 x4, local x5, short SHA and branch x6 x7",
        [fh[f"exists: {c}"] for c in RUN_CLAUSES] == [1, 2, 0, 2, 2, 3],
    )
    ex = res["exclusion"]["shadow_days"]
    check(
        "the three clauses recomposed exclude the view's excluded rows, and some",
        ex["excluded_rows_by_the_three_clauses"] == ex["excluded_rows"] > 0,
    )
    check(
        "the short SHA is diagnosed",
        any(s["code"] == MAIN[0][:7] for s in res["traps"]["short_code_versions"]),
    )
    check(
        "a logged_at a microsecond inside the hour counts",
        iso(x[12]) not in res["a1"]["published_hours_not_logged"],
    )
    check("first shadow day is 21 December", res["first_shadow_day"] == "2026-12-21T00:00:00Z")
    check(
        "(a)1 counts 48 published hours, 10 not logged, one of them with no ideas",
        res["a1"]["published_hours"] == 48
        and len(res["a1"]["published_hours_not_logged"]) == 10
        and res["a1"]["published_hours_with_no_ideas"] == [iso(x[11])]
        and res["a1"]["share_without_no_idea_hours_not_deciding"] == round(38 / 47, 4),
    )
    check(
        "(a)1 fails at 38 of 48", res["a1"]["share"] == round(38 / 48, 4) and not res["a1"]["pass"]
    )
    check(
        "the x[2] run held the next slot", any(h["hour"] == iso(x[2]) for h in res["a2"]["holds"])
    )

    # The pass path: the unmodified world passes (a), and 95% is the line.
    res = st_judge(copy.deepcopy(st_world()))
    check(
        "the unmodified world logs every hour and passes (a)",
        res["a1"]["share"] == 1.0 and res["a2"]["pass"] and res["a_pass"],
    )
    b = res["b"]
    lo = b["pairs"]["logged_vs_offline"]
    check(
        "(b): the unmodified world matches offline on every counted row",
        b["pass"]
        and res["b_pass"]
        and lo["mismatches"] == 0
        and lo["max_abs_diff"] <= TOL
        and b["rows_compared"] == b["counted_rows_in_shadow_days"] == 144,
    )
    out = res["b_outside_shadow_days_not_deciding"]
    check(
        "(b), not deciding: the counted rows outside the shadow days are compared, and match",
        sum(v["counted_rows"] for v in out.values()) > 0
        and all(
            v["rows_compared"] == v["counted_rows"] and v["mismatches"] == 0
            for v in out.values()
            if v["counted_rows"]
        ),
    )
    c = res["c"]
    check(
        "(c): the unmodified world is judged on its 48 counted hours and 144 ideas",
        c["judgeable"]
        and c["hours"] == 48
        and c["ideas"] == 144
        and c["c2"]["ideas"] == 144
        and c["plain_sql_daily_gains_agree"],
    )
    check(
        "(c)1: three ideas an hour make the two top 10s one, so the gain is 0 and fails",
        c["c1"]["mean_daily_gain"] == 0 and c["c1"]["ci90"] == [0, 0] and not c["c1"]["pass"],
    )
    check(
        "the verdict fails on (c), and on nothing in (a) or (b)",
        res["verdict"].startswith("fail on (c)1")
        and "(a)" not in res["verdict"]
        and "(b)" not in res["verdict"]
        and not res["pass"],
    )
    check(
        "matched first and the cross-check are reported, and decide nothing",
        "matched_first" in c and isinstance(c["cross_check"], dict),
    )
    written = json.loads(res["_json"])
    check(
        "verdict.json and verdict.md hold aggregates only, with the inputs' SHA-256 and commit",
        not keys_in(written) & {"item_id", "worst"}
        and not ITEM.search(res["_json"] + res["_md"])
        and written["verdict"] == res["verdict"]
        and len(written["provenance"]["inputs_sha256"]) == len(TABLES) + 4
        and "(c)1" in res["_md"]
        and "\u2013" not in res["_md"]
        and "\u2014" not in res["_md"],
    )
    check(
        "(b): the online diagnostic agrees with both",
        all(b["pairs"][k]["mismatches"] == 0 for k in ("online_vs_logged", "online_vs_offline")),
    )
    check(
        "(b): the late bucket is counted (2 items in 2 hours) and the rebuilt hour is flagged",
        b["price_rows_fetched_after_logged_at"] == 4
        and len(b["hours_with_price_rows_fetched_after_logged_at"]) == 2
        and {r["mart_hour"] for r in b["mart_hours_built_again_after_logged_at"]} == {iso(REBUILT)},
    )
    check(
        "(b): the late bucket and the waiting record hour each move p_model by more than 1e-6",
        min(st_world()["late_effect"]) > TOL,
    )
    t = copy.deepcopy(st_world())
    nudged = next(r for r in t["rows"] if r["snapshot_at"] == d1 + 3 * HOUR)
    nudged["p_model"] += 2 * TOL
    res = st_judge(t)
    lo = res["b"]["pairs"]["logged_vs_offline"]
    check(
        "(b): a p_model nudged by 2e-6 is the one mismatch and fails (b)",
        lo["mismatches"] == 1
        and not res["b_pass"]
        and lo["worst"][0]["hour"] == iso(nudged["snapshot_at"])
        and lo["worst"][0]["item_id"] == nudged["item_id"],
    )
    for dropped, passes in ((2, True), (3, False)):
        t = copy.deepcopy(st_world())
        gone = {d1 + (5 + k) * HOUR for k in range(dropped)}
        for r in t["rows"]:
            if r["snapshot_at"] in gone:
                r["artefact_sha256"] = "0" * 64
        if passes:  # and a local run's shadow row with no hourly row is reported, not refused
            extra = dict(st_runs_of(t, d1 + 9 * HOUR, "shadow_casual_v2")[0])
            t["runs"].append({**extra, "run_id": "local-x", "orchestrator": "local"})
        res = st_judge(t)
        check(
            f"{48 - dropped} of 48 logged hours {'passes' if passes else 'fails'} (a)1",
            res["a1"]["logged_published_hours"] == 48 - dropped and res["a1"]["pass"] is passes,
        )
        if passes:
            check("(c) counts the 46 logged hours only", res["c"]["hours"] == 46)
            check(
                "a local shadow row with no hourly row is reported, not refused",
                res["a2"]["other_orchestrator_shadow_rows_without_one_hourly_row"]
                == [f"local-x (local) {iso(d1 + 9 * HOUR)}"],
            )
    # Counted rows that are not one run's batch refuse: a row count that is not the run's
    # `logged`, a logged_at outside every qualifying run row, an hour logged twice.
    t = copy.deepcopy(st_world())
    st_runs_of(t, d1 + 10 * HOUR, "shadow_casual_v2")[0]["detail"] = {
        "hour": iso(d1 + 10 * HOUR),
        "logged": 5,
        "model_version": REGISTERED_VERSION,
    }
    check(
        "a counted hour whose rows differ from its run's logged refuses",
        refuses(lambda: st_judge(t), "rows the run did not log"),
    )
    t = copy.deepcopy(st_world())
    early = st_runs_of(t, d1 + 13 * HOUR, "shadow_casual_v2")[0]["started_at"]
    early -= timedelta(seconds=1)
    for r in t["rows"]:
        if r["snapshot_at"] == d1 + 13 * HOUR:
            r["logged_at"] = early
    check(
        "a counted hour logged outside its run's start and end refuses",
        refuses(lambda: st_judge(t), "inside no qualifying run row"),
    )
    t = copy.deepcopy(st_world())
    again = [r for r in t["rows"] if r["snapshot_at"] == d1 + 4 * HOUR]
    t["rows"] += [{**r, "logged_at": r["logged_at"] + timedelta(seconds=1)} for r in again]
    check(
        "an hour logged twice, with two logged_at, refuses",
        refuses(lambda: st_judge(t), "counted more than once"),
    )
    # A rerun of a logged hour ("already logged", logged 0) is no qualifying row: it judges.
    t = copy.deepcopy(st_world())
    later = timedelta(minutes=20)
    for task in ("hourly", "shadow_casual_v2"):
        run = st_runs_of(t, d1 + 6 * HOUR, task)[0]
        t["runs"].append(
            {
                **run,
                "run_id": run["run_id"] + "-rerun",
                "started_at": run["started_at"] + later,
                "finished_at": run["finished_at"] + later,
            }
        )
    t["runs"][-1]["detail"] = {"hour": iso(d1 + 6 * HOUR), "logged": 0, "reason": "already logged"}
    res = st_judge(t)
    check(
        "a rerun of a logged hour (already logged) judges as before",
        res["a1"]["share"] == 1.0 and res["b_pass"] and res["verdict"].startswith("fail on (c)1"),
    )
    # A counted hour after the shadow days that is not its run's batch is warned about only.
    t = copy.deepcopy(st_world())
    after = d1 + 2 * DAY + 3 * HOUR
    st_runs_of(t, after, "shadow_casual_v2")[0]["detail"] = {
        "hour": iso(after),
        "logged": 5,
        "model_version": REGISTERED_VERSION,
    }
    res = st_judge(t)
    check(
        "a link fault after the shadow days is warned about, not refused",
        iso(after) in res["traps"]["link_faults"] and res["verdict"].startswith("fail on (c)1"),
    )
    # A NaN logged p_model is a mismatch, not an agreement.
    t = copy.deepcopy(st_world())
    next(r for r in t["rows"] if r["snapshot_at"] == d1 + 3 * HOUR)["p_model"] = float("nan")
    res = st_judge(t)
    lo = res["b"]["pairs"]["logged_vs_offline"]
    check(
        "(b): a NaN logged p_model is missing and fails (b); (c) is not judged",
        lo["missing"] == 1
        and lo["mismatches"] == 1
        and not res["b_pass"]
        and res["verdict"] == "fail on (b); (c) not judged",
    )
    # An input that never became available (a price row with no manifest record) refuses (b):
    # the week refuses when (a) passes, and fails on (a)1 with (b) not judged when it fails.
    hole = d1 + 3 * HOUR - FIVE
    t = copy.deepcopy(st_world())
    t["buckets"] = [b for b in t["buckets"] if b["bucket_start"] != hole]
    check(
        "a price row with no manifest record refuses (b) when (a) passes",
        refuses(lambda: st_judge(copy.deepcopy(t)), "never became available"),
    )
    for r in t["rows"]:
        if r["snapshot_at"] in {d1 + (5 + k) * HOUR for k in range(3)}:
            r["artefact_sha256"] = "0" * 64
    res = st_judge(t)
    check(
        "with (a)1 failing, (b)'s refusal leaves the fail on (a)1 and (b) not judged",
        res["verdict"].startswith("fail on (a)1")
        and res["verdict"].endswith("; (b) not judged")
        and res["clauses"]["(b)"] is None
        and "(b) | not judgeable" in res["_md"],
    )
    check("an empty table refuses", refuses(lambda: st_empty(st_world()), "an empty table"))
    # A github-actions shadow row with no hourly row refuses: (a)2 could not see its run.
    g = copy.deepcopy(st_world())
    g["runs"] = [
        r for r in g["runs"] if not (r["task"] == "hourly" and r["interval_end"] == d1 + 9 * HOUR)
    ]
    check(
        "a GHA shadow row with no hourly row refuses",
        refuses(lambda: st_judge(g), "no single hourly row"),
    )
    # (c) cannot be judged when a counted row has no record row, so the verdict refuses.
    r = copy.deepcopy(st_world())
    gone = (d1 + 47 * HOUR, 2)
    r["record"] = [x for x in r["record"] if (x["snapshot_at"], x["item_id"]) != gone]
    check(
        "a counted row with no record row refuses: (c) cannot be judged",
        refuses(lambda: st_judge(r), "(c) cannot be judged"),
    )
    t = copy.deepcopy(st_world())
    gone3 = {d1 + (5 + k) * HOUR for k in range(3)}
    for x in t["rows"]:
        if x["snapshot_at"] in gone3:
            x["artefact_sha256"] = "0" * 64
    t["record"] = [x for x in t["record"] if (x["snapshot_at"], x["item_id"]) != gone]
    res = st_judge(t)
    check(
        "(c) not judgeable with (a)1 failing: the verdict fails on (a)1, both reports written",
        res["verdict"] == "fail on (a)1; (c) not judged"
        and res["c"]["judgeable"] is False
        and "(c) | not judgeable" in res["_md"]
        and json.loads(res["_json"])["clauses"]["(c)1"] is None,
    )
    every = dict.fromkeys(("(a)1", "(a)2", "(b)", "(c)1", "(c)2"), True)
    check(
        "the verdict: pass only if all five hold; a fail names the failed clauses",
        verdict_of(every) == (True, "pass")
        and verdict_of({**every, "(b)": False}) == (False, "fail on (b)")
        and verdict_of({**every, "(c)1": False, "(c)2": False}) == (False, "fail on (c)1, (c)2")
        and verdict_of({**every, "(a)1": False, "(b)": None, "(c)1": None, "(c)2": None})
        == (False, "fail on (a)1; (b) not judged; (c) not judged")
        and CONSEQUENCE[True].startswith("pass")
        and CONSEQUENCE[False].startswith("fail"),
    )
    st_c_unit(check)
    # --days 0 refuses; a crash exits 2 and leaves no old verdict behind.
    check("--days 0 refuses", refuses(lambda: st_judge(st_world(), days=0), "at least one day"))
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "out"
        out.mkdir()
        for name in OUTPUTS:
            (out / name).write_text("{}")
        argv = sys.argv
        sys.argv = [argv[0], "judge", "--cache", d, "--main-commits", d, "--model"]
        sys.argv += [str(shadow.MODEL), "--out", str(out)]
        try:
            rc = main()
        finally:
            sys.argv = argv
        check(
            "a crash exits 2 and leaves no old verdict",
            rc == 2 and not any((out / name).exists() for name in OUTPUTS),
        )
    # A zero count refuses.
    z = copy.deepcopy(st_world())
    for r in z["rows"]:
        r["artefact_sha256"] = "0" * 64
    check("no counted row refuses", refuses(lambda: st_judge(z), "no row counts"))
    # A naive timestamp refuses.
    check("a naive logged_at refuses", refuses(lambda: st_naive(st_world()), "time zone"))
    # An unscored shadow-day hour refuses.
    u = copy.deepcopy(st_world())
    gone = d1 + 30 * HOUR + timedelta(hours=25)
    u["runs"] = [
        r for r in u["runs"] if not (r["task"] == "score_paper" and r["interval_end"] == gone)
    ]
    check("an unscored shadow-day hour refuses", refuses(lambda: st_judge(u), "not yet scored"))
    # A short SHA in the main-commits file refuses.
    check("a short SHA in FILE refuses", refuses(lambda: st_short_file(st_world()), "40-hex"))

    # (a)2 on constructed runs.
    h = datetime(2026, 12, 21, 10, tzinfo=UTC)

    def a2_runs(items):
        out = []
        for rid, hour, start, sh_start, end, pub in items:

            def row(task, s, e, hour=hour, rid=rid):
                return {
                    "run_id": rid,
                    "task": task,
                    "interval_end": hour,
                    "started_at": s,
                    "finished_at": e,
                    "status": "success",
                    "d": {"logged": 1},
                    "orchestrator": "github-actions",
                }

            out.append(row("hourly", start, end))
            if sh_start:
                out.append(row("shadow_casual_v2", sh_start, end - timedelta(seconds=1)))
            if pub:
                out.append(row("publish", start + m, pub))
        return out

    base = [("r1", h, h + 7 * m, h + 12 * m, h + 13 * m, h + 9 * m)]
    r = check_a2(a2_runs(base), [h], [])
    check(
        "a run ending before the next slot holds nothing", r["runs_with_a_hold"] == 0 and r["pass"]
    )
    long_run = [("r1", h, h + 7 * m, h + 21 * m, h + 31 * m, h + 9 * m)]
    r = check_a2(a2_runs(long_run), [h], [])
    check("a hold of 5 min (from :26) fails", r["holds_over_4_min"] == 1 and not r["pass"])
    r = check_a2(a2_runs([("r1", h, h + 7 * m, h + 21 * m, h + 29 * m, h + 9 * m)]), [h], [])
    check("a hold of 3 min passes", r["longest_hold_s"] == 180 and r["pass"])
    late = h + HOUR
    held = [
        ("r0", h, h + 7 * m, h + 25 * m, h + 28 * m, h + 9 * m),
        ("r1", late, late + 47 * m - 10 * m + 2 * m, None, late + 47 * m, None),
        ("r2", late, late + 47 * m, late + 48 * m, late + 50 * m, late + 49 * m),
    ]
    r = check_a2(a2_runs(held), [h, late], [])
    check("an AT4 miss with no holding run near it passes", len(r["late_hours"]) == 1 and r["pass"])
    # r0 (hour h, itself late) starts at late+20, its shadow at late+38: a 2 min hold.
    held[0] = ("r0", h, late + 20 * m, late + 38 * m, late + 40 * m, late + 21 * m)
    r = check_a2(a2_runs(held), [h, late], [])
    check(
        "an AT4 miss after a run that held and ended 7 min before the publishing run fails",
        r["holds_over_4_min"] == 0 and len(r["late_hours_next_to_a_hold"]) == 1 and not r["pass"],
    )
    held[0] = ("r0", h, late + 20 * m, late + 34 * m, late + 36 * m, late + 21 * m)
    r = check_a2(a2_runs(held), [h, late], [])
    check(
        "a holding run that ended 11 min before passes",
        r["longest_hold_s"] == 120 and not r["late_hours_next_to_a_hold"] and r["pass"],
    )
    never = [("r0", h, late + 20 * m, late + 38 * m, late + 40 * m, late + 21 * m)]
    r = check_a2(a2_runs(never), [late], [])
    check(
        "a never-published hour with a hold ending 5 min before its deadline fails",
        r["late_hours"][0]["kind"] == "never published" and not r["pass"],
    )
    r = check_a2(a2_runs([]), [late], [])
    check("a never-published hour with no hold near it passes (a1 counts it)", r["pass"])
    r = check_a2(a2_runs(base), [h], [])
    check(
        "AT4 share and delays are reported",
        r["reported"]["shadow_days"]["share_on_time"] == 1.0
        and r["reported"]["shadow_days"]["median_publish_delay_s"] == 540.0
        and r["reported"]["shadow_days"]["median_run_start_to_publish_s"] == 120.0,
    )
    say(f"SELFTEST {'passed' if not fails else 'FAILED: ' + ', '.join(fails)}")
    return 0 if not fails else 1


def refuses(fn, text):
    try:
        fn()
    except Refused as exc:
        return text in str(exc)
    return False


def st_naive(w):
    import pyarrow.parquet as pq

    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        cache = st_write(w, root)
        f = cache / "gold__shadow_scores.parquet"
        t = pq.read_table(f)
        i = t.schema.get_field_index("logged_at")
        t = t.set_column(i, "logged_at", t["logged_at"].cast("timestamp[us]"))
        pq.write_table(t, f)
        pull = json.loads((cache / "pull.json").read_text())
        pull["tables"][shadow.TABLE]["sha256"] = gate.sha256(f)
        (cache / "pull.json").write_text(json.dumps(pull))
        return judge(cache, root / "main.txt", shadow.MODEL, root / "out", days=2)


def st_empty(w):
    """judge on the world with its pulled manifest emptied (pull.json agreeing)."""
    import pyarrow.parquet as pq

    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        cache = st_write(w, root)
        f = cache / "silver__wiki_5m_buckets.parquet"
        pq.write_table(pq.read_table(f).slice(0, 0), f)
        pull = json.loads((cache / "pull.json").read_text())
        pull["tables"][ingest.BUCKETS] |= {"sha256": gate.sha256(f), "rows": 0}
        (cache / "pull.json").write_text(json.dumps(pull))
        return judge(cache, root / "main.txt", shadow.MODEL, root / "out", days=2)


def st_short_file(w):
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        cache = st_write(w, root)
        (root / "main.txt").write_text(MAIN[0][:7] + "\n")
        return judge(cache, root / "main.txt", shadow.MODEL, root / "out", days=2)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    j = sub.add_parser("judge")
    j.add_argument("--cache", required=True, type=Path)
    j.add_argument("--main-commits", required=True, type=Path)
    j.add_argument("--model", required=True, type=Path)
    j.add_argument("--out", required=True, type=Path)
    j.add_argument("--days", type=int, default=DAYS)
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.cmd == "selftest":
        return selftest()
    try:
        result = judge(args.cache, args.main_commits, args.model, args.out, args.days)
    except Refused as exc:
        say(f"REFUSED: {exc}", "No verdict: fix the input or wait, then run again.")
        return 2
    except Exception:
        traceback.print_exc()
        say("CRASHED: no verdict (exit 2, not a failed check).")
        return 2
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
