#!/usr/bin/env python3
"""Revision R1, item 4b (model vs simulator; no observed data). Two checks reviewers asked for:
 (a) small stacked examples (reviewer 2): frozen R2 vs the event-level simulator on short sessions over two
     pages, for every stack R2 was used on;
 (b) the stack R2 never saw (reviewer 1): framework push invalidation above a Redis TTL cache. R2 treats a
     framework-push miss as a fresh database read; the simulator's general rule reads through Redis, whose
     TTL entry may be stale. The gap shows what R2 would have got wrong had this stack been a candidate.
Conditions: revT's (RTT 150 ms, d 50 ms, 2.5 writes/s over 8 pages, 16 users x 12 actions, Zipf 1.0).
Output: results/r1/mixed.json"""
import json, os, random

from predict_runR2 import M, sample_sessions
from modelR2 import layer_cfg, simulate as r2, stale_fraction
from writeproc import p0_factory
import eventsim

here = os.path.dirname(os.path.abspath(__file__))


def both(sessions, mode, fe, rp, S, T, rtt=150, d=50, lam=2.5, pages=8, n_rep=4000, seed=1):
    run = {"mode": mode, "fe": fe, "rp": rp, "S": S, "T": T}
    cfg = layer_cfg(run); fit = lambda tab: (lambda m, a, o: tab[f"{m}|{a}|{o}"]["a"] + tab[f"{m}|{a}|{o}"]["b"] * rtt)
    gap, lat = fit(M["gap"]), fit(M["lat"]); proc = {"kind": "poisson", "lam": lam}; p0 = p0_factory(proc, pages)
    v = r2(sessions, gap, lat, cfg, rtt / 1000, d / 1000, p0)
    st, lt, pdb, _ = eventsim.simulate(sessions, gap, lat, cfg, rtt / 1000, d / 1000, proc, pages, n_rep=n_rep, seed=seed)
    n = len(v)
    return {"r2_stale": stale_fraction(v, p0), "sim_stale": sum(st) / n,
            "r2_pdb": sum(x[2]["db"] for x in v) / n, "sim_pdb": sum(pdb) / n,
            "r2_lat_ms": 1000 * sum(x[1] for x in v) / n, "sim_lat_ms": 1000 * sum(lt) / n}


def main():
    out = {"small": {}, "mixed": {}}
    small = [[1, 2, 1, 2, 1, 2], [2, 1, 2, 1, 2, 1]]           # two users, two pages, alternating revisits
    stacks = [("csr", "ttl", "ttl", 2, 2), ("csr", "ttl", "push", 2, 3600), ("csr", False, "ttl", 3600, 2),
              ("ssr", "ttl", "ttl", 2, 2), ("ssr", "ttl", "push", 2, 3600), ("ssr", False, "ttl", 3600, 2),
              ("ssr", "push", "push", 3600, 3600)]
    print("(a) small stacked example: 2 users x 6 actions over 2 pages, 2.5 writes/s over 2 pages")
    for st in stacks:
        r = both(small, *st, pages=2, n_rep=20000)
        out["small"]["-".join(map(str, st))] = r
        print(f"   {'-'.join(map(str, st)):24} stale R2 {r['r2_stale']:.4f} sim {r['sim_stale']:.4f}   P(db) R2 {r['r2_pdb']:.4f} sim {r['sim_pdb']:.4f}")
    print("(b) framework push over Redis TTL (never a candidate; R2's rule assumes a fresh refill)")
    rng = random.Random(5)
    sess = sample_sessions(16, 12, 8, 1.0, rng.randrange(1 << 30))
    for T in (1, 5, 20, 60):
        for d in (50, 0):
            r = both(sess, "ssr", "push", "ttl", 3600, T, d=d)
            out["mixed"][f"T{T}|d{d}"] = r
            print(f"   ssr fe-push / redis-ttl T={T:2}s d={d:2}ms: stale R2 {r['r2_stale']:.3f} sim {r['sim_stale']:.3f}"
                  f"  P(db) R2 {r['r2_pdb']:.3f} sim {r['sim_pdb']:.3f}  latency R2 {r['r2_lat_ms']:.1f} sim {r['sim_lat_ms']:.1f} ms")
    json.dump(out, open(os.path.join(here, "results", "r1", "mixed.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
