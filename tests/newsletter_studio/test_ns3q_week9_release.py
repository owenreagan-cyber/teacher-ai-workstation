"""NS3-Q Week 9 release capability and adversarial fake-transport tests."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.newsletter_studio.publishing import week9_release as w9  # noqa: E402

ROOT = REPO / ".local/q2w9-week9/ns3q"
PACKAGE_PATH = ROOT / "week9-package.json"
PREFLIGHT_PATH = ROOT / "preflight.json"
PACKAGE = json.loads(PACKAGE_PATH.read_text()) if PACKAGE_PATH.exists() else {}
PREFLIGHT = json.loads(PREFLIGHT_PATH.read_text()) if PREFLIGHT_PATH.exists() else {}
ASSETS = REPO / ".local/q2w9-week9/newsletter-v2/candidate/ns3d-q2w9-r6-9cd2f365/assets"
R7 = REPO / ".local/q2w9-week9/newsletter-v2/final/candidate/ns3d-q2w9-r7-3b969511/newsletter.html"
FIXED_NOW = datetime(2026, 12, 12, 6, 0, tzinfo=timezone.utc)


def sha_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_payload(payload) -> str:
    return sha_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def payload_for(descriptor: dict):
    scope = descriptor["scope"]
    target = descriptor["target"]
    if scope == w9.PAGE_BODY_UPDATE:
        if descriptor["descriptorId"] == "page:Homeroom":
            return R7.read_text()
        subject = descriptor["descriptorId"].split(":", 1)[1]
        return (ROOT / "build" / f"pages/{subject}.html").read_text()
    if scope == w9.COURSE_FOLDER_CREATE:
        return {}
    if scope == w9.COURSE_FILE_UPLOAD:
        return (ASSETS / target["filename"]).read_bytes()
    if scope == w9.ASSIGNMENT_CREATE:
        return {"settings": target["settings"], "descriptionHtml": target["descriptionHtml"]}
    if scope in (w9.ANNOUNCEMENT_CREATE, w9.ANNOUNCEMENT_UPDATE):
        return target["messageHtml"]
    if scope == w9.ANNOUNCEMENT_SCHEDULE:
        return {}
    raise AssertionError(scope)


def payload_hash(payload) -> str:
    if isinstance(payload, str):
        return sha_text(payload)
    if isinstance(payload, bytes):
        return sha_bytes(payload)
    return sha_payload(payload)


@unittest.skipUnless(PACKAGE_PATH.exists() and PREFLIGHT_PATH.exists(), "NS3-Q local package is not present")
class Week9ReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.authority = w9.Week9TestAuthority(
            state_root=Path(self.tmp.name) / "state", key=b"ns3q-test-key", clock=lambda: FIXED_NOW
        )
        self.service = w9.Week9FakeCanvas(preflight=PREFLIGHT, now=FIXED_NOW)
        self.release = w9.Week9Release(
            package=PACKAGE, authority=self.authority, service=self.service,
            audit_path=Path(self.tmp.name) / "audit.jsonl",
        )
        self.descriptors = {d["descriptorId"]: d for d in PACKAGE["descriptors"]}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def custom(self, descriptor: dict):
        package = copy.deepcopy(PACKAGE)
        package["descriptors"] = [descriptor]
        package["packageId"] = sha_payload({k: v for k, v in package.items() if k != "packageId"})
        release = w9.Week9Release(
            package=package, authority=self.authority, service=self.service,
            audit_path=Path(self.tmp.name) / "audit-custom.jsonl",
        )
        return package, release

    def run_custom(self, descriptor: dict, payload=None, *, ttl=300, schedule=None, **kwargs):
        payload = payload_for(descriptor) if payload is None else payload
        package, release = self.custom(descriptor)
        auth = self.authority.issue(
            packageId=package["packageId"], descriptor=descriptor, payloadSha256=payload_hash(payload),
            beforeSha256=descriptor["target"].get("beforeSha256"),
            scheduleUtc=schedule or descriptor["target"].get("scheduleUtc"), ttl_seconds=ttl,
        )
        return release, auth, payload

    def test_full_sequence_24_operations(self) -> None:
        receipts = []
        for descriptor in PACKAGE["descriptors"]:
            payload = payload_for(descriptor)
            auth = self.authority.issue(
                packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=payload_hash(payload),
                beforeSha256=descriptor["target"].get("beforeSha256"),
                scheduleUtc=descriptor["target"].get("scheduleUtc"),
            )
            receipts.append(self.release.execute(auth, payload))
        self.assertEqual(len(receipts), 24)
        self.assertTrue(all(r["status"] == "SIMULATED VERIFIED" for r in receipts))
        self.assertEqual(self.service.write_counts[w9.PAGE_BODY_UPDATE], 5)
        self.assertEqual(self.service.write_counts[w9.COURSE_FILE_UPLOAD], 4)
        self.assertEqual(self.service.write_counts[w9.COURSE_FOLDER_CREATE], 1)
        self.assertEqual(self.service.write_counts[w9.ASSIGNMENT_CREATE], 8)
        self.assertEqual(self.service.write_counts[w9.ANNOUNCEMENT_CREATE], 6)

    def test_wrong_course_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["page:Math"])
        descriptor["courseId"] = 26429
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertIn(ctx.exception.code, ("PAGE_NOT_FOUND", "PAGE_MISMATCH"))

    def test_wrong_page_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["page:Math"])
        descriptor["target"]["pageId"] = "798081"
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertIn(ctx.exception.code, ("PAGE_NOT_FOUND", "PAGE_MISMATCH"))

    def test_wrong_candidate_hash_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["page:Math"])
        descriptor["target"]["candidateSha256"] = "0" * 64
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "CANDIDATE_HASH_MISMATCH")

    def test_unapproved_assignment_settings_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["assignment:math-lesson-60"])
        descriptor["target"]["settings"]["pointsPossible"] = 50
        descriptor["target"]["settingsHash"] = sha_payload(descriptor["target"]["settings"])
        descriptor["payloadSha256"] = sha_payload({"settings": descriptor["target"]["settings"], "descriptionHtml": descriptor["target"]["descriptionHtml"]})
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "SETTINGS_NOT_APPROVED")

    def test_schedule_in_past_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["announcement:weekly:Math:0"])
        descriptor["target"]["scheduleUtc"] = "2026-12-12T05:00:00Z"
        release, auth, payload = self.run_custom(descriptor, schedule="2026-12-12T05:00:00Z")
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "SCHEDULE_IN_PAST")

    def test_wrong_settings_hash_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["assignment:math-lesson-60"])
        descriptor["target"]["settingsHash"] = "0" * 64
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "SETTINGS_HASH_MISMATCH")

    def test_wrong_assignment_group_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["assignment:math-lesson-60"])
        descriptor["target"]["settings"]["assignmentGroupId"] = 60319
        descriptor["target"]["settingsHash"] = sha_payload(descriptor["target"]["settings"])
        descriptor["payloadSha256"] = sha_payload({"settings": descriptor["target"]["settings"], "descriptionHtml": descriptor["target"]["descriptionHtml"]})
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "WRONG_ASSIGNMENT_GROUP")

    def test_wrong_payload_hash_rejected(self) -> None:
        descriptor = self.descriptors["page:Math"]
        original = payload_for(descriptor)
        payload = original + "tampered"
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(original),
            beforeSha256=descriptor["target"]["beforeSha256"],
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "PAYLOAD_MISMATCH")

    def test_changed_before_state_rejected(self) -> None:
        descriptor = self.descriptors["page:Math"]
        page = self.service.pages[(26404, "798083")]
        page.body += "<p>changed</p>"
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            beforeSha256=descriptor["target"]["beforeSha256"],
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "BEFORE_STATE_CHANGED")

    def test_changed_asset_bytes_rejected(self) -> None:
        descriptor = self.descriptors["file:spirit-twinkle-tuesday"]
        original = payload_for(descriptor)
        payload = original + b"x"
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_bytes(original)
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "PAYLOAD_MISMATCH")

    def test_incorrect_mime_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["file:spirit-twinkle-tuesday"])
        descriptor["target"]["mime"] = "image/jpeg"
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "ASSET_MIME_MISMATCH")

    def test_wrong_folder_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["file:spirit-twinkle-tuesday"])
        descriptor["target"]["folder"] = "Course Files / Elsewhere"
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "FOLDER_NOT_APPROVED")

    def test_duplicate_assignment_idempotent(self) -> None:
        descriptor = self.descriptors["assignment:math-lesson-60"]
        payload = payload_for(descriptor)
        for _ in range(2):
            auth = self.authority.issue(
                packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_payload(payload)
            )
            self.release.execute(auth, payload)
        self.assertEqual(self.service.write_counts[w9.ASSIGNMENT_CREATE], 1)

    def test_duplicate_announcement_idempotent(self) -> None:
        descriptor = self.descriptors["announcement:weekly:Math:0"]
        payload = payload_for(descriptor)
        for _ in range(2):
            auth = self.authority.issue(
                packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
                scheduleUtc=descriptor["target"].get("scheduleUtc"),
            )
            self.release.execute(auth, payload)
        self.assertEqual(self.service.write_counts[w9.ANNOUNCEMENT_CREATE], 1)

    def test_folder_duplicate_satisfied(self) -> None:
        descriptor = self.descriptors["folder:spirit-week"]
        payload = {}
        for _ in range(2):
            auth = self.authority.issue(
                packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_payload(payload)
            )
            self.release.execute(auth, payload)
        self.assertEqual(self.service.write_counts[w9.COURSE_FOLDER_CREATE], 1)

    def test_scope_isolation(self) -> None:
        page = self.descriptors["page:Math"]
        file_descriptor = self.descriptors["file:spirit-twinkle-tuesday"]
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=page, payloadSha256=sha_text(payload_for(page)),
            beforeSha256=page["target"]["beforeSha256"],
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload_for(file_descriptor))
        self.assertEqual(ctx.exception.code, "PAYLOAD_TYPE_INVALID")
        self.assertNotEqual(w9.SCOPE_OPERATIONS[w9.PAGE_BODY_UPDATE], w9.SCOPE_OPERATIONS[w9.COURSE_FILE_UPLOAD])

    def test_audit_records(self) -> None:
        descriptor = self.descriptors["page:Math"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            beforeSha256=descriptor["target"]["beforeSha256"],
        )
        self.release.execute(auth, payload)
        lines = (Path(self.tmp.name) / "audit.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["status"], "SIMULATED VERIFIED")
        self.assertEqual(record["liveCanvasWrites"], 0)
        self.assertTrue(record["recordHash"])
        self.assertEqual(record["prevHash"], "")

    def test_mint_requires_private_token(self) -> None:
        descriptor = self.descriptors["page:Math"]
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor,
            payloadSha256=descriptor["payloadSha256"], beforeSha256=descriptor["target"]["beforeSha256"],
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            w9._mint(auth)
        self.assertEqual(ctx.exception.code, "CAPABILITY_REQUIRED")

    def test_test_hooks_require_token(self) -> None:
        descriptor = self.descriptors["page:Math"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            beforeSha256=descriptor["target"]["beforeSha256"],
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload, ambiguous=True)
        self.assertEqual(ctx.exception.code, "TEST_HOOK_REJECTED")

    def test_audit_chain_concurrent(self) -> None:
        descriptors = [
            self.descriptors["page:Math"], self.descriptors["page:Reading-Spelling"],
            self.descriptors["page:Language-Arts"], self.descriptors["page:Science"],
        ]
        errors = []

        def run(descriptor):
            try:
                payload = payload_for(descriptor)
                auth = self.authority.issue(
                    packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
                    beforeSha256=descriptor["target"]["beforeSha256"],
                )
                self.release.execute(auth, payload)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(d,)) for d in descriptors]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        lines = [json.loads(x) for x in (Path(self.tmp.name) / "audit.jsonl").read_text().splitlines()]
        self.assertEqual(len(lines), 4)
        previous = ""
        for record in lines:
            self.assertEqual(record["prevHash"], previous)
            previous = record["recordHash"]

    def test_expired_authorization_rejected(self) -> None:
        descriptor = self.descriptors["page:Math"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            beforeSha256=descriptor["target"]["beforeSha256"], ttl_seconds=-1,
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "AUTHORIZATION_EXPIRED")

    def test_replay_rejected(self) -> None:
        descriptor = self.descriptors["page:Math"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            beforeSha256=descriptor["target"]["beforeSha256"],
        )
        self.release.execute(auth, payload)
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "REPLAY_DETECTED")

    def test_wrong_schedule_rejected(self) -> None:
        descriptor = self.descriptors["announcement:weekly:Math:0"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            scheduleUtc="2026-12-13T13:00:00Z",
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "SCHEDULE_MISMATCH")

    def test_redirect_and_untrusted_host_rejected(self) -> None:
        descriptor = self.descriptors["file:spirit-twinkle-tuesday"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_bytes(payload)
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload, redirect_to="evil.example", _test_token=w9._TEST_HOOK_TOKEN)
        self.assertEqual(ctx.exception.code, "REDIRECT_REFUSED")

    def test_no_bearer_token_or_live_path(self) -> None:
        self.assertFalse(w9.BUILD_SUPPORTS_LIVE_WEEK9_WRITES)
        self.assertFalse(hasattr(self.service, "token"))
        self.assertEqual(self.release.service.transport if hasattr(self.release.service, "transport") else "fake", "fake")

    def test_concurrent_assignments(self) -> None:
        errors = []
        descriptors = [self.descriptors["assignment:math-lesson-60"], self.descriptors["assignment:reading-lesson-71"]]

        def run(descriptor):
            try:
                payload = payload_for(descriptor)
                auth = self.authority.issue(
                    packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_payload(payload)
                )
                self.release.execute(auth, payload)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=run, args=(d,)) for d in descriptors]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.service.write_counts[w9.ASSIGNMENT_CREATE], 2)

    def test_interrupted_upload_then_recovered(self) -> None:
        descriptor = self.descriptors["file:spirit-festive-friday"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_bytes(payload)
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload, interrupt_at=1000, _test_token=w9._TEST_HOOK_TOKEN)
        self.assertEqual(ctx.exception.code, "UPLOAD_INTERRUPTED")
        self.assertEqual(self.service.write_counts[w9.COURSE_FILE_UPLOAD], 0)
        auth2 = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_bytes(payload)
        )
        self.release.execute(auth2, payload)
        self.assertEqual(self.service.write_counts[w9.COURSE_FILE_UPLOAD], 1)

    def test_interrupted_page_ambiguous_response_and_no_duplicate(self) -> None:
        descriptor = self.descriptors["page:Science"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            beforeSha256=descriptor["target"]["beforeSha256"],
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload, ambiguous=True, _test_token=w9._TEST_HOOK_TOKEN)
        self.assertEqual(ctx.exception.code, "AMBIGUOUS_RESPONSE")
        self.assertEqual(self.service.write_counts[w9.PAGE_BODY_UPDATE], 1)
        lines = (Path(self.tmp.name) / "audit.jsonl").read_text().splitlines()
        self.assertTrue(lines)
        failed = json.loads(lines[-1])
        self.assertEqual(failed["outcome"], "FAILED")
        self.assertEqual(failed["errorCode"], "AMBIGUOUS_RESPONSE")
        self.assertEqual(failed["writeCount"], 1)
        auth2 = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            beforeSha256=descriptor["target"]["beforeSha256"],
        )
        with self.assertRaises(w9.Week9Error) as ctx2:
            self.release.execute(auth2, payload)
        self.assertEqual(ctx2.exception.code, "BEFORE_STATE_CHANGED")

    def test_readback_mismatch_rejected(self) -> None:
        descriptor = self.descriptors["page:Math"]
        payload = payload_for(descriptor)
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor, payloadSha256=sha_text(payload),
            beforeSha256=descriptor["target"]["beforeSha256"],
        )
        with self.assertRaises(w9.Week9Error) as ctx:
            self.release.execute(auth, payload, readback_override={"bodySha256": "0" * 64}, _test_token=w9._TEST_HOOK_TOKEN)
        self.assertEqual(ctx.exception.code, "READBACK_MISMATCH")
        lines = (Path(self.tmp.name) / "audit.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(lines[-1])["outcome"], "FAILED")

    def test_unauthorized_front_page_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["page:Math"])
        descriptor["target"]["frontPage"] = True
        release, auth, payload = self.run_custom(descriptor)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "PAGE_STATE_MISMATCH")

    def test_unauthorized_assignment_mutation_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["assignment:math-lesson-60"])
        descriptor["operation"] = "UPDATE_ASSIGNMENT"
        with self.assertRaises(w9.Week9Error) as ctx:
            self.run_custom(descriptor)
        self.assertEqual(ctx.exception.code, "WRONG_OPERATION_SCOPE")

    def test_unauthorized_announcement_mutation_rejected(self) -> None:
        descriptor = copy.deepcopy(self.descriptors["announcement:weekly:Math:0"])
        descriptor["operation"] = "UPDATE_ANNOUNCEMENT"
        with self.assertRaises(w9.Week9Error) as ctx:
            self.run_custom(descriptor)
        self.assertEqual(ctx.exception.code, "WRONG_OPERATION_SCOPE")

    def test_unauthorized_deletion_and_rollback_rejected(self) -> None:
        for scope in ("ASSIGNMENT_DELETE", "ROLLBACK_EXECUTE"):
            with self.assertRaises(w9.Week9Error) as ctx:
                w9.Week9Authorization(
                    authorizationId="x", packageId=PACKAGE["packageId"], scope=scope, operation=scope,
                    courseId=26404, descriptorId="x", descriptorHash="0" * 64, payloadSha256="0" * 64,
                    beforeSha256=None, scheduleUtc=None, issuer="x", issuedAt=FIXED_NOW.isoformat(),
                    expiresAt=FIXED_NOW.isoformat(), nonce="n",
                ).validate_shape()
            self.assertEqual(ctx.exception.code, "SCOPE_NOT_ALLOWED")

    def test_one_use_capability(self) -> None:
        descriptor = self.descriptors["page:Math"]
        auth = self.authority.issue(
            packageId=PACKAGE["packageId"], descriptor=descriptor,
            payloadSha256=descriptor["payloadSha256"], beforeSha256=descriptor["target"]["beforeSha256"],
        )
        w9._mint(auth, _token=w9._MINT_TOKEN)
        w9._consume_capability(auth)
        with self.assertRaises(w9.Week9Error) as ctx:
            w9._consume_capability(auth)
        self.assertEqual(ctx.exception.code, "CAPABILITY_CONSUMED")
        w9._clear()

    def test_announcement_update_and_schedule(self) -> None:
        existing = self.service.announcements[169529]
        update = {
            "descriptorId": "announcement:update:homeroom",
            "scope": w9.ANNOUNCEMENT_UPDATE,
            "operation": "UPDATE_ANNOUNCEMENT",
            "courseId": 26429,
            "target": {
                "announcementId": 169529,
                "title": existing.title,
                "messageHtml": "<p>Updated family note.</p>",
                "beforeMessageSha": sha_text(existing.message),
                "beforeTitle": existing.title,
            },
            "payloadSha256": sha_text("<p>Updated family note.</p>"),
        }
        release, auth, payload = self.run_custom(update)
        result = release.execute(auth, payload)
        self.assertEqual(result["status"], "SIMULATED VERIFIED")
        self.assertEqual(self.service.announcements[169529].message, payload)

        before_schedule = self.service.announcements[169529].delayed_post_at
        schedule = {
            "descriptorId": "announcement:schedule:homeroom",
            "scope": w9.ANNOUNCEMENT_SCHEDULE,
            "operation": "SCHEDULE_ANNOUNCEMENT",
            "courseId": 26429,
            "target": {
                "announcementId": 169529,
                "scheduleUtc": "2026-12-12T13:00:00Z",
                "beforeSchedule": before_schedule,
            },
            "payloadSha256": sha_payload({}),
        }
        release2, auth2, payload2 = self.run_custom(schedule)
        result2 = release2.execute(auth2, payload2)
        self.assertEqual(result2["status"], "SIMULATED VERIFIED")
        self.assertEqual(self.service.announcements[169529].delayed_post_at, "2026-12-12T13:00:00Z")


if __name__ == "__main__":
    unittest.main(verbosity=2)
