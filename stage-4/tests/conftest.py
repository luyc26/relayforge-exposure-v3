"""Shared fixtures for the SE-owned Stage 2 core regression suite.

These tests drive `app.Service` and `app.versions` directly (no HTTP): they pin
the ecosystem/version model, yank/freeze semantics, plan slotting, exposure
computation and state transfer. HTTP wiring and the dashboard are the product
engineer's surface and are exercised separately.
"""
from __future__ import annotations

import pytest

from app import Service


def reset_body(teams=None, deployments=None) -> dict:
    if teams is None:
        teams = [{"team_id": "t1", "token": "team-token"}]
    if deployments is None:
        deployments = [{"deployment_id": "d1", "team_id": "t1",
                        "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6]}]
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
