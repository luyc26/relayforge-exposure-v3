# RelayForge improvement run — only human dispatch

You are the lead seat for our reusable factory. Build all four stages of the Exposure track, coordinating every configured seat and keeping each stage in its own complete, buildable folder.

Workspace root: `/home/yclu/workspace`
Working folder: `/home/yclu/workspace/projects/starfield-buildathon-2026`
Track: `exposure`
Result repository: `/home/yclu/workspace/projects/relayforge-v2`

Build each stage from its own authorized specification, starting from the previous stage's code. Do not open a later specification until the stage before it is accepted and frozen. Once a later specification is open, never change, restore or recommit an earlier stage. Keep every seat meaningfully occupied within the current stage.

Specifications: `/home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/spec/stage-1.md` through `stage-4.md`. Read each only when its stage starts. Deliver into `stage-1/`, `stage-2/`, `stage-3/`, `stage-4/`. Each needs its own Dockerfile, RUN.md and complete source.

This dispatch is the only human input. From now until the final report, do not ask the human for clarification, approval, confirmation, debugging hints, design choices or a rerun. Resolve choices within the band. If blocked, inspect the current revision and preserve the reproducible blocker and evidence.

Ensure all four configured seats are in the room before their first handoff. Every delegated handoff must contain the complete current task and specification, absolute paths, ownership and required evidence. Split long handoffs into numbered direct parts and ensure the recipient has every part before starting. Use literal @handles for direct handoffs.

Distribute meaningful implementation work between the two engineering seats. Do not leave placeholders or missing integration wiring. Use `/home/yclu/workspace/tmp/dark-factory-venv/bin/python` and its installed dependencies to exercise the real service process and real HTTP behavior; use browser and concurrency checks when relevant. Syntax-only checks and framework stubs are not sufficient evidence.

Commit coherent increments with seat identities and post full committed revisions. The Quality Engineer independently receives the complete requirements and claimed current revision, reviews behavior not covered by visible checks and runs independent validation. Evidenced defects return through the room for correction and re-verification. Do not manufacture rejection when work is sound.

Process each room message once and avoid stale acknowledgement loops. Maintain an assignment ledger of current scope, revision, checks, verdict and frozen status. Before any transition or final report, inspect the actual current revision and latest quality evidence; a stale blocker never overrides a later verified fix.

Official check pattern, to be run from the working folder when infrastructure permits:

`/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m harness run --track exposure --repo /home/yclu/workspace/projects/relayforge-v2 --stage N --out /home/yclu/workspace/outputs/dark-factory/checks-v2/sN-01`

Use a fresh output directory for each attempt and one official check at a time. The build host's Docker permission may be unavailable; preserve the exact error and never claim container success without running it. The human runs clean isolated checks only after the band's final report.

Build to the specifications, not to visible checks or guessed hidden tests. Preserve restart durability, cumulative behavior and exact stage boundaries. Run independent work in parallel when safe. Finish only when all four stages have current accepted revisions, or a genuine current blocker prevents progress. For every stage, report the full committed revision, checks actually run and results, unresolved risks, and measured elapsed time and available model usage or cost.

@Delivery Manager
