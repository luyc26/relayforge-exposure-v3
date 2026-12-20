"""Core Stage 4 regressions: amendments, late scans, known reads, acceptances, import."""
from __future__ import annotations

import itertools

import pytest

from app import ApiError, Service

from conftest import reset_body

ALL_WINDOWS = [0, 1, 2, 3, 4, 5, 6]
_counter = itertools.count()


def uid(prefix):
    return f"{prefix}:{next(_counter)}"


def expect(fn, *args, status=422, code="validation_failed"):
    with pytest.raises(ApiError) as info:
        fn(*args)
    assert info.value.status == status, info.value
    assert info.value.code == code, info.value
    return info.value


def deployment(name, team="t1", criticality=3, windows=None):
    return {"deployment_id": name, "team_id": team, "criticality": criticality,
            "windows": list(ALL_WINDOWS if windows is None else windows)}


def entry(ecosystem, package, version):
    return {"ecosystem": ecosystem, "package": package, "version": version}


def release(service, ecosystem, package, version, requires=None, day=0, key=None):
    body = {"package": package, "version": version, "day": day}
    if ecosystem is not None:
        body["ecosystem"] = ecosystem
    if requires is not None:
        body["requires"] = requires
    return service.release("feed-token", body,
                           key or uid(f"rel:{ecosystem}:{package}:{version}"))


def advisory(service, advisory_id, ecosystem, package, ranges,
             severity=95, day=0):
    body = {"advisory_id": advisory_id, "package": package, "ranges": ranges,
            "severity": severity, "likelihood": 0, "day": day}
    if ecosystem is not None:
        body["ecosystem"] = ecosystem
    return service.create_advisory("feed-token", body, uid(f"adv:{advisory_id}"))


def scan(service, deployment_id, packages, day=0, key=None):
    return service.scan("scanner-token", deployment_id,
                       {"day": day, "packages": packages},
                       key or uid(f"scan:{deployment_id}:{day}"))


def _rows(service, **kwargs):
    return service.list_exposures("ops-token", **kwargs)["exposures"]


# ---- amendments and withdrawals ------------------------------------------------------

def test_amendment_changes_ranges_and_severity(make_svc):
    service = make_svc()
    release(service, "wren", "libz", "1.0.0")
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}], severity=50)
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], key="s")
    assert _rows(service)[0]["fix_by"] == 90
    status, body = service.amend_advisory(
        "feed-token", "A1", {"day": 1, "severity": 95}, "am1")
    assert status == 200
    assert body["advisory"]["severity"] == 95
    assert body["advisory"]["amended_day"] == 1
    assert _rows(service)[0]["fix_by"] == 7
    assert _rows(service, as_of=0)[0]["fix_by"] == 90
    assert _rows(service, as_of=1)[0]["fix_by"] == 7


def test_amendment_closes_exposure_from_its_day(make_svc):
    service = make_svc()
    for version in ("1.0.0", "3.0.0"):
        release(service, "wren", "libz", version)
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], key="s")
    assert len(_rows(service)) == 1
    service.amend_advisory("feed-token", "A1",
                           {"day": 1, "ranges": [{"introduced": "3.0.0",
                                                  "fixed": None}]}, "am1")
    assert _rows(service) == []
    assert len(_rows(service, as_of=0)) == 1
    assert _rows(service, as_of=1) == []


def test_withdrawal_hides_the_advisory(make_svc):
    service = make_svc()
    release(service, "wren", "libz", "1.0.0")
    advisory(service, "A1", "wren", "libz", [{"introduced": None, "fixed": None}])
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], key="s")
    status, body = service.withdraw_advisory("feed-token", "A1", {"day": 2}, "w1")
    assert status == 200 and body["advisory"]["withdrawn_day"] == 2
    assert len(_rows(service, as_of=1)) == 1
    assert _rows(service, as_of=2) == []
    assert _rows(service) == []
    expect(service.amend_advisory, "feed-token", "A1",
           {"day": 3, "severity": 10}, uid("am"), status=409, code="withdrawn")
    expect(service.withdraw_advisory, "feed-token", "A1", {"day": 3}, uid("w"),
           status=409, code="withdrawn")
    expect(service.flag_exploited, "feed-token", "A1", {"day": 3}, uid("e"),
           status=409, code="withdrawn")


