"""The Exposure service core: domain rules, persistence and the public Python API.

The HTTP layer (owned by the product engineer) calls the methods on `Service`.
Each method either returns a JSON-ready value / `(status, body)` pair or raises
`ApiError`; it never speaks HTTP itself.

Everything here is guarded by one re-entrant lock: a request is validated, its
effect computed, the effect journalled and `fsync`ed, and only then applied to
memory and answered. That ordering is what makes every response the service has
sent true after a restart that gives the process no chance to shut down
(spec section 2), including idempotency records.

Stage 2 adds ecosystems: a package is its ecosystem and its name together
(`ecosystem/name`), versions are compared in the package's ecosystem order,
yanks and freezes exist, and plan slots count non-plain upgrades of one
(ecosystem, package, version) together.
"""
from __future__ import annotations

import bisect
import os
import threading
from dataclasses import dataclass, field

from . import validation as v
from . import versions as V
from .errors import (ApiError, forbidden, not_found, stale_time, unauthenticated,
                     validation_failed)
from .journal import Journal

FORMAT = "relayforge.exposure"
FORMAT_VERSION = 1
COMPACT_BYTES = 4 * 1024 * 1024

FIX_BANDS = ((90, 7), (70, 30), (40, 90), (0, 180))


# ---- small rules ---------------------------------------------------------------------

def fix_by(opened_day: int, severity: int) -> int:
    """The fix-by day of an exposure opened on `opened_day` (spec section 9)."""
    for floor, days in FIX_BANDS:
        if severity >= floor:
            return opened_day + days
    return opened_day + 180


def inside(version: str, ranges: list[dict], ecosystem: str) -> bool:
    """Whether `version` lies inside any of `ranges`, in `ecosystem`'s order."""
    return V.inside(ecosystem, version, ranges)


def same_version(ecosystem: str, a: str, b: str) -> bool:
    """Whether two version texts are the same version in `ecosystem`'s order."""
    return V.same(ecosystem, a, b)


def package_key(ecosystem: str, name: str) -> str:
    """The internal identity of a package: `ecosystem/name`."""
    return f"{ecosystem}/{name}"


def version_key(ecosystem: str, version: str) -> tuple:
    """The order key of a version text, for yank identity."""
    return V.order(ecosystem, version)


@dataclass(frozen=True)
class Caller:
    """A resolved caller: a role (feed/scanner/ops) or a team."""

    kind: str
    team_id: str | None
    identity: str


# ---- state ---------------------------------------------------------------------------

