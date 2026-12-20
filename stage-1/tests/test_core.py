"""Core domain regressions for Exposure Stage 1, driven through `app.Service`."""
from __future__ import annotations

import pytest

from app import ApiError, Service

from conftest import reset_body


def expect(fn, *args, status=422, code="validation_failed"):
    with pytest.raises(ApiError) as info:
        fn(*args)
    assert info.value.status == status, info.value
    assert info.value.code == code, info.value
    return info.value


def exposure_for(rows, advisory_id):
    matches = [row for row in rows if row["advisory_id"] == advisory_id]
    assert len(matches) == 1, rows
    return matches[0]


# ---- auth and permission order -------------------------------------------------------

def test_missing_and_unknown_tokens_are_401(svc):
    expect(svc.get_deployment, None, "d1", status=401, code="unauthenticated")
    expect(svc.get_deployment, "nope", "d1", status=401, code="unauthenticated")


def test_known_caller_without_permission_is_403(svc):
    expect(svc.release, "team-token",
           {"package": "libz", "version": "1.0.0", "day": 0}, "k",
           status=403, code="forbidden")
    expect(svc.summary, "team-token", status=403, code="forbidden")
    expect(svc.scan, "feed-token", "d1", {"day": 0, "packages": []}, "k",
           status=403, code="forbidden")


def test_other_teams_deployment_is_404_not_403(make_svc):
    service = make_svc(teams=[{"team_id": "t1", "token": "team-token"},
                              {"team_id": "t2", "token": "team2-token"}],
                       deployments=[{"deployment_id": "d1", "team_id": "t2",
                                     "criticality": 3, "windows": [0]}])
    expect(service.get_deployment, "team-token", "d1", status=404, code="not_found")
    assert service.get_deployment("team2-token", "d1")["deployment"]["deployment_id"] == "d1"
    assert service.get_deployment("ops-token", "d1")["deployment"]["deployment_id"] == "d1"


def test_validation_order_token_permission_path_id_body(svc):
    expect(svc.release, "bad-token", {}, None, status=401, code="unauthenticated")
    expect(svc.release, "team-token", {}, None, status=403, code="forbidden")
    expect(svc.scan, "scanner-token", "nope", {}, None, status=404, code="not_found")
    expect(svc.flag_exploited, "feed-token", "nope", {}, None,
           status=404, code="not_found")
    expect(svc.change_deployment, "ops-token", "nope", {}, None,
           status=404, code="not_found")


def test_stale_time_is_checked_before_state(svc):
    assert svc.release("feed-token", {"package": "libz", "version": "1.0.0",
                                     "day": 10}, "k1")[0] == 201
    expect(svc.release, "feed-token", {"package": "libz", "version": "1.0.0",
                                      "day": 5}, "k2",
           status=409, code="stale_time")
    expect(svc.scan, "scanner-token", "d1",
           {"day": 5, "packages": [{"package": "unreleased", "version": "1.0.0"}]},
           "k3", status=409, code="stale_time")


def test_refused_request_does_not_raise_the_highest_day(svc):
    svc.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 5}, "k1")
    expect(svc.release, "feed-token", {"package": "libz", "version": "2.0.0",
                                      "day": 3}, "k2",
           status=409, code="stale_time")
    expect(svc.release, "feed-token", {"package": "libz", "version": "2.0.0",
                                      "day": 4}, "k3",
           status=409, code="stale_time")
    assert svc.release("feed-token", {"package": "libz", "version": "2.0.0",
                                     "day": 5}, "k4")[0] == 201


# ---- reset ---------------------------------------------------------------------------

def test_reset_validation_changes_nothing(svc):
    svc.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "k1")
    before = svc.export_state()
    bad = reset_body()
    bad["deployments"][0]["criticality"] = 0
    expect(svc.reset, bad)
    assert svc.export_state() == before


