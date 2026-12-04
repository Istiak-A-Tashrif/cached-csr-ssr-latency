#!/usr/bin/env python3
"""Revision R1, item 10b (retrospective): why did O1 (serving-layer calibration per P(db) decile) fail in the
write-process blocks? The blocks were predicted prospectively by model R. Three candidate causes are
separated here, per write process:
  (1) model R's known exposure bias, corrected later in R2: re-predict every run with the frozen R2
      (declared sessions; R2 was frozen after these blocks were scored, so this is retrospective);
  (2) the write rate: R2 again, with the run's realized write rate instead of the declared one
      (Poisson, periodic: rate scaled; on/off and trace: process scaled in time by the realized/declared ratio);
  (3) sampling noise: 95% run-bootstrap interval of each decile's deviation (views of a run are dependent).
Outputs results/r1/b2_o1.json and a text table."""
import collections, json, os, random, sys

here = os.path.dirname(os.path.abspath(__file__))
from predict_runR2 import predict           # noqa: E402  (checks the frozen R2 hashes on import)

SRC = open(os.path.join(here, "evaluateR.py")).read()
CUT = "runs, views, preds, W, lags, errors, ahead, unl = load_block(tag)"
assert SRC.count(CUT) == 1
ns = {"__name__": "evalR", "__file__": os.path.join(here, "evaluateR.py")}
argv, sys.argv = sys.argv, ["evaluateR.py", "revB2T"]
exec(compile(SRC[:SRC.index(CUT)], "evaluateR.py", "exec"), ns)    # definitions only (cell, load_block)
sys.argv = argv


def scaled(proc, ratio):
    p = dict(proc)
    if p["kind"] in ("poisson", "periodic"): p["lam"] = p["lam"] * ratio
    elif p["kind"] == "onoff": p["onRate"] = p["onRate"] * ratio
    elif p["kind"] == "trace": p["compress"] = p["compress"] * ratio
    return p


def view_dists(run, proc):
    r = dict(run); r["proc"] = proc
    _, _, v = predict(r, [run["users"]])
    steps = [(u, s) for u, seq in enumerate(run["users"]) for s in range(len(seq))]
    return {k: x[2]["db"] for k, x in zip(steps, v)}


def o1(rows, rng, B=2000):
    """rows: per run, list of (pred p_db, observed db 0/1). Deciles of predicted p in (0, 1)."""
    def table(sample):
        bins = collections.defaultdict(lambda: [0, 0.0, 0])
        for run in sample:
            for p, y in run:
                if 0 < p < 1:
                    b = bins[min(9, int(p * 10))]; b[0] += 1; b[1] += p; b[2] += y
        return {k: (n, pp / n, yy / n) for k, (n, pp, yy) in bins.items()}
    base = table(rows); boots = collections.defaultdict(list)
    for _ in range(B):
        t = table([rng.choice(rows) for _ in rows])
        for k, (n, pm, ob) in t.items(): boots[k].append(ob - pm)
    out = {}
    for k, (n, pm, ob) in sorted(base.items()):
        bs = sorted(boots[k]); lo, hi = bs[int(0.025 * len(bs))], bs[int(0.975 * len(bs)) - 1]
        out[k] = {"n": n, "pred": pm, "obs": ob, "dev": ob - pm, "lo": lo, "hi": hi}
    return out


def main():
    wcount = collections.Counter(json.loads(l)["runId"] for l in open(os.path.join(here, "results", "writes.jsonl")))
    res = {}
    for tag in ("revB2T", "revB2R"):
        runs, views, _, _, _, _, _, _ = ns["load_block"](tag)
        for kind in ("periodic", "onoff", "trace"):
            rids = [r for r in runs if runs[r]["proc"].get("kind") == kind]
            vars_ = {"R (prospective)": None, "R2 declared rate": "decl", "R2 realized rate": "real"}
            preds = {rid: {(x["user"], x["step"]): x["dist"]["db"] for x in json.loads(l)["views"]}
                     for l in open(os.path.join(here, "results", "predictionsR.jsonl"))
                     for rid in [json.loads(l)["runId"]] if rid in rids}
            for name, how in vars_.items():
                rows = []
                for rid in rids:
                    run = runs[rid]
                    if how is None: pd = preds[rid]
                    else:
                        ratio = 1.0
                        if how == "real":
                            ratio = wcount[rid] / (run["wallMs"] / 1000) / run["proc"]["lam"]
                        pd = view_dists(run, scaled(run["proc"], ratio))
                    rows.append([(pd[(v["u"], v["s"])], v["y"] == "db") for v in views[rid] if v["y"] is not None and (v["u"], v["s"]) in pd])
                t = o1(rows, random.Random(11))
                big = {k: x for k, x in t.items() if x["n"] >= 100}
                worst = max(big.values(), key=lambda x: abs(x["dev"])) if big else None
                outside = [k for k, x in big.items() if not (x["lo"] <= 0 <= x["hi"])]
                res[f"{tag}|{kind}|{name}"] = {"deciles": t, "worst_dev": worst["dev"] if worst else None,
                                               "fails_005": sum(abs(x["dev"]) > 0.05 for x in big.values()),
                                               "ci_excludes_0": len(outside), "deciles_n100": len(big)}
                print(f"{tag} {kind:8} {name:17}  worst |dev| {abs(worst['dev']):.3f}  deciles >0.05: {res[f'{tag}|{kind}|{name}']['fails_005']}/{len(big)}"
                      f"  CI excludes 0: {len(outside)}/{len(big)}", flush=True)
    json.dump(res, open(os.path.join(here, "results", "r1", "b2_o1.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
