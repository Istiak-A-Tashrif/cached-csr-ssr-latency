# Protocol v5: think time, interleaved users, every cache stack (model R3)

Written on 3 Dec 2026, before any run of these blocks, in answer to the first-round reviews of TWEB-26-0131. Hashes of this file, the manifests and the code are in `protocol/FROZEN_V5.json`. The hash record includes the freeze timestamp. Model R3's calibration lines are frozen after the calibration block and before any other block, in `results/modelR3.frozen.json`, and recorded in the calibration log before the remaining blocks. Rules are those of protocols v1 and v3 unless stated here.

## Why

Every earlier block ran 16 users one after another, with no pause between actions. Every TTL layer of a candidate shared one value τ. Framework push invalidation was only ever stacked on Redis push. Reviewer 1 pointed out three consequences:
- with zero think time, the gap between a user's views is the response latency itself, which ties read spacing to the RTT and to the server work;
- a browser TTL of 5 s or more never expired inside a 3–5 s session;
- six of the fifteen layer combinations were never measured, including framework push over a Redis TTL cache.

The model R2 also had no rule for that last stack. On the simulator, its fresh-refill assumption mispredicts the stale share of that stack by up to 0.75 (`results/r1/mixed.json`).

Protocol v5 measures what the earlier blocks could not, and tests a model built for it:
- users who wait a think time after every view, run interleaved;
- separate TTLs per layer, including asymmetric pairs;
- all fifteen layer combinations, including both frameworks' real defaults;
- how long a stale view stays stale on screen.

## Model R3 (`modelR3.py`, `predict_runR3.py`)

R3 is the session timeline as an event-level Monte Carlo:
- It samples the write times of the declared process.
- It keeps exact per-entry state in every layer, and each write purges push-invalidated entries.
- It averages over write realizations.

Its transition rules are listed in `modelR3.py`, and they generalize R2's:
- every layer has its own TTL;
- a framework-push miss reads through Redis's own state;
- users run in K slots on one clock;
- background refreshes are separate events.

R2's mean-field step is not used. On the earlier blocks R2 is within 0.003 of the exact simulator in stale share and within 0.009 in P(db) (`results/r1/eventsim.json`).

Primary predictions use only the access distribution: 8 sampled session sets with sampled exponential think times of the declared mean, and 250 write realizations each. These drive the selector and criteria W and L. The run's declared sessions and think times (1000 realizations) give the per-view serving-layer distributions for criteria O and the per-(cell, action) latency for L1 and L2.

**Calibration (block calibV5, no writes).** There are 9 structures × RTT {50, 250} ms × seeds {1100, 1101}, so 36 runs. S = R = 3 s, T = 6 s, think-time mean 300 ms, one slot.

From these runs `freezeR3.py` fits two least-squares lines in the client RTT for each (mode, action, outcome class):
- the display-to-display gap minus the preceding think time;
- the data-visible latency.

It also records the serving-layer frequencies used as the O2 reference.

The testbed images were rebuilt on 3 Dec 2026 from the pinned versions (Next.js 16.1.1, React 19.2.3, TanStack Query 5.90.15, Playwright 1.56.1). Transitive npm dependencies are not locked, so R3 does not reuse the October calibration.

**Checks before the freeze.** Neither check uses test data.
- R3 run without think time in one slot agrees with R2 on every earlier catalogue block: per cell within 0.01 in stale share and P(db), and within 0.5% in latency (`r1_r3_regress.py`).
- At most three development versions of R3 or its code are allowed. Block v5Dev checks only the pipeline.

## Candidates (`make_manifests_v5.py`)

There are 30 candidates, covering all 15 layer combinations: CSR browser {off, TTL} × Redis {off, TTL, push}, and SSR framework {off, TTL, push} × Redis {off, TTL, push}.