def test_reset_clears_history_and_highest_day(svc):
    svc.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 10}, "k1")
    svc.reset(reset_body())
    assert svc.summary("ops-token")["day"] == 0
    assert svc.release("feed-token", {"package": "libz", "version": "1.0.0",
                                     "day": 0}, "k2")[0] == 201


def test_reset_requires_known_team_and_distinct_windows(svc):
    bad = reset_body(deployments=[{"deployment_id": "d1", "team_id": "nope",
                                   "criticality": 1, "windows": [0]}])
    expect(svc.reset, bad)
    bad = reset_body(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                   "criticality": 1, "windows": [0, 0]}])
    expect(svc.reset, bad)


# ---- releases and advisories ---------------------------------------------------------

def test_release_conflicts_and_validation(svc):
    assert svc.release("feed-token", {"package": "libz", "version": "1.2.3",
                                     "day": 0}, "k1") == (
        201, {"release": {"package": "libz", "version": "1.2.3", "day": 0}})
    expect(svc.release, "feed-token", {"package": "libz", "version": "1.2.3",
                                      "day": 0}, "k2",
           status=409, code="already_released")
    expect(svc.release, "feed-token", {"package": "libz", "version": "01.2.3",
                                      "day": 0}, "k3")
    expect(svc.release, "feed-token", {"package": "Libz", "version": "1.2.3",
                                      "day": 0}, "k4")


def test_advisory_lifecycle(svc):
    status, body = svc.create_advisory(
        "feed-token", {"advisory_id": "A1", "package": "libz",
                       "ranges": [{"introduced": "1.0.0", "fixed": "1.2.0"}],
                       "severity": 75, "likelihood": 120, "day": 3}, "k1")
    assert status == 201
    assert body["advisory"]["published_day"] == 3
    assert body["advisory"]["exploited_day"] is None
    expect(svc.create_advisory, "feed-token",
           {"advisory_id": "A1", "package": "libz",
            "ranges": [{"introduced": None, "fixed": None}],
            "severity": 0, "likelihood": 0, "day": 3}, "k2",
           status=409, code="already_exists")
    status, body = svc.flag_exploited("feed-token", "A1", {"day": 9}, "k3")
    assert status == 200 and body["advisory"]["exploited_day"] == 9
    expect(svc.flag_exploited, "feed-token", "A1", {"day": 9}, "k4",
           status=409, code="already_exploited")
    assert svc.get_advisory("ops-token", "A1")["advisory"]["exploited_day"] == 9
    expect(svc.get_advisory, "team-token", "A1", status=403, code="forbidden")
    expect(svc.get_advisory, "ops-token", "nope", status=404, code="not_found")


def test_advisory_range_rules(svc):
    base = {"advisory_id": "A1", "package": "libz", "severity": 1,
            "likelihood": 1, "day": 0}
    expect(svc.create_advisory, "feed-token", {**base, "ranges": []}, "k1")
    expect(svc.create_advisory, "feed-token",
           {**base, "ranges": [{"introduced": "2.0.0", "fixed": "1.0.0"}]}, "k2")
    expect(svc.create_advisory, "feed-token",
           {**base, "ranges": [{"introduced": "1.0.0"}]}, "k3")
    expect(svc.create_advisory, "feed-token",
           {**base, "ranges": [{"introduced": None, "fixed": None}] * 11}, "k4")


# ---- scans and exposures -------------------------------------------------------------

@pytest.mark.parametrize("severity,days", [(95, 7), (90, 7), (89, 30), (70, 30),
                                          (69, 90), (40, 90), (39, 180), (0, 180)])
def test_fix_by_bands(make_svc, severity, days):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "0.0.0", "fixed": None}],
                             "severity": severity, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 4, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    row = exposure_for(service.list_exposures("ops-token")["exposures"], "A1")
    assert row["opened_day"] == 4
    assert row["fix_by"] == 4 + days
    assert row["version"] == "1.0.0"


