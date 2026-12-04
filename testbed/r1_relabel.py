#!/usr/bin/env python3
"""Revision R1 (retrospective): CSR views that SHOWED browser-cached data while TanStack refetched in the
background were labelled by the evaluators with the refetch's API outcome (Redis hit / DB) instead of the
browser cache. Only revT (165 views) and cdT (62) have such views. This recomputes the multiclass Brier score
of those blocks with the corrected label (tq_hit); every other view keeps its label.
Output: results/r1/relabel.json"""
import json, os

here = os.path.dirname(os.path.abspath(__file__)); R = os.path.join(here, "results")
CLS = ("tq_hit", "next_hit", "redis_hit", "db")
api_rid = {}
for l in open(os.path.join(R, "api.jsonl")):
    x = json.loads(l)
    if x.get("reqId"): api_rid[x["reqId"]] = x
out = {}
for tag, pf in (("revT", "predictionsR.jsonl"), ("cdT", "predictionsRC.jsonl")):
    runs = {json.loads(l)["runId"] for l in open(os.path.join(R, f"{tag}-runs.jsonl"))}
    preds = {}
    for l in open(os.path.join(R, pf)):
        p = json.loads(l)
        if p["runId"] in runs: preds[p["runId"]] = {(x["user"], x["step"]): x["dist"] for x in p["views"]}
    n = d_sum = 0; affected = []
    for l in open(os.path.join(R, f"{tag}.jsonl")):
        v = json.loads(l)
        if v.get("runId") not in runs or "error" in v or v["mode"] != "csr" or not v["tqRids"]: continue
        x = api_rid.get(v["tqRids"][-1])
        if x is None or x.get("respId") == v.get("resp"): continue
        d = preds[v["runId"]].get((v["user"], v["step"]))
        if d is None: continue
        old = "redis_hit" if x["redis"] == "hit" else "db"
        b_old = sum((d.get(c, 0) - (c == old)) ** 2 for c in CLS); b_new = sum((d.get(c, 0) - (c == "tq_hit")) ** 2 for c in CLS)
        affected.append((b_old, b_new, d.get("tq_hit", 0)))
    ev = json.load(open(os.path.join(R, "revision", f"{tag}-evaluation.json")))
    o2 = next(v for k, v in ev["criteria"].items() if k.startswith("O2"))[1]
    brier = float(o2.split("Brier ")[1].split()[0]); nviews = int(o2.split("over ")[1].split()[0])
    delta = sum(a - b for a, b, _ in affected) / nviews
    out[tag] = {"affected_views": len(affected), "scored_views": nviews, "brier_published": brier,
                "brier_corrected": brier - delta, "mean_pred_tq_hit_on_affected": sum(p for _, _, p in affected) / len(affected)}
    print(tag, out[tag])
json.dump(out, open(os.path.join(R, "r1", "relabel.json"), "w"), indent=1)
