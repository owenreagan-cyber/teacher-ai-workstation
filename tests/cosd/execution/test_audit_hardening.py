"""P1-S1 F-05 / N-5: task lifecycle audit coverage, and audit as best effort after commit.

Required tests 9 and 10.
"""
from __future__ import annotations

import contextlib
import io
import unittest

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hardening_support import HardeningTest

from cos.audit import verify
from cos.config import load_config
from cosd.monitor import runtime_snapshot

LIFECYCLE_KINDS = {
    "cosd_task_created",
    "cosd_task_cancelled",
    "cosd_task_retried",
    "cosd_task_claimed",
    "cosd_task_completed",
    "cosd_task_failed",
}

# ids and states only
ALLOWED_FIELDS = {
    "seq", "ts", "kind", "prev", "hash",
    "task_id", "attempt_id", "attempt_number", "worker_id", "previous_state", "new_state", "state",
}


class AuditCoverageTests(HardeningTest):
    """Required test 10."""

    SECRETS = ("sk-SECRET-VALUE-123", "private-title-xyz", "private-desc-xyz", "private-payload-xyz", "private-reason-xyz")

    def _run_lifecycle(self) -> dict[str, str]:
        self.add_handler("boom", lambda p, c: (_ for _ in ()).throw(ValueError("private-payload-xyz")), retryable=False)
        ok_task, _ = self.registry.create_task(
            kind="noop", title="private-title-xyz", description="private-desc-xyz",
            payload={"token": "sk-SECRET-VALUE-123", "note": "private-payload-xyz"},
        )
        self.assertTrue(self.engine.execute_task(ok_task["id"])["ok"])
        bad_task, _ = self.registry.create_task(kind="boom", title="b", payload={"token": "sk-SECRET-VALUE-123"})
        self.assertFalse(self.engine.execute_task(bad_task["id"])["ok"])
        self.registry.retry_task(bad_task["id"])
        self.registry.cancel_task(bad_task["id"], reason="private-reason-xyz")
        return {"ok": ok_task["id"], "bad": bad_task["id"]}

    def test_create_cancel_retry_claim_complete_fail_are_all_audited(self):
        ids = self._run_lifecycle()
        records = self.audit_records()
        kinds = {r["kind"] for r in records}
        self.assertTrue(LIFECYCLE_KINDS <= kinds, f"missing: {LIFECYCLE_KINDS - kinds}")
        by_kind = {}
        for r in records:
            by_kind.setdefault(r["kind"], []).append(r)
        self.assertEqual({r["task_id"] for r in by_kind["cosd_task_created"]}, set(ids.values()))
        self.assertEqual([r["task_id"] for r in by_kind["cosd_task_completed"]], [ids["ok"]])
        self.assertEqual([r["task_id"] for r in by_kind["cosd_task_failed"]], [ids["bad"]])
        self.assertEqual([r["task_id"] for r in by_kind["cosd_task_retried"]], [ids["bad"]])
        self.assertEqual([r["task_id"] for r in by_kind["cosd_task_cancelled"]], [ids["bad"]])

    def test_the_chain_verifies_through_the_library_and_the_cli(self):
        self._run_lifecycle()
        result = verify(self.audit_path)
        self.assertEqual(result.status, "ok", result.message)
        self.assertGreaterEqual(result.records, 8)

        from cos.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["audit", "verify"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("OK", out.getvalue())

    def test_entries_carry_ids_and_states_only(self):
        self._run_lifecycle()
        text = self.audit_path.read_text(encoding="utf-8")
        for secret in self.SECRETS:
            self.assertNotIn(secret, text)
        for rec in self.audit_records():
            if rec["kind"] in LIFECYCLE_KINDS:
                self.assertLessEqual(set(rec), ALLOWED_FIELDS, rec)

    def test_a_reused_idempotent_create_is_not_audited_twice(self):
        self.registry.create_task(kind="noop", title="same", idempotency_key="k1")
        _, reused = self.registry.create_task(kind="noop", title="same", idempotency_key="k1")
        self.assertTrue(reused)
        self.assertEqual([r["kind"] for r in self.audit_records()].count("cosd_task_created"), 1)

    def test_a_rejected_transition_is_not_audited(self):
        tid = self.new_task("noop")
        self.engine.execute_task(tid)
        from cosd.tasks import TaskError

        with self.assertRaises(TaskError):
            self.registry.cancel_task(tid)  # already COMPLETED
        self.assertNotIn("cosd_task_cancelled", [r["kind"] for r in self.audit_records()])


class AuditDegradedTests(HardeningTest):
    """Required test 9: audit is best effort once the work has committed."""

    def _snapshot(self) -> dict:
        return runtime_snapshot(registry=self.registry, engine=self.engine, cfg=load_config(), state_base=self.state)

    def test_clean_state_is_not_degraded(self):
        self.assertIs(self._snapshot()["audit_degraded"], False)

    def test_audit_failure_changes_nothing_and_is_reported_until_a_write_succeeds(self):
        self.add_handler("boom", lambda p, c: (_ for _ in ()).throw(ValueError("x")), retryable=False)
        self.audit_path.mkdir()  # the audit log path is now unwritable (a directory)

        tid = self.new_task("noop")  # create is audited: must not raise
        out = self.engine.execute_task(tid)  # claim + complete are audited: result must be intact
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["status"], "completed")
        self.assertEqual(self.registry.get_task(tid)["state"], "COMPLETED")

        bad = self.new_task("boom", title="bad")
        failed = self.engine.execute_task(bad)  # fail is audited: result must be intact
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(self.task_state(bad), "FAILED")
        self.registry.retry_task(bad)
        self.registry.cancel_task(bad)
        self.assertEqual(self.task_state(bad), "CANCELLED")
        self.engine.queue.set_paused(True)
        self.engine.queue.set_paused(False)
        self.assertFalse(self.engine.queue.is_paused())

        self.assertIs(self._snapshot()["audit_degraded"], True)

        self.audit_path.rmdir()  # a later write succeeds...
        self.new_task("noop", title="later")
        self.assertIs(self._snapshot()["audit_degraded"], False)  # ...and clears the flag
        self.assertEqual(verify(self.audit_path).status, "ok")

    def test_the_task_is_committed_before_the_audit_is_attempted(self):
        from unittest import mock

        with mock.patch("cos.audit.AuditLog.append", side_effect=OSError("disk full")):
            tid = self.new_task("noop")
            out = self.engine.execute_task(tid)
        self.assertEqual(out["status"], "completed")
        self.assertEqual(self.task_state(tid), "COMPLETED")
        self.assertEqual(self.engine.list_attempts(tid)["attempts"][0]["state"], "COMPLETED")

    def test_degraded_flag_does_not_expose_the_error(self):
        self.audit_path.mkdir()
        self.new_task("noop")
        body = self._snapshot()
        self.assertIs(body["audit_degraded"], True)
        self.assertNotIn(str(self.state), repr(body["audit_degraded"]))


if __name__ == "__main__":
    unittest.main()
