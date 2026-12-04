"""Protocol v5: loading and scoring helpers shared by freezeR3.py and evaluateR3.py.

Per view of a block:
  stale      oracle at the display instant (as evaluateR.py): a displayed stock value differs from stock0 plus
             the writes to that product committed at or before the display (epoch) time
  on_screen  share of the view's time on screen [display, display + think] during which a displayed value
             differs from the database; the displayed values change only when a later insertion of the same
             view's table (a background refetch) replaces them (the runner records these as `later`)
  y          serving layer: CSR without a TanStack request -> tq_hit; CSR whose displayed response is not the
             response of its last TanStack request (cached data shown during a background refetch) -> tq_hit;
             otherwise the API log of that request (Redis hit / DB). SSR: the API log of the displayed response:
             produced before the view started -> next_hit, else Redis hit / DB.
"""
import bisect, collections, json, os

R = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
CLS = ("tq_hit", "next_hit", "redis_hit", "db")


def jl(name):
    p = os.path.join(R, name)
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []


def structure(run):
    return f"{run['mode']}-fe{run['fe'] or 'off'}-rd{run['rp'] or 'off'}"


def feasible(run):
    """Serving layers a structure can produce."""
    out = {"db"}
    if run["rp"]: out.add("redis_hit")
    if run["mode"] == "csr" and run["fe"]: out.add("tq_hit")
    if run["mode"] == "ssr" and run["fe"]: out.add("next_hit")
    return out


def on_screen_share(rows, wall, later, t_end, stock0, W):
    """Share of [wall, t_end] (epoch ms) during which a displayed value differs from the database."""
    if t_end <= wall: return None
    shown = [(wall, rows)] + [(x["wall"], x["rows"]) for x in later if wall < x["wall"] < t_end]
    stale_ms = 0.0
    for i, (t0, rws) in enumerate(shown):
        t1 = shown[i + 1][0] if i + 1 < len(shown) else t_end
        if t1 <= t0 or not rws: continue
        # the displayed segment is stale from the first instant any displayed value differs from the database
        first = None
        for pid, val in rws:
            base = stock0.get(str(pid))
            if base is None: continue
            ws = W.get(pid, [])
            n0 = bisect.bisect_right(ws, t0)
            if val != base + n0: first = t0; break
            # values only increase: it becomes stale at the next write to this product after t0
            if n0 < len(ws) and ws[n0] < t1: first = ws[n0] if first is None else min(first, ws[n0])
        if first is not None: stale_ms += t1 - max(t0, first)
    return stale_ms / (t_end - wall)


def load_block(tag):
    runs = {r["runId"]: r for r in jl(f"{tag}-runs.jsonl")}
    records = jl(f"{tag}.jsonl")
    errors = collections.Counter(v["runId"] for v in records if "error" in v)
    api_rid, api_resp = {}, {}
    for x in jl("api.jsonl"):
        if x.get("runId") in runs:
            if x.get("reqId"): api_rid[x["reqId"]] = x
            if x.get("respId"): api_resp[x["respId"]] = x
    W = collections.defaultdict(lambda: collections.defaultdict(list)); lags = []
    for w in jl("writes.jsonl"):
        if w["runId"] in runs and w["runId"] not in errors:
            W[w["runId"]][w["productId"]].append(w["committed"])
            if w["purgedAt"] is not None: lags.append(w["purgedAt"] - w["committed"])
    for d in W.values():
        for v in d.values(): v.sort()
    views = collections.defaultdict(list); ahead = unl = 0
    for v in records:
        if v.get("runId") not in runs or v["runId"] in errors: continue
        run = runs[v["runId"]]; Wr = W[v["runId"]]; st = False
        for pid, shown in v["rows"]:
            truth = run["stock0"][str(pid)] + bisect.bisect_right(Wr[pid], v["wall"])
            ahead += shown > truth; st |= shown != truth
        if v["mode"] == "csr":
            if not v["tqRids"]: y = "tq_hit"; x = None
            else:
                x = api_rid.get(v["tqRids"][-1])
                y = "tq_hit" if x is not None and x.get("respId") != v.get("resp") else None
        else:
            y = None; x = api_resp.get(v.get("resp"))
            if x is not None and x["ts"] < v["wall"] - v["domMs"]: y = "next_hit"
        if y is None and x is not None: y = "redis_hit" if x["redis"] == "hit" else "db"
        if y is None: unl += 1
        think = v.get("thinkMs")
        on = None if think is None else on_screen_share(v["rows"], v["wall"], v.get("later", []), v["wall"] + think, run["stock0"], Wr)
        views[v["runId"]].append({"u": v["user"], "s": v["step"], "action": v["action"], "revisit": v["revisit"],
                                  "lat": v["latencyMs"], "stale": st, "on_screen": on, "y": y,
                                  "t0": v["wall"] - v["domMs"], "t1": v["wall"]})
    return runs, views, W, lags, errors, ahead, unl


def score_input_issues(manifest, runs, views, errors):
    expected = {run["runId"]: run["cellName"] for run in manifest["runs"]}
    excluded = sorted(expected.keys() & errors.keys())
    included = expected.keys() - set(excluded)
    missing = sorted(included - runs.keys())
    incomplete = []
    for rid in sorted(included & runs.keys()):
        planned = {(u, step) for u, session in enumerate(runs[rid]["users"]) for step in range(len(session))}
        observed = [(v["u"], v["s"]) for v in views.get(rid, [])]
        if set(observed) != planned or len(observed) != len(planned):
            incomplete.append(rid)
    missing_cells = sorted(set(expected.values()) - {expected[rid] for rid in included & runs.keys()})
    return excluded, missing, incomplete, missing_cells
