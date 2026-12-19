"""Do the evaluator's picks-v1 and picks-v2 sheets equal the repository's own `paper.picks` in
every hour of a window? (docs/evidence/out_of_sample_1217.md). Read only, local cache only.

usage: .venv/bin/python docs/research/probes/picks_shipped_match.py <cache> <cand.parquet> <first> <last>
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import picks_rules as pr  # noqa: E402

from ge_intel import paper  # noqa: E402

cache, cand, first, last = sys.argv[1:5]
con = paper.connect_cache(Path(cache))
con.sql(f"create view scored as select * from read_parquet('{cache}/paper_scored.parquet')")
ev = pr.connect(cand, first, last)
rules = {r["name"]: r for r in [pr.BASELINE] + json.load(
    open(Path(__file__).parent / "picks_rules.json"))}
for name, bp in (("picks-v1", None), ("exit-load-under-0.05", paper.PICK_MAX_EXIT_LOAD_BP)):
    evaluated = {}
    for r in pr.picks(ev, rules[name]):
        evaluated.setdefault(r["snapshot_at"], set()).add((r["item_id"], r["probe"]))
    bad = sum({(r["item_id"], r["probe"]) for r in paper.picks(con, h, max_exit_load_bp=bp)}
              != evaluated.get(h, set()) for h in pr.HOURS[id(ev)])
    print(name, "hours", len(pr.HOURS[id(ev)]), "sheets that differ from paper.picks", bad)