def test_scan_replaces_packages_and_closes_exposures(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    for version in ("1.0.0", "2.0.0"):
        service.release("feed-token", {"package": "libz", "version": version,
                                       "day": 0}, "r" + version)
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 95, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 1, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s1")
    assert len(service.list_exposures("ops-token")["exposures"]) == 1
    deployment = service.get_deployment("ops-token", "d1")["deployment"]
    assert deployment["packages"] == [{"package": "libz", "version": "1.0.0"}]
    assert deployment["last_scan_day"] == 1

    service.scan("scanner-token", "d1",
                 {"day": 2, "packages": [{"package": "libz", "version": "2.0.0"}]}, "s2")
    assert service.list_exposures("ops-token")["exposures"] == []
    assert service.get_deployment("ops-token", "d1")["deployment"]["packages"] == [
        {"package": "libz", "version": "2.0.0"}]


def test_rescan_same_exposure_keeps_opened_day_and_fix_by(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    for version in ("1.0.0", "1.5.0"):
        service.release("feed-token", {"package": "libz", "version": version,
                                       "day": 0}, "r" + version)
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 95, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 1, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s1")
    service.scan("scanner-token", "d1",
                 {"day": 3, "packages": [{"package": "libz", "version": "1.5.0"}]}, "s2")
    rows = service.list_exposures("ops-token")["exposures"]
    assert len(rows) == 1
    assert rows[0]["opened_day"] == 1
    assert rows[0]["fix_by"] == 8
    assert rows[0]["version"] == "1.5.0"


def test_reopened_exposure_is_new(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    for version in ("1.0.0", "2.0.0"):
        service.release("feed-token", {"package": "libz", "version": version,
                                       "day": 0}, "r" + version)
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 95, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 1, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s1")
    service.scan("scanner-token", "d1",
                 {"day": 2, "packages": [{"package": "libz", "version": "2.0.0"}]}, "s2")
    service.scan("scanner-token", "d1",
                 {"day": 5, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s3")
    rows = service.list_exposures("ops-token")["exposures"]
    assert len(rows) == 1
    assert rows[0]["opened_day"] == 5
    assert rows[0]["fix_by"] == 12


def test_advisory_publication_opens_exposure(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    assert service.list_exposures("ops-token")["exposures"] == []
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}],
                             "severity": 50, "likelihood": 0, "day": 2}, "a")
    row = exposure_for(service.list_exposures("ops-token")["exposures"], "A1")
    assert row["opened_day"] == 2
    assert row["fix_by"] == 92


def test_scan_validation(svc):
    svc.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    expect(svc.scan, "scanner-token", "d1",
           {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"},
                                   {"package": "libz", "version": "1.0.0"}]}, "k1")
    expect(svc.scan, "scanner-token", "d1",
           {"day": 0, "packages": [{"package": "libz", "version": "9.9.9"}]}, "k2",
           status=409, code="unknown_release")
    expect(svc.scan, "scanner-token", "d1",
           {"day": 0, "packages": [{"package": "libz", "version": "1.0.0",
                                    "extra": 1}]}, "k3")


def test_empty_scan_runs_nothing(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}],
                             "severity": 50, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s1")
    assert len(service.list_exposures("ops-token")["exposures"]) == 1
    service.scan("scanner-token", "d1", {"day": 1, "packages": []}, "s2")
    assert service.list_exposures("ops-token")["exposures"] == []
    assert service.get_deployment("ops-token", "d1")["deployment"]["packages"] == []


# ---- changes -------------------------------------------------------------------------

def test_change_updates_record_but_not_fix_by(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}],
                             "severity": 95, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    status, body = service.change_deployment(
        "ops-token", "d1", {"day": 1, "criticality": 5, "windows": [1, 4]}, "c")
    assert status == 200
    assert body["deployment"]["criticality"] == 5
    assert body["deployment"]["windows"] == [1, 4]
    row = service.list_exposures("ops-token")["exposures"][0]
    assert row["fix_by"] == 7
    assert service.get_deployment("ops-token", "d1")["deployment"]["criticality"] == 5


