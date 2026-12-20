"""Persistence, restart and concurrency regressions for Exposure Stage 1.

The service must keep every response it has sent true across a restart that
gives the process no chance to shut down (spec section 2), and idempotency
records must survive the same restart (spec section 12).
"""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app import Service

from conftest import reset_body

STAGE1 = Path(__file__).resolve().parents[1]


def _service(tmp_path):
    service = Service(str(tmp_path / "data"))
    service.reset(reset_body(deployments=[{"deployment_id": "d1", "team_id": "t1",
                                           "criticality": 3, "windows": [0]}]))
    return service


def _populate(service):
    service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0}, "r")
    service.create_advisory("feed-token",
                            {"advisory_id": "A1", "package": "libz",
                             "ranges": [{"introduced": "1.0.0", "fixed": None}],
                             "severity": 95, "likelihood": 0, "day": 0}, "a")
    service.scan("scanner-token", "d1",
                 {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]}, "s")
    service.create_plan("ops-token", {"day": 0, "slots": 2}, "p")


def test_restart_replays_the_journal(tmp_path):
    service = _service(tmp_path)
    _populate(service)
    before = service.export_state()
    service._journal.close()

    restarted = Service(str(tmp_path / "data"))
    assert restarted.export_state() == before
    assert restarted.summary("ops-token")["open_exposures"] == 1


def test_idempotency_survives_restart(tmp_path):
    service = _service(tmp_path)
    body = {"package": "libz", "version": "1.0.0", "day": 0}
    first = service.release("feed-token", body, "k1")
    service._journal.close()

    restarted = Service(str(tmp_path / "data"))
    assert restarted.release("feed-token", body, "k1") == first
    assert len(restarted.export_state()["releases"]) == 1


def test_torn_journal_tail_is_ignored(tmp_path):
    service = _service(tmp_path)
    _populate(service)
    before = service.export_state()
    service._journal.close()

    wal = tmp_path / "data" / "wal.jsonl"
    with open(wal, "ab") as handle:
        handle.write(b'{"seq": 9999, "event": {"type": "release", "package": "gho')

    restarted = Service(str(tmp_path / "data"))
    assert restarted.export_state() == before


def test_records_already_in_the_snapshot_are_not_replayed(tmp_path):
    service = _service(tmp_path)
    _populate(service)
    service._journal.close()

    # A restart compacts, leaving a snapshot and an empty journal.
    restarted = Service(str(tmp_path / "data"))
    snapshot = json.loads((tmp_path / "data" / "snapshot.json").read_text())
    ghost = {"seq": snapshot["seq"], "idem": None,
             "event": {"type": "release", "package": "ghost", "version": "9.9.9",
                       "day": 0}}
    with open(tmp_path / "data" / "wal.jsonl", "ab") as handle:
        handle.write(json.dumps(ghost).encode() + b"\n")
    restarted._journal.close()

    final = Service(str(tmp_path / "data"))
    assert "ghost" not in {row["package"] for row in final.export_state()["releases"]}


SIGKILL_CHILD = r"""
import sys, time
from app import Service

service = Service(sys.argv[1])
service.reset({
    "teams": [{"team_id": "t1", "token": "team-token"}],
    "deployments": [{"deployment_id": "d1", "team_id": "t1",
                     "criticality": 3, "windows": [0]}],
    "feed_token": "feed-token", "scanner_token": "scanner-token",
    "ops_token": "ops-token",
})
service.release("feed-token", {"package": "libz", "version": "1.0.0", "day": 0},
                "k-release")
service.create_advisory("feed-token",
                        {"advisory_id": "A1", "package": "libz",
                         "ranges": [{"introduced": "1.0.0", "fixed": None}],
                         "severity": 95, "likelihood": 0, "day": 0}, "k-adv")
service.scan("scanner-token", "d1",
             {"day": 0, "packages": [{"package": "libz", "version": "1.0.0"}]},
             "k-scan")
print("READY", flush=True)
time.sleep(300)
"""


def test_state_survives_sigkill(tmp_path):
    data_dir = str(tmp_path / "data")
    child = subprocess.Popen([sys.executable, "-c", SIGKILL_CHILD, data_dir],
                             cwd=str(STAGE1), stdout=subprocess.PIPE,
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
    deployment = restarted.get_deployment("ops-token", "d1")["deployment"]
    assert deployment["last_scan_day"] == 0
    assert deployment["packages"] == [{"package": "libz", "version": "1.0.0"}]
    assert len(restarted.list_exposures("ops-token")["exposures"]) == 1
    assert restarted.release("feed-token", {"package": "libz", "version": "1.0.0",
                                           "day": 0}, "k-release") == (
        201, {"release": {"package": "libz", "version": "1.0.0", "day": 0}})


def test_concurrent_distinct_writes_all_apply(tmp_path):
    service = _service(tmp_path)

    def publish(index):
        return service.release("feed-token",
                               {"package": "libz", "version": f"1.{index}.0",
                                "day": 0}, f"k{index}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(publish, range(40)))
    assert all(status == 201 for status, _ in results)
    assert len(service.export_state()["releases"]) == 40
    assert service.summary("ops-token")["day"] == 0


def test_concurrent_retries_have_one_effect(tmp_path):
    service = _service(tmp_path)
    body = {"package": "libz", "version": "1.0.0", "day": 0}

    def retry(_):
        return service.release("feed-token", body, "same-key")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(retry, range(16)))
    assert all(result == results[0] for result in results)
    assert len(service.export_state()["releases"]) == 1
