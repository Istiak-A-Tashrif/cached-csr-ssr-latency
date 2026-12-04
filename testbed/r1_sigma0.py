#!/usr/bin/env python3
"""Revision R1, item 12 (retrospective; frozen predictions and observations only, no criterion is changed).
Reviewer 1: near the threshold, is the selectors' regret (5.8%, 7.1%) caused by poor prediction, or by
run-to-run write noise and the coarse TTL steps? For the four near-threshold blocks (revHT, revHR, revCCT,
revCCR) and the frozen limits, compare the selectors
  point            S^(x) <= eps
  margin 0.05      S^(x) + 0.05 <= eps                       (protocol v3)
  derived, sd_m    S^(x) + z sqrt(sd_s(x)^2 + sd_m^2) <= eps (protocol v4, sd_m = 0.0084)
  derived, sd_m=0  S^(x) + z sd_s(x) <= eps                  (a predictor with no model error)
with sd_s(x) the frozen per-candidate sampling SD (v4 manifests; for revHT/revHR the same derivation,
results/revision/cc-derivation.json). For the point selector's choices it also reports the probability that
the realized block share exceeds the limit if the prediction were exactly the expectation,
Phi((S^ - eps) / sd_s), and, per decision, the latency step between the point choice and the margin choice.
Output: results/r1/sigma0.json and a text summary."""
import collections, json, math, os

from decision_baselines import load_views, cell

here = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(here, "results")
Z = 1.6448536269514715
SDM = 0.00844221302331178
Phi = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))


def main():
    der = json.load(open(os.path.join(R, "revision", "cc-derivation.json")))
    sd_dev = {(c["block"], c["cell"]): c["sd_s"] for c in der["cells"]}
    preds = {}
    for l in open(os.path.join(R, "predictionsR2.jsonl")):
        p = json.loads(l); preds[p["runId"]] = p
    report, allrows = {}, []
    for tag in ("revHT", "revHR", "revCCT", "revCCR"):
        man = json.load(open(os.path.join(here, "protocol", f"{tag}.json")))
        runs, views = load_views("", "cat", tag)
        per = collections.defaultdict(list)
        for rid, vs in views.items():
            per[cell(runs[rid])].append((sum(v["lat"] for v in vs) / len(vs), sum(v["stale"] for v in vs) / len(vs),
                                         preds[rid]["lat"], preds[rid]["stale"]))
        mean = lambda xs: sum(xs) / len(xs)
        obs = {c: (mean([x[0] for x in xs]), mean([x[1] for x in xs])) for c, xs in per.items()}
        prd = {c: (mean([x[2] for x in xs]), mean([x[3] for x in xs])) for c, xs in per.items()}
        sd = {c: (man["cc"]["sd_s"][c] if "cc" in man else sd_dev[(tag, c)]) for c in obs}
        sel = {"point": lambda c: 0.0, "margin0.05": lambda c: 0.05,
               "derived": lambda c: Z * math.sqrt(sd[c] ** 2 + SDM ** 2), "derived_sdm0": lambda c: Z * sd[c]}
        rows = []
        for setname, eps_list in man["eps"].items():
            cs = [c for c in obs if setname == "all" or "push" not in c]
            for eps in eps_list:
                feas = [c for c in cs if obs[c][1] <= eps]
                best = min(feas, key=lambda c: obs[c][0]) if feas else None
                row = {"set": setname, "eps": eps, "oracle": best}
                for name, m in sel.items():
                    ok = [c for c in cs if prd[c][1] + m(c) <= eps]
                    pick = min(ok, key=lambda c: prd[c][0]) if ok else None
                    if pick is None: row[name] = {"abstain": True}; continue
                    l, s = obs[pick]
                    row[name] = {"pick": pick, "violation": s > eps,
                                 "regret": None if s > eps or best is None else 100 * (l - obs[best][0]) / obs[best][0],
                                 "p_exceed_if_exact": Phi((prd[pick][1] - eps) / sd[pick])}
                if not row["point"].get("abstain") and not row["derived_sdm0"].get("abstain"):
                    row["step_ms"] = obs[row["derived_sdm0"]["pick"]][0] - obs[row["point"]["pick"]][0]
                rows.append(row)
        summ = {}
        for name in sel:
            rs = [r[name] for r in rows]; chosen = [r for r in rs if not r.get("abstain")]
            reg = [r["regret"] for r in chosen if r["regret"] is not None]
            summ[name] = {"decisions": len(rs), "abstain": len(rs) - len(chosen), "violations": sum(r["violation"] for r in chosen),
                          "mean_regret": mean(reg) if reg else None, "worst_regret": max(reg) if reg else None,
                          "same_as_derived": sum(1 for r in rows if not r[name].get("abstain") and not r["derived"].get("abstain")
                                                 and r[name]["pick"] == r["derived"]["pick"])}
        pe = [r["point"]["p_exceed_if_exact"] for r in rows if not r["point"].get("abstain")]
        report[tag] = {"selectors": summ, "decisions": rows, "point_mean_p_exceed_if_exact": mean(pe),
                       "sd_s_range": [min(sd.values()), max(sd.values())],
                       "margin_derived_sdm0_range": [Z * min(sd.values()), Z * max(sd.values())]}
        allrows += rows
        print(f"{tag}: sd_s {min(sd.values()):.3f}-{max(sd.values()):.3f}  (z*sd_s {Z * min(sd.values()):.3f}-{Z * max(sd.values()):.3f})")
        for name, s in summ.items():
            mr = "n/a" if s["mean_regret"] is None else f"{s['mean_regret']:.2f}%"
            wr = "n/a" if s["worst_regret"] is None else f"{s['worst_regret']:.2f}%"
            print(f"   {name:13} viol {s['violations']}/{s['decisions'] - s['abstain']}  abstain {s['abstain']}  regret mean {mr} worst {wr}"
                  f"  same pick as v4 {s['same_as_derived']}/{s['decisions']}")
        print(f"   point choices: mean P(realized > eps | prediction exact) = {mean(pe):.2f}")
    json.dump(report, open(os.path.join(R, "r1", "sigma0.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