def test_change_validation(svc):
    expect(svc.change_deployment, "ops-token", "d1", {"day": 0}, "k")
    expect(svc.change_deployment, "ops-token", "d1",
           {"day": 0, "criticality": 9}, "k2")
    expect(svc.change_deployment, "ops-token", "d1",
           {"day": 0, "windows": []}, "k3")


# ---- summary and weights -------------------------------------------------------------

def test_summary_counts_and_risk(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}],
                             "severity": 100, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    assert service.summary("ops-token") == {
        "day": 0, "open_exposures": 1, "overdue": 0, "exploited_open": 0, "risk": 300}
    service.flag_exploited("feed-token", "A1", {"day": 1}, "e")
    assert service.summary("ops-token")["risk"] == 3000
    service.change_deployment("ops-token", "d1", {"day": 2, "criticality": 5}, "c")
    assert service.summary("ops-token")["risk"] == 5000
    service.release("feed-token", {"package": "other", "version": "1.0.0", "day": 8}, "r2")
    summary = service.summary("ops-token")
    assert summary["day"] == 8
    assert summary["overdue"] == 1
    assert summary["exploited_open"] == 1
    assert summary["risk"] == 25000


# ---- exposures listing ---------------------------------------------------------------

def _two_advisories(service):
    for advisory_id in ("A1", "A2"):
        service.create_advisory("feed-token",
                                {"advisory_id": advisory_id, "package": "libz",
                                 "ranges": [{"introduced": None, "fixed": None}],
                                 "severity": 50, "likelihood": 0, "day": 0},
                                "a" + advisory_id)


def test_exposures_ordering_filters_and_pagination(make_svc):
    service = make_svc(teams=[{"team_id": "t1", "token": "team-token"},
                              {"team_id": "t2", "token": "team2-token"}],
                       deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 1, "windows": [0]},
                                    {"deployment_id": "d2", "team_id": "t1",
                                     "criticality": 1, "windows": [0]},
                                    {"deployment_id": "d3", "team_id": "t2",
                                     "criticality": 1, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    _two_advisories(service)
    for deployment_id in ("d1", "d2", "d3"):
        service.scan("scanner-token", deployment_id,
                     {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]},
                     "s" + deployment_id)

    everything = service.list_exposures("ops-token")["exposures"]
    assert [(row["deployment_id"], row["advisory_id"]) for row in everything] == [
        ("d1", "A1"), ("d1", "A2"), ("d2", "A1"), ("d2", "A2"),
        ("d3", "A1"), ("d3", "A2")]

    page = service.list_exposures("ops-token", limit=4)
    assert len(page["exposures"]) == 4 and page["has_more"] is True
    tail = service.list_exposures("ops-token", limit=4, after="d2/A2")
    assert [(row["deployment_id"], row["advisory_id"]) for row in tail["exposures"]] == [
        ("d3", "A1"), ("d3", "A2")]
    assert tail["has_more"] is False

    only_d2 = service.list_exposures("ops-token", deployment_id="d2")["exposures"]
    assert {row["deployment_id"] for row in only_d2} == {"d2"}
    team_rows = service.list_exposures("team-token")["exposures"]
    assert {row["deployment_id"] for row in team_rows} == {"d1", "d2"}

    expect(lambda: service.list_exposures("team-token", deployment_id="d3"),
           status=404, code="not_found")
    assert service.list_exposures("ops-token", deployment_id="d3")["exposures"]
    expect(lambda: service.list_exposures("ops-token", limit=0))
    expect(lambda: service.list_exposures("ops-token", limit=501))
    expect(lambda: service.list_exposures("ops-token", after="d1"))


# ---- plans ---------------------------------------------------------------------------

def _plan_setup(service):
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r1")
    service.release("feed-token", {"package": "libz", "version": "1.1.0", "day": 0}, "r2")
    service.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 0}, "r3")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 100, "likelihood": 0, "day": 0}, "a1")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s1")


