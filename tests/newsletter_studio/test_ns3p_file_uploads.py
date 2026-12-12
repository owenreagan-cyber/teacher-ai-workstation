"""NS3-P COURSE_FILE_UPLOAD fake-transport certification tests."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.newsletter_studio.publishing import file_uploads as fu  # noqa: E402
from scripts.newsletter_studio.publishing import scopes  # noqa: E402

ASSET_DIR = REPO / ".local/q2w9-week9/newsletter-v2/candidate/ns3d-q2w9-r6-9cd2f365/assets"
CANDIDATE = "ns3d-q2w9-r6-9cd2f365"
FIXED_NOW = datetime(2026, 12, 12, 6, 0, tzinfo=timezone.utc)


def spec(key: str) -> fu.AssetSpec:
    approved = fu.APPROVED_ASSETS[key]
    return fu.AssetSpec(
        assetKey=key,
        candidateId=CANDIDATE,
        filename=approved["filename"],
        mime=approved["mime"],
        size=approved["size"],
        sha256=approved["sha256"],
    )


@unittest.skipUnless(ASSET_DIR.exists(), "Q2W9 local candidate assets are not present")
class UploadCapabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.authority = fu.TestUploadAuthority(state_root=root / "state", key=b"test-key", clock=lambda: FIXED_NOW)
        self.service = fu.FakeCanvasFileService()
        self.uploader = fu.TrustedCourseFileUploader(
            authority=self.authority, service=self.service, audit_path=root / "audit" / "uploads.jsonl"
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def data(self, key: str) -> bytes:
        return (ASSET_DIR / fu.APPROVED_ASSETS[key]["filename"]).read_bytes()

    def test_four_uploads_metadata_and_readback(self) -> None:
        ids = set()
        for key in fu.APPROVED_ASSETS:
            auth = self.authority.issue(spec(key))
            receipt = self.uploader.upload(auth, self.data(key))
            self.assertEqual(receipt["status"], "FAKE_VERIFIED")
            self.assertEqual(receipt["record"]["sha256"], auth.sha256)
            self.assertEqual(receipt["record"]["size"], auth.size)
            self.assertEqual(receipt["record"]["mime"], "image/png")
            self.assertEqual(receipt["record"]["courseId"], 26429)
            ids.add(receipt["record"]["fileId"])
        self.assertEqual(len(ids), 4)
        self.assertEqual(self.service.write_count, 4)

    def test_wrong_course_rejected(self) -> None:
        bad = fu.AssetSpec(**{**spec("spirit-twinkle-tuesday").__dict__, "courseId": 26404})
        with self.assertRaises(fu.UploadError) as ctx:
            bad.validate()
        self.assertEqual(ctx.exception.code, "COURSE_NOT_APPROVED")

    def test_wrong_filename_rejected(self) -> None:
        bad = fu.AssetSpec(**{**spec("spirit-twinkle-tuesday").__dict__, "filename": "Power Up D.pdf"})
        with self.assertRaises(fu.UploadError) as ctx:
            bad.validate()
        self.assertEqual(ctx.exception.code, "ASSET_BINDING_MISMATCH")

    def test_changed_asset_rejected(self) -> None:
        bad = fu.AssetSpec(**{**spec("spirit-twinkle-tuesday").__dict__, "sha256": "0" * 64})
        with self.assertRaises(fu.UploadError) as ctx:
            bad.validate()
        self.assertEqual(ctx.exception.code, "ASSET_BINDING_MISMATCH")

    def test_wrong_mime_rejected(self) -> None:
        bad = fu.AssetSpec(**{**spec("spirit-twinkle-tuesday").__dict__, "mime": "image/jpeg"})
        with self.assertRaises(fu.UploadError) as ctx:
            bad.validate()
        self.assertEqual(ctx.exception.code, "ASSET_BINDING_MISMATCH")

    def test_invalid_content_rejected(self) -> None:
        auth = self.authority.issue(spec("spirit-twinkle-tuesday"))
        payload = self.data("spirit-twinkle-tuesday") + b"x"
        with self.assertRaises(fu.UploadError) as ctx:
            self.uploader.upload(auth, payload)
        self.assertEqual(ctx.exception.code, "ASSET_CHANGED")
        self.assertEqual(self.service.write_count, 0)

    def test_expired_approval_rejected(self) -> None:
        auth = self.authority.issue(spec("spirit-twinkle-tuesday"), ttl_seconds=-1)
        with self.assertRaises(fu.UploadError) as ctx:
            self.uploader.upload(auth, self.data("spirit-twinkle-tuesday"))
        self.assertEqual(ctx.exception.code, "AUTHORIZATION_EXPIRED")

    def test_replay_rejected(self) -> None:
        auth = self.authority.issue(spec("spirit-twinkle-tuesday"))
        self.uploader.upload(auth, self.data("spirit-twinkle-tuesday"))
        with self.assertRaises(fu.UploadError) as ctx:
            self.uploader.upload(auth, self.data("spirit-twinkle-tuesday"))
        self.assertEqual(ctx.exception.code, "REPLAY_DETECTED")
        self.assertEqual(self.service.write_count, 1)

    def test_unapproved_folder_rejected(self) -> None:
        bad = fu.AssetSpec(**{**spec("spirit-twinkle-tuesday").__dict__, "folder": "Course Files / Other"})
        with self.assertRaises(fu.UploadError) as ctx:
            bad.validate()
        self.assertEqual(ctx.exception.code, "FOLDER_NOT_APPROVED")

    def test_generic_asset_rejected(self) -> None:
        bad = fu.AssetSpec(
            assetKey="arbitrary",
            candidateId=CANDIDATE,
            filename="x.png",
            mime="image/png",
            size=1,
            sha256="0" * 64,
        )
        with self.assertRaises(fu.UploadError) as ctx:
            bad.validate()
        self.assertEqual(ctx.exception.code, "ASSET_NOT_APPROVED")

    def test_redirect_attack_rejected(self) -> None:
        auth = self.authority.issue(spec("spirit-twinkle-tuesday"))
        with self.assertRaises(fu.UploadError) as ctx:
            self.uploader.upload(auth, self.data("spirit-twinkle-tuesday"), redirect_to="evil.example")
        self.assertEqual(ctx.exception.code, "REDIRECT_REFUSED")
        self.assertEqual(self.service.write_count, 0)

    def test_unauthorized_without_capability(self) -> None:
        auth = self.authority.issue(spec("spirit-twinkle-tuesday"))
        with self.assertRaises(fu.UploadError) as ctx:
            fu._consume_capability(auth)
        self.assertEqual(ctx.exception.code, "UPLOAD_CAPABILITY_REQUIRED")

    def test_interrupted_then_recovered(self) -> None:
        auth = self.authority.issue(spec("spirit-twinkle-tuesday"))
        with self.assertRaises(fu.UploadError) as ctx:
            self.uploader.upload(auth, self.data("spirit-twinkle-tuesday"), interrupt_at=1000)
        self.assertEqual(ctx.exception.code, "UPLOAD_INTERRUPTED")
        self.assertEqual(self.service.write_count, 0)
        self.assertEqual(len(self.service.partials), 1)
        auth2 = self.authority.issue(spec("spirit-twinkle-tuesday"))
        receipt = self.uploader.upload(auth2, self.data("spirit-twinkle-tuesday"))
        self.assertEqual(receipt["status"], "FAKE_VERIFIED")
        self.assertEqual(self.service.write_count, 1)

    def test_concurrent_same_asset_idempotent(self) -> None:
        receipts = []
        errors = []

        def run() -> None:
            try:
                auth = self.authority.issue(spec("spirit-twinkle-tuesday"))
                receipts.append(self.uploader.upload(auth, self.data("spirit-twinkle-tuesday")))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(receipts), 2)
        self.assertEqual(self.service.write_count, 1)
        self.assertEqual(receipts[0]["record"]["fileId"], receipts[1]["record"]["fileId"])

    def test_readback_mismatch_rejected(self) -> None:
        auth = self.authority.issue(spec("spirit-twinkle-tuesday"))
        with self.assertRaises(fu.UploadError) as ctx:
            self.uploader.upload(auth, self.data("spirit-twinkle-tuesday"), readback_override="0" * 64)
        self.assertEqual(ctx.exception.code, "READBACK_MISMATCH")

    def test_scope_isolation_from_page_body(self) -> None:
        self.assertNotEqual(fu.SCOPE, scopes.PAGE_BODY_UPDATE)
        self.assertEqual(fu.SCOPE, "COURSE_FILE_UPLOAD")
        self.assertEqual(fu.OPERATION, "UPLOAD_COURSE_FILE")

    def test_live_upload_disabled(self) -> None:
        self.assertFalse(fu.BUILD_SUPPORTS_LIVE_FILE_UPLOADS)

        class LiveLike(fu.FakeCanvasFileService):
            is_fake = False

        uploader = fu.TrustedCourseFileUploader(
            authority=self.authority, service=LiveLike(), audit_path=Path(self.tmp.name) / "a.jsonl"
        )
        auth = self.authority.issue(spec("spirit-twinkle-tuesday"))
        with self.assertRaises(fu.UploadError) as ctx:
            uploader.upload(auth, self.data("spirit-twinkle-tuesday"))
        self.assertEqual(ctx.exception.code, "LIVE_UPLOADS_DISABLED")

    def test_live_contract_disabled_before_credentials(self) -> None:
        from scripts.canvas_llm_phase22 import canvas_credentials

        original = canvas_credentials.load_credentials
        called = {"count": 0}

        def forbidden():
            called["count"] += 1
            raise AssertionError("credential loader must not be touched while live uploads are disabled")

        canvas_credentials.load_credentials = forbidden
        try:
            with self.assertRaises(fu.UploadError) as ctx:
                fu.live_upload_contract()
        finally:
            canvas_credentials.load_credentials = original
        self.assertEqual(ctx.exception.code, "LIVE_UPLOADS_DISABLED")
        self.assertEqual(called["count"], 0)

    def test_audit_record_written(self) -> None:
        auth = self.authority.issue(spec("spirit-festive-friday"))
        self.uploader.upload(auth, self.data("spirit-festive-friday"))
        lines = (Path(self.tmp.name) / "audit" / "uploads.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["assetKey"], "spirit-festive-friday")
        self.assertEqual(record["transport"], "fake")
        self.assertEqual(record["liveCanvasWrites"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
