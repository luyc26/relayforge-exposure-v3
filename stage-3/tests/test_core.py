"""Core Stage 3 regressions: requires, via, as_of reads, plan rules, imports."""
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


def req(package, introduced=None, fixed=None):
    return {"package": package,
            "range": {"introduced": introduced, "fixed": fixed}}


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


# ---- requires ------------------------------------------------------------------------

def test_release_shows_requires(svc):
    status, body = release(svc, "wren", "app", "1.0.0",
                           requires=[req("libz", "1.0.0", "2.0.0")], key="r1")
    assert status == 201
    assert body["release"]["requires"] == [req("libz", "1.0.0", "2.0.0")]
    status, body = release(svc, "wren", "libq", "1.0.0", key="r2")
    assert body["release"]["requires"] == []


def test_requires_validation(svc):
    many = [req(f"p{index}") for index in range(11)]
    expect(svc.release, "feed-token",
           {"package": "app", "version": "1.0.0", "day": 0, "requires": many}, "k1")
    expect(svc.release, "feed-token",
           {"package": "app", "version": "1.0.0", "day": 0,
            "requires": [req("app")]}, "k2")
    expect(svc.release, "feed-token",
           {"package": "app", "version": "1.0.0", "day": 0,
            "requires": [req("libz"), req("libz")]}, "k3")
    expect(svc.release, "feed-token",
           {"package": "app", "version": "1.0.0", "day": 0,
            "requires": [{"package": "libz", "range": {"introduced": "1.0.0"}}]}, "k4")
    expect(svc.release, "feed-token",
           {"package": "app", "version": "1.0.0", "day": 0,
            "requires": [req("libz", "2.0.0", "1.0.0")]}, "k5")
    expect(svc.release, "feed-token",
           {"ecosystem": "wren", "package": "app", "version": "1.0.0", "day": 0,
            "requires": [req("libz", "1.0", None)]}, "k6")
    expect(svc.release, "feed-token",
           {"package": "app", "version": "1.0.0", "day": 0,
            "requires": [{"package": "libz",
                          "range": {"introduced": None, "fixed": None, "x": 1}}]}, "k7")


def test_requirement_package_need_not_be_released(svc):
    assert release(svc, None, "app", "1.0.0", requires=[req("ghost")], key="r")[0] == 201


# ---- via -----------------------------------------------------------------------------

def _open(service, deployment_id, ecosystem, package, version, advisory_id="A1",
          ranges=None):
    advisory(service, advisory_id, ecosystem, package,
             ranges or [{"introduced": None, "fixed": None}])
    scan(service, deployment_id,
         [entry(ecosystem, package, version)])


def test_via_names_top_level_packages(make_svc):
    service = make_svc()
    release(service, "wren", "app", "1.0.0", requires=[req("libz")])
    release(service, "wren", "worker", "1.0.0", requires=[req("libz")])
    release(service, "wren", "libz", "1.0.0")
    advisory(service, "A1", "wren", "libz", [{"introduced": None, "fixed": None}])
    scan(service, "d1", [entry("wren", "app", "1.0.0"),
                         entry("wren", "worker", "1.0.0"),
                         entry("wren", "libz", "1.0.0")])
    row = service.list_exposures("ops-token")["exposures"][0]
    assert row["via"] == ["app", "worker"]


def test_top_level_package_names_itself(make_svc):
    service = make_svc()
    release(service, "wren", "libz", "1.0.0")
    _open(service, "d1", "wren", "libz", "1.0.0")
    assert service.list_exposures("ops-token")["exposures"][0]["via"] == ["libz"]


def test_via_is_empty_when_no_top_level_reaches(make_svc):
    service = make_svc()
    release(service, "wren", "a", "1.0.0", requires=[req("b")])
    release(service, "wren", "b", "1.0.0", requires=[req("a")])
    advisory(service, "A1", "wren", "a", [{"introduced": None, "fixed": None}])
    scan(service, "d1", [entry("wren", "a", "1.0.0"), entry("wren", "b", "1.0.0")])
    assert service.list_exposures("ops-token")["exposures"][0]["via"] == []


