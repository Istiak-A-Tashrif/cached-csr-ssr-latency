#!/usr/bin/env python3
"""Revision R1, item 11 (model-only; no observed outcomes). Reviewer 1: tying every active TTL of a candidate
to one tau (S = T or R = T) may starve downstream tiers; asymmetric pairs cost milliseconds to search offline.
With the frozen R2 (distribution-only, as in its prospective use), at the conditions of the two 27-candidate
catalogue blocks (revT: RTT 150 ms, d 50 ms, 2.5 writes/s; revR: RTT 80 ms, d 15 ms, 1.5 writes/s; 16 users x
12 actions over 8 pages; Zipf alpha 0.6 and 1.0), predict latency and stale share for
  tied        S = T or R = T in {1, 5, 20, 60} s      (the grid that was run)
  asymmetric  upper TTL in {0.5, 1, 2, 5, 10, 20, 60} x Redis TTL in {1, 2, 5, 10, 20, 60, 120} s
for the CSR browser/Redis and SSR framework/Redis TTL stacks, plus the non-TTL candidates of the run grid, and
compare the best predicted latency under each staleness limit. Output: results/r1/asym.json"""
import itertools, json, os

from predict_runR2 import predict, sample_sessions, K

here = os.path.dirname(os.path.abspath(__file__))
CONDS = {"revT": {"rtt": 150, "d": 50, "lam": 2.5}, "revR": {"rtt": 80, "d": 15, "lam": 1.5}}
EPS = (0.05, 0.10, 0.25, 0.50)
UPPER = (0.5, 1, 2, 5, 10, 20, 60); LOWER = (1, 2, 5, 10, 20, 60, 120)


def run_of(cond, alpha, mode, fe, rp, S, T):
    return {"mode": mode, "fe": fe, "rp": rp, "S": S, "T": T, "alpha": alpha, "pages": 8, "seed": 4242,
            "tcpPre": {"client_web": cond["rtt"]}, "dbDelayMs": cond["d"], "proc": {"kind": "poisson", "lam": cond["lam"]},
            "users": [[1] * 12] * 16}


def pred(cond, alpha, *pol):
    r = run_of(cond, alpha, *pol)
    sl = [sample_sessions(16, 12, 8, alpha, 9_000_011 * (k + 1) + 4242) for k in range(K)]
    s, l, _ = predict(r, sl)
    return l, s


def main():
    out = {}
    for tag, cond in CONDS.items():
        for alpha in (0.6, 1.0):
            base, tied, asym = {}, {}, {}
            for mode, fe, rp in (("csr", False, False), ("ssr", False, False), ("ssr", "push", "push")):
                base[f"{mode}-{fe or 'off'}-{rp or 'off'}"] = pred(cond, alpha, mode, fe, rp, 3600, 3600)
            for tau in (1, 5, 20, 60):
                for mode, fe, rp in (("csr", False, "ttl"), ("ssr", False, "ttl"), ("csr", "ttl", "push"), ("ssr", "ttl", "push"),
                                     ("csr", "ttl", "ttl"), ("ssr", "ttl", "ttl")):
                    tied[f"{mode}-{fe or 'off'}-{rp}-{tau}"] = pred(cond, alpha, mode, fe, rp, tau if fe else 3600, tau if rp == "ttl" else 3600)
            for mode in ("csr", "ssr"):
                for S, T in itertools.product(UPPER, LOWER):
                    asym[f"{mode}-ttl-ttl-S{S}-T{T}"] = pred(cond, alpha, mode, "ttl", "ttl", S, T)
                for S in UPPER:
                    asym[f"{mode}-ttl-push-S{S}"] = pred(cond, alpha, mode, "ttl", "push", S, 3600)
                for T in LOWER:
                    asym[f"{mode}-off-ttl-T{T}"] = pred(cond, alpha, mode, False, "ttl", 3600, T)
            grid_run = {**base, **tied}; grid_wide = {**base, **tied, **asym}
            rows = {}
            ttl_only = lambda g: {k: v for k, v in g.items() if "push" not in k}
            for subset, f in (("all", lambda g: g), ("ttl_only", ttl_only)):
                for eps in EPS:
                    best = lambda g: min(((v[0], k) for k, v in g.items() if v[1] <= eps), default=(None, None))
                    (lr, kr), (lw, kw) = best(f(grid_run)), best(f(grid_wide))
                    rows[f"{subset}|{eps}"] = {"run_grid": [kr, lr], "wide_grid": [kw, lw],
                                               "gain_pct": None if lr is None or lw is None else 100 * (lr - lw) / lr}
                    print(f"{tag} a{alpha} {subset:8} eps {eps:.2f}: run grid {kr} {lr:.1f} ms -> wide grid {kw} {lw:.1f} ms "
                          f"({rows[f'{subset}|{eps}']['gain_pct']:.1f}% faster)" if lr and lw else f"{tag} a{alpha} {subset} eps {eps}: {kr} / {kw}")
            out[f"{tag}|a{alpha}"] = {"best": rows, "predictions": {k: list(v) for k, v in grid_wide.items()}}
    os.makedirs(os.path.join(here, "results", "r1"), exist_ok=True)
    json.dump(out, open(os.path.join(here, "results", "r1", "asym.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
