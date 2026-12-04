#!/usr/bin/env python3
"""Protocol v5 pre-freeze check (retrospective, no observed data): R3, run without think time in one slot,
must agree with the frozen R2 on every old catalogue block (declared sessions): per cell within 0.01 in stale
share and P(db), and within 0.5% in latency. Output: results/r1/r3_regress.json"""
import collections, json, os, sys

import modelR3
from predict_runR2 import M
from modelR2 import layer_cfg as l2, simulate as r2, stale_fraction
from writeproc import p0_factory

here = os.path.dirname(os.path.abspath(__file__))
BLOCKS = sys.argv[1:] or ["revT", "revR", "revB2T", "revB2R", "revHT", "revHR", "revCCT", "revCCR"]
N_REP = int(os.environ.get("N_REP", "500"))
out = {}
for tag in BLOCKS:
    cells = collections.defaultdict(list)
    for l in open(os.path.join(here, "results", f"{tag}-runs.jsonl")):
        r = json.loads(l); crtt = r["tcpPre"]["client_web"]
        fit = lambda tab: (lambda m, a, o: tab[f"{m}|{a}|{o}"]["a"] + tab[f"{m}|{a}|{o}"]["b"] * crtt)
        gap, lat = fit(M["gap"]), fit(M["lat"]); d = r["dbDelayMs"] / 1000; p0 = p0_factory(r["proc"], r["pages"])
        v2 = r2(r["users"], gap, lat, l2(r), crtt / 1000, d, p0)
        v3 = modelR3.simulate(r["users"], gap, lat, modelR3.layer_cfg(r), crtt / 1000, d, r["proc"], r["pages"], n_rep=N_REP, seed=r["seed"])
        n = len(v3); m = lambda xs: sum(xs) / len(xs)
        key = r["cellName"] + (f"|{r['proc']['kind']}" if r["proc"].get("kind") != "poisson" else "")
        cells[key].append((stale_fraction(v2, p0), m([x["stale"] for x in v3]), m([x[2]["db"] for x in v2]), m([x["dist"]["db"] for x in v3]),
                           m([x[1] for x in v2]), m([x["lat"] for x in v3])))
    rows = {c: [sum(x[i] for x in xs) / len(xs) for i in range(6)] for c, xs in cells.items()}
    ds = {c: abs(v[0] - v[1]) for c, v in rows.items()}; dp = {c: abs(v[2] - v[3]) for c, v in rows.items()}
    dl = {c: 100 * abs(v[5] / v[4] - 1) for c, v in rows.items()}
    ok = max(ds.values()) <= 0.01 and max(dp.values()) <= 0.01 and max(dl.values()) <= 0.5
    out[tag] = {"cells": rows, "max_d_stale": max(ds.values()), "worst": max(ds, key=ds.get), "max_d_pdb": max(dp.values()),
                "max_d_lat_pct": max(dl.values()), "pass": ok}
    print(f"{tag:7} {'PASS' if ok else 'FAIL'}  max |d stale| {max(ds.values()):.4f} ({max(ds, key=ds.get)})  max |d P(db)| {max(dp.values()):.4f}  max |d lat| {max(dl.values()):.2f}%", flush=True)
json.dump({"n_rep": N_REP, "blocks": out}, open(os.path.join(here, "results", "r1", "r3_regress.json"), "w"), indent=1)
