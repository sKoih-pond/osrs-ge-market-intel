"""`publish`: the v1 data contract, validated, shipped as Worker static assets (ADR-0012, 0015).

Builds `site/dist/` from `site/src/` plus the data files (`ge/data/v1/snapshot.json`,
`status.json`, the paper record and the anomaly feed `anomalies.json`), validates each against
`contracts/v1/*.schema.json`, and, when `GE_DEPLOY=1`, deploys the assets-only Worker with
Wrangler as a new version (ADR-0021). Only a deployed publish is recorded as `success`, because
the freshness objective (AT4) is about what visitors can see; a build without a deploy is
recorded as `built`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from ge_intel import anomaly_feed, ops, paper, tax
from ge_intel.build import SNAPSHOT
from ge_intel.ingest import BUCKETS, Context
from ge_intel.policies import CASUAL_V1, DATA_GRADE_V2
from ge_intel.reference import SEEDS
from ge_intel.timegrid import iso

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site"
CONTRACTS = ROOT / "contracts" / "v1"
# 1.1.0 (5 December 2026): the Execution grade; 1.2.0 (19 December): the chance of profit. Both
# optional, and status.json carries the same version.
CONTRACT_VERSION = "1.2.0"
PAPER_CONTRACT_VERSION = "1.1.0"  # paper.json and paper/<day>.json; 1.1.0 (19 December): accuracy
MAX_IDEAS = 100
STALE_AFTER_MINUTES = 120  # AT3: every page warns once data is more than 2 hours old
ATTRIBUTION = (
    "Prices: OSRS Wiki real-time prices API (RuneLite data before 30 September 2026, Jagex "
    "data after). OSRS Wiki content is licensed CC BY-NC-SA 3.0. Old School RuneScape is a "
    "trademark of Jagex Ltd; this non-commercial project is not affiliated with Jagex."
)
LICENCE = {"name": "CC BY-NC-SA 3.0", "url": "https://creativecommons.org/licenses/by-nc-sa/3.0/"}
PREDICTION_DEFINITION = (
    "The chance that following the idea makes money (realised GP above 0 under the paper record's "
    "scorer; an idea that buys nothing counts as no profit): the item's own record pulled towards "
    "similar ideas of the hour, mapped to how often such estimates came true. A simulation-based "
    "estimate; it does not change the ranking. docs/methodology/prediction.md"
)


class ContractViolation(ValueError):
    pass


class PublishRefused(RuntimeError):
    """A deploy of an hour older than the newest hour live would put the site back."""


def validate(name: str, document: dict) -> None:
    schema = json.loads((CONTRACTS / f"{name}.schema.json").read_text())
    errors = sorted(
        Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(document),
        key=lambda e: list(e.path),
    )
    if errors:
        detail = "; ".join(
            f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}" for e in errors[:5]
        )
        raise ContractViolation(f"{name}.json breaks the v1 contract: {detail}")


def _utc(value: datetime | None) -> str | None:
    return None if value is None else iso(value)


def execution_record(grade: dict | None) -> dict | None:
    if grade is None:
        return None
    share = grade["capture"]
    return {
        "ideas_scored": grade["ideas_scored"],
        "ideas_filled": grade["ideas_filled"],
        "wins": grade["wins"],
        "losses": grade["losses"],
        "realised_gp": grade["realised_gp"],
        "promised_gp": grade["promised_gp"],
        "share_kept_percent": None if share is None else round(100 * share, 1),
    }


def prediction_object(pred: dict | None, params: dict) -> dict:
    """One idea's chance of profit; unrated (under 30 filled ideas) is too little history."""
    if pred is None or pred["grade"] == "unrated" or pred["p"] is None:
        return {"available": False, "reason": "insufficient_history"}
    return {
        "available": True,
        "p_profit": pred["p"],
        "band": pred["band"],
        "band_hit_rate": pred["band_hit_rate"],
        "band_n": pred["band_n"],
        "band_p10_kept": pred["band_p10_kept"],
        "params_version": params["params_version"],
    }


