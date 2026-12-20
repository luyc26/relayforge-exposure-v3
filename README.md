# RelayForge — Exposure browser recovery run

RelayForge is a four-seat autonomous software factory using BAND and OpenCode. This run is built in a fresh BAND room and a fresh result repository. Agents may use only the currently authorized stage from the previous agent-produced run as a read-only baseline; every correction, integration, review, and acceptance happens in the new room.

## Repository contents

- `FACTORY.md` — reusable architecture, roles, costs and failure handling.
- `mandates/` — generic reusable instructions for each configured seat.
- `factory/agent.py` — common persistent-identity launcher.
- `task-dispatch.md` — the only human task dispatch for this run.
- `room.json` — complete official room export, added after the run.
- `usage.json` — actual model usage, aggregated per assistant message and cross-checked against session totals.
- `stage-1/` through `stage-4/` — each completed stage's own source, Dockerfile and RUN.md.
- `.github/workflows/verify.yml` — official offline and clean isolated verification.
- `relayforge-v3-history.bundle` — verified original Git history used for the append-only public import.

## Verified official result

[GitHub Actions run 50656850042](https://github.com/luyc26/relayforge-exposure-v3/actions/runs/50656850042) completed successfully against public revision `30b9020382ac10abaf3226958cdc546b62068b6b`.

- Official isolated `share` is `1.0` for every stage folder.
- `highest_contiguous` is respectively `1`, `2`, `3`, and `4`.
- Stage 4's cumulative visible suites pass **32/32**, including the real Chromium dashboard interaction.
- The run's `verification-stage-all` artifact contains the official summary, per-stage reports, counts, and logs.

This documentation-only update does not alter any `stage-1/` through `stage-4/` content. Official `preview=true` results cover the shipped visible checks; they do not imply hidden-test or award guarantees.

The current factory uses four independent persistent roles: `iceman-free` for coordination, `subq-savant-1.4-free` for systems and product implementation, and `nemotron-3.5-lightning-free` for independent quality review. Browser-based UI checks require actual browser interaction on the current revision.

No credentials or private configuration are committed. Final claims, actual checks and residual risks are recorded only after the corresponding evidence exists. Some Stage 3/4 quality replies were non-compliant or stale; those cases are disclosed in `DELIVERY-LEDGER.md` and the coordinator re-ran the required checks before acceptance. Post-report unauthorized implementation is excluded from the accepted public history.
