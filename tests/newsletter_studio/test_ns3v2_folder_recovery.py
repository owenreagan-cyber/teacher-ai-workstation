#!/usr/bin/env python3
"""NS3-V.2 folder-ownership, nesting, and UNKNOWN recovery tests.

These tests drive the real live transport and recovery code against the
isolated fake Canvas HTTP server. They prove:

* Canvas ``context_id`` / ``context_type`` ownership is accepted, while
  missing, wrong, or contradictory ownership fails closed.
* Folder creation always binds an explicit Course Files parent and never
  accepts Canvas's silent ``unfiled`` default.
* The entire parent chain is verified, not just the last folder name.
* An ``UNKNOWN`` operation is reconciled read-only, the original ledger and
  audit chain are preserved byte-for-byte, and a corrected run requires a new
  release epoch with a fresh capability.

No real Canvas endpoint, owner key, or login Keychain item is used.
"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import stat
import sys
import unittest
import urllib.parse
from contextlib import redirect_stdout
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
    week9_live_authority as auth,
    week9_live_transport as live,
    week9_recovery as recovery,
    week9_stage_a as policy,
    week9_stage_a_runner as runner,
)
from scripts.newsletter_studio.publishing.models import sha_payload  # noqa: E402

COURSE = 26429
ROOT = "430392"
PARENT = "Course Files / Q2W9 Newsletter"
CHILD = "Course Files / Q2W9 Newsletter / Spirit Week"
FAKE_DATA = {
    name: b"\x89PNG\r\n\x1a\n" + name.encode() * 4
    for name in (
        "spirit-twinkle-tuesday",
        "spirit-winter-wonderland-wednesday",
        "spirit-tinsel-toes-thursday",
        "spirit-festive-friday",
        "winter-minute-to-win-it-family-picnic",
    )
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


def _write_chain(path: Path, entries: list[dict]) -> None:
    previous = "0" * 64
    lines = []
    for entry in entries:
        chained = {
            "prev": previous,
            "entry": entry,
            "hash": hashlib.sha256(
                (previous + json.dumps(entry, sort_keys=True)).encode()
            ).hexdigest(),
        }
        previous = chained["hash"]
        lines.append(json.dumps(chained, sort_keys=True))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def seed_unknown_ledger(out: Path) -> Path:
    ledger_root = out / "ledger-a"
    ledger_root.mkdir(parents=True, exist_ok=True)
    entry = {
        "at": "2026-12-12T20:01:13.064203+00:00",
        "descriptorId": "folder:top",
        "errorCode": "FOLDER_COURSE_MISMATCH",
        "scope": "COURSE_FOLDER_CREATE",
        "status": "UNKNOWN",
        "writeAttempted": True,
    }
    (ledger_root / "ledger.json").write_text(json.dumps({
        "artifactIdentity": "artifact-test",
        "entries": {"folder:top": entry},
        "manifestSha256": "a" * 64,
        "releaseId": "q2w9-assets",
    }, indent=2))
    _write_chain(ledger_root / "audit.jsonl", [
        {
            "at": "2026-12-12T20:01:11.935684+00:00",
            "descriptorId": "folder:top",
            "scope": "COURSE_FOLDER_CREATE",
            "status": "STARTED",
        },
        entry,
    ])
    return ledger_root


class NS3V2Base(NS3TBase):
    def setUp(self) -> None:
        super().setUp()
        self.server.state.folders[COURSE] = [{
            "id": int(ROOT), "course_id": COURSE, "full_name": "course files",
            "parent_folder_id": None,
        }]
        self.stage_activation = self.fake_activation(
            stage=scope_module.ASSETS,
            descriptor_ids=policy.STAGE_A_DESCRIPTOR_IDS,
            course_ids={COURSE},
        )
        self.stage_a_client = live.Week9LiveCanvas(
            base_url=self.server.base_url,
            token="SECRET-TOKEN",
            api_host="127.0.0.1",
            allow_loopback=True,
            clock=lambda: NOW,
            allowed_scopes=policy.STAGE_A_SCOPES,
            activation=self.stage_activation,
        )

    def _folder_target(self, *, path=PARENT, parent_path="Course Files", parent_id=ROOT):
        return {
            "folderPath": path,
            "parentFolderPath": parent_path,
            "parentFolderId": parent_id,
        }

    def _create(self, target, *, descriptor="folder:top", client=None):
        scope = self.make_scope(
            stage=scope_module.ASSETS,
            descriptor_ids=policy.STAGE_A_DESCRIPTOR_IDS,
            manifest_sha256="a" * 64,
            artifact="artifact-test",
            course_ids={COURSE},
        )
        with mock.patch.object(
            week9_artifact, "assert_activated", return_value=self.stage_activation,
        ):
            record = auth.issue_scoped_capability(
                release_scope=scope,
                scope=live.COURSE_FOLDER_CREATE,
                course_id=COURSE,
                descriptor_id=descriptor,
                target=target,
                payload_sha256=sha_payload({"folder": descriptor}),
                release_manifest_sha256="a" * 64,
                artifact_identity="artifact-test",
                private_key_path=self.private,
                public_key_path=self.public,
                now=NOW,
            )
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        client = client or self.stage_a_client
        client.arm(record, expected_scope_sha256=scope.scope_sha256())
        return client.create_folder(
            COURSE, target["folderPath"],
            parent_folder_id=target.get("parentFolderId"),
            parent_folder_path=target.get("parentFolderPath"),
        )

    def _seed(self, folder_id: int, full_name: str, parent_id: str | None, **extra):
        record = {
            "id": folder_id, "course_id": COURSE,
            "full_name": full_name, "parent_folder_id": parent_id,
        }
        record.update(extra)
        self.server.state.folders[COURSE].append(record)
        return record


class TestFolderOwnership(NS3V2Base):
    def test_read_only_transport_cannot_arm_a_write(self):
        target = {"folderPath": "Course Files / Q2W9 Newsletter"}
        record = self.issue(
            scope=live.COURSE_FOLDER_CREATE, target=target,
            payload_sha256=sha_payload({"folder": "top"}), descriptor="op-1",
        )
        auth.consume_capability(record, replay_authority=self.replay,
                                public_key_path=self.public, now=NOW)
        read_only = live.Week9LiveCanvas(
            base_url=self.server.base_url, token="SECRET-TOKEN",
            api_host="127.0.0.1", allow_loopback=True, clock=lambda: NOW,
            read_only=True,
        )
        with self.assertRaises(live.Week9LiveError) as ctx:
            read_only.arm(record)
        self.assertEqual(ctx.exception.code, "READ_ONLY_TRANSPORT")
        with self.assertRaises(live.Week9LiveError) as ctx2:
            read_only._api_response(
                live.COURSE_FOLDER_CREATE, "POST",
                f"/api/v1/courses/{COURSE}/folders", {"name": "x"},
            )
        self.assertEqual(ctx2.exception.code, "READ_ONLY_TRANSPORT")

    def test_root_with_context_fields_is_accepted(self):
        self.server.state.folders[COURSE] = [{
            "id": int(ROOT), "full_name": "course files",
            "parent_folder_id": None,
            "context_id": COURSE, "context_type": "Course",
        }]
        self.server.state.behaviors["folder_response"] = "context"
        receipt = self._create(self._folder_target())
        self.assertEqual(receipt["rootFolderId"], ROOT)
        self.assertEqual(receipt["parentFolderId"], ROOT)

    def test_context_id_and_course_type_are_accepted(self):
        self.server.state.behaviors["folder_response"] = "context"
        receipt = self._create(self._folder_target())
        self.assertFalse(receipt["alreadySatisfied"])
        self.assertEqual(receipt["parentFolderId"], ROOT)
        self.assertEqual(receipt["rootFolderId"], ROOT)
        folders = self.server.state.folders[COURSE]
        created = next(f for f in folders if str(f["id"]) == receipt["folderId"])
        self.assertNotIn("course_id", created)
        self.assertEqual(created["context_type"], "Course")
        self.assertEqual(created["context_id"], COURSE)

    def test_missing_ownership_fails_closed_after_the_write(self):
        self.server.state.behaviors["folder_response"] = "omit_owner"
        with self.assertRaises(live.Week9LiveError) as ctx:
            self._create(self._folder_target())
        self.assertEqual(ctx.exception.code, "FOLDER_OWNERSHIP_UNKNOWN")
        self.assertTrue(self.stage_a_client.write_attempted())
        audit = self.stage_a_client.audit_trail()
        self.assertTrue(audit[-1].get("orphan"))
        self.assertTrue(audit[-1].get("folderId"))

    def test_wrong_context_id_is_a_course_mismatch(self):
        self.server.state.behaviors["folder_response"] = "wrong_context_only"
        with self.assertRaises(live.Week9LiveError) as ctx:
            self._create(self._folder_target())
        self.assertEqual(ctx.exception.code, "FOLDER_COURSE_MISMATCH")

    def test_conflicting_course_id_and_context_id_fail_closed(self):
        self.server.state.behaviors["folder_response"] = "conflicting_context"
        with self.assertRaises(live.Week9LiveError) as ctx:
            self._create(self._folder_target())
        self.assertEqual(ctx.exception.code, "FOLDER_OWNERSHIP_CONFLICT")

    def test_non_course_context_type_fails_closed(self):
        self.server.state.behaviors["folder_response"] = "group_context"
        with self.assertRaises(live.Week9LiveError) as ctx:
            self._create(self._folder_target())
        self.assertEqual(ctx.exception.code, "FOLDER_OWNERSHIP_CONFLICT")


class TestFolderPlacement(NS3V2Base):
    def test_creation_requires_an_explicit_parent(self):
        target = {"folderPath": "Course Files / A New Folder"}
        record = self.issue(
            scope=live.COURSE_FOLDER_CREATE, target=target,
            payload_sha256=sha_payload({"folder": "new"}), descriptor="op-1",
            course=COURSE,
        )
        self.arm(record)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.client.create_folder(COURSE, target["folderPath"])
        self.assertEqual(ctx.exception.code, "FOLDER_PARENT_REQUIRED")
        mutating = [
            request for request in self.server.state.requests
            if request["method"] in ("POST", "PUT", "PATCH", "DELETE")
        ]
        self.assertEqual(mutating, [])
        self.assertFalse(self.client.write_attempted())

    def test_top_folder_post_binds_the_course_files_root(self):
        receipt = self._create(self._folder_target())
        posts = [
            request for request in self.server.state.requests
            if request["method"] == "POST" and request["path"].endswith("/folders")
        ]
        self.assertEqual(len(posts), 1)
        fields = urllib.parse.parse_qs(posts[0]["body"].decode())
        self.assertEqual(fields["parent_folder_id"][0], ROOT)
        self.assertEqual(receipt["rootFolderId"], ROOT)

    def test_canvas_default_unfiled_placement_is_rejected(self):
        self._seed(8002, "course files/unfiled", ROOT)
        self.server.state.behaviors["ignore_parent_for"] = ["Q2W9 Newsletter"]
        with self.assertRaises(live.Week9LiveError) as ctx:
            self._create(self._folder_target())
        self.assertEqual(ctx.exception.code, "FOLDER_NAME_MISMATCH")
        orphan = self.stage_a_client.audit_trail()[-1]
        self.assertTrue(orphan.get("orphan"))
        created = next(
            folder for folder in self.server.state.folders[COURSE]
            if str(folder["id"]) == str(orphan.get("folderId"))
        )
        self.assertIn("unfiled/Q2W9 Newsletter", created["full_name"])

    def test_duplicate_leaf_names_resolve_the_exact_nested_path(self):
        self._seed(8002, PARENT, ROOT)
        self._seed(8003, "course files/unfiled", ROOT)
        self._seed(8004, "course files/unfiled/Q2W9 Newsletter", 8003)
        receipt = self._create(self._folder_target())
        self.assertTrue(receipt["alreadySatisfied"])
        self.assertEqual(receipt["folderId"], "8002")

    def test_duplicate_identical_full_paths_are_ambiguous(self):
        self._seed(8002, PARENT, ROOT)
        self._seed(8005, PARENT, ROOT)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.stage_a_client.resolve_folder(COURSE, PARENT)
        self.assertEqual(ctx.exception.code, "FOLDER_AMBIGUOUS")

    def test_parent_chain_contradiction_is_rejected(self):
        self._seed(8002, PARENT, None)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.stage_a_client.resolve_folder(COURSE, PARENT)
        self.assertIn(ctx.exception.code, ("FOLDER_PATH_CONTRADICTION", "FOLDER_CHAIN_INCOMPLETE", "FOLDER_ROOT_INVALID"))

    def test_missing_parent_link_is_rejected(self):
        self._seed(8002, PARENT, "9999")
        with self.assertRaises(live.Week9LiveError) as ctx:
            self.stage_a_client.resolve_folder(COURSE, PARENT)
        self.assertEqual(ctx.exception.code, "FOLDER_CHAIN_INCOMPLETE")

    def test_conflicting_existing_folder_is_not_treated_as_satisfied(self):
        self._seed(8002, PARENT, None)
        with self.assertRaises(live.Week9LiveError) as ctx:
            self._create(self._folder_target())
        self.assertEqual(ctx.exception.code, "FOLDER_LOCATION_CONFLICT")


class TestRecovery(NS3V2Base):
    def setUp(self) -> None:
        super().setUp()
        self.out = self.tmp / "recovery-out"
        self.ledger_root = seed_unknown_ledger(self.out)

    def _reconcile(self, *, intended=PARENT):
        return recovery.reconcile_unknown_folder(
            self.stage_a_client,
            descriptor_id="folder:top",
            course_id=COURSE,
            intended_path=intended,
            expected_root_id=ROOT,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            now=NOW,
        )

    def test_reconcile_preserves_ledger_and_reports_the_misplaced_artifact(self):
        self._seed(8002, "course files/unfiled", ROOT)
        self._seed(463256, "course files/unfiled/Q2W9 Newsletter", 8002)
        ledger_before = (self.ledger_root / "ledger.json").read_bytes()
        audit_before = (self.ledger_root / "audit.jsonl").read_bytes()
        report = self._reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_NOT_APPLIED)
        self.assertTrue(report["allowedToProceed"])
        self.assertEqual(report["originalLedgerEntry"]["status"], "UNKNOWN")
        self.assertEqual([item["id"] for item in report["preservedArtifacts"]], ["463256"])
        self.assertFalse(report["action"]["deleteOrRelocateMisplaced"])
        self.assertEqual((self.ledger_root / "ledger.json").read_bytes(), ledger_before)
        self.assertEqual((self.ledger_root / "audit.jsonl").read_bytes(), audit_before)
        path = Path(report["reportPath"])
        self.assertTrue(path.exists())
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertTrue((self.out / "recovery" / "audit.jsonl").exists())

    def test_reconcile_blocks_ambiguous_ownership(self):
        self._seed(8002, PARENT, ROOT, course_id=None)
        report = self._reconcile()
        self.assertEqual(report["decision"], recovery.DECISION_BLOCKED)
        self.assertFalse(report["allowedToProceed"])

    def test_assert_proceed_requires_a_record(self):
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client, descriptor_id="folder:top", course_id=COURSE,
                intended_path=PARENT, expected_root_id=ROOT,
                ledger_root=self.ledger_root, out_dir=self.out,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_REQUIRED")

    def test_assert_proceed_fails_when_canvas_changed(self):
        self._reconcile()
        self._seed(8002, "course files/unfiled", ROOT)
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client, descriptor_id="folder:top", course_id=COURSE,
                intended_path=PARENT, expected_root_id=ROOT,
                ledger_root=self.ledger_root, out_dir=self.out,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_STATE_CHANGED")

    def test_assert_proceed_fails_when_ledger_changed(self):
        self._reconcile()
        ledger = self.ledger_root / "ledger.json"
        ledger.write_text(ledger.read_text().replace("UNKNOWN", "FAILED"))
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client, descriptor_id="folder:top", course_id=COURSE,
                intended_path=PARENT, expected_root_id=ROOT,
                ledger_root=self.ledger_root, out_dir=self.out,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_LEDGER_CHANGED")

    def test_tampered_recovery_record_is_rejected(self):
        report = self._reconcile()
        path = Path(report["reportPath"])
        tampered = json.loads(path.read_text())
        tampered["decision"] = recovery.DECISION_BLOCKED
        path.write_text(json.dumps(tampered))
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client, descriptor_id="folder:top", course_id=COURSE,
                intended_path=PARENT, expected_root_id=ROOT,
                ledger_root=self.ledger_root, out_dir=self.out,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_RECORD_INVALID")

    def test_interrupted_recovery_without_a_journal_entry_fails_closed(self):
        self._reconcile()
        journal = self.out / "recovery" / "audit.jsonl"
        journal.unlink()
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client, descriptor_id="folder:top", course_id=COURSE,
                intended_path=PARENT, expected_root_id=ROOT,
                ledger_root=self.ledger_root, out_dir=self.out,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_RECORD_INVALID")

    def test_cli_reconcile_unknown_uses_both_folder_paths_and_writes_no_canvas_state(self):
        ledger_path = self.ledger_root / "ledger.json"
        document = json.loads(ledger_path.read_text())
        document["entries"]["folder:spirit"] = {
            "at": "2026-12-12T20:01:13.064203+00:00",
            "descriptorId": "folder:spirit",
            "errorCode": "FOLDER_LOCATION_CONFLICT",
            "scope": "COURSE_FOLDER_CREATE",
            "status": "UNKNOWN",
            "writeAttempted": True,
        }
        ledger_path.write_text(json.dumps(document, indent=2))
        mutating_before = len([
            request for request in self.server.state.requests
            if request["method"] in ("POST", "PUT", "PATCH", "DELETE")
        ])
        with mock.patch.object(live, "from_env_read_only", return_value=self.stage_a_client):
            with redirect_stdout(io.StringIO()):
                code = runner._cli(["--reconcile-unknown", "--out", str(self.out)])
        self.assertEqual(code, 0)
        reports = recovery.load_recovery_records(self.out, "folder:top")
        child_reports = recovery.load_recovery_records(self.out, "folder:spirit")
        self.assertEqual(len(reports), 1)
        self.assertEqual(len(child_reports), 1)
        self.assertEqual(reports[0]["intendedPath"], PARENT)
        self.assertEqual(child_reports[0]["intendedPath"], CHILD)
        mutating_after = len([
            request for request in self.server.state.requests
            if request["method"] in ("POST", "PUT", "PATCH", "DELETE")
        ])
        self.assertEqual(mutating_before, mutating_after)


class TestRecoveryEpochGate(NS3V2Base):
    def setUp(self) -> None:
        super().setUp()
        self.out = self.tmp / "epoch-out"
        self.ledger_root = seed_unknown_ledger(self.out)
        self._seed(8002, "course files/unfiled", ROOT)
        self._seed(463256, "course files/unfiled/Q2W9 Newsletter", 8002)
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

    def _record_recovery(self):
        return recovery.reconcile_unknown_folder(
            self.stage_a_client,
            descriptor_id="folder:top",
            course_id=COURSE,
            intended_path=PARENT,
            expected_root_id=ROOT,
            ledger_root=self.ledger_root,
            out_dir=self.out,
            now=NOW,
        )

    def test_unknown_blocks_the_same_epoch_without_a_recovery_record(self):
        with self.assertRaises(runner.StageAExecutionError) as ctx:
            self._run(1)
        self.assertEqual(ctx.exception.code, "RECOVERY_EPOCH_REQUIRED")
        self.assertFalse([
            request for request in self.server.state.requests
            if request["method"] in ("POST", "PUT", "PATCH", "DELETE")
        ])

    def test_ambiguous_folder_write_is_recorded_unknown(self):
        self.out = self.tmp / "ambiguous-out"
        self.out.mkdir()
        self.server.state.behaviors["folder_mutate_then_fail"] = True
        with self.assertRaises(live.Week9LiveError):
            self._run(1)
        ledger = json.loads((self.out / "ledger-a" / "ledger.json").read_text())
        entry = ledger["entries"]["folder:top"]
        self.assertEqual(entry["status"], "UNKNOWN")
        self.assertTrue(entry["writeAttempted"])
        with self.assertRaises(recovery.RecoveryError) as ctx:
            recovery.assert_recovery_allows_proceed(
                self.stage_a_client, descriptor_id="folder:top", course_id=COURSE,
                intended_path=PARENT, expected_root_id=ROOT,
                ledger_root=self.out / "ledger-a", out_dir=self.out,
            )
        self.assertEqual(ctx.exception.code, "RECOVERY_REQUIRED")

    def test_recovery_allows_a_new_epoch_and_preserves_history(self):
        report = self._record_recovery()
        ledger_before = (self.ledger_root / "ledger.json").read_bytes()
        audit_before = (self.ledger_root / "audit.jsonl").read_bytes()
        result = self._run(2)
        packet = result["packet"]
        self.assertEqual(packet["releaseEpoch"], 2)
        self.assertEqual(packet["supersedes"][0]["descriptorId"], "folder:top")
        self.assertEqual(
            packet["supersedes"][0]["recovery"]["reportSha256"], report["reportSha256"],
        )
        self.assertEqual([item["id"] for item in packet["preservedArtifacts"]], ["463256"])
        self.assertEqual((self.ledger_root / "ledger.json").read_bytes(), ledger_before)
        self.assertEqual((self.ledger_root / "audit.jsonl").read_bytes(), audit_before)
        self.assertTrue((self.out / "ledger-a-r2" / "ledger.json").exists())

    def test_recovery_still_requires_a_higher_epoch(self):
        self._record_recovery()
        with self.assertRaises(runner.StageAExecutionError) as ctx:
            self._run(1)
        self.assertEqual(ctx.exception.code, "RECOVERY_EPOCH_REQUIRED")

    def test_alternate_out_cannot_bypass_the_canonical_unknown(self):
        canonical = self.tmp / "canonical-state"
        seed_unknown_ledger(canonical)
        alternate = self.tmp / "alternate-out"
        alternate.mkdir()
        with mock.patch.object(runner, "DEFAULT_OUT", canonical):
            with self.assertRaises(runner.StageAExecutionError) as ctx:
                runner.run_stage_a(
                    canvas=self.stage_a_client,
                    artifact_identity="artifact-test",
                    assets={name: Path(name) for name in FAKE_DATA},
                    out_dir=alternate,
                    private_key_path=self.private,
                    public_key_path=self.public,
                    replay_authority_override=self.replay,
                    clock=lambda: NOW,
                    source_revision_label="test",
                    now=NOW,
                    epoch=1,
                    scan_default_state=True,
                )
        self.assertEqual(ctx.exception.code, "RECOVERY_EPOCH_REQUIRED")
        self.assertFalse([
            request for request in self.server.state.requests
            if request["method"] in ("POST", "PUT", "PATCH", "DELETE")
        ])


def main() -> int:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for case in (
        TestFolderOwnership,
        TestFolderPlacement,
        TestRecovery,
        TestRecoveryEpochGate,
    ):
        suite.addTests(loader.loadTestsFromTestCase(case))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        shutil.rmtree(WORK, ignore_errors=True)
