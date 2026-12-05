"""Independent re-implementation of the paper-v1 scorer (casual-v1).

Written from docs/methodology/paper_record.md ("What is scored", "The rules")
and ADR-0008 only, without reading src/ge_intel/paper.py. DuckDB is used only
to load rows; every rule is applied in plain Python with integer arithmetic.

Run from the repository root, after `ge-intel paper pull`:
  .venv/bin/python docs/research/probes/paper_independent_scorer.py [--trace]
It writes data/cache/verify_independent.parquet (git-ignored).
"""
import math
import random
import sys
from fractions import Fraction
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

REPO = Path(__file__).resolve().parents[3]
CACHE = REPO / "data" / "cache"
SEED = REPO / "src" / "ge_intel" / "seeds" / "not_flippable.csv"
OUT = CACHE / "verify_independent.parquet"

US = 1_000_000
BUCKET = 300 * US          # 5 minutes
HOUR = 3600 * US
ENTRY = 4 * HOUR
HORIZON = 24 * HOUR
AT4_LAG = 45 * 60 * US
TAX_CAP = 5_000_000
SAMPLE_N = 400
SAMPLE_SEED = 20261205
FORCED_ITEMS = [13263, 556, 27616, 13190]  # Abyssal bludgeon, Air rune, Ancient essence, Old school bond


