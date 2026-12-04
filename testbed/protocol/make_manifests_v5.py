#!/usr/bin/env python3
"""Protocol v5 (TWEB revision R1): manifests for every block, written BEFORE any run.

Blocks (seeds 1100-1299, none used before; the highest earlier seed is 1020):
  calibV5   calibration without writes for model R3: 9 structures x RTT {50, 250} x seeds {1100, 1101};
            S = R = 3 s, T = 6 s (as calibW); think time mean 300 ms; one slot; Zipf 0.6
  v5Dev     pipeline check only (never scored as a test): 6 cells x seed 1120 at RTT 100, d 25, 1.8 writes/s,
            Zipf 0.7, think 2 s, 4 slots
  v5PilotT  one run per candidate at the test condition (seed 1121): the live-tuning baseline
  v5PilotR  one run per candidate at the replication condition (seed 1122)
  v5T       test:        RTT 130 ms, d 35 ms, Poisson 2.0 writes/s, Zipf 0.9, think mean 3 s, 4 slots; seeds 1130-1133
  v5R       replication: RTT 70 ms,  d 20 ms, Poisson 1.4 writes/s, Zipf 0.5, think mean 4.5 s, 4 slots; seeds 1170-1173
Every run: 16 users x 12 actions over 8 pages of 25 products; slots start 750 ms apart.

Candidates (30), covering all 15 layer combinations (CSR: browser {off, ttl} x Redis {off, ttl, push};
SSR: framework {off, ttl, push} x Redis {off, ttl, push}), with TTLs that expire within a session and
asymmetric pairs; S = 0 with Redis off is TanStack Query's default (staleTime 0); SSR off/off is the Next.js 16
default for fetch (uncached unless opted in); SSR R = T = 60 s is the long-TTL baseline of the earlier blocks.
usage: python3 protocol/make_manifests_v5.py"""
import json, os

here = os.path.dirname(os.path.abspath(__file__))
X = 3600   # placeholder TTL for a layer that is off or push-invalidated


def cand():
    c = []
    add = lambda mode, fe, rp, S=X, R=X, T=X: c.append({"mode": mode, "fe": fe, "rp": rp, "S": S, "R": R, "T": T})
    # no TTL
    add("csr", False, False); add("ssr", False, False); add("ssr", "push", "push"); add("csr", False, "push")
    add("ssr", False, "push"); add("ssr", "push", False)
    # TanStack default: staleTime 0, no Redis
    add("csr", "ttl", False, S=0)
    # one TTL layer
    for v in (2, 10): add("csr", "ttl", False, S=v); add("ssr", "ttl", False, R=v)
    for v in (10, 60): add("csr", False, "ttl", T=v); add("ssr", False, "ttl", T=v)
    # two layers, including asymmetric pairs
    for up, T in ((2, 10), (10, 10), (2, 60), (10, 60)):
        add("csr", "ttl", "ttl", S=up, T=T); add("ssr", "ttl", "ttl", R=up, T=T)
    for v in (2, 10): add("csr", "ttl", "push", S=v); add("ssr", "ttl", "push", R=v)
    for T in (10, 60): add("ssr", "push", "ttl", T=T)          # framework push over a Redis TTL cache
    add("ssr", "ttl", "ttl", R=60, T=60)                          # long-TTL baseline
    return c


def name(x, alpha):
    n = f"{x['mode']}-fe{x['fe'] or 'off'}-rd{x['rp'] or 'off'}"
    if x["fe"] == "ttl": n += f"-{'S' if x['mode'] == 'csr' else 'R'}{x['S'] if x['mode'] == 'csr' else x['R']}"
    if x["rp"] == "ttl": n += f"-T{x['T']}"
    return n + f"-a{alpha}"


def runs(tag, cands, seeds, cond, alpha):
    out = []
    for seed in seeds:
        for j, x in enumerate(cands):
            r = {"seed": seed, "rtt": cond["rtt"], **x, "alpha": alpha, "d": cond["d"], "proc": cond["proc"],
                 "thinkMs": cond["think"], "slots": cond["slots"], "slotStagger": 750}
            r["cellName"] = name(x, alpha)
            r["runId"] = f"{tag}-s{seed}-r{cond['rtt']}-{r['cellName']}"
            r["wseed"] = seed * 1009 + j
            out.append(r)
    return out


