#!/usr/bin/env python3
"""NS3-V.3 Stage C content runner tests.

These tests drive the manifest-driven content runner against the isolated fake
Canvas HTTP server. They prove pages are backed up before mutation, assignments
and announcements are reconciled without duplicates, past-due announcements are
blocked rather than posted immediately, and Front Page changes require the
frozen before-state.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tests.newsletter_studio.test_ns3t_live_transport import (  # noqa: E402
    NOW,
    NS3TBase,
    WORK,
)
from scripts.newsletter_studio.publishing import (  # noqa: E402
    release_scope as scope_module,
    week9_artifact,
    week9_content_runner as content,
    week9_live_release as release,
    week9_recovery as recovery,
)
from scripts.newsletter_studio.publishing.models import sha_payload, sha_text  # noqa: E402

COURSE = 26404
PAGE_ID = "798083"
FRONT_PAGE = "798081"
# Far future on purpose: the content runner compares the schedule against real
# wall-clock time, so a near-future literal silently turns into a past date and
# breaks these tests. Keep it beyond any plausible run date.
FUTURE = "2030-12-13T13:00:00Z"
PAST = "2026-12-12T11:00:00Z"


class ContentRunnerBase(NS3TBase):
    def setUp(self) -> None:
        super().setUp()
        self.out = self.tmp / "content-out"
        self.out.mkdir()
        self.page_body = "<h1>Q2W9 Week 9</h1><p>Approved content.</p>"
        self.page_file = self.out / "page-math.html"
        self.page_file.write_text(self.page_body, encoding="utf-8")
        self.future_file = self.out / "ann-future.html"
        self.future_file.write_text("<h2>Future</h2><p>Scheduled.</p>", encoding="utf-8")
        self.past_file = self.out / "ann-past.html"
        self.past_file.write_text("<h2>Past</h2><p>Missed.</p>", encoding="utf-8")
        self.settings = {
            "courseId": COURSE,
            "title": "Saxon Math 5: Lesson 60",
            "assignmentGroupId": 60321,
            "assignmentGroup": "Math 5",
            "pointsPossible": 100,
            "gradingType": "percent",
            "submissionTypes": ["on_paper"],
            "dueAt": "2026-12-15T04:59:00Z",
            "published": True,
            "omitFromFinalGrade": False,
            "description": "<p>Lesson 60 practice.</p>",
        }
        self.manifest_path = self.out / "frozen-content.json"

    def write_manifest(self, *, include_past=True, descriptors=None):
        entries = [
            {
                "descriptorId": "page:Math",
                "scope": "PAGE_BODY_UPDATE",
                "courseId": COURSE,
                "payloadFile": self.page_file.name,
                "payloadSha256": sha_text(self.page_body),
                "target": {
                    "pageId": PAGE_ID,
                    "slug": "q2w9-december-14-18-2026",
                    "title": "Q2W9 - December 14–18, 2026",
                    "published": True,
                    "frontPage": False,
                    "beforeSha256": sha_text("<p>placeholder</p>"),
                },
            },
            {
                "descriptorId": "assignment:math-lesson-60",
                "scope": "ASSIGNMENT_CREATE",
                "courseId": COURSE,
                "payloadSha256": sha_payload(self.settings),
                "target": {
                    "title": self.settings["title"],
                    "assignmentGroupId": self.settings["assignmentGroupId"],
                    "assignmentGroup": self.settings["assignmentGroup"],
                    "settingsSha256": sha_payload(self.settings),
                    "settings": self.settings,
                },
            },
            {
                "descriptorId": "announcement:create:future",
                "scope": "ANNOUNCEMENT_CREATE",
                "courseId": COURSE,
                "payloadFile": self.future_file.name,
                "payloadSha256": sha_text(self.future_file.read_text(encoding="utf-8")),
                "scheduleUtc": FUTURE,
                "target": {
                    "title": "Future Announcement",
                    "messageSha256": sha_text(self.future_file.read_text(encoding="utf-8")),
                    "published": True,
                    "scheduleUtc": FUTURE,
                },
            },
            {
                "descriptorId": "frontpage:Math",
                "scope": "FRONT_PAGE_SELECTION",
                "courseId": COURSE,
                "payloadSha256": sha_payload({"descriptorId": "frontpage:Math"}),
                "target": {
                    "pageId": PAGE_ID,
                    "slug": "q2w9-december-14-18-2026",
                    "title": "Q2W9 - December 14–18, 2026",
                    "previousFrontPageId": FRONT_PAGE,
                },
            },
        ]
        if include_past:
            entries.insert(3, {
                "descriptorId": "announcement:create:past",
                "scope": "ANNOUNCEMENT_CREATE",
                "courseId": COURSE,
                "payloadFile": self.past_file.name,
                "payloadSha256": sha_text(self.past_file.read_text(encoding="utf-8")),
                "scheduleUtc": PAST,
                "target": {
                    "title": "Past Announcement",
                    "messageSha256": sha_text(self.past_file.read_text(encoding="utf-8")),
                    "published": True,
                    "scheduleUtc": PAST,
                },
            })
        document = {
            "schemaVersion": 1,
            "week": "Q2W9",
            "stage": "content",
            "releaseEpoch": 1,
            "recoveryEvidenceSha256": None,
            "supersedes": [],
            "descriptors": descriptors if descriptors is not None else entries,
        }
        self.manifest_path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        return document

    def activation(self, document):
        operations, _plan = content.build_operations(self.manifest_path, document)
        return self.fake_activation(
            stage=scope_module.CONTENT,
            descriptor_ids=[op.descriptorId for op in operations],
            course_ids={COURSE},
        )

    def write_document(self, document):
        self.manifest_path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        return document

    def seed_unknown_page_ledger(self):
        ledger_root = self.out / "ledger-content"
        ledger_root.mkdir(parents=True, exist_ok=True)
        entry = {
            "at": "2026-12-12T21:27:56.564148+00:00",
            "descriptorId": "page:Math",
            "errorCode": "READBACK_MISMATCH",
            "scope": "PAGE_BODY_UPDATE",
            "status": "UNKNOWN",
            "writeAttempted": True,
        }
        (ledger_root / "ledger.json").write_text(json.dumps({
            "artifactIdentity": "artifact-test",
            "entries": {"page:Math": entry},
            "manifestSha256": "a" * 64,
            "releaseId": "q2w9-content",
        }, indent=2))
        previous = "0" * 64
        lines = []
        for item in (
            {"at": "2026-12-12T21:27:54.401682+00:00", "descriptorId": "page:Math",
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

    def epoch_two_document_with_recovery(self):
        document = self.write_manifest(include_past=False)
        ledger_root = self.seed_unknown_page_ledger()
        report = recovery.reconcile_unknown_page(
            self.client,
            descriptor_id="page:Math",
            course_id=COURSE,
            page_id=PAGE_ID,
            payload=self.page_body,
            before_sha256=sha_text("<p>placeholder</p>"),
            expected_title="Q2W9 - December 14–18, 2026",
            expected_slug="q2w9-december-14-18-2026",
            ledger_root=ledger_root,
            out_dir=self.out,
            now=NOW,
        )
        document["releaseEpoch"] = 2
        document["recoveryDir"] = str(self.out)
        document["supersedes"] = [{
            "epoch": 1,
            "ledgerRoot": str(ledger_root),
            "descriptorId": "page:Math",
            "recoveryReportSha256": report["reportSha256"],
            "recoveryDecision": report["decision"],
            "originalLedgerSha256": report["ledger"]["ledgerSha256"],
            "revalidatedStateSha256": report["canvas"]["stateSha256"],
        }]
        document["recoveryEvidenceSha256"] = recovery.recovery_evidence_sha256(document["supersedes"])
        self.write_document(document)
        return document

    def run_runner(self, *, execute=True, document=None, allow_partial=True):
        document = document or self.write_manifest()
        activation = self.activation(document)
        with mock.patch.object(week9_artifact, "assert_activated", return_value=activation):
            return content.run_content_release(
                canvas=self.client,
                manifest_path=self.manifest_path,
                artifact_identity="artifact-test",
                out_dir=self.out,
                private_key_path=self.private,
                public_key_path=self.public,
                replay_authority_override=self.replay,
                clock=lambda: NOW,
                execute=execute,
                allow_partial=allow_partial,
            )


class TestContentPreflight(ContentRunnerBase):
    def test_preflight_backs_up_pages_and_blocks_the_past_schedule(self):
        result = self.run_runner(execute=False)
        self.assertEqual(result["verdict"], content.WARN)
        report = result["report"]
        self.assertEqual([item["descriptorId"] for item in report["blocked"]], ["announcement:create:past"])
        self.assertEqual(report["blocked"][0]["reason"], "SCHEDULE_IN_PAST")
        backups = report["backups"]
        self.assertIn("page:Math", backups["pages"])
        self.assertEqual(backups["pages"]["page:Math"]["bodySha256"], sha_text("<p>placeholder</p>"))
        backup_file = self.out / "backups" / backups["pages"]["page:Math"]["backupFile"]
        self.assertEqual(backup_file.read_text(encoding="utf-8"), "<p>placeholder</p>")
        self.assertEqual(backups["frontPages"][str(COURSE)]["pageId"], FRONT_PAGE)

    def test_page_target_requires_a_frozen_before_state(self):
        document = self.write_manifest(include_past=False)
        document["descriptors"][0]["target"].pop("beforeSha256")
        self.write_document(document)
        with self.assertRaises(content.ContentReleaseError) as ctx:
            self.run_runner(execute=False, document=document)
        self.assertEqual(ctx.exception.code, "MANIFEST_INVALID")

    def test_conflicting_front_page_blocks_the_whole_run(self):
        document = self.write_manifest(include_past=False)
        document["descriptors"][-1]["target"]["previousFrontPageId"] = "798999"
        self.manifest_path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        result = self.run_runner(execute=False, document=document)
        self.assertEqual(result["verdict"], content.FAIL)
        self.assertEqual(result["report"]["conflicts"][0]["reason"], "FRONT_PAGE_BEFORE_STATE_CHANGED")

    def test_payload_hash_mismatch_is_refused_before_any_read(self):
        document = self.write_manifest(include_past=False)
        document["descriptors"][0]["payloadSha256"] = "0" * 64
        self.manifest_path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        with self.assertRaises(content.ContentReleaseError) as ctx:
            content.build_operations(self.manifest_path, document)
        self.assertEqual(ctx.exception.code, "PAYLOAD_MISMATCH")
        self.assertEqual(self.server.state.requests, [])


class TestContentRecoveryValidation(ContentRunnerBase):
    def test_later_epoch_without_recovery_dir_is_rejected(self):
        document = self.write_manifest(include_past=False)
        document["releaseEpoch"] = 2
        document["supersedes"] = [{
            "epoch": 1,
            "descriptorId": "page:Math",
            "ledgerRoot": str(self.out / "ledger-content"),
            "recoveryReportSha256": "a" * 64,
            "recoveryDecision": recovery.DECISION_NOT_APPLIED,
            "originalLedgerSha256": "b" * 64,
            "revalidatedStateSha256": "c" * 64,
        }]
        document["recoveryEvidenceSha256"] = recovery.recovery_evidence_sha256(document["supersedes"])
        self.write_document(document)
        with self.assertRaises(content.ContentReleaseError) as ctx:
            self.run_runner(execute=False, document=document)
        self.assertEqual(ctx.exception.code, "RECOVERY_EVIDENCE_REQUIRED")
        self.assertEqual(self.server.state.requests, [])

    def test_later_epoch_with_valid_recovery_passes_preflight(self):
        document = self.epoch_two_document_with_recovery()
        result = self.run_runner(execute=False, document=document)
        self.assertIn(result["verdict"], (content.PASS, content.WARN))
        self.assertEqual(result["report"]["recoveryValidation"]["validated"], 1)
        self.assertEqual(result["report"]["conflicts"], [])

    def test_later_epoch_with_uncovered_unknown_is_rejected(self):
        document = self.epoch_two_document_with_recovery()
        document["supersedes"] = []
        document["recoveryEvidenceSha256"] = recovery.recovery_evidence_sha256([])
        self.write_document(document)
        with self.assertRaises(content.ContentReleaseError) as ctx:
            self.run_runner(execute=False, document=document)
        self.assertEqual(ctx.exception.code, "RECOVERY_EVIDENCE_REQUIRED")

    def test_later_epoch_with_doctored_report_hash_is_rejected(self):
        document = self.epoch_two_document_with_recovery()
        document["supersedes"][0]["recoveryReportSha256"] = "0" * 64
        document["recoveryEvidenceSha256"] = recovery.recovery_evidence_sha256(document["supersedes"])
        self.write_document(document)
        with self.assertRaises(content.ContentReleaseError) as ctx:
            self.run_runner(execute=False, document=document)
        self.assertEqual(ctx.exception.code, "RECOVERY_EVIDENCE_MISMATCH")

    def test_page_backups_are_immutable_across_runs(self):
        self.run_runner(execute=False)
        report = json.loads((self.out / "content-preflight.json").read_text())
        original = self.out / "backups" / report["backups"]["pages"]["page:Math"]["backupFile"]
        original_text = original.read_text(encoding="utf-8")
        self.server.state.pages[COURSE][PAGE_ID]["body"] = self.page_body
        self.run_runner(execute=False)
        report2 = json.loads((self.out / "content-preflight.json").read_text())
        page_backup = report2["backups"]["pages"]["page:Math"]
        self.assertEqual(original.read_text(encoding="utf-8"), original_text)
        self.assertEqual(len(page_backup["history"]), 2)
        self.assertEqual(page_backup["bodySha256"], sha_text("<p>placeholder</p>"))
        self.assertEqual(page_backup["latestBodySha256"], sha_text(self.page_body))
        self.run_runner(execute=False)
        report3 = json.loads((self.out / "content-preflight.json").read_text())
        self.assertEqual(len(report3["backups"]["pages"]["page:Math"]["history"]), 2)


class TestContentExecution(ContentRunnerBase):
    def test_partial_execution_requires_an_explicit_decision(self):
        with self.assertRaises(content.ContentReleaseError) as ctx:
            self.run_runner(execute=True, allow_partial=False)
        self.assertEqual(ctx.exception.code, "PARTIAL_RELEASE_BLOCKED")
        self.assertEqual([
            request for request in self.server.state.requests
            if request["method"] in ("POST", "PUT", "PATCH", "DELETE")
        ], [])

    def test_executes_pages_assignments_future_announcement_and_front_page(self):
        result = self.run_runner(execute=True)
        self.assertEqual(result["verdict"], content.WARN)
        packet = result["packet"]
        self.assertEqual(packet["mutationCount"], 4)
        self.assertEqual([item["descriptorId"] for item in packet["blocked"]], ["announcement:create:past"])
        statuses = {item["descriptorId"]: item["status"] for item in packet["receipts"]}
        self.assertEqual(statuses["page:Math"], release.VERIFIED)
        self.assertEqual(statuses["assignment:math-lesson-60"], release.VERIFIED)
        self.assertEqual(statuses["announcement:create:future"], release.VERIFIED)
        self.assertEqual(statuses["frontpage:Math"], release.VERIFIED)
        titles = [item["title"] for item in self.server.state.topics[COURSE].values()]
        self.assertIn("Future Announcement", titles)
        self.assertNotIn("Past Announcement", titles)
        self.assertEqual(self.server.state.front_pages[COURSE], PAGE_ID)
        self.assertTrue((self.out / "content-packet.json").exists())
        self.assertTrue((self.out / "backups" / "index.json").exists())

    def test_second_run_is_idempotent_and_does_not_duplicate(self):
        self.run_runner(execute=True)
        before = len([request for request in self.server.state.requests
                      if request["method"] in ("POST", "PUT", "PATCH", "DELETE")])
        result = self.run_runner(execute=True)
        after = len([request for request in self.server.state.requests
                     if request["method"] in ("POST", "PUT", "PATCH", "DELETE")])
        self.assertEqual(result["verdict"], content.WARN)
        self.assertEqual(result["packet"]["mutationCount"], 0)
        self.assertEqual(result["packet"]["alreadySatisfied"], 4)
        self.assertEqual(before, after)
        self.assertEqual(len(self.server.state.topics[COURSE]), 1)
        self.assertEqual(len(self.server.state.assignments[COURSE]), 1)

    def test_existing_same_title_assignment_with_different_settings_is_a_conflict(self):
        self.server.state.assignments.setdefault(COURSE, []).append({
            "id": 9999,
            "name": self.settings["title"],
            "description": "<p>Different.</p>",
            "assignment_group_id": 60321,
            "points_possible": 100.0,
            "grading_type": "percent",
            "submission_types": ["on_paper"],
            "due_at": self.settings["dueAt"],
            "published": True,
            "omit_from_final_grade": False,
        })
        result = self.run_runner(execute=False)
        self.assertEqual(result["verdict"], content.FAIL)
        self.assertEqual(result["report"]["conflicts"][0]["reason"], "ASSIGNMENT_CONFLICT")


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for case in (TestContentPreflight, TestContentRecoveryValidation, TestContentExecution):
        suite.addTests(loader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