def test_via_follows_the_running_version(make_svc):
    service = make_svc()
    release(service, "wren", "app", "1.0.0", requires=[req("libz")])
    release(service, "wren", "app", "2.0.0")
    release(service, "wren", "libz", "1.0.0")
    advisory(service, "A1", "wren", "libz", [{"introduced": None, "fixed": None}])
    scan(service, "d1", [entry("wren", "app", "1.0.0"), entry("wren", "libz", "1.0.0")],
         key="s1")
    assert service.list_exposures("ops-token")["exposures"][0]["via"] == ["app"]
    scan(service, "d1", [entry("wren", "app", "2.0.0"), entry("wren", "libz", "1.0.0")],
         day=1, key="s2")
    assert service.list_exposures("ops-token")["exposures"][0]["via"] == ["libz"]
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=2, key="s3")
    assert service.list_exposures("ops-token")["exposures"][0]["via"] == ["libz"]


# ---- as_of ---------------------------------------------------------------------------

def _history(service):
    for version in ("1.0.0", "1.5.0", "2.0.0"):
        release(service, "wren", "libz", version)
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=0, key="h0")
    scan(service, "d1", [entry("wren", "libz", "1.5.0")], day=2, key="h2")
    scan(service, "d1", [entry("wren", "libz", "2.0.0")], day=4, key="h4")
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], day=6, key="h6")


def test_as_of_rebuilds_open_exposures(svc):
    _history(svc)

    def rows(day):
        return svc.list_exposures("ops-token", as_of=day)["exposures"]

    assert [(row["version"], row["opened_day"]) for row in rows(0)] == [("1.0.0", 0)]
    assert [(row["version"], row["opened_day"]) for row in rows(2)] == [("1.5.0", 0)]
    assert rows(3)[0]["version"] == "1.5.0"
    assert rows(4) == []
    assert rows(5) == []
    assert [(row["version"], row["opened_day"]) for row in rows(6)] == [("1.0.0", 6)]
    # Compare exposures ignoring the new "acknowledged" field
    exposures_a = rows(6)
    exposures_b = svc.list_exposures("ops-token")["exposures"]
    for a, b in zip(exposures_a, exposures_b):
        assert {k: v for k, v in a.items() if k != "acknowledged"} == \
               {k: v for k, v in b.items() if k != "acknowledged"}


def test_as_of_validation(svc):
    _history(svc)
    for bad in (-1, 7, "abc", True, 1.5, ""):
        expect(lambda: svc.list_exposures("ops-token", as_of=bad))
        expect(lambda: svc.summary("ops-token", as_of=bad))
        expect(lambda: svc.get_deployment("ops-token", "d1", as_of=bad))
    assert svc.list_exposures("ops-token", as_of="2")["exposures"]
    assert svc.summary("ops-token", as_of=2)["day"] == 2


def test_as_of_summary_uses_that_day(svc):
    release(svc, "wren", "libz", "1.0.0")
    advisory(svc, "A1", "wren", "libz", [{"introduced": None, "fixed": None}],
             severity=100)
    scan(svc, "d1", [entry("wren", "libz", "1.0.0")], day=0, key="s0")
    svc.change_deployment("ops-token", "d1", {"day": 2, "criticality": 5}, uid("c"))
    svc.flag_exploited("feed-token", "A1", {"day": 3}, uid("e"))
    release(svc, "wren", "other", "1.0.0", day=8)

    assert svc.summary("ops-token", as_of=0) == {
        "day": 0, "open_exposures": 1, "overdue": 0, "exploited_open": 0, "risk": 300}
    assert svc.summary("ops-token", as_of=2)["risk"] == 500
    assert svc.summary("ops-token", as_of=3)["risk"] == 5000
    assert svc.summary("ops-token", as_of=7)["overdue"] == 0
    assert svc.summary("ops-token", as_of=8)["overdue"] == 1
    assert svc.summary("ops-token", as_of=8)["risk"] == 25000


