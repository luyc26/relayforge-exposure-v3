# Delivery Ledger (relayforge-v3)

## Stage 1 (exposure)
- Scope: `/home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/spec/stage-1.md` (read in full).
- Status: ACCEPTED / FROZEN
- Accepted revision: e826abb7e56a9f6064292d217b442f4015a13c2b
- QE verdict: ACCEPT (independent).
- Evidence: SE 61 passed; PE harness/smoke pass; DM smoke 77 passed. Docker daemon unavailable (env blocker).
- Frozen: YES

## Stage 2 (exposure)
- Scope: `/home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/spec/stage-2.md` (+ stage-1).
- Status: ACCEPTED / FROZEN
- Accepted revision: 62a9d5171e85c9ced93943e24c50b0613dea38bb (HEAD)
- SE commits: 2d14709 (ecosystem versions, yank/freeze, slots, stage-1 import/idempotency fixes); af105f1 (strict ecosystem query param). 
- PE commit: 5939a6ae7c21d1654a35a0f5b1000ae054ce4bf0 (dashboard fix, browser/HTTP smokes, packaging).
- QE verdict: ACCEPT for HEAD 62a9d51 (independent). Evidence reported: stage-2 pytest 56/56 pass; integration_smoke 39/39 pass (SIGKILL restart/idempotency/yank/freeze/plan/export-import cross-process); dashboard_smoke real-browser Chromium 223/223 pass (token/open/refresh/error/summary/50 rows/filter/no-other-host); official stage-2 sample 11 passed,1 deselected (dashboard covered by browser smoke). Ecosystem filter validation confirmed (empty/unknown => 422; plain/wren/heron/crane accepted).
- DM smoke: stage-2 pytest 56 passed on HEAD.
- Frozen: YES

## Stage 3-4
- Not opened.

## Stage 3 (exposure)
- Scope: `/home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/spec/stage-3.md` (+ stage-1/2). Only Stage 3 open.
- Status: IN PROGRESS (BLOCKED - wrong-scope features committed)
- Baseline: copied from `/home/yclu/workspace/projects/relayforge-v2/stage-3` (read-only reference); pycache/data removed.
- Correction: earlier DM handoff parts were WRONG (invented snoozes/acknowledgements) — superseded. Authoritative spec is stage-3.md only (requires/via/plan rule 3-4/as_of/stage-2 import + as_of floor).
- PE commit: 46bbb5293642c8711c86dd0242a55299174ca0ea (as_of wiring + preserved dashboard/packaging/smokes).
- SE commit: 8c9367b372d3a5b7a3cea8eda0be61076df80436 includes required stage-3 core BUT also wrong-scope snooze/acknowledgement/exception/acknowledged behavior; must be removed.
- Current revision: 8c9367b (NOT reviewable; wrong scope present)
- Checks: prior SE/PE runs not acceptable for acceptance until wrong-scope removed and rerun.
- Quality verdict: PENDING
- Frozen: NO
