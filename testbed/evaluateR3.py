#!/usr/bin/env python3
"""Score a protocol v5 block (protocol/PROTOCOL_V5.md) against model R3's frozen predictions.

Gated criteria (as the 27-candidate blocks of protocols v1 and v3):
  W1 pooled MAE over cells <= 0.03; W2 every cell within 0.05; W3 cells whose predictions differ by >= 0.05
  ordered correctly; W4 oracle integrity (nothing displayed ahead of the database, every run has writes, no
  more than 5% excluded runs, purge lag p99 <= 20 ms); W5 every prediction written before its run, by the frozen model
  L1 mean relative latency error over (cell, action) <= 3%; L2 every (cell, action) within max(5%, 10 ms)
  O1 in every decile of predicted P(db) with >= 100 views (0 < p < 1), |mean predicted - observed| <= 0.05
  O1' the same with tolerance max(0.05, half-width of the run-bootstrap 95% interval of the deviation)
  O2 multiclass Brier score below the calibration-frequency reference; O3 Brier - expected Brier <= 0.03
  B4a mean regret of the selector over feasible decisions <= 5%; B4b no confirmed violation
Selector: the point selector on the distribution-only predictions (argmin predicted latency subject to
predicted stale share <= eps), for eps in {0.05, 0.10, 0.25, 0.50}, over all 30 candidates and over the TTL-only
candidates (no push layer). Regret and violations are scored on the block's observed means; a violation is
confirmed if the 2.5% run-bootstrap bound of the chosen candidate's observed share exceeds eps.
Reported, not gated: baselines (one-pilot-run tuning, the long-TTL policy SSR R = T = 60 s, TanStack's default
staleTime 0 without Redis, SSR without caches, which is Next.js 16's fetch default, CSR without caches);
stale-on-screen share per cell, observed vs predicted; the share of requests that overlapped another slot's.
usage: python3 evaluateR3.py <tag>"""
import collections, json, math, os, random, sys

import v5lib
from v5lib import CLS, R, jl

tag = sys.argv[1]
M = json.load(open(os.path.join(R, "modelR3.frozen.json")))
MAN = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "protocol", f"{tag}.json")))
runs, views, W, lags, errors, ahead, unl = v5lib.load_block(tag)
excluded, missing, incomplete, missing_cells = v5lib.score_input_issues(MAN, runs, views, errors)
exclusions_ok = len(excluded) / len(MAN["runs"]) <= 0.05
out_path = os.path.join(R, "revision", f"{tag}-evaluation.json")
integrity = {"excluded_runs": excluded, "missing_runs": missing, "incomplete_runs": incomplete,
             "missing_cells": missing_cells}

def save(result):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as report:
        json.dump({**result, **integrity}, report, indent=1)

for rid in excluded:
    runs.pop(rid, None)
    views.pop(rid, None)
preds = {p["runId"]: p for p in jl("predictionsR3.jsonl") if p["runId"] in runs}
late = [rid for rid in runs if rid not in preds or preds[rid]["ts"] >= runs[rid]["t0"] or preds[rid]["sha"] != M["sha"]]
if missing or incomplete or missing_cells or late:
    print("NOT ACCEPTED", {**integrity, "missing_or_invalid_predictions": late})
    save({"accepted": False, "missing_or_invalid_predictions": late})
    sys.exit(1)
cell = lambda r: r["cellName"]
mean = lambda xs: sum(xs) / len(xs)
print(f"{tag}: {len(runs)} runs, {sum(map(len, views.values()))} views, {len(excluded)} excluded runs, {unl} unclassified")

