#!/usr/bin/env python3
"""Event-level Monte Carlo of the stacked caches (TWEB-26-0131 revision, reviewer 2 W1 / reviewer 1 Sec. 7).

The timeline model (modelR2) is mean-field: for a push-invalidated entry it replaces "did a write purge it?"
by its probability, adds d * P(db) to latency and display time, and evaluates staleness at the expected
data instant. This simulator removes every one of those steps. It samples the write times of the declared
process, keeps exact per-entry state in every layer, and lets each write purge push-invalidated entries
(after PUSH_LAG). A view is stale iff a write to its page landed in (tau, t_disp], where tau is the instant
the displayed data was read from the database. Timing conventions (calibrated display gaps, request at
display - half RTT - render, background refresh replacing at issue, a DB read returning data as of the end of
the server work d) are exactly modelR2's, so any difference from modelR2 is the mean-field approximation.

It also implements the general transition rule for stacks R2 never saw: a framework-push miss reads through
Redis's own state (so a stale Redis TTL entry can refill the framework cache), and S, R, T may differ.

Transition rules (state per entry: tau = instant its data equalled the DB, fill = instant it was stored):
  DB read at t_req                     -> data tau = t_req + d
  Redis TTL T    lookup at t:  present and t - fill < T -> hit (entry's tau); else DB read, store (tau, fill=tau)
  Redis push     lookup at t:  present -> hit; else DB read, store. Write to page at w: delete at w + lag
  Framework push lookup at t:  present -> hit (entry's tau); else read through Redis, store (tau, fill=t)
                 write to page at w: delete at w + lag
  Framework TTL R (stale-while-revalidate): present -> serve entry's tau; if t - fill >= R, read through
                 Redis now and replace the entry (served view still shows the old tau)
  Browser S (per user): revisit shows the entry's tau; if t_disp - fetched >= S, read through the server at
                 t_disp + RTT/2 and replace the entry
"""
import bisect, functools, math, random

from staleness import RENDER_S, PUSH_LAG, outcomes


@functools.lru_cache(maxsize=None)
def _trace(compress):
    from writeproc import trace_times
    return trace_times("train", compress)


def sample_writes(proc, pages, horizon, rng, weights=None):
    """Per page: sorted write times in [0, horizon]. Writes choose a page uniformly (or by weights)."""
    kind = proc.get("kind", "poisson"); lam = proc.get("lam")
    times = []
    if kind == "poisson" and not weights:             # independent per-page Poisson streams (thinning)
        per = {}
        for p in range(1, pages + 1):
            ts, t = [], rng.expovariate(lam / pages)
            while t < horizon: ts.append(t); t += rng.expovariate(lam / pages)
            per[p] = ts
        return per
    if kind == "poisson":
        t = rng.expovariate(lam)
        while t < horizon: times.append(t); t += rng.expovariate(lam)
    elif kind == "periodic":
        t = rng.random() / lam
        while t < horizon: times.append(t); t += 1 / lam
    elif kind == "onoff":
        on_mean, off_mean, on_rate = proc["onMean"], proc["offMean"], proc["onRate"]
        on = rng.random() < on_mean / (on_mean + off_mean); t = 0.0
        while t < horizon:
            dur = rng.expovariate(1 / (on_mean if on else off_mean))
            if on:
                s = t + rng.expovariate(on_rate)
                while s < min(t + dur, horizon): times.append(s); s += rng.expovariate(on_rate)
            t += dur; on = not on
    elif kind == "trace":
        ev, span = _trace(proc["compress"])
        off = rng.random() * max(0.0, span - horizon)
        times = [x - off for x in ev if off <= x < off + horizon]
    else:
        raise ValueError(kind)
    per = {p: [] for p in range(1, pages + 1)}
    pop = list(range(1, pages + 1))
    for t in times:
        per[rng.choices(pop, weights=weights)[0] if weights else rng.randint(1, pages)].append(t)
    return per


