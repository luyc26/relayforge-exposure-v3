"""HTTP contract checks for the Exposure Stage 3 service (product engineer surface).

Drives the real ASGI app through `TestClient`: the `as_of` query parameter on
`/exposures`, `/summary` and `/deployments/{id}`, the `requires` release field
and the `via` exposure field, plus the cumulative auth/envelope/dashboard
wiring. The core rules underneath are pinned by the SE-owned suite; the
real-browser dashboard behaviour by `dashboard_smoke.py`.
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

RESET = {
    "teams": [{"team_id": "t1", "token": "team-token"},
              {"team_id": "t2", "token": "team2-token"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0]},
        {"deployment_id": "d2", "team_id": "t2", "criticality": 2, "windows": [1]},
    ],
    "feed_token": "feed-token", "scanner_token": "scanner-token",
    "ops_token": "ops-token",
}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["EXPOSURE_DATA_DIR"] = str(tmp_path_factory.mktemp("http-data"))
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def http(client):
    assert client.post("/_test/reset", json=RESET).status_code == 204
    return client


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def post(http, path, token, body, key):
    return http.post(path, json=body, headers={**auth(token), "Idempotency-Key": key})


def error(response) -> dict:
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    return body["error"]


def release(http, package, version, key, requires=None):
    body = {"ecosystem": "wren", "package": package, "version": version, "day": 0}
    if requires is not None:
        body["requires"] = requires
    return post(http, "/releases", "feed-token", body, key)


def scan(http, deployment_id, key, day=0, **running):
    return post(http, f"/deployments/{deployment_id}/scans", "scanner-token",
                {"day": day, "packages": [{"ecosystem": "wren", "package": package,
                                           "version": version}
                                          for package, version in sorted(running.items())]},
                key)


def advise(http, key, fixed, day=0, severity=80):
    return post(http, "/advisories", "feed-token",
                {"advisory_id": "A1", "ecosystem": "wren", "package": "libz",
                 "ranges": [{"introduced": None, "fixed": fixed}],
                 "severity": severity, "likelihood": 100, "day": day}, key)


def test_health_and_dashboard_need_no_token(http):
    assert http.get("/health").status_code == 200
    page = http.get("/dashboard")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    for testid in ("dashboard-token", "dashboard-open", "dashboard-refresh",
                   "dashboard-error", "summary-day", "summary-open-exposures",
                   "summary-overdue", "summary-exploited-open", "summary-risk",
                   "exposures-ecosystem", "exposures"):
        assert f'data-testid="{testid}"' in page.text, testid
    assert "http://" not in page.text and "https://" not in page.text


def test_auth_distinctions(http):
    assert http.get("/exposures").status_code == 401
    assert http.get("/exposures", headers=auth("nope")).status_code == 401
    assert http.get("/summary", headers=auth("team-token")).status_code == 403
    assert http.get("/deployments/d2", headers=auth("team-token")).status_code == 404
    assert http.get("/dashboard", headers=auth("nope")).status_code == 200


def test_release_requires_shape_and_default(http):
    made = release(http, "api", "1.0.0", "r1", requires=[
        {"package": "libz", "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}])
    assert made.status_code == 201
    assert made.json()["release"]["requires"] == [
        {"package": "libz", "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}]
    none = release(http, "libz", "1.0.0", "r2")
    assert none.status_code == 201 and none.json()["release"]["requires"] == []


def test_requires_validation(http):
    bad = [
        [{"package": "api", "range": {"introduced": None, "fixed": None}}],
        [{"package": "libz", "range": {"introduced": None, "fixed": None}},
         {"package": "libz", "range": {"introduced": None, "fixed": None}}],
        [{"package": "libz", "range": {"introduced": "2.0.0", "fixed": "1.0.0"}}],
        [{"package": "libz", "range": {"introduced": None, "fixed": None}}] * 11,
        [{"package": "libz", "range": {"introduced": None, "fixed": "1.0"}}],
    ]
    for n, requires in enumerate(bad):
        response = release(http, "api", "1.0.0", f"bad-{n}", requires=requires)
        assert response.status_code == 422, (n, response.json())


def test_via_names_the_top_level_packages(http):
    assert release(http, "libz", "1.0.0", "r1").status_code == 201
    assert release(http, "api", "1.0.0", "r2", requires=[
        {"package": "libz", "range": {"introduced": "1.0.0", "fixed": "2.0.0"}}]).status_code == 201
    assert release(http, "worker", "1.0.0", "r3", requires=[
        {"package": "libz", "range": {"introduced": None, "fixed": None}}]).status_code == 201
    assert advise(http, "a1", None).status_code == 201
    assert scan(http, "d1", "s1", api="1.0.0", worker="1.0.0", libz="1.0.0").status_code == 200
    exposure = http.get("/exposures", headers=auth("ops-token")).json()["exposures"][0]
    assert exposure["via"] == ["api", "worker"]


def test_as_of_reads_the_past(http):
    assert release(http, "libz", "1.0.0", "r1").status_code == 201
    assert release(http, "libz", "1.1.0", "r2").status_code == 201
    assert advise(http, "a1", "1.1.0", severity=80).status_code == 201
    assert scan(http, "d1", "s1", day=0, libz="1.0.0").status_code == 200
    assert post(http, "/deployments/d1/changes", "ops-token",
                {"day": 2, "criticality": 5}, "c1").status_code == 200
    assert scan(http, "d1", "s2", day=3, libz="1.1.0").status_code == 200

    past = http.get("/exposures?as_of=1", headers=auth("ops-token")).json()
    assert [(e["deployment_id"], e["version"]) for e in past["exposures"]] == [("d1", "1.0.0")]
    assert http.get("/exposures", headers=auth("ops-token")).json()["exposures"] == []
    summary = http.get("/summary?as_of=1", headers=auth("ops-token")).json()
    assert summary == {"day": 1, "open_exposures": 1, "overdue": 0,
                       "exploited_open": 0, "risk": 3 * 80}
    deployment = http.get("/deployments/d1?as_of=1",
                          headers=auth("ops-token")).json()["deployment"]
    assert deployment["criticality"] == 3
    assert deployment["packages"] == [{"ecosystem": "wren", "package": "libz",
                                       "version": "1.0.0"}]
    assert deployment["last_scan_day"] == 0
    later = http.get("/deployments/d1?as_of=2",
                     headers=auth("ops-token")).json()["deployment"]
    assert later["criticality"] == 5

    for bad in ("4", "5", "-1", "abc", "1.0"):
        for path in ("/exposures", "/summary", "/deployments/d1"):
            response = http.get(f"{path}?as_of={bad}", headers=auth("ops-token"))
            assert response.status_code == 422, (path, bad)
            assert error(response)["code"] == "validation_failed"
