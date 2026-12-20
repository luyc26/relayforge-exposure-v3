# Exposure — Stage 1: build and run

The service is an HTTP API only. Docker is the delivery path; the image needs
network while it builds and none while it runs.

## Build

From the repository root (the build context is `stage-1/`, which holds the
`Dockerfile`, `app/` and `requirements.txt`):

```sh
docker build -t exposure-stage1 ./stage-1
```

## Run

`PORT` selects the listening port; the harness starts the image with
`-e PORT=<port>` and a port mapping:

```sh
docker run -d --name exposure-stage1 \
  --cpus 2 --memory 3g \
  -e PORT=8080 \
  -p 127.0.0.1:8080:8080 \
  exposure-stage1
```

Check it is up (200 within 60 s of start):

```sh
curl -sS -i http://127.0.0.1:8080/health
```

State lives in `/data` inside the container, so it survives a restart of the
container — including one that gives the process no chance to shut down:

```sh
docker restart --signal KILL exposure-stage1
curl -sS http://127.0.0.1:8080/health
```

Stop and remove:

```sh
docker rm -f exposure-stage1
```

## Run without Docker (development)

```sh
cd stage-1
PORT=8080 EXPOSURE_DATA_DIR=/tmp/exposure-data \
  /home/yclu/workspace/tmp/dark-factory-venv/bin/python \
  -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

`EXPOSURE_DATA_DIR` chooses the state directory (default `/data`, falling back
to `stage-1/data` when `/data` is not writable). Point it outside the repository
so no state is written into version control.

## Official checks

With a service running at `http://127.0.0.1:8080`:

```sh
/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m pytest \
  /home/yclu/workspace/projects/starfield-buildathon-2026/challenges/exposure/test/stage_1 \
  --base-url http://127.0.0.1:8080 -q
```

Full harness run (builds the image, starts the container, runs the stage's
suite):

```sh
cd /home/yclu/workspace/projects/starfield-buildathon-2026
/home/yclu/workspace/tmp/dark-factory-venv/bin/python -m harness run \
  --track exposure --repo /home/yclu/workspace/projects/relayforge-v2 \
  --stage 1 --mode host
```
