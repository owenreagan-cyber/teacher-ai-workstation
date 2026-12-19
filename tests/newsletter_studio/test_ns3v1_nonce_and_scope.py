#!/usr/bin/env python3
"""NS3-V.1 regression tests: no manual nonce, explicit release scope.

These tests prove the normal publishing path does not read a user-entered nonce,
that automatically generated nonces are technical binding values rather than
owner approval, and that the existing Ed25519/replay/readback controls still
fail closed. They use the isolated fake Canvas server and a file replay
authority; the real login Keychain is never queried or modified.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import shutil
import stat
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
    replay_authority,
    week9_artifact,
    week9_live_authority as auth,
    week9_live_release as release,
    week9_live_transport as live,
    week9_stage_a as stage_a_policy,
    week9_stage_a_runner as runner,
)
from scripts.newsletter_studio.publishing.models import sha_text  # noqa: E402

STAGE_A_COURSE = 26429
REAL_PUBLIC = REPO / "config/curriculum/canvas/production-release-authorization-public-key.pem"

FAKE_DATA = {
    "spirit-twinkle-tuesday": b"\x89PNG\r\n\x1a\n" + b"twinkle" * 8,
    "spirit-winter-wonderland-wednesday": b"\x89PNG\r\n\x1a\n" + b"winter" * 8,
    "spirit-tinsel-toes-thursday": b"\x89PNG\r\n\x1a\n" + b"tinsel" * 8,
    "spirit-festive-friday": b"\x89PNG\r\n\x1a\n" + b"festive" * 8,
    "winter-minute-to-win-it-family-picnic": b"\x89PNG\r\n\x1a\n" + b"picnic" * 8,
}
FAKE_PINS = {
    name: {
        "filename": f"{name}.png",
        "mime": "image/png",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    for name, data in FAKE_DATA.items()
}


class _CancellingAuthority:
    kind = "test-cancel"

    def __init__(self) -> None:
        self.calls = 0
        self.release_calls = 0

    def consume(self, record, *, actor="production-release"):
        self.calls += 1
        raise replay_authority.ReplayAuthorityError(
            "owner cancelled Keychain access", code="REPLAY_AUTHORITY_UNAVAILABLE",
        )

    def release_candidate(self, record, *, proof, claim_token=""):
        self.release_calls += 1
        return False


class NS3V1Base(NS3TBase):
    def executor_for(self, *, op, scope_stage=scope_module.CONTENT, scope_course=26404,
                     scope_descriptors=None, authority=None):
        scope_course_ids = (
            {scope_course} if isinstance(scope_course, int) else set(scope_course)
        )
        manifest = self.tmp / "ns3v1-manifest.json"
        manifest.write_text(json.dumps({
            "release": "ns3v1",
            "descriptors": [release.Week9LiveRelease.manifest_entry(op)],
        }), encoding="utf-8")
        manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        ledger = release.ReleaseLedger(
            self.tmp / "ns3v1-ledger", release_id="ns3v1",
            manifest_sha256=manifest_sha, artifact_identity="artifact-test",
        )
        patcher = mock.patch.object(
            week9_artifact, "assert_activated",
            return_value=self.fake_activation(
                stage=scope_stage,
                descriptor_ids=scope_descriptors or [op.descriptorId],
                course_ids=scope_course_ids,
            ),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        release_scope = self.make_scope(
            stage=scope_stage,
            descriptor_ids=scope_descriptors or [op.descriptorId],
            manifest_sha256=manifest_sha,
            artifact="artifact-test",
            course_ids=scope_course_ids,
        )
        return release.Week9LiveRelease(
            canvas=self.client,
            ledger=ledger,
            release_manifest_path=manifest,
            artifact_identity="artifact-test",
            allowed_scopes=scope_module.STAGE_SCOPES[scope_stage],
            release_scope=release_scope,
            private_key_path=self.private,
            public_key_path=self.public,
            replay_authority=authority or self.replay,
            clock=lambda: NOW,
        )

    def scoped_page_record(self, op, *, manifest_sha256="a" * 64):
        scope = self.make_scope(
            stage=scope_module.CONTENT, descriptor_ids=[op.descriptorId],
            manifest_sha256=manifest_sha256, artifact="artifact-test",
            course_ids={op.courseId},
        )
        record = auth.issue_scoped_capability(
            release_scope=scope, scope=op.scope, course_id=op.courseId,
            descriptor_id=op.descriptorId, target=op.target,
            payload_sha256=op.payloadSha256, release_manifest_sha256=manifest_sha256,
            artifact_identity="artifact-test",
            before_state_sha256=sha_text("<p>placeholder</p>"),
            private_key_path=self.private, public_key_path=self.public, now=NOW,
        )
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        return record, scope

    def page_op(self, *, descriptor="page:ns3v1"):
        body = "<p>ns3v1 body</p>"
        return release.Operation(
            descriptorId=descriptor, scope=live.PAGE_BODY_UPDATE, courseId=26404,
            target=self.page_target(), payload=body, payloadSha256=sha_text(body),
        )


class TestNonceGeneration(NS3V1Base):
    def test_internal_nonces_are_unpredictable_and_unique(self):
        nonces = [auth.generate_approval_nonce() for _ in range(1000)]
        self.assertEqual(len(set(nonces)), 1000)
        self.assertTrue(all(len(nonce) >= 32 for nonce in nonces))
        self.assertTrue(all(not any(char.isspace() for char in nonce) for nonce in nonces))

    def test_scoped_capabilities_use_distinct_internal_nonces(self):
        op = self.page_op()
        scope = self.make_scope(
            stage=scope_module.CONTENT, descriptor_ids=[op.descriptorId],
            manifest_sha256="a" * 64, artifact="artifact-test",
        )
        first = auth.issue_scoped_capability(
            release_scope=scope, scope=op.scope, course_id=op.courseId,
            descriptor_id=op.descriptorId, target=op.target,
            payload_sha256=op.payloadSha256, release_manifest_sha256="a" * 64,
            artifact_identity="artifact-test", before_state_sha256=sha_text("<p>placeholder</p>"),
            private_key_path=self.private, public_key_path=self.public, now=NOW,
        )
        second = auth.issue_scoped_capability(
            release_scope=scope, scope=op.scope, course_id=op.courseId,
            descriptor_id=op.descriptorId, target=op.target,
            payload_sha256=op.payloadSha256, release_manifest_sha256="a" * 64,
            artifact_identity="artifact-test", before_state_sha256=sha_text("<p>placeholder</p>"),
            private_key_path=self.private, public_key_path=self.public, now=NOW,
        )
        self.assertNotEqual(first["approvalNonceSha256"], second["approvalNonceSha256"])
        self.assertNotEqual(first["capabilityId"], second["capabilityId"])
        self.assertEqual(first["releaseScopeSha256"], scope.scope_sha256())
        self.assertEqual(second["releaseScopeSha256"], scope.scope_sha256())

    def test_normal_runner_source_has_no_nonce_prompt_or_option(self):
        source = inspect.getsource(runner)
        self.assertNotIn("getpass", source)
        self.assertNotIn("Owner approval nonce", source)
        self.assertNotIn("--nonce", source)
        self.assertNotIn("nonce_file", source)
        self.assertNotIn("approval_nonce", source)

    def test_random_nonce_alone_cannot_issue_a_capability(self):
        op = self.page_op()
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.issue_scoped_capability(
                release_scope=None, scope=op.scope, course_id=op.courseId,
                descriptor_id=op.descriptorId, target=op.target,
                payload_sha256=op.payloadSha256, release_manifest_sha256="a" * 64,
                artifact_identity="artifact-test",
                private_key_path=self.private, public_key_path=self.public, now=NOW,
            )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_REQUIRED")


class TestReleaseScopeBoundary(NS3V1Base):
    def test_missing_trusted_release_scope_fails_closed(self):
        op = self.page_op()
        manifest = self.tmp / "missing-scope-manifest.json"
        manifest.write_text(json.dumps({
            "descriptors": [release.Week9LiveRelease.manifest_entry(op)],
        }), encoding="utf-8")
        ledger = release.ReleaseLedger(
            self.tmp / "missing-scope-ledger", release_id="missing",
            manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
            artifact_identity="artifact-test",
        )
        with mock.patch.object(
            week9_artifact, "assert_activated",
            return_value=self.fake_activation(
                stage=scope_module.CONTENT,
                descriptor_ids=[op.descriptorId],
                course_ids={26404},
            ),
        ):
            with self.assertRaises(release.ReleaseBlocked) as ctx:
                release.Week9LiveRelease(
                    canvas=self.client, ledger=ledger, release_manifest_path=manifest,
                    artifact_identity="artifact-test",
                    allowed_scopes=scope_module.CONTENT_SCOPES,
                    release_scope=None,
                    private_key_path=self.private, public_key_path=self.public,
                    replay_authority=self.replay, clock=lambda: NOW,
                )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_REQUIRED")
        self.assertEqual(self.server.state.requests, [])

    def test_release_scope_cannot_be_constructed_directly(self):
        with self.assertRaises(scope_module.ReleaseScopeError) as ctx:
            scope_module.ReleaseScope(
                approval_id="rel-scope-forged",
                stage=scope_module.ASSETS,
                course_ids=frozenset({STAGE_A_COURSE}),
                allowed_scopes=scope_module.ASSET_SCOPES,
                descriptor_ids=frozenset({"folder:top"}),
                release_manifest_sha256="a" * 64,
                artifact_identity="artifact-test",
                issued_at=NOW.isoformat(),
            )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_UNSEALED")

    def test_release_scope_rejects_a_widened_or_wrong_stage(self):
        with self.assertRaises(scope_module.ReleaseScopeError) as ctx:
            scope_module.authorize_release_scope(
                stage=scope_module.ASSETS, course_ids={STAGE_A_COURSE},
                allowed_scopes=auth.ALLOWED_SCOPES,
                descriptor_ids=["folder:top"],
                release_manifest_sha256="a" * 64, artifact_identity="artifact-test",
                now=NOW,
            )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_SET_MISMATCH")
        with self.assertRaises(scope_module.ReleaseScopeError) as ctx:
            scope_module.authorize_release_scope(
                stage=scope_module.ASSETS, course_ids={26404},
                allowed_scopes=scope_module.ASSET_SCOPES,
                descriptor_ids=["folder:top"],
                release_manifest_sha256="a" * 64, artifact_identity="artifact-test",
                now=NOW,
            )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_COURSE_NOT_APPROVED")

    def test_stage_a_scope_rejects_a_non_approved_descriptor_set(self):
        with self.assertRaises(stage_a_policy.StageAPolicyError) as ctx:
            stage_a_policy.stage_a_release_scope(
                release_manifest_sha256="a" * 64,
                artifact_identity="artifact-test",
                descriptor_ids=["folder:top"],
                now=NOW,
            )
        self.assertEqual(ctx.exception.code, "STAGE_A_DESCRIPTOR_SET_CHANGED")

    def test_scoped_issuance_rejects_a_duck_typed_scope(self):
        class FakeScope:
            release_manifest_sha256 = "a" * 64
            artifact_identity = "artifact-test"

            def assert_operation(self, **kwargs):
                return None

        op = self.page_op()
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.issue_scoped_capability(
                release_scope=FakeScope(), scope=op.scope, course_id=op.courseId,
                descriptor_id=op.descriptorId, target=op.target,
                payload_sha256=op.payloadSha256, release_manifest_sha256="a" * 64,
                artifact_identity="artifact-test", before_state_sha256=sha_text("<p>placeholder</p>"),
                private_key_path=self.private, public_key_path=self.public, now=NOW,
            )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_REQUIRED")

    def test_checked_in_activation_is_stage_a_only(self):
        with mock.patch.object(week9_artifact.ed25519, "PUBLIC_KEY_PATH", REAL_PUBLIC):
            record = json.loads(week9_artifact.ACTIVATION_PATH.read_text(encoding="utf-8"))
            reasons = week9_artifact.verify_activation()
            # The historical Q2W9 asset activation is preserved byte-for-byte.
            # The NS3 front-page runtime change intentionally invalidates its
            # component hashes; verification must fail closed on components and
            # still accept its Ed25519 signature.
            self.assertTrue(reasons)
            self.assertTrue(any("does not match the certified artifact" in reason for reason in reasons))
            self.assertFalse(any("signature" in reason.lower() for reason in reasons))
            activation = week9_artifact._verified_activation_for_tests(record)
            self.assertEqual(activation["releaseStage"], scope_module.ASSETS)
            with mock.patch.object(week9_artifact, "assert_activated", return_value=activation):
                with self.assertRaises(scope_module.ReleaseScopeError) as ctx:
                    scope_module.authorize_release_scope(
                        stage=scope_module.CONTENT,
                        course_ids=scope_module.CONTENT_COURSES,
                        allowed_scopes=scope_module.CONTENT_SCOPES,
                        descriptor_ids=["page:math"],
                        release_manifest_sha256="a" * 64,
                        artifact_identity=activation["artifactIdentity"],
                        now=NOW,
                    )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_STAGE_MISMATCH")

    def test_stage_a_activation_rejects_a_content_scope(self):
        activation = self.fake_activation(
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            course_ids={STAGE_A_COURSE},
        )
        with mock.patch.object(week9_artifact, "assert_activated", return_value=activation):
            with self.assertRaises(scope_module.ReleaseScopeError) as ctx:
                scope_module.authorize_release_scope(
                    stage=scope_module.CONTENT,
                    course_ids=scope_module.CONTENT_COURSES,
                    allowed_scopes=scope_module.CONTENT_SCOPES,
                    descriptor_ids=["page:math"],
                    release_manifest_sha256="a" * 64,
                    artifact_identity="artifact-test",
                    now=NOW,
                )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_STAGE_MISMATCH")

    def test_legacy_issuance_cannot_escape_the_signed_stage(self):
        op = self.page_op()
        activation = self.fake_activation(
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            course_ids={STAGE_A_COURSE},
        )
        nonce = "x" * 32
        with mock.patch.object(week9_artifact, "assert_activated", return_value=activation):
            with self.assertRaises(auth.Week9AuthorityError) as ctx:
                auth.issue_capability(
                    scope=op.scope, course_id=op.courseId, descriptor_id=op.descriptorId,
                    target=op.target, payload_sha256=op.payloadSha256,
                    release_manifest_sha256="a" * 64, artifact_identity="artifact-test",
                    approval_nonce=nonce,
                    confirmation=auth.confirm_phrase(op.scope, op.courseId, op.target, nonce),
                    private_key_path=self.private, public_key_path=self.public, now=NOW,
                )
        self.assertEqual(ctx.exception.code, "SCOPE_NOT_IN_ACTIVATION")

    def test_forged_scope_cannot_escape_the_signed_activation(self):
        forged = object.__new__(scope_module.ReleaseScope)
        for key, value in {
            "approval_id": "rel-scope-forged",
            "stage": scope_module.ASSETS,
            "course_ids": frozenset({STAGE_A_COURSE}),
            "allowed_scopes": scope_module.ASSET_SCOPES,
            "descriptor_ids": frozenset({"folder:evil"}),
            "release_manifest_sha256": "a" * 64,
            "artifact_identity": "artifact-test",
            "issued_at": NOW.isoformat(),
            "issuer": scope_module.ISSUER,
        }.items():
            object.__setattr__(forged, key, value)
        activation = self.fake_activation(
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            course_ids={STAGE_A_COURSE},
        )
        with mock.patch.object(week9_artifact, "assert_activated", return_value=activation):
            with self.assertRaises(auth.Week9AuthorityError) as ctx:
                auth.issue_scoped_capability(
                    release_scope=forged, scope=live.COURSE_FOLDER_CREATE,
                    course_id=STAGE_A_COURSE, descriptor_id="folder:evil",
                    target={"folderPath": "Course Files / Evil"}, payload_sha256=sha_text("evil"),
                    release_manifest_sha256="a" * 64, artifact_identity="artifact-test",
                    private_key_path=self.private, public_key_path=self.public, now=NOW,
                )
        self.assertEqual(ctx.exception.code, "DESCRIPTOR_NOT_IN_ACTIVATION")

    def test_forged_activation_dict_is_rejected_by_the_transport(self):
        op = self.page_op()
        record, _scope = self.scoped_page_record(op)
        forged = live.Week9LiveCanvas(
            base_url=self.server.base_url, token="SECRET-TOKEN",
            api_host="127.0.0.1", allow_loopback=True, clock=lambda: NOW,
            allowed_scopes=scope_module.CONTENT_SCOPES,
            activation={
                "releaseStage": scope_module.CONTENT,
                "allowedScopes": sorted(auth.ALLOWED_SCOPES),
                "allowedCourseIds": sorted(auth.APPROVED_COURSE_IDS),
                "allowedDescriptorIds": [op.descriptorId],
            },
            production=True,
        )
        with self.assertRaises(live.Week9LiveError) as ctx:
            forged.arm(record)
        self.assertEqual(ctx.exception.code, "ACTIVATION_UNVERIFIED")

    def test_production_transport_without_activation_fails_closed(self):
        op = self.page_op()
        record, _scope = self.scoped_page_record(op)
        transport = live.Week9LiveCanvas(
            base_url=self.server.base_url, token="SECRET-TOKEN",
            api_host="127.0.0.1", allow_loopback=True, clock=lambda: NOW,
            allowed_scopes=scope_module.CONTENT_SCOPES,
            production=True,
        )
        with self.assertRaises(live.Week9LiveError) as ctx:
            transport.arm(record)
        self.assertEqual(ctx.exception.code, "ACTIVATION_REQUIRED")

    def test_stage_a_arbitrary_target_is_rejected_by_issuance(self):
        op = self.page_op()
        activation = self.fake_activation(
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            course_ids={STAGE_A_COURSE},
        )
        nonce = "y" * 32
        with mock.patch.object(week9_artifact, "assert_activated", return_value=activation):
            with self.assertRaises(auth.Week9AuthorityError) as ctx:
                auth.issue_capability(
                    scope=live.COURSE_FOLDER_CREATE, course_id=STAGE_A_COURSE,
                    descriptor_id="folder:top",
                    target={"folderPath": "Course Files / NOT-APPROVED"},
                    payload_sha256=sha_text("arbitrary"),
                    release_manifest_sha256="a" * 64, artifact_identity="artifact-test",
                    approval_nonce=nonce,
                    confirmation=auth.confirm_phrase(
                        live.COURSE_FOLDER_CREATE, STAGE_A_COURSE,
                        {"folderPath": "Course Files / NOT-APPROVED"}, nonce,
                    ),
                    private_key_path=self.private, public_key_path=self.public, now=NOW,
                )
        self.assertEqual(ctx.exception.code, "STAGE_A_TARGET_NOT_ALLOWED")

    def test_transport_arm_rejects_a_scope_hash_mismatch(self):
        op = self.page_op()
        record, _scope = self.scoped_page_record(op)
        transport = live.Week9LiveCanvas(
            base_url=self.server.base_url, token="SECRET-TOKEN",
            api_host="127.0.0.1", allow_loopback=True, clock=lambda: NOW,
            allowed_scopes=scope_module.CONTENT_SCOPES,
            activation=self.fake_activation(
                stage=scope_module.CONTENT, descriptor_ids=[op.descriptorId],
                course_ids={op.courseId},
            ),
        )
        with self.assertRaises(live.Week9LiveError) as ctx:
            transport.arm(record, expected_scope_sha256="0" * 64)
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_FINGERPRINT_MISMATCH")

    def test_transport_arm_requires_a_release_scope_binding(self):
        op = self.page_op()
        legacy = self.issue(
            scope=op.scope, target=op.target, payload_sha256=op.payloadSha256,
            before=sha_text("<p>placeholder</p>"),
        )
        staged = live.Week9LiveCanvas(
            base_url=self.server.base_url, token="SECRET-TOKEN",
            api_host="127.0.0.1", allow_loopback=True, clock=lambda: NOW,
            allowed_scopes=scope_module.CONTENT_SCOPES,
            activation=self.fake_activation(
                stage=scope_module.ASSETS,
                descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
                course_ids={STAGE_A_COURSE},
            ),
        )
        with self.assertRaises(live.Week9LiveError) as ctx:
            staged.arm(legacy)
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_REQUIRED")

    def test_transport_arm_rejects_a_capability_outside_the_signed_stage(self):
        op = self.page_op()
        scope = self.make_scope(
            stage=scope_module.CONTENT, descriptor_ids=[op.descriptorId],
            manifest_sha256="a" * 64, artifact="artifact-test",
            course_ids={op.courseId},
        )
        record = auth.issue_scoped_capability(
            release_scope=scope, scope=op.scope, course_id=op.courseId,
            descriptor_id=op.descriptorId, target=op.target,
            payload_sha256=op.payloadSha256, release_manifest_sha256="a" * 64,
            artifact_identity="artifact-test",
            before_state_sha256=sha_text("<p>placeholder</p>"),
            private_key_path=self.private, public_key_path=self.public, now=NOW,
        )
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        staged = live.Week9LiveCanvas(
            base_url=self.server.base_url, token="SECRET-TOKEN",
            api_host="127.0.0.1", allow_loopback=True, clock=lambda: NOW,
            allowed_scopes=scope_module.CONTENT_SCOPES,
            activation=self.fake_activation(
                stage=scope_module.ASSETS,
                descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
                course_ids={STAGE_A_COURSE},
            ),
        )
        with self.assertRaises(live.Week9LiveError) as ctx:
            staged.arm(record)
        self.assertEqual(ctx.exception.code, "SCOPE_NOT_IN_ACTIVATION")

    def test_stage_a_scope_cannot_execute_stage_c(self):
        scope = self.make_scope(
            stage=scope_module.ASSETS,
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            manifest_sha256="a" * 64, artifact="artifact-test",
            course_ids={STAGE_A_COURSE},
        )
        with self.assertRaises(scope_module.ReleaseScopeError) as ctx:
            scope.assert_operation(
                descriptor_id="folder:top", scope=live.PAGE_BODY_UPDATE,
                course_id=STAGE_A_COURSE,
            )
        self.assertEqual(ctx.exception.code, "RELEASE_SCOPE_SCOPE_NOT_ALLOWED")

    def test_changed_target_or_payload_fails(self):
        op = self.page_op()
        scope = self.make_scope(
            stage=scope_module.CONTENT, descriptor_ids=[op.descriptorId],
            manifest_sha256="a" * 64, artifact="artifact-test",
        )
        record = auth.issue_scoped_capability(
            release_scope=scope, scope=op.scope, course_id=op.courseId,
            descriptor_id=op.descriptorId, target=op.target,
            payload_sha256=op.payloadSha256, release_manifest_sha256="a" * 64,
            artifact_identity="artifact-test", before_state_sha256=sha_text("<p>placeholder</p>"),
            private_key_path=self.private, public_key_path=self.public, now=NOW,
        )
        record["target"] = dict(record["target"], title="Changed title")
        reasons = auth.verify_capability(record, public_key_path=self.public, now=NOW)
        self.assertTrue(any("modified" in reason or "signature" in reason for reason in reasons))

    def test_invalid_signature_fails_closed(self):
        op = self.page_op()
        scope = self.make_scope(
            stage=scope_module.CONTENT, descriptor_ids=[op.descriptorId],
            manifest_sha256="a" * 64, artifact="artifact-test",
        )
        record = auth.issue_scoped_capability(
            release_scope=scope, scope=op.scope, course_id=op.courseId,
            descriptor_id=op.descriptorId, target=op.target,
            payload_sha256=op.payloadSha256, release_manifest_sha256="a" * 64,
            artifact_identity="artifact-test", before_state_sha256=sha_text("<p>placeholder</p>"),
            private_key_path=self.private, public_key_path=self.public, now=NOW,
        )
        record["signature"] = "AAAA"
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.consume_capability(record, replay_authority=self.replay,
                                    public_key_path=self.public, now=NOW)
        self.assertEqual(ctx.exception.code, "CAPABILITY_INVALID")

    def test_replayed_capability_fails_closed(self):
        op = self.page_op()
        scope = self.make_scope(
            stage=scope_module.CONTENT, descriptor_ids=[op.descriptorId],
            manifest_sha256="a" * 64, artifact="artifact-test",
        )
        record = auth.issue_scoped_capability(
            release_scope=scope, scope=op.scope, course_id=op.courseId,
            descriptor_id=op.descriptorId, target=op.target,
            payload_sha256=op.payloadSha256, release_manifest_sha256="a" * 64,
            artifact_identity="artifact-test", before_state_sha256=sha_text("<p>placeholder</p>"),
            private_key_path=self.private, public_key_path=self.public, now=NOW,
        )
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.consume_capability(record, replay_authority=self.replay,
                                    public_key_path=self.public, now=NOW)
        self.assertIn("consumed", str(ctx.exception).lower())


class TestKeychainCancellation(NS3V1Base):
    def test_partial_keychain_claim_is_cleaned_up(self):
        class PartialClaimAuthority(replay_authority.KeychainReplayAuthority):
            def __init__(self):
                super().__init__(
                    keychain_path=Path("/nonexistent"),
                    lock_path=WORK / "partial-claim.lock",
                    service="com.teacher-ai-workstation.test.partial",
                )
                self.items = {}
                self.deleted = []

            def _find(self, account):
                return self.items.get(account)

            def _add(self, account, payload):
                if account.startswith("candidate:"):
                    self.items[account] = payload
                    return "added"
                raise replay_authority.ReplayAuthorityError(
                    "owner cancelled Keychain access",
                    code="REPLAY_AUTHORITY_UNAVAILABLE",
                )

            def _delete(self, account):
                self.items.pop(account, None)
                self.deleted.append(account)
                return True

        authority = PartialClaimAuthority()
        record = {
            "authorizationId": "rel-auth-" + "a" * 32,
            "candidateId": "page:ns3v1",
            "operation": "UPDATE_PAGE_BODY",
            "scope": live.PAGE_BODY_UPDATE,
            "courseId": 26404,
        }
        with self.assertRaises(replay_authority.ReplayAuthorityError) as ctx:
            authority.consume(record)
        self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_UNAVAILABLE")
        self.assertEqual(authority.deleted, ["candidate:page_ns3v1:UPDATE_PAGE_BODY"])
        self.assertNotIn("candidate:page_ns3v1:UPDATE_PAGE_BODY", authority.items)

    def test_keychain_cancellation_does_not_retry_or_write(self):
        op = self.page_op()
        cancelling = _CancellingAuthority()
        executor = self.executor_for(op=op, authority=cancelling)
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            executor.execute(op)
        self.assertEqual(ctx.exception.code, "REPLAY_AUTHORITY_UNAVAILABLE")
        self.assertEqual(cancelling.calls, 1)
        self.assertEqual(cancelling.release_calls, 0)
        self.assertEqual(executor.ledger.status(op.descriptorId), release.FAILED)
        mutating = [r for r in self.server.state.requests
                    if r["method"] in ("POST", "PUT", "PATCH", "DELETE")]
        self.assertEqual(mutating, [])


class TestStageARunner(NS3V1Base):
    def setUp(self) -> None:
        super().setUp()
        self.server.state.folders.pop(26404, None)
        self.server.state.folders[STAGE_A_COURSE] = [
            {"id": 430392, "course_id": STAGE_A_COURSE, "full_name": "course files",
             "parent_folder_id": None},
        ]
        self.stage_a_client = live.Week9LiveCanvas(
            base_url=self.server.base_url,
            token="SECRET-TOKEN",
            api_host="127.0.0.1",
            allow_loopback=True,
            clock=lambda: NOW,
            allowed_scopes=stage_a_policy.STAGE_A_SCOPES,
            activation=self.fake_activation(
                stage=scope_module.ASSETS,
                descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
                course_ids={STAGE_A_COURSE},
            ),
        )
        self._pins = mock.patch.object(stage_a_policy, "PINNED_ASSETS", FAKE_PINS)
        self._pins.start()
        self.addCleanup(self._pins.stop)
        self._verify = mock.patch.object(
            stage_a_policy, "verify_asset_bytes", return_value=dict(FAKE_DATA),
        )
        self._verify.start()
        self.addCleanup(self._verify.stop)
        activation = mock.patch.object(
            week9_artifact, "assert_activated",
            return_value=self.fake_activation(
                stage=scope_module.ASSETS,
                descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
                course_ids={STAGE_A_COURSE},
            ),
        )
        activation.start()
        self.addCleanup(activation.stop)
        verify_activation = mock.patch.object(
            week9_artifact, "verify_activation", return_value=[],
        )
        verify_activation.start()
        self.addCleanup(verify_activation.stop)

    def _run(self, out_name: str):
        return runner.run_stage_a(
            canvas=self.stage_a_client,
            artifact_identity="artifact-test",
            assets={name: Path(name) for name in FAKE_DATA},
            out_dir=self.tmp / out_name,
            private_key_path=self.private,
            public_key_path=self.public,
            replay_authority_override=self.replay,
            clock=lambda: NOW,
            source_revision_label="test",
            now=NOW,
        )

    def test_executor_rejects_an_arbitrary_stage_a_target(self):
        ops = runner.build_stage_a(dict(FAKE_DATA))
        ops[0].target = {"folderPath": "Course Files / NOT-APPROVED"}
        manifest = self.tmp / "stage-a-bad-manifest.json"
        manifest.write_text(json.dumps({
            "descriptors": [release.Week9LiveRelease.manifest_entry(op) for op in ops],
        }), encoding="utf-8")
        manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        ledger = release.ReleaseLedger(
            self.tmp / "stage-a-bad-ledger", release_id="q2w9-assets-bad",
            manifest_sha256=manifest_sha, artifact_identity="artifact-test",
        )
        scope = stage_a_policy.stage_a_release_scope(
            release_manifest_sha256=manifest_sha,
            artifact_identity="artifact-test",
            descriptor_ids=stage_a_policy.STAGE_A_DESCRIPTOR_IDS,
            now=NOW,
        )
        executor = release.Week9LiveRelease(
            canvas=self.stage_a_client,
            ledger=ledger,
            release_manifest_path=manifest,
            artifact_identity="artifact-test",
            allowed_scopes=stage_a_policy.STAGE_A_SCOPES,
            release_scope=scope,
            private_key_path=self.private,
            public_key_path=self.public,
            replay_authority=self.replay,
            clock=lambda: NOW,
        )
        before = len(self.server.state.requests)
        with self.assertRaises(release.ReleaseBlocked) as ctx:
            executor.execute(ops[0])
        self.assertEqual(ctx.exception.code, "STAGE_A_TARGET_NOT_ALLOWED")
        self.assertEqual(len(self.server.state.requests), before)

    def test_preflight_verdict_reflects_activation_and_replay_state(self):
        report = runner.preflight(
            self.stage_a_client, "artifact-test",
            assets={name: Path(name) for name in FAKE_DATA},
            replay_status={"available": True, "writePathProven": True},
            source_revision_label="test",
            out_dir=self.tmp / "preflight-clean",
        )
        self.assertEqual(report["verdict"], runner.PASS)
        self.assertTrue(report["activation"]["certified"])
        with mock.patch.object(
            week9_artifact, "verify_activation", return_value=["stale activation"],
        ):
            stale = runner.preflight(
                self.stage_a_client, "artifact-test",
                assets={name: Path(name) for name in FAKE_DATA},
                replay_status={"available": True, "writePathProven": True},
                source_revision_label="test",
                out_dir=self.tmp / "preflight-clean",
            )
        self.assertEqual(stale["verdict"], runner.FAIL)
        self.assertIn("stale activation", stale["reasons"])

    def test_success_writes_packet_with_independent_readback(self):
        result = self._run("stage-a-pass")
        packet = result["packet"]
        self.assertEqual(result["verdict"], runner.PASS)
        self.assertEqual(packet["mutationCount"], 7)
        self.assertEqual(len(packet["files"]), 5)
        self.assertEqual(packet["authorizationMode"], "release-scope")
        self.assertIn("releaseScope", packet)
        self.assertNotIn("nonce", packet)
        for name, record in packet["files"].items():
            self.assertEqual(record["sha256"], FAKE_PINS[name]["sha256"])
            self.assertEqual(record["size"], FAKE_PINS[name]["size"])
            self.assertTrue(record["url"])
        receipt_by_descriptor = {r["descriptorId"]: r for r in packet["receipts"]}
        for name, pin in FAKE_PINS.items():
            receipt = receipt_by_descriptor[f"file:{name}"]["receipt"]
            self.assertEqual(receipt["downloadSha256"], pin["sha256"])
            self.assertEqual(receipt["downloadSize"], pin["size"])
        paths = [r["path"] for r in self.server.state.requests]
        self.assertFalse(any(
            marker in path for path in paths
            for marker in ("/pages", "/front_page", "/assignments", "/discussion_topics")
        ))
        self.assertEqual(packet["ledger"] and sorted({
            entry["status"] for entry in packet["ledger"].values()
        }), [release.VERIFIED])
        packet_path = self.tmp / "stage-a-pass" / "stage-a-packet.json"
        self.assertEqual(stat.S_IMODE(packet_path.stat().st_mode), 0o600)

    def test_second_pass_is_idempotent_warn_without_new_mutations(self):
        self._run("stage-a-first")
        before = len([r for r in self.server.state.requests
                      if r["method"] in ("POST", "PUT", "PATCH", "DELETE")])
        result = self._run("stage-a-second")
        after = len([r for r in self.server.state.requests
                     if r["method"] in ("POST", "PUT", "PATCH", "DELETE")])
        self.assertEqual(result["verdict"], runner.WARN)
        self.assertEqual(result["packet"]["mutationCount"], 0)
        self.assertEqual(result["packet"]["alreadySatisfied"], 7)
        self.assertEqual(len(result["packet"]["files"]), 5)
        self.assertEqual(before, after)


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for case in (
        TestNonceGeneration,
        TestReleaseScopeBoundary,
        TestKeychainCancellation,
        TestStageARunner,
    ):
        suite.addTests(loader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
