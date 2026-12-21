"""Shared fixtures for the P1-S1 execution-hardening tests.

Everything runs against a temporary COS_STATE_DIR (see tests/cosd/support.py). No network, no
subprocess, no real daemon: the engine is driven in-process with purpose-built handlers.
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests" / "cosd"))
from support import CosdStateTest  # noqa: E402

from cosd.execution.dispatcher import HandlerSpec  # noqa: E402
from cosd.execution.engine import ExecutionEngine  # noqa: E402


class HardeningTest(CosdStateTest):
    def setUp(self):
        super().setUp()
        self.engine = ExecutionEngine.open(self.state)
        self.registry = self.engine.registry
        self.db = self.registry.db
        self.worker = self.engine.worker
        self.audit_path = self.state / "audit.jsonl"

    # -- handlers -------------------------------------------------------------------------
    def add_handler(
        self,
        kind: str,
        fn: Callable[..., dict],
        *,
        timeout_s: float = 5.0,
        max_attempts: int = 3,
        retryable: bool = True,
        policy: str = "safe_replay",
    ) -> HandlerSpec:
        spec = HandlerSpec(kind, timeout_s, max_attempts, policy, retryable, {}, fn)
        self.engine.handlers._handlers[kind] = spec
        return spec

    # -- task helpers ---------------------------------------------------------------------
    def new_task(self, kind: str = "noop", **kw: Any) -> str:
        task, _ = self.registry.create_task(kind=kind, title=kw.pop("title", "t"), **kw)
        return task["id"]

    def claim(self, task_id: str, worker_id: str | None = None) -> dict[str, Any]:
        return self.engine.queue.claim_task(task_id, worker_id=worker_id)

    def task_state(self, task_id: str) -> str:
        return self.registry.get_task(task_id)["state"]

    def event_types(self, task_id: str) -> list[str]:
        return [e["event_type"] for e in self.registry.get_task_history(task_id)["events"]]

    def attempt_row(self, attempt_id: int):
        return self.db.query_one("SELECT * FROM execution_attempts WHERE id = ?", (attempt_id,))

    def lease_row(self, lease_id: str):
        return self.db.query_one("SELECT * FROM worker_leases WHERE lease_id = ?", (lease_id,))

    def expire_lease(self, lease_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE worker_leases SET expires_at = ? WHERE lease_id = ?",
                ("2000-01-01T00:00:00.000+00:00", lease_id),
            )

    def snapshot(self, task_id: str) -> dict[str, Any]:
        """Everything a stray late write could change for one task."""
        task = self.registry.get_task(task_id)
        attempts = [
            dict(r)
            for r in self.db.query_all(
                "SELECT * FROM execution_attempts WHERE task_id = ? ORDER BY id", (task_id,)
            )
        ]
        leases = [
            dict(r) for r in self.db.query_all("SELECT * FROM worker_leases WHERE task_id = ?", (task_id,))
        ]
        events = self.registry.get_task_history(task_id)["events"]
        return {"task": task, "attempts": attempts, "leases": leases, "events": events}

    def audit_records(self) -> list[dict[str, Any]]:
        if not self.audit_path.is_file():
            return []
        return [json.loads(line) for line in self.audit_path.read_text(encoding="utf-8").splitlines() if line]

    def run_in_thread(self, fn: Callable[[], Any]) -> tuple[threading.Thread, dict[str, Any]]:
        box: dict[str, Any] = {}

        def target() -> None:
            try:
                box["value"] = fn()
            except BaseException as exc:  # noqa: BLE001 - surfaced to the test
                box["error"] = exc

        t = threading.Thread(target=target, daemon=True)
        t.start()
        return t, box
