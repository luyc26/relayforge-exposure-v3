"""Core Stage 2 regressions: ecosystems, yanks, freezes, slots, state transfer."""
from __future__ import annotations

import pytest

from app import ApiError, Service

from conftest import reset_body

ALL_WINDOWS = [0, 1, 2, 3, 4, 5, 6]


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


def release(service, ecosystem, package, version, day=0, key=None):
    body = {"package": package, "version": version, "day": day}
    if ecosystem is not None:
        body["ecosystem"] = ecosystem
    return service.release("feed-token", body,
                           key or f"rel:{ecosystem}:{package}:{version}:{day}")


def advisory(service, advisory_id, ecosystem, package, ranges,
             severity=95, day=0):
    body = {"advisory_id": advisory_id, "package": package, "ranges": ranges,
            "severity": severity, "likelihood": 0, "day": day}
    if ecosystem is not None:
        body["ecosystem"] = ecosystem
    return service.create_advisory("feed-token", body, f"adv:{advisory_id}")


def scan(service, deployment_id, packages, day=0, key=None):
    return service.scan("scanner-token", deployment_id,
                       {"day": day, "packages": packages},
                       key or f"scan:{deployment_id}:{day}:{len(packages)}")


# ---- ecosystems ---------------------------------------------------------------------

def test_missing_ecosystem_means_plain(svc):
    status, body = release(svc, None, "libz", "1.0.0")
    assert status == 201 and body["release"]["ecosystem"] == "plain"
    status, body = advisory(svc, "A1", None, "libz",
                            [{"introduced": None, "fixed": None}])
    assert status == 201 and body["advisory"]["ecosystem"] == "plain"
    status, body = scan(svc, "d1", [{"package": "libz", "version": "1.0.0"}])
    assert status == 200
    assert body["deployment"]["packages"] == [
        {"ecosystem": "plain", "package": "libz", "version": "1.0.0"}]
    row = svc.list_exposures("ops-token")["exposures"][0]
    assert row["ecosystem"] == "plain"


def test_package_is_ecosystem_and_name(make_svc):
    service = make_svc()
    release(service, "wren", "libz", "1.0.0")
    release(service, "crane", "libz", "1.0")
    expect(service.release, "feed-token",
           {"ecosystem": "wren", "package": "libz", "version": "1.0.0", "day": 0},
           "dup", status=409, code="already_released")
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": None}])
    scan(service, "d1", [entry("crane", "libz", "1.0"),
                         entry("wren", "libz", "1.0.0")])
    rows = service.list_exposures("ops-token")["exposures"]
    assert [(row["ecosystem"], row["package"], row["advisory_id"]) for row in rows] == [
        ("wren", "libz", "A1")]
    packages = service.get_deployment("ops-token", "d1")["deployment"]["packages"]
    assert packages == [entry("crane", "libz", "1.0"),
                        entry("wren", "libz", "1.0.0")]


def test_deployment_packages_ordered_by_ecosystem_then_name(make_svc):
    service = make_svc()
    for ecosystem, package in (("plain", "zzz"), ("wren", "aaa"), ("plain", "aaa")):
        release(service, ecosystem, package, "1.0.0")
    scan(service, "d1", [entry("plain", "zzz", "1.0.0"),
                         entry("wren", "aaa", "1.0.0"),
                         entry("plain", "aaa", "1.0.0")])
    packages = service.get_deployment("ops-token", "d1")["deployment"]["packages"]
    assert [(one["ecosystem"], one["package"]) for one in packages] == [
        ("plain", "aaa"), ("plain", "zzz"), ("wren", "aaa")]