def test_plan_picks_oldest_closing_version(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    _plan_setup(service)
    status, body = service.create_plan("ops-token", {"day": 0, "slots": 5}, "p1")
    assert status == 201
    assert body["plan"]["upgrades"] == [
        {"deployment_id": "d1", "package": "libz", "version": "2.0.0"}]
    assert service.get_deployment("ops-token", "d1")["deployment"]["packages"] == [
        {"package": "libz", "version": "1.0.0"}]
    expect(service.create_plan, "ops-token", {"day": 0, "slots": 1}, "p2",
           status=409, code="already_planned")


def test_plan_respects_windows_and_slots(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [1]}])
    _plan_setup(service)
    assert service.create_plan("ops-token", {"day": 0, "slots": 5}, "p1")[1][
        "plan"]["upgrades"] == []
    assert service.create_plan("ops-token", {"day": 1, "slots": 0}, "p2")[1][
        "plan"]["upgrades"] == []


def test_plan_one_upgrade_per_deployment_and_package(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 3, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r1")
    service.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 0}, "r2")
    for advisory_id in ("A1", "A2"):
        service.create_advisory("feed-token",
                                {"advisory_id": advisory_id, "package": "libz",
                                 "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                                 "severity": 50, "likelihood": 0, "day": 0}, "a" + advisory_id)
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    upgrades = service.create_plan("ops-token", {"day": 0, "slots": 10}, "p")[1][
        "plan"]["upgrades"]
    assert upgrades == [{"deployment_id": "d1", "package": "libz", "version": "2.0.0"}]


def test_plan_ranks_by_weight_then_ids(make_svc):
    service = make_svc(deployments=[
        {"deployment_id": "d1", "team_id": "t1", "criticality": 1, "windows": [0]},
        {"deployment_id": "d2", "team_id": "t1", "criticality": 5, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r1")
    service.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 0}, "r2")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 50, "likelihood": 0, "day": 0}, "a")
    for deployment_id in ("d1", "d2"):
        service.scan("scanner-token", deployment_id,
                     {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]},
                     "s" + deployment_id)
    upgrades = service.create_plan("ops-token", {"day": 0, "slots": 10}, "p")[1][
        "plan"]["upgrades"]
    assert [upgrade["deployment_id"] for upgrade in upgrades] == ["d2", "d1"]


# ---- tokens --------------------------------------------------------------------------

def test_token_rotation_moves_identity(svc):
    status, body = svc.rotate_token("ops-token", {"team_id": "t1", "token": "team-new",
                                                 "day": 0}, "k1")
    assert status == 200 and body == {"token": {"team_id": "t1", "day": 0}}
    expect(svc.get_deployment, "team-token", "d1", status=401, code="unauthenticated")
    assert svc.get_deployment("team-new", "d1")["deployment"]["deployment_id"] == "d1"
    expect(svc.rotate_token, "ops-token", {"team_id": "t1", "token": "team-new",
                                          "day": 0}, "k2",
           status=409, code="token_taken")
    expect(svc.rotate_token, "ops-token", {"team_id": "t1", "token": "feed-token",
                                          "day": 0}, "k3",
           status=409, code="token_taken")
    expect(svc.rotate_token, "ops-token", {"team_id": "nope", "token": "x",
                                          "day": 0}, "k4",
           status=404, code="not_found")


def test_role_rotation(svc):
    status, body = svc.rotate_token("ops-token", {"role": "feed", "token": "feed2",
                                                 "day": 0}, "k1")
    assert status == 200 and body == {"token": {"role": "feed", "day": 0}}
    expect(svc.release, "feed-token", {"package": "libz", "version": "1.0.0",
                                      "day": 0}, "k2",
           status=401, code="unauthenticated")
    assert svc.release("feed2", {"package": "libz", "version": "1.0.0", "day": 0},
                       "k3")[0] == 201
    expect(svc.rotate_token, "ops-token", {"role": "ops", "token": "x", "day": 0}, "k4")
    expect(svc.rotate_token, "ops-token", {"role": "feed", "team_id": "t1",
                                          "token": "x", "day": 0}, "k5")


# ---- idempotency ---------------------------------------------------------------------

