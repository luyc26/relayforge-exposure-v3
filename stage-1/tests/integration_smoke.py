#!/usr/bin/env python3
"""Integration smoke for the Exposure Stage 1 service (product engineer ownership).

Starts the real service process with `-e PORT` semantics (the `PORT` environment
variable), exercises real HTTP, then kills it with SIGKILL and restarts it on the
same state directory. It checks the spec properties that only an integrated,
restarted service can show:

* `GET /health` is 200 within the start budget;
* a successful write and its idempotent replay survive a crash with no chance to
  shut down (spec section 2);
* state (release, scan, open exposure, plan) survives the crash;
* the old idempotency response is returned after restart, and a reused key with a
  different body is still `409 idempotency_key_reuse` (spec section 12);
* an export from one process imported into a *second* process with an empty
  state directory behaves as the exporter would have (spec section 13).

Run it with the project's Python:

    /home/yclu/workspace/tmp/dark-factory-venv/bin/python stage-1/tests/integration_smoke.py

It needs only the declared dependencies and a free port; it writes state to a
temporary directory that it removes on exit.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(HERE)
HEALTH_BUDGET = 60.0


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Service:
    """A real uvicorn process of `app.main`, started with `PORT` in its environment."""

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        env = dict(os.environ, PORT=str(self.port), EXPOSURE_DATA_DIR=self.data_dir)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=APP_DIR, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + HEALTH_BUDGET
        while time.monotonic() < deadline:
            try:
                if self.request("GET", "/health")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.05)
        raise AssertionError(f"no /health within {HEALTH_BUDGET:.0f}s of start")

    def kill(self) -> None:
        assert self.proc is not None
        self.proc.send_signal(signal.SIGKILL)
        self.proc.wait(timeout=10)
        self.proc = None

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.send_signal(signal.SIGKILL)
            self.proc.wait(timeout=10)
            self.proc = None

    def request(self, method: str, path: str, *, token: str | None = None,
                body=None, key: str | None = None, raw: bytes | None = None):
        data = raw
        headers = {}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if key is not None:
            headers["Idempotency-Key"] = key
        req = urllib.request.Request(self.base + path, data=data, headers=headers,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                status, payload = response.status, response.read()
        except urllib.error.HTTPError as exc:
            status, payload = exc.code, exc.read()
        try:
            parsed = json.loads(payload) if payload else None
        except ValueError:
            parsed = payload
        return status, parsed


RESET = {
    "teams": [{"team_id": "t1", "token": "tok-t1"}],
    "deployments": [{"deployment_id": "d1", "team_id": "t1",
                     "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6]}],
    "feed_token": "tok-feed", "scanner_token": "tok-scan", "ops_token": "tok-ops",
}


def check(label: str, got, want) -> None:
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, want {want!r}")
    print(f"  ok  {label}")


def main() -> int:
    data_dir = tempfile.mkdtemp(prefix="exposure-smoke-")
    service = Service(data_dir)
    try:
        print("start")
        service.start()
        check("health", service.request("GET", "/health")[0], 200)

        print("populate")
        check("reset", service.request("POST", "/_test/reset", body=RESET)[0], 204)
        check("release", service.request(
            "POST", "/releases", token="tok-feed", key="r1",
            body={"package": "libz", "version": "1.0.0", "day": 0})[0], 201)
        check("release again same key", service.request(
            "POST", "/releases", token="tok-feed", key="r1",
            body={"package": "libz", "version": "1.0.0", "day": 0})[0], 201)
        check("release 1.2.0", service.request(
            "POST", "/releases", token="tok-feed", key="r2",
            body={"package": "libz", "version": "1.2.0", "day": 0})[0], 201)
        check("advisory", service.request(
            "POST", "/advisories", token="tok-feed", key="a1",
            body={"advisory_id": "A1", "package": "libz",
                  "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
                  "severity": 75, "likelihood": 100, "day": 0})[0], 201)
        check("scan", service.request(
            "POST", "/deployments/d1/scans", token="tok-scan", key="s1",
            body={"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]})[0], 200)
        exposures = service.request("GET", "/exposures", token="tok-ops")[1]["exposures"]
        check("one open exposure", len(exposures), 1)
        check("fix_by", exposures[0]["fix_by"], 30)
        check("plan", service.request(
            "POST", "/plans", token="tok-ops", key="p1",
            body={"day": 0, "slots": 1})[0], 201)

        print("SIGKILL and restart on the same state directory")
        service.kill()
        service.start()
        check("health after restart", service.request("GET", "/health")[0], 200)
        check("release survived", service.request(
            "GET", "/deployments/d1", token="tok-ops")[1]["deployment"]["packages"],
            [{"package": "libz", "version": "1.0.0"}])
        check("exposure survived", len(service.request(
            "GET", "/exposures", token="tok-ops")[1]["exposures"]), 1)
        check("idempotent replay after restart", service.request(
            "POST", "/releases", token="tok-feed", key="r1",
            body={"package": "libz", "version": "1.0.0", "day": 0})[0], 201)
        check("key reuse after restart", service.request(
            "POST", "/releases", token="tok-feed", key="r1",
            body={"package": "libz", "version": "1.2.0", "day": 0})[1]["error"]["code"],
            "idempotency_key_reuse")
        check("plan survived", service.request(
            "POST", "/plans", token="tok-ops", key="p2",
            body={"day": 0, "slots": 1})[1]["error"]["code"], "already_planned")

        print("export / import round trip")
        exported = service.request("GET", "/_test/export")[1]
        summary = service.request("GET", "/summary", token="tok-ops")[1]
        check("import", service.request("POST", "/_test/import", body=exported)[0], 204)
        check("import rejects a foreign document",
              service.request("POST", "/_test/import", body={"hello": "world"})[0], 422)
        check("summary after import",
              service.request("GET", "/summary", token="tok-ops")[1], summary)

        print("import into a second process with an empty state directory")
        other_dir = tempfile.mkdtemp(prefix="exposure-smoke-import-")
        other = Service(other_dir)
        try:
            other.start()
            check("import into the second process",
                  other.request("POST", "/_test/import", body=exported)[0], 204)
            check("the second process has the same summary",
                  other.request("GET", "/summary", token="tok-ops")[1], summary)
            check("the second process has the same exposures",
                  other.request("GET", "/exposures", token="tok-ops")[1]["exposures"],
                  service.request("GET", "/exposures", token="tok-ops")[1]["exposures"])
            check("the second process replays the same idempotent response",
                  other.request("POST", "/releases", token="tok-feed", key="r1",
                                body={"package": "libz", "version": "1.0.0",
                                      "day": 0})[0], 201)
            check("the second process knows the plan",
                  other.request("POST", "/plans", token="tok-ops", key="p3",
                                body={"day": 0, "slots": 1})[1]["error"]["code"],
                  "already_planned")
        finally:
            other.stop()
            shutil.rmtree(other_dir, ignore_errors=True)

        print("PASS")
        return 0
    finally:
        service.stop()
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