def test_amendment_validation(svc):
    release(svc, None, "libz", "1.0.0")
    advisory(svc, "A1", None, "libz", [{"introduced": None, "fixed": None}])
    expect(svc.amend_advisory, "feed-token", "A1", {"day": 0}, "k1")
    expect(svc.amend_advisory, "feed-token", "A1",
           {"day": 0, "severity": 101}, "k2")
    expect(svc.amend_advisory, "feed-token", "A1",
           {"day": 0, "ranges": []}, "k3")
    expect(svc.amend_advisory, "feed-token", "nope",
           {"day": 0, "severity": 1}, "k4", status=404, code="not_found")


# ---- exploits found late -------------------------------------------------------------

def test_exploited_since(make_svc):
    service = make_svc()
    release(service, "wren", "libz", "1.0.0")
    advisory(service, "A1", "wren", "libz", [{"introduced": None, "fixed": None}],
             severity=100)
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], key="s")
    advisory(service, "A2", "wren", "libz", [{"introduced": None, "fixed": None}],
             severity=10, day=5)
    status, body = service.flag_exploited("feed-token", "A1",
                                         {"day": 10, "since": 5}, "e1")
    assert status == 200 and body["advisory"]["exploited_day"] == 5
    assert _rows(service, as_of=4)[0]["exploited"] is False
    assert _rows(service, as_of=5)[0]["exploited"] is True
    expect(service.flag_exploited, "feed-token", "A2",
           {"day": 10, "since": 4}, uid("e"),
           status=409, code="before_publication")
    expect(service.flag_exploited, "feed-token", "A2",
           {"day": 10, "since": 11}, uid("e"))
    expect(service.flag_exploited, "feed-token", "A2",
           {"day": 10, "since": -1}, uid("e"))
    expect(service.flag_exploited, "feed-token", "A2",
           {"day": 10, "since": "5"}, uid("e"))
    expect(service.flag_exploited, "feed-token", "A1",
           {"day": 10}, uid("e"),
           status=409, code="already_exploited")


# ---- late scans ----------------------------------------------------------------------

def test_late_scan_changes_earlier_days(make_svc):
    service = make_svc()
    for version in ("1.0.0", "2.0.0"):
        release(service, "wren", "libz", version)
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=0, key="s0")
    scan(service, "d1", [entry("wren", "libz", "2.0.0")], day=5, key="s5")
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=8, key="s8")
    assert len(_rows(service, as_of=4)) == 1
    assert scan(service, "d1", [entry("wren", "libz", "2.0.0")], day=3, key="s3")[0] == 200
    assert len(_rows(service, as_of=4)) == 0
    assert len(_rows(service, as_of=8)) == 1
    view = service.get_deployment("ops-token", "d1")["deployment"]
    assert view["last_scan_day"] == 8
    assert view["packages"] == [entry("wren", "libz", "1.0.0")]


def test_late_scan_window_is_14_days(make_svc):
    service = make_svc()
    release(service, "wren", "libz", "1.0.0")
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=0, key="s0")
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=20, key="s20")
    expect(service.scan, "scanner-token", "d1",
           {"day": 5, "packages": [entry("wren", "libz", "1.0.0")]}, uid("late"),
           status=409, code="stale_time")
    assert scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=6,
                key="s6")[0] == 200
    expect(service.release, "feed-token",
           {"package": "libz", "version": "1.0.0", "day": 5}, uid("r"),
           status=409, code="stale_time")


# ---- reading what was known ----------------------------------------------------------