def snapshot_document(
    rows: list[dict],
    end: datetime,
    generated_at: datetime,
    execution: dict[int, dict] | None = None,
    predictions: dict[int, dict] | None = None,
    params: dict | None = None,
) -> dict:
    """`execution`: each item's Execution grade at `end` (`paper.grades_for`); None when the record
    could not be read or does not exist yet, so the page says the grade is unavailable rather
    than "not rated". `predictions` (`paper.predictions_from`, with its `params`): each idea's
    chance of profit; None leaves it out and says it is unavailable."""
    predicted = predictions is not None and params is not None
    ideas = sorted((r for r in rows if r["is_idea"]), key=lambda r: r["idea_rank"])
    grades = [r["data_grade"] for r in rows]
    exempt_count = sum(1 for _ in (SEEDS / "tax_exemptions.csv").open()) - 1
    era_rate = tax.tax_rate_bp(end)
    return {
        "contract": "ge-intel/v1/snapshot",
        "contract_version": CONTRACT_VERSION,
        "generated_at": iso(generated_at),
        "data_as_of": iso(end),
        "policy": CASUAL_V1.as_vars(),
        "tax": {
            "rate_percent": era_rate / 100,
            "cap_gp_per_item": tax.TAX_CAP_PER_ITEM,
            "exempt_item_count": exempt_count,
            "rule": "Seller pays floor(price x rate) per item, capped per item; exempt pay 0.",
        },
        "data_grade": {
            "version": DATA_GRADE_V2.version,
            "thresholds": {k: v for k, v in DATA_GRADE_V2.as_vars().items() if k != "version"},
        },
        "execution_grade": {
            "version": paper.GRADE_VERSION,
            "scorer_version": paper.SCORER_VERSION,
            "available": execution is not None,
            "graded_at": iso(end),
            "window_days": paper.GRADE_DAYS,
            "min_filled_ideas": paper.GRADE_MIN_FILLED,
            "a_min_share_kept_percent": round(100 * paper.GRADE_A_CAPTURE),
        },
        "prediction": {
            "version": paper.PREDICTION_VERSION,
            "available": predicted,
            "predicted_at": iso(end),
            "definition": PREDICTION_DEFINITION,
            **(
                {
                    "params_version": params["params_version"],
                    "fitted_through": params["fitted_through"],
                    "calibration_days": params["calibration_days"],
                }
                if predicted
                else {}
            ),
        },
        "regime_id": rows[0]["regime_id"] if rows else "unknown",
        "counts": {
            "items_priced": sum(
                1 for r in rows if r["buy_price"] is not None and r["sell_price"] is not None
            ),
            "ideas": len(ideas),
            "ideas_published": min(len(ideas), MAX_IDEAS),
            "grade_a": grades.count("A"),
            "grade_b": grades.count("B"),
            "grade_c": grades.count("C"),
            "withheld_grade_c_with_margin": sum(
                1 for r in rows if r["data_grade"] == "C" and (r["net_gp"] or 0) > 0
            ),
        },
        "ideas": [
            {
                "rank": r["idea_rank"],
                "item_id": r["item_id"],
                "name": r["name"] or f"Item {r['item_id']}",
                "members": r["members"],
                "buy_price": r["buy_price"],
                "sell_price": r["sell_price"],
                "tax_per_item": r["tax_per_item"],
                "tax_exempt": r["tax_exempt"],
                "net_margin": r["net_margin"],
                "feasible_quantity": r["feasible_quantity"],
                "quantity_limited_by": r["quantity_limited_by"],
                "buy_limit": r["buy_limit"],
                "net_gp": r["net_gp"],
                "data_grade": r["data_grade"],
                "data_grade_reason": r["data_grade_reason"],
                "two_sided_hours_24h": r["two_sided_hours_24h"],
                "instant_buy_volume_1h": r["instant_buy_volume_1h"],
                "instant_sell_volume_1h": r["instant_sell_volume_1h"],
                "instant_sell_volume_entry": r["instant_sell_volume_entry"],
                "minutes_since_trade": r["minutes_since_trade"],
                "last_instant_buy_at": _utc(r["last_instant_buy_at"]),
                "last_instant_sell_at": _utc(r["last_instant_sell_at"]),
                "price_window_start": iso(r["price_window_start"]),
                "price_window_end": iso(r["price_window_end"]),
                "execution_grade": ((execution or {}).get(r["item_id"]) or {}).get(
                    "execution_grade"
                ),
                "execution_record": execution_record((execution or {}).get(r["item_id"])),
                **(
                    {"prediction": prediction_object(predictions.get(r["item_id"]), params)}
                    if predicted
                    else {}
                ),
            }
            for r in ideas[:MAX_IDEAS]
        ],
        "attribution": ATTRIBUTION,
        "licence": LICENCE,
    }


