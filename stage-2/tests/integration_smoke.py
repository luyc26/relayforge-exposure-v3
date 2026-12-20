#!/usr/bin/env python3
"""Integration smoke for the Exposure Stage 2 service (product engineer ownership).

Starts the real service process with `PORT` in its environment, exercises the
Stage 2 HTTP surface, then kills it with SIGKILL and restarts it on the same
state directory. It checks the integrated/restarted behaviours that unit tests
cannot show:

* `GET /health` is 200 within the start budget and `GET /dashboard` serves the
  page from the service itself (no token, no other host);
* ecosystems: a package is its ecosystem and its name, exposures carry the
  ecosystem, `GET /exposures?ecosystem=` filters and rejects other values;
* a yanked release is never a plan's upgrade target, and yank refusals are
  `already_yanked` / `unknown_release`;
* a frozen deployment gets no upgrade on a frozen day, whatever its windows;
* idempotency and state (release, scan, exposure, yank, freeze, plan) survive a
  SIGKILL;
* an export imported into a second process behaves as the exporter would have.

Run it with the project's Python:

    /home/yclu/workspace/tmp/dark-factory-venv/bin/python stage-2/tests/integration_smoke.py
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
            cwd=APP_DIR, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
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
                body=None, key: str | None = None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {}
        if data is not None:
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
                content_type = response.headers.get("content-type", "")
        except urllib.error.HTTPError as exc:
            status, payload = exc.code, exc.read()
            content_type = exc.headers.get("content-type", "")
        if not payload:
            return status, None
        if content_type.startswith("application/json"):
            return status, json.loads(payload)
        return status, payload.decode(errors="replace")


RESET = {
    "teams": [{"team_id": "t1", "token": "tok-t1"},
              {"team_id": "t2", "token": "tok-t2"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3,
         "windows": [0, 1, 2, 3, 4, 5, 6]},
        {"deployment_id": "d2", "team_id": "t2", "criticality": 5,
         "windows": [0, 1, 2, 3, 4, 5, 6]},
    ],
    "feed_token": "tok-feed", "scanner_token": "tok-scan", "ops_token": "tok-ops",
}


def check(label: str, got, want) -> None:
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, want {want!r}")
    print(f"  ok  {label}")


def error_code(response) -> str:
    return response[1]["error"]["code"]


def main() -> int:
    data_dir = tempfile.mkdtemp(prefix="exposure-smoke-")
    service = Service(data_dir)
    try:
        print("start")
        service.start()
        check("health", service.request("GET", "/health")[0], 200)
        status, page = service.request("GET", "/dashboard")
        check("dashboard", status, 200)
        check("dashboard has the token input", 'data-testid="dashboard-token"' in page, True)
        check("dashboard loads nothing from another host",
              any(host in page for host in ("http://", "https://", "//cdn", "src=\"/http")), False)

        print("populate")
        check("reset", service.request("POST", "/_test/reset", body=RESET)[0], 204)
        for n, (ecosystem, package, version) in enumerate([
                ("wren", "libz", "1.0.0"), ("wren", "libz", "1.1.0"),
                ("wren", "libz", "1.2.0"), ("plain", "libp", "3.0.0")]):
            check(f"release {ecosystem} {package} {version}", service.request(
                "POST", "/releases", token="tok-feed", key=f"r{n}",
                body={"ecosystem": ecosystem, "package": package,
                      "version": version, "day": 0})[0], 201)
        check("advisory", service.request(
            "POST", "/advisories", token="tok-feed", key="a1",
            body={"advisory_id": "A1", "ecosystem": "wren", "package": "libz",
                  "ranges": [{"introduced": None, "fixed": "1.1.0"}],
                  "severity": 90, "likelihood": 100, "day": 0})[0], 201)
        check("scan d1", service.request(
            "POST", "/deployments/d1/scans", token="tok-scan", key="s1",
            body={"day": 0, "packages": [{"ecosystem": "wren", "package": "libz",
                                          "version": "1.0.0"}]})[0], 200)
        exposures = service.request("GET", "/exposures", token="tok-ops")[1]["exposures"]
        check("one open exposure", len(exposures), 1)
        check("exposure ecosystem", exposures[0]["ecosystem"], "wren")
        check("exposure fix_by", exposures[0]["fix_by"], 7)
        check("ecosystem filter keeps it", len(service.request(
            "GET", "/exposures?ecosystem=wren", token="tok-ops")[1]["exposures"]), 1)
        check("ecosystem filter drops it", len(service.request(
            "GET", "/exposures?ecosystem=plain", token="tok-ops")[1]["exposures"]), 0)
        check("bad ecosystem", service.request(
            "GET", "/exposures?ecosystem=swift", token="tok-ops")[0], 422)

        print("yank")
        check("yank 1.2.0", service.request(
            "POST", "/yanks", token="tok-feed", key="y1",
            body={"ecosystem": "wren", "package": "libz", "version": "1.2.0",
                  "day": 0})[0], 200)
        check("yank response names the release", service.request(
            "POST", "/yanks", token="tok-feed", key="y2",
            body={"ecosystem": "wren", "package": "libz", "version": "1.2.0",
                  "day": 0})[1]["error"]["code"], "already_yanked")
        check("yank unknown release", service.request(
            "POST", "/yanks", token="tok-feed", key="y3",
            body={"ecosystem": "wren", "package": "libz", "version": "9.9.9",
                  "day": 0})[1]["error"]["code"], "unknown_release")
        check("plan avoids the yanked release", service.request(
            "POST", "/plans", token="tok-ops", key="p1",
            body={"day": 1, "slots": 5})[1]["plan"]["upgrades"],
            [{"deployment_id": "d1", "ecosystem": "wren", "package": "libz",
              "version": "1.1.0"}])

        print("freeze")
        check("freeze another team's deployment is 404", service.request(
            "POST", "/freezes", token="tok-t1", key="f0",
            body={"deployment_id": "d2", "from": 2, "until": 5, "day": 1})[0], 404)
        check("freeze own deployment", service.request(
            "POST", "/freezes", token="tok-t1", key="f1",
            body={"deployment_id": "d1", "from": 2, "until": 5, "day": 1})[0], 201)
        check("plan on a frozen day has no upgrade", service.request(
            "POST", "/plans", token="tok-ops", key="p2",
            body={"day": 2, "slots": 5})[1]["plan"]["upgrades"], [])
        check("plan on another frozen day has none", service.request(
            "POST", "/plans", token="tok-ops", key="p3",
            body={"day": 4, "slots": 5})[1]["plan"]["upgrades"], [])

        print("SIGKILL and restart on the same state directory")
        service.kill()
        service.start()
        check("health after restart", service.request("GET", "/health")[0], 200)
        check("exposure survived", len(service.request(
            "GET", "/exposures", token="tok-ops")[1]["exposures"]), 1)
        check("idempotent replay after restart", service.request(
            "POST", "/plans", token="tok-ops", key="p1",
            body={"day": 1, "slots": 5})[0], 201)
        check("key reuse after restart", error_code(service.request(
            "POST", "/plans", token="tok-ops", key="p1",
            body={"day": 1, "slots": 6})), "idempotency_key_reuse")
        check("plan survived", error_code(service.request(
            "POST", "/plans", token="tok-ops", key="p4",
            body={"day": 4, "slots": 5})), "already_planned")
        check("yank survived", error_code(service.request(
            "POST", "/yanks", token="tok-feed", key="y4",
            body={"ecosystem": "wren", "package": "libz", "version": "1.2.0",
                  "day": 4})), "already_yanked")
        check("freeze survived", service.request(
            "POST", "/plans", token="tok-ops", key="p5",
            body={"day": 5, "slots": 5})[1]["plan"]["upgrades"], [])
        check("plan after the freeze has one", service.request(
            "POST", "/plans", token="tok-ops", key="p6",
            body={"day": 6, "slots": 5})[1]["plan"]["upgrades"],
            [{"deployment_id": "d1", "ecosystem": "wren", "package": "libz",
              "version": "1.1.0"}])

        print("export / import into a second process")
        exported = service.request("GET", "/_test/export")[1]
        summary = service.request("GET", "/summary", token="tok-ops")[1]
        other_dir = tempfile.mkdtemp(prefix="exposure-smoke-import-")
        other = Service(other_dir)
        try:
            other.start()
            check("import", other.request("POST", "/_test/import", body=exported)[0], 204)
            check("the second process has the same summary",
                  other.request("GET", "/summary", token="tok-ops")[1], summary)
            check("the second process has the same exposures",
                  other.request("GET", "/exposures", token="tok-ops")[1],
                  service.request("GET", "/exposures", token="tok-ops")[1])
            check("the second process replays the same idempotent response",
                  other.request("POST", "/plans", token="tok-ops", key="p1",
                                body={"day": 1, "slots": 5})[0], 201)
            check("the second process knows the plan", error_code(other.request(
                "POST", "/plans", token="tok-ops", key="p9",
                body={"day": 6, "slots": 5})), "already_planned")
            check("import rejects a foreign document",
                  other.request("POST", "/_test/import", body={"hello": "world"})[0], 422)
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