def shuffle(xs, seed):
    import random
    xs = list(xs); random.Random(seed).shuffle(xs); return xs


def main():
    C = cand(); assert len(C) == 30 and len({name(x, 0) for x in C}) == 30
    structs = {(x["mode"], x["fe"], x["rp"]) for x in C}; assert len(structs) == 15, len(structs)
    EPS = {"all": [0.05, 0.10, 0.25, 0.50], "ttl_only": [0.05, 0.10, 0.25, 0.50]}
    test = {"rtt": 130, "d": 35, "proc": {"kind": "poisson", "lam": 2.0}, "think": 3000, "slots": 4}
    rep = {"rtt": 70, "d": 20, "proc": {"kind": "poisson", "lam": 1.4}, "think": 4500, "slots": 4}
    dev = {"rtt": 100, "d": 25, "proc": {"kind": "poisson", "lam": 1.8}, "think": 2000, "slots": 4}
    common = {"pages": 8, "users": 16, "sessionLen": 12, "predictor": "predict_runR3.py"}
    cal_structs = [("csr", "ttl", "ttl"), ("csr", "ttl", "push"), ("csr", False, "ttl"), ("csr", False, False),
                   ("ssr", "ttl", "ttl"), ("ssr", "ttl", "push"), ("ssr", "push", "push"), ("ssr", False, "ttl"), ("ssr", False, False)]
    cal = []
    for seed in (1100, 1101):
        for rtt in (50, 250):
            for j, (mode, fe, rp) in enumerate(cal_structs):
                x = {"mode": mode, "fe": fe, "rp": rp, "S": 3, "R": 3, "T": 6}
                r = {"seed": seed, "rtt": rtt, **x, "alpha": 0.6, "d": 0, "proc": {}, "thinkMs": 300, "slots": 1, "slotStagger": 0}
                r["cellName"] = f"{mode}-fe{fe or 'off'}-rd{rp or 'off'}"
                r["runId"] = f"calibV5-s{seed}-r{rtt}-{r['cellName']}"; r["wseed"] = 0
                cal.append(r)
    devc = [x for x in C if name(x, 0) in {name(y, 0) for y in (C[2], C[6], C[13], C[18], C[26], C[29])}]
    blocks = {
        "calibV5": {**common, "calibration": True, "runs": shuffle(cal, 1100)},
        "v5Dev": {**common, "dev": True, "rtt": dev["rtt"], "d": dev["d"], "eps": EPS, "runs": shuffle(runs("v5Dev", devc, [1120], dev, 0.7), 1120)},
        "v5PilotT": {**common, "pilot": True, "rtt": test["rtt"], "d": test["d"], "runs": shuffle(runs("v5PilotT", C, [1121], test, 0.9), 1121)},
        "v5PilotR": {**common, "pilot": True, "rtt": rep["rtt"], "d": rep["d"], "runs": shuffle(runs("v5PilotR", C, [1122], rep, 0.5), 1122)},
        "v5T": {**common, "rtt": test["rtt"], "d": test["d"], "eps": EPS, "pilotTag": "v5PilotT",
                "runs": shuffle(runs("v5T", C, [1130, 1131, 1132, 1133], test, 0.9), 1130)},
        "v5R": {**common, "rtt": rep["rtt"], "d": rep["d"], "eps": EPS, "pilotTag": "v5PilotR",
                "runs": shuffle(runs("v5R", C, [1170, 1171, 1172, 1173], rep, 0.5), 1170)},
    }
    seeds = [r["seed"] for b in blocks.values() for r in b["runs"]]
    assert all(1100 <= s <= 1299 for s in seeds)
    for tag, b in blocks.items():
        b["tag"] = tag
        json.dump(b, open(os.path.join(here, f"{tag}.json"), "w"), indent=1)
        print(f"{tag}: {len(b['runs'])} runs")


if __name__ == "__main__":
    main()