def test_unknown_ecosystem_is_422(svc):
    expect(svc.release, "feed-token",
           {"ecosystem": "debian", "package": "libz", "version": "1.0.0", "day": 0},
           "k1")
    expect(svc.create_advisory, "feed-token",
           {"ecosystem": "debian", "advisory_id": "A1", "package": "libz",
            "ranges": [{"introduced": None, "fixed": None}], "severity": 1,
            "likelihood": 1, "day": 0}, "k2")
    expect(svc.scan, "scanner-token", "d1",
           {"day": 0, "packages": [{"ecosystem": "debian", "package": "libz",
                                    "version": "1.0.0"}]}, "k3")
    expect(svc.yank, "feed-token",
           {"ecosystem": "debian", "package": "libz", "version": "1.0.0", "day": 0},
           "k4")


def test_versions_validated_in_their_ecosystem(svc):
    expect(svc.release, "feed-token",
           {"ecosystem": "wren", "package": "libz", "version": "1.0", "day": 0}, "k1")
    expect(svc.release, "feed-token",
           {"package": "libz", "version": "1.0", "day": 0}, "k2")
    expect(svc.release, "feed-token",
           {"ecosystem": "heron", "package": "libz", "version": "1.0.0.0.0.0",
            "day": 0}, "k3")
    expect(svc.release, "feed-token",
           {"ecosystem": "crane", "package": "libz", "version": "x1.0", "day": 0}, "k4")
    expect(svc.release, "feed-token",
           {"ecosystem": "wren", "package": "libz", "version": "1.0.0-01", "day": 0},
           "k5")


def test_released_version_is_identity_not_text(make_svc):
    service = make_svc()
    release(service, "heron", "libz", "2.0")
    expect(service.release, "feed-token",
           {"ecosystem": "heron", "package": "libz", "version": "2.0.0", "day": 0},
           "dup", status=409, code="already_released")
    assert scan(service, "d1", [entry("heron", "libz", "2.0.0")])[0] == 200
    advisory(service, "A1", "heron", "libz",
             [{"introduced": "2.0", "fixed": "3.0"}])
    release(service, "heron", "libz", "3.0")
    upgrades = service.create_plan("ops-token", {"day": 0, "slots": 5}, "p")[1][
        "plan"]["upgrades"]
    assert upgrades == [{"deployment_id": "d1", "ecosystem": "heron",
                         "package": "libz", "version": "3.0"}]


# ---- yanks ---------------------------------------------------------------------------

def test_yank_lifecycle(svc):
    release(svc, "heron", "libz", "2.0")
    status, body = svc.yank("feed-token",
                            {"ecosystem": "heron", "package": "libz",
                             "version": "2.0.0", "day": 0}, "y1")
    assert status == 200
    assert body == {"yank": {"ecosystem": "heron", "package": "libz",
                             "version": "2.0", "day": 0}}
    expect(svc.yank, "feed-token",
           {"ecosystem": "heron", "package": "libz", "version": "2.0", "day": 0},
           "y2", status=409, code="already_yanked")
    expect(svc.yank, "feed-token",
           {"ecosystem": "heron", "package": "libz", "version": "9.0", "day": 0},
           "y3", status=409, code="unknown_release")
    expect(svc.yank, "feed-token",
           {"ecosystem": "heron", "package": "nope", "version": "2.0", "day": 0},
           "y4", status=409, code="unknown_release")
    assert svc.yank("feed-token",
                    {"ecosystem": "heron", "package": "libz", "version": "2.0.0",
                     "day": 0}, "y1") == (200, body)


def test_yanked_release_is_never_planned(make_svc):
    service = make_svc()
    release(service, "plain", "libz", "1.0.0")
    release(service, "plain", "libz", "2.0.0")
    advisory(service, "A1", "plain", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("plain", "libz", "1.0.0")])
    svc_yank = service.yank("feed-token", {"package": "libz", "version": "2.0.0",
                                          "day": 0}, "y")
    assert svc_yank[0] == 200
    assert service.create_plan("ops-token", {"day": 0, "slots": 1}, "p")[1][
        "plan"]["upgrades"] == []
    assert scan(service, "d1", [entry("plain", "libz", "2.0.0")], day=1,
                key="scan-after-yank")[0] == 200


