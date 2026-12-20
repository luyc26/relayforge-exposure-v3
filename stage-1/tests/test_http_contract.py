"""HTTP contract checks for the Exposure service (product engineer surface).

These drive the real ASGI app through `TestClient` (routing, request parsing,
response envelopes, status codes, auth distinctions and query parameters) while
the SE-owned suite in `test_core.py` pins the domain rules underneath. The
process-level behaviour (PORT, SIGKILL durability, cross-process import) is in
`integration_smoke.py`.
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


def test_health_needs_no_token(http):
    response = http.get("/health")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")


def test_missing_token_is_401(http):
    response = http.get("/exposures")
    assert response.status_code == 401
    assert error(response)["code"] == "unauthenticated"


def test_unknown_token_is_401(http):
    assert http.get("/exposures", headers=auth("nope")).status_code == 401


def test_non_bearer_scheme_is_401(http):
    response = http.get("/exposures", headers={"Authorization": "Basic team-token"})
    assert response.status_code == 401


def test_known_caller_without_permission_is_403(http):
    response = http.get("/summary", headers=auth("team-token"))
    assert response.status_code == 403
    assert error(response)["code"] == "forbidden"


def test_another_teams_deployment_is_404_not_403(http):
    response = http.get("/deployments/d2", headers=auth("team-token"))
    assert response.status_code == 404
    assert error(response)["code"] == "not_found"


def test_unknown_path_id_is_404(http):
    assert http.get("/deployments/zzz", headers=auth("ops-token")).status_code == 404


def test_unrouted_path_uses_the_error_envelope(http):
    response = http.get("/nope")
    assert response.status_code == 404
    assert error(response)["code"] == "not_found"


def test_wrong_method_uses_the_error_envelope(http):
    response = http.get("/releases")
    assert response.status_code == 405
    assert error(response)["code"] == "method_not_allowed"


def test_malformed_json_is_422(http):
    response = http.post("/releases", content=b"{not json",
                         headers={**auth("feed-token"), "Idempotency-Key": "k"})
    assert response.status_code == 422
    assert error(response)["code"] == "validation_failed"


def test_invalid_reset_changes_nothing(http):
    before = http.get("/_test/export").json()
    assert http.post("/_test/reset", json={"teams": []}).status_code == 422
    assert http.get("/_test/export").json() == before


def test_missing_idempotency_key_is_422(http):
    response = http.post("/releases", json={"package": "libz", "version": "1.0.0", "day": 0},
                         headers=auth("feed-token"))
    assert response.status_code == 422
    assert error(response)["code"] == "validation_failed"


def test_idempotency_replay_and_reuse(http):
    body = {"package": "libz", "version": "1.0.0", "day": 0}
    first = post(http, "/releases", "feed-token", body, "key-1")
    assert first.status_code == 201
    replay = post(http, "/releases", "feed-token", body, "key-1")
    assert (replay.status_code, replay.json()) == (first.status_code, first.json())
    reuse = post(http, "/releases", "feed-token",
                 {"package": "libz", "version": "1.2.0", "day": 0}, "key-1")
    assert reuse.status_code == 409
    assert error(reuse)["code"] == "idempotency_key_reuse"


def test_query_parameter_validation(http):
    assert http.get("/exposures?limit=0", headers=auth("ops-token")).status_code == 422
    assert http.get("/exposures?limit=501", headers=auth("ops-token")).status_code == 422
    assert http.get("/exposures?limit=x", headers=auth("ops-token")).status_code == 422
    assert http.get("/exposures?after=one-id", headers=auth("ops-token")).status_code == 422
    assert http.get("/exposures?limit=500", headers=auth("ops-token")).status_code == 200
    unknown = http.get("/exposures?deployment_id=zzz", headers=auth("ops-token"))
    assert unknown.status_code == 404


def test_export_import_round_trip(http):
    post(http, "/releases", "feed-token",
         {"package": "libz", "version": "1.0.0", "day": 0}, "r1")
    exported = http.get("/_test/export").json()
    assert http.post("/_test/import", json={"not": "an export"}).status_code == 422
    assert http.post("/_test/import", json=exported).status_code == 204
    again = http.get("/_test/export").json()
    # `seq` is the journal's internal sequence and may advance on import; the
    # restored state (everything else) must be identical.
    assert {k: v for k, v in again.items() if k != "seq"} == \
        {k: v for k, v in exported.items() if k != "seq"}


def test_every_route_is_wired(http):
    """One happy-path call per route, so no route is missing or disconnected."""
    assert http.get("/health").status_code == 200
    assert post(http, "/releases", "feed-token",
                {"package": "libz", "version": "1.0.0", "day": 0}, "route-r1").status_code == 201
    assert post(http, "/releases", "feed-token",
                {"package": "libz", "version": "1.2.0", "day": 0}, "route-r2").status_code == 201
    assert post(http, "/advisories", "feed-token",
                {"advisory_id": "A1", "package": "libz",
                 "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
                 "severity": 75, "likelihood": 100, "day": 0}, "route-a1").status_code == 201
    assert http.get("/advisories/A1", headers=auth("ops-token")).status_code == 200
    assert post(http, "/advisories/A1/exploited", "feed-token",
                {"day": 0}, "route-e1").status_code == 200
    assert post(http, "/deployments/d1/scans", "scanner-token",
                {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]},
                "route-s1").status_code == 200
    assert http.get("/deployments/d1", headers=auth("team-token")).status_code == 200
    assert post(http, "/deployments/d1/changes", "ops-token",
                {"day": 0, "criticality": 4}, "route-c1").status_code == 200
    assert http.get("/exposures", headers=auth("ops-token")).status_code == 200
    assert post(http, "/plans", "ops-token", {"day": 0, "slots": 1},
                "route-p1").status_code == 201
    assert http.get("/summary", headers=auth("ops-token")).status_code == 200
    assert post(http, "/tokens", "ops-token",
                {"token": "feed-2", "role": "feed", "day": 0}, "route-t1").status_code == 200
    exported = http.get("/_test/export")
    assert exported.status_code == 200
    assert http.post("/_test/import", json=exported.json()).status_code == 204
    assert http.post("/_test/reset", json=RESET).status_code == 204
