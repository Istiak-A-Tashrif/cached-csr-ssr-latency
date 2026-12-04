"""Model R3 (TWEB revision R1, protocol v5): the session timeline as an event-level Monte Carlo.

R2 replays the sessions once and replaces random events by their expectations (mean field). R3 keeps exact
per-entry state: it samples the write times of the declared process, lets each write purge push-invalidated
entries, and averages over write realizations. The transition rules are those of eventsim.py (the simulator
used to check R2), generalized in three ways:

 1. Every layer has its own TTL: browser S, framework R, Redis T. A framework-push miss reads through Redis,
    so a stale Redis TTL entry can refill the framework cache. All 15 layer combinations are covered.
 2. A global event clock. Users run in K slots (user u in slot u mod K, slot k starting k * stagger later),
    and every user waits a think time after each view. Requests from all slots meet the shared framework and
    Redis caches in time order. Background refreshes are separate events.
 3. Stale-on-screen. A view is on screen from its display until the user's next action (display + think).
    For every view R3 predicts the share of that interval during which a displayed value differs from the
    database. A CSR background refetch that replaces the data with fresh data ends the stale interval;
    nothing else does (neither rendering mode pushes updates to an open view).

Timing conventions are R2's (calibrated display-to-display gaps per mode, action and outcome class, linear
in the client RTT; a request reaches the server half an RTT plus render before display; a database read
returns data as of the end of the server work d; a background refresh replaces its entry when issued, its
data being read when the request reaches the server). With think time the gap from one display to the next
action's display is the calibrated gap plus the think time.

State per entry: (tau, fill) = (instant its data equalled the database, instant it was stored).
  DB read at t                    -> data tau = t + d
  Redis TTL T  at t:  entry and t - fill < T -> hit; else DB read, store (tau, fill = tau)
  Redis push   at t:  entry not purged       -> hit; else DB read, store. A write at w purges at w + lag
  Framework push at t: entry not purged -> hit; else read through Redis, store (tau, fill = t)
  Framework TTL R (stale-while-revalidate) at t: entry -> serve it; if t - fill >= R, read through Redis now
                  and replace the entry (the view still shows the old data)
  Browser S (per user): revisit shows the entry; if age >= S, refetch through the server half an RTT after
                  display; the fresh data replace the view's data on screen one RTT + render after display
"""
import bisect, functools, heapq, math, random

RENDER_S = 0.010
PUSH_LAG = 0.002


@functools.lru_cache(maxsize=None)
def _trace(compress):
    from writeproc import trace_times
    return trace_times("train", compress)


def sample_writes(proc, pages, horizon, rng, weights=None):
    """Per page: sorted write times in [0, horizon]."""
    kind = proc.get("kind", "poisson"); lam = proc.get("lam")
    if kind == "poisson" and not weights:
        per = {}
        for p in range(1, pages + 1):
            ts, t = [], rng.expovariate(lam / pages)
            while t < horizon: ts.append(t); t += rng.expovariate(lam / pages)
            per[p] = ts
        return per
    times = []
    if kind == "poisson":
        t = rng.expovariate(lam)
        while t < horizon: times.append(t); t += rng.expovariate(lam)
    elif kind == "periodic":
        t = rng.random() / lam
        while t < horizon: times.append(t); t += 1 / lam
    elif kind == "onoff":
        on = rng.random() < proc["onMean"] / (proc["onMean"] + proc["offMean"]); t = 0.0
        while t < horizon:
            dur = rng.expovariate(1 / (proc["onMean"] if on else proc["offMean"]))
            if on:
                s = t + rng.expovariate(proc["onRate"])
                while s < min(t + dur, horizon): times.append(s); s += rng.expovariate(proc["onRate"])
            t += dur; on = not on
    elif kind == "trace":
        ev, span = _trace(proc["compress"])
        off = rng.random() * max(0.0, span - horizon)
        times = [x - off for x in ev if off <= x < off + horizon]
    else:
        raise ValueError(kind)
    per = {p: [] for p in range(1, pages + 1)}
    for t in times:
        per[rng.choices(range(1, pages + 1), weights=weights)[0] if weights else rng.randint(1, pages)].append(t)
    return per


def first_write(per, page, a, b):
    """The first write to `page` in (a, b], or None."""
    w = per[page]; i = bisect.bisect_right(w, a)
    return w[i] if i < len(w) and w[i] <= b else None


def purged(per, page, since, now):
    return first_write(per, page, since - PUSH_LAG, now - PUSH_LAG) is not None