@dataclass
class State:
    """The whole durable state of one service."""

    highest_day: int = 0
    seq: int = 0
    teams: dict = field(default_factory=dict)          # team_id -> current token
    roles: dict = field(default_factory=dict)          # feed/scanner/ops -> current token
    tokens_held: set = field(default_factory=set)      # every token ever held
    token_events: list = field(default_factory=list)
    deployments: dict = field(default_factory=dict)    # deployment_id -> record
    releases: dict = field(default_factory=dict)       # package key -> set(version)
    release_log: list = field(default_factory=list)
    advisories: dict = field(default_factory=dict)     # advisory_id -> record
    by_package: dict = field(default_factory=dict)      # package key -> [advisory_id]
    exposure_log: list = field(default_factory=list)
    open_exposures: dict = field(default_factory=dict)  # (deployment, advisory) -> entry
    open_by_deployment: dict = field(default_factory=dict)  # deployment -> {advisory_id}
    plans: dict = field(default_factory=dict)          # day -> plan
    idempotency: dict = field(default_factory=dict)    # caller -> {key -> record}
    token_map: dict = field(default_factory=dict)      # token -> Caller
    closing_cache: dict = field(default_factory=dict)  # advisory_id -> [(version_key, version)]
    yanks: set = field(default_factory=set)           # {(package key, version text)}
    freezes: dict = field(default_factory=dict)       # deployment_id -> [(from, until)]

    def rebuild_token_map(self) -> None:
        """Recompute the token -> caller index from the current role/team tokens."""
        mapping: dict = {}
        for role, token in self.roles.items():
            mapping[token] = Caller(role, None, role)
        for team_id, token in self.teams.items():
            mapping[token] = Caller("team", team_id, f"team:{team_id}")
        self.token_map = mapping

    # ---- export / import ------------------------------------------------------------

    def to_document(self) -> dict:
        """The service's own state-transfer document (spec section 13)."""
        return {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "seq": self.seq,
            "highest_day": self.highest_day,
            "roles": dict(self.roles),
            "teams": [{"team_id": team_id, "token": self.teams[team_id]}
                      for team_id in sorted(self.teams)],
            "tokens_held": sorted(self.tokens_held),
            "token_events": [dict(event) for event in self.token_events],
            "deployments": [self._deployment_document(self.deployments[key])
                            for key in sorted(self.deployments)],
            "releases": [dict(row) for row in self.release_log],
            "advisories": [self._advisory_document(self.advisories[key])
                           for key in sorted(self.advisories)],
            "exposures": [dict(row) for row in self.exposure_log],
            "plans": [self._plan_document(self.plans[day]) for day in sorted(self.plans)],
            "yanks": [[pkg, version] for pkg, version in sorted(self.yanks)],
            "freezes": [[dep, start, end]
                         for dep in sorted(self.freezes)
                         for start, end in sorted(self.freezes[dep])],
            "idempotency": [
                {"caller": caller, "key": key, **self.idempotency[caller][key]}
                for caller in sorted(self.idempotency)
                for key in sorted(self.idempotency[caller])
            ],
        }

    @staticmethod
    def _deployment_document(record: dict) -> dict:
        return {
            "deployment_id": record["deployment_id"],
            "team_id": record["team_id"],
            "criticality": record["criticality"],
            "windows": list(record["windows"]),
            "scans": [{"day": scan["day"],
                       "packages": [dict(one) for one in scan["packages"]]}
                      for scan in record["scans"]],
            "changes": [dict(change) for change in record["changes"]],
        }

    @staticmethod
    def _advisory_document(record: dict) -> dict:
        return {
            "advisory_id": record["advisory_id"],
            "ecosystem": record["ecosystem"],
            "package": record["package"],
            "ranges": [dict(one) for one in record["ranges"]],
            "severity": record["severity"],
            "likelihood": record["likelihood"],
            "published_day": record["published_day"],
            "exploited_day": record["exploited_day"],
        }

    @staticmethod
    def _plan_document(plan: dict) -> dict:
        return {"day": plan["day"], "slots": plan["slots"],
                "upgrades": [dict(one) for one in plan["upgrades"]]}

    @classmethod
    def from_document(cls, doc) -> "State":
        """Rebuild a state from a document this service produced, or 422."""
        if not isinstance(doc, dict):
            raise validation_failed("import document must be an object")
        if doc.get("format") != FORMAT or doc.get("format_version") != FORMAT_VERSION:
            raise validation_failed("not an Exposure export document")

        state = cls()
        state.seq = _doc_int(doc, "seq", 0)
        state.highest_day = _doc_int(doc, "highest_day", 0)

        roles = doc.get("roles")
        if not isinstance(roles, dict) or set(roles) != {"feed", "scanner", "ops"}:
            raise validation_failed("bad roles")
        state.roles = {role: _doc_token(roles[role]) for role in roles}

        teams = doc.get("teams")
        if not isinstance(teams, list):
            raise validation_failed("bad teams")
        for entry in teams:
            _doc_keys(entry, {"team_id", "token"})
            state.teams[_doc_id(entry["team_id"])] = _doc_token(entry["token"])

        tokens_held = doc.get("tokens_held")
        if not isinstance(tokens_held, list):
            raise validation_failed("bad tokens_held")
        state.tokens_held = {_doc_token(token) for token in tokens_held}

        token_events = doc.get("token_events")
        if not isinstance(token_events, list):
            raise validation_failed("bad token_events")
        state.token_events = [dict(event) for event in token_events]

        deployments = doc.get("deployments")
        if not isinstance(deployments, list):
            raise validation_failed("bad deployments")
        for entry in deployments:
            _doc_keys(entry, {"deployment_id", "team_id", "criticality", "windows",
                              "scans", "changes"})
            deployment_id = _doc_id(entry["deployment_id"])
            windows = v.validate_windows(entry["windows"])
            scans_raw = entry["scans"]
            if not isinstance(scans_raw, list):
                raise validation_failed("bad scans")
            scans = []
            for scan in scans_raw:
                _doc_keys(scan, {"day", "packages"})
                packages_raw = scan["packages"]
                if not isinstance(packages_raw, list):
                    raise validation_failed("bad scan packages")
                packages = []
                seen: set[str] = set()
                for one in packages_raw:
                    if not isinstance(one, dict) or not {"package", "version"} <= set(one) \
                            or not set(one) <= {"package", "version", "ecosystem"}:
                        raise validation_failed("bad object in import document")
                    ecosystem = v.validate_ecosystem(one.get("ecosystem"))
                    name = v.validate_package(one["package"])
                    version = v.validate_version_ecosystem(ecosystem, one["version"])
                    key = package_key(ecosystem, name)
                    if key in seen:
                        raise validation_failed("duplicate scan package")
                    seen.add(key)
                    packages.append({"ecosystem": ecosystem, "package": name,
                                     "version": version})
                scans.append({"day": _doc_int(scan, "day", 0), "packages": packages})
            changes_raw = entry["changes"]
            if not isinstance(changes_raw, list):
                raise validation_failed("bad changes")
            changes = [dict(change) for change in changes_raw]
            last = scans[-1] if scans else None
            record = {
                "deployment_id": deployment_id,
                "team_id": _doc_id(entry["team_id"]),
                "criticality": _doc_int(entry, "criticality", 1, 5),
                "windows": windows,
                "last_scan_day": last["day"] if last else None,
                "packages": {package_key(one["ecosystem"], one["package"]):
                              one["version"] for one in (last["packages"] if last else [])},
                "scans": scans,
                "changes": changes,
            }
            state.deployments[deployment_id] = record

        releases = doc.get("releases")
        if not isinstance(releases, list):
            raise validation_failed("bad releases")
        for entry in releases:
            if not isinstance(entry, dict) or not {"package", "version", "day"} <= set(entry) \
                    or not set(entry) <= {"package", "version", "day", "ecosystem"}:
                raise validation_failed("bad object in import document")
            ecosystem = v.validate_ecosystem(entry.get("ecosystem"))
            name = v.validate_package(entry["package"])
            version = v.validate_version_ecosystem(ecosystem, entry["version"])
            day = _doc_int(entry, "day", 0)
            key = package_key(ecosystem, name)
            state.releases.setdefault(key, set()).add(version)
            state.release_log.append({"ecosystem": ecosystem, "package": name,
                                      "version": version, "day": day})

        advisories = doc.get("advisories")
        if not isinstance(advisories, list):
            raise validation_failed("bad advisories")
        for entry in advisories:
            if not isinstance(entry, dict) or not {"advisory_id", "package", "ranges",
                                                    "severity", "likelihood",
                                                    "published_day", "exploited_day"} <= set(entry) \
                    or not set(entry) <= {"advisory_id", "package", "ranges", "severity",
                                          "likelihood", "published_day", "exploited_day",
                                          "ecosystem"}:
                raise validation_failed("bad object in import document")
            advisory_id = _doc_id(entry["advisory_id"])
            ecosystem = v.validate_ecosystem(entry.get("ecosystem"))
            record = {
                "advisory_id": advisory_id,
                "ecosystem": ecosystem,
                "package": v.validate_package(entry["package"]),
                "ranges": v.validate_ranges(entry["ranges"], ecosystem),
                "severity": _doc_int(entry, "severity", 0, 100),
                "likelihood": _doc_int(entry, "likelihood", 0, 1000),
                "published_day": _doc_int(entry, "published_day", 0),
                "exploited_day": (None if entry["exploited_day"] is None
                                  else _doc_int(entry, "exploited_day", 0)),
            }
            state.advisories[advisory_id] = record
            state.by_package.setdefault(package_key(ecosystem, record["package"]),
                                        []).append(advisory_id)

        exposures = doc.get("exposures")
        if not isinstance(exposures, list):
            raise validation_failed("bad exposures")
        for entry in exposures:
            if not isinstance(entry, dict) or not {"deployment_id", "advisory_id", "package",
                                                    "version", "opened_day", "fix_by",
                                                    "closed_day"} <= set(entry) \
                    or not set(entry) <= {"deployment_id", "advisory_id", "package", "version",
                                          "opened_day", "fix_by", "closed_day",
                                          "ecosystem"}:
                raise validation_failed("bad object in import document")
            advisory = state.advisories.get(_doc_id(entry["advisory_id"]))
            if advisory is None:
                raise validation_failed("exposure for unknown advisory")
            record = {
                "deployment_id": _doc_id(entry["deployment_id"]),
                "advisory_id": _doc_id(entry["advisory_id"]),
                "ecosystem": advisory["ecosystem"],
                "package": advisory["package"],
                "version": v.validate_version_ecosystem(
                    advisory["ecosystem"], entry["version"]),
                "opened_day": _doc_int(entry, "opened_day", 0),
                "fix_by": _doc_int(entry, "fix_by", 0),
                "closed_day": (None if entry["closed_day"] is None
                               else _doc_int(entry, "closed_day", 0)),
            }
            state.exposure_log.append(record)
            if record["closed_day"] is None:
                state.open_exposures[(record["deployment_id"],
                                      record["advisory_id"])] = record
                state.open_by_deployment.setdefault(
                    record["deployment_id"], set()).add(record["advisory_id"])

        plans = doc.get("plans")
        if not isinstance(plans, list):
            raise validation_failed("bad plans")
        for entry in plans:
            _doc_keys(entry, {"day", "slots", "upgrades"})
            upgrades_raw = entry["upgrades"]
            if not isinstance(upgrades_raw, list):
                raise validation_failed("bad plan upgrades")
            upgrades = []
            for upgrade in upgrades_raw:
                if not isinstance(upgrade, dict) or not {"deployment_id", "package", "version"} <= set(upgrade) \
                        or not set(upgrade) <= {"deployment_id", "ecosystem", "package", "version"}:
                    raise validation_failed("bad object in import document")
                ecosystem = v.validate_ecosystem(upgrade.get("ecosystem"))
                upgrades.append({"deployment_id": _doc_id(upgrade["deployment_id"]),
                                 "ecosystem": ecosystem,
                                 "package": v.validate_package(upgrade["package"]),
                                 "version": v.validate_version_ecosystem(
                                     ecosystem, upgrade["version"])})
            day = _doc_int(entry, "day", 0)
            state.plans[day] = {"day": day,
                                "slots": _doc_int(entry, "slots", 0, 1000),
                                "upgrades": upgrades}

        yanks_raw = doc.get("yanks", [])
        if not isinstance(yanks_raw, list):
            raise validation_failed("bad yanks")
        for entry in yanks_raw:
            if not isinstance(entry, list) or len(entry) != 2:
                raise validation_failed("bad yanks")
            pkg, version = entry
            if not isinstance(pkg, str) or not isinstance(version, str):
                raise validation_failed("bad yank entry")
            state.yanks.add((pkg, version))

        freezes_raw = doc.get("freezes", [])
        if not isinstance(freezes_raw, list):
            raise validation_failed("bad freezes")
        for entry in freezes_raw:
            if not isinstance(entry, list) or len(entry) != 3:
                raise validation_failed("bad freeze entry")
            state.freezes.setdefault(entry[0], []).append((entry[1], entry[2]))

        idem = doc.get("idempotency")
        if not isinstance(idem, list):
            raise validation_failed("bad idempotency")
        for entry in idem:
            _doc_keys(entry, {"caller", "key", "path", "body", "status", "response"})
            caller = _doc_str(entry["caller"])
            key = _doc_str(entry["key"])
            status = _doc_int(entry, "status", 100, 599)
            state.idempotency.setdefault(caller, {})[key] = {
                "path": _doc_str(entry["path"]),
                "body": _normalise_idem_body(entry["body"]),
                "status": status,
                "response": entry["response"],
            }

        state.rebuild_token_map()
        return state