def test_as_of_deployment_shows_that_day(svc):
    release(svc, "wren", "libz", "1.0.0")
    release(svc, "wren", "libz", "2.0.0")
    scan(svc, "d1", [entry("wren", "libz", "1.0.0")], day=0, key="s0")
    svc.change_deployment("ops-token", "d1",
                          {"day": 2, "criticality": 5, "windows": [1]}, uid("c"))
    scan(svc, "d1", [entry("wren", "libz", "2.0.0")], day=4, key="s4")

    one = svc.get_deployment("ops-token", "d1", as_of=1)["deployment"]
    assert one["criticality"] == 3 and one["windows"] == ALL_WINDOWS
    assert one["packages"] == [entry("wren", "libz", "1.0.0")]
    assert one["last_scan_day"] == 0
    three = svc.get_deployment("ops-token", "d1", as_of=3)["deployment"]
    assert three["criticality"] == 5 and three["windows"] == [1]
    assert three["last_scan_day"] == 0
    four = svc.get_deployment("ops-token", "d1", as_of=4)["deployment"]
    assert four["packages"] == [entry("wren", "libz", "2.0.0")]
    assert four["last_scan_day"] == 4


def test_as_of_deployment_before_any_scan(make_svc):
    service = make_svc()
    view = service.get_deployment("ops-token", "d1", as_of=0)["deployment"]
    assert view["packages"] == [] and view["last_scan_day"] is None
    assert view["criticality"] == 3


def test_as_of_filters_still_apply(make_svc):
    service = make_svc(deployments=[deployment("d1"), deployment("d2")])
    release(service, "wren", "libz", "1.0.0")
    release(service, "heron", "libz", "1.0")
    advisory(service, "A1", "wren", "libz", [{"introduced": None, "fixed": None}])
    advisory(service, "A2", "heron", "libz", [{"introduced": None, "fixed": None}])
    scan(service, "d1", [entry("wren", "libz", "1.0.0")], key="s1")
    scan(service, "d2", [entry("heron", "libz", "1.0")], key="s2")
    rows = service.list_exposures("ops-token", as_of=0, ecosystem="wren")["exposures"]
    assert [row["advisory_id"] for row in rows] == ["A1"]
    rows = service.list_exposures("ops-token", as_of=0, deployment_id="d2")["exposures"]
    assert [row["advisory_id"] for row in rows] == ["A2"]


# ---- plans with requirements ---------------------------------------------------------

def _requirement_world(service):
    releases = [
        ("libz", "1.0.0", []), ("libz", "1.1.0", []), ("libz", "2.0.0", []),
        ("api", "1.0.0", [req("libz", None, "1.1.0")]),
        ("api", "2.0.0", [req("libz", "1.1.0", None)]),
        ("worker", "1.0.0", [req("libz", None, "1.1.0")]),
        ("worker", "2.0.0", [req("libz", "1.1.0", "2.0.0")]),
    ]
    for package, version, requires in releases:
        release(service, "plain", package, version, requires=requires)
    advisory(service, "A1", "plain", "libz",
             [{"introduced": "0.0.0", "fixed": "1.1.0"}])
    scan(service, "d1", [entry("plain", "libz", "1.0.0"),
                         entry("plain", "api", "1.0.0"),
                         entry("plain", "worker", "1.0.0")], key="s")


def test_plan_keeps_requirements_working(make_svc):
    service = make_svc()
    _requirement_world(service)
    upgrades = service.create_plan("ops-token", {"day": 0, "slots": 3}, "p")[1][
        "plan"]["upgrades"]
    assert {(one["package"], one["version"]) for one in upgrades} == {
        ("libz", "1.1.0"), ("api", "2.0.0"), ("worker", "2.0.0")}


def test_plan_with_too_few_slots_leaves_the_exposure(make_svc):
    service = make_svc()
    _requirement_world(service)
    upgrades = service.create_plan("ops-token", {"day": 0, "slots": 2}, "p")[1][
        "plan"]["upgrades"]
    assert upgrades == []


def test_plan_never_breaks_a_requirement(make_svc):
    service = make_svc()
    release(service, "plain", "libz", "1.0.0")
    release(service, "plain", "libz", "1.2.0")
    release(service, "plain", "app", "1.0.0", requires=[req("libz", None, "1.1.0")])
    advisory(service, "A1", "plain", "libz",
             [{"introduced": "0.0.0", "fixed": "1.1.0"}])
    scan(service, "d1", [entry("plain", "libz", "1.0.0"),
                         entry("plain", "app", "1.0.0")], key="s")
    assert service.create_plan("ops-token", {"day": 0, "slots": 5}, "p")[1][
        "plan"]["upgrades"] == []


