"""Persistence, restart and SIGKILL regressions for the Stage 3 core.

Stage 3 adds requirements, deployment settings history and as_of reads on top of
the journalled Stage 2 state, so a restart with no chance to shut down must
reproduce them exactly, including idempotent responses.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from app import Service

from conftest import reset_body

STAGE3 = Path(__file__).resolve().parents[1]


def _service(tmp_path):
    service = Service(str(tmp_path / "data"))
    service.reset(reset_body())
    return service


def _populate(service):
    service.release("feed-token", {"package": "app", "version": "1.0.0", "day": 0,
                                   "requires": [{"package": "libz",
                                                 "range": {"introduced": "1.0.0",
                                                           "fixed": None}}]}, "r-app")
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0},
                    "r-libz")
    service.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 0},
                    "r-libz2")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                             "severity": 95, "likelihood": 0, "day": 0}, "a1")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "app", "version": "1.0.0"},
                                         {"package": "libz", "version": "1.0.0"}]}, "s1")
    service.change_deployment("ops-token", "d1", {"day": 1, "criticality": 5}, "c1")
    service.yank("feed-token", {"package": "libz", "version": "2.0.0", "day": 1}, "y1")
    service.freeze("ops-token", {"deployment_id": "d1", "from": 2, "until": 3,
                                 "day": 1}, "f1")
    service.create_plan("ops-token", {"day": 1, "slots": 2}, "p1")


def test_restart_replays_the_stage3_journal(tmp_path):
    service = _service(tmp_path)
    _populate(service)
    first_yank = service.yank("feed-token", {"package": "libz", "version": "2.0.0",
                                            "day": 1}, "y1")
    before = service.export_state()
    service._journal.close()

    restarted = Service(str(tmp_path / "data"))
    assert restarted.export_state() == before
    row = restarted.list_exposures("ops-token")["exposures"][0]
    assert row["via"] == ["app"]
    assert restarted.get_deployment("ops-token", "d1", as_of=0)["deployment"][
        "criticality"] == 3
    assert restarted.get_deployment("ops-token", "d1", as_of=1)["deployment"][
        "criticality"] == 5
    assert restarted.yank("feed-token", {"package": "libz", "version": "2.0.0",
                                         "day": 1}, "y1") == first_yank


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
service.release("feed-token", {"package": "app", "version": "1.0.0", "day": 0,
                               "requires": [{"package": "libz",
                                             "range": {"introduced": "1.0.0",
                                                       "fixed": None}}]}, "r-app")
service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r1")
service.release("feed-token", {"package": "libz", "version": "2.0.0", "day": 0}, "r2")
service.release("feed-token", {"package": "libz", "version": "3.0.0", "day": 0}, "r3")
service.create_advisory("feed-token",
                        {"advisory_id": "A1", "package": "libz",
                         "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                         "severity": 95, "likelihood": 0, "day": 0}, "a1")
service.scan("scanner-token", "d1",
             {"day": 0, "packages": [{"package": "app", "version": "1.0.0"},
                                     {"package": "libz", "version": "1.0.0"}]}, "s1")
service.change_deployment("ops-token", "d1", {"day": 1, "criticality": 5}, "c1")
service.yank("feed-token", {"package": "libz", "version": "3.0.0", "day": 1}, "y1")
service.freeze("ops-token", {"deployment_id": "d1", "from": 2, "until": 3,
                             "day": 1}, "f1")
print("READY", flush=True)
time.sleep(300)
"""


def test_state_survives_sigkill(tmp_path):
    data_dir = str(tmp_path / "data")
    child = subprocess.Popen([sys.executable, "-c", SIGKILL_CHILD, data_dir],
                             cwd=str(STAGE3), stdout=subprocess.PIPE,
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
    row = restarted.list_exposures("ops-token")["exposures"][0]
    assert row["via"] == ["app"]
    assert restarted.get_deployment("ops-token", "d1", as_of=0)["deployment"][
        "criticality"] == 3
    assert restarted.get_deployment("ops-token", "d1", as_of=1)["deployment"][
        "criticality"] == 5
    assert restarted.release("feed-token", {"package": "app", "version": "1.0.0",
                                           "day": 0,
                                           "requires": [{"package": "libz",
                                                         "range": {
                                                             "introduced": "1.0.0",
                                                             "fixed": None}}]},
                             "r-app")[0] == 201
    assert restarted.create_plan("ops-token", {"day": 2, "slots": 2}, "p2")[1][
        "plan"]["upgrades"] == []
    assert restarted.create_plan("ops-token", {"day": 4, "slots": 2}, "p4")[1][
        "plan"]["upgrades"] == [{"deployment_id": "d1", "ecosystem": "plain",
                                 "package": "libz", "version": "2.0.0"}]