def test_idempotent_replay_has_no_second_effect(svc):
    body = {"package": "libz", "version": "1.0.0", "day": 0}
    first = svc.release("feed-token", body, "k1")
    assert first == svc.release("feed-token", body, "k1")
    assert len(svc.export_state()["releases"]) == 1
    expect(svc.release, "feed-token", {**body, "version": "2.0.0"}, "k1",
           status=409, code="idempotency_key_reuse")
    expect(svc.create_advisory, "feed-token",
           {"advisory_id": "A1", "package": "libz",
            "ranges": [{"introduced": None, "fixed": None}],
            "severity": 1, "likelihood": 1, "day": 0}, "k1",
           status=409, code="idempotency_key_reuse")


def test_idempotent_replay_of_a_refusal(svc):
    body = {"package": "libz", "version": "1.0.0", "day": 0}
    svc.release("feed-token", body, "k1")
    with pytest.raises(ApiError) as first:
        svc.release("feed-token", body, "k2")
    replay = svc.release("feed-token", body, "k2")
    assert replay == (first.value.status, first.value.to_body())


def test_replay_is_recognised_before_stale_time(svc):
    svc.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 5}, "k1")
    svc.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 10}, "k2")
    assert svc.release("feed-token", {"package": "libz", "version": "1.0.0",
                                     "day": 5}, "k1")[0] == 201
    expect(svc.release, "feed-token", {"package": "libz", "version": "3.0.0",
                                      "day": 5}, "k3", status=409, code="stale_time")


def test_keys_are_scoped_to_the_caller_not_the_token(svc):
    svc.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "k1")
    svc.rotate_token("ops-token", {"role": "feed", "token": "feed2", "day": 0}, "rot")
    assert svc.release("feed2", {"package": "libz", "version": "1.0.0", "day": 0},
                       "k1")[0] == 201
    assert len(svc.export_state()["releases"]) == 1
    expect(svc.release, "feed2", {"package": "libz", "version": "2.0.0", "day": 0},
           "k1", status=409, code="idempotency_key_reuse")


def test_missing_or_long_idempotency_key_is_422(svc):
    body = {"package": "libz", "version": "1.0.0", "day": 0}
    expect(svc.release, "feed-token", body, None)
    expect(svc.release, "feed-token", body, "")
    expect(svc.release, "feed-token", body, "x" * 201)
    assert svc.release("feed-token", body, "x" * 200)[0] == 201


# ---- export / import -----------------------------------------------------------------

def _populated_service(tmp_path, name):
    service = Service(str(tmp_path / name))
    service.reset(reset_body(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                           "criticality": 3, "windows": [0]}]))
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r1")
    service.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 0}, "r2")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 95, "likelihood": 5, "day": 0}, "a1")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s1")
    service.flag_exploited("feed-token", "A1", {"day": 1}, "e1")
    service.change_deployment("ops-token", "d1", {"day": 1, "criticality": 4}, "c1")
    service.rotate_token("ops-token", {"team_id": "t1", "token": "team-new",
                                       "day": 1}, "t1")
    service.create_plan("ops-token", {"day": 1, "slots": 3}, "p1")
    return service


def test_export_import_roundtrip_restores_behaviour(tmp_path):
    original = _populated_service(tmp_path, "a")
    document = original.export_state()

    restored = Service(str(tmp_path / "b"))
    restored.import_state(document)

    again = restored.export_state()
    assert {key: value for key, value in again.items() if key != "seq"} == {
        key: value for key, value in document.items() if key != "seq"}
    assert restored.summary("ops-token") == original.summary("ops-token")
    assert restored.list_exposures("ops-token") == original.list_exposures("ops-token")
    assert restored.get_deployment("ops-token", "d1") == original.get_deployment(
        "ops-token", "d1")

    replay = restored.release("feed-token", {"package": "libz", "version": "1.0.0",
                                             "day": 0}, "r1")
    assert replay == (201, {"release": {"package": "libz", "version": "1.0.0", "day": 0}})
    expect(restored.release, "feed-token", {"package": "libz", "version": "3.0.0",
                                           "day": 0}, "fresh",
           status=409, code="stale_time")