- **No TTL:** CSR off/off; SSR off/off (Next.js 16's fetch default); SSR push/push; CSR off/push; SSR off/push; SSR push/off.
- **TanStack Query's default:** staleTime S = 0 without Redis.
- **One TTL layer:**
  - browser or framework TTL of 2 or 10 s, without Redis;
  - Redis TTL of 10 or 60 s, without an upper cache.
- **Two layers:**
  - browser or framework TTL / Redis TTL at (2, 10), (10, 10), (2, 60) and (10, 60) s;
  - browser or framework TTL of 2 or 10 s over Redis push;
  - framework push over Redis TTL of 10 or 60 s;
  - the long-TTL baseline of the earlier blocks, SSR R = T = 60 s.

Every run has 16 users × 12 actions over 8 pages of 25 products. Users run in 4 slots: user u is in slot u mod 4, and slots start 750 ms apart. Think times are exponential with the block's mean, drawn per view from the run's seed. Writes are seeded per run.

## Blocks

| Block | Seeds | Client RTT | d | Writes | Zipf α | Think mean | Runs | Use |
|---|---|---|---|---|---|---|---|---|
| calibV5 | 1100–1101 | 50, 250 ms | 0 | none | 0.6 | 0.3 s (1 slot) | 36 | calibration |
| v5Dev | 1120 | 100 ms | 25 ms | Poisson 1.8/s | 0.7 | 2 s | 6 | pipeline check only, never scored |
| v5PilotT | 1121 | 130 ms | 35 ms | Poisson 2.0/s | 0.9 | 3 s | 30 | tuning baseline (one run per candidate) |
| v5PilotR | 1122 | 70 ms | 20 ms | Poisson 1.4/s | 0.5 | 4.5 s | 30 | tuning baseline |
| v5T | 1130–1133 | 130 ms | 35 ms | Poisson 2.0/s | 0.9 | 3 s | 120 | test |
| v5R | 1170–1173 | 70 ms | 20 ms | Poisson 1.4/s | 0.5 | 4.5 s | 120 | replication |

No seed in 1100–1299 was used before; the highest earlier seed is 1020. No condition of v5T or v5R was used for calibration or development.

## Criteria (`evaluateR3.py`)

These are the criteria of the 27-candidate blocks of protocols v1 and v3, with the definitions in `evaluateR3.py`:
- **W1–W5:** stale share at the display instant.
- **L1, L2:** latency.
- **O1, O1′, O2, O3:** serving layers. For structures not calibrated, the O2 reference is the calibration frequencies per mode, action and revisit flag, restricted to the layers the structure can produce.
- **B4a:** the point selector's mean regret is at most 5% over feasible decisions.
- **B4b:** the point selector makes no confirmed violation.

The limits ε are {0.05, 0.10, 0.25, 0.50}, applied to all 30 candidates and to the 23 TTL-only candidates (8 decisions per block).

One labelling rule differs from the earlier evaluators. It was found in the old data (`r1_relabel.py`), where the error worked against the model. A CSR view that shows browser-cached data while TanStack refetches in the background is labelled a browser hit, not the refetch's API outcome.

**Reported, not gated:**
- baselines: one-pilot-run tuning, the long-TTL policy, TanStack's default, SSR without caches and CSR without caches;
- the stale-on-screen share per cell, observed against predicted. It is the share of a view's time on screen, from display to the user's next action, during which a displayed value differs from the database;
- the share of views whose request interval overlapped another slot's. R3 does not model contention.

## Acceptance

R3 is accepted for think time, interleaving and the full set of stacks if v5T and v5R both pass every gated criterion. Blocks run once, in the order calibV5, v5Dev, v5PilotT, v5PilotR, v5T, v5R (`run_v5.sh`), with R3 frozen between calibV5 and v5Dev.

A failure is reported as such. It is not retested on these blocks with another model, criterion or limit.

A harness error record excludes the entire run from scoring. The evaluator lists excluded run IDs and fails W4 if they exceed 5% of the manifest runs. A missing run without a harness error, incomplete views in an included run, or a candidate with no usable run makes the block unscorable and prevents acceptance.
