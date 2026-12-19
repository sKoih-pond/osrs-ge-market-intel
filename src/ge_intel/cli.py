"""`ge-intel`: the task interface (ADR-0004).

    ge-intel run <task> --start <UTC ISO-8601> --end <UTC ISO-8601> [--force]
    ge-intel hourly [--end <UTC hour>] [--force] [--only task,...]
    ge-intel guard
    ge-intel gaps [--start <UTC>] [--end <UTC>]
    ge-intel tasks
    ge-intel history plan|download|build|check-1h|fill|upload|pull|push [--dry-run] [--limit N]
    ge-intel history parity [--against DIR] [--r2] [--r2-files]
    ge-intel paper pull|score|picks [--cache DIR]
    ge-intel paper backtest PLANS DIR OUT
    ge-intel paper backtest-pull PLANS DIR

Exit codes: 0 committed success; 1 a task failed, or two builds are not equivalent; 2 R2 usage
unreadable; 3 halted by the cost guard; 4 a history step's inputs are not ready. Logs are JSON
lines on stdout.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ge_intel import (
    cost_guard,
    history,
    history_tasks,
    ingest,
    kaggle,
    ops,
    paper,
    parity,
    tasks,
)
from ge_intel.cost_guard import RunBudget
from ge_intel.ingest import Context
from ge_intel.lake import Lake
from ge_intel.timegrid import iso, parse_utc
from ge_intel.wiki import WikiClient

HISTORY_STEPS = (
    "plan",
    "download",
    "build",
    "check-1h",
    "fill",
    "upload",
    "pull",
    "push",
    "parity",
)


def exit_hard(code: int) -> None:
    """End the process now, without finalizers. deltalake 1.6.6's bridge into pyarrow datasets
    can block interpreter shutdown after a read is done (5 of 6 processes hung on a laptop; 3 of
    207 aborted with SIGABRT on a runner). Under Airflow (GE_EXIT_HARD=1, orchestration/ci) a
    process whose record is committed and output flushed ends here instead."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def context(budget: RunBudget | None = None) -> Context:
    budget = budget or RunBudget()
    return Context(
        lake=Lake.from_env(budget),
        client=WikiClient(),
        now=lambda: datetime.now(UTC),
        run_id=ops.run_id(),
    )


def previous_run(ctx: Context) -> cost_guard.PreviousRun | None:
    rows = ops.runs(ctx.lake, ctx.cache)
    row = ops.last_run(rows, "hourly", statuses=("success", "failed", "waiting"))
    if row is None:
        return None
    maintenance = any(r["run_id"] == row["run_id"] and r["task"] == "maintain" for r in rows)
    return cost_guard.PreviousRun(row["run_id"], row["started_at"], row["finished_at"], maintenance)


def guard(ctx: Context) -> int:
    """ADR-0015 layer 3 plus the previous-run check. Fails closed."""
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
    token = os.environ.get("CLOUDFLARE_ANALYTICS_TOKEN")
    if not account_id or not token:
        tasks.log("guard", allowed=False, reasons=["analytics credentials not set"])
        return 2
    try:
        previous = previous_run(ctx)
        usage = cost_guard.fetch_usage(account_id, token, previous=previous)
    except Exception as exc:  # fail closed on any read failure
        tasks.log("guard", allowed=False, reasons=[f"cannot read R2 usage: {exc}"])
        return 2
    month = cost_guard.evaluate(usage)
    prev = cost_guard.check_previous_run(usage, previous, os.environ.get("GE_GUARD_ACK_RUN_ID"))
    allowed = month.allowed and prev.allowed
    tasks.log(
        "guard",
        allowed=allowed,
        class_a=usage.class_a,
        class_b=usage.class_b,
        storage_gb=round(usage.storage_bytes / 1e9, 3),
        storage_buckets=usage.storage_buckets,
        previous_run=previous.run_id if previous else None,
        previous_window=usage.previous_window,
        reasons=month.reasons + prev.reasons,
        warnings=month.warnings + prev.warnings,
    )
    return 0 if allowed else 3


