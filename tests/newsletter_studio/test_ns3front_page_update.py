#!/usr/bin/env python3
"""NS3 Front Page body-update authorization, transport and recovery tests.

All mutations are driven against the isolated local fake Canvas server with a
synthetic keypair and file replay authority. No real Canvas endpoint, owner key
or login Keychain item is used.
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.newsletter_studio.test_ns3t_live_transport import (
    NOW,
    NS3TBase,
)
from scripts.newsletter_studio.publishing import (
    approvals,
    front_page_release as fpr,
    keychain_claims,
    models,
    release_scope as scope_module,
    replay_authority,
    scopes,
    week9_artifact,
    week9_live_authority as auth,
    week9_live_release as release,
    week9_live_transport as live,
    weekly_build,
    weekly_plan,
)
from scripts.newsletter_studio.publishing.models import PublishingError, sha_payload, sha_text

COURSE = 26429
PAGE_ID = "885684"
OTHER_PAGE_ID = "885685"
SLUG = "end-of-q2-track-out"
TITLE = "End of Q2 - TRACK OUT"
BEFORE = "<h1>Old</h1><p>before body</p>"
AFTER = "<h1>New</h1><p>approved body</p>"
DESCRIPTOR = "page:Homeroom:end-of-q2-track-out"


class FrontPageBase(NS3TBase):
    def setUp(self) -> None:
        super().setUp()
        self.state = self.server.state
        self.state.seed_page(
            COURSE, PAGE_ID, slug=SLUG, title=TITLE, body=BEFORE, front_page=True,
        )
        self.state.seed_page(
            COURSE, OTHER_PAGE_ID, slug="another-page", title="Another Page",
            body="<p>another</p>",
        )
        self.front_activation = week9_artifact._verified_activation_for_tests({
            "artifactIdentity": "artifact-test",
            "releaseStage": scope_module.FRONT_PAGE_BODY,
            "allowedScopes": sorted(scope_module.FRONT_PAGE_BODY_SCOPES),
            "allowedCourseIds": sorted(scope_module.FRONT_PAGE_BODY_COURSES),
            "allowedDescriptorIds": [DESCRIPTOR],
        })
        patcher = mock.patch.object(
            week9_artifact, "assert_activated", return_value=self.front_activation,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def front_target(self, **overrides):
        target = {
            "pageId": PAGE_ID,
            "slug": SLUG,
            "title": TITLE,
            "published": True,
            "frontPage": True,
            "beforeSha256": sha_text(BEFORE),
            "afterSha256": sha_text(AFTER),
        }
        target.update(overrides)
        return target

    def issue_front(self, *, target=None, scope=live.FRONT_PAGE_BODY_UPDATE,
                    payload_sha256=None, before=None, course=COURSE,
                    descriptor=DESCRIPTOR, artifact="artifact-test", **kwargs):
        target = target or self.front_target()
        body_sha = payload_sha256 if payload_sha256 is not None else sha_text(AFTER)
        before_sha = before if before is not None else sha_text(BEFORE)
        nonce = kwargs.pop("nonce", "frontpage-owner-nonce-0123456789")
        phrase = kwargs.pop(
            "confirmation",
            auth.confirm_phrase(scope, course, target, nonce),
        )
        return auth.issue_capability(
            scope=scope,
            course_id=course,
            descriptor_id=descriptor,
            target=target,
            payload_sha256=body_sha,
            release_manifest_sha256=kwargs.pop("manifest", "a" * 64),
            artifact_identity=artifact,
            approval_nonce=nonce,
            confirmation=phrase,
            before_state_sha256=before_sha,
            private_key_path=self.private,
            public_key_path=self.public,
            now=kwargs.pop("now", NOW),
            **kwargs,
        )

    def arm_front(self, record):
        auth.consume_capability(
            record, replay_authority=self.replay,
            public_key_path=self.public, now=NOW,
        )
        return self.client.arm(record)

    def page_state(self):
        return self.state.pages[COURSE][PAGE_ID]

    def put_requests(self):
        return [r for r in self.state.requests if r["method"] == "PUT"]

    def make_plan(self, *, name: str = "front-page-plan.json",
                  target_overrides=None, plan_overrides=None,
                  activation_path=None, approved=True,
                  descriptor_scope="FRONT_PAGE_BODY_UPDATE"):
        directory = self.tmp / ("plan-" + name.replace(".", "-"))
        directory.mkdir(parents=True, exist_ok=True)
        payload_dir = directory / "payloads"
        payload_dir.mkdir(parents=True, exist_ok=True)
        payload_file = payload_dir / "page.html"
        payload_file.write_text(AFTER, encoding="utf-8")
        target = self.front_target(**(target_overrides or {}))
        activation_file = Path(activation_path) if activation_path else directory / "activation.json"
        if activation_path is None:
            record = week9_artifact.build_activation_record(
                source_revision="synthetic-front-page-test",
                stage=scope_module.FRONT_PAGE_BODY,
                descriptor_ids=[DESCRIPTOR],
                private_key_path=self.private,
                public_key_path=self.public,
            )
            activation_file.write_text(json.dumps(record, indent=2), encoding="utf-8")
        plan = {
            "schemaVersion": 1,
            "planType": weekly_plan.STANDALONE_PLAN_TYPE,
            "week": "END-OF-Q2-TEST",
            "stage": scope_module.FRONT_PAGE_BODY,
            "status": "APPROVED" if approved else "DRAFT",
            "timezone": weekly_plan.TIMEZONE,
            "releaseEpoch": 1,
            "recoveryEvidenceSha256": None,
            "supersedes": [],
            "assets": [],
            "assignmentUpdates": [],
            "target": {
                "courseId": COURSE,
                "courseName": "Homeroom - 4th Grade",
                **target,
            },
            "activationPath": str(activation_file.resolve()),
            "descriptors": [{
                "descriptorId": DESCRIPTOR,
                "scope": descriptor_scope,
                "courseId": COURSE,
                "payloadFile": "payloads/page.html",
                "payloadSha256": target["afterSha256"],
                "target": dict(target),
            }],
        }
        if plan_overrides:
            plan.update(plan_overrides)
        if approved:
            plan["ownerApproval"] = weekly_plan.sign_approval(
                plan,
                approved_by="owner-test",
                approved_at=NOW.isoformat(),
                private_key_path=self.private,
                public_key_path=self.public,
            )
        plan_file = directory / name
        plan_file.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        return plan_file, activation_file, plan

    def real_activation_loader(self):
        def loader(path=None):
            target = Path(path) if path else week9_artifact.ACTIVATION_PATH
            reasons = week9_artifact.verify_activation(target, public_key_path=self.public)
            if reasons:
                raise week9_artifact.ActivationError("; ".join(reasons), code="PRODUCTION_NOT_ACTIVATED")
            return week9_artifact._verified_activation_for_tests(
                json.loads(target.read_text(encoding="utf-8"))
            )
        return loader

    def run_standalone(self, plan_file, activation_file, out_dir, *, execute=False,
                       verify_only=False, canvas=None):
        with mock.patch.object(
            week9_artifact, "assert_activated", side_effect=self.real_activation_loader(),
        ):
            return fpr.run_release(
                plan_path=plan_file,
                activation_path=activation_file,
                out_dir=out_dir,
                canvas=canvas or self.client,
                execute=execute,
                verify_only=verify_only,
                private_key_path=self.private,
                public_key_path=self.public,
                replay_authority_override=self.replay,
                clock=lambda: NOW,
            )


class TestFrontPageAuthorization(FrontPageBase):
    def test_valid_exact_front_page_capability_is_accepted(self):
        record = self.issue_front()
        self.assertEqual(auth.verify_capability(record, public_key_path=self.public, now=NOW), [])
        self.assertEqual(record["scope"], "FRONT_PAGE_BODY_UPDATE")
        self.assertEqual(record["operation"], "UPDATE_FRONT_PAGE_BODY")
        self.assertEqual(record["target"]["pageId"], PAGE_ID)
        self.assertEqual(record["beforeStateSha256"], sha_text(BEFORE))
        self.assertEqual(record["payloadSha256"], sha_text(AFTER))

    def test_generic_page_body_update_still_rejects_front_page_target(self):
        target = self.front_target()
        permissive = week9_artifact._verified_activation_for_tests({
            "artifactIdentity": "artifact-test",
            "releaseStage": scope_module.CONTENT,
            "allowedScopes": sorted(scope_module.CONTENT_SCOPES),
            "allowedCourseIds": sorted(scope_module.CONTENT_COURSES),
            "allowedDescriptorIds": [DESCRIPTOR],
        })
        with mock.patch.object(week9_artifact, "assert_activated", return_value=permissive):
            with self.assertRaises(auth.Week9AuthorityError) as ctx:
                self.issue_front(
                    scope=live.PAGE_BODY_UPDATE, target=target,
                    descriptor=DESCRIPTOR,
                )
        self.assertEqual(ctx.exception.code, "TARGET_INVALID")
        self.assertIn("front page", str(ctx.exception).lower())

    def test_wrong_course_binding_is_refused(self):
        record = self.issue_front(course=26404)
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "TARGET_MISMATCH")
        self.assertEqual(self.put_requests(), [])

    def test_wrong_page_id_binding_is_refused(self):
        record = self.issue_front()
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_front_page_body(COURSE, OTHER_PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "TARGET_MISMATCH")
        self.assertEqual(self.put_requests(), [])

    def test_wrong_descriptor_is_refused_by_signed_activation(self):
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            self.issue_front(descriptor="page:Homeroom:other-page")
        self.assertEqual(ctx.exception.code, "DESCRIPTOR_NOT_IN_ACTIVATION")

    def test_wrong_body_hash_is_refused(self):
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            self.issue_front(payload_sha256=sha_text("<p>different after</p>"))
        self.assertEqual(ctx.exception.code, "PAYLOAD_MISMATCH")

    def test_wrong_before_state_hash_is_refused(self):
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            self.issue_front(before="b" * 64)
        self.assertEqual(ctx.exception.code, "BEFORE_STATE_MISMATCH")

    def test_wrong_manifest_binding_is_refused(self):
        record = self.issue_front(manifest="b" * 64)
        scope = self.make_scope(
            stage=scope_module.FRONT_PAGE_BODY, descriptor_ids=[DESCRIPTOR],
            manifest_sha256="a" * 64, artifact="artifact-test", course_ids={COURSE},
        )
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.issue_scoped_capability(
                release_scope=scope, scope=live.FRONT_PAGE_BODY_UPDATE,
                course_id=COURSE, descriptor_id=DESCRIPTOR, target=self.front_target(),
                payload_sha256=sha_text(AFTER), release_manifest_sha256="c" * 64,
                artifact_identity="artifact-test", before_state_sha256=sha_text(BEFORE),
                private_key_path=self.private, public_key_path=self.public, now=NOW,
            )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_MANIFEST_MISMATCH")
        self.assertTrue(record["signature"])

    def test_invalid_signature_is_rejected(self):
        record = self.issue_front()
        record["signature"] = "AAAA"
        reasons = auth.verify_capability(record, public_key_path=self.public, now=NOW)
        self.assertTrue(reasons)

    def test_expired_capability_is_rejected(self):
        record = self.issue_front()
        later = NOW + timedelta(seconds=1000)
        reasons = auth.verify_capability(record, public_key_path=self.public, now=later)
        self.assertIn("capability has expired", reasons)

    def test_replayed_capability_is_rejected(self):
        record = self.issue_front()
        self.arm_front(record)
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.consume_capability(
                record, replay_authority=self.replay,
                public_key_path=self.public, now=NOW,
            )
        self.assertIn("consumed", str(ctx.exception).lower())

    def test_concurrent_duplicate_consumption_is_rejected(self):
        record = self.issue_front()
        barrier = threading.Barrier(2)
        results = []

        def consume():
            barrier.wait()
            try:
                auth.consume_capability(
                    record, replay_authority=self.replay,
                    public_key_path=self.public, now=NOW,
                )
                results.append("ok")
            except Exception as exc:  # noqa: BLE001
                results.append(getattr(exc, "code", type(exc).__name__))

        threads = [threading.Thread(target=consume) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(results.count("ok"), 1, results)

    def test_wrong_activation_is_rejected(self):
        self.front_activation = week9_artifact._verified_activation_for_tests({
            "artifactIdentity": "artifact-test",
            "releaseStage": scope_module.CONTENT,
            "allowedScopes": sorted(scope_module.CONTENT_SCOPES),
            "allowedCourseIds": sorted(scope_module.CONTENT_COURSES),
            "allowedDescriptorIds": [DESCRIPTOR],
        })
        with mock.patch.object(week9_artifact, "assert_activated", return_value=self.front_activation):
            with self.assertRaises(auth.Week9AuthorityError) as ctx:
                self.issue_front()
        self.assertEqual(ctx.exception.code, "SCOPE_NOT_IN_ACTIVATION")

    def test_wrong_artifact_identity_is_rejected(self):
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            self.issue_front(artifact="other-artifact")
        self.assertEqual(ctx.exception.code, "ARTIFACT_MISMATCH")

    def test_activation_scope_only_allows_front_page_body_update(self):
        self.assertEqual(
            scope_module.STAGE_SCOPES[scope_module.FRONT_PAGE_BODY],
            frozenset({scope_module.authority.FRONT_PAGE_BODY_UPDATE}),
        )
        self.assertNotIn(scope_module.authority.FRONT_PAGE_BODY_UPDATE, scope_module.CONTENT_SCOPES)
        self.assertIn(scopes.OPERATION_UPDATE_FRONT_PAGE_BODY, scopes.OPERATION_ALIASES)

    def test_scoped_capability_rejects_wrong_scope_hash_and_descriptor(self):
        with self.assertRaises(auth.Week9AuthorityError):
            scope = self.make_scope(
                stage=scope_module.FRONT_PAGE_BODY, descriptor_ids=[DESCRIPTOR],
                manifest_sha256="a" * 64, artifact="artifact-test", course_ids={COURSE},
            )
            auth.issue_scoped_capability(
                release_scope=scope, scope=live.PAGE_BODY_UPDATE,
                course_id=COURSE, descriptor_id=DESCRIPTOR, target=self.front_target(),
                payload_sha256=sha_text(AFTER), release_manifest_sha256="a" * 64,
                artifact_identity="artifact-test", before_state_sha256=sha_text(BEFORE),
                private_key_path=self.private, public_key_path=self.public, now=NOW,
            )


class TestFrontPageTransportInvariants(FrontPageBase):
    def test_body_only_update_preserves_front_page_identity(self):
        record = self.issue_front()
        self.arm_front(record)
        receipt = self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(receipt["operation"], "UPDATE_FRONT_PAGE_BODY")
        self.assertEqual(receipt["bodySha256"], sha_text(AFTER))
        self.assertTrue(receipt["published"])
        self.assertTrue(receipt["frontPage"])
        self.assertEqual(receipt["frontPageId"], PAGE_ID)
        self.assertTrue(receipt["frontPagePreserved"])
        self.assertEqual(receipt["readbackMode"], "exact")
        page = self.page_state()
        self.assertTrue(page["front_page"])
        self.assertTrue(page["published"])
        self.assertEqual(page["title"], TITLE)
        self.assertEqual(page["url"], SLUG)
        self.assertEqual(page["body"], AFTER)
        self.assertEqual(self.state.front_pages[COURSE], PAGE_ID)
        puts = self.put_requests()
        self.assertEqual(len(puts), 1)
        import urllib.parse
        fields = urllib.parse.parse_qs(puts[0]["body"].decode())
        self.assertEqual(set(fields), {"wiki_page[body]"})
        self.assertEqual(fields["wiki_page[body]"][0], AFTER)

    def test_semantic_readback_accepts_canvas_stylesheet_injection(self):
        self.state.behaviors["sanitize_page_body"] = True
        record = self.issue_front()
        self.arm_front(record)
        receipt = self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(receipt["readbackMode"], "semantic")
        self.assertFalse(receipt["bodyExact"])
        self.assertTrue(receipt["frontPagePreserved"])
        self.assertTrue(self.page_state()["front_page"])

    def test_different_front_page_blocks_before_write(self):
        self.state.pages[COURSE][OTHER_PAGE_ID]["front_page"] = True
        self.state.pages[COURSE][PAGE_ID]["front_page"] = False
        self.state.front_pages[COURSE] = OTHER_PAGE_ID
        record = self.issue_front()
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_BEFORE_STATE_MISMATCH")
        self.assertEqual(self.put_requests(), [])
        self.assertFalse(self.client.write_attempted())

    def test_front_page_change_between_preflight_and_write_blocks(self):
        record = self.issue_front()
        # Preflight observes the approved Front Page.
        pre = fpr.preflight(self.client, release.Operation(
            descriptorId=DESCRIPTOR, scope=live.FRONT_PAGE_BODY_UPDATE,
            courseId=COURSE, target=self.front_target(), payload=AFTER,
            payloadSha256=sha_text(AFTER),
        ), now=lambda: NOW)
        self.assertEqual(pre["verdict"], "PASS")
        # Front Page moves before the armed write runs.
        self.state.pages[COURSE][OTHER_PAGE_ID]["front_page"] = True
        self.state.pages[COURSE][PAGE_ID]["front_page"] = False
        self.state.front_pages[COURSE] = OTHER_PAGE_ID
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_BEFORE_STATE_MISMATCH")
        self.assertEqual(self.put_requests(), [])

    def test_before_state_change_blocks_before_write(self):
        record = self.issue_front()
        self.state.pages[COURSE][PAGE_ID]["body"] = "<p>teacher edited</p>"
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "BEFORE_STATE_CHANGED")
        self.assertEqual(self.put_requests(), [])

    def test_locked_page_blocks_before_write(self):
        self.state.pages[COURSE][PAGE_ID]["locked_for_user"] = True
        record = self.issue_front()
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "PAGE_LOCKED")
        self.assertEqual(self.put_requests(), [])

    def test_post_write_body_mismatch_is_definitive_failure(self):
        self.state.behaviors["corrupt_page_body"] = True
        record = self.issue_front()
        self.arm_front(record)
        with self.assertRaises(live.PostWriteVerificationError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "READBACK_MISMATCH")
        self.assertTrue(self.client.write_attempted())
        self.assertEqual(len(self.put_requests()), 1)

    def test_post_write_locked_page_is_definitive_failure(self):
        self.state.behaviors["lock_page_after_put"] = True
        record = self.issue_front()
        self.arm_front(record)
        with self.assertRaises(live.PostWriteVerificationError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "PAGE_LOCKED")
        self.assertEqual(len(self.put_requests()), 1)

    def test_post_write_missing_or_backwards_timestamp_is_definitive_failure(self):
        for index, behavior in enumerate(("clear_updated_at_after_put", "rewind_timestamp_after_put")):
            self.replay = replay_authority.FileReplayAuthority(self.tmp / f"replay-ts-{index}")
            self.state.requests.clear()
            self.state.pages[COURSE][PAGE_ID]["body"] = BEFORE
            self.state.pages[COURSE][PAGE_ID]["updated_at"] = "2026-12-12T11:00:00Z"
            self.state.pages[COURSE][PAGE_ID]["front_page"] = True
            self.state.front_pages[COURSE] = PAGE_ID
            self.state.behaviors.clear()
            self.state.behaviors[behavior] = True
            record = self.issue_front()
            self.arm_front(record)
            with self.assertRaises(live.PostWriteVerificationError) as ctx:
                self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
            self.assertEqual(ctx.exception.code, "READBACK_TIMESTAMP_INVALID", behavior)

    def test_already_satisfied_pre_write_branch_does_not_put(self):
        self.state.pages[COURSE][PAGE_ID]["body"] = AFTER
        record = self.issue_front()
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "ALREADY_SATISFIED")
        self.assertEqual(self.put_requests(), [])
        self.assertFalse(self.client.write_attempted())

    def test_front_page_endpoint_naming_target_forbids_generic_update(self):
        self.state.pages[COURSE][PAGE_ID]["front_page"] = False
        self.state.pages[COURSE][OTHER_PAGE_ID]["front_page"] = False
        self.state.front_pages[COURSE] = PAGE_ID
        body = "<p>generic write</p>"
        target = {
            "pageId": PAGE_ID, "slug": SLUG, "title": TITLE,
            "published": True, "frontPage": False,
        }
        permissive = week9_artifact._verified_activation_for_tests({
            "artifactIdentity": "artifact-test",
            "releaseStage": scope_module.CONTENT,
            "allowedScopes": sorted(scope_module.CONTENT_SCOPES),
            "allowedCourseIds": sorted(scope_module.CONTENT_COURSES),
            "allowedDescriptorIds": [DESCRIPTOR],
        })
        with mock.patch.object(week9_artifact, "assert_activated", return_value=permissive):
            record = self.issue_front(
                scope=live.PAGE_BODY_UPDATE, target=target,
                payload_sha256=sha_text(body), before=sha_text(BEFORE),
            )
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_page_body(COURSE, PAGE_ID, body)
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_FORBIDDEN")
        self.assertEqual(self.put_requests(), [])

    def test_front_page_404_requires_structured_status_not_message_text(self):
        with mock.patch.object(
            self.client, "_api_json",
            side_effect=live.Week9LiveError(
                "GET /front_page failed with HTTP 500: body mentions HTTP 404",
                code="CANVAS_HTTP_ERROR", status=502, http_status=500,
            ),
        ):
            with self.assertRaises(live.Week9LiveError):
                self.client._get_front_page_optional(COURSE, live.FRONT_PAGE_BODY_UPDATE)
        with mock.patch.object(
            self.client, "_api_json",
            side_effect=live.Week9LiveError(
                "GET /front_page failed with HTTP 404", code="CANVAS_HTTP_ERROR",
                status=502, http_status=404,
            ),
        ):
            self.assertIsNone(self.client._get_front_page_optional(COURSE, live.FRONT_PAGE_BODY_UPDATE))

    def test_front_page_change_after_write_reports_failure_without_restore(self):
        self.state.behaviors["move_front_page_after_put"] = True
        record = self.issue_front()
        self.arm_front(record)
        with self.assertRaises(live.PostWriteVerificationError) as ctx:
            self.client.update_front_page_body(COURSE, PAGE_ID, AFTER)
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_CHANGED")
        self.assertEqual(self.state.front_pages[COURSE], OTHER_PAGE_ID)
        self.assertFalse(self.state.pages[COURSE][PAGE_ID]["front_page"])
        # No automatic restore or second mutation request.
        self.assertEqual(len(self.put_requests()), 1)
        self.assertTrue(self.client.write_attempted())

    def test_generic_page_update_transport_refuses_live_front_page(self):
        body = "<p>generic write</p>"
        target = {
            "pageId": PAGE_ID, "slug": SLUG, "title": TITLE,
            "published": True, "frontPage": False,
        }
        permissive = week9_artifact._verified_activation_for_tests({
            "artifactIdentity": "artifact-test",
            "releaseStage": scope_module.CONTENT,
            "allowedScopes": sorted(scope_module.CONTENT_SCOPES),
            "allowedCourseIds": sorted(scope_module.CONTENT_COURSES),
            "allowedDescriptorIds": [DESCRIPTOR],
        })
        with mock.patch.object(week9_artifact, "assert_activated", return_value=permissive):
            record = self.issue_front(
                scope=live.PAGE_BODY_UPDATE, target=target,
                payload_sha256=sha_text(body), before=sha_text(BEFORE),
            )
        self.arm_front(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.update_page_body(COURSE, PAGE_ID, body)
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_FORBIDDEN")
        self.assertEqual(self.put_requests(), [])


class TestStandalonePlanValidation(FrontPageBase):
    def test_plan_validation_and_owner_approval(self):
        plan_file, activation_file, plan = self.make_plan()
        loaded, _ = weekly_plan.load_standalone_plan(plan_file, require_approved=True)
        self.assertEqual(loaded["planType"], "single-page-update")
        self.assertEqual(weekly_plan.verify_approval(loaded, public_key_path=self.public), [])
        self.assertEqual(weekly_plan.validate_standalone_plan(loaded, require_approved=True), [])
        reasons = week9_artifact.verify_activation(activation_file, public_key_path=self.public)
        self.assertEqual(reasons, [])

    def test_plan_rejects_wrong_page_slug_title_course_and_hashes(self):
        cases = [
            {"target_overrides": {"pageId": "not-numeric"}},
            {"target_overrides": {"slug": "Wrong Slug!"}},
            {"target_overrides": {"title": ""}},
            {"target_overrides": {"published": False}},
            {"target_overrides": {"frontPage": False}},
        ]
        for index, case in enumerate(cases):
            plan_file, _, _ = self.make_plan(approved=False, name=f"bad-{index}.json", **case)
            with self.assertRaises(weekly_plan.WeekPlanError):
                weekly_plan.load_standalone_plan(plan_file)
        plan_file, _, _ = self.make_plan(approved=False, name="bad-course.json")
        plan = json.loads(plan_file.read_text())
        plan["target"]["courseId"] = 99999
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError):
            weekly_plan.load_standalone_plan(plan_file)

    def test_wrong_page_slug_or_title_target_fails_preflight(self):
        for index, overrides in enumerate([
            {"pageId": "123456"},
            {"slug": "wrong-slug"},
            {"title": "Wrong title"},
        ]):
            plan_file, activation_file, _ = self.make_plan(
                name=f"runtime-bad-{index}.json", target_overrides=overrides,
            )
            result = self.run_standalone(
                plan_file, activation_file, self.tmp / f"runtime-bad-{index}", execute=True,
            )
            self.assertEqual(result["verdict"], "FAIL")
            self.assertEqual(self.put_requests(), [])

    def test_plan_wrong_before_and_after_bindings_are_refused_at_runtime(self):
        plan_file, activation_file, _ = self.make_plan(
            name="wrong-before.json", target_overrides={"beforeSha256": "0" * 64},
        )
        result = self.run_standalone(plan_file, activation_file, self.tmp / "wrong-before", execute=True)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(self.put_requests(), [])
        plan_file2, activation_file2, _ = self.make_plan(
            name="wrong-after.json", target_overrides={"afterSha256": "1" * 64},
        )
        with self.assertRaises(PublishingError) as ctx:
            self.run_standalone(plan_file2, activation_file2, self.tmp / "wrong-after", execute=True)
        self.assertEqual(ctx.exception.code, "PAYLOAD_MISMATCH")

    def test_plan_rejects_generic_page_body_update_scope(self):
        plan_file, _, _ = self.make_plan(approved=False, descriptor_scope="PAGE_BODY_UPDATE")
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            weekly_plan.load_standalone_plan(plan_file)
        self.assertIn("FRONT_PAGE_BODY_UPDATE", str(ctx.exception))

    def test_plan_rejects_tampered_content_or_missing_approval(self):
        plan_file, _, _ = self.make_plan()
        plan = json.loads(plan_file.read_text())
        plan["descriptors"][0]["target"]["title"] = "Tampered"
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            weekly_plan.load_standalone_plan(plan_file, require_approved=True)
        self.assertIn("ownerApproval", str(ctx.exception))
        draft_file, _, _ = self.make_plan(name="draft.json", approved=False)
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            weekly_plan.load_standalone_plan(draft_file, require_approved=True)
        self.assertIn("not APPROVED", str(ctx.exception))

    def test_plan_rejects_extra_descriptors_and_assets(self):
        plan_file, _, _ = self.make_plan(approved=False)
        plan = json.loads(plan_file.read_text())
        plan["descriptors"].append(dict(plan["descriptors"][0]))
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError):
            weekly_plan.load_standalone_plan(plan_file)
        plan_file2, _, _ = self.make_plan(name="assets.json", approved=False)
        plan2 = json.loads(plan_file2.read_text())
        plan2["assets"] = [{"descriptorId": "asset:x"}]
        plan_file2.write_text(json.dumps(plan2), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError):
            weekly_plan.load_standalone_plan(plan_file2)

    def test_standalone_plan_with_weekly_looking_code_is_rejected_by_weekly_path(self):
        plan_file, _, _ = self.make_plan(approved=False, name="weekly-code.json")
        plan = json.loads(plan_file.read_text())
        plan["week"] = "Q2W9"
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        self.assertTrue(weekly_plan.validate_plan(plan, week="Q2W9"))
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            weekly_plan.load_plan("Q2W9", path=plan_file)
        self.assertEqual(ctx.exception.code, "WEEK_PLAN_INVALID")

    def test_owner_approval_binds_orchestrator(self):
        plan_file, _, _ = self.make_plan()
        plan = json.loads(plan_file.read_text())
        original = weekly_build.orchestrator_sha256()
        plan["ownerApproval"]["orchestratorSha256"] = "0" * 64
        plan_file.write_text(json.dumps(plan), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            weekly_plan.load_standalone_plan(plan_file, require_approved=True)
        self.assertIn("orchestrator", str(ctx.exception))
        self.assertEqual(original, weekly_build.orchestrator_sha256())


class TestStandaloneRelease(FrontPageBase):
    def test_preflight_only_reads_and_execute_updates_once(self):
        plan_file, activation_file, _ = self.make_plan()
        out = self.tmp / "release-preflight"
        result = self.run_standalone(plan_file, activation_file, out, execute=False)
        self.assertEqual(result["verdict"], "PASS", result)
        self.assertEqual(self.put_requests(), [])
        self.assertTrue((out / "front-page-preflight.json").exists())
        self.assertEqual((out / "front-page-preflight.json").stat().st_size > 0, True)
        execute_out = self.tmp / "release-execute"
        result = self.run_standalone(plan_file, activation_file, execute_out, execute=True)
        self.assertEqual(result["verdict"], "PASS", result)
        packet = result["packet"]
        self.assertEqual(packet["status"], "VERIFIED")
        self.assertEqual(packet["mutationCount"], 1)
        self.assertEqual(packet["beforeStateSha256"], sha_text(BEFORE))
        self.assertEqual(packet["approvedAfterSha256"], sha_text(AFTER))
        self.assertEqual(packet["target"]["pageId"], PAGE_ID)
        self.assertEqual(packet["target"]["frontPage"], True)
        self.assertEqual(packet["postWriteVerification"]["verdict"], "PASS")
        self.assertEqual(packet["postWriteVerification"]["frontPageId"], PAGE_ID)
        self.assertEqual(self.page_state()["body"], AFTER)
        self.assertTrue(self.page_state()["published"])
        self.assertTrue(self.page_state()["front_page"])
        self.assertEqual(self.page_state()["title"], TITLE)
        self.assertEqual(self.page_state()["url"], SLUG)
        self.assertEqual(self.state.front_pages[COURSE], PAGE_ID)
        puts = self.put_requests()
        self.assertEqual(len(puts), 1)
        import urllib.parse
        fields = urllib.parse.parse_qs(puts[0]["body"].decode())
        self.assertEqual(set(fields), {"wiki_page[body]"})

    def test_verify_mode_reads_independent_live_state(self):
        plan_file, activation_file, _ = self.make_plan()
        out = self.tmp / "verify-release"
        self.run_standalone(plan_file, activation_file, out, execute=True)
        before_writes = len(self.put_requests())
        result = self.run_standalone(plan_file, activation_file, self.tmp / "verify-only",
                                     verify_only=True)
        self.assertEqual(result["verdict"], "PASS", result)
        self.assertEqual(result["verification"]["frontPageId"], PAGE_ID)
        self.assertEqual(result["verification"]["state"], release.ALREADY_SATISFIED)
        self.assertEqual(len(self.put_requests()), before_writes)

    def test_before_state_changed_stops_before_write(self):
        plan_file, activation_file, _ = self.make_plan()
        self.state.pages[COURSE][PAGE_ID]["body"] = "<p>teacher edit</p>"
        result = self.run_standalone(plan_file, activation_file, self.tmp / "changed", execute=True)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(self.put_requests(), [])

    def test_repeated_invocation_after_success_does_not_write_again(self):
        plan_file, activation_file, _ = self.make_plan()
        out = self.tmp / "repeat-release"
        first = self.run_standalone(plan_file, activation_file, out, execute=True)
        self.assertEqual(first["verdict"], "PASS")
        self.assertEqual(len(self.put_requests()), 1)
        second = self.run_standalone(plan_file, activation_file, out, execute=True)
        self.assertEqual(second["verdict"], "WARN", second)
        self.assertEqual(second["packet"]["mutationCount"], 0)
        self.assertEqual(second["packet"]["alreadySatisfied"], 1)
        self.assertEqual(len(self.put_requests()), 1)

    def test_activation_path_must_match_signed_plan(self):
        plan_file, activation_file, _ = self.make_plan()
        other = self.tmp / "other-activation.json"
        other.write_text(activation_file.read_text(), encoding="utf-8")
        with self.assertRaises(PublishingError) as ctx:
            self.run_standalone(plan_file, other, self.tmp / "mismatch")
        self.assertEqual(ctx.exception.code, "ACTIVATION_PATH_MISMATCH")

    def test_wrong_activation_descriptor_is_refused(self):
        plan_file, activation_file, _ = self.make_plan()
        plan = json.loads(plan_file.read_text())
        plan["activationPath"] = str(activation_file.resolve())
        # Build a valid activation for a different descriptor.
        record = week9_artifact.build_activation_record(
            source_revision="synthetic-wrong-descriptor",
            stage=scope_module.FRONT_PAGE_BODY,
            descriptor_ids=["page:Homeroom:other-page"],
            private_key_path=self.private,
            public_key_path=self.public,
        )
        activation_file.write_text(json.dumps(record, indent=2), encoding="utf-8")
        plan["status"] = "DRAFT"
        plan.pop("ownerApproval", None)
        plan["ownerApproval"] = weekly_plan.sign_approval(
            plan, approved_by="owner-test", approved_at=NOW.isoformat(),
            private_key_path=self.private, public_key_path=self.public,
        )
        plan["status"] = "APPROVED"
        plan_file.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        with self.assertRaises(Exception) as ctx:
            self.run_standalone(plan_file, activation_file, self.tmp / "wrong-descriptor", execute=True)
        self.assertIn("DESCRIPTOR", str(getattr(ctx.exception, "code", "")).upper())
        self.assertEqual(self.put_requests(), [])

    def test_wrong_activation_stage_is_refused(self):
        plan_file, activation_file, _ = self.make_plan()
        record = week9_artifact.build_activation_record(
            source_revision="synthetic-wrong-stage",
            stage=scope_module.CONTENT,
            descriptor_ids=[DESCRIPTOR],
            private_key_path=self.private,
            public_key_path=self.public,
        )
        activation_file.write_text(json.dumps(record, indent=2), encoding="utf-8")
        with self.assertRaises(PublishingError) as ctx:
            self.run_standalone(plan_file, activation_file, self.tmp / "wrong-stage")
        self.assertIn(ctx.exception.code, ("ACTIVATION_STAGE_MISMATCH", "ACTIVATION_SCOPE_MISMATCH"))

    def test_readback_mismatch_reports_failure(self):
        plan_file, activation_file, _ = self.make_plan()
        self.state.behaviors["corrupt_page_body"] = True
        result = self.run_standalone(plan_file, activation_file, self.tmp / "corrupt", execute=True)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["packet"]["status"], "FAILED")
        entries = result["packet"]["ledger"]
        self.assertEqual(entries[DESCRIPTOR]["status"], release.FAILED)
        self.assertTrue(entries[DESCRIPTOR]["writeAttempted"])
        self.assertEqual(len(self.put_requests()), 1)

    def test_lost_response_after_applied_write_reconciles_read_only(self):
        plan_file, activation_file, _ = self.make_plan()
        out = self.tmp / "lost-response"
        self.state.behaviors["mutate_then_fail"] = True
        result = self.run_standalone(plan_file, activation_file, out, execute=True)
        self.assertEqual(result["verdict"], "PASS", result)
        self.assertEqual(result["packet"]["status"], "RECONCILED_VERIFIED")
        self.assertEqual(result["packet"]["reconciliation"]["decision"], "VERIFIED_AFTER_READBACK")
        self.assertEqual(result["packet"]["mutationCount"], 1)
        self.assertEqual(len(self.put_requests()), 1)
        self.assertEqual(self.page_state()["body"], AFTER)
        self.assertTrue(self.page_state()["front_page"])

    def test_interrupted_before_application_reports_failure_without_retry(self):
        plan_file, activation_file, _ = self.make_plan()
        self.state.behaviors["fail_page_put_before_apply"] = True
        result = self.run_standalone(plan_file, activation_file, self.tmp / "interrupted", execute=True)
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["packet"]["reconciliation"]["decision"], "NOT_APPLIED")
        self.assertEqual(result["packet"]["ledger"][DESCRIPTOR]["status"], release.UNKNOWN)
        self.assertEqual(self.page_state()["body"], BEFORE)
        self.assertEqual(len(self.put_requests()), 1)

    def test_front_page_moves_after_write_reports_failure_and_never_restores(self):
        plan_file, activation_file, _ = self.make_plan()
        self.state.behaviors["move_front_page_after_put"] = True
        result = self.run_standalone(plan_file, activation_file, self.tmp / "moved", execute=True)
        self.assertEqual(result["verdict"], "FAIL", result)
        self.assertEqual(result["packet"]["status"], "FAILED")
        self.assertEqual(result["packet"]["ledger"][DESCRIPTOR]["status"], release.FAILED)
        self.assertEqual(self.state.front_pages[COURSE], OTHER_PAGE_ID)
        self.assertEqual(len(self.put_requests()), 1)
        self.assertFalse(any("front_page" in r["body"].decode() for r in self.put_requests()))

    def test_corrupt_local_ledger_fails_closed_before_write(self):
        plan_file, activation_file, _ = self.make_plan()
        out = self.tmp / "corrupt-ledger"
        ledger_dir = out / "ledger"
        ledger_dir.mkdir(parents=True, exist_ok=True)
        (ledger_dir / "ledger.json").write_text("{ not json", encoding="utf-8")
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            self.run_standalone(plan_file, activation_file, out, execute=True)
        self.assertEqual(ctx.exception.code, "LEDGER_CORRUPT")
        self.assertEqual(self.put_requests(), [])

    def test_preflight_on_already_updated_page_writes_no_packet(self):
        plan_file, activation_file, _ = self.make_plan()
        self.run_standalone(plan_file, activation_file, self.tmp / "done", execute=True)
        out = self.tmp / "preflight-done"
        result = self.run_standalone(plan_file, activation_file, out, execute=False)
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["report"]["identity"]["state"], release.ALREADY_SATISFIED)
        self.assertFalse((out / "front-page-packet.json").exists())
        self.assertEqual(len(self.put_requests()), 1)

    def test_live_release_requires_prompt_free_keychain_authority(self):
        plan_file, activation_file, _ = self.make_plan()
        fake_authority = replay_authority.FileReplayAuthority(self.tmp / "not-keychain")
        with mock.patch.object(
            week9_artifact, "assert_activated", side_effect=self.real_activation_loader(),
        ), mock.patch.object(keychain_claims, "default_authority", return_value=fake_authority):
            with self.assertRaises(PublishingError) as ctx:
                fpr.run_release(
                    plan_path=plan_file,
                    activation_path=activation_file,
                    out_dir=self.tmp / "authority-gate",
                    canvas=self.client,
                    execute=True,
                    private_key_path=self.private,
                    public_key_path=self.public,
                    replay_authority_override=None,
                    clock=lambda: NOW,
                )
        self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_REQUIRED")
        self.assertEqual(self.put_requests(), [])

    def test_backup_refuses_moved_front_page(self):
        plan_file, activation_file, plan = self.make_plan()
        ops = fpr.build_operations(plan, plan_file)
        self.state.pages[COURSE][OTHER_PAGE_ID]["front_page"] = True
        self.state.pages[COURSE][PAGE_ID]["front_page"] = False
        self.state.front_pages[COURSE] = OTHER_PAGE_ID
        with self.assertRaises(PublishingError) as ctx:
            fpr.backup_page(self.tmp / "backup-moved", ops[0], self.client)
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_BEFORE_STATE_MISMATCH")
        self.assertFalse((self.tmp / "backup-moved" / "backups").exists())


class TestLegacyApprovalScopeLayer(FrontPageBase):
    def test_approval_scope_accepts_front_page_body_update_and_keeps_generic_restriction(self):
        self.assertEqual(
            scopes.definition(scopes.FRONT_PAGE_BODY_UPDATE)["operation"],
            scopes.OPERATION_UPDATE_FRONT_PAGE_BODY,
        )
        self.assertEqual(
            scopes.scope_for_operation(scopes.OPERATION_UPDATE_FRONT_PAGE_BODY),
            scopes.FRONT_PAGE_BODY_UPDATE,
        )
        candidate = models.freeze_candidate(
            week="FP-APPROVAL",
            plan={"theme": {"id": "christmas-evergreen"}, "layout": "classic", "design": {}},
            preview={
                "html": AFTER,
                "printPreview": "<html></html>",
                "fingerprint": {
                    "contentHash": sha_text(AFTER), "structureHash": "s", "sectionCount": 1, "linkCount": 0,
                },
                "printFingerprint": {"sourceFingerprint": sha_text(AFTER)},
                "summary": {"validationResult": "PASS", "checks": [], "sections": {"missing": []}},
            },
            preparation={"events": [], "eventSummary": {}, "sources": []},
            target={
                "courseId": COURSE, "pageId": PAGE_ID, "pageSlug": SLUG,
                "pageTitle": TITLE, "published": True, "frontPage": True,
                "baselineBodySha256": sha_text(BEFORE),
            },
        )
        with self.assertRaises(PublishingError) as ctx:
            approvals.approve_operation(
                candidate["candidateId"], scopes.PAGE_BODY_UPDATE,
                operation=scopes.OPERATION_UPDATE_PAGE_BODY,
                expected_before_state_sha256=sha_text(BEFORE),
            )
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_SCOPE")
        approval = approvals.approve_operation(
            candidate["candidateId"], scopes.FRONT_PAGE_BODY_UPDATE,
            operation=scopes.OPERATION_UPDATE_FRONT_PAGE_BODY,
            expected_before_state_sha256=sha_text(BEFORE),
        )
        self.assertTrue(approval["preserveFrontPage"])
        live_target = {
            "courseId": COURSE, "pageId": PAGE_ID, "pageSlug": SLUG,
            "pageTitle": TITLE, "published": True, "frontPage": True,
            "baselineBodySha256": sha_text(BEFORE),
        }
        valid = approvals.validate_operation_approval(
            candidate, scopes.FRONT_PAGE_BODY_UPDATE,
            operation=scopes.OPERATION_UPDATE_FRONT_PAGE_BODY,
            now=NOW, target=live_target, before_state_sha256=sha_text(BEFORE),
        )
        self.assertTrue(valid["valid"], valid)
        moved = dict(live_target, frontPage=False)
        invalid = approvals.validate_operation_approval(
            candidate, scopes.FRONT_PAGE_BODY_UPDATE,
            operation=scopes.OPERATION_UPDATE_FRONT_PAGE_BODY,
            now=NOW, target=moved, before_state_sha256=sha_text(BEFORE),
        )
        self.assertFalse(invalid["valid"])
        with self.assertRaises(PublishingError) as ctx:
            scopes.assert_operation(scopes.PAGE_BODY_UPDATE, scopes.OPERATION_UPDATE_FRONT_PAGE_BODY)
        self.assertEqual(ctx.exception.code, "WRONG_OPERATION_SCOPE")
        with self.assertRaises(PublishingError) as ctx:
            scopes.assert_operation(scopes.FRONT_PAGE_BODY_UPDATE, scopes.OPERATION_UPDATE_PAGE_BODY)
        self.assertEqual(ctx.exception.code, "WRONG_OPERATION_SCOPE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
