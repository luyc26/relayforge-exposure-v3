# Exposure — Stage 3: build and run

The service is an HTTP API plus the operations dashboard at `GET /dashboard`.
Docker is the delivery path; the image needs network while it builds and none
while it runs.

## Build

From the repository root (the build context is `stage-3/`, which holds the
`Dockerfile`, `app/`, `requirements.txt` and `.dockerignore`):

```sh
docker build -t exposure-stage3 ./stage-3
```

## Run

`PORT` selects the listening port; the harness starts the image with
`-e PORT=<port>` and a port mapping:

```sh
docker run -d --name exposure-stage3 \
  --cpus 2 --memory 3g \
  -e PORT=8080 \
  -p 127.0.0.1:8080:8080 \
  exposure-stage3
```

Check it is up (200 within 60 s of start) and that the dashboard is served:

```sh
curl -sS -i http://127.0.0.1:8080/health
curl -sS http://127.0.0.1:8080/dashboard | grep dashboard-token
```

State lives in `/data` inside the container, so it survives a restart of the
container — including one that gives the process no chance to shut down:

```sh
docker restart --signal KILL exposure-stage3
curl -sS http://127.0.0.1:8080/health
```

Stop and remove:

```sh
docker rm -f exposure-stage3
```

## Run without Docker (development)

```sh
cd stage-3
PORT=8080 EXPOSURE_DATA_DIR=/tmp/exposure-data \
  /home/yclu/workspace/tmp/dark-factory-venv/bin/python \
  -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

`EXPOSURE_DATA_DIR` chooses the state directory (default `/data`, falling back
to `stage-3/data` when `/data` is not writable). Point it outside the repository
so no state is written into version control.

## Integration smoke

`tests/integration_smoke.py` starts the real service process with `PORT` in its
environment, exercises the Stage 3 HTTP surface (requires/via, as_of reads,
dashboard and, when the core provides them, snoozes/acknowledgements), SIGKILLs it, restarts it on the same state directory, and imports an
export into a second process:

```sh
cd stage-3
/home/yclu/workspace/tmp/dark-factory-venv/bin/python tests/integration_smoke.py
```

## Dashboard browser check

`tests/dashboard_smoke.py` starts the service, plays a fleet over real HTTP, and
drives `GET /dashboard` in Chromium: token entry, open, every `data-testid`
contract, the ecosystem filter, refresh, error and error recovery. It needs the
browser runtime (Playwright plus a matching Chromium):

```sh
cd stage-3
PLAYWRIGHT_BROWSERS_PATH=/home/yclu/workspace/tmp/xdg_cache/ms-playwright \
  /home/yclu/workspace/tmp/dark-factory-browser-venv/bin/python tests/dashboard_smoke.py
```

## Local tests

The SE core suite and the PE HTTP contract suite need no browser:

```sh
cd stage-3
/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m pytest tests -p no:playwright -q
```

## Official checks

The venv also has `pytest-playwright` installed, whose `--base-url` option
collides with the harness's; disable that plugin for the non-browser sample
tests or pytest exits before collecting anything. With a service running at
`http://127.0.0.1:8080`:

```sh
/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m pytest \
  /home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/test/stage_2 \
  --base-url http://127.0.0.1:8080 -p no:playwright -q -k "not dashboard"
```

The sample's `test_the_dashboard_shows_the_summary` needs pytest-playwright's
`page` fixture, which cannot be loaded in the same process as the harness plugin
because both register `--base-url`; the dashboard is therefore checked with the
real browser by `tests/dashboard_smoke.py` above.

Or through the harness itself (no Docker needed against an already running
service):

```sh
cd /home/yclu/workspace/projects/starfield-buildathon-2026
/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m harness run \
  --track exposure --base-url http://127.0.0.1:8080 --stages 2 --mode host \
  --out /tmp/harness-run
```

Full harness run from the submission repository (builds the image, starts the
container, runs the stage's suite):

```sh
cd /home/yclu/workspace/projects/starfield-buildathon-2026
/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m harness run \
  --track exposure --repo /home/yclu/workspace/projects/relayforge-v3 \
  --stage 2 --mode host
```