def run_history(
    step: str,
    dry_run: bool,
    limit: int | None,
    against: Path | None = None,
    r2: bool = False,
    r2_files: bool = False,
) -> int:
    """The M2 history job (ADR-0018), run only on request: downloads, Wiki requests and the
    upload are Sylvester's to start, or an agent's he has asked (docs/kickoff/delegation_plan.md,
    ADR-0020). It runs on a throwaway GitHub runner (`history` workflow) or the laptop; `pull`
    and `push` keep its raw Wiki responses in `history/raw_wiki` between runs."""
    h = history.History(
        Path(os.environ.get("GE_HISTORY_DIR", "data/history")),
        client=WikiClient() if step in ("check-1h", "fill") else None,
    )
    try:
        if step == "plan":
            report = history.plan(h)
        elif step == "download":
            report = kaggle.download(h.dump, dry_run=dry_run, pins=h.pins)
        elif step == "build":
            report = history.build(h, dry_run=dry_run)
        elif step == "check-1h":
            report = history.check_1h(h, dry_run=dry_run)
        elif step == "fill":
            report = history.fill(h, dry_run=dry_run, limit=limit)
        elif step == "pull":
            report = history.pull_raw(h, Lake.from_env(RunBudget()))
        elif step == "parity":  # reads only: this build, another engine's, R2's if asked
            report = parity.run(
                h,
                against or h.root / "spark",
                r2=Lake.from_env(RunBudget()) if r2 or r2_files else None,
                r2_files=r2_files,
            )
            tasks.log("history", step=step, report=report)
            return 0 if parity.agrees(report) else 1
        else:  # push or upload: writes to the lake, behind the cost guard on R2
            target = Lake.from_env(RunBudget())
            stored_bytes = None
            if target.root.startswith("s3://"):
                account = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
                token = os.environ.get("CLOUDFLARE_ANALYTICS_TOKEN")
                if not account or not token:
                    tasks.log("history", step=step, error="analytics credentials not set")
                    return 2
                usage = cost_guard.fetch_usage(account, token)
                verdict = cost_guard.evaluate(usage)
                if not verdict.allowed:
                    tasks.log("history", step=step, halted=list(verdict.reasons))
                    return 3
                stored_bytes = usage.storage_bytes
            if step == "push":
                report = history.push_raw(h, target, dry_run=dry_run)
            else:
                report = history.upload(h, target, dry_run=dry_run, stored_bytes=stored_bytes)
    except history.NotReady as exc:
        tasks.log("history", step=step, not_ready=str(exc))
        return 4
    tasks.log("history", step=step, dry_run=dry_run or step == "plan", report=report)
    return 0


PICKS_MAX_AGE = timedelta(hours=2)  # the page's own staleness limit (AT3)


def run_paper(step: str, cache: Path) -> int:
    """Local and read only: nothing here writes to the lake or publishes."""
    if step == "pull":
        root = os.environ.get("GE_LAKE_ROOT", "s3://ge-intel-lake").rstrip("/")
        options = None
        if root.startswith("s3://"):
            from ge_intel.lake import r2_storage_options

            options = r2_storage_options(
                os.environ["CLOUDFLARE_ACCOUNT_ID"],
                os.environ["R2_ACCESS_KEY_ID"],
                os.environ["R2_SECRET_ACCESS_KEY"],
            )
        tasks.log("paper", step=step, rows=paper.pull(cache, root, options))
        exit_hard(0) if os.environ.get("GE_EXIT_HARD") == "1" else None
        return 0
    needed = [f"{name.replace('/', '__')}.parquet" for name in paper.PULL]
    if step == "picks":
        needed.append("paper_scored.parquet")
    missing = [n for n in needed if not (cache / n).exists()]
    if missing:
        tasks.log("paper", step=step, ready=False, missing=missing, hint="run pull, then score")
        return 4
    con = paper.connect_cache(cache)
    if step == "score":
        end = paper.data_end(con)
        paper.score(con, end=end).write_parquet(str(cache / "paper_scored.parquet"))
        summary = con.sql(
            f"select count(*), count(*) filter (where published and not not_flippable) "
            f"from read_parquet('{cache}/paper_scored.parquet')"
        ).fetchone()
        tasks.log("paper", step=step, data_end=iso(end), scored=summary[0], published=summary[1])
        return 0
    con.sql(f"create view scored as select * from read_parquet('{cache}/paper_scored.parquet')")
    hour = paper.newest_hour(con)
    age = datetime.now(UTC) - hour
    if age > PICKS_MAX_AGE:  # prices move: a sheet from an old hour is not one to trade on
        tasks.log("paper", step=step, ready=False, hour=iso(hour), hint="pull and score again")
        return 4
    rows = paper.picks(con, hour)
    keep = (
        "snapshot_at item_id name members probe buy_price sell_price net_margin feasible_quantity "
        "total_cost net_gp expected_gp ideas_filled wins losses capture instant_buy_volume_24h"
    ).split()
    for r in rows:
        print(json.dumps({k: r[k] for k in keep}, default=str))
    return 0


