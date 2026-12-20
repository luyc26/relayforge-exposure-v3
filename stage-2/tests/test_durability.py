"""Persistence, restart and SIGKILL regressions for the Stage 2 core.

Every Stage 2 mutation (ecosystem releases, scans, yanks, freezes, plans, token
rotations) is journalled before it is answered, so a restart with no chance to
shut down must reproduce exactly the same state and idempotent responses.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app import ApiError, Service

from conftest import reset_body

STAGE2 = Path(__file__).resolve().parents[1]


def _service(tmp_path):
    service = Service(str(tmp_path / "data"))
    service.reset(reset_body())
    return service


def _populate(service):
    service.release("feed-token", {"ecosystem": "heron", "package": "libz",
                                   "version": "1.0", "day": 0}, "r1")
    service.release("feed-token", {"ecosystem": "heron", "package": "libz",
                                   "version": "2.0", "day": 0}, "r2")
    service.release("feed-token", {"package": "libq", "version": "1.0.0",
                                   "day": 0}, "r3")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "ecosystem": "heron",
                             "package": "libz",
                             "ranges": [{"introduced": "1.0", "fixed": "2.0"}],
                             "severity": 95, "likelihood": 0, "day": 0}, "a1")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [
                     {"ecosystem": "heron", "package": "libz", "version": "1.0"},
                     {"package": "libq", "version": "1.0.0"}]}, "s1")
    service.yank("feed-token", {"ecosystem": "heron", "package": "libz",
                                "version": "2.0", "day": 0}, "y1")
    service.freeze("ops-token", {"deployment_id": "d1", "from": 1, "until": 2,
                                 "day": 0}, "f1")
    service.change_deployment("ops-token", "d1", {"day": 0, "criticality": 5}, "c1")
    service.create_plan("ops-token", {"day": 0, "slots": 2}, "p1")


def test_restart_replays_the_stage2_journal(tmp_path):
    service = _service(tmp_path)
    _populate(service)
    first_yank = service.yank("feed-token", {"ecosystem": "heron", "package": "libz",
                                            "version": "2.0", "day": 0}, "y1")
    before = service.export_state()
    service._journal.close()

    restarted = Service(str(tmp_path / "data"))
    assert restarted.export_state() == before
    assert restarted.yank("feed-token", {"ecosystem": "heron", "package": "libz",
                                       "version": "2.0", "day": 0}, "y1") == first_yank
    assert restarted.create_plan("ops-token", {"day": 1, "slots": 2}, "p2")[1][
        "plan"]["upgrades"] == []
    assert len(restarted.list_exposures("ops-token")["exposures"]) == 1


SIGKILL_CHILD = r"""
import sys, time
from app import Service

service = Service(sys.argv[1])
service.reset({
    "teams": [{"team_id": "t1", "token": "team-token"}],
    "deployments": [{"deployment_id": "d1", "team_id": "t1",
                     "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6]}],
    "feed_token": "feed-token", "scanner_token": "scanner-token",
    "ops_token": "ops-token",
})
service.release("feed-token", {"ecosystem": "heron", "package": "libz",
                               "version": "1.0", "day": 0}, "r1")
service.release("feed-token", {"ecosystem": "heron", "package": "libz",
                               "version": "2.0", "day": 0}, "r2")
service.release("feed-token", {"ecosystem": "heron", "package": "libz",
                               "version": "3.0", "day": 0}, "r3")
service.create_advisory("feed-token",
                        {"advisory_id": "A1", "ecosystem": "heron",
                         "package": "libz",
                         "ranges": [{"introduced": "1.0", "fixed": "2.0"}],
                         "severity": 95, "likelihood": 0, "day": 0}, "a1")
service.scan("scanner-token", "d1",
             {"day": 0, "packages": [
                 {"ecosystem": "heron", "package": "libz", "version": "1.0"}]}, "s1")
service.yank("feed-token", {"ecosystem": "heron", "package": "libz",
                            "version": "3.0", "day": 0}, "y1")
service.freeze("ops-token", {"deployment_id": "d1", "from": 1, "until": 2,
                             "day": 0}, "f1")
service.change_deployment("ops-token", "d1", {"day": 0, "criticality": 5}, "c1")
print("READY", flush=True)
time.sleep(300)
"""


def test_state_survives_sigkill(tmp_path):
    data_dir = str(tmp_path / "data")
    child = subprocess.Popen([sys.executable, "-c", SIGKILL_CHILD, data_dir],
                             cwd=str(STAGE2), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "READY"
        child.kill()
        child.wait(timeout=10)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
        child.stdout.close()
        child.stderr.close()

    restarted = Service(data_dir)
    rows = restarted.list_exposures("ops-token")["exposures"]
    assert len(rows) == 1
    assert rows[0]["ecosystem"] == "heron" and rows[0]["advisory_id"] == "A1"
    assert restarted.get_deployment("ops-token", "d1")["deployment"][
        "criticality"] == 5
    assert restarted.release("feed-token", {"ecosystem": "heron", "package": "libz",
                                           "version": "1.0", "day": 0}, "r1")[0] == 201
    with pytest.raises(ApiError) as yank:
        restarted.yank("feed-token", {"ecosystem": "heron", "package": "libz",
                                      "version": "3.0", "day": 0}, "y2")
    assert yank.value.code == "already_yanked"
    assert restarted.create_plan("ops-token", {"day": 1, "slots": 1}, "p1")[1][
        "plan"]["upgrades"] == []
    assert restarted.create_plan("ops-token", {"day": 3, "slots": 1}, "p3")[1][
        "plan"]["upgrades"] == [{"deployment_id": "d1", "ecosystem": "heron",
                                 "package": "libz", "version": "2.0"}]