# ---- W and L ----
agg = collections.defaultdict(lambda: [0, 0, 0.0, [], []]); latc = collections.defaultdict(lambda: [[], []])
for rid, vs in views.items():
    c = cell(runs[rid]); p = preds.get(rid)
    pl = {(x["user"], x["step"]): x for x in p["views"]} if p else {}
    a = agg[c]; a[0] += len(vs); a[1] += sum(v["stale"] for v in vs); a[2] += (p["stale"] if p else float("nan")) * len(vs)
    os_ = [v["on_screen"] for v in vs if v["on_screen"] is not None]
    if os_ and p: a[3].append(mean(os_)); a[4].append(p["on_screen"])
    for v in vs:
        if (v["u"], v["s"]) in pl:
            latc[(c, v["action"])][0].append(v["lat"]); latc[(c, v["action"])][1].append(pl[(v["u"], v["s"])]["ms"])
res = {c: (s / n, pv / n) for c, (n, s, pv, _, _) in agg.items()}
onscr = {c: (mean(a[3]), mean(a[4])) for c, a in agg.items() if a[3]}
errs = [abs(o - p) for o, p in res.values()]
pairs = [(a, b) for a in res for b in res if a < b and abs(res[a][1] - res[b][1]) >= 0.05]
bad = [(a, b) for a, b in pairs if (res[a][0] - res[b][0]) * (res[a][1] - res[b][1]) <= 0]
lags.sort(); p99 = lags[int(0.99 * (len(lags) - 1))] if lags else None
missing_w = [rid for rid in runs if not any(W[rid].values())]
late = [rid for rid in runs if rid not in preds or preds[rid]["ts"] >= runs[rid]["t0"] or preds[rid]["sha"] != M["sha"]]
lerr = {k: (mean(o), mean(p)) for k, (o, p) in latc.items()}
rel = {k: abs(p - o) / o for k, (o, p) in lerr.items()}
l2bad = [k for k, (o, p) in lerr.items() if abs(p - o) > max(0.05 * o, 10.0)]

# ---- O ----
cnt_s, cnt_m = M["outcome_counts"]["structure"], M["outcome_counts"]["mode"]


def reference(run, action, revisit):
    c = cnt_s.get(f"{v5lib.structure(run)}|{action}|{revisit}")
    if c is None:
        f = v5lib.feasible(run); m = cnt_m.get(f"{run['mode']}|{action}|{revisit}", {})
        c = {k: n for k, n in m.items() if k in f}
        if not c: c = {"db": 1} if f == {"db"} else {k: 1 for k in f}
    tot = sum(c.values())
    return {k: n / tot for k, n in c.items()}


B = Bref = expB = n = top = 0; bins = collections.defaultdict(lambda: [0, 0, 0.0])
perrun = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0, 0]))
for rid, vs in views.items():
    p = preds.get(rid)
    if not p: continue
    run = runs[rid]; pl = {(x["user"], x["step"]): x["dist"] for x in p["views"]}
    for v in vs:
        d = pl.get((v["u"], v["s"])); y = v["y"]
        if d is None or y is None: continue
        rf = reference(run, v["action"], v["revisit"])
        B += sum((d.get(c, 0.0) - (c == y)) ** 2 for c in CLS); Bref += sum((rf.get(c, 0.0) - (c == y)) ** 2 for c in CLS)
        expB += sum(d.get(c, 0.0) * (1 - d.get(c, 0.0)) for c in CLS); n += 1; top += max(CLS, key=lambda c: d.get(c, 0.0)) == y
        if 0 < d["db"] < 1:
            k = min(9, int(d["db"] * 10))
            b = bins[k]; b[0] += 1; b[1] += y == "db"; b[2] += d["db"]
            q = perrun[rid][k]; q[0] += 1; q[1] += d["db"]; q[2] += y == "db"
