"""Best-effort audit of task lifecycle events.

Audit is written *after* the state change has committed, so an audit failure must never change the
outcome the caller sees or raise into it. A failed write marks the trail degraded; the next
successful write clears that. Entries carry ids and states only: never a payload, title, reason,
result or error text.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from cos.audit import AuditLog

LOG = logging.getLogger("cosd")

AUDIT_FILENAME = "audit.jsonl"
# The audit runs after the task change has committed, so it only waits this long for the log's lock.
# On timeout the entry is skipped and the trail is marked degraded. Read at call time (patchable).
AUDIT_LOCK_TIMEOUT_S = 2.0
_STATE_SUBDIR = "cosd"  # tasks live at <state>/cosd/tasks.sqlite3; the audit log is at <state>/audit.jsonl


def audit_path_for_db(db_path: Path) -> Path:
    """The state directory's audit log for a task database at <state>/cosd/<file>."""
    parent = Path(db_path).parent
    root = parent.parent if parent.name == _STATE_SUBDIR else parent
    return root / AUDIT_FILENAME


class TaskAudit:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._degraded = False

    @property
    def degraded(self) -> bool:
        with self._lock:
            return self._degraded

    def record(self, kind: str, **fields) -> bool:
        """Append one audit entry. Never raises. Returns whether the entry was written."""
        try:
            AuditLog(self._path, lock_timeout=AUDIT_LOCK_TIMEOUT_S)(kind, **fields)
        except Exception as exc:  # noqa: BLE001 - audit trouble must not change a committed result
            with self._lock:
                self._degraded = True
            LOG.warning("task audit write failed (%s): %s", kind, type(exc).__name__)
            return False
        with self._lock:
            self._degraded = False
        return True
