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
- Accepted revision: 62a9d5171e85c9ced93943e24c50b0613dea38bb
- SE commits: 2d14709, af105f1. PE commit: 5939a6a.
- QE verdict: ACCEPT for HEAD 62a9d51 (independent). Evidence: 56 passed; integration_smoke 39/39; dashboard_smoke 223/223; official stage-2 sample 11 passed,1 deselected.
- Frozen: YES

## Stage 3 (exposure)
- Scope: `/home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/spec/stage-3.md` (+ stage-1/2). Only Stage 3 open.
- Status: REVIEW PENDING
- Baseline: copied from `/home/yclu/workspace/projects/relayforge-v2/stage-3` (read-only reference); pycache/data removed.
- Correction: wrong-scope snooze/acknowledgement/exception/acknowledged features removed. Spec-only scope: requires/via/plan rule 3-4/as_of/stage-2 import+as_of floor.
- SE commits: 8c9367b core, da379b3 remove wrong-scope extension, 0337f35 durability regressions, 405f53a test cleanup.
- PE commits: 46bbb52 as_of wiring+dashboard preserved+packaging+smokes, 8875a2b remove wrong-scope routes, 0a5ef79 dashboard smoke wait fix, 83cc8ff RUN.md cleanup.
- Evidence (PE, on/around HEAD): `pytest tests -q -p no:playwright` => 59 passed; integration_smoke PASS 26 checks (SIGKILL restart/idempotency/export-import); dashboard_smoke PASS 223 assertions (real browser); official stage_1 8 passed, stage_2 11 passed 1 deselected, stage_3 6 passed.
- DM smoke on HEAD 83cc8ff: `cd stage-3 && /home/yclu/workspace/tmp/dark-factory-venv/bin/python -m pytest tests -q -p no:playwright` => 59 passed, 1 warning.
- Current revision: 83cc8ffa70792e583ec89b3233db66a6882312cf (HEAD)
- Quality verdict: PENDING
- Frozen: NO

## Stage 4
- Not opened.
