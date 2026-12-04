#!/bin/sh
# Protocol v5 (PROTOCOL_V5.md). Stage 1: calibration only. R3 is then frozen and committed (freezeR3.py)
# before stage 2 runs the remaining blocks in order.
set -e
cd "$(dirname "$0")/.."
unset COMPOSE_FILE APP
python3 protocol/freeze_v5.py --verify
case "$1" in
  calib) blocks="calibV5" ;;
  rest)  test -f results/modelR3.frozen.json || { echo "freeze R3 first"; exit 1; }
         blocks="v5Dev v5PilotT v5PilotR v5T v5R" ;;
  *) echo "usage: run_v5.sh calib|rest"; exit 2 ;;
esac
for b in $blocks; do
  echo "== $b $(date -u +%FT%TZ)"
  node harness.mjs "$b" >> "results/$b.log" 2>&1
  python3 - "$b" <<'PYTHON'
import json
from pathlib import Path
import sys

tag = sys.argv[1]
expected = {r["runId"] for r in json.loads(Path(f"protocol/{tag}.json").read_text())["runs"]}
path = Path(f"results/{tag}-runs.jsonl")
actual = {json.loads(line)["runId"] for line in path.read_text().splitlines()} if path.exists() else set()
if actual != expected:
    raise SystemExit(f"{tag}: {len(expected - actual)} missing runs, {len(actual - expected)} unexpected runs")
PYTHON
done
echo "== done $(date -u +%FT%TZ)"
