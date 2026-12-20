"""Exposures over time (spec stage 4): amendable advisories, late scans and known reads.

Rows are worked out moment by moment from what the service has stored: requests
ordered by day, same day by acceptance sequence. A read at `as_of` replays every
request whose day is at most `as_of`; a read with `known` also drops requests
accepted after the first acceptance of a day greater than `known`.
"""
from __future__ import annotations

from . import versions as V

INF = 1 << 62


def pkg(ecosystem: str, name: str) -> str:
    return f"{ecosystem}/{name}"


def order(ecosystem: str, text: str) -> tuple:
    return V.order(ecosystem, text)


def inside(ecosystem: str, version: str, ranges: list) -> bool:
    at = order(ecosystem, version)
    for one in ranges:
        introduced, fixed = one["introduced"], one["fixed"]
        if introduced is not None and at < order(ecosystem, introduced):
            continue
        if fixed is not None and at >= order(ecosystem, fixed):
            continue
        return True
    return False


class Replay:
    """One replay of the recorded requests up to a day (and optionally a cutoff)."""

    def __init__(self, state, as_of: int, cutoff: int | None = None):
        self.s = state
        self.as_of = as_of
        self.cutoff = INF if cutoff is None else cutoff
        self.running: dict = {}
        self.tops: dict = {}
        self.adv: dict = {}          # advisory -> [ranges, severity, active]
        self.held: dict = {}         # (deployment, advisory) -> record
        self.made: list = []
        self.events: list = []
        self._gather()
        self._play()

    # ---- gathering -------------------------------------------------------------------

    def _keep(self, day: int, seq: int) -> bool:
        return day <= self.as_of and seq < self.cutoff

    def _gather(self) -> None:
        events = self.events
        for deployment_id, record in self.s.deployments.items():
            for scan in record["scans"]:
                day, seq = scan["day"], scan.get("seq", 0)
                if self._keep(day, seq):
                    events.append((day, seq, 0, "scan", deployment_id, scan["packages"]))
        for advisory_id, record in self.s.advisories.items():
            for revision in record.get("revisions", ()):
                day, seq = revision["day"], revision.get("seq", 0)
                if self._keep(day, seq):
                    events.append((day, seq, 1, "revise", advisory_id,
                                   revision["ranges"], revision["severity"]))
            withdrawn = record.get("withdrawn")
            if withdrawn and self._keep(withdrawn["day"], withdrawn.get("seq", 0)):
                events.append((withdrawn["day"], withdrawn.get("seq", 0), 2,
                               "withdraw", advisory_id))
        events.sort(key=lambda event: (event[0], event[1], event[2]))

    def _requires(self, key: str, version: str) -> list:
        ecosystem = key.split("/", 1)[0]
        for made, wanted in self.s.requires.get(key, {}).items():
            if V.same(ecosystem, made, version):
                return wanted
        return []

    def _tops(self, running: dict) -> dict:
        edges = {key: [dep for dep, _ in
                       ((pkg(key.split("/", 1)[0], one["package"]), one["range"])
                        for one in self._requires(key, version))
                       if dep in running]
                 for key, version in running.items()}
        required = {dep for found in edges.values() for dep in found}
        via: dict = {key: set() for key in running}
        for top in sorted(set(running) - required):
            seen, stack = set(), [top]
            while stack:
                key = stack.pop()
                if key not in seen:
                    seen.add(key)
                    via[key].add(top.split("/", 1)[1])
                    stack.extend(edges[key])
        return {key: sorted(names) for key, names in via.items()}

    # ---- playing ---------------------------------------------------------------------

    def _play(self) -> None:
        for day, seq, _, kind, *payload in self.events:
            if kind == "scan":
                deployment_id, packages = payload
                running = {pkg(one["ecosystem"], one["package"]): one["version"]
                           for one in packages}
                self.running[deployment_id] = running
                self.tops[deployment_id] = self._tops(running)
                check = {advisory_id for key in running
                         for advisory_id in self.s.by_package.get(key, ())}
                check |= {advisory_id for (deployment, advisory_id) in self.held
                          if deployment == deployment_id}
                for advisory_id in sorted(check):
                    self._moment(day, deployment_id, advisory_id)
            elif kind == "revise":
                advisory_id, ranges, severity = payload
                record = self.s.advisories[advisory_id]
                self.adv[advisory_id] = [ranges, severity, True]
                key = pkg(record["ecosystem"], record["package"])
                for deployment_id, running in self.running.items():
                    if key in running:
                        self._moment(day, deployment_id, advisory_id)
                for (deployment_id, held_id) in [pair for pair in self.held
                                                  if pair[1] == advisory_id]:
                    self._moment(day, deployment_id, held_id)
            else:  # withdraw
                advisory_id = payload[0]
                record = self.s.advisories[advisory_id]
                if advisory_id in self.adv:
                    self.adv[advisory_id][2] = False
                key = pkg(record["ecosystem"], record["package"])
                for deployment_id, running in self.running.items():
                    if key in running:
                        self._moment(day, deployment_id, advisory_id)
                for (deployment_id, held_id) in [pair for pair in self.held
                                                  if pair[1] == advisory_id]:
                    self._moment(day, deployment_id, held_id)

    def _moment(self, day: int, deployment_id: str, advisory_id: str) -> None:
        running = self.running.get(deployment_id, {})
        record = self.s.advisories[advisory_id]
        key = pkg(record["ecosystem"], record["package"])
        version = running.get(key)
        found = self.adv.get(advisory_id)
        covered = (found is not None and found[2] and version is not None
                   and inside(record["ecosystem"], version, found[0]))
        entry = self.held.get((deployment_id, advisory_id))
        if not covered:
            if entry is not None:
                entry["closed"] = day
                del self.held[(deployment_id, advisory_id)]
            return
        if entry is None:
            entry = {"deployment_id": deployment_id, "advisory_id": advisory_id,
                     "ecosystem": record["ecosystem"], "package": record["package"],
                     "opened_day": day, "closed": None, "changes": []}
            self.held[(deployment_id, advisory_id)] = entry
            self.made.append(entry)
        via = self.tops.get(deployment_id, {}).get(key, [])
        change = [day, version, via]
        changes = entry["changes"]
        if changes and changes[-1][0] == day:
            changes.pop()
        if not changes or changes[-1][1:] != change[1:]:
            changes.append(change)

    # ---- what a read shows -------------------------------------------------------------

    def accepted_until(self, deployment_id: str, advisory_id: str) -> int | None:
        best = None
        for one in self.s.acceptances:
            if one["deployment_id"] != deployment_id or one["advisory_id"] != advisory_id:
                continue
            if one.get("seq", 0) >= self.cutoff:
                continue
            if one["from"] <= self.as_of <= one["until"]:
                best = one["until"] if best is None else max(best, one["until"])
        return best

    def severity(self, advisory_id: str) -> int:
        found = self.adv.get(advisory_id)
        if found is not None:
            return found[1]
        record = self.s.advisories[advisory_id]
        return record["severity"]

    def exploited(self, advisory_id: str) -> bool:
        record = self.s.advisories[advisory_id]
        since = record.get("exploited_day")
        if since is None:
            return False
        if record.get("exploited_seq", 0) >= self.cutoff:
            return False
        return since <= self.as_of

    def criticality(self, deployment_id: str) -> int:
        record = self.s.deployments[deployment_id]
        rows = record.get("settings") or [(0, record["criticality"],
                                           record["windows"])]
        chosen = rows[0]
        for row in rows:
            if row[0] <= self.as_of:
                chosen = row
        return chosen[1]

    def summary(self) -> dict:
        rows = self.rows()
        risk = 0
        for row in rows:
            if row["accepted_until"] is not None:
                continue
            risk += (self.criticality(row["deployment_id"])
                     * self.severity(row["advisory_id"])
                     * (10 if row["exploited"] else 1)
                     * (5 if row["overdue"] else 1))
        return {"day": self.as_of, "open_exposures": len(rows),
                "overdue": sum(1 for row in rows if row["overdue"]),
                "exploited_open": sum(1 for row in rows if row["exploited"]),
                "risk": risk}

    def rows(self) -> list[dict]:
        rows = []
        for entry in self.made:
            if entry["opened_day"] > self.as_of:
                continue
            if entry["closed"] is not None and entry["closed"] <= self.as_of:
                continue
            changes = [one for one in entry["changes"] if one[0] <= self.as_of]
            if not changes:
                continue
            _, version, via = changes[-1]
            advisory = self.s.advisories[entry["advisory_id"]]
            severity = self.severity(entry["advisory_id"])
            due = entry["opened_day"] + _band(severity)
            until = self.accepted_until(entry["deployment_id"], entry["advisory_id"])
            rows.append({
                "deployment_id": entry["deployment_id"],
                "advisory_id": entry["advisory_id"],
                "ecosystem": entry["ecosystem"], "package": entry["package"],
                "version": version, "opened_day": entry["opened_day"],
                "fix_by": due,
                "exploited": self.exploited(entry["advisory_id"]),
                "overdue": self.as_of > due and until is None,
                "via": list(via), "accepted_until": until,
            })
        rows.sort(key=lambda row: (row["deployment_id"], row["advisory_id"]))
        return rows


def _band(severity: int) -> int:
    for floor, days in ((90, 7), (70, 30), (40, 90), (0, 180)):
        if severity >= floor:
            return days
    return 180


def rows(state, as_of: int, cutoff: int | None = None) -> list[dict]:
    return Replay(state, as_of, cutoff).rows()