# ---- document field helpers ----------------------------------------------------------

def _doc_keys(entry, allowed: set) -> None:
    if not isinstance(entry, dict) or set(entry) != allowed:
        raise validation_failed("bad object in import document")


def _doc_int(entry: dict, name: str, low: int | None = None,
             high: int | None = None) -> int:
    value = entry.get(name)
    if not v.is_int(value):
        raise validation_failed(f"bad {name} in import document")
    if low is not None and value < low:
        raise validation_failed(f"bad {name} in import document")
    if high is not None and value > high:
        raise validation_failed(f"bad {name} in import document")
    return value


def _doc_str(value) -> str:
    if not isinstance(value, str):
        raise validation_failed("bad string in import document")
    return value


def _doc_id(value) -> str:
    return v.validate_id(value, "id")


def _doc_token(value) -> str:
    if not isinstance(value, str) or not value:
        raise validation_failed("bad token in import document")
    return value


def _normalise_idem_body(value):
    """Fill in `ecosystem: plain` where a Stage 1 idempotency body omitted it.

    Stage 1 requests carry no ecosystem; Stage 2 normalises every package entry
    to one. Filling the default on import keeps a retry of a pre-export request
    matching its stored record, so its response is repeated exactly (stage 2,
    Upgrades). Stage 2 documents already carry the field, so this is a no-op
    for them.
    """
    if isinstance(value, dict):
        out = {key: _normalise_idem_body(item) for key, item in value.items()}
        if "package" in out and "ecosystem" not in out:
            out["ecosystem"] = "plain"
        return out
    if isinstance(value, list):
        return [_normalise_idem_body(item) for item in value]
    return value