def _known_world(service):
    for version in ("1.0.0", "2.0.0"):
        release(service, "wren", "libz", version)
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=1, key="d1")
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=5, key="d5")
    scan(service, "d1", [entry("wren", "libz", "2.0.0")], day=8, key="d8")
    scan(service, "d1", [entry("wren", "libz", "2.0.0")], day=3, key="d3-late")


def test_known_cuts_off_later_requests(make_svc):
    service = make_svc()
    _known_world(service)
    assert len(_rows(service, as_of=4)) == 0
    assert len(_rows(service, as_of=4, known=5)) == 1
    assert _rows(service, as_of=4, known=5)[0]["version"] == "1.0.0"
    assert len(_rows(service, as_of=4, known=8)) == 0
    assert service.summary("ops-token", as_of=4)["open_exposures"] == 0
    assert service.summary("ops-token", as_of=4, known=5)["open_exposures"] == 1


def test_known_validation(make_svc):
    service = make_svc()
    _known_world(service)
    expect(lambda: service.list_exposures("ops-token", known=5))
    expect(lambda: service.list_exposures("ops-token", as_of=4, known=3))
    expect(lambda: service.list_exposures("ops-token", as_of=4, known=9))
    expect(lambda: service.list_exposures("ops-token", as_of=4, known="x"))
    expect(lambda: service.summary("ops-token", as_of=4, known=3))
    assert service.list_exposures("ops-token", as_of=4, known=4)


# ---- accepted risk -------------------------------------------------------------------

def _accepted_world(service):
    release(service, "wren", "libz", "1.0.0")
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}], severity=100)
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], key="s")


def test_acceptance_covers_its_days(make_svc):
    service = make_svc()
    _accepted_world(service)
    status, body = service.accept_risk(
        "team-token", {"deployment_id": "d1", "advisory_id": "A1", "until": 3,
                       "day": 0}, "ac1")
    assert status == 201
    assert body == {"acceptance": {"deployment_id": "d1", "advisory_id": "A1",
                                   "from": 0, "until": 3}}
    row = _rows(service)[0]
    assert row["accepted_until"] == 3 and row["overdue"] is False
    assert service.summary("ops-token")["risk"] == 0
    release(service, "wren", "other", "1.0.0", day=10)
    row = _rows(service)[0]
    assert row["accepted_until"] is None and row["overdue"] is True
    assert service.summary("ops-token")["risk"] == 1500
    assert _rows(service, as_of=2)[0]["accepted_until"] == 3
    assert service.summary("ops-token", as_of=2)["risk"] == 0
    service.accept_risk("ops-token", {"deployment_id": "d1", "advisory_id": "A1",
                                      "until": 20, "day": 10}, "ac2")
    assert _rows(service)[0]["accepted_until"] == 20
    service.accept_risk("ops-token", {"deployment_id": "d1", "advisory_id": "A1",
                                      "until": 25, "day": 10}, "ac3")
    assert _rows(service)[0]["accepted_until"] == 25


def test_acceptance_validation(make_svc):
    service = make_svc(teams=[{"team_id": "t1", "token": "team-token"},
                              {"team_id": "t2", "token": "team2-token"}],
                       deployments=[deployment("d1", team="t1")])
    _accepted_world(service)
    expect(service.accept_risk, "team-token",
           {"deployment_id": "nope", "advisory_id": "A1", "until": 1, "day": 0},
           "k1", status=404, code="not_found")
    expect(service.accept_risk, "team2-token",
           {"deployment_id": "d1", "advisory_id": "A1", "until": 1, "day": 0},
           "k2", status=404, code="not_found")
    expect(service.accept_risk, "team-token",
           {"deployment_id": "d1", "advisory_id": "A9", "until": 1, "day": 0},
           "k3", status=409, code="not_exposed")
    expect(service.accept_risk, "team-token",
           {"deployment_id": "d1", "advisory_id": "A1", "until": 0, "day": 1},
           "k4")
    first = service.accept_risk("team-token",
                                {"deployment_id": "d1", "advisory_id": "A1",
                                 "until": 5, "day": 0}, "k5")
    assert service.accept_risk("team-token",
                               {"deployment_id": "d1", "advisory_id": "A1",
                                "until": 5, "day": 0}, "k5") == first


