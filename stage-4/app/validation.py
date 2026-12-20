"""Request-body validation for the Exposure service (spec sections 3, 4 and stage 2).

Every helper raises `ApiError(422, "validation_failed")` for a malformed body, a
missing field, a wrong type or a value out of range. Validators return a
normalised copy so callers never have to re-check types.
"""
from __future__ import annotations

import functools
import json
import re
from typing import Any

from . import versions as V
from .errors import validation_failed

VERSION_RE = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")
PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
INT_RE = re.compile(r"-?[0-9]+")


def canonical(value: Any) -> str:
    """A stable text form of a JSON value, used to compare idempotent bodies."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def is_int(value: Any) -> bool:
    """A JSON integer, and not a bool (which Python otherwise treats as an int)."""
    return isinstance(value, int) and not isinstance(value, bool)


def require_object(value: Any) -> dict:
    """The value as a JSON object, or 422."""
    if not isinstance(value, dict):
        raise validation_failed("body must be an object")
    return value


def check_keys(obj: dict, allowed: set[str], required: set[str] | None = None) -> None:
    """Reject any field the body does not name, and any required field that is absent."""
    unknown = set(obj) - allowed
    if unknown:
        raise validation_failed(f"unknown field(s): {sorted(unknown)!r}")
    for name in required or ():
        if name not in obj:
            raise validation_failed(f"missing field: {name}")


def as_str(value: Any, field: str, *, non_empty: bool = True) -> str:
    """A string field, optionally non-empty."""
    if not isinstance(value, str):
        raise validation_failed(f"{field} must be a string")
    if non_empty and value == "":
        raise validation_failed(f"{field} must not be empty")
    return value


def as_int(value: Any, field: str, low: int | None = None, high: int | None = None) -> int:
    """An integer field within an optional inclusive range."""
    if not is_int(value):
        raise validation_failed(f"{field} must be an integer")
    if low is not None and value < low:
        raise validation_failed(f"{field} must be at least {low}")
    if high is not None and value > high:
        raise validation_failed(f"{field} must be at most {high}")
    return value


def validate_ecosystem(value: Any) -> str:
    """An ecosystem, defaulting to plain when absent/None."""
    if value is None:
        return "plain"
    if not isinstance(value, str) or value not in V.ECOSYSTEMS:
        raise validation_failed(f"unknown ecosystem: {value!r}")
    return value


def validate_version_ecosystem(ecosystem: str, value: Any) -> str:
    """A version of `ecosystem` (spec stage 2, Versions)."""
    if not isinstance(value, str):
        raise validation_failed("version must be a string")
    try:
        V.order(ecosystem, value)
    except ValueError:
        raise validation_failed(f"not a {ecosystem} version: {value!r}")
    return value


def version_tuple(text: Any) -> tuple:
    """Parse a plain version (spec section 3), or 422."""
    if not isinstance(text, str):
        raise validation_failed("version must be a string")
    found = VERSION_RE.fullmatch(text)
    if not found:
        raise validation_failed(f"not a version: {text!r}")
    return tuple(int(part) for part in found.groups())


def validate_version(value: Any) -> str:
    """A plain version string, returned unchanged."""
    version_tuple(value)
    return value


def validate_package(value: Any) -> str:
    """A package name matching `^[a-z0-9][a-z0-9-]{0,63}$`."""
    if not isinstance(value, str) or not PACKAGE_RE.fullmatch(value):
        raise validation_failed(f"not a package name: {value!r}")
    return value


def package_key(ecosystem: str, name: str) -> str:
    """The internal identity of a package: `ecosystem/name`."""
    return f"{ecosystem}/{name}"


def validate_id(value: Any, field: str) -> str:
    """An id matching `^[A-Za-z0-9_.:-]{1,64}$`."""
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise validation_failed(f"not a valid {field}: {value!r}")
    return value


def validate_day(value: Any) -> int:
    """A request day: an integer 0 or more."""
    return as_int(value, "day", 0)


def validate_ranges(value: Any, ecosystem: str) -> list[dict]:
    """1 to 10 ranges, each `{introduced, fixed}` of versions or nulls, in `ecosystem`'s order."""
    if not isinstance(value, list) or not 1 <= len(value) <= 10:
        raise validation_failed("ranges must be a list of 1 to 10 ranges")
    ranges: list[dict] = []
    for entry in value:
        require_object(entry)
        check_keys(entry, {"introduced", "fixed"}, {"introduced", "fixed"})
        introduced = entry["introduced"]
        fixed = entry["fixed"]
        if introduced is not None:
            validate_version_ecosystem(ecosystem, introduced)
        if fixed is not None:
            validate_version_ecosystem(ecosystem, fixed)
        if introduced is not None and fixed is not None:
            if not (V.order(ecosystem, introduced) < V.order(ecosystem, fixed)):
                raise validation_failed("range introduced must be older than fixed")
        ranges.append({"introduced": introduced, "fixed": fixed})
    return ranges


