"""Build the chance-of-profit parameters seed from the baseline probe's live parameters.

Usage: python scripts/build_prediction_params.py <params.json> [<params version>]

`<params.json>` is what the probe writes with `--params-out`
(`docs/research/probes/prediction_baseline.py` on branch `research/prediction-baseline`). The
version of 19 December 2026 came from the sealed copy of the record, scored to 18 December 07:00,
by PROBE below; a new version updates PROBE with its own command.

Only aggregates are kept: the weight, the clip, the map's block starts and values, and per band
of p the ideas, their hit rate and the 10th percentile of realised over promised GP. The probe's
group rates are left out: the page computes them from each hour's own ideas
(docs/methodology/prediction.md).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

OUT = Path("src/ge_intel/seeds/prediction_baseline_v1.json")
PROBE = (
    "PYTHONPATH=src .venv/bin/python docs/research/probes/prediction_baseline.py "
    "--data data/sprint_1219/sealed --out data/sprint_1219/out/a1_live.json "
    "--eval-start 2026-12-12T00:00:00+00:00 --eval-end 2026-12-18T00:00:00+00:00 --alpha 10 "
    "--params-out data/sprint_1219/out/a1_live_params.json"
)


def build(probe: dict, version: str, made_by: str) -> dict:
    assert probe["registration"] == "prediction-baseline-v1", probe["registration"]
    end = datetime.fromisoformat(probe["data_end"])
    m = probe["map"]
    # The probe leaves out a band with no ideas; the page needs all ten.
    assert len(probe["bands"]) == 10, [b["band"] for b in probe["bands"]]
    return {
        "params_version": version,
        "registration": "docs/registrations/prediction-baseline-v1.md",
        "fitted_through": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "made_by": made_by,
        "alpha": probe["alpha"],
        "record_days": probe["record_days"],
        "calibration_days": probe["calibration_days"],
        "clip": probe["clip"],
        "map": {
            "rule": m["rule"],
            "fitted_on": m["fitted_on"],
            "blocks": [{"lo": b["lo"], "p": b["p"]} for b in m["blocks"]],
        },
        "bands": probe["bands"],
    }


def main() -> None:
    src = Path(sys.argv[1])
    version = sys.argv[2] if len(sys.argv) > 2 else "prediction-baseline-v1/2026-12-19"
    made_by = f"{PROBE} (branch research/prediction-baseline), then "
    made_by += f"python scripts/build_prediction_params.py {src.name} {version}"
    doc = build(json.loads(src.read_text()), version, made_by)
    OUT.write_text(json.dumps(doc, indent=1) + "\n")
    print(f"wrote {OUT}: {len(doc['map']['blocks'])} blocks, {len(doc['bands'])} bands")


if __name__ == "__main__":
    main()