# ---- carry forward -------------------------------------------------------------------

def test_empty_ecosystem_query_is_422(make_svc):
    service = make_svc()
    expect(lambda: service.list_exposures("ops-token", ecosystem=""))


# ---- stage 1 and stage 2 documents ----------------------------------------------------

STAGE1_DOCUMENT = {
    "format": "relayforge.exposure", "format_version": 1, "seq": 9, "highest_day": 4,
    "roles": {"feed": "feed-token", "scanner": "scanner-token", "ops": "ops-token"},
    "teams": [{"team_id": "t1", "token": "team-token"}],
    "tokens_held": ["feed-token", "scanner-token", "ops-token", "team-token"],
    "token_events": [],
    "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 3,
                     "windows": [0, 3],
                     "scans": [{"day": 0, "packages": [{"package": "libz",
                                                       "version": "1.0.0"}]}],
                     "changes": []}],
    "releases": [{"package": "libz", "version": "1.0.0", "day": 0},
                 {"package": "libz", "version": "2.0.0", "day": 0}],
    "advisories": [
        {"advisory_id": "A1", "package": "libz",
         "ranges": [{"introduced": "1.0.0", "fixed": None}],
         "severity": 95, "likelihood": 10, "published_day": 0, "exploited_day": 1},
        {"advisory_id": "A2", "package": "libz",
         "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
         "severity": 50, "likelihood": 5, "published_day": 0, "exploited_day": None}],
    "exposures": [
        {"deployment_id": "d1", "advisory_id": "A1", "package": "libz",
         "version": "1.0.0", "opened_day": 0, "fix_by": 7, "closed_day": None},
        {"deployment_id": "d1", "advisory_id": "A2", "package": "libz",
         "version": "1.0.0", "opened_day": 0, "fix_by": 90, "closed_day": 2}],
    "plans": [{"day": 4, "slots": 2,
               "upgrades": [{"deployment_id": "d1", "package": "libz",
                             "version": "2.0.0"}]}],
    "idempotency": [{
        "caller": "feed", "key": "k1", "path": "/releases",
        "body": {"package": "libz", "version": "1.0.0", "day": 0}, "status": 201,
        "response": {"release": {"package": "libz", "version": "1.0.0", "day": 0}}}],
}

STAGE2_DOCUMENT = {
    "format": "relayforge.exposure", "format_version": 1, "seq": 12, "highest_day": 5,
    "roles": {"feed": "feed-token", "scanner": "scanner-token", "ops": "ops-token"},
    "teams": [{"team_id": "t1", "token": "team-token"}],
    "tokens_held": ["feed-token", "scanner-token", "ops-token", "team-token"],
    "token_events": [],
    "deployments": [{"deployment_id": "d1", "team_id": "t1", "criticality": 4,
                     "windows": [0, 3],
                     "scans": [{"day": 0, "packages": [
                         {"ecosystem": "heron", "package": "libz", "version": "1.0"}]}],
                     "changes": [{"day": 2, "criticality": 4}]}],
    "releases": [{"ecosystem": "heron", "package": "libz", "version": "1.0", "day": 0},
                 {"ecosystem": "heron", "package": "libz", "version": "2.0", "day": 0}],
    "advisories": [{"advisory_id": "A1", "ecosystem": "heron", "package": "libz",
                    "ranges": [{"introduced": "1.0", "fixed": "2.0"}],
                    "severity": 95, "likelihood": 0, "published_day": 0,
                    "exploited_day": None}],
    "exposures": [{"deployment_id": "d1", "advisory_id": "A1", "ecosystem": "heron",
                   "package": "libz", "version": "1.0", "opened_day": 0,
                   "fix_by": 7, "closed_day": None}],
    "plans": [],
    "yanks": [["heron/libz", "1.0"]],
    "freezes": [["d1", 5, 6]],
    "idempotency": [{
        "caller": "feed", "key": "k1", "path": "/releases",
        "body": {"ecosystem": "heron", "package": "libz", "version": "1.0", "day": 0},
        "status": 201,
        "response": {"release": {"ecosystem": "heron", "package": "libz",
                                 "version": "1.0", "day": 0}}}],
}