def any_write(per, page, a, b):
    """True iff a write to `page` landed in (a, b]."""
    w = per[page]; i = bisect.bisect_right(w, a)
    return i < len(w) and w[i] <= b


def purged(per, page, since, now):
    """A push-invalidated entry stored at `since` is gone at `now` iff a write landed at w with
    since < w + lag <= now (the purge after w happened in (since, now])."""
    return any_write(per, page, since - PUSH_LAG, now - PUSH_LAG)


def simulate_once(sessions, gap, lat, cfg, crtt_s, d_s, per):
    """One write realization. Per view: (stale 0/1, latency s, served layer)."""
    redis, nxt = {}, {}          # page -> (tau, fill)
    t, out = 0.0, []

    def api_read(page, t_req):
        """Returns (tau, db_read)."""
        mode = cfg["redis"]
        if mode in ("push", "ttl"):
            ent = redis.get(page)
            if ent is not None:
                alive = (not purged(per, page, ent[1], t_req)) if mode == "push" else (t_req - ent[1] < cfg["redis_t"])
                if alive: return ent[0], False
            tau = t_req + d_s; redis[page] = (tau, tau)
            return tau, True
        return t_req + d_s, True

    classes = iter(outcomes(sessions, cfg))
    for seq in sessions:
        tq = {}                  # page -> (tau, fetched)
        for page in seq:
            action, o = next(classes)
            g = gap(cfg["mode"], action, o)
            if o == "tq_hit":
                t_disp = t + g; tau, fetched = tq[page]; layer = "tq_hit"; extra = 0.0
                if t_disp - fetched >= cfg["tanstack_s"]:
                    bg = t_disp + crtt_s / 2; tq[page] = (api_read(page, bg)[0], bg)
            elif o == "next_hit":
                t_req = t + g - crtt_s / 2 - RENDER_S       # request reaches the server
                ent = nxt[page]
                if cfg["next"] == "push" and purged(per, page, ent[1], t_req):
                    tau, db = api_read(page, t_req)
                    layer = "db" if db else "redis_hit"; extra = d_s if db else 0.0
                    nxt[page] = (tau, t_req)
                else:
                    tau, layer, extra = ent[0], "next_hit", 0.0
                    if cfg["next"] == "ttl" and t_req - ent[1] >= cfg["next_r"]:
                        nxt[page] = (api_read(page, t_req)[0], t_req)
                t_disp = t + g + extra
            else:
                t_req = t + g - crtt_s / 2 - RENDER_S
                tau, db = api_read(page, t_req)
                layer = "db" if db else "redis_hit"; extra = d_s if db else 0.0
                t_disp = t + g + extra
                if cfg["tanstack_s"] is not None: tq[page] = (tau, t_req)
                if cfg["next"]: nxt[page] = (tau, t_req)
            out.append((1 if any_write(per, page, tau, t_disp) else 0, lat(cfg["mode"], action, o) + extra, layer))
            t = t_disp
    return out


def simulate(sessions, gap, lat, cfg, crtt_s, d_s, proc, pages, n_rep=200, seed=0, weights=None):
    """Monte Carlo over write realizations. Returns per-view means: stale prob, latency, P(db), and the
    run-level stale share of every replicate (for sampling spread)."""
    n = sum(len(s) for s in sessions)
    # Every display happens by sum(gaps) + n * d, and a background refresh at most half an RTT later.
    horizon = sum(gap(cfg["mode"], a, o) for a, o in outcomes(sessions, cfg)) + n * d_s + crtt_s + 1.0
    rng = random.Random(seed)
    stale = [0.0] * n; latv = [0.0] * n; pdb = [0.0] * n; shares = []
    for _ in range(n_rep):
        v = simulate_once(sessions, gap, lat, cfg, crtt_s, d_s, sample_writes(proc, pages, horizon, rng, weights))
        for i, (s, l, lay) in enumerate(v):
            stale[i] += s / n_rep; latv[i] += l / n_rep; pdb[i] += (lay == "db") / n_rep
        shares.append(sum(x[0] for x in v) / n)
    return stale, latv, pdb, shares