def layer_cfg(run):
    """Policy from a run record (v5 records carry S, R, T; earlier ones tie them through S and T)."""
    fe, rp = run["fe"] or None, run["rp"] or None
    S = run.get("S"); R = run.get("R", run.get("S")); T = run.get("T")
    return {"mode": run["mode"], "tanstack_s": S if run["mode"] == "csr" and fe else None,
            "next": fe if run["mode"] == "ssr" else None, "next_r": R, "redis": rp, "redis_t": T}


def schedule(sessions, thinks, slots, stagger):
    """Slot k runs users k, k + K, ... one after another. Returns per slot the list of (user, step, page)."""
    K = max(1, slots or 1)
    return [[(u, s, sessions[u][s]) for u in range(k, len(sessions), K) for s in range(len(sessions[u]))] for k in range(K)]


def simulate_once(sessions, gap, lat, cfg, crtt_s, d_s, per, thinks=None, slots=1, stagger=0.0):
    """One write realization. Per view (in (user, step) order): dict(stale, lat, layer, on_screen_stale_share,
    t_disp, t_end)."""
    redis, nxt, filled = {}, {}, set()          # shared state; `filled`: pages ever in the framework cache
    tqs = {}                                    # user -> {page: (tau, fetched)}
    res = {}

    def api_read(page, t_req):
        mode = cfg["redis"]
        if mode in ("push", "ttl"):
            ent = redis.get(page)
            if ent is not None:
                alive = (not purged(per, page, ent[1], t_req)) if mode == "push" else (t_req - ent[1] < cfg["redis_t"])
                if alive: return ent[0], False
            tau = t_req + d_s; redis[page] = (tau, tau)
            return tau, True
        return t_req + d_s, True

    plan = schedule(sessions, thinks, slots, stagger)
    # heap of (event time, seq, kind, payload): "view" events at the instant the request reaches the server
    # (for browser hits: at display), "bg" events for background refetches.
    heap, seq = [], 0
    state = {}                                   # slot -> (index in plan, previous display, previous think)
    pending = {}                                 # slot -> outcome class of its started action
    for k, items in enumerate(plan):
        if not items: continue
        state[k] = [0, k * stagger, 0.0]
        heapq.heappush(heap, (0.0, seq, "next", k)); seq += 1

    def class_of(u, page):
        if cfg["mode"] == "csr" and cfg["tanstack_s"] is not None and page in tqs.setdefault(u, {}): return "tq_hit"
        if cfg["mode"] == "ssr" and cfg["next"] and page in filled: return "next_hit"
        return "db"

    while heap:
        t_ev, _, kind, x = heapq.heappop(heap)
        if kind == "bg":
            u, page, t_bg, view_key = x
            tau, db = api_read(page, t_bg)
            tqs[u][page] = (tau, t_bg)
            # the refetched data replace the view's data on screen half an RTT + render after they are read
            r = res[view_key]; r["replaced"] = (t_bg + (d_s if db else 0.0) + crtt_s / 2 + RENDER_S, tau)
            continue
        k = x; i, t_prev, think_prev = state[k]
        if i >= len(plan[k]): continue
        u, s, page = plan[k][i]
        action = "initial" if s == 0 else "nav1" if s == 1 else "nav"
        if kind == "next":
            # the outcome class (and with it the calibrated gap) is fixed when the action starts
            o = class_of(u, page); pending[k] = o
            g = gap(cfg["mode"], action, o) + think_prev
            # process the view in global time order: when its request reaches the shared caches
            # (for a browser hit, at display)
            t_at = t_prev + g if o == "tq_hit" else t_prev + g - crtt_s / 2 - RENDER_S
            heapq.heappush(heap, (max(t_at, t_ev), seq, "view", k)); seq += 1
            continue
        o = pending.pop(k)
        g = gap(cfg["mode"], action, o) + think_prev
        t_req = t_ev
        extra = 0.0; bg = None
        if o == "tq_hit":
            t_disp = t_ev; tau, fetched = tqs[u][page]; layer = "tq_hit"
            if t_disp - fetched >= cfg["tanstack_s"]: bg = t_disp + crtt_s / 2
        elif o == "next_hit":
            ent = nxt.get(page)
            if ent is None or (cfg["next"] == "push" and purged(per, page, ent[1], t_req)):
                tau, db = api_read(page, t_req); layer = "db" if db else "redis_hit"; extra = d_s if db else 0.0
                nxt[page] = (tau, t_req)
            else:
                tau, layer = ent[0], "next_hit"
                if cfg["next"] == "ttl" and t_req - ent[1] >= cfg["next_r"]:
                    nxt[page] = (api_read(page, t_req)[0], t_req)
            t_disp = t_req + crtt_s / 2 + RENDER_S + extra
        else:
            tau, db = api_read(page, t_req); layer = "db" if db else "redis_hit"; extra = d_s if db else 0.0
            t_disp = t_req + crtt_s / 2 + RENDER_S + extra
            if cfg["tanstack_s"] is not None: tqs.setdefault(u, {})[page] = (tau, t_req)
            if cfg["next"]: nxt[page] = (tau, t_req); filled.add(page)
        think = (thinks[u][s] / 1000.0) if thinks else 0.0
        res[(u, s)] = {"page": page, "tau": tau, "t_disp": t_disp, "t_end": t_disp + think, "layer": layer,
                       "lat": lat(cfg["mode"], action, o) + extra, "replaced": None}
        if bg is not None:
            heapq.heappush(heap, (bg, seq, "bg", (u, page, bg, (u, s)))); seq += 1
        state[k] = [i + 1, t_disp, think]
        heapq.heappush(heap, (t_disp, seq, "next", k)); seq += 1

    t_max = max(r["t_end"] for r in res.values())
    if per.get("_horizon") is not None and t_max > per["_horizon"]:
        raise RuntimeError(f"write horizon {per['_horizon']:.1f} s shorter than the timeline ({t_max:.1f} s)")
    out = []
    for key in sorted(res):
        r = res[key]; page, tau, t0, t1 = r["page"], r["tau"], r["t_disp"], r["t_end"]
        stale = first_write(per, page, tau, t0) is not None
        # on-screen staleness: stale from the first write after tau (or from display) until a fresh replacement
        if t1 > t0:
            w = first_write(per, page, tau, t1)
            stale_from = None if w is None else max(t0, w)
            stale_until = t1
            if r["replaced"] is not None and r["replaced"][0] < t1 and stale_from is not None:
                tr, tau2 = r["replaced"]
                w2 = first_write(per, page, tau2, t1)
                if stale_from < tr:
                    # stale until the replacement; afterwards stale again only from the next write after tau2
                    share = (tr - stale_from) + (0.0 if w2 is None else t1 - max(tr, w2))
                else:
                    share = 0.0 if w2 is None else t1 - max(tr, w2)
                on = share / (t1 - t0)
            else:
                on = 0.0 if stale_from is None else (stale_until - stale_from) / (t1 - t0)
        else:
            on = 1.0 if stale else 0.0
        out.append({"stale": stale, "lat": r["lat"], "layer": r["layer"], "on_screen": on, "browser_refetch": r["replaced"] is not None})
    return out