def test_imports_a_stage_one_document(tmp_path):
    service = Service(str(tmp_path / "data"))
    service.import_state(STAGE1_DOCUMENT)
    assert service.get_deployment("ops-token", "d1")["deployment"]["packages"] == [
        entry("plain", "libz", "1.0.0")]
    assert service.summary("ops-token")["day"] == 4
    expect(lambda: service.list_exposures("ops-token", as_of=3))
    assert service.list_exposures("ops-token", as_of=4)["exposures"]
    replay = service.release("feed-token",
                             {"package": "libz", "version": "1.0.0", "day": 0}, "k1")
    assert replay == (201, {"release": {"package": "libz", "version": "1.0.0",
                                        "day": 0}})
    assert service.export_state()["as_of_floor"] == 4


def test_imports_a_stage_two_document(tmp_path):
    service = Service(str(tmp_path / "data"))
    service.import_state(STAGE2_DOCUMENT)
    view = service.get_deployment("ops-token", "d1")["deployment"]
    assert view["packages"] == [entry("heron", "libz", "1.0")]
    assert view["criticality"] == 4
    row = service.list_exposures("ops-token")["exposures"][0]
    assert row["via"] == ["libz"] and row["ecosystem"] == "heron"
    expect(lambda: service.get_deployment("ops-token", "d1", as_of=4))
    assert service.get_deployment("ops-token", "d1", as_of=5)["deployment"][
        "packages"] == [entry("heron", "libz", "1.0")]
    replay = service.release("feed-token",
                             {"ecosystem": "heron", "package": "libz",
                              "version": "1.0", "day": 0}, "k1")
    assert replay == (201, {"release": {"ecosystem": "heron", "package": "libz",
                                        "version": "1.0", "day": 0}})
    assert service.create_plan("ops-token", {"day": 5, "slots": 5}, uid("p"))[1][
        "plan"]["upgrades"] == []
    with pytest.raises(ApiError) as yank:
        service.yank("feed-token", {"ecosystem": "heron", "package": "libz",
                                    "version": "1.0", "day": 5}, uid("y"))
    assert yank.value.code == "already_yanked"


def _populated(tmp_path):
    service = Service(str(tmp_path / "a"))
    service.reset(reset_body())
    release(service, "wren", "app", "1.0.0", requires=[req("libz", "1.0.0", None)])
    release(service, "wren", "libz", "1.0.0", key="rel-libz-100")
    release(service, "wren", "libz", "1.5.0")
    release(service, "wren", "libz", "2.0.0")
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    advisory(service, "A2", "wren", "app",
             [{"introduced": "1.0.0", "fixed": None}], severity=50)
    scan(service, "d1", [entry("wren", "app", "1.0.0"),
                         entry("wren", "libz", "1.0.0")], day=0, key="s0")
    service.change_deployment("ops-token", "d1", {"day": 1, "criticality": 5}, "c1")
    scan(service, "d1", [entry("wren", "libz", "2.0.0")], day=2, key="s2")
    scan(service, "d1", [entry("wren", "app", "1.0.0"),
                         entry("wren", "libz", "1.0.0")], day=3, key="s3")
    service.flag_exploited("feed-token", "A2", {"day": 4}, "e1")
    service.yank("feed-token", {"ecosystem": "wren", "package": "libz",
                                "version": "1.5.0", "day": 4}, "y1")
    service.freeze("ops-token", {"deployment_id": "d1", "from": 5, "until": 6,
                                 "day": 4}, "f1")
    service.create_plan("ops-token", {"day": 4, "slots": 3}, "p1")
    service.rotate_token("ops-token", {"team_id": "t1", "token": "team-new",
                                       "day": 4}, "t1")
    return service