# ---- applying journalled events ------------------------------------------------------

def apply_idem(state: State, idem: dict) -> None:
    """Record one completed idempotent response."""
    state.idempotency.setdefault(idem["caller"], {})[idem["key"]] = {
        "path": idem["path"],
        "body": idem["body"],
        "status": idem["status"],
        "response": idem["response"],
    }


def _open_exposure(state: State, deployment_id: str, advisory: dict,
                   version: str, day: int) -> None:
    entry = {
        "deployment_id": deployment_id,
        "advisory_id": advisory["advisory_id"],
        "ecosystem": advisory["ecosystem"],
        "package": advisory["package"],
        "version": version,
        "opened_day": day,
        "fix_by": fix_by(day, advisory["severity"]),
        "closed_day": None,
    }
    state.exposure_log.append(entry)
    state.open_exposures[(deployment_id, advisory["advisory_id"])] = entry
    state.open_by_deployment.setdefault(deployment_id, set()).add(advisory["advisory_id"])


def _recompute_exposures(state: State, deployment_id: str, day: int) -> None:
    deployment = state.deployments[deployment_id]
    holding: dict = {}
    for key, version in deployment["packages"].items():
        ecosystem, _name = key.split("/", 1)
        for advisory_id in state.by_package.get(key, ()):
            advisory = state.advisories[advisory_id]
            if inside(version, advisory["ranges"], advisory["ecosystem"]):
                holding[advisory_id] = (key, version)

    open_here = state.open_by_deployment.get(deployment_id, set())
    for advisory_id in list(open_here):
        if advisory_id not in holding:
            entry = state.open_exposures.pop((deployment_id, advisory_id), None)
            if entry is not None:
                entry["closed_day"] = day
            open_here.discard(advisory_id)
    if not open_here:
        state.open_by_deployment.pop(deployment_id, None)

    for advisory_id, (key, version) in holding.items():
        entry = state.open_exposures.get((deployment_id, advisory_id))
        if entry is not None:
            entry["version"] = version
        else:
            advisory = state.advisories[advisory_id]
            _open_exposure(state, deployment_id, advisory, version, day)


def apply_event(state: State, event: dict) -> None:
    """Apply one mutation deterministically (used live and on journal replay)."""
    kind = event["type"]
    day = event["day"]
    if day > state.highest_day:
        state.highest_day = day

    if kind == "release":
        key = package_key(event["ecosystem"], event["package"])
        state.releases.setdefault(key, set()).add(event["version"])
        state.release_log.append({"ecosystem": event["ecosystem"],
                                  "package": event["package"],
                                  "version": event["version"], "day": day})
        state.closing_cache.clear()

    elif kind == "advisory":
        key = package_key(event["ecosystem"], event["package"])
        advisory = {
            "advisory_id": event["advisory_id"],
            "ecosystem": event["ecosystem"],
            "package": event["package"],
            "ranges": [dict(one) for one in event["ranges"]],
            "severity": event["severity"],
            "likelihood": event["likelihood"],
            "published_day": day,
            "exploited_day": None,
        }
        state.advisories[advisory["advisory_id"]] = advisory
        state.by_package.setdefault(key, []).append(advisory["advisory_id"])
        for deployment_id, deployment in state.deployments.items():
            running = deployment["packages"].get(key)
            if running is not None and inside(running, advisory["ranges"],
                                               advisory["ecosystem"]):
                _open_exposure(state, deployment_id, advisory, running, day)

    elif kind == "exploited":
        state.advisories[event["advisory_id"]]["exploited_day"] = day

    elif kind == "scan":
        deployment = state.deployments[event["deployment_id"]]
        packages = {}
        for one in event["packages"]:
            key = package_key(one["ecosystem"], one["package"])
            packages[key] = one["version"]
        deployment["packages"] = packages
        deployment["last_scan_day"] = day
        deployment["scans"].append({"day": day,
                                    "packages": [dict(one) for one in event["packages"]]})
        _recompute_exposures(state, event["deployment_id"], day)

    elif kind == "change":
        deployment = state.deployments[event["deployment_id"]]
        change = {"day": day}
        if "criticality" in event:
            deployment["criticality"] = event["criticality"]
            change["criticality"] = event["criticality"]
        if "windows" in event:
            deployment["windows"] = list(event["windows"])
            change["windows"] = list(event["windows"])
        deployment["changes"].append(change)

    elif kind == "token":
        target = event["target"]
        if "role" in target:
            state.roles[target["role"]] = event["new_token"]
        else:
            state.teams[target["team_id"]] = event["new_token"]
        state.tokens_held.add(event["new_token"])
        state.token_events.append({"target": dict(target),
                                   "token": event["new_token"], "day": day})
        state.rebuild_token_map()

    elif kind == "plan":
        state.plans[day] = {"day": day, "slots": event["slots"],
                            "upgrades": [dict(one) for one in event["upgrades"]]}

    elif kind == "yank":
        state.yanks.add((event["package_key"], event["version"]))
        state.closing_cache.clear()

    elif kind == "freeze":
        state.freezes.setdefault(event["deployment_id"], []).append(
            (event["from"], event["until"]))

    else:  # pragma: no cover - a corrupt journal is not a normal path
        raise ValueError(f"unknown event type: {kind!r}")