def validate_windows(value: Any) -> list[int]:
    """A non-empty list of distinct integers from 0 to 6, order preserved."""
    if not isinstance(value, list) or not value:
        raise validation_failed("windows must be a non-empty list")
    seen: set[int] = set()
    windows: list[int] = []
    for item in value:
        day = as_int(item, "windows entry", 0, 6)
        if day in seen:
            raise validation_failed("windows must be distinct")
        seen.add(day)
        windows.append(day)
    return windows


# ---- endpoint bodies ---------------------------------------------------------------

def validate_requires(value: Any, ecosystem: str, own_package: str) -> list[dict]:
    """A release's `requires`: up to 10 requirements on other packages of its ecosystem."""
    if not isinstance(value, list) or len(value) > 10:
        raise validation_failed("requires must be a list of up to 10 requirements")
    requirements: list[dict] = []
    seen: set[str] = set()
    for entry in value:
        require_object(entry)
        check_keys(entry, {"package", "range"}, {"package", "range"})
        name = validate_package(entry["package"])
        if name == own_package:
            raise validation_failed("a release cannot require itself")
        if name in seen:
            raise validation_failed(f"requirement named twice: {name}")
        seen.add(name)
        wanted = entry["range"]
        require_object(wanted)
        check_keys(wanted, {"introduced", "fixed"}, {"introduced", "fixed"})
        introduced, fixed = wanted["introduced"], wanted["fixed"]
        if introduced is not None:
            validate_version_ecosystem(ecosystem, introduced)
        if fixed is not None:
            validate_version_ecosystem(ecosystem, fixed)
        if introduced is not None and fixed is not None and \
                not (V.order(ecosystem, introduced) < V.order(ecosystem, fixed)):
            raise validation_failed("range introduced must be older than fixed")
        requirements.append({"package": name,
                             "range": {"introduced": introduced, "fixed": fixed}})
    return requirements


def release_body(body: Any) -> dict:
    """POST /releases."""
    obj = require_object(body)
    check_keys(obj, {"package", "version", "day", "ecosystem", "requires"},
               {"package", "version", "day"})
    ecosystem = validate_ecosystem(obj.get("ecosystem"))
    package = validate_package(obj["package"])
    return {"ecosystem": ecosystem,
            "package": package,
            "version": validate_version_ecosystem(ecosystem, obj["version"]),
            "day": validate_day(obj["day"]),
            "requires": validate_requires(obj.get("requires", []), ecosystem, package)}


def advisory_body(body: Any) -> dict:
    """POST /advisories."""
    obj = require_object(body)
    check_keys(obj, {"advisory_id", "package", "ranges", "severity", "likelihood", "day",
                      "ecosystem"},
               {"advisory_id", "package", "ranges", "severity", "likelihood", "day"})
    ecosystem = validate_ecosystem(obj.get("ecosystem"))
    return {"advisory_id": validate_id(obj["advisory_id"], "advisory_id"),
            "ecosystem": ecosystem,
            "package": validate_package(obj["package"]),
            "ranges": validate_ranges(obj["ranges"], ecosystem),
            "severity": as_int(obj["severity"], "severity", 0, 100),
            "likelihood": as_int(obj["likelihood"], "likelihood", 0, 1000),
            "day": validate_day(obj["day"])}


