# RelayForge — Exposure browser recovery run

RelayForge is a four-seat autonomous software factory using BAND and OpenCode. This run is built in a fresh BAND room and a fresh result repository. Agents may use only the currently authorized stage from the previous agent-produced run as a read-only baseline; every correction, integration, review, and acceptance happens in the new room.

## Repository contents

- `FACTORY.md` — reusable architecture, roles, costs and failure handling.
- `mandates/` — generic reusable instructions for each configured seat.
- `factory/agent.py` — common persistent-identity launcher.
- `factory/task-dispatch.md` — the only human task dispatch for this run.
- `room.json` — complete room evidence, added after the run.
- `usage.json` — actual model usage, generated from the OpenCode session database.
- `stage-1/` through `stage-4/` — each completed stage's own source, Dockerfile and RUN.md.
- `.github/workflows/verify.yml` — official offline and clean isolated verification.

The current factory uses four independent persistent roles: `iceman-free` for coordination, `subq-savant-1.4-free` for systems and product implementation, and `nemotron-3.5-lightning-free` for independent quality review. Browser-based UI checks require actual browser interaction on the current revision.

No credentials or private configuration are committed. Final claims, actual checks and residual risks are recorded only after the corresponding evidence exists.
