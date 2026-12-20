#!/usr/bin/env python3
"""Integration smoke for the Exposure Stage 4 service (product engineer ownership).

Starts the real service process with `PORT` in its environment, exercises the
Stage 4 HTTP surface (amendments, withdrawal, late exploit, late scan, known
reads, acceptances), then kills it with SIGKILL and restarts it on the same
state directory.

Run it with the project's Python:

    /home/yclu/workspace/tmp/dark-factory-venv/bin/python stage-4/tests/integration_smoke.py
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
    ],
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
        status, page = service.request("GET", "/dashboard")
        check("dashboard", status, 200)
        check("dashboard loads nothing from another host",
              any(host in page for host in ("http://", "https://")), False)

        print("populate")
        check("reset", service.request("POST", "/_test/reset", body=RESET)[0], 204)
        for n, version in enumerate(["1.0.0", "1.1.0"]):
            check(f"release libz {version}", service.request(
                "POST", "/releases", token="tok-feed", key=f"r{n}",
                body={"package": "libz", "version": version, "day": 0})[0], 201)
        check("advisory", service.request(
            "POST", "/advisories", token="tok-feed", key="a1",
            body={"advisory_id": "A1", "package": "libz",
                  "ranges": [{"introduced": None, "fixed": "1.1.0"}],
                  "severity": 95, "likelihood": 100, "day": 0})[0], 201)
        check("scan", service.request(
            "POST", "/deployments/d1/scans", token="tok-scan", key="s1",
            body={"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]})[0], 200)
        exposure = service.request("GET", "/exposures", token="tok-ops")[1]["exposures"][0]
        check("fix_by before amendment", exposure["fix_by"], 7)

        print("accepted risk")
        check("accept", service.request(
            "POST", "/acceptances", token="tok-t1", key="ac1",
            body={"deployment_id": "d1", "advisory_id": "A1", "until": 20,
                  "day": 1})[0], 201)
        accepted = service.request("GET", "/exposures", token="tok-ops")[1]["exposures"][0]
        check("accepted_until", accepted["accepted_until"], 20)
        check("risk is zero while accepted",
              service.request("GET", "/summary", token="tok-ops")[1]["risk"], 0)

        print("later days, late scans, known reads")
        check("release at day 20", service.request(
            "POST", "/releases", token="tok-feed", key="r20",
            body={"package": "libp", "version": "1.0.0", "day": 20})[0], 201)
        check("late scan within 14 days", service.request(
            "POST", "/deployments/d1/scans", token="tok-scan", key="s6",
            body={"day": 6, "packages": [{"package": "libz", "version": "1.0.0"}]})[0], 200)
        check("scan older than 14 days", service.request(
            "POST", "/deployments/d1/scans", token="tok-scan", key="s5",
            body={"day": 5, "packages": [{"package": "libz", "version": "1.0.0"}]})[1]["error"]["code"],
            "stale_time")
        check("known read", service.request(
            "GET", "/exposures?as_of=5&known=20", token="tok-ops")[0], 200)
        check("known without as_of", service.request(
            "GET", "/exposures?known=20", token="tok-ops")[0], 422)
        check("known before as_of", service.request(
            "GET", "/exposures?as_of=5&known=4", token="tok-ops")[0], 422)

        print("amend, exploit late, withdraw")
        amended = service.request(
            "POST", "/advisories/A1/amendments", token="tok-feed", key="am1",
            body={"day": 21, "severity": 50})
        check("amend", amended[0], 200)
        check("amended_day", amended[1]["advisory"]["amended_day"], 21)
        check("fix_by follows the advisory's severity on the day read",
              service.request("GET", "/exposures", token="tok-ops")[1]["exposures"][0]["fix_by"],
              90)
        check("late exploit", service.request(
            "POST", "/advisories/A1/exploited", token="tok-feed", key="e1",
            body={"day": 22, "since": 3})[0], 200)
        check("withdraw", service.request(
            "POST", "/advisories/A1/withdrawal", token="tok-feed", key="w1",
            body={"day": 23})[0], 200)
        check("withdrawn exposes nothing",
              service.request("GET", "/exposures", token="tok-ops")[1]["exposures"], [])
        check("the past is still readable",
              len(service.request("GET", "/exposures?as_of=5",
                                  token="tok-ops")[1]["exposures"]), 1)
        check("amending a withdrawn advisory", service.request(
            "POST", "/advisories/A1/amendments", token="tok-feed", key="am2",
            body={"day": 24, "severity": 60})[1]["error"]["code"], "withdrawn")

        print("a late exploit cannot predate publication")
        check("advisory A2", service.request(
            "POST", "/advisories", token="tok-feed", key="a2",
            body={"advisory_id": "A2", "package": "libq",
                  "ranges": [{"introduced": None, "fixed": None}],
                  "severity": 10, "likelihood": 10, "day": 24})[0], 201)
        check("since before publication", service.request(
            "POST", "/advisories/A2/exploited", token="tok-feed", key="e2",
            body={"day": 25, "since": 23})[1]["error"]["code"], "before_publication")
        check("since at publication", service.request(
            "POST", "/advisories/A2/exploited", token="tok-feed", key="e3",
            body={"day": 25, "since": 24})[0], 200)

        print("SIGKILL and restart on the same state directory")
        service.kill()
        service.start()
        check("health after restart", service.request("GET", "/health")[0], 200)
        check("withdrawal survived", service.request(
            "GET", "/advisories/A1", token="tok-ops")[1]["advisory"]["withdrawn_day"], 23)
        check("idempotent replay after restart", service.request(
            "POST", "/advisories/A1/amendments", token="tok-feed", key="am1",
            body={"day": 21, "severity": 50})[0], 200)
        check("key reuse after restart", service.request(
            "POST", "/advisories/A1/amendments", token="tok-feed", key="am1",
            body={"day": 21, "severity": 51})[1]["error"]["code"],
            "idempotency_key_reuse")
        check("acceptance survived", service.request(
            "GET", "/exposures?as_of=5", token="tok-ops")[1]["exposures"][0]["accepted_until"],
            20)

        print("export / import into a second process")
        exported = service.request("GET", "/_test/export")[1]
        summary = service.request("GET", "/summary", token="tok-ops")[1]
        past = service.request("GET", "/summary?as_of=5&known=20", token="tok-ops")[1]
        other_dir = tempfile.mkdtemp(prefix="exposure-smoke-import-")
        other = Service(other_dir)
        try:
            other.start()
            check("import", other.request("POST", "/_test/import", body=exported)[0], 204)
            check("the second process has the same summary",
                  other.request("GET", "/summary", token="tok-ops")[1], summary)
            check("the second process has the same known past",
                  other.request("GET", "/summary?as_of=5&known=20", token="tok-ops")[1], past)
            check("the second process replays the same response",
                  other.request("POST", "/advisories/A1/amendments", token="tok-feed",
                                key="am1", body={"day": 21, "severity": 50})[0], 200)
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
