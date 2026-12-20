#!/usr/bin/env python3
"""Integration smoke for the Exposure Stage 3 service (product engineer ownership).

Starts the real service process with `PORT` in its environment, exercises the
Stage 3 HTTP surface (release `requires`, exposure `via`, `as_of` reads), then
kills it with SIGKILL and restarts it on the same state directory.

Run it with the project's Python:

    /home/yclu/workspace/tmp/dark-factory-venv/bin/python stage-3/tests/integration_smoke.py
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
            start_new_session=True)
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
    "teams": [{"team_id": "t1", "token": "tok-t1"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3,
         "windows": [0, 1, 2, 3, 4, 5, 6]},
        {"deployment_id": "d2", "team_id": "t1", "criticality": 5,
         "windows": [0, 1, 2, 3, 4, 5, 6]},
    ],
    "feed_token": "tok-feed", "scanner_token": "tok-scan", "ops_token": "tok-ops",
}


def check(label: str, got, want) -> None:
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, want {want!r}")
    print(f"  ok  {label}")


def release(service, package, version, key, requires=None):
    body = {"ecosystem": "wren", "package": package, "version": version, "day": 0}
    if requires is not None:
        body["requires"] = requires
    return service.request("POST", "/releases", token="tok-feed", key=key, body=body)


def scan(service, day, key, **running):
    return service.request(
        "POST", "/deployments/d1/scans", token="tok-scan", key=key,
        body={"day": day, "packages": [
            {"ecosystem": "wren", "package": package, "version": version}
            for package, version in sorted(running.items())]})


def main() -> int:
    data_dir = tempfile.mkdtemp(prefix="exposure-smoke-")
    service = Service(data_dir)
    try:
        print("start")
        service.start()
        check("health", service.request("GET", "/health")[0], 200)
        status, page = service.request("GET", "/dashboard")
        check("dashboard", status, 200)
        check("dashboard has no external host",
              any(host in page for host in ("http://", "https://")), False)

        print("populate with requirements")
        check("reset", service.request("POST", "/_test/reset", body=RESET)[0], 204)
        for n, (package, version) in enumerate([("libz", "1.0.0"), ("libz", "1.1.0")]):
            check(f"release {package} {version}", release(
                service, package, version, f"r{n}")[0], 201)
        made = release(service, "api", "1.0.0", "r-api", requires=[
            {"package": "libz", "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}])
        check("release api requires libz", made[0], 201)
        check("requires echoed", made[1]["release"]["requires"],
              [{"package": "libz", "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}])
        check("release worker", release(service, "worker", "1.0.0", "r-worker", requires=[
            {"package": "libz", "range": {"introduced": None, "fixed": None}}])[0], 201)
        check("advisory", service.request(
            "POST", "/advisories", token="tok-feed", key="a1",
            body={"advisory_id": "A1", "ecosystem": "wren", "package": "libz",
                  "ranges": [{"introduced": None, "fixed": "1.1.0"}],
                  "severity": 80, "likelihood": 100, "day": 0})[0], 201)
        check("scan", scan(service, 0, "s1", api="1.0.0", worker="1.0.0", libz="1.0.0")[0], 200)
        exposure = service.request("GET", "/exposures", token="tok-ops")[1]["exposures"][0]
        check("via names both top-level packages", exposure["via"], ["api", "worker"])
        check("fix_by", exposure["fix_by"], 30)

        print("reading the past")
        check("as_of=0 equals now", service.request(
            "GET", "/exposures?as_of=0", token="tok-ops")[1]["exposures"], [exposure])
        check("as_of above the highest day", service.request(
            "GET", "/summary?as_of=1", token="tok-ops")[0], 422)
        check("as_of is a day", service.request(
            "GET", "/summary?as_of=x", token="tok-ops")[0], 422)
        check("deployment as_of", service.request(
            "GET", "/deployments/d1?as_of=0", token="tok-ops")[1]["deployment"]["last_scan_day"], 0)

        print("plan keeps requirements holding")
        plan = service.request(
            "POST", "/plans", token="tok-ops", key="p1", body={"day": 0, "slots": 1})[1]["plan"]
        check("plan upgrade", plan["upgrades"],
              [{"deployment_id": "d1", "ecosystem": "wren", "package": "libz",
                "version": "1.1.0"}])

        print("SIGKILL and restart on the same state directory")
        service.kill()
        service.start()
        check("health after restart", service.request("GET", "/health")[0], 200)
        check("as_of survived", service.request(
            "GET", "/exposures?as_of=0", token="tok-ops")[1]["exposures"], [exposure])
        check("idempotent replay after restart", service.request(
            "POST", "/plans", token="tok-ops", key="p1", body={"day": 0, "slots": 1})[0], 201)
        check("plan survived", service.request(
            "POST", "/plans", token="tok-ops", key="p2",
            body={"day": 0, "slots": 1})[1]["error"]["code"], "already_planned")

        print("export / import into a second process")
        exported = service.request("GET", "/_test/export")[1]
        summary = service.request("GET", "/summary", token="tok-ops")[1]
        past = service.request("GET", "/summary?as_of=0", token="tok-ops")[1]
        other_dir = tempfile.mkdtemp(prefix="exposure-smoke-import-")
        other = Service(other_dir)
        try:
            other.start()
            check("import", other.request("POST", "/_test/import", body=exported)[0], 204)
            check("the second process has the same summary",
                  other.request("GET", "/summary", token="tok-ops")[1], summary)
            check("the second process has the same past",
                  other.request("GET", "/summary?as_of=0", token="tok-ops")[1], past)
            check("the second process replays the same response",
                  other.request("POST", "/plans", token="tok-ops", key="p1",
                                body={"day": 0, "slots": 1})[0], 201)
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