def test_import_of_a_foreign_document_changes_nothing(tmp_path):
    service = _populated_service(tmp_path, "a")
    before = service.export_state()
    for document in (None, [], {}, {"format": "something-else"},
                     {**before, "format_version": 99}):
        expect(service.import_state, document)
        assert service.export_state() == before


# ---- additional edge cases -----------------------------------------------------------

def test_multiple_ranges_and_boundary_versions(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 1, "windows": [0]}])
    for version in ("1.0.0", "1.5.0", "2.0.0", "3.0.0"):
        service.release("feed-token", {"package": "libz", "version": version,
                                       "day": 0}, "r" + version)
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "1.5.0"},
                                        {"introduced": "2.0.0", "fixed": "3.0.0"}],
                             "severity": 10, "likelihood": 0, "day": 0}, "a")

    def open_now(day, version):
        service.scan("scanner-token", "d1",
                     {"day": day, "packages": [{"package": "libz", "version": version}]},
                     f"s{day}")
        return len(service.list_exposures("ops-token")["exposures"])

    assert open_now(0, "1.0.0") == 1
    assert open_now(1, "1.5.0") == 0
    assert open_now(2, "2.0.0") == 1
    assert open_now(3, "3.0.0") == 0


def test_scan_closes_only_the_advisory_that_stops_holding(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 1, "windows": [0]}])
    for version in ("1.0.0", "2.5.0"):
        service.release("feed-token", {"package": "libz", "version": version,
                                       "day": 0}, "r" + version)
    for advisory_id, fixed in (("A1", "2.0.0"), ("A2", "3.0.0")):
        service.create_advisory("feed-token",
                                {"advisory_id": advisory_id, "package": "libz",
                                 "ranges": [{"introduced": "1.0.0", "fixed": fixed}],
                                 "severity": 95, "likelihood": 0, "day": 0},
                                "a" + advisory_id)
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s1")
    assert len(service.list_exposures("ops-token")["exposures"]) == 2
    service.scan("scanner-token", "d1",
                 {"day": 1, "packages": [{"package": "libz", "version": "2.5.0"}]}, "s2")
    rows = service.list_exposures("ops-token")["exposures"]
    assert [row["advisory_id"] for row in rows] == ["A2"]
    assert rows[0]["version"] == "2.5.0"
    assert rows[0]["opened_day"] == 0
    assert rows[0]["fix_by"] == 7


def test_exposure_overdue_and_exploited_fields(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 1, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": None, "fixed": None}],
                             "severity": 95, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    service.flag_exploited("feed-token", "A1", {"day": 1}, "e")
    row = service.list_exposures("ops-token")["exposures"][0]
    assert row["exploited"] is True and row["overdue"] is False
    service.release("feed-token", {"package": "other", "version": "1.0.0", "day": 7}, "r7")
    assert service.list_exposures("ops-token")["exposures"][0]["overdue"] is False
    service.release("feed-token", {"package": "other", "version": "2.0.0", "day": 8}, "r8")
    assert service.list_exposures("ops-token")["exposures"][0]["overdue"] is True


def test_plan_raises_highest_day_and_blocks_earlier_days(svc):
    assert svc.create_plan("ops-token", {"day": 5, "slots": 0}, "p1")[0] == 201
    expect(svc.release, "feed-token", {"package": "libz", "version": "1.0.0",
                                      "day": 4}, "r", status=409, code="stale_time")
    expect(svc.create_plan, "ops-token", {"day": 5, "slots": 0}, "p2",
           status=409, code="already_planned")
    assert svc.create_plan("ops-token", {"day": 6, "slots": 0}, "p3")[0] == 201


def test_plan_slots_takes_only_top_ranked(make_svc):
    service = make_svc(deployments=[
        {"deployment_id": "d1", "team_id": "t1", "criticality": 1, "windows": [0]},
        {"deployment_id": "d2", "team_id": "t1", "criticality": 5, "windows": [0]}])
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r1")
    service.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 0}, "r2")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 50, "likelihood": 0, "day": 0}, "a")
    for deployment_id in ("d1", "d2"):
        service.scan("scanner-token", deployment_id,
                     {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]},
                     "s" + deployment_id)
    upgrades = service.create_plan("ops-token", {"day": 0, "slots": 1}, "p")[1][
        "plan"]["upgrades"]
    assert upgrades == [{"deployment_id": "d2", "package": "libz", "version": "2.0.0"}]


