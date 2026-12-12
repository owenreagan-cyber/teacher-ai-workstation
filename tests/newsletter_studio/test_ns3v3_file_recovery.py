#!/usr/bin/env python3
"""NS3-V.3 file-upload UNKNOWN recovery tests.

The first live Stage A epoch created the two folders correctly and then stopped
before uploading bytes because the Canvas storage host was not allowlisted. The
transport conservatively recorded the upload as ``UNKNOWN``. These tests prove a
file upload can be reconciled read-only without reusing the consumed capability.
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

from tests.newsletter_studio.test_ns3v2_folder_recovery import (  # noqa: E402
    CHILD,
    COURSE,
    FAKE_DATA,
    PARENT,
    ROOT,
    NS3V2Base,
    _write_chain,
)
from tests.newsletter_studio.test_ns3t_live_transport import NOW, WORK  # noqa: E402
from scripts.newsletter_studio.publishing import week9_recovery as recovery  # noqa: E402

FILENAME = "spirit-twinkle-tuesday.png"
DATA = FAKE_DATA["spirit-twinkle-tuesday"]
SHA = hashlib.sha256(DATA).hexdigest()


def seed_unknown_file_ledger(out: Path) -> Path:
    ledger_root = out / "ledger-a"
    ledger_root.mkdir(parents=True, exist_ok=True)
    entry = {
        "at": "2026-12-12T21:11:59.064977+00:00",
        "descriptorId": "file:spirit-twinkle-tuesday",
        "errorCode": "UPLOAD_HOST_REFUSED",
        "scope": "COURSE_FILE_UPLOAD",
        "status": "UNKNOWN",
        "writeAttempted": True,
    }
    (ledger_root / "ledger.json").write_text(json.dumps({
        "artifactIdentity": "artifact-test",
        "entries": {"file:spirit-twinkle-tuesday": entry},
        "manifestSha256": "a" * 64,
        "releaseId": "q2w9-assets",
    }, indent=2))
    _write_chain(ledger_root / "audit.jsonl", [
        {"at": "2026-12-12T21:11:58.397855+00:00", "descriptorId": "file:spirit-twinkle-tuesday",
         "scope": "COURSE_FILE_UPLOAD", "status": "STARTED"},
        entry,
    ])
    return ledger_root


class FileRecoveryBase(NS3V2Base):
    def setUp(self) -> None:
        super().setUp()
        self._seed(8002, PARENT, ROOT)
        self._seed(8003, CHILD, "8002")
        self.out = self.tmp / "file-recovery"
        self.ledger_root = seed_unknown_file_ledger(self.out)

    def seed_file(self, *, file_id: int, data: bytes, folder_id: str = "8003", name: str = FILENAME):
        record = {
            "id": str(file_id),
            "display_name": name,
            "filename": name,
            "content_type": "image/png",
            "size": len(data),
            "folder_id": folder_id,
            "url": f"{self.server.base_url}/files/{file_id}",
        }
        self.server.state.files.setdefault(COURSE, {})[str(file_id)] = record
        self.server.state.file_bytes[str(file_id)] = data
        return record

    def reconcile(self):
        return recovery.reconcile_unknown_file(
            self.stage_a_client,
            descriptor_id="file:spirit-twinkle-tuesday",
            course_id=COURSE,
            intended_path=CHILD,
            expected_root_id=ROOT,
            filename=FILENAME,
            size=len(DATA),
            sha256=SHA,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            now=NOW,
        )


class TestFileRecovery(FileRecoveryBase):
    def test_absent_file_is_not_applied_and_allows_a_new_epoch(self):
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_NOT_APPLIED)
        self.assertTrue(report["allowedToProceed"])
        self.assertEqual(report["file"]["sha256"], SHA)
        self.assertEqual(report["canvas"]["intended"]["folderId"], "8003")
        self.assertFalse(report["action"]["reuseConsumedCapability"])

    def test_exact_file_is_already_satisfied(self):
        self.seed_file(file_id=9101, data=DATA)
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_ALREADY_SATISFIED)
        self.assertTrue(report["allowedToProceed"])
        self.assertEqual(str(report["canvas"]["matchedFile"]["id"]), "9101")

    def test_same_name_wrong_bytes_blocks(self):
        self.seed_file(file_id=9102, data=bytes([DATA[0] ^ 0xFF]) + DATA[1:])
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_BLOCKED)
        self.assertFalse(report["allowedToProceed"])
        self.assertIn("FILE_BYTES_CONFLICT", report["canvas"]["intended"]["errors"])

    def test_same_name_wrong_size_blocks(self):
        self.seed_file(file_id=9103, data=DATA + b"extra")
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_BLOCKED)
        self.assertIn("FILE_SIZE_CONFLICT", report["canvas"]["intended"]["errors"])

    def test_misplaced_same_name_file_is_preserved_not_relocated(self):
        self.seed_file(file_id=9104, data=DATA, folder_id="8002")
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_NOT_APPLIED)
        self.assertEqual([str(item["id"]) for item in report["preservedArtifacts"]], ["9104"])
        self.assertFalse(report["action"]["deleteOrRelocateMisplaced"])

    def test_exact_file_under_a_bad_folder_chain_blocks(self):
        for folder in self.server.state.folders[COURSE]:
            if str(folder["id"]) == "8003":
                folder["parent_folder_id"] = ROOT
        self.seed_file(file_id=9105, data=DATA)
        report = self.reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_BLOCKED)
        self.assertFalse(report["allowedToProceed"])
        self.assertIn("FOLDER_PATH_CONTRADICTION", report["canvas"]["intended"]["errors"])

    def test_recovery_assert_requires_the_exact_file_target(self):
        self.reconcile()
        approved = recovery.assert_recovery_allows_proceed(
            self.stage_a_client,
            descriptor_id="file:spirit-twinkle-tuesday",
            course_id=COURSE,
            intended_path=CHILD,
            expected_root_id=ROOT,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            file_target={"filename": FILENAME, "size": len(DATA), "sha256": SHA},
        )
        self.assertEqual(approved["decision"], recovery.DECISION_NOT_APPLIED)
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client,
                descriptor_id="file:spirit-twinkle-tuesday",
                course_id=COURSE,
                intended_path=CHILD,
                expected_root_id=ROOT,
                ledger_root=self.ledger_root,
                out_dir=self.out,
                file_target={"filename": FILENAME, "size": len(DATA), "sha256": "0" * 64},
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_RECORD_INVALID")

    def test_file_recovery_assert_requires_a_file_target(self):
        self.reconcile()
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client,
                descriptor_id="file:spirit-twinkle-tuesday",
                course_id=COURSE,
                intended_path=CHILD,
                expected_root_id=ROOT,
                ledger_root=self.ledger_root,
                out_dir=self.out,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_RECORD_INVALID")


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(TestFileRecovery))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
