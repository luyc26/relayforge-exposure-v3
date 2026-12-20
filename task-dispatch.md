# RelayForge browser recovery — only human dispatch

You are the lead seat for our reusable autonomous software factory. Deliver all four Exposure stages into separate complete folders, with every configured seat participating.

Workspace root: `/home/yclu/workspace`
Working folder: `/home/yclu/workspace/projects/starfield-buildathon-2026`
Track: `exposure`
New result repository: `/home/yclu/workspace/projects/relayforge-v3`
Previous agent-produced reference repository, read-only: `/home/yclu/workspace/projects/relayforge-v2`

The new business repository starts empty. For the current stage only, you may inspect and copy its previous agent-produced output from the reference repository as a baseline, then satisfy the current authorized specification. Never inspect a later specification or later reference stage before the current stage is accepted and frozen. Once a later specification is opened, never change, restore, or recommit an earlier stage. Build each stage cumulatively from the accepted previous stage in the new repository.

Specifications: `/home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/spec/stage-1.md` through `stage-4.md`. Deliver into `stage-1/`, `stage-2/`, `stage-3/`, and `stage-4/`; each needs its own Dockerfile, RUN.md, and complete source.

Previous clean official evidence is at `/home/yclu/workspace/outputs/dark-factory/verification-v2-all/summary.json` and the adjacent stage logs. It showed Stage 1, Stage 3, and Stage 4 samples passing, but Stage 2's real-browser dashboard test timed out in every cumulative folder. Treat this as a reproducible current defect to diagnose and fix during Stage 2. Preserve the correction when constructing the new Stage 3 and Stage 4 folders. Do not guess a patch from the symptom; inspect the actual current implementation and browser behavior.

This dispatch is the only human input. Do not ask the human for clarification, approval, debugging hints, design choices, or another run. Resolve choices inside the room. If blocked, preserve the current revision, exact error, and partial evidence; never claim success without running the required checks.

Ensure all four configured seats are present before the first handoff. Give every seat the complete current task and specification, absolute paths, scoped ownership, and required evidence. Split long handoffs into numbered direct parts and confirm all parts arrived before work or review begins. Use literal @handles.

Distribute meaningful work between the engineering seats. The Systems Engineer owns core behavior, persistence, regression behavior, and internal interfaces. The Product Engineer owns HTTP wiring, the dashboard, browser behavior, packaging, and integration. Neither may leave placeholders or unwired interfaces. Commit coherent increments with seat identities and full revisions.

Use `/home/yclu/workspace/tmp/dark-factory-venv/bin/python` for service processes and real HTTP checks. A compatible browser runtime has been installed and smoke-tested at `/home/yclu/workspace/tmp/dark-factory-browser-venv/bin/python`; set `PLAYWRIGHT_BROWSERS_PATH=/home/yclu/workspace/tmp/xdg_cache/ms-playwright` when using it. It includes pytest-playwright. Browser-based user-interface requirements require an actual browser interaction check: load the page, enter the token, click the control, and observe the required visible result. DOM presence, static HTML inspection, or another seat's report alone is not independent browser acceptance. Also exercise concurrent requests and process-restart durability when relevant.

The Quality Engineer must independently inspect and run the current integrated revision, including a real browser check for every stage with dashboard requirements. Do not accept based only on other seats' reported results. A missing browser, an unrun UI check, a wrong revision, or a test-runner failure is a validation blocker, not a passing result. Report exact commands and observed results. Evidenced defects return through the room for correction and independent re-verification; do not manufacture rejection when sound work passes.

Process every message once and avoid acknowledgement loops. Do not repeat stale verdicts or request a verdict already issued for the current full revision. Maintain `DELIVERY-LEDGER.md` with scope, current committed revision, checks, quality verdict, and frozen status. Before every transition and the final report, inspect the actual current revision and latest evidence. A stale blocker never overrides a later verified fix, and an acceptance for an older revision never accepts the current one.

Official check pattern, when infrastructure permits:

`/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m harness run --track exposure --repo /home/yclu/workspace/projects/relayforge-v3 --stage N --out /home/yclu/workspace/outputs/dark-factory/checks-v3/sN-01`

Use a fresh output directory for each attempt and one resource-intensive check at a time. Docker permission may be unavailable on this host; preserve the exact error and never claim container success without running it. The human runs clean isolated checks only after the room's final report.

Build to specifications, not visible checks or guessed hidden tests. Preserve restart durability, cumulative behavior, and strict stage boundaries. Finish only when all four stages have current accepted revisions or a genuine current blocker prevents progress. The final report must include full committed revisions, checks actually run and results, unresolved risks, measured elapsed time, and available model usage or cost.

@Delivery Manager
