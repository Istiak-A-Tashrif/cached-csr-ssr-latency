"""Retrospective (not pre-registered) analyses of the scored v5 blocks.
1. Navigation latency by the idle time before the action (the think time after the user's previous
   view): observed mean vs the frozen per-(cell, action) prediction, for idle < 5 s and >= 5 s, and
   SSR navigation latency in 0.25 s bins of idle time between 4 and 6.5 s.
2. Baseline decisions summarized from the frozen evaluations (counts of point-estimate and confirmed
   violations, mean and worst regret over feasible decisions).
usage: python3 r1_v5_idle.py  -> results/r1/v5_idle.json"""
import collections, json, statistics as st
import v5lib
out = {}
for tag in ("v5T", "v5R"):
    ev = json.load(open(f"results/revision/{tag}-evaluation.json"))
    pred = {k: v[1] for k, v in ev["latency"].items()}
    runs = {r["runId"]: r for r in v5lib.jl(f"{tag}-runs.jsonl")}
    recs = collections.defaultdict(dict)
    for v in v5lib.jl(f"{tag}.jsonl"):
        if "error" not in v: recs[v["runId"]][(v["user"], v["step"])] = v
    g, bins = collections.defaultdict(list), collections.defaultdict(list)
    for rid, d in recs.items():
        cell = runs[rid]["cellName"]
        for (u, s), v in d.items():
            if v["action"] == "initial" or s == 0: continue
            prev = d.get((u, s - 1))
            if prev is None or prev.get("thinkMs") is None: continue
            idle = prev["thinkMs"] / 1000; p = pred[f"{cell}|nav"]
            g[(v["mode"], "short" if idle < 5 else "long")].append((v["latencyMs"], p))
            g[("all", "short" if idle < 5 else "long")].append((v["latencyMs"], p))
            if v["mode"] == "ssr" and 4 <= idle < 6.5: bins[f"{int(idle * 4) / 4:.2f}"].append(v["latencyMs"])
    blk = {"rtt": runs[next(iter(runs))]["rtt"], "idle": {}, "ssr_bins": {b: st.mean(x) for b, x in sorted(bins.items())}}
    for (m, b), xs in sorted(g.items()):
        o = st.mean(x for x, _ in xs); p = st.mean(y for _, y in xs)
        blk["idle"][f"{m}|{b}"] = {"n": len(xs), "obs": o, "pred": p, "err_pct": 100 * (o - p) / p}
        print(f"{tag} {m:3s} idle {b:5s} n={len(xs):5d} obs {o:6.1f} pred {p:6.1f} err {100 * (o - p) / p:+5.1f}%")
    print(tag, "SSR nav by idle:", " ".join(f"{b}:{v:.0f}" for b, v in blk["ssr_bins"].items()))
    base = {}
    for row in ev["selection"].values():
        for m, r in row.items():
            if not isinstance(r, dict) or "pick" not in r: continue
            a = base.setdefault(m, {"n": 0, "abstain": 0, "viol": 0, "confirmed": 0, "regrets": []})
            a["n"] += 1
            if r["pick"] is None: a["abstain"] += 1
            elif r["violation"]: a["viol"] += 1; a["confirmed"] += bool(r["confirmed_violation"])
            elif r.get("regret") is not None: a["regrets"].append(r["regret"])
    for m, a in base.items():
        rg = a.pop("regrets"); a["regret_mean"] = 100 * st.mean(rg) if rg else None; a["regret_worst"] = 100 * max(rg) if rg else None
        print(tag, m, a)
    blk["baselines"] = base
    out[tag] = blk
json.dump(out, open("results/r1/v5_idle.json", "w"), indent=1)