# ---- freezes -------------------------------------------------------------------------

def _exposed_with_closer(service):
    release(service, "plain", "libz", "1.0.0")
    release(service, "plain", "libz", "2.0.0")
    advisory(service, "A1", "plain", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("plain", "libz", "1.0.0")])


def test_freeze_blocks_the_plan_on_its_days(make_svc):
    service = make_svc()
    _exposed_with_closer(service)
    status, body = service.freeze(
        "team-token", {"deployment_id": "d1", "from": 2, "until": 4, "day": 0}, "f1")
    assert status == 201
    assert body == {"freeze": {"deployment_id": "d1", "from": 2, "until": 4, "day": 0}}
    assert service.create_plan("ops-token", {"day": 2, "slots": 5}, "p2")[1][
        "plan"]["upgrades"] == []
    assert service.create_plan("ops-token", {"day": 4, "slots": 5}, "p4")[1][
        "plan"]["upgrades"] == []
    assert service.create_plan("ops-token", {"day": 5, "slots": 5}, "p5")[1][
        "plan"]["upgrades"] != []


def test_freeze_validation_and_permissions(make_svc):
    service = make_svc(teams=[{"team_id": "t1", "token": "team-token"},
                              {"team_id": "t2", "token": "team2-token"}],
                       deployments=[deployment("d1", team="t1")])
    expect(service.freeze, "team2-token",
           {"deployment_id": "d1", "from": 1, "until": 2, "day": 0}, "f1",
           status=404, code="not_found")
    expect(service.freeze, "ops-token",
           {"deployment_id": "nope", "from": 1, "until": 2, "day": 0}, "f2",
           status=404, code="not_found")
    expect(service.freeze, "ops-token",
           {"deployment_id": "d1", "from": 0, "until": 2, "day": 1}, "f3")
    expect(service.freeze, "ops-token",
           {"deployment_id": "d1", "from": 2, "until": 1, "day": 0}, "f4")
    assert service.freeze("ops-token",
                          {"deployment_id": "d1", "from": 1, "until": 2,
                           "day": 0}, "f5")[0] == 201


# ---- plan slots ----------------------------------------------------------------------

def slot_cost(upgrades):
    groups = {(one["ecosystem"], one["package"], one["version"])
              for one in upgrades if one["ecosystem"] != "plain"}
    plain = sum(1 for one in upgrades if one["ecosystem"] == "plain")
    return len(groups) + plain


def test_upgrades_to_one_version_share_a_slot(make_svc):
    service = make_svc(deployments=[deployment("d1", criticality=5),
                                    deployment("d2", criticality=4),
                                    deployment("d3", criticality=3)])
    release(service, "wren", "libz", "1.0.0")
    release(service, "wren", "libz", "2.0.0")
    release(service, "plain", "plainpkg", "1.0.0")
    release(service, "plain", "plainpkg", "2.0.0")
    advisory(service, "A1", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    advisory(service, "A2", "plain", "plainpkg",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}], severity=50)
    scan(service, "d1", [entry("wren", "libz", "1.0.0"),
                         entry("plain", "plainpkg", "1.0.0")], key="s1")
    for name in ("d2", "d3"):
        scan(service, name, [entry("wren", "libz", "1.0.0")], key="s" + name)
    upgrades = service.create_plan("ops-token", {"day": 0, "slots": 2}, "p")[1][
        "plan"]["upgrades"]
    assert len(upgrades) == 4
    assert slot_cost(upgrades) == 2


def test_plain_upgrades_each_take_a_slot(make_svc):
    service = make_svc(deployments=[deployment("d1"), deployment("d2")])
    release(service, "plain", "libz", "1.0.0")
    release(service, "plain", "libz", "2.0.0")
    advisory(service, "A1", "plain", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("plain", "libz", "1.0.0")], key="s1")
    scan(service, "d2", [entry("plain", "libz", "1.0.0")], key="s2")
    one = service.create_plan("ops-token", {"day": 0, "slots": 1}, "p1")[1][
        "plan"]["upgrades"]
    assert len(one) == 1
    two = service.create_plan("ops-token", {"day": 1, "slots": 2}, "p2")[1][
        "plan"]["upgrades"]
    assert len(two) == 2 and slot_cost(two) == 2