def horizon_of(sessions, gap, cfg, d_s, crtt_s, thinks, slots, stagger):
    n = sum(len(s) for s in sessions)
    g = sum(gap(cfg["mode"], "nav", "db") for _ in range(n)) + sum(gap(cfg["mode"], "initial", "db") for _ in sessions)
    th = sum(sum(t) for t in thinks) / 1000.0 if thinks else 0.0
    return g + th + n * d_s + (max(1, slots or 1)) * stagger + 10 * crtt_s + 5.0


def simulate(sessions, gap, lat, cfg, crtt_s, d_s, proc, pages, thinks=None, slots=1, stagger=0.0,
             n_rep=1000, seed=0, weights=None):
    """Monte Carlo over write realizations for given sessions (and think times). Returns per view (user, step
    order): P(stale), mean latency (s), serving-layer distribution, mean on-screen stale share."""
    rng = random.Random(seed)
    hz = horizon_of(sessions, gap, cfg, d_s, crtt_s, thinks, slots, stagger) * 1.5
    acc = None
    for _ in range(n_rep):
        w = sample_writes(proc, pages, hz, rng, weights); w["_horizon"] = hz
        v = simulate_once(sessions, gap, lat, cfg, crtt_s, d_s, w, thinks, slots, stagger)
        if acc is None:
            acc = [{"stale": 0.0, "lat": 0.0, "on_screen": 0.0, "dist": dict.fromkeys(("tq_hit", "next_hit", "redis_hit", "db"), 0.0)} for _ in v]
        for a, x in zip(acc, v):
            a["stale"] += x["stale"] / n_rep; a["lat"] += x["lat"] / n_rep; a["on_screen"] += x["on_screen"] / n_rep
            a["dist"][x["layer"]] += 1.0 / n_rep
    return acc
