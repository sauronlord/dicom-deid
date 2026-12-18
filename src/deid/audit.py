"""Tamper-evident audit log for de-identification runs.

Each record is one JSON line. Every record stores the SHA-256 of the record
body and the hash of the previous record, so changing, reordering or deleting
any record breaks the chain. ``verify_log`` recomputes the chain.

Records hold file hashes, action counts and file names as given. They never
hold identifier values.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

GENESIS = "0" * 64


def _canonical(body: dict) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _last_record(path: Path) -> dict | None:
    if not path.exists():
        return None
    last = None
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                last = json.loads(line)
    return last


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        last = _last_record(self.path)
        self._seq = 0 if last is None else last["seq"] + 1
        self._prev = GENESIS if last is None else last["hash"]

    def record(self, event: str, **fields) -> dict:
        body = {
            "seq": self._seq,
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": event,
            **fields,
            "prev": self._prev,
        }
        digest = hashlib.sha256(_canonical(body)).hexdigest()
        entry = {**body, "hash": digest}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        self._seq += 1
        self._prev = digest
        return entry


def verify_log(path: Path) -> tuple[bool, list[str]]:
    """Recompute the hash chain. Returns (ok, list of problems)."""
    problems: list[str] = []
    prev = GENESIS
    expected_seq = 0
    with Path(path).open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            entry = json.loads(line)
            stored_hash = entry.pop("hash", None)
            if entry.get("seq") != expected_seq:
                problems.append(f"line {line_no}: sequence {entry.get('seq')} expected {expected_seq}")
            if entry.get("prev") != prev:
                problems.append(f"line {line_no}: previous-hash link broken")
            if hashlib.sha256(_canonical(entry)).hexdigest() != stored_hash:
                problems.append(f"line {line_no}: record body does not match its hash")
            prev = stored_hash
            expected_seq += 1
    return (not problems, problems)