def test_export_import_roundtrip(tmp_path):
    original = _populated(tmp_path)
    document = original.export_state()
    restored = Service(str(tmp_path / "b"))
    restored.import_state(document)

    again = restored.export_state()
    new_keys = {"snoozes", "acknowledgements", "exposures"}
    again_filtered = {k: v for k, v in again.items() if k not in new_keys and k != "seq"}
    document_filtered = {k: v for k, v in document.items() if k not in new_keys and k != "seq"}
    assert again_filtered == document_filtered
    # Compare exposures individually, acknowledging new "acknowledged" field
    for (a_ex, d_ex) in zip(again["exposures"], document["exposures"]):
        assert {k: v for k, v in a_ex.items() if k != "acknowledged"} == \
               {k: v for k, v in d_ex.items() if k != "acknowledged"}
    assert restored.list_exposures("ops-token") == original.list_exposures("ops-token")
    for day in (0, 2, 3, 4):
        assert restored.list_exposures("ops-token", as_of=day) == \
            original.list_exposures("ops-token", as_of=day)
        assert restored.summary("ops-token", as_of=day) == \
            original.summary("ops-token", as_of=day)
    assert restored.get_deployment("ops-token", "d1", as_of=3) == \
        original.get_deployment("ops-token", "d1", as_of=3)
    assert restored.release("feed-token",
                            {"ecosystem": "wren", "package": "libz",
                             "version": "1.0.0", "day": 0},
                            "rel-libz-100") == original.release(
        "feed-token", {"ecosystem": "wren", "package": "libz",
                       "version": "1.0.0", "day": 0}, "rel-libz-100")
    assert restored.create_plan("ops-token", {"day": 4, "slots": 3}, "p1") == \
        original.create_plan("ops-token", {"day": 4, "slots": 3}, "p1")


def test_import_of_a_foreign_document_changes_nothing(tmp_path):
    service = _populated(tmp_path)
    before = service.export_state()
    for document in (None, [], {}, {"format": "something-else"},
                     {**before, "format_version": 99},
                     {**before, "yanks": None}):
        expect(service.import_state, document)
        assert service.export_state() == before


# ---- snoozes and acknowledgements ----------------------------------------------------

def _two_exposed(service):
    release(service, "plain", "libz", "1.0.0")
    release(service, "plain", "libz", "2.0.0")
    release(service, "plain", "libq", "1.0.0")
    release(service, "plain", "libq", "2.0.0")
    advisory(service, "A1", "plain", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    advisory(service, "A2", "plain", "libq",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}], severity=50)
    scan(service, "d1", [entry("plain", "libz", "1.0.0"),
                         entry("plain", "libq", "1.0.0")], key="s")


def test_snooze_blocks_one_advisory_on_its_days(make_svc):
    service = make_svc()
    _two_exposed(service)
    status, body = service.create_snooze(
        "team-token", {"deployment_id": "d1", "advisory_id": "A1",
                       "until": 3, "day": 0}, "sn1")
    assert status == 201
    assert body == {"snooze": {"deployment_id": "d1", "advisory_id": "A1",
                               "until": 3, "day": 0}}
    day_one = service.create_plan("ops-token", {"day": 1, "slots": 5}, "p1")
    assert day_one[0] == 201
    assert {(one["package"], one["version"]) for one in day_one[1]["plan"]["upgrades"]} == {
        ("libq", "2.0.0")}
    day_four = service.create_plan("ops-token", {"day": 4, "slots": 5}, "p4")
    assert {one["package"] for one in day_four[1]["plan"]["upgrades"]} == {"libz", "libq"}


def test_snooze_validation_and_scope(make_svc):
    service = make_svc(teams=[{"team_id": "t1", "token": "team-token"},
                              {"team_id": "t2", "token": "team2-token"}],
                       deployments=[deployment("d1", team="t1")])
    release(service, "plain", "libz", "1.0.0")
    advisory(service, "A1", "plain", "libz", [{"introduced": None, "fixed": None}])
    expect(service.create_snooze, "team-token",
           {"deployment_id": "nope", "advisory_id": "A1", "until": 1, "day": 0}, "k1",
           status=404, code="not_found")
    expect(service.create_snooze, "team2-token",
           {"deployment_id": "d1", "advisory_id": "A1", "until": 1, "day": 0}, "k2",
           status=404, code="not_found")
    expect(service.create_snooze, "team-token",
           {"deployment_id": "d1", "advisory_id": "A1", "until": 1, "day": 0}, "k3",
           status=409, code="not_exposed")
    scan(service, "d1", [entry("plain", "libz", "1.0.0")], key="s")
    expect(service.create_snooze, "team-token",
           {"deployment_id": "d1", "advisory_id": "A1", "until": 0, "day": 1}, "k4")
    first = service.create_snooze("team-token",
                                  {"deployment_id": "d1", "advisory_id": "A1",
                                   "until": 2, "day": 1}, "k5")
    assert service.create_snooze("team-token",
                                 {"deployment_id": "d1", "advisory_id": "A1",
                                  "until": 2, "day": 1}, "k5") == first


