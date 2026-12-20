#!/usr/bin/env python3
"""Real-browser check of the Exposure dashboard (product engineer ownership).

Starts the service with `PORT` in its environment (or uses `--base-url`), plays a
fleet into it over real HTTP, then drives `GET /dashboard` in Chromium and checks
every `data-testid` contract of the Stage 2 spec:

* the page needs no token and loads nothing from another host;
* before `dashboard-open` succeeds no `summary-*` or `exposure-*` element is visible;
* a non-ops token shows `dashboard-error` with a message and no part of the fleet,
  and a later successful open hides the error again;
* the five `summary-*` fields equal `GET /summary`, as plain decimal integers;
* the `exposures` container holds the first 50 exposures of `GET /exposures` in
  order, one row per exposure with package/version/due/state;
* the `exposures-ecosystem` filter selects one ecosystem and refresh keeps it.

Run it with the browser runtime (it needs Playwright and a matching Chromium):

    PLAYWRIGHT_BROWSERS_PATH=/home/yclu/workspace/tmp/xdg_cache/ms-playwright \\
      /home/yclu/workspace/tmp/dark-factory-browser-venv/bin/python \\
      stage-2/tests/dashboard_smoke.py

The service process itself runs with the project's Python; override it with
`EXPOSURE_SERVICE_PYTHON` if needed.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(HERE)
SERVICE_PYTHON = os.environ.get(
    "EXPOSURE_SERVICE_PYTHON", "/home/yclu/workspace/tmp/dark-factory-venv/bin/python")
OPS = "ops-token"
TEAM = "team-token-t1"
HEALTH_BUDGET = 60.0


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Service:
    def __init__(self, base_url: str | None):
        self.data_dir = tempfile.mkdtemp(prefix="exposure-dashboard-")
        self.port = free_port()
        self.base = base_url or f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen | None = None

    def start(self) -> None:
        env = dict(os.environ, PORT=str(self.port), EXPOSURE_DATA_DIR=self.data_dir)
        self.proc = subprocess.Popen(
            [SERVICE_PYTHON, "-m", "uvicorn", "app.main:app",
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

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.kill()
            self.proc.wait(timeout=10)
            self.proc = None
        shutil.rmtree(self.data_dir, ignore_errors=True)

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
        except urllib.error.HTTPError as exc:
            status, payload = exc.code, exc.read()
        if not payload:
            return status, None
        try:
            return status, json.loads(payload)
        except ValueError:
            return status, payload.decode(errors="replace")


RESET = {
    "teams": [{"team_id": "t1", "token": TEAM}],
    "deployments": ([
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3,
         "windows": [0, 1, 2, 3, 4, 5, 6]},
        {"deployment_id": "d2", "team_id": "t1", "criticality": 5,
         "windows": [0, 1, 2, 3, 4, 5, 6]},
    ] + [
        {"deployment_id": f"d{n}", "team_id": "t1", "criticality": 1,
         "windows": [0, 1, 2, 3, 4, 5, 6]}
        for n in range(100, 160)
    ]),
    "feed_token": "feed-token", "scanner_token": "scanner-token", "ops_token": OPS,
}


def populate(service: Service) -> None:
    """Play a fleet with open, overdue and exploited exposures across ecosystems."""
    status, _ = service.request("POST", "/_test/reset", body=RESET)
    assert status == 204, status

    releases = [
        ("wren", "libz", "1.0.0"), ("wren", "libz", "1.1.0"),
        ("heron", "libh", "2.0"), ("heron", "libh", "2.1"),
        ("plain", "libp", "3.0.0"), ("plain", "libp", "3.0.1"),
    ]
    for n, (ecosystem, package, version) in enumerate(releases):
        status, body = service.request(
            "POST", "/releases", token="feed-token", key=f"release-{n}",
            body={"ecosystem": ecosystem, "package": package,
                  "version": version, "day": 0})
        assert status == 201, (status, body)

    advisories = [
        ("A1", "wren", "libz", None, "1.1.0", 95),
        ("A2", "heron", "libh", None, "2.1", 75),
        ("A3", "plain", "libp", None, "3.0.1", 50),
    ]
    for n, (advisory_id, ecosystem, package, introduced, fixed, severity) in enumerate(advisories):
        status, body = service.request(
            "POST", "/advisories", token="feed-token", key=f"advisory-{n}",
            body={"advisory_id": advisory_id, "ecosystem": ecosystem, "package": package,
                  "ranges": [{"introduced": introduced, "fixed": fixed}],
                  "severity": severity, "likelihood": 100, "day": 0})
        assert status == 201, (status, body)

    scans = {
        "d1": [("wren", "libz", "1.0.0"), ("heron", "libh", "2.0")],
        "d2": [("plain", "libp", "3.0.0")],
    }
    for n in range(100, 160):
        scans[f"d{n}"] = [("plain", "libp", "3.0.0")]
    for n, (deployment_id, packages) in enumerate(scans.items()):
        status, body = service.request(
            "POST", f"/deployments/{deployment_id}/scans", token="scanner-token",
            key=f"scan-{n}",
            body={"day": 0, "packages": [{"ecosystem": e, "package": p, "version": v}
                                         for e, p, v in packages]})
        assert status == 200, (status, body)

    # Move the fleet to day 100 and exploit A2, so states cover open/overdue/exploited.
    status, body = service.request(
        "POST", "/releases", token="feed-token", key="release-late",
        body={"ecosystem": "plain", "package": "libp", "version": "3.0.2", "day": 100})
    assert status == 201, (status, body)
    status, body = service.request(
        "POST", "/advisories/A2/exploited", token="feed-token", key="exploit-a2",
        body={"day": 100})
    assert status == 200, (status, body)


def check(label: str, got, want) -> None:
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, want {want!r}")
    print(f"  ok  {label}")


def testid(name: str) -> str:
    return f"[data-testid='{name}']"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=None,
                        help="use an already running service instead of starting one")
    args = parser.parse_args()

    service = Service(args.base_url)
    try:
        if args.base_url is None:
            service.start()
        populate(service)
        summary = service.request("GET", "/summary", token=OPS)[1]
        first_page = service.request("GET", "/exposures?limit=50", token=OPS)[1]
        by_ecosystem = {
            ecosystem: service.request(
                "GET", f"/exposures?limit=50&ecosystem={ecosystem}", token=OPS)[1]
            for ecosystem in ("plain", "wren", "heron", "crane")
        }

        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(base_url=service.base)
            requested: list[str] = []
            page.on("request", lambda request: requested.append(request.url))
            try:
                page.goto("/dashboard")

                check("ecosystem options",
                      page.eval_on_selector_all(
                          testid("exposures-ecosystem") + " option",
                          "options => options.map(option => option.value)"),
                      ["", "plain", "wren", "heron", "crane"])
                check("token input is a text input",
                      page.eval_on_selector(testid("dashboard-token"),
                                            "el => el.tagName + ':' + el.type"),
                      "INPUT:text")
                check("open and refresh are buttons",
                      [page.eval_on_selector(testid(name), "el => el.tagName")
                       for name in ("dashboard-open", "dashboard-refresh")],
                      ["BUTTON", "BUTTON"])
                check("dashboard-error hidden before open",
                      page.locator(testid("dashboard-error")).is_visible(), False)
                check("no summary visible before open",
                      page.locator("[data-testid^='summary-']:visible").count(), 0)
                check("no exposure visible before open",
                      page.locator("[data-testid^='exposure-']:visible").count(), 0)

                # A team token is not the ops token: the error shows and no fleet does.
                page.fill(testid("dashboard-token"), TEAM)
                page.click(testid("dashboard-open"))
                page.locator(testid("dashboard-error") + ":visible").wait_for(timeout=15000)
                check("error message is not empty",
                      page.locator(testid("dashboard-error")).inner_text().strip() != "", True)
                check("no summary shown with the error",
                      page.locator("[data-testid^='summary-']:visible").count(), 0)
                check("no exposure shown with the error",
                      page.locator("[data-testid^='exposure-']:visible").count(), 0)

                # The ops token: the fleet appears and the error is hidden again.
                page.fill(testid("dashboard-token"), OPS)
                page.click(testid("dashboard-open"))
                page.locator(testid("summary-day") + ":visible").wait_for(timeout=15000)
                check("dashboard-error hidden after a successful open",
                      page.locator(testid("dashboard-error")).is_visible(), False)
                for name in ("day", "open-exposures", "overdue", "exploited-open", "risk"):
                    shown = page.locator(testid(f"summary-{name}")).inner_text().strip()
                    check(f"summary-{name}", shown, str(summary[name.replace("-", "_")]))

                rows = page.evaluate(
                    "() => Array.from(document.querySelector(\"[data-testid='exposures']\")"
                    ".children).map(child => child.getAttribute('data-testid'))")
                wanted = [f"exposure-{e['deployment_id']}/{e['advisory_id']}"
                          for e in first_page["exposures"]]
                check("exposures container has the first 50 rows in order", rows, wanted)
                for exposure in first_page["exposures"][:50]:
                    row = f"exposure-{exposure['deployment_id']}/{exposure['advisory_id']}"
                    check(f"{row} package",
                          page.locator(testid(f"{row}-package")).inner_text().strip(),
                          f"{exposure['ecosystem']} {exposure['package']}")
                    check(f"{row} version",
                          page.locator(testid(f"{row}-version")).inner_text().strip(),
                          str(exposure["version"]))
                    check(f"{row} due",
                          page.locator(testid(f"{row}-due")).inner_text().strip(),
                          str(exposure["fix_by"]))
                    state = ("exploited" if exposure["exploited"]
                             else "overdue" if exposure["overdue"] else "open")
                    check(f"{row} state",
                          page.locator(testid(f"{row}-state")).inner_text().strip(), state)

                # The ecosystem filter, and refresh keeping it. Wait for the exact
                # rows, not a count: consecutive filters can share a count and a
                # count-only wait would read the previous page.
                for ecosystem in ("wren", "heron", "plain"):
                    wanted_rows = [f"exposure-{e['deployment_id']}/{e['advisory_id']}"
                                   for e in by_ecosystem[ecosystem]["exposures"]][:50]
                    page.select_option(testid("exposures-ecosystem"), ecosystem)
                    page.wait_for_function(
                        "rows => JSON.stringify(Array.from(document.querySelector("
                        "\"[data-testid='exposures']\").children).map(child => "
                        "child.getAttribute('data-testid'))) === JSON.stringify(rows)",
                        arg=wanted_rows, timeout=15000)
                    filter_rows = page.evaluate(
                        "() => Array.from(document.querySelector(\"[data-testid='exposures']\")"
                        ".children).map(child => child.getAttribute('data-testid'))")
                    check(f"{ecosystem} filter rows", filter_rows, wanted_rows)
                page.click(testid("dashboard-refresh"))
                page.wait_for_function(
                    "count => document.querySelector(\"[data-testid='exposures']\")"
                    ".children.length === count",
                    arg=len(by_ecosystem["plain"]["exposures"][:50]),
                    timeout=15000)
                check("refresh keeps the ecosystem filter",
                      page.eval_on_selector(testid("exposures-ecosystem"), "el => el.value"),
                      "plain")
                check("refresh keeps the token",
                      page.eval_on_selector(testid("dashboard-token"), "el => el.value"), OPS)

                # A later failure hides the fleet again; a later success hides the error.
                page.fill(testid("dashboard-token"), TEAM)
                page.click(testid("dashboard-open"))
                page.locator(testid("dashboard-error") + ":visible").wait_for(timeout=15000)
                check("summary hidden after a later failure",
                      page.locator("[data-testid^='summary-']:visible").count(), 0)
                page.fill(testid("dashboard-token"), OPS)
                page.click(testid("dashboard-open"))
                page.locator(testid("summary-day") + ":visible").wait_for(timeout=15000)

                external = [url for url in requested
                            if not url.startswith(service.base)
                            and not url.startswith(("data:", "about:", "blob:"))]
                check("loads nothing from another host", external, [])
            finally:
                browser.close()
    finally:
        service.stop()
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