def test_accepted_exposure_is_left_off_the_plan(make_svc):
    service = make_svc(deployments=[deployment("d1", criticality=5),
                                    deployment("d2", criticality=1)])
    release(service, "wren", "libz", "1.0.0")
    release(service, "wren", "libz", "2.0.0")
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], key="s1")
    scan(service, "d2", [entry("wren", "libz", "1.0.0")], key="s2")
    service.accept_risk("ops-token", {"deployment_id": "d1", "advisory_id": "A1",
                                      "until": 5, "day": 0}, "ac")
    upgrades = service.create_plan("ops-token", {"day": 0, "slots": 1}, "p")[1][
        "plan"]["upgrades"]
    assert [one["deployment_id"] for one in upgrades] == ["d2"]


# ---- imports and carry-forward -------------------------------------------------------

STAGE3_DOCUMENT = {
    "format": "relayforge.exposure", "format_version": 1, "seq": 10,
    "highest_day": 6, "as_of_floor": 0,
    "roles": {"feed": "feed-token", "scanner": "scanner-token", "ops": "ops-token"},
    "teams": [{"team_id": "t1", "token": "team-token"}],
    "tokens_held": ["feed-token", "scanner-token", "ops-token", "team-token"],
    "token_events": [],
    "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                     "windows": [0],
                     "scans": [{"day": 0, "packages": [
                         {"ecosystem": "heron", "package": "libz", "version": "1.0"}]}],
                     "changes": [], "settings": [[0, 3, [0]]]}],
    "releases": [{"ecosystem": "heron", "package": "libz", "version": "1.0",
                  "day": 0, "requires": []}],
    "advisories": [{"advisory_id": "A1", "ecosystem": "heron", "package": "libz",
                    "ranges": [{"introduced": "1.0", "fixed": None}],
                    "severity": 95, "likelihood": 0, "published_day": 0,
                    "exploited_day": None}],
    "exposures": [{"deployment_id": "d1", "advisory_id": "A1", "ecosystem": "heron",
                   "package": "libz", "version": "1.0", "opened_day": 0,
                   "fix_by": 7, "closed_day": None}],
    "plans": [], "yanks": [], "freezes": [],
    "idempotency": [{
        "caller": "feed", "key": "k1", "path": "/releases",
        "body": {"ecosystem": "heron", "package": "libz", "version": "1.0",
                 "day": 0, "requires": []},
        "status": 201,
        "response": {"release": {"ecosystem": "heron", "package": "libz",
                                 "version": "1.0", "day": 0, "requires": []}}}],
}


def test_imports_a_stage_three_document(tmp_path):
    service = Service(str(tmp_path / "data"))
    service.import_state(STAGE3_DOCUMENT)
    assert service.summary("ops-token")["day"] == 6
    expect(service.scan, "scanner-token", "d1",
           {"day": 5, "packages": [entry("heron", "libz", "1.0")]}, uid("late"),
           status=409, code="stale_time")
    assert scan(service, "d1", [entry("heron", "libz", "1.0")], day=6, key="s6")[0] == 200
    expect(lambda: service.list_exposures("ops-token", as_of=6, known=5))
    assert service.list_exposures("ops-token", as_of=6, known=6)["exposures"]
    replay = service.release("feed-token",
                             {"ecosystem": "heron", "package": "libz",
                              "version": "1.0", "day": 0, "requires": []}, "k1")
    assert replay == (201, {"release": {"ecosystem": "heron", "package": "libz",
                                        "version": "1.0", "day": 0,
                                        "requires": []}})


def test_empty_ecosystem_query_is_422(make_svc):
    service = make_svc()
    expect(lambda: service.list_exposures("ops-token", ecosystem=""))
