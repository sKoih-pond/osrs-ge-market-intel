"""Where two sheet rules differ, hour by hour (docs/evidence/out_of_sample_1217.md). Read only.

Uses picks_rules.py's own picks, so the sheets are exactly the ones the evaluator scores. Prints,
for each hour in the window where the non-probe sheets differ, the GP of each sheet under paper-v1
and matched first and the items only one of them listed; then the hours named with --at.

usage: .venv/bin/python docs/research/probes/picks_sheet_diff.py <cand.parquet> <rules.json>
           <rule a> <rule b> <first> <last> [--at hour ...]
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import picks_rules as pr  # noqa: E402

path, rules_file, a_name, b_name, first, last = sys.argv[1:7]
at = sys.argv[sys.argv.index("--at") + 1:] if "--at" in sys.argv else []
rules = {r["name"]: r for r in [pr.BASELINE] + json.load(open(rules_file))}
con = pr.connect(path, first, last)
sheets = {}
for name in (a_name, b_name):
    by_hour = {}
    for r in pr.picks(con, rules[name]):
        if not r["probe"]:
            by_hour.setdefault(r["snapshot_at"], []).append(r)
    sheets[name] = by_hour


def total(rows, field):
    return sum(r[field] or 0 for r in rows)


hours = pr.HOURS[id(con)]
diff = [h for h in hours if {r["item_id"] for r in sheets[a_name].get(h, [])}
        != {r["item_id"] for r in sheets[b_name].get(h, [])}]
print(f"hours {len(hours)}, sheets differ in {len(diff)}")
for h in diff:
    a, b = sheets[a_name].get(h, []), sheets[b_name].get(h, [])
    ia, ib = {r["item_id"] for r in a}, {r["item_id"] for r in b}
    print(json.dumps({
        "hour": str(h),
        f"{a_name}_gp": total(a, "gp"), f"{b_name}_gp": total(b, "gp"),
        f"{a_name}_mf": total(a, "gp_mf"), f"{b_name}_mf": total(b, "gp_mf"),
        f"only_{a_name}": sorted((r["name"], r["gp"]) for r in a if r["item_id"] not in ib),
        f"only_{b_name}": sorted((r["name"], r["gp"]) for r in b if r["item_id"] not in ia),
    }))
for s in at:
    h = next(x for x in hours if str(x).startswith(s.replace("T", " ")))
    a, b = sheets[a_name].get(h, []), sheets[b_name].get(h, [])
    print(json.dumps({"at": str(h), "same_sheet": h not in diff, "picks": len(a),
                      f"{a_name}_gp": total(a, "gp"), f"{b_name}_gp": total(b, "gp"),
                      f"{a_name}_mf": total(a, "gp_mf"), f"{b_name}_mf": total(b, "gp_mf")}))
