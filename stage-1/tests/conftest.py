"""Shared fixtures for the SE-owned core regression suite.

These tests drive `app.Service` directly (no HTTP): they pin the domain rules,
validation order, idempotency and state transfer of the core. HTTP wiring and
packaging are the product engineer's surface and are exercised separately.
"""
from __future__ import annotations

import pytest

from app import Service


def reset_body(teams=None, deployments=None) -> dict:
    if teams is None:
        teams = [{"team_id": "t1", "token": "team-token"}]
    if deployments is None:
        deployments = [{"deployment_id": "d1", "team_id": "t1",
                        "criticality": 3, "windows": [0, 3]}]
    return {
        "teams": teams,
        "deployments": deployments,
        "feed_token": "feed-token",
        "scanner_token": "scanner-token",
        "ops_token": "ops-token",
    }


@pytest.fixture
def svc(tmp_path):
    service = Service(str(tmp_path / "data"))
    service.reset(reset_body())
    return service


@pytest.fixture
def make_svc(tmp_path):
    counter = {"n": 0}

    def make(teams=None, deployments=None) -> Service:
        counter["n"] += 1
        service = Service(str(tmp_path / f"data-{counter['n']}"))
        service.reset(reset_body(teams, deployments))
        return service

    return make