calib = {k: (b[0], b[2] / b[0], b[1] / b[0]) for k, b in sorted(bins.items())}
o1bad = [k for k, (m, pm, ob) in calib.items() if m >= 100 and abs(pm - ob) > 0.05]
rng = random.Random(11); o1p = []; rids = sorted(perrun)
for k in range(10):
    tot = [sum(perrun[r][k][i] for r in rids) for i in range(3)]
    if tot[0] < 100: continue
    dev = (tot[2] - tot[1]) / tot[0]; bs = []
    for _ in range(2000):
        smp = [rng.choice(rids) for _ in rids]; n_ = sum(perrun[r][k][0] for r in smp)
        if n_: bs.append((sum(perrun[r][k][2] for r in smp) - sum(perrun[r][k][1] for r in smp)) / n_)
    bs.sort(); half = (bs[int(0.975 * len(bs)) - 1] - bs[int(0.025 * len(bs))]) / 2
    o1p.append((k, dev, max(0.05, half)))

crit = {
    "W1 pooled MAE <= 0.03": (mean(errs) <= 0.03, f"{mean(errs):.4f}"),
    "W2 every cell within 0.05": (max(errs) <= 0.05, f"max {max(errs):.4f} ({max(res, key=lambda c: abs(res[c][0] - res[c][1]))})"),
    "W3 orderings": (not bad, f"{len(pairs) - len(bad)}/{len(pairs)}" + (f" wrong: {bad[:5]}" if bad else "")),
    "W4 oracle integrity": (ahead == 0 and not missing_w and exclusions_ok and (p99 is None or p99 <= 20),
                            f"ahead {ahead}, runs without writes {len(missing_w)}, excluded {len(excluded)}/{len(MAN['runs'])}, purge lag p99 {p99} ms"),
    "W5 predictions before runs": (not late, f"{len(runs) - len(late)}/{len(runs)}"),
    "L1 mean latency error <= 3%": (mean(list(rel.values())) <= 0.03, f"{100 * mean(list(rel.values())):.2f}% over {len(rel)} (cell, action)"),
    "L2 every (cell, action) within max(5%, 10 ms)": (not l2bad, f"max {100 * max(rel.values()):.2f}%" + (f"; failing {sorted(l2bad)[:6]}" if l2bad else "")),
    "O1 outcome calibration (deciles, n >= 100) within 0.05": (not o1bad, "; ".join(f"{k}: n={m} pred {pm:.3f} obs {ob:.3f}" for k, (m, pm, ob) in calib.items())),
    "O1' noise-aware calibration": (all(abs(dv) <= tol for _, dv, tol in o1p), "; ".join(f"{k}: {dv:+.3f} (tol {tol:.3f})" for k, dv, tol in o1p)),
    "O2 Brier skill > 0": (B < Bref, f"Brier {B / n:.4f} ref {Bref / n:.4f} skill {1 - B / Bref:+.3f}; top-1 {top / n:.3f} over {n} views"),
    "O3 Brier - expected Brier <= 0.03": ((B - expB) / n <= 0.03, f"{(B - expB) / n:+.4f}"),
}
out = {"tag": tag, "stale": res, "on_screen": onscr, "latency": {f"{c}|{a}": v for (c, a), v in lerr.items()}, "outcome_calibration": calib}

# ---- selection (B4) ----
per = collections.defaultdict(list)
for rid, vs in views.items():
    per[cell(runs[rid])].append((mean([v["lat"] for v in vs]), mean([v["stale"] for v in vs]), preds[rid]["lat"], preds[rid]["stale"]))
obs = {c: (mean([x[0] for x in xs]), mean([x[1] for x in xs])) for c, xs in per.items()}
prd = {c: (mean([x[2] for x in xs]), mean([x[3] for x in xs])) for c, xs in per.items()}
lo = {}
for c, xs in per.items():
    bs = sorted(mean([rng.choice(xs)[1] for _ in xs]) for _ in range(4000)); lo[c] = bs[int(0.025 * len(bs))]
pilot = {}
if MAN.get("pilotTag"):
    pr, pv, *_ = v5lib.load_block(MAN["pilotTag"])
    for rid, vs in pv.items(): pilot[cell(pr[rid])] = (mean([v["lat"] for v in vs]), mean([v["stale"] for v in vs]))