def test_plan_weight_uses_exploited_multiplier(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 5, "windows": [0, 1, 2, 3, 4, 5, 6]}])
    for version in ("1.0.0", "2.0.0", "3.0.0"):
        service.release("feed-token", {"package": "libz", "version": version,
                                       "day": 0}, "r" + version)
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 40, "likelihood": 0, "day": 0}, "a1")
    service.create_advisory("feed-token",
                            {"advisory_id": "A2", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "3.0.0"}],
                             "severity": 100, "likelihood": 0, "day": 0}, "a2")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    service.flag_exploited("feed-token", "A1", {"day": 1}, "e")
    upgrades = service.create_plan("ops-token", {"day": 1, "slots": 1}, "p")[1][
        "plan"]["upgrades"]
    assert upgrades == [{"deployment_id": "d1", "package": "libz", "version": "2.0.0"}]


def test_plan_weight_uses_overdue_multiplier(make_svc):
    service = make_svc(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                     "criticality": 5, "windows": [0, 1, 2, 3, 4, 5, 6]}])
    for version in ("1.0.0", "2.5.0", "3.0.0"):
        service.release("feed-token", {"package": "libz", "version": version,
                                       "day": 0}, "r" + version)
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 90, "likelihood": 0, "day": 0}, "a1")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    service.create_advisory("feed-token",
                            {"advisory_id": "A2", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "3.0.0"}],
                             "severity": 100, "likelihood": 0, "day": 5}, "a2")
    service.release("feed-token", {"package": "other", "version": "1.0.0", "day": 8}, "r8")
    upgrades = service.create_plan("ops-token", {"day": 8, "slots": 1}, "p")[1][
        "plan"]["upgrades"]
    assert upgrades == [{"deployment_id": "d1", "package": "libz", "version": "2.5.0"}]


def test_token_rotation_stale_check_changes_nothing(svc):
    svc.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 5}, "r")
    expect(svc.rotate_token, "ops-token", {"team_id": "t1", "token": "team-new",
                                          "day": 3}, "k",
           status=409, code="stale_time")
    assert svc.get_deployment("team-token", "d1")["deployment"]["deployment_id"] == "d1"
    expect(svc.get_deployment, "team-new", "d1", status=401, code="unauthenticated")


def test_stale_scan_changes_nothing(svc):
    svc.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 5}, "r1")
    svc.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 5}, "r2")
    svc.scan("scanner-token", "d1",
             {"day": 5, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s1")
    expect(svc.scan, "scanner-token", "d1",
           {"day": 4, "packages": [{"package": "libz", "version": "2.0.0"}]}, "s2",
           status=409, code="stale_time")
    assert svc.get_deployment("ops-token", "d1")["deployment"]["packages"] == [
        {"package": "libz", "version": "1.0.0"}]


def test_invalid_query_values(svc):
    expect(lambda: svc.list_exposures("ops-token", limit="abc"))
    expect(lambda: svc.list_exposures("ops-token", limit=True))
    expect(lambda: svc.list_exposures("ops-token", after="d1/"))


def test_advisory_range_rejects_unknown_nested_field(svc):
    expect(svc.create_advisory, "feed-token",
           {"advisory_id": "A1", "package": "libz",
            "ranges": [{"introduced": None, "fixed": None, "extra": 1}],
            "severity": 1, "likelihood": 1, "day": 0}, "k")
