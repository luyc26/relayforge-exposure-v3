"""HTTP contract checks for the Exposure Stage 2 service (product engineer surface).

Drives the real ASGI app through `TestClient`: the new routes (`/yanks`,
`/freezes`, `/dashboard`), the `ecosystem` query on `/exposures`, response shapes
that carry the ecosystem, error envelopes and auth distinctions. The core rules
underneath are pinned by the SE-owned suite, and the real-browser dashboard
behaviour by `dashboard_smoke.py`.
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


def release(http, ecosystem, package, version, key):
    return post(http, "/releases", "feed-token",
                {"ecosystem": ecosystem, "package": package,
                 "version": version, "day": 0}, key)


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
    assert http.post("/yanks", json={}, headers=auth("team-token")).status_code == 403
    assert http.post("/freezes", json={}, headers=auth("feed-token")).status_code == 403


def test_envelopes(http):
    response = http.get("/nope")
    assert response.status_code == 404 and error(response)["code"] == "not_found"
    response = http.get("/yanks")
    assert response.status_code == 405 and error(response)["code"] == "method_not_allowed"
    response = http.post("/yanks", content=b"{nope",
                         headers={**auth("feed-token"), "Idempotency-Key": "k"})
    assert response.status_code == 422
    assert error(response)["code"] == "validation_failed"


def test_release_response_carries_the_ecosystem(http):
    response = release(http, "wren", "libz", "1.0.0", "r1")
    assert response.status_code == 201
    assert response.json()["release"] == {
        "ecosystem": "wren", "package": "libz", "version": "1.0.0", "day": 0}


def test_yank_wiring(http):
    assert release(http, "wren", "libz", "1.0.0", "r1").status_code == 201
    missing = http.post("/yanks", json={"ecosystem": "wren", "package": "libz",
                                       "version": "1.0.0", "day": 0},
                        headers=auth("feed-token"))
    assert missing.status_code == 422
    yanked = post(http, "/yanks", "feed-token",
                  {"ecosystem": "wren", "package": "libz", "version": "1.0.0",
                   "day": 0}, "y1")
    assert yanked.status_code == 200
    assert yanked.json() == {"yank": {"ecosystem": "wren", "package": "libz",
                                     "version": "1.0.0", "day": 0}}
    again = post(http, "/yanks", "feed-token",
                 {"ecosystem": "wren", "package": "libz", "version": "1.0.0",
                  "day": 0}, "y2")
    assert again.status_code == 409 and error(again)["code"] == "already_yanked"
    unknown = post(http, "/yanks", "feed-token",
                   {"ecosystem": "wren", "package": "libz", "version": "9.9.9",
                    "day": 0}, "y3")
    assert unknown.status_code == 409 and error(unknown)["code"] == "unknown_release"


def test_freeze_wiring(http):
    missing = http.post("/freezes", json={"deployment_id": "d1", "from": 1,
                                          "until": 2, "day": 0},
                        headers=auth("team-token"))
    assert missing.status_code == 422
    own = post(http, "/freezes", "team-token",
               {"deployment_id": "d1", "from": 1, "until": 2, "day": 0}, "f1")
    assert own.status_code == 201
    assert own.json() == {"freeze": {"deployment_id": "d1", "from": 1,
                                    "until": 2, "day": 0}}
    other = post(http, "/freezes", "team-token",
                 {"deployment_id": "d2", "from": 1, "until": 2, "day": 0}, "f2")
    assert other.status_code == 404
    unknown = post(http, "/freezes", "ops-token",
                   {"deployment_id": "zzz", "from": 1, "until": 2, "day": 0}, "f3")
    assert unknown.status_code == 404
    ops_any = post(http, "/freezes", "ops-token",
                   {"deployment_id": "d2", "from": 1, "until": 2, "day": 0}, "f4")
    assert ops_any.status_code == 201
    bad = post(http, "/freezes", "ops-token",
               {"deployment_id": "d1", "from": 2, "until": 1, "day": 0}, "f5")
    assert bad.status_code == 422


def test_exposures_ecosystem_query(http):
    assert release(http, "wren", "libz", "1.0.0", "r1").status_code == 201
    assert post(http, "/advisories", "feed-token",
                {"advisory_id": "A1", "ecosystem": "wren", "package": "libz",
                 "ranges": [{"introduced": None, "fixed": None}],
                 "severity": 50, "likelihood": 10, "day": 0}, "a1").status_code == 201
    assert post(http, "/deployments/d1/scans", "scanner-token",
                {"day": 0, "packages": [{"ecosystem": "wren", "package": "libz",
                                         "version": "1.0.0"}]}, "s1").status_code == 200
    exposure = http.get("/exposures?ecosystem=wren", headers=auth("ops-token")).json()
    assert len(exposure["exposures"]) == 1
    assert exposure["exposures"][0]["ecosystem"] == "wren"
    assert http.get("/exposures?ecosystem=plain",
                    headers=auth("ops-token")).json()["exposures"] == []
    bad = http.get("/exposures?ecosystem=swift", headers=auth("ops-token"))
    assert bad.status_code == 422 and error(bad)["code"] == "validation_failed"


def test_deployment_and_plan_responses_carry_the_ecosystem(http):
    assert release(http, "heron", "libz", "2.0", "r1").status_code == 201
    assert release(http, "heron", "libz", "2.1", "r2").status_code == 201
    assert post(http, "/advisories", "feed-token",
                {"advisory_id": "A1", "ecosystem": "heron", "package": "libz",
                 "ranges": [{"introduced": None, "fixed": "2.1"}],
                 "severity": 90, "likelihood": 10, "day": 0}, "a1").status_code == 201
    assert post(http, "/deployments/d1/scans", "scanner-token",
                {"day": 0, "packages": [{"ecosystem": "heron", "package": "libz",
                                         "version": "2.0"}]}, "s1").status_code == 200
    deployment = http.get("/deployments/d1", headers=auth("ops-token")).json()["deployment"]
    assert deployment["packages"] == [{"ecosystem": "heron", "package": "libz",
                                       "version": "2.0"}]
    plan = post(http, "/plans", "ops-token", {"day": 0, "slots": 1}, "p1").json()["plan"]
    assert plan["upgrades"] == [{"deployment_id": "d1", "ecosystem": "heron",
                                 "package": "libz", "version": "2.1"}]