def exploited_body(body: Any) -> dict:
    """POST /advisories/{advisory_id}/exploited (stage 4 adds an optional `since`)."""
    obj = require_object(body)
    check_keys(obj, {"day", "since"}, {"day"})
    day = validate_day(obj["day"])
    out = {"day": day}
    if "since" in obj:
        since = as_int(obj["since"], "since", 0, day)
        out["since"] = since
    return out


def amendment_body(body: Any, ecosystem: str) -> dict:
    """POST /advisories/{advisory_id}/amendments (stage 4)."""
    obj = require_object(body)
    check_keys(obj, {"day", "ranges", "severity"}, {"day"})
    if "ranges" not in obj and "severity" not in obj:
        raise validation_failed("an amendment needs ranges or severity")
    out: dict = {"day": validate_day(obj["day"])}
    if "ranges" in obj:
        out["ranges"] = validate_ranges(obj["ranges"], ecosystem)
    if "severity" in obj:
        out["severity"] = as_int(obj["severity"], "severity", 0, 100)
    return out


def withdrawal_body(body: Any) -> dict:
    """POST /advisories/{advisory_id}/withdrawal (stage 4)."""
    obj = require_object(body)
    check_keys(obj, {"day"}, {"day"})
    return {"day": validate_day(obj["day"])}


def acceptance_body(body: Any) -> dict:
    """POST /acceptances (stage 4)."""
    obj = require_object(body)
    check_keys(obj, {"deployment_id", "advisory_id", "until", "day"},
               {"deployment_id", "advisory_id", "until", "day"})
    day = validate_day(obj["day"])
    until = as_int(obj["until"], "until", 0)
    if until < day:
        raise validation_failed("until must be at least day")
    return {"deployment_id": validate_id(obj["deployment_id"], "deployment_id"),
            "advisory_id": validate_id(obj["advisory_id"], "advisory_id"),
            "until": until, "day": day}


def scan_body(body: Any) -> dict:
    """POST /deployments/{deployment_id}/scans."""
    obj = require_object(body)
    check_keys(obj, {"day", "packages"}, {"day", "packages"})
    day = validate_day(obj["day"])
    packages = obj["packages"]
    if not isinstance(packages, list):
        raise validation_failed("packages must be a list")
    normalised: list[dict] = []
    seen: set[str] = set()
    for entry in packages:
        require_object(entry)
        check_keys(entry, {"package", "version", "ecosystem"}, {"package", "version"})
        ecosystem = validate_ecosystem(entry.get("ecosystem"))
        name = validate_package(entry["package"])
        version = validate_version_ecosystem(ecosystem, entry["version"])
        key = package_key(ecosystem, name)
        if key in seen:
            raise validation_failed(f"package listed twice: {key}")
        seen.add(key)
        normalised.append({"ecosystem": ecosystem, "package": name,
                           "version": version})
    return {"day": day, "packages": normalised}


def change_body(body: Any) -> dict:
    """POST /deployments/{deployment_id}/changes."""
    obj = require_object(body)
    check_keys(obj, {"day", "criticality", "windows"}, {"day"})
    if "criticality" not in obj and "windows" not in obj:
        raise validation_failed("a change needs criticality or windows")
    change: dict = {"day": validate_day(obj["day"])}
    if "criticality" in obj:
        change["criticality"] = as_int(obj["criticality"], "criticality", 1, 5)
    if "windows" in obj:
        change["windows"] = validate_windows(obj["windows"])
    return change


def plan_body(body: Any) -> dict:
    """POST /plans."""
    obj = require_object(body)
    check_keys(obj, {"day", "slots"}, {"day", "slots"})
    return {"day": validate_day(obj["day"]),
            "slots": as_int(obj["slots"], "slots", 0, 1000)}


def yank_body(body: Any) -> dict:
    """POST /yanks (stage 2)."""
    obj = require_object(body)
    check_keys(obj, {"package", "version", "day", "ecosystem"},
               {"package", "version", "day"})
    ecosystem = validate_ecosystem(obj.get("ecosystem"))
    return {"ecosystem": ecosystem,
            "package": validate_package(obj["package"]),
            "version": validate_version_ecosystem(ecosystem, obj["version"]),
            "day": validate_day(obj["day"])}


