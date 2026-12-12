#!/usr/bin/env python3
"""NS3-V.3 regression tests: distinct, signed replay identity per release epoch.

The Epoch 2 live attempt failed with ``RELEASE_ALREADY_EXISTS`` because every
capability keyed its Keychain claim on ``candidateId + operation`` and
``candidateId`` was the operation descriptor id. Epoch 1's UNKNOWN claim for
``folder:top`` therefore blocked the corrected release.

These tests prove the repair:

* Epoch 1 keeps its historical descriptor identity and its existing claim.
* A later epoch uses a distinct identity bound to the release epoch, manifest,
  release scope, artifact and validated recovery evidence.
* A later epoch cannot be issued without recovery evidence.
* A later epoch cannot touch or release an epoch 1 claim.
* Replaying any capability, reusing a claim, or editing the signed epoch
  identity fails closed.
* The runner refuses epoch reuse, skipped epochs, and new epochs without a
  validated UNKNOWN recovery record.

No real Canvas endpoint, owner key, or login Keychain item is used.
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

from tests.newsletter_studio.test_ns3v2_folder_recovery import (  # noqa: E402
    CHILD,
    COURSE,
    FAKE_DATA,
    FAKE_PINS,
    NS3V2Base,
    PARENT,
    ROOT,
    seed_unknown_ledger,
)
from tests.newsletter_studio.test_ns3t_live_transport import NOW, WORK  # noqa: E402
from scripts.newsletter_studio.publishing import (  # noqa: E402
    release_scope as scope_module,
    replay_authority,
    week9_artifact,
    week9_live_authority as auth,
    week9_live_release as release,
    week9_live_transport as live,
    week9_recovery as recovery,
    week9_stage_a as policy,
    week9_stage_a_runner as runner,
)
from scripts.newsletter_studio.publishing.models import sha_payload  # noqa: E402

HEX = "0123456789abcdef" * 4


class EpochReplayBase(NS3V2Base):
    def _scope(self, *, manifest_sha256="a" * 64, descriptors=None):
        return self.make_scope(
            stage=scope_module.ASSETS,
            descriptor_ids=descriptors or policy.STAGE_A_DESCRIPTOR_IDS,
            manifest_sha256=manifest_sha256,
            artifact="artifact-test",
            course_ids={COURSE},
        )

    def _issue_folder_top(self, *, epoch=1, evidence=None, manifest_sha256="a" * 64):
        target = self._folder_target()
        with mock.patch.object(
            week9_artifact, "assert_activated", return_value=self.stage_activation,
        ):
            return auth.issue_scoped_capability(
                release_scope=self._scope(manifest_sha256=manifest_sha256),
                scope=live.COURSE_FOLDER_CREATE,
                course_id=COURSE,
                descriptor_id="folder:top",
                target=target,
                payload_sha256=sha_payload({"folder": "top"}),
                release_manifest_sha256=manifest_sha256,
                artifact_identity="artifact-test",
                private_key_path=self.private,
                public_key_path=self.public,
                now=NOW,
                release_epoch=epoch,
                recovery_evidence_sha256=evidence,
            )

    def _claim_path(self, record):
        return self.replay._path(replay_authority.candidate_account(record))


class TestSignedEpochIdentity(EpochReplayBase):
    def test_epoch_one_keeps_the_historical_descriptor_identity(self):
        record = self._issue_folder_top(epoch=1)
        self.assertEqual(record["candidateId"], "folder:top")
        self.assertEqual(record["releaseEpoch"], 1)
        self.assertIsNone(record["recoveryEvidenceSha256"])
        self.assertEqual(auth.verify_capability(
            record, public_key_path=self.public, now=NOW,
        ), [])

    def test_later_epochs_have_distinct_identities_bound_to_evidence(self):
        first = self._issue_folder_top(epoch=2, evidence="1" * 64, manifest_sha256="b" * 64)
        second = self._issue_folder_top(epoch=3, evidence="2" * 64, manifest_sha256="c" * 64)
        self.assertNotEqual(first["candidateId"], "folder:top")
        self.assertNotEqual(second["candidateId"], "folder:top")
        self.assertNotEqual(first["candidateId"], second["candidateId"])
        self.assertEqual(first["releaseEpoch"], 2)
        self.assertEqual(second["releaseEpoch"], 3)
        self.assertEqual(auth.verify_capability(first, public_key_path=self.public, now=NOW), [])
        self.assertEqual(auth.verify_capability(second, public_key_path=self.public, now=NOW), [])

    def test_later_epoch_cannot_be_issued_without_recovery_evidence(self):
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            self._issue_folder_top(epoch=2, evidence=None, manifest_sha256="d" * 64)
        self.assertEqual(ctx.exception.code, "RECOVERY_EVIDENCE_REQUIRED")

    def test_signed_epoch_identity_cannot_be_edited(self):
        record = self._issue_folder_top(epoch=2, evidence="3" * 64, manifest_sha256="e" * 64)
        record["releaseEpoch"] = 3
        reasons = auth.verify_capability(record, public_key_path=self.public, now=NOW)
        self.assertTrue(any("signature" in reason or "replay identity" in reason for reason in reasons))

    def test_candidate_identity_edit_alone_fails_closed(self):
        record = self._issue_folder_top(epoch=2, evidence="4" * 64, manifest_sha256="f" * 64)
        record["candidateId"] = "folder:top"
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.consume_capability(
                record, replay_authority=self.replay,
                public_key_path=self.public, now=NOW,
            )
        self.assertEqual(ctx.exception.code, "CAPABILITY_INVALID")


class TestCrossEpochReplay(EpochReplayBase):
    def test_later_epoch_does_not_touch_the_epoch_one_claim(self):
        epoch_one = self._issue_folder_top(epoch=1, manifest_sha256="1" * 64)
        auth.consume_capability(
            epoch_one, replay_authority=self.replay, public_key_path=self.public, now=NOW,
        )
        epoch_one_path = self._claim_path(epoch_one)
        epoch_one_claim = epoch_one_path.read_bytes()

        epoch_two = self._issue_folder_top(epoch=2, evidence="a" * 64, manifest_sha256="2" * 64)
        self.assertNotEqual(
            replay_authority.candidate_account(epoch_one),
            replay_authority.candidate_account(epoch_two),
        )
        result = auth.consume_capability(
            epoch_two, replay_authority=self.replay, public_key_path=self.public, now=NOW,
        )
        self.assertTrue(result["bindingSha256"])
        self.assertEqual(epoch_one_path.read_bytes(), epoch_one_claim)

    def test_same_candidate_with_a_second_authorization_is_conflict(self):
        first = self._issue_folder_top(epoch=2, evidence="b" * 64, manifest_sha256="3" * 64)
        second = self._issue_folder_top(epoch=2, evidence="b" * 64, manifest_sha256="3" * 64)
        self.assertEqual(first["candidateId"], second["candidateId"])
        self.assertNotEqual(first["capabilityId"], second["capabilityId"])
        self.replay.consume(first)
        with self.assertRaises(replay_authority.ReplayAuthorityError) as ctx:
            self.replay.consume(second)
        self.assertEqual(ctx.exception.code, "RELEASE_ALREADY_EXISTS")

    def test_replaying_a_consumed_capability_is_blocked(self):
        record = self._issue_folder_top(epoch=2, evidence="c" * 64, manifest_sha256="4" * 64)
        auth.consume_capability(
            record, replay_authority=self.replay, public_key_path=self.public, now=NOW,
        )
        with self.assertRaises(auth.Week9AuthorityError) as ctx:
            auth.consume_capability(
                record, replay_authority=self.replay, public_key_path=self.public, now=NOW,
            )
        self.assertIn("consumed", str(ctx.exception).lower())

    def test_epoch_one_identity_cannot_be_reissued_as_a_later_epoch(self):
        record = self._issue_folder_top(epoch=2, evidence="d" * 64, manifest_sha256="5" * 64)
        record["candidateId"] = "folder:top"
        reasons = auth.verify_capability(record, public_key_path=self.public, now=NOW)
        self.assertTrue(reasons)


class TestRecoveryEvidenceBinding(EpochReplayBase):
    def _manifest(self, *, epoch, evidence, supersedes, descriptors):
        path = self.tmp / f"manifest-r{epoch}.json"
        path.write_text(json.dumps({
            "releaseEpoch": epoch,
            "recoveryEvidenceSha256": evidence,
            "supersedes": supersedes,
            "descriptors": descriptors,
        }), encoding="utf-8")
        return path

    def test_executor_rejects_a_manifest_with_a_doctored_evidence_hash(self):
        op = runner.build_stage_a(dict(FAKE_DATA))[0]
        supersedes = [{
            "epoch": 1,
            "descriptorId": "folder:top",
            "recoveryReportSha256": "a" * 64,
            "recoveryDecision": recovery.DECISION_NOT_APPLIED,
            "originalLedgerSha256": "b" * 64,
            "revalidatedStateSha256": "c" * 64,
        }]
        manifest = self._manifest(
            epoch=2, evidence="0" * 64, supersedes=supersedes,
            descriptors=[release.Week9LiveRelease.manifest_entry(op)],
        )
        manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        scope = self._scope(manifest_sha256=manifest_sha, descriptors=[op.descriptorId])
        ledger = release.ReleaseLedger(
            self.tmp / "ledger-doctored", release_id="doctored",
            manifest_sha256=manifest_sha, artifact_identity="artifact-test",
        )
        with mock.patch.object(
            week9_artifact, "assert_activated", return_value=self.stage_activation,
        ):
            with self.assertRaises(release.ReleaseBlocked) as ctx:
                release.Week9LiveRelease(
                    canvas=self.stage_a_client, ledger=ledger,
                    release_manifest_path=manifest, artifact_identity="artifact-test",
                    allowed_scopes=policy.STAGE_A_SCOPES, release_scope=scope,
                    private_key_path=self.private, public_key_path=self.public,
                    replay_authority=self.replay, clock=lambda: NOW,
                )
        self.assertEqual(ctx.exception.code, "RECOVERY_EVIDENCE_MISMATCH")
        self.assertEqual(self.server.state.requests, [])

    def test_executor_accepts_matching_recovery_evidence(self):
        op = runner.build_stage_a(dict(FAKE_DATA))[0]
        supersedes = [{
            "epoch": 1,
            "descriptorId": "folder:top",
            "recoveryReportSha256": "a" * 64,
            "recoveryDecision": recovery.DECISION_NOT_APPLIED,
            "originalLedgerSha256": "b" * 64,
            "revalidatedStateSha256": "c" * 64,
        }]
        evidence = recovery.recovery_evidence_sha256(supersedes)
        manifest = self._manifest(
            epoch=2, evidence=evidence, supersedes=supersedes,
            descriptors=[release.Week9LiveRelease.manifest_entry(op)],
        )
        manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        scope = self._scope(manifest_sha256=manifest_sha, descriptors=[op.descriptorId])
        ledger = release.ReleaseLedger(
            self.tmp / "ledger-accepted", release_id="accepted",
            manifest_sha256=manifest_sha, artifact_identity="artifact-test",
        )
        with mock.patch.object(
            week9_artifact, "assert_activated", return_value=self.stage_activation,
        ):
            executor = release.Week9LiveRelease(
                canvas=self.stage_a_client, ledger=ledger,
                release_manifest_path=manifest, artifact_identity="artifact-test",
                allowed_scopes=policy.STAGE_A_SCOPES, release_scope=scope,
                private_key_path=self.private, public_key_path=self.public,
                replay_authority=self.replay, clock=lambda: NOW,
                recovery_validation=recovery._seal_release_recovery(
                    manifest_sha256=manifest_sha, release_epoch=2,
                    stage=scope_module.ASSETS, supersedes=supersedes,
                    validated=1, ledger_roots=[],
                ),
            )
        self.assertEqual(executor.release_epoch, 2)
        self.assertEqual(executor.recovery_evidence_sha256, evidence)

    def test_executor_rejects_a_later_epoch_without_sealed_recovery(self):
        op = runner.build_stage_a(dict(FAKE_DATA))[0]
        supersedes = [{
            "epoch": 1,
            "descriptorId": "folder:top",
            "recoveryReportSha256": "a" * 64,
            "recoveryDecision": recovery.DECISION_NOT_APPLIED,
            "originalLedgerSha256": "b" * 64,
            "revalidatedStateSha256": "c" * 64,
        }]
        evidence = recovery.recovery_evidence_sha256(supersedes)
        manifest = self._manifest(
            epoch=2, evidence=evidence, supersedes=supersedes,
            descriptors=[release.Week9LiveRelease.manifest_entry(op)],
        )
        manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
        scope = self._scope(manifest_sha256=manifest_sha, descriptors=[op.descriptorId])
        ledger = release.ReleaseLedger(
            self.tmp / "ledger-unsealed", release_id="unsealed",
            manifest_sha256=manifest_sha, artifact_identity="artifact-test",
        )
        with mock.patch.object(
            week9_artifact, "assert_activated", return_value=self.stage_activation,
        ):
            with self.assertRaises(release.ReleaseBlocked) as ctx:
                release.Week9LiveRelease(
                    canvas=self.stage_a_client, ledger=ledger,
                    release_manifest_path=manifest, artifact_identity="artifact-test",
                    allowed_scopes=policy.STAGE_A_SCOPES, release_scope=scope,
                    private_key_path=self.private, public_key_path=self.public,
                    replay_authority=self.replay, clock=lambda: NOW,
                )
        self.assertEqual(ctx.exception.code, "RELEASE_RECOVERY_UNVERIFIED")

    def test_forged_canvas_state_in_a_recovery_record_is_rejected(self):
        out = self.tmp / "forged-recovery"
        ledger_root = seed_unknown_ledger(out)
        report = recovery.reconcile_unknown_folder(
            self.stage_a_client, descriptor_id="folder:top", course_id=COURSE,
            intended_path=PARENT, expected_root_id=ROOT,
            ledger_root=ledger_root, out_dir=out, now=NOW,
        )
        path = Path(report["reportPath"])
        document = json.loads(path.read_text())
        document["canvas"]["stateSha256"] = "0" * 64
        path.write_text(json.dumps(document))
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client, descriptor_id="folder:top", course_id=COURSE,
                intended_path=PARENT, expected_root_id=ROOT,
                ledger_root=ledger_root, out_dir=out,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_RECORD_INVALID")


class TestRunnerEpochGate(EpochReplayBase):
    def setUp(self) -> None:
        super().setUp()
        self.out = self.tmp / "runner-epochs"
        self._pins = mock.patch.object(policy, "PINNED_ASSETS", FAKE_PINS)
        self._pins.start()
        self.addCleanup(self._pins.stop)
        self._verify = mock.patch.object(
            policy, "verify_asset_bytes", return_value=dict(FAKE_DATA),
        )
        self._verify.start()
        self.addCleanup(self._verify.stop)
        for patch in (
            mock.patch.object(
                week9_artifact, "assert_activated",
                return_value=self.fake_activation(
                    stage=scope_module.ASSETS,
                    descriptor_ids=policy.STAGE_A_DESCRIPTOR_IDS,
                    course_ids={COURSE},
                ),
            ),
            mock.patch.object(week9_artifact, "verify_activation", return_value=[]),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _run(self, epoch: int):
        return runner.run_stage_a(
            canvas=self.stage_a_client,
            artifact_identity="artifact-test",
            assets={name: Path(name) for name in FAKE_DATA},
            out_dir=self.out,
            private_key_path=self.private,
            public_key_path=self.public,
            replay_authority_override=self.replay,
            clock=lambda: NOW,
            source_revision_label="test",
            now=NOW,
            epoch=epoch,
        )

    def test_epoch_without_an_unknown_recovery_is_rejected(self):
        ledger = self.out / "ledger-a"
        ledger.mkdir(parents=True)
        (ledger / "ledger.json").write_text(json.dumps({
            "releaseId": "q2w9-assets", "manifestSha256": "a" * 64,
            "artifactIdentity": "artifact-test",
            "entries": {
                "folder:top": {
                    "descriptorId": "folder:top", "scope": "COURSE_FOLDER_CREATE",
                    "status": release.ALREADY_SATISFIED,
                },
            },
        }), encoding="utf-8")
        with self.assertRaises(runner.StageAExecutionError) as ctx:
            self._run(2)
        self.assertEqual(ctx.exception.code, "RECOVERY_EVIDENCE_REQUIRED")
        self.assertFalse([
            request for request in self.server.state.requests
            if request["method"] in ("POST", "PUT", "PATCH", "DELETE")
        ])

    def test_epoch_reuse_and_skipped_epochs_are_rejected(self):
        seed_unknown_ledger(self.out)
        with self.assertRaises(runner.StageAExecutionError) as ctx:
            self._run(1)
        self.assertIn(ctx.exception.code, ("RECOVERY_EPOCH_REQUIRED", "RELEASE_EPOCH_REUSED"))
        with self.assertRaises(runner.StageAExecutionError) as ctx2:
            self._run(4)
        self.assertEqual(ctx2.exception.code, "RELEASE_EPOCH_NOT_SEQUENTIAL")

    def test_same_epoch_retries_after_a_proven_no_write_failure(self):
        with mock.patch.object(
            self.stage_a_client, "arm",
            side_effect=live.Week9LiveError("simulated pre-write failure", code="TEST_FAIL"),
        ):
            with self.assertRaises(live.Week9LiveError):
                self._run(1)
        ledger = json.loads((self.out / "ledger-a" / "ledger.json").read_text())
        self.assertEqual(ledger["entries"]["folder:top"]["status"], release.FAILED)
        self.assertFalse(ledger["entries"]["folder:top"]["writeAttempted"])
        result = self._run(1)
        self.assertIn(result["verdict"], (runner.PASS, runner.WARN))
        self.assertEqual(result["packet"]["releaseEpoch"], 1)
        self.assertEqual(result["packet"]["mutationCount"], 7)

    def test_claim_held_epoch_blocks_a_new_epoch(self):
        ledger = self.out / "ledger-a"
        ledger.mkdir(parents=True)
        (ledger / "ledger.json").write_text(json.dumps({
            "releaseId": "q2w9-assets", "manifestSha256": "a" * 64,
            "artifactIdentity": "artifact-test",
            "entries": {
                "folder:top": {
                    "descriptorId": "folder:top", "scope": "COURSE_FOLDER_CREATE",
                    "status": release.FAILED_CLAIM_HELD, "writeAttempted": False,
                },
            },
        }), encoding="utf-8")
        with self.assertRaises(runner.StageAExecutionError) as ctx:
            self._run(2)
        self.assertEqual(ctx.exception.code, "RECOVERY_CLAIM_HELD")


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for case in (
        TestSignedEpochIdentity,
        TestCrossEpochReplay,
        TestRecoveryEvidenceBinding,
        TestRunnerEpochGate,
    ):
        suite.addTests(loader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
