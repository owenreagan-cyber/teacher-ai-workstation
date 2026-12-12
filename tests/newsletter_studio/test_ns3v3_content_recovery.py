#!/usr/bin/env python3
"""NS3-V.3 page-body UNKNOWN recovery tests.

The first live Stage C page write was applied but Canvas sanitized the stored
HTML (injected global CSS, stripped unsupported CSS, course-scoped file URLs).
The page is semantically identical. These tests prove read-only recovery accepts
only semantic equality and blocks real content changes.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tests.newsletter_studio.test_ns3t_live_transport import (  # noqa: E402
    COURSE,
    NOW,
    NS3TBase,
    WORK,
)
from scripts.newsletter_studio.publishing import week9_recovery as recovery  # noqa: E402

PAGE_ID = "798083"
BEFORE = "<p>placeholder</p>"
PAYLOAD = (
    '<div style="opacity:0.75;-webkit-text-size-adjust:100%;">'
    '<h1>Week 9</h1><p>Approved family instructions.</p></div>'
)
TITLE = "Q2W9 - December 14–18, 2026"
SLUG = "q2w9-december-14-18-2026"


def seed_unknown_page_ledger(out: Path) -> Path:
    ledger_root = out / "ledger-content"
    ledger_root.mkdir(parents=True, exist_ok=True)
    entry = {
        "at": "2026-12-12T21:27:56.564148+00:00",
        "descriptorId": "page:Homeroom",
        "errorCode": "READBACK_MISMATCH",
        "scope": "PAGE_BODY_UPDATE",
        "status": "UNKNOWN",
        "writeAttempted": True,
    }
    (ledger_root / "ledger.json").write_text(json.dumps({
        "artifactIdentity": "artifact-test",
        "entries": {"page:Homeroom": entry},
        "manifestSha256": "a" * 64,
        "releaseId": "q2w9-content",
    }, indent=2))
    previous = "0" * 64
    lines = []
    for item in (
        {"at": "2026-12-12T21:27:54.401682+00:00", "descriptorId": "page:Homeroom",
         "scope": "PAGE_BODY_UPDATE", "status": "STARTED"},
        entry,
    ):
        chained = {
            "prev": previous, "entry": item,
            "hash": hashlib.sha256((previous + json.dumps(item, sort_keys=True)).encode()).hexdigest(),
        }
        previous = chained["hash"]
        lines.append(json.dumps(chained, sort_keys=True))
    (ledger_root / "audit.jsonl").write_text("\n".join(lines) + "\n")
    return ledger_root


class PageRecoveryBase(NS3TBase):
    def setUp(self) -> None:
        super().setUp()
        self.out = self.tmp / "page-recovery"
        self.ledger_root = seed_unknown_page_ledger(self.out)
        self.page = self.server.state.pages[COURSE][PAGE_ID]
        self.page["body"] = BEFORE

    def set_page_body(self, body: str):
        self.page["body"] = body

    def reconcile(self):
        return recovery.reconcile_unknown_page(
            self.client,
            descriptor_id="page:Homeroom",
            course_id=COURSE,
            page_id=PAGE_ID,
            payload=PAYLOAD,
            before_sha256=hashlib.sha256(BEFORE.encode()).hexdigest(),
            expected_title=TITLE,
            expected_slug=SLUG,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            now=NOW,
        )

    def content_target(self):
        return {
            "kind": "page",
            "pageId": PAGE_ID,
            "payload": PAYLOAD,
            "payloadSha256": hashlib.sha256(PAYLOAD.encode()).hexdigest(),
            "beforeSha256": hashlib.sha256(BEFORE.encode()).hexdigest(),
            "title": TITLE,
            "slug": SLUG,
        }


class TestPageRecovery(PageRecoveryBase):
    def test_unchanged_page_is_not_applied(self):
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_NOT_APPLIED)
        self.assertTrue(report["allowedToProceed"])

    def test_canvas_sanitized_page_is_already_satisfied(self):
        self.set_page_body(
            '<link rel="stylesheet" href="https://instructure-uploads.s3.amazonaws.com/canvas_global_app.css">'
            + PAYLOAD.replace("opacity:0.75;", "").replace("-webkit-text-size-adjust:100%;", "")
        )
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_ALREADY_SATISFIED)
        self.assertTrue(report["allowedToProceed"])

    def test_real_content_change_blocks(self):
        self.set_page_body("<h1>Week 9</h1><p>Different instructions.</p>")
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_BLOCKED)
        self.assertFalse(report["allowedToProceed"])
        self.assertIn("PAGE_CONTENT_CONFLICT", report["canvas"]["errors"])

    def test_assert_requires_the_exact_page_target(self):
        self.set_page_body(PAYLOAD)
        self.reconcile()
        approved = recovery.assert_recovery_allows_proceed(
            self.client,
            descriptor_id="page:Homeroom",
            course_id=COURSE,
            intended_path=f"page:{PAGE_ID}",
            expected_root_id=None,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            content_target=self.content_target(),
        )
        self.assertEqual(approved["decision"], recovery.DECISION_ALREADY_SATISFIED)
        mismatched = self.content_target()
        mismatched["payloadSha256"] = "0" * 64
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.client,
                descriptor_id="page:Homeroom",
                course_id=COURSE,
                intended_path=f"page:{PAGE_ID}",
                expected_root_id=None,
                ledger_root=self.ledger_root,
                out_dir=self.out,
                content_target=mismatched,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_RECORD_INVALID")

    def test_assert_rejects_a_changed_page_after_reconciliation(self):
        self.set_page_body(PAYLOAD)
        self.reconcile()
        self.set_page_body("<p>Someone edited it again.</p>")
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.client,
                descriptor_id="page:Homeroom",
                course_id=COURSE,
                intended_path=f"page:{PAGE_ID}",
                expected_root_id=None,
                ledger_root=self.ledger_root,
                out_dir=self.out,
                content_target=self.content_target(),
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_STATE_CHANGED")


def seed_unknown_assignment_ledger(out: Path) -> Path:
    ledger_root = out / "ledger-content"
    ledger_root.mkdir(parents=True, exist_ok=True)
    entry = {
        "at": "2026-12-12T21:35:22.739387+00:00",
        "descriptorId": "assignment:ela-spelling-65",
        "errorCode": "READBACK_MISMATCH",
        "scope": "ASSIGNMENT_CREATE",
        "status": "UNKNOWN",
        "writeAttempted": True,
    }
    (ledger_root / "ledger.json").write_text(json.dumps({
        "artifactIdentity": "artifact-test",
        "entries": {"assignment:ela-spelling-65": entry},
        "manifestSha256": "a" * 64,
        "releaseId": "q2w9-content",
    }, indent=2))
    previous = "0" * 64
    lines = []
    for item in (
        {"at": "2026-12-12T21:35:19.960338+00:00", "descriptorId": "assignment:ela-spelling-65",
         "scope": "ASSIGNMENT_CREATE", "status": "STARTED"},
        entry,
    ):
        chained = {
            "prev": previous, "entry": item,
            "hash": hashlib.sha256((previous + json.dumps(item, sort_keys=True)).encode()).hexdigest(),
        }
        previous = chained["hash"]
        lines.append(json.dumps(chained, sort_keys=True))
    (ledger_root / "audit.jsonl").write_text("\n".join(lines) + "\n")
    return ledger_root


class TestAssignmentRecovery(NS3TBase):
    def setUp(self) -> None:
        super().setUp()
        self.out = self.tmp / "assignment-recovery"
        self.ledger_root = seed_unknown_assignment_ledger(self.out)
        self.settings = self.assignment_settings()
        self.description = self.settings["description"]

    def seed_assignment(self, *, description=None):
        self.server.state.assignments[COURSE] = [{
            "id": 9999,
            "name": self.settings["title"],
            "description": self.description if description is None else description,
            "assignment_group_id": 60321,
            "points_possible": 100.0,
            "grading_type": "percent",
            "submission_types": ["on_paper"],
            "due_at": self.settings["dueAt"],
            "published": True,
            "omit_from_final_grade": False,
        }]

    def reconcile(self):
        return recovery.reconcile_unknown_assignment(
            self.client,
            descriptor_id="assignment:ela-spelling-65",
            course_id=COURSE,
            settings=self.settings,
            description=self.description,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            now=NOW,
        )

    def content_target(self):
        return {
            "kind": "assignment",
            "title": self.settings["title"],
            "settings": self.settings,
            "description": self.description,
            "settingsSha256": hashlib.sha256(json.dumps(
                self.settings, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode()).hexdigest(),
            "descriptionSha256": hashlib.sha256(self.description.encode()).hexdigest(),
        }

    def test_absent_assignment_is_not_applied(self):
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_NOT_APPLIED)
        self.assertTrue(report["allowedToProceed"])

    def test_canvas_description_injection_is_already_satisfied(self):
        injected = (
            '<link rel="stylesheet" href="https://instructure-uploads.s3.amazonaws.com/canvas_global_app.css">'
            + self.description
            + '<script src="https://instructure-uploads.s3.amazonaws.com/canvas_global_app.js"></script>'
        )
        self.seed_assignment(description=injected)
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_ALREADY_SATISFIED)
        self.assertTrue(report["allowedToProceed"])

    def test_real_description_change_blocks(self):
        self.seed_assignment(description="<p>Different instructions.</p>")
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_BLOCKED)
        self.assertIn("ASSIGNMENT_CONTENT_CONFLICT", report["canvas"]["errors"])

    def test_assert_requires_the_exact_assignment_target(self):
        self.seed_assignment()
        self.reconcile()
        approved = recovery.assert_recovery_allows_proceed(
            self.client,
            descriptor_id="assignment:ela-spelling-65",
            course_id=COURSE,
            intended_path=f"assignment:{self.settings['title']}",
            expected_root_id=None,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            content_target=self.content_target(),
        )
        self.assertEqual(approved["decision"], recovery.DECISION_ALREADY_SATISFIED)


def seed_unknown_front_page_ledger(out: Path) -> Path:
    ledger_root = out / "ledger-content"
    ledger_root.mkdir(parents=True, exist_ok=True)
    entry = {
        "at": "2026-12-12T21:35:18.647810+00:00",
        "descriptorId": "frontpage:Math",
        "errorCode": "READBACK_MISMATCH",
        "scope": "FRONT_PAGE_SELECTION",
        "status": "UNKNOWN",
        "writeAttempted": True,
    }
    (ledger_root / "ledger.json").write_text(json.dumps({
        "artifactIdentity": "artifact-test",
        "entries": {"frontpage:Math": entry},
        "manifestSha256": "a" * 64,
        "releaseId": "q2w9-content",
    }, indent=2))
    previous = "0" * 64
    lines = []
    for item in (
        {"at": "2026-12-12T21:35:17.013538+00:00", "descriptorId": "frontpage:Math",
         "scope": "FRONT_PAGE_SELECTION", "status": "STARTED"},
        entry,
    ):
        chained = {
            "prev": previous, "entry": item,
            "hash": hashlib.sha256((previous + json.dumps(item, sort_keys=True)).encode()).hexdigest(),
        }
        previous = chained["hash"]
        lines.append(json.dumps(chained, sort_keys=True))
    (ledger_root / "audit.jsonl").write_text("\n".join(lines) + "\n")
    return ledger_root


class TestFrontPageRecovery(NS3TBase):
    def setUp(self) -> None:
        super().setUp()
        self.out = self.tmp / "front-page-recovery"
        self.ledger_root = seed_unknown_front_page_ledger(self.out)

    def reconcile(self):
        return recovery.reconcile_unknown_front_page(
            self.client,
            descriptor_id="frontpage:Math",
            course_id=COURSE,
            page_id=PAGE_ID,
            previous_front_page_id="798081",
            ledger_root=self.ledger_root,
            out_dir=self.out,
            now=NOW,
        )

    def test_unchanged_front_page_is_not_applied(self):
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_NOT_APPLIED)
        self.assertTrue(report["allowedToProceed"])

    def test_selected_front_page_is_already_satisfied(self):
        self.server.state.front_pages[COURSE] = PAGE_ID
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_ALREADY_SATISFIED)
        approved = recovery.assert_recovery_allows_proceed(
            self.client,
            descriptor_id="frontpage:Math",
            course_id=COURSE,
            intended_path=f"front_page:{COURSE}",
            expected_root_id=None,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            content_target={
                "kind": "front_page",
                "pageId": PAGE_ID,
                "previousFrontPageId": "798081",
            },
        )
        self.assertEqual(approved["decision"], recovery.DECISION_ALREADY_SATISFIED)

    def test_a_different_front_page_blocks(self):
        self.server.state.seed_page(
            COURSE, "798099", slug="other-page", title="Other Page",
            body="<p>other</p>", front_page=True,
        )
        self.server.state.front_pages[COURSE] = "798099"
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_BLOCKED)
        self.assertIn("FRONT_PAGE_CONTENT_CONFLICT", report["canvas"]["errors"])


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(TestPageRecovery))
    suite.addTests(loader.loadTestsFromTestCase(TestAssignmentRecovery))
    suite.addTests(loader.loadTestsFromTestCase(TestFrontPageRecovery))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
