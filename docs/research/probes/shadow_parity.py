"""Online and offline parity for casual-v2's shadow week (docs/registrations/casual-v2-shadow.md,
check b). Read only.

For each hour it scores the hour's published ideas twice with one artefact:
- online: `ge_intel.shadow` on the inputs the hourly run has at the hour (the mart's idea rows of
  the 26 hours to the hour, record rows whose horizon has closed, 5-minute prices before it);
- offline: `prediction_gate.py`'s own record and feature tables (every hour at once), with the
  artefact's standardisation and coefficients applied here, not through `ge_intel.shadow`.
With --reference (a probe's *_ideas.parquet, for example the gate's test run) it also compares
p_model, the score and the candidate's top 10 against that file.

usage: PYTHONPATH=src .venv/bin/python docs/research/probes/shadow_parity.py --data DIR
       --model MODEL.json [--reference IDEAS.parquet] [--hours ISO,ISO,... | --all-reference]
DIR holds paper_scored, market_snapshot and prices_5m (.parquet), as for prediction_gate.py.
"""

import argparse
import json
import math
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pyarrow as pa

sys.path.insert(0, str(Path(__file__).parent))
import prediction_gate as gate  # noqa: E402

from ge_intel import shadow  # noqa: E402

TOL = 1e-6


def offline_p(model, r):
    """The artefact applied to a row of the probe's `feat` table, written out independently."""
    a = model["baseline"]["alpha"]
    x = gate.raw_features(r, a)
    for f, flag in model["missing_flags"].items():
        x[flag] = 1.0 if x[f] is None else 0.0
        x[f] = model["imputation_medians"][f] if x[f] is None else x[f]
    mean, sd = model["standardisation"]["mean"], model["standardisation"]["sd"]
    z = [(x[f] - mean[f]) / sd[f] if sd[f] else 0.0 for f in model["features"]]
    beta = model["coefficients"]["values"]
    p = gate.predict(beta, z)
    big_l = gate.loss_size(r)
    return p, p * r["promised_gp"] - (1 - p) * big_l


def top(rows, key):
    return {r["item_id"] for r in sorted(rows, key=lambda r: (-r[key], r["item_id"]))[:10]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--reference", type=Path)
    ap.add_argument("--hours")
    ap.add_argument("--all-reference", action="store_true")
    args = ap.parse_args()
    t0 = time.time()
    model = shadow.load_model(args.model)
    con = gate.connect(args.data, None)
    ref = {}
    if args.reference:
        for r in con.sql(f"select * from read_parquet('{args.reference}')").to_arrow_table().to_pylist():
            ref.setdefault(r["snapshot_at"], {})[r["item_id"]] = r
    if args.all_reference:
        hours = sorted(ref)
    else:
        hours = [datetime.fromisoformat(h) for h in args.hours.split(",")]
    gate.build_records(con, max(hours))
    gate.build_features(con)
    cols = [c[0] for c in con.sql("describe feat").fetchall()]
    feat = {}
    for t in con.sql("select * from feat").fetchall():
        r = dict(zip(cols, t))
        feat.setdefault(r["snapshot_at"], []).append(r)
    print(f"probe tables {time.time() - t0:.0f}s", flush=True)

    worst = {"online_vs_offline_p": 0.0, "online_vs_reference_p": 0.0, "online_vs_offline_score": 0.0,
             "online_vs_reference_score": 0.0, "online_vs_reference_p_baseline": 0.0,
             "online_vs_reference_loss_size": 0.0}
    hours_top_equal = {"offline": 0, "reference": 0}
    ideas_compared, per_hour = 0, []
    for h in hours:
        ideas = con.sql(
            f"select * from ideas where policy_id = 'casual-v1' and snapshot_at > "
            f"{gate.ts(h - shadow.RECENT_IDEAS)} and snapshot_at <= {gate.ts(h)}").to_arrow_table()
        record = con.sql(
            f"select * from scored where snapshot_at >= {gate.ts(h - timedelta(days=14))} "
            f"and horizon <= {gate.ts(h)}").to_arrow_table()
        prices = con.sql(
            f"select * from prices where bucket_start >= {gate.ts(h - shadow.PRICE_WINDOW)} "
            f"and bucket_start < {gate.ts(h)} and item_id in (select item_id from ideas "
            f"where snapshot_at = {gate.ts(h)})").to_arrow_table()
        online = shadow.score_hour(model, shadow.hour_rows(h, ideas, record, prices))
        off = {r["item_id"]: offline_p(model, r) for r in feat.get(h, [])}
        on = {o["item_id"]: o for o in online}
        assert set(on) == set(off), (h, sorted(set(on) ^ set(off)))
        cand = {o["item_id"] for o in online if o["candidate_rank"]}
        off_rows = [{"item_id": i, "s": s} for i, (_, s) in off.items()]
        eq_off = cand == top(off_rows, "s")
        hours_top_equal["offline"] += eq_off
        line = {"hour": str(h), "ideas": len(on), "top10_equal_offline": eq_off}
        for i, o in on.items():
            worst["online_vs_offline_p"] = max(worst["online_vs_offline_p"], abs(o["p_model"] - off[i][0]))
            worst["online_vs_offline_score"] = max(worst["online_vs_offline_score"],
                                                   abs(o["score"] - off[i][1]) / max(1.0, abs(off[i][1])))
        if ref:
            rh = ref.get(h, {})
            assert set(rh) == set(on), (h, sorted(set(rh) ^ set(on)))
            for i, o in on.items():
                w = rh[i]
                worst["online_vs_reference_p"] = max(worst["online_vs_reference_p"], abs(o["p_model"] - w["p_model"]))
                worst["online_vs_reference_score"] = max(
                    worst["online_vs_reference_score"], abs(o["score"] - w["score"]) / max(1.0, abs(w["score"])))
                worst["online_vs_reference_loss_size"] = max(
                    worst["online_vs_reference_loss_size"], abs(o["loss_size"] - w["loss_size"]))
                if w["p_baseline"] is not None and gate.monday(h).date().isoformat() == \
                        model["baseline"]["calibration"]["week_start"]:
                    worst["online_vs_reference_p_baseline"] = max(
                        worst["online_vs_reference_p_baseline"], abs(o["p_baseline"] - w["p_baseline"]))
            eq_ref = cand == {i for i, w in rh.items() if w["candidate_top10"]}
            hours_top_equal["reference"] += eq_ref
            line["top10_equal_reference"] = eq_ref
        ideas_compared += len(on)
        per_hour.append(line)
    out = {"model_version": model["model_version"], "artefact_sha256": model["sha256"],
           "hours": len(hours), "ideas": ideas_compared, "worst": worst,
           "hours_with_equal_top10": hours_top_equal,
           "pass_p_within_1e-6": all(v <= TOL for k, v in worst.items() if k.endswith("_p")),
           "pass_top10": all(v == len(hours) for k, v in hours_top_equal.items()
                             if k == "offline" or ref),
           "seconds": round(time.time() - t0)}
    for line in per_hour[:5]:
        print(json.dumps(line))
    print(json.dumps(out, indent=1, default=str))
    return 0 if out["pass_p_within_1e-6"] and out["pass_top10"] else 1


if __name__ == "__main__":
    sys.exit(main())