def test_acknowledgement_records_and_double_weights(make_svc):
    service = make_svc()
    release(service, "plain", "libz", "1.0.0")
    advisory(service, "A1", "plain", "libz", [{"introduced": None, "fixed": None}],
             severity=100)
    scan(service, "d1", [entry("plain", "libz", "1.0.0")], key="s")
    status, body = service.create_acknowledgement(
        "team-token", {"deployment_id": "d1", "advisory_id": "A1",
                       "reason": "accepted risk", "day": 0}, "ack1")
    assert status == 201
    assert body["acknowledgement"]["accepted"] is False
    row = service.list_exposures("ops-token")["exposures"][0]
    assert row["acknowledged"] is True
    assert service.summary("ops-token")["risk"] == 300
    service.flag_exploited("feed-token", "A1", {"day": 1}, "e")
    assert service.summary("ops-token")["risk"] == 6000
    assert service.summary("ops-token", as_of=1)["risk"] == 6000
    expect(service.create_acknowledgement, "team-token",
           {"deployment_id": "d1", "advisory_id": "A1", "reason": "again", "day": 1},
           "ack2", status=409, code="already_acknowledged")
    expect(service.create_acknowledgement, "team-token",
           {"deployment_id": "d1", "advisory_id": "A1", "reason": "", "day": 1},
           "ack3")


def test_exception_dispatches_for_ops(make_svc):
    service = make_svc()
    _two_exposed(service)
    status, body = service.create_exception(
        "ops-token", {"team_id": "t1", "kind": "snooze", "deployment_id": "d1",
                      "advisory_id": "A1", "until": 3, "reason": "waiting",
                      "day": 0}, "x1")
    assert status == 201 and body["snooze"]["until"] == 3
    assert service.create_plan("ops-token", {"day": 1, "slots": 5}, "p1")[1][
        "plan"]["upgrades"] == [{"deployment_id": "d1", "ecosystem": "plain",
                                 "package": "libq", "version": "2.0.0"}]
    status, body = service.create_exception(
        "ops-token", {"team_id": "t1", "kind": "acknowledge", "deployment_id": "d1",
                      "advisory_id": "A2", "reason": "known", "day": 1}, "x2")
    assert status == 201 and body["acknowledgement"]["accepted"] is False
    expect(service.create_exception, "ops-token",
           {"team_id": "t2", "kind": "snooze", "deployment_id": "d1",
            "advisory_id": "A1", "until": 3, "reason": "x", "day": 1}, "x3",
           status=404, code="not_found")
    expect(service.create_exception, "ops-token",
           {"team_id": "t1", "kind": "acknowledge", "deployment_id": "d1",
            "advisory_id": "A1", "until": 3, "reason": "x", "day": 1}, "x4")
    expect(service.create_exception, "team-token",
           {"team_id": "t1", "kind": "snooze", "deployment_id": "d1",
            "advisory_id": "A1", "until": 3, "reason": "x", "day": 1}, "x5",
           status=403, code="forbidden")


def test_snoozes_and_acknowledgements_round_trip(tmp_path):
    service = _populated(tmp_path)
    service.create_snooze("ops-token", {"deployment_id": "d1", "advisory_id": "A1",
                                        "until": 9, "day": 4}, "sn")
    service.create_acknowledgement("ops-token",
                                   {"deployment_id": "d1", "advisory_id": "A2",
                                    "reason": "why", "day": 4}, "ack")
    document = service.export_state()
    restored = Service(str(tmp_path / "b"))
    restored.import_state(document)
    again = restored.export_state()
    assert {key: value for key, value in again.items() if key != "seq"} == {
        key: value for key, value in document.items() if key != "seq"}
    assert restored.create_plan("ops-token", {"day": 6, "slots": 3}, "p6")[1][
        "plan"]["upgrades"] == []
    rows = restored.list_exposures("ops-token", as_of=4)["exposures"]
    acknowledged = {row["advisory_id"]: row["acknowledged"] for row in rows}
    assert acknowledged["A2"] is True
