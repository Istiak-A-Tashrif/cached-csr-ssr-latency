#!/usr/bin/env python3
"""Revision R1, item 10 (retrospective re-scoring, no new data): Table 4's write-process blocks (revB2T,
revB2R) scored separately per write process (periodic, onoff, trace).

The frozen evaluator (evaluateR.py) is executed unchanged except for two textual substitutions, both
asserted below: the block's runs are filtered to one write process, and the output goes to
results/r1/<tag>-<kind>-evaluation.json instead of overwriting the frozen block's evaluation.
usage: python3 r1_split_b2.py            (all six block x process combinations)"""
import contextlib, io, json, os, sys

here = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(here, "evaluateR.py")).read()
A = 'runs = {r["runId"]: r for r in jl(f"{t}-runs.jsonl")}'
B = 'json.dump(out, open(os.path.join(R, "revision", f"{tag}-evaluation.json"), "w"), indent=1)'
assert SRC.count(A) == 1 and SRC.count(B) == 1


def score(tag, kind):
    src = SRC.replace(A, A[:-1] + f' if r["proc"].get("kind") == {kind!r}' + "}")
    src = src.replace(B, f'json.dump(out, open(os.path.join(R, "r1", f"{{tag}}-{kind}-evaluation.json"), "w"), indent=1)')
    os.makedirs(os.path.join(here, "results", "r1"), exist_ok=True)
    argv, sys.argv = sys.argv, [os.path.join(here, "evaluateR.py"), tag]
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(src, "evaluateR.py", "exec"), {"__name__": "__main__", "__file__": os.path.join(here, "evaluateR.py")})
    finally:
        sys.argv = argv
    return json.load(open(os.path.join(here, "results", "r1", f"{tag}-{kind}-evaluation.json"))), buf.getvalue()


if __name__ == "__main__":
    for tag in ("revB2T", "revB2R"):
        for kind in ("periodic", "onoff", "trace"):
            ev, text = score(tag, kind)
            c = ev["criteria"]
            pick = lambda k: next(v for kk, v in c.items() if kk.startswith(k))
            print(f"{tag} {kind:8}  " + "  ".join(f"{k} {'ok' if pick(k)[0] else 'FAIL'} ({pick(k)[1][:60]})" for k in ("W1", "W2", "W3", "L1", "O2", "O3")))
            print(f"{'':16}O1 {'ok' if pick('O1')[0] else 'FAIL'}: {pick('O1')[1][:400]}")
