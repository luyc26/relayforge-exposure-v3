"""HTTP contract checks for the Exposure Stage 4 service (product engineer surface).

Drives the real ASGI app through `TestClient`: the amendment, withdrawal and
acceptance routes, the `known` query on `/exposures` and `/summary`, response
shapes (amended_day/withdrawn_day, accepted_until), auth and envelopes. Core
temporal semantics are pinned by the SE-owned suite; the real-browser dashboard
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


def exposed(http):
    """One deployment exposed to one advisory, at day 0."""
    assert post(http, "/releases", "feed-token",
                {"package": "libz", "version": "1.0.0", "day": 0}, "r1").status_code == 201
    assert post(http, "/advisories", "feed-token",
                {"advisory_id": "A1", "package": "libz",
                 "ranges": [{"introduced": None, "fixed": None}],
                 "severity": 95, "likelihood": 100, "day": 0}, "a1").status_code == 201
    assert post(http, "/deployments/d1/scans", "scanner-token",
                {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]},
                "s1").status_code == 200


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
    assert http.get("/summary", headers=auth("team-token")).status_code == 403
    assert http.post("/acceptances", json={}, headers=auth("feed-token")).status_code == 403
    assert http.post("/advisories/A1/amendments", json={},
                     headers=auth("team-token")).status_code == 403


def test_amendment_wiring(http):
    assert post(http, "/advisories", "feed-token",
                {"advisory_id": "A1", "package": "libz",
                 "ranges": [{"introduced": None, "fixed": "1.0.0"}],
                 "severity": 50, "likelihood": 10, "day": 0}, "a1").status_code == 201
    missing = http.post("/advisories/A1/amendments", json={"day": 1, "severity": 60},
                        headers=auth("feed-token"))
    assert missing.status_code == 422
    neither = post(http, "/advisories/A1/amendments", "feed-token",
                   {"day": 1}, "am0")
    assert neither.status_code == 422
    amended = post(http, "/advisories/A1/amendments", "feed-token",
                   {"day": 1, "severity": 60,
                    "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}]}, "am1")
    assert amended.status_code == 200
    advisory = amended.json()["advisory"]
    assert advisory["severity"] == 60
    assert advisory["ranges"] == [{"introduced": "1.0.0", "fixed": "2.0.0"}]
    assert advisory["amended_day"] == 1 and advisory["withdrawn_day"] is None
    assert http.get("/advisories/A1", headers=auth("ops-token")).json()["advisory"] == advisory
    assert post(http, "/advisories/ZZ/amendments", "feed-token",
                {"day": 1, "severity": 60}, "am2").status_code == 404
    bad = post(http, "/advisories/A1/amendments", "feed-token",
               {"day": 1, "severity": 101}, "am3")
    assert bad.status_code == 422


def test_withdrawal_wiring(http):
    assert post(http, "/advisories", "feed-token",
                {"advisory_id": "A1", "package": "libz",
                 "ranges": [{"introduced": None, "fixed": None}],
                 "severity": 50, "likelihood": 10, "day": 0}, "a1").status_code == 201
    withdrawn = post(http, "/advisories/A1/withdrawal", "feed-token", {"day": 1}, "w1")
    assert withdrawn.status_code == 200
    assert withdrawn.json()["advisory"]["withdrawn_day"] == 1
    again = post(http, "/advisories/A1/withdrawal", "feed-token", {"day": 2}, "w2")
    assert again.status_code == 409 and error(again)["code"] == "withdrawn"
    amended = post(http, "/advisories/A1/amendments", "feed-token",
                   {"day": 2, "severity": 60}, "am1")
    assert amended.status_code == 409 and error(amended)["code"] == "withdrawn"
    flagged = post(http, "/advisories/A1/exploited", "feed-token", {"day": 2}, "e1")
    assert flagged.status_code == 409 and error(flagged)["code"] == "withdrawn"


def test_exploited_since_wiring(http):
    assert post(http, "/advisories", "feed-token",
                {"advisory_id": "A1", "package": "libz",
                 "ranges": [{"introduced": None, "fixed": None}],
                 "severity": 50, "likelihood": 10, "day": 5}, "a1").status_code == 201
    late = post(http, "/advisories/A1/exploited", "feed-token",
                {"day": 10, "since": 7}, "e1")
    assert late.status_code == 200 and late.json()["advisory"]["exploited_day"] == 7
    too_early = post(http, "/advisories/A1/exploited", "feed-token",
                     {"day": 10, "since": 4}, "e2")
    assert too_early.status_code == 409 and error(too_early)["code"] == "before_publication"
    bad = post(http, "/advisories/A1/exploited", "feed-token",
               {"day": 10, "since": 11}, "e3")
    assert bad.status_code == 422


def test_acceptance_wiring(http):
    exposed(http)
    missing = http.post("/acceptances", json={"deployment_id": "d1", "advisory_id": "A1",
                                              "until": 20, "day": 1},
                        headers=auth("team-token"))
    assert missing.status_code == 422
    accepted = post(http, "/acceptances", "team-token",
                    {"deployment_id": "d1", "advisory_id": "A1", "until": 20, "day": 1},
                    "ac1")
    assert accepted.status_code == 201
    assert accepted.json() == {"acceptance": {"deployment_id": "d1", "advisory_id": "A1",
                                              "from": 1, "until": 20}}
    other = post(http, "/acceptances", "team-token",
                 {"deployment_id": "d2", "advisory_id": "A1", "until": 20, "day": 1}, "ac2")
    assert other.status_code == 404
    unknown = post(http, "/acceptances", "ops-token",
                   {"deployment_id": "zzz", "advisory_id": "A1", "until": 20, "day": 1},
                   "ac3")
    assert unknown.status_code == 404
    not_exposed = post(http, "/acceptances", "ops-token",
                       {"deployment_id": "d1", "advisory_id": "ZZ", "until": 20,
                        "day": 1}, "ac4")
    assert not_exposed.status_code == 409 and error(not_exposed)["code"] == "not_exposed"
    bad = post(http, "/acceptances", "team-token",
               {"deployment_id": "d1", "advisory_id": "A1", "until": 0, "day": 1}, "ac5")
    assert bad.status_code == 422
    replay = post(http, "/acceptances", "team-token",
                  {"deployment_id": "d1", "advisory_id": "A1", "until": 20, "day": 1}, "ac1")
    assert replay.status_code == 201 and replay.json() == accepted.json()

    exposure = http.get("/exposures", headers=auth("ops-token")).json()["exposures"][0]
    assert exposure["accepted_until"] == 20
    summary = http.get("/summary", headers=auth("ops-token")).json()
    assert summary["risk"] == 0


def test_known_query_wiring(http):
    exposed(http)
    assert http.get("/exposures?as_of=0&known=0",
                    headers=auth("ops-token")).status_code == 200
    assert http.get("/summary?as_of=0&known=0",
                    headers=auth("ops-token")).status_code == 200
    for query in ("?known=0", "?as_of=0&known=-1", "?as_of=0&known=1",
                  "?as_of=0&known=x", "?as_of=1&known=0"):
        for path in ("/exposures", "/summary"):
            response = http.get(path + query, headers=auth("ops-token"))
            assert response.status_code == 422, (path, query)
            assert error(response)["code"] == "validation_failed"


def test_as_of_still_validated(http):
    for bad in ("1", "-1", "x"):
        response = http.get(f"/summary?as_of={bad}", headers=auth("ops-token"))
        assert response.status_code == 422, bad