def snapshot_with_prediction(
    rows: list[dict], end: datetime, generated_at: datetime, execution: dict[int, dict] | None
) -> dict:
    """The snapshot with each idea's chance of profit, built from the grades already read (no
    read of its own). It is optional: any fault, a broken contract included, publishes the
    snapshot without it, so the hour still goes live (AT4)."""
    if execution is not None:
        try:
            params = paper.prediction_params()
            predictions = paper.predictions_from(execution, rows, params)
            doc = snapshot_document(rows, end, generated_at, execution, predictions, params)
            validate("snapshot", doc)
            json.dumps(doc, allow_nan=False)  # NaN passes the schema but is not JSON
            return doc
        except Exception as exc:
            print(json.dumps({"event": "prediction_unavailable", "error": repr(exc)}), flush=True)
    return snapshot_document(rows, end, generated_at, execution)


def read_manifest(ctx: Context):
    return ctx.lake.read(BUCKETS, columns=["bucket_start", "status"])


def status_document(ctx: Context, end: datetime, generated_at: datetime, manifest=None) -> dict:
    """`manifest`: the bucket manifest when the caller has read it (read here otherwise)."""
    runs = ops.runs(ctx.lake, ctx.cache)
    if manifest is None:
        manifest = read_manifest(ctx)
    figures = ops.status_figures(
        manifest.to_pylist() if manifest is not None else [],
        [r for r in runs if r["task"] == "publish"],
        end,
        generated_at,
    )
    return {
        "contract": "ge-intel/v1/status",
        "contract_version": CONTRACT_VERSION,
        "generated_at": iso(generated_at),
        "data_as_of": iso(end),
        "stale_after_minutes": STALE_AFTER_MINUTES,
        "objective": {"on_time_minutes": 45, "on_time_share_target": 0.95},
        "last_successful_run": ops.describe(ops.last_run(runs, "hourly")),
        **figures,
        "attribution": ATTRIBUTION,
    }


def paper_document(doc: dict, generated_at: datetime) -> dict:
    """The paper record's contract envelope (`contracts/v1/paper*.schema.json`)."""
    return {
        "contract": "ge-intel/v1/paper",
        "contract_version": PAPER_CONTRACT_VERSION,
        "generated_at": iso(generated_at),
        **doc,
        "attribution": ATTRIBUTION,
        "licence": LICENCE,
    }


def paper_page(lake, end: datetime, generated_at: datetime) -> tuple[dict, dict[str, dict]]:
    """The methodology page's data, validated. It is optional: any fault, a broken contract
    included, leaves the page saying the record is unavailable while the hour still goes live
    (AT4, ADR-0022)."""
    try:
        record, days = paper.record_documents(paper.read_published(lake), end)
        record = paper_document(record, generated_at)
        days = {d: paper_day_document(doc) for d, doc in days.items()}
        validate("paper", record)
        for doc in days.values():
            validate("paper_day", doc)
        return record, days
    except Exception as exc:
        print(json.dumps({"event": "paper_record_unavailable", "error": repr(exc)}), flush=True)
        empty = paper.record_documents(None, end, available=False)[0]
        return paper_document(empty, generated_at), {}


def paper_day_document(doc: dict) -> dict:
    """One day of the paper record. No generation time: a closed day's file never changes, so
    a deploy uploads only the newest day's."""
    return {
        "contract": "ge-intel/v1/paper",
        "contract_version": PAPER_CONTRACT_VERSION,
        **doc,
        "attribution": ATTRIBUTION,
        "licence": LICENCE,
    }


def build_dist(
    snapshot: dict,
    status: dict,
    dist: Path,
    record: dict | None = None,
    days: dict[str, dict] | None = None,
    anomalies: dict | None = None,
) -> Path:
    if dist.exists():
        shutil.rmtree(dist)
    shutil.copytree(SITE / "src", dist)
    data = dist / "ge" / "data" / "v1"
    (data / "schema").mkdir(parents=True)
    docs = [("snapshot", snapshot), ("status", status)]
    if record is not None:
        docs.append(("paper", record))
        for name in ("paper", "paper_day"):
            shutil.copy(CONTRACTS / f"{name}.schema.json", data / "schema" / f"{name}.schema.json")
    if anomalies is not None:
        docs.append(("anomalies", anomalies))
        shutil.copy(CONTRACTS / "anomalies.schema.json", data / "schema" / "anomalies.schema.json")
    for name, doc in docs:
        (data / f"{name}.json").write_text(json.dumps(doc, separators=(",", ":")) + "\n")
        if name in ("snapshot", "status"):
            shutil.copy(CONTRACTS / f"{name}.schema.json", data / "schema" / f"{name}.schema.json")
    if days:
        (data / "paper").mkdir()
        for day, doc in days.items():
            (data / "paper" / f"{day}.json").write_text(
                json.dumps(doc, separators=(",", ":")) + "\n"
            )
    return dist