PAPER_BACKTEST = {"backtest": 3, "backtest-pull": 2}  # step -> paths it takes


def run_sheet_backtest(step: str, paths: list[Path]) -> int:
    """A sent prospects sheet replayed and checked against the official record
    (docs/methodology/sheet_backtest.md). `backtest-pull` reads the lake, read only, as `paper
    pull` does; `backtest` reads only local files."""
    from ge_intel import sheet_backtest

    try:
        plans = sheet_backtest.load_plans(paths[0])
    except (OSError, ValueError) as exc:  # missing, not JSON, or not a plans file
        tasks.log("paper", step=step, ready=False, plans=str(paths[0]), problem=str(exc))
        return 4
    folder = paths[1]
    if step == "backtest-pull":  # the lake `paper pull` reads, the same way
        root = os.environ.get("GE_LAKE_ROOT", "s3://ge-intel-lake").rstrip("/")
        options = None
        if root.startswith("s3://"):
            from ge_intel.lake import r2_storage_options

            options = r2_storage_options(
                os.environ["CLOUDFLARE_ACCOUNT_ID"],
                os.environ["R2_ACCESS_KEY_ID"],
                os.environ["R2_SECRET_ACCESS_KEY"],
            )
        report = sheet_backtest.pull(plans, folder, root, options)
        tasks.log("paper", step=step, report=report)
        exit_hard(0) if os.environ.get("GE_EXIT_HARD") == "1" else None
        return 0
    missing = [n for n in sheet_backtest.FILES[:2] if not (folder / n).exists()]
    if missing:
        tasks.log("paper", step=step, ready=False, missing=missing, hint="run backtest-pull")
        return 4
    result = sheet_backtest.run(sheet_backtest.connect(folder), plans)
    paths[2].parent.mkdir(parents=True, exist_ok=True)
    paths[2].write_text(json.dumps(result, indent=1, default=str))
    print("\n".join(sheet_backtest.report(result)))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ge-intel")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="run one task for a half-open UTC interval")
    run.add_argument("task", choices=sorted(tasks.REGISTRY | history_tasks.REGISTRY))
    run.add_argument("--start", required=True, type=parse_utc)
    run.add_argument("--end", required=True, type=parse_utc)
    run.add_argument("--force", action="store_true", help="re-run even if recorded complete")
    hourly = sub.add_parser(
        "hourly", help="the scheduled run: every task for the newest closed hour"
    )
    hourly.add_argument("--end", type=parse_utc, help="hour end (default: the newest closed hour)")
    hourly.add_argument("--force", action="store_true")
    hourly.add_argument("--only", help="comma-separated task names")
    hourly.add_argument("--skip-guard", action="store_true", help="local runs on a local lake only")
    sub.add_parser("guard", help="R2 free-tier check (fails closed)")
    gaps = sub.add_parser("gaps", help="list missing 5-minute buckets")
    gaps.add_argument("--start", type=parse_utc, help="default: the scheduler's gap-fill window")
    gaps.add_argument("--end", type=parse_utc)
    sub.add_parser("tasks", help="print the task registry as JSON")
    hist = sub.add_parser(
        "history", help="M2 history job: the Kaggle dump, fills, upload; pull/push raw responses"
    )
    hist.add_argument("step", choices=HISTORY_STEPS)
    hist.add_argument("--dry-run", action="store_true", help="report only; send and write nothing")
    hist.add_argument("--limit", type=int, help="fill: at most this many buckets")
    hist.add_argument("--against", type=Path, help="parity: the other build (default <dir>/spark)")
    hist.add_argument("--r2", action="store_true", help="parity: also R2's counts (read only)")
    hist.add_argument("--r2-files", action="store_true", help="parity: also R2's own files")
    pap = sub.add_parser(
        "paper", help="paper record (AT7): copy inputs, score every idea, list ideas to try"
    )
    pap.add_argument("step", choices=("pull", "score", "picks", *PAPER_BACKTEST))
    pap.add_argument("--cache", type=Path, default=Path("data/cache"), help="git-ignored folder")
    pap.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="backtest: PLANS DIR OUT; backtest-pull: PLANS DIR (DIR git-ignored)",
    )
    args = ap.parse_args(argv)

    if args.cmd == "paper":
        if len(args.paths) != PAPER_BACKTEST.get(args.step, 0):
            pap.error(f"{args.step} takes {PAPER_BACKTEST.get(args.step, 0)} paths")
        if args.step in PAPER_BACKTEST:
            return run_sheet_backtest(args.step, args.paths)
        return run_paper(args.step, args.cache)
    if args.cmd == "history":
        return run_history(
            args.step, args.dry_run, args.limit, args.against, args.r2, args.r2_files
        )

    if args.cmd == "tasks":
        print(
            json.dumps(
                {
                    n: {"upstream": t.upstream, "cadence": t.cadence, "writes": t.writes}
                    for n, t in (tasks.REGISTRY | history_tasks.REGISTRY).items()
                },
                indent=2,
            )
        )
        return 0

    ctx = context()
    if args.cmd == "guard":
        code = guard(ctx)
        if os.environ.get("GE_EXIT_HARD") == "1":  # it read the run records through deltalake
            exit_hard(code)
        return code
    if args.cmd == "gaps":
        end = args.end or tasks.newest_closed_hour(datetime.now(UTC))
        start = args.start or tasks.interval_for(ctx, tasks.REGISTRY["ingest_5m"], end)[0]
        missing = ingest.missing_buckets(ctx, start, end)
        print(
            json.dumps(
                {
                    "start": iso(start),
                    "end": iso(end),
                    "missing": len(missing),
                    "oldest": iso(min(missing)) if missing else None,
                }
            )
        )
        return 0
    if args.cmd == "run":
        registry = tasks.REGISTRY
        if args.task in history_tasks.REGISTRY:
            # History tasks keep their run records on local disk, never in the live lake.
            if ctx.lake.root.startswith("s3://"):
                print("history tasks need GE_LAKE_ROOT set to a local directory", file=sys.stderr)
                return 2
            registry = history_tasks.REGISTRY
        rows: list[dict] = []
        code = 0
        try:
            tasks.run_task(
                ctx, args.task, args.start, args.end, force=args.force, rows=rows, registry=registry
            )
        except Exception:
            traceback.print_exc()
            code = 1
        finally:
            ops.flush(ctx.lake, rows)
        if registry is history_tasks.REGISTRY and os.environ.get("GE_EXIT_HARD") == "1":
            exit_hard(code)  # the run record is committed
        return code
    # hourly
    if args.skip_guard:
        if ctx.lake.root.startswith("s3://"):
            print("--skip-guard is only for local lakes", file=sys.stderr)
            return 2
    else:
        verdict = guard(ctx)
        if verdict:
            return verdict
    newest = tasks.newest_closed_hour(datetime.now(UTC))  # fixed for the whole run
    end = args.end or newest
    only = set(args.only.split(",")) if args.only else None
    return tasks.hourly(ctx, end, force=args.force, only=only, newest=newest)


if __name__ == "__main__":
    sys.exit(main())