# ---- exposures filter ----------------------------------------------------------------

def test_exposures_ecosystem_filter(make_svc):
    service = make_svc()
    release(service, "wren", "libz", "1.0.0")
    release(service, "plain", "libz", "1.0.0")
    advisory(service, "A1", "wren", "libz", [{"introduced": None, "fixed": None}])
    advisory(service, "A2", "plain", "libz", [{"introduced": None, "fixed": None}])
    scan(service, "d1", [entry("wren", "libz", "1.0.0"),
                         entry("plain", "libz", "1.0.0")])
    wren = service.list_exposures("ops-token", ecosystem="wren")["exposures"]
    assert [row["advisory_id"] for row in wren] == ["A1"]
    plain = service.list_exposures("ops-token", ecosystem="plain")["exposures"]
    assert [row["advisory_id"] for row in plain] == ["A2"]
    expect(lambda: service.list_exposures("ops-token", ecosystem="debian"))
    expect(lambda: service.list_exposures("ops-token", ecosystem=""))


# ---- stage 1 document import ---------------------------------------------------------

STAGE1_DOCUMENT = {
    "format": "relayforge.exposure",
    "format_version": 1,
    "seq": 9,
    "highest_day": 4,
    "roles": {"feed": "feed-token", "scanner": "scanner-token", "ops": "ops-token"},
    "teams": [{"team_id": "t1", "token": "team-token"}],
    "tokens_held": ["feed-token", "scanner-token", "ops-token", "team-token"],
    "token_events": [],
    "deployments": [{
        "deployment_id": "d1", "team_id": "t1", "criticality": 3,
        "windows": [0, 3],
        "scans": [{"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}],
        "changes": [],
    }],
    "releases": [{"package": "libz", "version": "1.0.0", "day": 0},
                 {"package": "libz", "version": "2.0.0", "day": 0}],
    "advisories": [
        {"advisory_id": "A1", "package": "libz",
         "ranges": [{"introduced": "1.0.0", "fixed": None}],
         "severity": 95, "likelihood": 10, "published_day": 0, "exploited_day": 1},
        {"advisory_id": "A2", "package": "libz",
         "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
         "severity": 50, "likelihood": 5, "published_day": 0, "exploited_day": None},
    ],
    "exposures": [
        {"deployment_id": "d1", "advisory_id": "A1", "package": "libz",
         "version": "1.0.0", "opened_day": 0, "fix_by": 7, "closed_day": None},
        {"deployment_id": "d1", "advisory_id": "A2", "package": "libz",
         "version": "1.0.0", "opened_day": 0, "fix_by": 90, "closed_day": 2},
    ],
    "plans": [{"day": 4, "slots": 2,
               "upgrades": [{"deployment_id": "d1", "package": "libz",
                             "version": "2.0.0"}]}],
    "idempotency": [{
        "caller": "feed", "key": "k1", "path": "/releases",
        "body": {"package": "libz", "version": "1.0.0", "day": 0},
        "status": 201,
        "response": {"release": {"package": "libz", "version": "1.0.0", "day": 0}},
    }],
}


def test_imports_a_stage_one_document(tmp_path):
    service = Service(str(tmp_path / "data"))
    service.import_state(STAGE1_DOCUMENT)

    deployment = service.get_deployment("ops-token", "d1")["deployment"]
    assert deployment["packages"] == [entry("plain", "libz", "1.0.0")]
    rows = service.list_exposures("ops-token")["exposures"]
    assert [(row["advisory_id"], row["ecosystem"], row["exploited"]) for row in rows] == [
        ("A1", "plain", True)]
    assert service.summary("ops-token")["day"] == 4
    assert service.export_state()["yanks"] == []
    assert service.export_state()["freezes"] == []

    replay = service.release("feed-token",
                             {"package": "libz", "version": "1.0.0", "day": 0}, "k1")
    assert replay == (201, {"release": {"package": "libz", "version": "1.0.0",
                                        "day": 0}})
    expect(service.create_plan, "ops-token", {"day": 4, "slots": 2}, "new-plan",
           status=409, code="already_planned")
    assert release(service, None, "libz", "3.0.0", day=4, key="fresh")[0] == 201


# ---- export / import -----------------------------------------------------------------

def _populated(tmp_path):
    service = Service(str(tmp_path / "a"))
    service.reset(reset_body())
    release(service, "plain", "libz", "1.0.0")
    release(service, "plain", "libz", "2.0.0")
    release(service, "wren", "libz", "1.0.0")
    release(service, "plain", "libq", "1.0.0")
    release(service, "plain", "libq", "2.0.0")
    advisory(service, "A1", "plain", "libz",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    advisory(service, "A2", "wren", "libz",
             [{"introduced": "1.0.0", "fixed": None}], severity=50)
    advisory(service, "A3", "plain", "libq",
             [{"introduced": "1.0.0", "fixed": "2.0.0"}])
    scan(service, "d1", [entry("plain", "libz", "1.0.0"),
                         entry("wren", "libz", "1.0.0")], key="s1")
    scan(service, "d1", [entry("plain", "libz", "2.0.0"),
                         entry("wren", "libz", "1.0.0"),
                         entry("plain", "libq", "1.0.0")], day=1, key="s2")
    service.flag_exploited("feed-token", "A2", {"day": 2}, "e")
    service.yank("feed-token", {"ecosystem": "wren", "package": "libz",
                                "version": "1.0.0", "day": 2}, "y")
    service.freeze("ops-token", {"deployment_id": "d1", "from": 3, "until": 4,
                                 "day": 2}, "f")
    service.change_deployment("ops-token", "d1", {"day": 2, "criticality": 5}, "c")
    service.create_plan("ops-token", {"day": 2, "slots": 2}, "p")
    service.rotate_token("ops-token", {"team_id": "t1", "token": "team-new",
                                       "day": 2}, "t")
    return service


def test_export_import_roundtrip(tmp_path):
    original = _populated(tmp_path)
    document = original.export_state()
    assert any(row["closed_day"] is not None for row in document["exposures"])
    assert document["yanks"] and document["freezes"]

    restored = Service(str(tmp_path / "b"))
    restored.import_state(document)
    again = restored.export_state()
    assert {key: value for key, value in again.items() if key != "seq"} == {
        key: value for key, value in document.items() if key != "seq"}
    assert restored.summary("ops-token") == original.summary("ops-token")
    assert restored.list_exposures("ops-token") == original.list_exposures("ops-token")

    expect(restored.yank, "feed-token",
           {"ecosystem": "wren", "package": "libz", "version": "1.0.0", "day": 2},
           "y2", status=409, code="already_yanked")
    assert restored.create_plan("ops-token", {"day": 3, "slots": 2}, "p3")[1][
        "plan"]["upgrades"] == []
    assert restored.create_plan("ops-token", {"day": 5, "slots": 2}, "p5")[1][
        "plan"]["upgrades"] != []
    expect(restored.get_deployment, "team-token", "d1",
           status=401, code="unauthenticated")
    assert restored.get_deployment("team-new", "d1")["deployment"]["deployment_id"] == "d1"
    assert restored.create_plan("ops-token", {"day": 2, "slots": 2}, "p")[0] == 201


def test_import_of_a_foreign_document_changes_nothing(tmp_path):
    service = _populated(tmp_path)
    before = service.export_state()
    for document in (None, [], {}, {"format": "something-else"},
                     {**before, "format_version": 99},
                     {**before, "yanks": None}):
        expect(service.import_state, document)
        assert service.export_state() == before
