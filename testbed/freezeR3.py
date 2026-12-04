#!/usr/bin/env python3
"""Protocol v5: freeze model R3 from calibV5 (no writes).

Per (mode, action, outcome class), least squares lines in the client RTT (mean of the pre- and post-run
TCP probes, ms):
  gap = display-to-display time minus the think time that preceded the action (s)
  lat = data-visible latency (s)
Outcome classes are timing-independent (staleness.outcomes: one slot, sequential users, as in calibV5).
The frozen file records these lines, the SHA-256 prefixes of the model and prediction code, and its own hash.
usage: python3 freezeR3.py   -> results/modelR3.frozen.json"""
import collections, hashlib, json, os

from staleness import outcomes
from modelR3 import layer_cfg

here = os.path.dirname(os.path.abspath(__file__)); R = os.path.join(here, "results")
runs = [json.loads(l) for l in open(os.path.join(R, "calibV5-runs.jsonl"))]
recs = collections.defaultdict(list)
for l in open(os.path.join(R, "calibV5.jsonl")):
    r = json.loads(l)
    if r.get("runId", "").startswith("calibV5"):
        if "error" in r: raise SystemExit(f"error record in calibration: {r}")
        recs[r["runId"]].append(r)
assert len(runs) == 36, len(runs)

gp, lp = collections.defaultdict(list), collections.defaultdict(list)
for run in runs:
    rs = sorted(recs[run["runId"]], key=lambda r: (r["user"], r["step"]))
    oc = outcomes(run["users"], layer_cfg(run))
    assert len(rs) == len(oc) == sum(map(len, run["users"])), run["runId"]
    crtt = (run["tcpPre"]["client_web"] + run["tcpPost"]["client_web"]) / 2
    for k, (r, o) in enumerate(zip(rs, oc)):
        key = (run["mode"],) + o
        lp[key].append((crtt, r["latencyMs"] / 1000))
        if k:
            gp[key].append((crtt, (r["wall"] - rs[k - 1]["wall"] - rs[k - 1]["thinkMs"]) / 1000))


def line(xy):
    x, y = zip(*xy); n = len(y); mx, my = sum(x) / n, sum(y) / n
    sxx = sum((v - mx) ** 2 for v in x)
    b = sum((u - mx) * (v - my) for u, v in xy) / sxx if sxx > 1 else 0.0
    a = my - b * mx
    return {"a": a, "b": b, "n": n, "sd": (sum((v - a - b * u) ** 2 for u, v in xy) / n) ** 0.5}


body = {"gap": {"|".join(k): line(v) for k, v in sorted(gp.items())}, "lat": {"|".join(k): line(v) for k, v in sorted(lp.items())}}
for k in body["gap"]:
    g, l = body["gap"][k], body["lat"][k]
    print(f"{k:22s} n={g['n']:4d} gap {1000 * g['a']:7.1f} ms + {g['b']:6.3f} x RTT   lat {1000 * l['a']:7.1f} ms + {l['b']:6.3f} x RTT")
# O2 reference: serving-layer frequencies in calibV5 per (structure, action, revisit) and, for structures not
# calibrated, per (mode, action, revisit) restricted to the structure's feasible layers (evaluateR3.py).
import v5lib
cr, cv, *_ = v5lib.load_block("calibV5")
cnt_s, cnt_m = collections.defaultdict(collections.Counter), collections.defaultdict(collections.Counter)
for rid, vs in cv.items():
    run = cr[rid]
    for v in vs:
        if v["y"] is None: continue
        cnt_s[f"{v5lib.structure(run)}|{v['action']}|{v['revisit']}"][v["y"]] += 1
        cnt_m[f"{run['mode']}|{v['action']}|{v['revisit']}"][v["y"]] += 1
body["outcome_counts"] = {"structure": {k: dict(c) for k, c in sorted(cnt_s.items())}, "mode": {k: dict(c) for k, c in sorted(cnt_m.items())}}
body["sha"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
body["files"] = {f: hashlib.sha256(open(os.path.join(here, f), "rb").read()).hexdigest()[:16]
                 for f in ("modelR3.py", "staleness.py", "writeproc.py", "predict_runR3.py", "evaluateR3.py", "freezeR3.py", "v5lib.py")}
json.dump(body, open(os.path.join(R, "modelR3.frozen.json"), "w"), indent=1)
print("frozen modelR3", body["sha"], body["files"])
