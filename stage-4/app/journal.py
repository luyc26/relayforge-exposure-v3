"""Crash-safe on-disk storage for the Exposure service (spec section 2).

The service keeps its whole state in memory and makes every mutation durable before
it answers. Persistence is a JSON snapshot plus an append-only journal:

* a mutation appends one journal record, `fsync`s it, and only then changes memory;
* a restart loads the snapshot and replays journal records newer than its `seq`;
* `reset`/`import` write a fresh snapshot and truncate the journal atomically.

The `seq` on both the snapshot and each journal record makes the snapshot/journal
cutover idempotent: if the process dies between writing a snapshot and truncating
the journal, replay skips the records the snapshot already contains.
"""
from __future__ import annotations

import json
import os
import tempfile


class Journal:
    """A snapshot file and an append-only journal in one directory."""

    def __init__(self, directory: str):
        self.directory = os.path.abspath(directory)
        os.makedirs(self.directory, exist_ok=True)
        self.snapshot_path = os.path.join(self.directory, "snapshot.json")
        self.wal_path = os.path.join(self.directory, "wal.jsonl")
        self._wal = None

    # ---- reading -------------------------------------------------------------

    def read_snapshot(self) -> dict | None:
        """The last snapshot, or None when the directory is empty."""
        try:
            with open(self.snapshot_path, "rb") as handle:
                raw = handle.read()
        except FileNotFoundError:
            return None
        if not raw:
            return None
        return json.loads(raw.decode("utf-8"))

    def read_wal(self) -> list[dict]:
        """Every complete journal record, oldest first. A torn trailing line is dropped."""
        try:
            with open(self.wal_path, "rb") as handle:
                raw = handle.read()
        except FileNotFoundError:
            return []
        records: list[dict] = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                records.append(json.loads(line.decode("utf-8")))
            except (UnicodeDecodeError, ValueError):
                break  # a write torn by SIGKILL: everything before it is intact
        return records

    # ---- writing -------------------------------------------------------------

    def _open_wal(self):
        if self._wal is None:
            self._wal = open(self.wal_path, "ab")
        return self._wal

    def append(self, record: dict) -> None:
        """Append one record and force it to disk before returning."""
        handle = self._open_wal()
        data = (json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())

    def write_snapshot(self, document: dict) -> None:
        """Replace the snapshot atomically (write, fsync, rename, fsync directory)."""
        data = json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode()
        fd, tmp = tempfile.mkstemp(prefix=".snapshot-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.snapshot_path)
            self._fsync_directory()
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def reset_wal(self) -> None:
        """Truncate the journal and force the empty file to disk."""
        if self._wal is not None:
            self._wal.close()
            self._wal = None
        with open(self.wal_path, "wb") as handle:
            handle.flush()
            os.fsync(handle.fileno())
        self._fsync_directory()

    def replace(self, document: dict) -> None:
        """Install `document` as the whole state: snapshot first, then truncate."""
        self.write_snapshot(document)
        self.reset_wal()

    def journal_bytes(self) -> int:
        """The current journal size, used to decide when to compact."""
        try:
            return os.path.getsize(self.wal_path)
        except OSError:
            return 0

    def compact(self, document: dict) -> None:
        """Fold the journal into a snapshot (same sequence as `replace`)."""
        self.replace(document)

    def close(self) -> None:
        if self._wal is not None:
            self._wal.close()
            self._wal = None

    def _fsync_directory(self) -> None:
        try:
            fd = os.open(self.directory, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