def freeze_body(body: Any) -> dict:
    """POST /freezes (stage 2)."""
    obj = require_object(body)
    check_keys(obj, {"deployment_id", "from", "until", "day"},
               {"deployment_id", "from", "until", "day"})
    deployment_id = validate_id(obj["deployment_id"], "deployment_id")
    day = validate_day(obj["day"])
    start = as_int(obj["from"], "from", 0)
    end = as_int(obj["until"], "until", 0)
    if start < day:
        raise validation_failed("from must be at least day")
    if end < start:
        raise validation_failed("until must be at least from")
    return {"deployment_id": deployment_id, "from": start, "until": end, "day": day}


def token_body(body: Any) -> dict:
    """POST /tokens: `token`, `day`, and exactly one of `role` or `team_id`."""
    obj = require_object(body)
    check_keys(obj, {"token", "day", "role", "team_id"}, {"token", "day"})
    has_role = "role" in obj
    has_team = "team_id" in obj
    if has_role == has_team:
        raise validation_failed("name exactly one of role or team_id")
    result: dict = {"token": as_str(obj["token"], "token"), "day": validate_day(obj["day"])}
    if has_role:
        role = obj["role"]
        if role not in ("feed", "scanner"):
            raise validation_failed("role must be feed or scanner")
        result["role"] = role
    else:
        team_id = validate_id(obj["team_id"], "team_id")
        result["team_id"] = team_id
    return result


def reset_body(body: Any) -> dict:
    """POST /_test/reset: validate the fixture and return normalised pieces."""
    obj = require_object(body)
    check_keys(obj, {"teams", "deployments", "feed_token", "scanner_token", "ops_token"},
               {"teams", "deployments", "feed_token", "scanner_token", "ops_token"})

    teams_raw = obj["teams"]
    if not isinstance(teams_raw, list):
        raise validation_failed("teams must be a list")
    teams: list[dict] = []
    team_ids: set[str] = set()
    tokens: set[str] = set()
    for entry in teams_raw:
        require_object(entry)
        check_keys(entry, {"team_id", "token"}, {"team_id", "token"})
        team_id = validate_id(entry["team_id"], "team_id")
        token = as_str(entry["token"], "token")
        if team_id in team_ids:
            raise validation_failed(f"duplicate team_id: {team_id}")
        if token in tokens:
            raise validation_failed("duplicate token")
        team_ids.add(team_id)
        tokens.add(token)
        teams.append({"team_id": team_id, "token": token})

    deployments_raw = obj["deployments"]
    if not isinstance(deployments_raw, list):
        raise validation_failed("deployments must be a list")
    deployments: list[dict] = []
    deployment_ids: set[str] = set()
    for entry in deployments_raw:
        require_object(entry)
        check_keys(entry, {"deployment_id", "team_id", "criticality", "windows"},
                   {"deployment_id", "team_id", "criticality", "windows"})
        deployment_id = validate_id(entry["deployment_id"], "deployment_id")
        team_id = validate_id(entry["team_id"], "team_id")
        if deployment_id in deployment_ids:
            raise validation_failed(f"duplicate deployment_id: {deployment_id}")
        if team_id not in team_ids:
            raise validation_failed(f"unknown team for deployment: {team_id}")
        deployment_ids.add(deployment_id)
        deployments.append({
            "deployment_id": deployment_id,
            "team_id": team_id,
            "criticality": as_int(entry["criticality"], "criticality", 1, 5),
            "windows": validate_windows(entry["windows"]),
        })

    role_tokens = {
        "feed": as_str(obj["feed_token"], "feed_token"),
        "scanner": as_str(obj["scanner_token"], "scanner_token"),
        "ops": as_str(obj["ops_token"], "ops_token"),
    }
    for role, token in role_tokens.items():
        if token in tokens:
            raise validation_failed(f"duplicate token for {role}")
        tokens.add(token)

    return {"teams": teams, "deployments": deployments,
            "roles": role_tokens, "tokens": tokens}
