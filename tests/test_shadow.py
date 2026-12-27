"""What stays of casual-v2's shadow week (docs/registrations/casual-v2-shadow.md): the frozen
artefact's SHA-256 and the registered shadow-days query, after the task was removed."""

import hashlib
import json
import re
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import duckdb
import pyarrow as pa


def test_the_artefact_loads_from_the_installed_package():
    raw = resources.files("ge_intel").joinpath("models/casual-v2.json").read_bytes()
    model = {**json.loads(raw), "sha256": hashlib.sha256(raw).hexdigest()}
    assert model["model_version"] == "casual-v2/2026-12-19"
    registration = Path(__file__).parents[1] / "docs" / "registrations" / "casual-v2-shadow.md"
    registered = re.search(r"\*\*SHA-256:\*\* `([0-9a-f]{64})`", registration.read_text())[1]
    assert model["sha256"] == registered
    assert len(model["features"]) == 17
    assert model["coefficients"]["names"] == ["intercept", *model["features"]]
    assert len(model["coefficients"]["values"]) == 18
    assert model["baseline"]["alpha"] == 10 and model["lambda"] == 1.0


def test_the_registered_shadow_days_query_counts_only_main_rows_logged_in_their_hour():
    """The registration's query, run as written in a session on Sydney time: the first shadow
    day is a UTC day, and rows from a branch, a late backfill or another artefact never count."""

    def t(day, hour, minute=0):
        return datetime(2026, 12, day, hour, minute, tzinfo=UTC)

    registration = Path(__file__).parents[1] / "docs" / "registrations" / "casual-v2-shadow.md"
    sql = re.search(
        r"```sql\n(create or replace temp view counted.*?)```", registration.read_text(), re.S
    )[1]
    raw = resources.files("ge_intel").joinpath("models/casual-v2.json").read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    rows = [  # snapshot_at, logged_at, artefact, the logging run's code and orchestrator
        (t(21, 5), t(21, 5, 10), sha, "branch", "github-actions"),  # a dispatch from the branch
        (t(20, 10), t(21, 20), sha, "main", "github-actions"),  # an older hour, backfilled
        (t(21, 22), t(21, 22, 10), sha, "main", "local"),  # `ge-intel run` by hand
        (t(21, 6), t(21, 6, 10), "another", "main", "github-actions"),  # another artefact
        (t(22, 3), t(22, 3, 10), sha, "main", "github-actions"),  # the first counted row
        (t(22, 4), t(22, 4, 30), sha, "main", "github-actions"),
    ]
    scores = pa.Table.from_pylist(
        [{"snapshot_at": s, "logged_at": lg, "artefact_sha256": a} for s, lg, a, _, _ in rows]
    )
    runs = pa.Table.from_pylist(
        [
            {
                "task": "shadow_casual_v2",
                "status": "success",
                "interval_end": s,
                "detail": json.dumps({"logged": 100}),
                "orchestrator": o,
                "code_version": c,
            }
            for s, _, _, c, o in rows
        ]
    )
    con = duckdb.connect()
    con.sql("set TimeZone = 'Australia/Sydney'")
    con.register("shadow_scores", scores)
    con.register("task_runs", runs)
    con.register("main_commits", pa.table({"sha": ["main"]}))
    *views, query = [q for q in sql.split(";") if q.strip()]
    for q in views:
        con.execute(q)
    assert con.sql("select count(*) from counted").fetchone()[0] == 2
    first = con.sql(query).fetchone()[0]
    assert first == datetime(2026, 12, 23, tzinfo=UTC)
    # The day in the session's time zone, as first registered, would have been 13:00 UTC.
    naive = con.sql("select date_trunc('day', min(logged_at)) + interval 1 day from counted")
    assert naive.fetchone()[0] == datetime(2026, 12, 22, 13, tzinfo=UTC)
