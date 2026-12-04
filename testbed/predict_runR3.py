#!/usr/bin/env python3
"""Model R3, protocol v5: per-run prediction written BEFORE the run.

Primary prediction (used for selection and the W/L criteria): from the access DISTRIBUTION only, as in
protocols v3 and v4. K = 8 session sets are sampled (Zipf alpha over the pages, 16 users x 12 actions), each
with its own exponential think times of the declared mean, with seeds unrelated to the run's; 250 write
realizations per set. Also written, for the per-view serving-layer criteria (O1-O3), the prediction for the
run's declared sessions and think times (1000 write realizations). Output: results/predictionsR3.jsonl."""
import hashlib, json, math, os, random, sys, time

import modelR3

here = os.path.dirname(os.path.abspath(__file__))
M = json.load(open(os.path.join(here, "results", "modelR3.frozen.json")))
for f, h in M["files"].items():
    if hashlib.sha256(open(os.path.join(here, f), "rb").read()).hexdigest()[:16] != h:
        raise SystemExit(f"{f} changed since freeze")
K, REP_DIST, REP_DECL = 8, 250, 1000


def sample_sessions(n_users, length, pages, alpha, seed):
    rng = random.Random(seed); w = [1 / (i + 1) ** alpha for i in range(pages)]; out = []
    for _ in range(n_users):
        seq = []
        while len(seq) < length:
            p = rng.choices(range(1, pages + 1), weights=w)[0]
            if not seq or p != seq[-1]: seq.append(p)
        out.append(seq)
    return out


def sample_thinks(sessions, mean_ms, seed):
    rng = random.Random(seed)
    return [[round(rng.expovariate(1 / mean_ms)) for _ in seq] for seq in sessions] if mean_ms else None


def model_inputs(run):
    crtt = run["tcpPre"]["client_web"]
    fit = lambda tab: (lambda m, a, o: tab[f"{m}|{a}|{o}"]["a"] + tab[f"{m}|{a}|{o}"]["b"] * crtt)
    return fit(M["gap"]), fit(M["lat"]), crtt / 1000, run["dbDelayMs"] / 1000


def predict(run, sets, n_rep, seed):
    gap, lat, crtt_s, d_s = model_inputs(run); cfg = modelR3.layer_cfg(run)
    st = lt = on = 0.0; views = None
    for j, (sess, th) in enumerate(sets):
        v = modelR3.simulate(sess, gap, lat, cfg, crtt_s, d_s, run["proc"], run["pages"], thinks=th,
                             slots=run.get("slots", 1), stagger=run.get("slotStagger", 0) / 1000, n_rep=n_rep, seed=seed + j)
        n = len(v)
        st += sum(x["stale"] for x in v) / n / len(sets); lt += 1000 * sum(x["lat"] for x in v) / n / len(sets)
        on += sum(x["on_screen"] for x in v) / n / len(sets); views = v
    return st, lt, on, views


if __name__ == "__main__":
    run = json.loads(open(sys.argv[1]).read())
    n, L = len(run["users"]), len(run["users"][0])
    dist = []
    for k in range(K):
        sess = sample_sessions(n, L, run["pages"], run["alpha"], 9_000_011 * (k + 1) + run["seed"])
        dist.append((sess, sample_thinks(sess, run.get("thinkMs"), 7_000_003 * (k + 1) + run["seed"])))
    s_dist, l_dist, o_dist, _ = predict(run, dist, REP_DIST, 101)
    s_dec, l_dec, o_dec, v = predict(run, [(run["users"], run.get("thinks"))], REP_DECL, 202)
    steps = [(u, s) for u, seq in enumerate(run["users"]) for s in range(len(seq))]
    with open(os.path.join(here, "results", "predictionsR3.jsonl"), "a") as fh:
        fh.write(json.dumps({"runId": run["runId"], "ts": time.time() * 1000, "sha": M["sha"],
                             "stale": s_dist, "lat": l_dist, "on_screen": o_dist,
                             "stale_declared": s_dec, "lat_declared": l_dec, "on_screen_declared": o_dec,
                             "views": [{"user": u, "step": s, "ms": 1000 * x["lat"], "dist": x["dist"], "p_stale": x["stale"],
                                        "on_screen": x["on_screen"]} for (u, s), x in zip(steps, v)]}) + "\n")
    print(f"predicted stale {s_dist:.3f} (distribution only), {s_dec:.3f} (declared); latency {l_dist:.1f} ms; on-screen stale {o_dist:.3f}")