def ceil_bucket(us):
    return -(-us // BUCKET) * BUCKET


def tax(price, exempt):
    return 0 if exempt else min(price * 2 // 100, TAX_CAP)


def iso(us):
    if us is None:
        return None
    import datetime as dt
    return (dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(microseconds=us)).strftime("%Y-%m-%d %H:%M")


def iso_s(us):
    import datetime as dt
    return None if us is None else (dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(microseconds=us)).strftime("%Y-%m-%d %H:%M:%S.%f")


def score(idea, buckets, log=None):
    """idea: dict; buckets: list of (bs_us, hi, hv, lo, lv) for [t0, t0+24h) sorted by bs."""
    say = log.append if log is not None else (lambda *_: None)
    t0, B, S, Q, ex = idea["t0"], idea["B"], idea["S"], idea["Q"], idea["tax_exempt"]

    # Rule 1: buy.
    entry = [b for b in buckets if t0 <= b[0] < t0 + ENTRY and b[3] is not None and b[3] <= B]
    V = sum(b[4] for b in entry)
    bought = min(Q, V // 10)
    say(f"B={B} S={S} Q={Q} tax_exempt={ex} t0={iso(t0)}")
    say(f"entry buckets with avg_low<=B in [t0,t0+4h): {len(entry)}, low_volume sum V={V}; bought=min({Q},{V}//10)={bought}")
    res = dict(filled_qty=bought, fill_completed_at=None, sold_qty=0, forced_qty=0,
               forced_price=None, forced_price_source=None, realised_gp=0, outcome="no_fill",
               vwap_float_floor=None)
    if bought == 0:
        for b in entry:
            say(f"  {iso(b[0])} avg_low={b[3]} low_vol={b[4]}")
        allw = [b for b in buckets if t0 <= b[0] < t0 + ENTRY and b[3] is not None]
        if allw:
            lo = min(allw, key=lambda b: b[3])
            say(f"  (entry window has {len(allw)} buckets with a low trade; lowest avg_low={lo[3]} at {iso(lo[0])}, above B={B})")
        say("outcome no_fill, realised_gp=0")
        return res

    run = 0
    done = None
    for b in entry:
        run += b[4]
        say(f"  {iso(b[0])} avg_low={b[3]} low_vol={b[4]} running={run}")
        if run >= 10 * bought:
            done = b[0] + BUCKET
            break
    assert done is not None
    for b in entry[entry.index(b) + 1:][:4]:
        say(f"  (later qualifying, not needed) {iso(b[0])} avg_low={b[3]} low_vol={b[4]}")
    res["fill_completed_at"] = done
    say(f"buy complete at {iso(done)} (running {run} >= 10*{bought})")

    # Rule 2: sell at the target.
    exitq = [b for b in buckets if done <= b[0] < t0 + HORIZON and b[1] is not None and b[1] >= S]
    HV = sum(b[2] for b in exitq)
    sold = min(bought, HV // 10)
    res["sold_qty"] = sold
    say(f"exit buckets with avg_high>=S in [{iso(done)},t0+24h): {len(exitq)}, high_volume sum={HV}; sold=min({bought},{HV}//10)={sold}")
    for b in exitq[:6]:
        say(f"  {iso(b[0])} avg_high={b[1]} high_vol={b[2]}")
    if len(exitq) > 6:
        say(f"  ... {len(exitq) - 6} more")

    # Rule 3: forced exit.
    forced = bought - sold
    res["forced_qty"] = forced
    F = 0
    if forced > 0:
        last = [b for b in buckets if b[0] >= t0 + HORIZON - HOUR and b[0] < t0 + HORIZON and b[3] is not None]
        if last:
            num = sum(Fraction(b[3]) * b[4] for b in last)
            den = sum(b[4] for b in last)
            F = math.floor(num / den)
            res["forced_price_source"] = "horizon_vwap"
            fnum = 0.0
            for b in last:
                fnum += b[3] * b[4]
            res["vwap_float_floor"] = math.floor(fnum / den)
            say(f"forced={forced}; last-hour low buckets={len(last)}: sum(avg_low*low_vol)={float(num):.6f} / {den} = {float(num / den):.6f} -> F={F}")
            for b in last[:4]:
                say(f"  {iso(b[0])} avg_low={b[3]} low_vol={b[4]}")
            if len(last) > 4:
                say(f"  ... {len(last) - 4} more")
        else:
            prior = [b for b in buckets if b[0] < t0 + HORIZON and b[3] is not None]
            # A filled buy guarantees a non-null low bucket inside [t0, t0+4h), so the
            # latest one before the horizon always lies in the loaded window.
            assert prior, "no instant-sell bucket before horizon"
            lb = prior[-1]
            F = math.floor(lb[3])
            res["forced_price_source"] = "last_trade"
            say(f"forced={forced}; no low trade in [t0+23h,t0+24h); last_trade {iso(lb[0])} avg_low={lb[3]} -> F={F}")
        res["forced_price"] = F

    tS, tF = tax(S, ex), (tax(F, ex) if forced else 0)
    realised = sold * (S - tS) + forced * (F - tF) - bought * B
    res["realised_gp"] = realised
    res["outcome"] = "win" if realised > 0 else ("loss" if realised < 0 else "flat")
    say(f"tax(S)={tS} tax(F)={tF}; realised={sold}*({S}-{tS}) + {forced}*({F}-{tF}) - {bought}*{B} = {realised} -> {res['outcome']}"
        f" (promised net_gp={idea['net_gp']})")
    return res


def main():
    trace = "--trace" in sys.argv
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    p = lambda name: f"'{CACHE / (name + '.parquet')}'"

    # Hour publish time = min(finished_at) over successful publish rows, by interval_end.
    pub = {}
    for ie, fin in con.execute(
        f"select epoch_us(interval_end), epoch_us(finished_at) from {p('ops__task_runs')} "
        "where task = 'publish' and status = 'success'"
    ).fetchall():
        pub[ie] = fin if ie not in pub else min(pub[ie], fin)

    (max_bs,) = con.execute(f"select epoch_us(max(bucket_start)) from {p('silver__prices_5m')}").fetchone()
    data_end = max_bs + BUCKET

    not_flippable = set()
    for line in SEED.read_text().splitlines()[1:]:
        if line.strip():
            not_flippable.add(int(line.split(",", 1)[0]))

    rows = con.execute(
        f"select epoch_us(snapshot_at), item_id, name, idea_rank, buy_price, sell_price, "
        f"feasible_quantity, tax_exempt, net_gp from {p('gold__market_snapshot')} where is_idea"
    ).fetchall()
    ideas = []
    for snap, item, name, rank, B, S, Q, ex, net in rows:
        t0 = ceil_bucket(pub[snap]) if snap in pub else ceil_bucket(snap + AT4_LAG)
        if t0 + HORIZON <= data_end:
            ideas.append(dict(snap=snap, item_id=item, name=name, rank=rank, B=B, S=S, Q=Q,
                              tax_exempt=ex, net_gp=net, t0=t0, published=(snap in pub),
                              not_flippable=item in not_flippable))
    ideas.sort(key=lambda d: (d["snap"], d["item_id"]))
    print(f"idea rows {len(rows)}, scorable {len(ideas)}, data_end {iso(data_end)}, "
          f"hours without publish among scorable: {len({d['snap'] for d in ideas if not d['published']})}")

    rng = random.Random(SAMPLE_SEED)
    sample = rng.sample(ideas, SAMPLE_N)
    keys = {(d["snap"], d["item_id"]) for d in sample}
    for item in FORCED_ITEMS:
        first = next((d for d in ideas if d["item_id"] == item), None)
        if first is None:
            print(f"item {item}: no scorable idea")
        elif (first["snap"], first["item_id"]) in keys:
            print(f"item {item}: first scorable idea already in random sample")
        else:
            sample.append(first)
            keys.add((first["snap"], first["item_id"]))
            print(f"item {item}: added first scorable idea {iso(first['snap'])}")

    con.execute("create temp table samp (k integer, item_id integer, t0 bigint, t1 bigint)")
    con.executemany("insert into samp values (?, ?, ?, ?)",
                    [(k, d["item_id"], d["t0"], d["t0"] + HORIZON) for k, d in enumerate(sample)])
    per = {k: [] for k in range(len(sample))}
    for k, bs, hi, hv, lo, lv in con.execute(
        f"select s.k, epoch_us(x.bucket_start), x.avg_high_price, x.high_volume, x.avg_low_price, x.low_volume "
        f"from {p('silver__prices_5m')} x join samp s on x.item_id = s.item_id "
        f"and epoch_us(x.bucket_start) >= s.t0 and epoch_us(x.bucket_start) < s.t1"
    ).fetchall():
        per[k].append((bs, hi, hv, lo, lv))

    out = []
    for k, d in enumerate(sample):
        bk = sorted(per[k])
        r = score(d, bk)
        out.append((d, r, bk))

    # Self-checks.
    problems = []
    for d, r, _ in out:
        if r["sold_qty"] + r["forced_qty"] != r["filled_qty"] or r["filled_qty"] > d["Q"]:
            problems.append(("qty", d["snap"], d["item_id"]))
        if r["filled_qty"] and not (d["t0"] < r["fill_completed_at"] <= d["t0"] + ENTRY):
            problems.append(("fill_time", d["snap"], d["item_id"]))
        if r["sold_qty"] == d["Q"] and r["realised_gp"] != d["net_gp"]:
            problems.append(("full_sell_vs_net_gp", d["snap"], d["item_id"], r["realised_gp"], d["net_gp"]))
        if r["vwap_float_floor"] is not None and r["vwap_float_floor"] != r["forced_price"]:
            problems.append(("vwap_float_vs_exact", d["snap"], d["item_id"], r["vwap_float_floor"], r["forced_price"]))
    print("self-check problems:", problems or "none")

    from collections import Counter
    print("outcomes:", dict(Counter(r["outcome"] for _, r, _ in out)))
    print("forced sources:", dict(Counter(r["forced_price_source"] for _, r, _ in out if r["forced_qty"])))
    print("rows:", len(out), "realised total:", sum(r["realised_gp"] for _, r, _ in out),
          "promised net_gp total:", sum(d["net_gp"] for d, _, _ in out))
    for item in FORCED_ITEMS:
        for d, r, _ in out:
            if d["item_id"] == item:
                print(f"  {d['name']} {iso(d['snap'])}: t0={iso(d['t0'])} filled={r['filled_qty']} sold={r['sold_qty']} "
                      f"forced={r['forced_qty']} F={r['forced_price']} realised={r['realised_gp']} net_gp={d['net_gp']} {r['outcome']}")

    ts = pa.timestamp("us", tz="UTC")
    cols = {
        "snapshot_at": pa.array([d["snap"] for d, _, _ in out], ts),
        "item_id": pa.array([d["item_id"] for d, _, _ in out], pa.int64()),
        "t0": pa.array([d["t0"] for d, _, _ in out], ts),
        "filled_qty": pa.array([r["filled_qty"] for _, r, _ in out], pa.int64()),
        "fill_completed_at": pa.array([r["fill_completed_at"] for _, r, _ in out], ts),
        "sold_qty": pa.array([r["sold_qty"] for _, r, _ in out], pa.int64()),
        "forced_qty": pa.array([r["forced_qty"] for _, r, _ in out], pa.int64()),
        "forced_price": pa.array([r["forced_price"] for _, r, _ in out], pa.int64()),
        "forced_price_source": pa.array([r["forced_price_source"] for _, r, _ in out], pa.string()),
        "realised_gp": pa.array([r["realised_gp"] for _, r, _ in out], pa.int64()),
        "outcome": pa.array([r["outcome"] for _, r, _ in out], pa.string()),
    }
    pq.write_table(pa.table(cols), OUT)
    print("wrote", OUT, len(out), "rows")

    if trace:
        def nbuckets(c):
            d, r, bk = c
            return sum(1 for b in bk if d["t0"] <= b[0] < d["t0"] + ENTRY and b[3] is not None and b[3] <= d["B"])
        for label, pred in [
            ("WIN", lambda d, r: r["outcome"] == "win"),
            ("LOSS with forced exit", lambda d, r: r["outcome"] == "loss" and r["forced_qty"] > 0),
            ("NO_FILL", lambda d, r: r["outcome"] == "no_fill"),
        ]:
            cands = [(d, r, bk) for d, r, bk in out if pred(d, r)]
            if not cands:
                print(f"\n=== {label}: none in sample"); continue
            d, r, bk = min(cands, key=nbuckets)
            log = []
            score(d, bk, log)
            print(f"\n=== {label}: {d['name']} (item {d['item_id']}) snapshot {iso(d['snap'])} rank {d['rank']}"
                  f" publish {iso_s(pub.get(d['snap']))}")
            print("\n".join(log))


if __name__ == "__main__":
    main()
