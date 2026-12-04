#!/usr/bin/env python3
"""Protocol v5: hash the protocol, manifests and code into protocol/FROZEN_V5.json (before any v5 run)."""
import datetime, hashlib, json, os
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
files = ["protocol/PROTOCOL_V5.md", "protocol/make_manifests_v5.py", "protocol/run_v5.sh", "protocol/freeze_v5.py"] + \
        [f"protocol/{b}.json" for b in ("calibV5", "v5Dev", "v5PilotT", "v5PilotR", "v5T", "v5R")] + \
        ["modelR3.py", "predict_runR3.py", "freezeR3.py", "evaluateR3.py", "v5lib.py", "staleness.py", "writeproc.py",
         "harness.mjs", "client/runner.mjs", "r1_r3_regress.py"]
out = {"frozenAt": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
       "sha256": {f: hashlib.sha256(open(os.path.join(here, f), "rb").read()).hexdigest() for f in files}}
path = os.path.join(here, "protocol", "FROZEN_V5.json")
if "--verify" in os.sys.argv:
    with open(path) as handle:
        frozen = json.load(handle)
    if frozen["sha256"] != out["sha256"]:
        raise SystemExit("Protocol v5 files differ from the frozen record")
    raise SystemExit(0)

with open(path, "x") as handle:
    json.dump(out, handle, indent=1)
print(json.dumps(out, indent=1))