def uploaded_version(output: Path) -> str:
    """The version id from Wrangler's output file (WRANGLER_OUTPUT_FILE_PATH, one JSON per line).
    An upload Wrangler abandons exits 0 with no id, so that fails here."""
    lines = output.read_text().splitlines() if output.exists() else []
    ids = [e.get("version_id") for e in map(json.loads, lines) if e.get("type") == "version-upload"]
    if len(ids) != 1 or not ids[0]:
        raise RuntimeError("wrangler versions upload reported no version id; nothing was deployed")
    return ids[0]


def deploy(dist: Path) -> None:
    """Upload the assets as a new Worker version, then send it all traffic (ADR-0021). Neither
    command touches routes, so the token needs no zone permission; the routes in wrangler.jsonc
    apply only through a manual `wrangler deploy`."""
    env = {**os.environ, "WRANGLER_SEND_METRICS": "false"}
    for name in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"):
        if not env.get(name):
            raise RuntimeError(f"{name} must be set to deploy")
    wrangler = ["npx", "--no-install", "wrangler", "versions"]
    config = ["--config", str(SITE / "wrangler.jsonc")]
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "wrangler-output.json"
        subprocess.run(
            [*wrangler, "upload", *config],
            cwd=SITE,
            env={**env, "WRANGLER_OUTPUT_FILE_PATH": str(output)},
            check=True,
            timeout=240,
        )
        version_id = uploaded_version(output)
    # The id, not "latest": a bare `versions deploy --yes` selects nothing and fails.
    subprocess.run(
        [*wrangler, "deploy", f"{version_id}@100", "--yes", *config],
        cwd=SITE,
        env=env,
        check=True,
        timeout=60,
    )


def refuse_older_hour(ctx: Context, end: datetime) -> None:
    """Refuse to deploy an hour older than the newest hour live. A run by hand with `end` set to
    an old hour would otherwise put the site back until the next hour's `:06` run. The run log
    is the one the cost guard read (`ops.runs` keeps it), so this adds no read."""
    live = ops.first_publish_times(
        [r for r in ops.runs(ctx.lake, ctx.cache) if r["task"] == "publish"]
    )
    newest = max(live, default=None)
    if newest is not None and end < newest:
        raise PublishRefused(
            f"refused: the hour ending {iso(newest)} is live; deploying the older hour ending "
            f"{iso(end)} would put the site back (docs/runbook.md, Deploying and rolling back "
            "the page)"
        )


def publish(ctx: Context, start: datetime, end: datetime) -> dict:
    deployed = os.environ.get("GE_DEPLOY") == "1"
    if deployed:
        refuse_older_hour(ctx, end)  # before the hour's reads: a refusal costs nothing more
    table = ctx.lake.read(SNAPSHOT, filters=[("snapshot_date", "=", end.date())])
    rows = [r for r in (table.to_pylist() if table is not None else []) if r["snapshot_at"] == end]
    if not rows:
        raise RuntimeError(f"no gold snapshot for {iso(end)}; build_snapshot must run first")
    generated_at = ctx.now()
    try:
        execution = paper.grades_for(ctx.lake, end)
    except Exception as exc:  # optional field: a fault here must not stop the hour going live
        print(json.dumps({"event": "execution_grade_unavailable", "error": repr(exc)}), flush=True)
        execution = None
    snapshot = snapshot_with_prediction(rows, end, generated_at, execution)
    record, days = paper_page(ctx.lake, end, generated_at)
    manifest = read_manifest(ctx)  # read once, for the status page and the anomaly feed
    status = status_document(ctx, end, generated_at, manifest)
    validate("snapshot", snapshot)
    validate("status", status)
    # Optional and time-limited: any fault publishes the feed as unavailable (never raises).
    feed_started = time.monotonic()
    anomalies = anomaly_feed.feed(
        ctx, end, generated_at, manifest, table, ATTRIBUTION, LICENCE, validate
    )
    feed_seconds = round(time.monotonic() - feed_started, 1)
    dist = build_dist(
        snapshot,
        status,
        Path(os.environ.get("GE_DIST_DIR", SITE / "dist")),
        record,
        days,
        anomalies,
    )
    if deployed:
        deploy(dist)
    return {
        "status": "success" if deployed else "built",
        "deployed": deployed,
        "ideas_published": snapshot["counts"]["ideas_published"],
        "anomaly_feed": anomalies.get("unavailable_reason", "published"),
        "anomaly_feed_seconds": feed_seconds,
        "dist": str(dist),
    }