# ---- the service ---------------------------------------------------------------------

class Service:
    """The Exposure core. Construct once per process; methods are thread-safe."""

    def __init__(self, data_dir: str | None = None):
        if data_dir is None:
            data_dir = (os.environ.get("EXPOSURE_DATA_DIR")
                        or os.environ.get("DATA_DIR")
                        or "/data")
        try:
            self._journal = Journal(data_dir)
        except OSError:
            fallback = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    os.pardir, "data")
            self._journal = Journal(fallback)
        self._lock = threading.RLock()
        self.s = self._load()
        if self._journal.journal_bytes() > 0:
            self._journal.compact(self.s.to_document())

    # ---- lifecycle ----------------------------------------------------------------

    def _load(self) -> State:
        try:
            snapshot = self._journal.read_snapshot()
        except (OSError, ValueError):
            snapshot = None
        state = State()
        if snapshot is not None:
            try:
                state = State.from_document(snapshot)
            except ApiError:
                state = State()
        for record in self._journal.read_wal():
            seq = record.get("seq")
            if not v.is_int(seq) or seq <= state.seq:
                continue
            event = record.get("event")
            idem = record.get("idem")
            if event is not None:
                apply_event(state, event)
            if idem is not None:
                apply_idem(state, idem)
            state.seq = seq
        state.rebuild_token_map()
        return state

    def _replace_state(self, state: State) -> None:
        """Install a whole new state durably, superseding the current journal."""
        state.seq = self.s.seq + 1
        state.rebuild_token_map()
        self._journal.write_snapshot(state.to_document())
        try:
            self._journal.reset_wal()
        except OSError:
            pass  # the snapshot's seq makes leftover journal records harmless
        self.s = state

    def _commit(self, event: dict | None, idem: dict | None) -> None:
        """Journal one mutation (and/or idempotency record), then apply it."""
        seq = self.s.seq + 1
        self._journal.append({"seq": seq, "event": event, "idem": idem})
        self.s.seq = seq
        if event is not None:
            apply_event(self.s, event)
        if idem is not None:
            apply_idem(self.s, idem)
        if self._journal.journal_bytes() > COMPACT_BYTES:
            self._journal.compact(self.s.to_document())

    # ---- helpers ------------------------------------------------------------------

    def _auth(self, token, allowed: set | None) -> Caller:
        caller = self.s.token_map.get(token) if isinstance(token, str) else None
        if caller is None:
            raise unauthenticated()
        if allowed is not None and caller.kind not in allowed:
            raise forbidden()
        return caller

    @staticmethod
    def _require_key(key) -> str:
        if not isinstance(key, str) or not 1 <= len(key) <= 200:
            raise validation_failed("Idempotency-Key must be 1 to 200 characters")
        return key

    def _idem_lookup(self, caller: Caller, key: str, path: str, body):
        records = self.s.idempotency.get(caller.identity)
        if not records:
            return None
        record = records.get(key)
        if record is None:
            return None
        if record["path"] != path or v.canonical(record["body"]) != v.canonical(body):
            raise ApiError(409, "idempotency_key_reuse")
        return record["status"], record["response"]

    @staticmethod
    def _idem_record(caller: Caller, key: str, path: str, body,
                     status: int, response) -> dict:
        return {"caller": caller.identity, "key": key, "path": path,
                "body": body, "status": status, "response": response}

    def _refuse(self, caller: Caller, key: str, path: str, body,
                status: int, code: str, message: str | None = None):
        error = {"error": {"code": code, "message": message or code}}
        self._commit(None, self._idem_record(caller, key, path, body, status, error))
        raise ApiError(status, code, message)

    def _deployment_view(self, record: dict) -> dict:
        packages = [{"ecosystem": key.split("/", 1)[0],
                     "package": key.split("/", 1)[1],
                     "version": version}
                    for key, version in sorted(record["packages"].items())]
        return {
            "deployment_id": record["deployment_id"],
            "team_id": record["team_id"],
            "criticality": record["criticality"],
            "windows": list(record["windows"]),
            "packages": packages,
            "last_scan_day": record["last_scan_day"],
        }

    @staticmethod
    def _advisory_view(record: dict) -> dict:
        return {
            "advisory_id": record["advisory_id"],
            "ecosystem": record["ecosystem"],
            "package": record["package"],
            "ranges": [dict(one) for one in record["ranges"]],
            "severity": record["severity"],
            "likelihood": record["likelihood"],
            "published_day": record["published_day"],
            "exploited_day": record["exploited_day"],
        }

    def _exposure_view(self, entry: dict) -> dict:
        advisory = self.s.advisories[entry["advisory_id"]]
        return {
            "deployment_id": entry["deployment_id"],
            "advisory_id": entry["advisory_id"],
            "ecosystem": entry["ecosystem"],
            "package": entry["package"],
            "version": entry["version"],
            "opened_day": entry["opened_day"],
            "fix_by": entry["fix_by"],
            "exploited": advisory["exploited_day"] is not None,
            "overdue": self.s.highest_day > entry["fix_by"],
        }

    def _weight(self, deployment: dict, advisory: dict, entry: dict, day: int) -> int:
        exploited = (advisory["exploited_day"] is not None
                     and advisory["exploited_day"] <= day)
        late = day > entry["fix_by"]
        return (deployment["criticality"] * advisory["severity"]
                * (10 if exploited else 1) * (5 if late else 1))

    def _packages_view(self, record: dict) -> list[dict]:
        return [{"ecosystem": key.split("/", 1)[0],
                 "package": key.split("/", 1)[1],
                 "version": version}
                for key, version in sorted(record["packages"].items())]

    # ---- health / state transfer --------------------------------------------------

    def health(self) -> dict:
        return {"status": "ok"}

    def reset(self, body) -> None:
        data = v.reset_body(body)
        with self._lock:
            state = State()
            state.teams = {entry["team_id"]: entry["token"] for entry in data["teams"]}
            state.roles = dict(data["roles"])
            state.tokens_held = set(data["tokens"])
            for entry in data["deployments"]:
                state.deployments[entry["deployment_id"]] = {
                    "deployment_id": entry["deployment_id"],
                    "team_id": entry["team_id"],
                    "criticality": entry["criticality"],
                    "windows": list(entry["windows"]),
                    "last_scan_day": None,
                    "packages": {},
                    "scans": [],
                    "changes": [],
                }
            self._replace_state(state)

    def export_state(self) -> dict:
        with self._lock:
            return self.s.to_document()

    def import_state(self, document) -> None:
        state = State.from_document(document)
        with self._lock:
            self._replace_state(state)

    # ---- reads --------------------------------------------------------------------

    def get_deployment(self, token, deployment_id) -> dict:
        with self._lock:
            caller = self._auth(token, {"team", "ops"})
            record = self.s.deployments.get(deployment_id)
            if record is None:
                raise not_found()
            if caller.kind == "team" and record["team_id"] != caller.team_id:
                raise not_found()
            return {"deployment": self._deployment_view(record)}

    def get_advisory(self, token, advisory_id) -> dict:
        with self._lock:
            self._auth(token, {"ops"})
            record = self.s.advisories.get(advisory_id)
            if record is None:
                raise not_found()
            return {"advisory": self._advisory_view(record)}

    def summary(self, token) -> dict:
        with self._lock:
            self._auth(token, {"ops"})
            day = self.s.highest_day
            open_count = len(self.s.open_exposures)
            overdue = 0
            exploited_open = 0
            risk = 0
            for entry in self.s.open_exposures.values():
                advisory = self.s.advisories[entry["advisory_id"]]
                deployment = self.s.deployments[entry["deployment_id"]]
                is_exploited = advisory["exploited_day"] is not None
                is_overdue = day > entry["fix_by"]
                overdue += 1 if is_overdue else 0
                exploited_open += 1 if is_exploited else 0
                risk += self._weight(deployment, advisory, entry, day)
            return {"day": day, "open_exposures": open_count, "overdue": overdue,
                    "exploited_open": exploited_open, "risk": risk}

    def list_exposures(self, token, deployment_id=None, ecosystem=None,
                      limit=None, after=None) -> dict:
        with self._lock:
            caller = self._auth(token, {"team", "ops"})
            if ecosystem == "":
                ecosystem = None
            if ecosystem is not None and ecosystem not in V.ECOSYSTEMS:
                raise validation_failed(f"unknown ecosystem: {ecosystem!r}")
            limit_value = _parse_limit(limit)
            after_key = _parse_after(after)
            if deployment_id is not None:
                record = self.s.deployments.get(deployment_id)
                if record is None:
                    raise not_found()
                if caller.kind == "team" and record["team_id"] != caller.team_id:
                    raise not_found()
            rows = []
            for (dep, advisory_id), entry in self.s.open_exposures.items():
                if deployment_id is not None and dep != deployment_id:
                    continue
                if ecosystem is not None and entry["ecosystem"] != ecosystem:
                    continue
                if caller.kind == "team":
                    record = self.s.deployments.get(dep)
                    if record is None or record["team_id"] != caller.team_id:
                        continue
                rows.append((dep, advisory_id, entry))
            rows.sort(key=lambda row: (row[0], row[1]))
            if after_key is not None:
                rows = [row for row in rows if (row[0], row[1]) > after_key]
            page = rows[:limit_value]
            return {"exposures": [self._exposure_view(entry) for _, _, entry in page],
                    "has_more": len(rows) > len(page)}

    # ---- writes -------------------------------------------------------------------

    def release(self, token, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"feed"})
            data = v.release_body(body)
            key = self._require_key(idempotency_key)
            path = "/releases"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            if data["day"] < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            eco, package, version, day = data["ecosystem"], data["package"], data["version"], data["day"]
            pkg = package_key(eco, package)
            if any(same_version(eco, version, one) for one in self.s.releases.get(pkg, ())):
                self._refuse(caller, key, path, data, 409, "already_released")
            response = {"release": {"ecosystem": eco, "package": package,
                                    "version": version, "day": day}}
            event = {"type": "release", "ecosystem": eco, "package": package,
                     "version": version, "day": day}
            self._commit(event, self._idem_record(caller, key, path, data, 201, response))
            return 201, response

    def create_advisory(self, token, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"feed"})
            data = v.advisory_body(body)
            key = self._require_key(idempotency_key)
            path = "/advisories"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            if data["day"] < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            advisory_id = data["advisory_id"]
            if advisory_id in self.s.advisories:
                self._refuse(caller, key, path, data, 409, "already_exists")
            day = data["day"]
            view = self._advisory_view({
                "advisory_id": advisory_id,
                "ecosystem": data["ecosystem"],
                "package": data["package"],
                "ranges": [dict(one) for one in data["ranges"]],
                "severity": data["severity"],
                "likelihood": data["likelihood"],
                "published_day": day,
                "exploited_day": None,
            })
            response = {"advisory": view}
            event = {"type": "advisory", "advisory_id": advisory_id,
                     "ecosystem": data["ecosystem"], "package": data["package"],
                     "ranges": [dict(one) for one in data["ranges"]],
                     "severity": data["severity"], "likelihood": data["likelihood"],
                     "day": day}
            self._commit(event, self._idem_record(caller, key, path, data, 201, response))
            return 201, response

    def flag_exploited(self, token, advisory_id, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"feed"})
            advisory = self.s.advisories.get(advisory_id)
            if advisory is None:
                raise not_found()
            data = v.exploited_body(body)
            key = self._require_key(idempotency_key)
            path = f"/advisories/{advisory_id}/exploited"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            if data["day"] < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            if advisory["exploited_day"] is not None:
                self._refuse(caller, key, path, data, 409, "already_exploited")
            day = data["day"]
            view = self._advisory_view(advisory)
            view["exploited_day"] = day
            response = {"advisory": view}
            event = {"type": "exploited", "advisory_id": advisory_id, "day": day}
            self._commit(event, self._idem_record(caller, key, path, data, 200, response))
            return 200, response

    def scan(self, token, deployment_id, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"scanner"})
            deployment = self.s.deployments.get(deployment_id)
            if deployment is None:
                raise not_found()
            data = v.scan_body(body)
            key = self._require_key(idempotency_key)
            path = f"/deployments/{deployment_id}/scans"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            if data["day"] < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            for entry in data["packages"]:
                pkg = package_key(entry["ecosystem"], entry["package"])
                if not any(same_version(entry["ecosystem"], entry["version"], one)
                           for one in self.s.releases.get(pkg, ())):
                    self._refuse(caller, key, path, data, 409, "unknown_release")
            day = data["day"]
            packages = sorted(data["packages"], key=lambda e: package_key(e["ecosystem"], e["package"]))
            response = {"deployment": {
                "deployment_id": deployment["deployment_id"],
                "team_id": deployment["team_id"],
                "criticality": deployment["criticality"],
                "windows": list(deployment["windows"]),
                "packages": [{"ecosystem": e["ecosystem"], "package": e["package"],
                              "version": e["version"]} for e in packages],
                "last_scan_day": day,
            }}
            event = {"type": "scan", "deployment_id": deployment_id, "day": day,
                     "packages": [dict(one) for one in packages]}
            self._commit(event, self._idem_record(caller, key, path, data, 200, response))
            return 200, response

    def change_deployment(self, token, deployment_id, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"ops"})
            deployment = self.s.deployments.get(deployment_id)
            if deployment is None:
                raise not_found()
            data = v.change_body(body)
            key = self._require_key(idempotency_key)
            path = f"/deployments/{deployment_id}/changes"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            if data["day"] < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            criticality = data.get("criticality", deployment["criticality"])
            windows = data.get("windows", deployment["windows"])
            response = {"deployment": {
                "deployment_id": deployment["deployment_id"],
                "team_id": deployment["team_id"],
                "criticality": criticality,
                "windows": list(windows),
                "packages": self._packages_view(deployment),
                "last_scan_day": deployment["last_scan_day"],
            }}
            event = {"type": "change", "deployment_id": deployment_id, "day": data["day"]}
            if "criticality" in data:
                event["criticality"] = data["criticality"]
            if "windows" in data:
                event["windows"] = list(data["windows"])
            self._commit(event, self._idem_record(caller, key, path, data, 200, response))
            return 200, response

    def rotate_token(self, token, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"ops"})
            data = v.token_body(body)
            key = self._require_key(idempotency_key)
            path = "/tokens"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            if data["day"] < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            if "role" in data:
                role = data["role"]
                if data["token"] in self.s.tokens_held:
                    self._refuse(caller, key, path, data, 409, "token_taken")
                target = {"role": role}
                response = {"token": {"role": role, "day": data["day"]}}
            else:
                team_id = data["team_id"]
                if team_id not in self.s.teams:
                    self._refuse(caller, key, path, data, 404, "not_found")
                if data["token"] in self.s.tokens_held:
                    self._refuse(caller, key, path, data, 409, "token_taken")
                target = {"team_id": team_id}
                response = {"token": {"team_id": team_id, "day": data["day"]}}
            event = {"type": "token", "target": target,
                     "new_token": data["token"], "day": data["day"]}
            self._commit(event, self._idem_record(caller, key, path, data, 200, response))
            return 200, response

    def create_plan(self, token, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"ops"})
            data = v.plan_body(body)
            key = self._require_key(idempotency_key)
            path = "/plans"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            day, slots = data["day"], data["slots"]
            if day < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            if day in self.s.plans:
                self._refuse(caller, key, path, data, 409, "already_planned")
            upgrades = self._select_upgrades(day, slots)
            response = {"plan": {"day": day, "slots": slots,
                                 "upgrades": [dict(one) for one in upgrades]}}
            event = {"type": "plan", "day": day, "slots": slots,
                     "upgrades": [dict(one) for one in upgrades]}
            self._commit(event, self._idem_record(caller, key, path, data, 201, response))
            return 201, response

    def yank(self, token, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"feed"})
            data = v.yank_body(body)
            key = self._require_key(idempotency_key)
            path = "/yanks"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            if data["day"] < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            eco, package, version, day = data["ecosystem"], data["package"], data["version"], data["day"]
            pkg = package_key(eco, package)
            target = None
            for one in self.s.releases.get(pkg, ()):
                if same_version(eco, version, one):
                    target = one
                    break
            if target is None:
                self._refuse(caller, key, path, data, 409, "unknown_release")
            if (pkg, target) in self.s.yanks:
                self._refuse(caller, key, path, data, 409, "already_yanked")
            response = {"yank": {"ecosystem": eco, "package": package,
                                 "version": target, "day": day}}
            event = {"type": "yank", "package_key": pkg, "version": target, "day": day}
            self._commit(event, self._idem_record(caller, key, path, data, 200, response))
            return 200, response

    def freeze(self, token, body, idempotency_key):
        with self._lock:
            caller = self._auth(token, {"team", "ops"})
            data = v.freeze_body(body)
            key = self._require_key(idempotency_key)
            path = "/freezes"
            replay = self._idem_lookup(caller, key, path, data)
            if replay is not None:
                return replay
            if data["day"] < self.s.highest_day:
                self._refuse(caller, key, path, data, 409, "stale_time")
            record = self.s.deployments.get(data["deployment_id"])
            if record is None:
                raise not_found()
            if caller.kind == "team" and record["team_id"] != caller.team_id:
                raise not_found()
            response = {"freeze": {"deployment_id": data["deployment_id"],
                                   "from": data["from"], "until": data["until"],
                                   "day": data["day"]}}
            event = {"type": "freeze", "deployment_id": data["deployment_id"],
                     "from": data["from"], "until": data["until"], "day": data["day"]}
            self._commit(event, self._idem_record(caller, key, path, data, 201, response))
            return 201, response

    # ---- plan helpers -------------------------------------------------------------

    def _closing_versions(self, advisory_id: str) -> list[tuple[tuple, str]]:
        """Released, un-yanked versions that close `advisory_id`, oldest first (cached)."""
        cache = self.s.closing_cache
        cached = cache.get(advisory_id)
        if cached is not None:
            return cached
        advisory = self.s.advisories[advisory_id]
        eco = advisory["ecosystem"]
        key = package_key(eco, advisory["package"])
        versions = sorted(self.s.releases.get(key, ()),
                          key=lambda one: V.order(eco, one))
        closing = []
        for version in versions:
            if (key, version) in self.s.yanks:
                continue
            if not inside(version, advisory["ranges"], eco):
                closing.append((V.order(eco, version), version))
        cache[advisory_id] = closing
        return closing

    def _closest_closer(self, advisory_id: str, running: str) -> str | None:
        closing = self._closing_versions(advisory_id)
        run_key = V.order(self.s.advisories[advisory_id]["ecosystem"], running)
        for key, version in closing:
            if key > run_key:
                return version
        return None

    def _frozen(self, deployment_id: str, day: int) -> bool:
        return any(start <= day <= until
                   for start, until in self.s.freezes.get(deployment_id, ()))

    def _upgrade_slot_cost(self, upgrades: list[dict]) -> int:
        """How many of the stage-2 slot rules the given upgrades take."""
        groups = {(u["ecosystem"], u["package"], V.order(u["ecosystem"], u["version"]))
                  for u in upgrades if u["ecosystem"] != "plain"}
        plain = sum(1 for u in upgrades if u["ecosystem"] == "plain")
        return len(groups) + plain

    def _select_upgrades(self, day: int, slots: int) -> list[dict]:
        """The stage-2 starting policy of spec section 14."""
        if slots <= 0:
            return []
        candidates = []
        for (deployment_id, advisory_id), entry in self.s.open_exposures.items():
            deployment = self.s.deployments[deployment_id]
            if day % 7 not in deployment["windows"]:
                continue
            if self._frozen(deployment_id, day):
                continue
            advisory = self.s.advisories[advisory_id]
            key = package_key(advisory["ecosystem"], advisory["package"])
            running = deployment["packages"].get(key)
            if running is None:
                continue
            if self._closest_closer(advisory_id, running) is None:
                continue
            weight = self._weight(deployment, advisory, entry, day)
            candidates.append((-weight, deployment_id, advisory_id))
        candidates.sort()
        upgrades: list[dict] = []
        done: set = set()
        used = 0
        for _, deployment_id, advisory_id in candidates:
            if used >= slots:
                break
            advisory = self.s.advisories[advisory_id]
            key = package_key(advisory["ecosystem"], advisory["package"])
            pair = (deployment_id, key)
            if pair in done:
                continue
            entry = self.s.open_exposures[(deployment_id, advisory_id)]
            target = self._closest_closer(advisory_id, entry["version"])
            if target is None:
                continue
            upgrade = {"deployment_id": deployment_id,
                       "ecosystem": advisory["ecosystem"],
                       "package": advisory["package"],
                       "version": target}
            cost = self._upgrade_slot_cost(upgrades + [upgrade]) - self._upgrade_slot_cost(upgrades)
            if used + cost > slots:
                continue
            upgrades.append(upgrade)
            done.add(pair)
            used = self._upgrade_slot_cost(upgrades)
        return upgrades


# ---- query helpers -------------------------------------------------------------------

def _parse_limit(limit) -> int:
    if limit is None:
        return 100
    if isinstance(limit, bool):
        raise validation_failed("limit must be an integer")
    if isinstance(limit, int):
        value = limit
    elif isinstance(limit, str):
        if not v.INT_RE.fullmatch(limit):
            raise validation_failed("limit must be an integer")
        value = int(limit)
    else:
        raise validation_failed("limit must be an integer")
    if not 1 <= value <= 500:
        raise validation_failed("limit must be between 1 and 500")
    return value


def _parse_after(after) -> tuple[str, str] | None:
    if after is None:
        return None
    if not isinstance(after, str):
        raise validation_failed("after must be two ids joined by /")
    parts = after.split("/")
    if len(parts) != 2:
        raise validation_failed("after must be two ids joined by /")
    if not v.ID_RE.fullmatch(parts[0]) or not v.ID_RE.fullmatch(parts[1]):
        raise validation_failed("after must be two ids joined by /")
    return parts[0], parts[1]