alpha = next(iter(runs.values()))["alpha"]
fixed = {"long_ttl": f"ssr-fettl-rdttl-R60-T60-a{alpha}", "tanstack_default": f"csr-fettl-rdoff-S0-a{alpha}",
         "ssr_nocache_next_default": f"ssr-feoff-rdoff-a{alpha}", "csr_nocache": f"csr-feoff-rdoff-a{alpha}"}
sel, regs, viol, conf = {}, [], 0, []
for setname, eps_list in MAN["eps"].items():
    cs = [c for c in obs if setname == "all" or "push" not in c]
    for eps in eps_list:
        feas = [c for c in cs if obs[c][1] <= eps]
        best = min(feas, key=lambda c: obs[c][0]) if feas else None
        pick = lambda vals: min([c for c in cs if c in vals and vals[c][1] <= eps], key=lambda c: vals[c][0], default=None)
        picks = {"selector": pick(prd), "tuning": pick(pilot) if pilot else None,
                 **{k: (v if v in cs else None) for k, v in fixed.items()}}
        row = {"oracle": best}
        for m, c in picks.items():
            if c is None or c not in obs: row[m] = {"pick": c, "abstain": True}; continue
            l, s = obs[c]
            row[m] = {"pick": c, "violation": s > eps, "confirmed_violation": lo[c] > eps, "excess": max(0.0, s - eps),
                      "regret": None if s > eps or best is None else (l - obs[best][0]) / obs[best][0]}
        r = row["selector"]
        if not r.get("abstain"):
            if r["regret"] is not None: regs.append(r["regret"])
            viol += r["violation"]
            if r["confirmed_violation"]: conf.append(f"{setname}|{eps}")
        sel[f"{setname}|{eps}"] = row
        print(f"  {setname} eps {eps}: oracle {best}")
        for m in picks:
            rr = row[m]
            if rr.get("abstain"): print(f"     {m:24s} abstains ({rr['pick']})"); continue
            print(f"     {m:24s} {rr['pick']:34s} " + (f"VIOLATES +{rr['excess']:.3f}" + (" (confirmed)" if rr["confirmed_violation"] else "")
                                                       if rr["violation"] else f"regret {100 * rr['regret']:+.1f}%"))
crit["B4a mean selector regret <= 5%"] = (bool(regs) and mean(regs) <= 0.05,
                                          f"mean {100 * mean(regs):.2f}% over {len(regs)} feasible decisions, worst {100 * max(regs):.2f}%; {viol} violations" if regs else "no feasible decisions")
crit["B4b no confirmed constraint violation"] = (not conf, f"{len(conf)} confirmed" + (f": {conf}" if conf else ""))
out["selection"] = sel

# ---- reported: on-screen staleness and request overlap between slots ----
if onscr:
    e = [abs(o - p) for o, p in onscr.values()]
    out["on_screen_mae"] = mean(e); out["on_screen_max"] = max(e)
    print(f"  on-screen stale share: MAE {mean(e):.4f}, worst {max(e):.4f} over {len(e)} cells (reported, not gated)")
ov_n = ov_k = 0
for rid, vs in views.items():
    iv = sorted((v["t0"], v["t1"], v["u"]) for v in vs)
    for i, (a0, a1, ua) in enumerate(iv):
        ov_n += 1
        ov_k += any(b0 < a1 and a0 < b1 and ub != ua for b0, b1, ub in iv[max(0, i - 8): i + 8])
out["overlap_share"] = ov_k / ov_n if ov_n else None
print(f"  views whose request interval overlapped another user's: {100 * out['overlap_share']:.1f}% (reported, not gated)")
out["unclassified"] = unl
for k, (ok, d) in crit.items(): print(f"{'PASS' if ok else 'FAIL'}  {k}: {d}")
print("ACCEPTED" if all(ok for ok, _ in crit.values()) else "NOT ACCEPTED")
out["criteria"] = {k: [ok, d] for k, (ok, d) in crit.items()}
out["accepted"] = all(ok for ok, _ in crit.values())
save(out)
