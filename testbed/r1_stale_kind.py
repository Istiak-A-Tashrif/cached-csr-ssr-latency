#!/usr/bin/env python3
"""Revision R1, item 9 (retrospective, existing logs). Reviewer 1: a stale CSR view whose browser entry is
older than S is corrected one round trip later by TanStack's background refetch, whereas a stale SSR view
from the framework's stale-while-revalidate entry stays stale for the whole view. How were the stale views
of each block split between these mechanisms?

Per stale view (oracle as evaluateR.py), the mechanism, from the displayed response and the view's requests:
  csr_cache_refetch   CSR: cached data shown, background refetch issued (self-correcting: the refetched
                      data replaces it about one round trip later, if it is fresh)
  csr_cache_kept      CSR: cached data shown, no refetch (entry younger than S): stale for the whole view
  ssr_framework       SSR: framework-cache entry shown (stale-while-revalidate or push survivor): whole view
  via_api             data fetched for this view (Redis TTL entry or DB read): whole view
Also: the evaluator's serving-layer label for csr_cache_refetch views was the refetch's API outcome, not the
browser cache; counts of these views are reported (the label correction itself is in r1_relabel.py).
Output: results/r1/stale_kind.json"""
import bisect, collections, json, os

here = os.path.dirname(os.path.abspath(__file__)); R = os.path.join(here, "results")
TAGS = ["revT", "revR", "revB2T", "revB2R", "revHT", "revHR", "revCCT", "revCCR", "cdT", "cdR"]


def main():
    api_rid, api_resp = {}, {}
    for l in open(os.path.join(R, "api.jsonl")):
        x = json.loads(l)
        if x.get("reqId"): api_rid[x["reqId"]] = x
        if x.get("respId"): api_resp[x["respId"]] = x
    writes = collections.defaultdict(lambda: collections.defaultdict(list))
    for l in open(os.path.join(R, "writes.jsonl")):
        w = json.loads(l); writes[w["runId"]][w["productId"]].append(w["committed"])
    for d in writes.values():
        for v in d.values(): v.sort()
    out = {}
    for tag in TAGS:
        p = os.path.join(R, f"{tag}-runs.jsonl")
        if not os.path.exists(p): continue
        runs = {json.loads(l)["runId"]: json.loads(l) for l in open(p)}
        cnt = collections.Counter(); per_mode = collections.Counter()
        for l in open(os.path.join(R, f"{tag}.jsonl")):
            v = json.loads(l)
            if v.get("runId") not in runs or "error" in v: continue
            run = runs[v["runId"]]; W = writes[v["runId"]]
            stale = False
            for pid, shown in v["rows"]:
                key = str(pid)
                if key not in run["stock0"]: continue
                stale |= shown != run["stock0"][key] + bisect.bisect_right(W.get(pid, []), v["wall"])
            per_mode[v["mode"]] += 1
            if v["mode"] == "csr":
                if not v["tqRids"]: kind = "csr_cache_kept"
                else:
                    x = api_rid.get(v["tqRids"][-1])
                    kind = "csr_cache_refetch" if x is not None and x.get("respId") != v.get("resp") else "via_api"
            else:
                x = api_resp.get(v.get("resp"))
                kind = "ssr_framework" if x is not None and x["ts"] < v["wall"] - v["domMs"] else "via_api"
            cnt[(kind, stale)] += 1
        n_stale = sum(c for (k, s), c in cnt.items() if s)
        row = {k: {"views": cnt[(k, True)] + cnt[(k, False)], "stale": cnt[(k, True)]} for k in
               ("csr_cache_refetch", "csr_cache_kept", "ssr_framework", "via_api")}
        row["stale_views"] = n_stale; row["views"] = sum(cnt.values())
        row["self_correcting_share_of_stale"] = cnt[("csr_cache_refetch", True)] / n_stale if n_stale else None
        out[tag] = row
        print(f"{tag:7} views {row['views']:6} stale {n_stale:5}  self-correcting {row['csr_cache_refetch']['stale']:4} "
              f"({100 * (row['self_correcting_share_of_stale'] or 0):.1f}% of stale)  csr kept {row['csr_cache_kept']['stale']:5}"
              f"  ssr framework {row['ssr_framework']['stale']:5}  via api {row['via_api']['stale']:5}")
    os.makedirs(os.path.join(R, "r1"), exist_ok=True)
    json.dump(out, open(os.path.join(R, "r1", "stale_kind.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
