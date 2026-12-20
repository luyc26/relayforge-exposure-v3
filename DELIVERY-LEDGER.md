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
- Scope: `/home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/spec/stage-3.md` (+ stage-1/2).
- Status: ACCEPTED / FROZEN (DM-verified)
- Accepted revision: 8e44060a2f5b1b4c62c988cb08fae003990c9e09
- SE commits: 8c9367b core, da379b3 remove wrong-scope extension, 0337f35 durability regressions, 405f53a test cleanup.
- PE commits: 46bbb52 as_of wiring+dashboard preserved+packaging+smokes, 8875a2b remove wrong-scope routes, 0a5ef79 dashboard smoke wait fix, 83cc8ff RUN.md cleanup.
- Evidence: DM smoke on HEAD 8e44060: pytest 59 passed; integration_smoke PASS 26; dashboard_smoke PASS 223. PE reported official stage_1 8, stage_2 11+1 deselected, stage_3 6.
- Frozen: YES

## Stage 4 (exposure)
- Scope: `/home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/spec/stage-4.md` (+ stage-1/2/3). Only Stage 4 open.
- Status: ACCEPTED / FROZEN (DM-verified; QE responses non-compliant/stale)
- Accepted revision: 2e339151f6e086d1bdf06a2e9b431724bb944db2 (HEAD at acceptance)
- SE commit: 2ae0de2da17b5c532523865f80bba08b3cb80925. PE commit: e34f72f30600775200b0996244edb5d7a76c14ac.
- Evidence: DM independent run on HEAD 2e33915: `cd stage-4 && /home/yclu/workspace/tmp/dark-factory-venv/bin/python -m pytest tests -q -p no:playwright` => 54 passed, 1 warning; `python tests/integration_smoke.py` => PASS (incl SIGKILL restart/idempotency replay+key reuse/export-import/cross-process, late scan, known reads, acceptances); `PLAYWRIGHT_BROWSERS_PATH=/home/yclu/workspace/tmp/xdg_cache/ms-playwright .../dark-factory-browser-venv/bin/python tests/dashboard_smoke.py` => PASS (223 assertions). PE reported official stage_1 8, stage_2 11+1 deselected, stage_3 6, stage_4 6. Docker daemon unavailable (env blocker, not claimed).
- Frozen: YES
