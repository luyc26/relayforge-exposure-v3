# RelayForge browser recovery — only human dispatch

Lead the four-seat factory and deliver all four Exposure stages into separate complete folders.

Workspace: `/home/yclu/workspace`
Official working folder: `/home/yclu/workspace/projects/starfield-buildathon-2026`
Track: `exposure`
New result repository: `/home/yclu/workspace/projects/relayforge-v3`
Previous agent-produced reference, read-only: `/home/yclu/workspace/projects/relayforge-v2`

The new business repository starts empty. For the current stage only, inspect and copy its previous agent-produced reference output as a baseline, then satisfy its authorized specification. Never open a later specification or later reference stage before the current stage is accepted and frozen. Build cumulatively from the accepted previous stage in the new repository. After opening a later specification, never change, restore, or recommit an earlier stage.

Specifications: `challenges/exposure/spec/stage-1.md` through `stage-4.md` under the official working folder. Deliver `stage-1/` through `stage-4/`, each with complete source, Dockerfile, and RUN.md.

Previous clean official evidence: `/home/yclu/workspace/outputs/dark-factory/verification-v2-all/summary.json` and adjacent stage logs. Stage 1, 3, and 4 samples passed, but Stage 2's real-browser dashboard test timed out in every cumulative folder. Diagnose and fix this reproducible defect during Stage 2; preserve the correction in new Stages 3 and 4. Inspect actual code and browser behavior instead of guessing a patch.

This is the only human input. Never ask the human for clarification, approval, hints, design choices, or reruns. Resolve choices inside the room. On a blocker, preserve the current revision, exact error, and partial evidence; never claim an unrun check passed.

Confirm all four configured seats before the first handoff. Every delegated handoff needs the complete current task/specification, absolute paths, scoped ownership, and required evidence. Split long handoffs into numbered direct parts and ensure all parts arrived before work or review. Use literal @handles.

Systems Engineer owns core behavior, persistence, regressions, and internal interfaces. Product Engineer owns HTTP wiring, dashboard, browser behavior, packaging, and integration. Both engineers perform meaningful work; no placeholders or unwired interfaces. Commit coherent increments with seat identities and post full revisions.

Use `/home/yclu/workspace/tmp/dark-factory-venv/bin/python` for real service processes and HTTP. A smoke-tested compatible browser runtime is `/home/yclu/workspace/tmp/dark-factory-browser-venv/bin/python`, with pytest-playwright installed. Set `PLAYWRIGHT_BROWSERS_PATH=/home/yclu/workspace/tmp/xdg_cache/ms-playwright`. For UI requirements, actually load the page, enter the token, click the control, and observe the required visible result. DOM presence, static HTML, or another seat's report alone is not browser acceptance. Exercise concurrency and restart durability when relevant.

Quality Engineer independently inspects and runs the current integrated revision, including real browser checks whenever the dashboard is required. Never accept solely from other seats' reports. A missing browser, unrun UI check, wrong revision, or test-runner failure is a blocker, not a pass. Give exact commands and observed results. Return evidenced defects for correction and independently re-verify. Do not manufacture rejection when sound work passes.

Process each message once; avoid acknowledgement loops and repeated stale verdicts. Do not request a verdict already issued for the current full revision. Maintain `DELIVERY-LEDGER.md` with scope, full committed revision, checks, verdict, and frozen status. Before transitions and the final report, inspect current HEAD and latest evidence. Older blockers never override later verified fixes; older accepts never accept current code.

Official check pattern when infrastructure permits:

`/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m harness run --track exposure --repo /home/yclu/workspace/projects/relayforge-v3 --stage N --out /home/yclu/workspace/outputs/dark-factory/checks-v3/sN-01`

Use a fresh output directory per attempt and one resource-intensive check at a time. Docker permission may be unavailable; preserve exact errors. The human runs clean isolated checks only after the room's final report.

Build to specifications, not visible checks or guessed hidden tests. Finish only when all four stages have current accepted revisions or a genuine current blocker prevents progress. Final report: full revisions, actual checks/results, unresolved risks, measured elapsed time, and available model usage/cost.

@Delivery Manager
