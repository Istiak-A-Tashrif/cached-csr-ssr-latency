#!/usr/bin/env python3
"""Revision R1, item 4 (retrospective, model vs simulator; no observed data are scored here).
For every run of the catalogue selection blocks: the frozen modelR2 prediction from the run's declared
sessions vs the event-level simulator (eventsim.py) with the same sessions, calibration, RTT probe, d and
write process. Reports per cell (mean over the block's runs) the difference in stale share and P(db),
and the simulator's run-to-run sampling SD of the stale share.
Output: results/r1/eventsim.json and a text summary on stdout."""
import collections, json, os, sys

from modelR2 import layer_cfg, simulate as r2_simulate, stale_fraction
from writeproc import p0_factory
import eventsim

here = os.path.dirname(os.path.abspath(__file__))
M = json.load(open(os.path.join(here, "results", "modelR2.frozen.json")))
BLOCKS = sys.argv[1:] or ["revT", "revR", "revB2T", "revB2R", "revHT", "revHR", "revCCT", "revCCR"]
N_REP = int(os.environ.get("N_REP", "200"))


def runs_of(tag):
    return [json.loads(l) for l in open(os.path.join(here, "results", f"{tag}-runs.jsonl")) if l.strip()]


def compare(run, n_rep=N_REP, cfg=None):
    crtt = run["tcpPre"]["client_web"]
    fit = lambda tab: (lambda m, a, o: tab[f"{m}|{a}|{o}"]["a"] + tab[f"{m}|{a}|{o}"]["b"] * crtt)
    gap, lat = fit(M["gap"]), fit(M["lat"])
    cfg = cfg or layer_cfg(run); d = run["dbDelayMs"] / 1000; p0 = p0_factory(run["proc"], run["pages"])
    v = r2_simulate(run["users"], gap, lat, cfg, crtt / 1000, d, p0)
    n = len(v)
    m_stale = stale_fraction(v, p0); m_pdb = sum(x[2]["db"] for x in v) / n; m_lat = sum(x[1] for x in v) / n
    st, lt, pdb, shares = eventsim.simulate(run["users"], gap, lat, cfg, crtt / 1000, d, run["proc"], run["pages"],
                                            n_rep=n_rep, seed=run["seed"] * 7919 + 13)
    mean = lambda xs: sum(xs) / len(xs)
    sd = (sum((s - mean(shares)) ** 2 for s in shares) / (len(shares) - 1)) ** 0.5
    return {"model_stale": m_stale, "sim_stale": mean(st), "model_pdb": m_pdb, "sim_pdb": mean(pdb),
            "model_lat_ms": 1000 * m_lat, "sim_lat_ms": 1000 * mean(lt), "sim_sd": sd}


def main():
    out = {}
    for tag in BLOCKS:
        cells = collections.defaultdict(list)
        for r in runs_of(tag):
            key = r["cellName"] + (f"|{r['proc']['kind']}" if r["proc"].get("kind") != "poisson" else "")
            cells[key].append(compare(r))
        rows = {}
        for c, rs in sorted(cells.items()):
            mean = lambda k: sum(x[k] for x in rs) / len(rs)
            rows[c] = {k: mean(k) for k in rs[0]}
            rows[c]["d_stale"] = rows[c]["model_stale"] - rows[c]["sim_stale"]
            rows[c]["d_pdb"] = rows[c]["model_pdb"] - rows[c]["sim_pdb"]
            rows[c]["d_lat_pct"] = 100 * (rows[c]["model_lat_ms"] / rows[c]["sim_lat_ms"] - 1)
        ds = [abs(r["d_stale"]) for r in rows.values()]; dp = [abs(r["d_pdb"]) for r in rows.values()]
        dl = [abs(r["d_lat_pct"]) for r in rows.values()]
        worst = max(rows, key=lambda c: abs(rows[c]["d_stale"]))
        out[tag] = {"cells": rows, "mean_abs_d_stale": sum(ds) / len(ds), "max_abs_d_stale": max(ds), "worst_cell": worst,
                    "mean_abs_d_pdb": sum(dp) / len(dp), "max_abs_d_pdb": max(dp), "max_abs_d_lat_pct": max(dl)}
        print(f"{tag:7} cells {len(rows):3}  |d stale| mean {out[tag]['mean_abs_d_stale']:.4f} max {max(ds):.4f} ({worst})"
              f"  |d P(db)| mean {out[tag]['mean_abs_d_pdb']:.4f} max {max(dp):.4f}  |d lat| max {max(dl):.2f}%", flush=True)
    os.makedirs(os.path.join(here, "results", "r1"), exist_ok=True)
    name = os.environ.get("OUT", "eventsim.json")
    json.dump({"n_rep": N_REP, "blocks": out}, open(os.path.join(here, "results", "r1", name), "w"), indent=1)


if __name__ == "__main__":
    main()
