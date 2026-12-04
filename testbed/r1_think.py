"""Retrospective sensitivity to think time and slot count on fixed catalogue sessions."""
import collections
import json
import math
from pathlib import Path
import random

from modelR3 import layer_cfg, simulate_once, sample_writes

RESULTS = Path(__file__).resolve().parent / "results"


def lines(path):
    with path.open() as stream:
        yield from map(json.loads, stream)


def observed_refetches():
    tags = ("revT", "revR", "revB2T", "revB2R", "revHT", "revHR", "revCCT", "revCCR")
    eligible = {}
    for tag in tags:
        eligible[tag] = {r["runId"] for r in lines(RESULTS / f"{tag}-runs.jsonl")
                         if r["mode"] == "csr" and r["fe"] == "ttl" and r["S"] >= 5}
    run_ids = set().union(*eligible.values())
    response_by_request = {r["reqId"]: r.get("respId") for r in lines(RESULTS / "api.jsonl")
                           if r.get("runId") in run_ids and r.get("reqId")}
    counts = {}
    for tag in tags:
        totals = collections.Counter()
        for view in lines(RESULTS / f"{tag}.jsonl"):
            if view.get("runId") not in eligible[tag] or "error" in view:
                continue
            if not view["tqRids"]:
                totals["browser_revisits"] += 1
                continue
            response = response_by_request.get(view["tqRids"][-1])
            if response is not None and view.get("resp") and response != view["resp"]:
                totals["browser_revisits"] += 1
                totals["background_refetch"] += 1
        counts[tag] = {"browser_revisits": totals["browser_revisits"],
                       "background_refetch": totals["background_refetch"]}
    return counts


def main():
    calibration = json.loads((RESULTS / "modelR2.frozen.json").read_text())
    with (RESULTS / "revT-runs.jsonl").open() as records:
        run = next(r for line in records if (r := json.loads(line))["cellName"].startswith("csr-fettl-rdttl-tau5-a1"))
    rtt = run["tcpPre"]["client_web"]
    sessions = run["users"]
    d = run["dbDelayMs"] / 1000

    def fit(table):
        def lookup(mode, action, outcome):
            row = calibration[table][f"{mode}|{action}|{outcome}"]
            return row["a"] + row["b"] * rtt
        return lookup

    scenarios = []
    for mean_seconds in (0, 1, 3, 5, 10):
        for slots in (1, 4):
            revisit_count = expiry_count = stale_count = view_count = 0
            for seed in range(200):
                rng = random.Random(seed)
                thinks = [[round(-1000 * mean_seconds * math.log1p(-rng.random()))
                           for _ in session] for session in sessions]
                horizon = sum(map(sum, thinks)) / 1000 + 120
                writes = sample_writes(run["proc"], run["pages"], horizon, random.Random(seed + 10000))
                writes["_horizon"] = horizon
                views = simulate_once(sessions, fit("gap"), fit("lat"), layer_cfg(run), rtt / 1000, d,
                                      writes, thinks, slots, 0.75 if slots == 4 else 0)
                revisit_count += sum(v["layer"] == "tq_hit" for v in views)
                expiry_count += sum(v["browser_refetch"] for v in views)
                stale_count += sum(v["stale"] for v in views)
                view_count += len(views)
            scenarios.append({"mean_think_seconds": mean_seconds, "slots": slots,
                              "expired_revisits": expiry_count / revisit_count,
                              "stale_share": stale_count / view_count})
    result = {"run": run["runId"], "scenarios": scenarios, "observed": observed_refetches()}
    (RESULTS / "r1/think.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
