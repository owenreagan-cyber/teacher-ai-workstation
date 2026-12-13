#!/usr/bin/env python3
"""NS3 GOLD 2.1 generic asset hosting tests (fake Canvas).

Proves manifest-driven validation, independent hosted verification, duplicate
and ancestry detection, partial-upload recovery and the fail-closed live gate.
No real Canvas endpoint is contacted.
"""
from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.newsletter_studio.test_ns3gold2_weekly import HOMEROOM, MATH, WeeklyBase  # noqa: E402
from scripts.newsletter_studio.publishing import weekly_assets, weekly_runner  # noqa: E402
from scripts.newsletter_studio.publishing.models import PublishingError  # noqa: E402

PARENT = "Course Files / Q2W8 Newsletter"
CHILD = PARENT + " / Spirit Week"
PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic-image-bytes" * 32
SHA = hashlib.sha256(PNG).hexdigest()


def asset_entry(**overrides) -> dict:
    entry = {
        "descriptorId": "asset:q2w8:spirit",
        "courseId": HOMEROOM,
        "filename": "spirit.png",
        "mime": "image/png",
        "size": len(PNG),
        "sha256": SHA,
        "folderPath": CHILD,
        "parentFolderPath": PARENT,
    }
    entry.update(overrides)
    return entry


class AssetBase(WeeklyBase):
    def seed_chain(self) -> None:
        self.state.seed_folder(HOMEROOM, 8001, "course files")
        self.state.seed_folder(HOMEROOM, 8002, "course files/Q2W8 Newsletter", 8001)
        self.state.seed_folder(HOMEROOM, 8003, "course files/Q2W8 Newsletter/Spirit Week", 8002)

    def seed_hosted(self, *, folder_id: int = 8003, size: int | None = None, name: str = "spirit.png") -> str:
        file_id = "7100"
        self.state.files.setdefault(HOMEROOM, {})[file_id] = {
            "id": int(file_id), "display_name": name, "filename": name,
            "content_type": "image/png", "size": len(PNG) if size is None else size,
            "folder_id": folder_id, "url": f"{self.server.base_url}/files/{file_id}",
        }
        self.state.file_bytes[file_id] = PNG
        return file_id

    def validate(self, entry: dict) -> dict:
        return weekly_assets.validate_asset(entry, plan_dir=self.plan_dir)


class TestAssetValidation(AssetBase):
    def test_valid_asset_normalizes(self) -> None:
        asset = self.validate(asset_entry())
        self.assertEqual(asset["descriptorId"], "asset:q2w8:spirit")
        self.assertEqual(asset["sha256"], SHA)
        self.assertNotIn("sourceError", asset)

    def test_source_artifact_hash_mismatch_is_detected(self) -> None:
        source = self.plan_dir / "img.png"
        source.write_bytes(PNG + b"tampered")
        asset = weekly_assets.validate_asset(
            asset_entry(sourceFile="img.png"), plan_dir=self.plan_dir,
        )
        self.assertEqual(asset["sourceError"], "ASSET_SOURCE_HASH_MISMATCH")

    def test_source_path_escape_refused(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            weekly_assets.validate_asset(asset_entry(sourceFile="../../etc/passwd"), plan_dir=self.plan_dir)
        self.assertEqual(ctx.exception.code, "ASSET_PATH_INVALID")

    def test_unapproved_course_refused(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            self.validate(asset_entry(courseId=MATH))
        self.assertEqual(ctx.exception.code, "ASSET_COURSE_NOT_ALLOWED")

    def test_unsafe_filename_refused(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            self.validate(asset_entry(filename="../escape.png"))
        self.assertEqual(ctx.exception.code, "ASSET_FILENAME_INVALID")

    def test_disallowed_mime_refused(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            self.validate(asset_entry(mime="application/x-sh"))
        self.assertEqual(ctx.exception.code, "ASSET_MIME_NOT_ALLOWED")

    def test_parent_must_be_the_parent(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            self.validate(asset_entry(parentFolderPath="Course Files / Other"))
        self.assertEqual(ctx.exception.code, "ASSET_FOLDER_INVALID")

    def test_course_root_destination_refused(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            self.validate(asset_entry(folderPath="Course Files", parentFolderPath="Course Files"))
        self.assertEqual(ctx.exception.code, "ASSET_FOLDER_INVALID")


class TestAssetHostedVerification(AssetBase):
    def test_folder_absent_reports_ready_to_upload(self) -> None:
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        self.assertEqual(result["state"], weekly_assets.FOLDER_ABSENT)
        report = weekly_assets.preflight_assets(self.client, [asset])
        self.assertEqual(report["verdict"], "WARN")
        self.assertEqual(report["counts"][weekly_assets.FOLDER_ABSENT], 1)

    def test_matching_hosted_asset_is_already_satisfied(self) -> None:
        self.seed_chain()
        file_id = self.seed_hosted()
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        self.assertEqual(result["state"], weekly_assets.MATCHING)
        self.assertEqual(result["file"]["id"], file_id)
        self.assertTrue(result["file"]["url"])

    def test_duplicate_filename_is_a_conflict(self) -> None:
        self.seed_chain()
        self.seed_hosted()
        self.state.files[HOMEROOM]["7101"] = {
            "id": 7101, "display_name": "spirit.png", "filename": "spirit.png",
            "content_type": "image/png", "size": len(PNG), "folder_id": 8003,
            "url": f"{self.server.base_url}/files/7101",
        }
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        self.assertEqual(result["state"], weekly_assets.CONFLICT)
        self.assertIn("DUPLICATE_FILENAME", result["reasons"])
        self.assertEqual(weekly_assets.preflight_assets(self.client, [asset])["verdict"], "FAIL")

    def test_file_in_another_folder_is_ready_to_upload_not_a_conflict(self) -> None:
        self.seed_chain()
        self.state.seed_folder(HOMEROOM, 8010, "course files/Elsewhere", 8001)
        self.seed_hosted(folder_id=8010)
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        # Canvas allows the same display name in different folders; the
        # destination is empty, so a fresh upload there is correct. The
        # elsewhere copy is reported, not treated as a blocker.
        self.assertEqual(result["state"], weekly_assets.ABSENT)
        self.assertTrue(result["nameUsedElsewhere"])
        self.assertIn("SAME_NAME_ELSEWHERE", result["reasons"])

    def test_size_mismatch_is_a_conflict(self) -> None:
        self.seed_chain()
        self.seed_hosted(size=len(PNG) + 9)
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        self.assertEqual(result["state"], weekly_assets.CONFLICT)
        self.assertIn("FILE_SIZE_MISMATCH", result["reasons"])

    def test_wrong_folder_ancestry_is_a_conflict(self) -> None:
        self.state.seed_folder(HOMEROOM, 8001, "course files")
        # Same leaf name, wrong parent chain.
        self.state.seed_folder(HOMEROOM, 8003, "course files/Q2W7 Newsletter/Spirit Week", 8001)
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        self.assertEqual(result["state"], weekly_assets.FOLDER_MISMATCH)
        self.assertIn("DUPLICATE_FOLDER_NAME_ELSEWHERE", result["reasons"])

    def test_wrong_parent_ancestry_is_a_conflict(self) -> None:
        self.state.seed_folder(HOMEROOM, 8001, "course files")
        self.state.seed_folder(HOMEROOM, 8002, "course files/Q2W7 Newsletter", 8001)
        self.state.seed_folder(HOMEROOM, 8003, "course files/Q2W8 Newsletter/Spirit Week", 8002)
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        self.assertEqual(result["state"], weekly_assets.FOLDER_MISMATCH)

    def test_folder_owned_by_another_course_is_a_conflict(self) -> None:
        self.state.seed_folder(HOMEROOM, 8001, "course files")
        self.state.seed_folder(HOMEROOM, 8002, "course files/Q2W8 Newsletter", 8001)
        self.state.folders[HOMEROOM].append({
            "id": 8003, "full_name": "course files/Q2W8 Newsletter/Spirit Week",
            "parent_folder_id": 8002, "context_type": "course", "context_id": 99999,
        })
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        self.assertEqual(result["state"], weekly_assets.FOLDER_MISMATCH)
        self.assertTrue(
            {"FOLDER_COURSE_MISMATCH", "FOLDER_ANCESTRY_MISMATCH"} & set(result["reasons"]),
            result["reasons"],
        )

    def test_corrupt_hosted_bytes_are_a_conflict(self) -> None:
        self.seed_chain()
        file_id = self.seed_hosted()
        self.state.file_bytes[file_id] = PNG + b"corrupted"
        asset = self.validate(asset_entry())
        result = weekly_assets.verify_hosted(self.client, asset)
        self.assertEqual(result["state"], weekly_assets.CONFLICT)
        self.assertIn("FILE_HASH_MISMATCH", result["reasons"])


class TestAssetRecovery(AssetBase):
    def test_absent_destination_after_failure_is_safe_to_retry(self) -> None:
        self.seed_chain()
        asset = self.validate(asset_entry())
        outcome = weekly_assets.reconcile_after_failure(self.client, asset, write_attempted=True)
        self.assertEqual(outcome["recovery"], "SAFE_TO_RETRY")
        self.assertTrue(outcome["retryAllowed"])

    def test_matching_destination_after_failure_is_completed(self) -> None:
        self.seed_chain()
        self.seed_hosted()
        asset = self.validate(asset_entry())
        outcome = weekly_assets.reconcile_after_failure(self.client, asset, write_attempted=True)
        self.assertEqual(outcome["recovery"], "COMPLETED_VERIFIED")
        self.assertFalse(outcome["retryAllowed"])

    def test_conflict_after_failure_requires_manual_reconciliation(self) -> None:
        self.seed_chain()
        self.seed_hosted(size=1)
        asset = self.validate(asset_entry())
        outcome = weekly_assets.reconcile_after_failure(self.client, asset, write_attempted=True)
        self.assertEqual(outcome["recovery"], "MANUAL_RECONCILIATION_REQUIRED")
        self.assertFalse(outcome["retryAllowed"])

    def test_missing_folder_after_failure_replays_from_folder_stage(self) -> None:
        asset = self.validate(asset_entry())
        outcome = weekly_assets.reconcile_after_failure(self.client, asset, write_attempted=True)
        self.assertEqual(outcome["recovery"], "FOLDER_MISSING_REPLAY_FROM_FOLDER_STAGE")


class TestAssetPublishGate(AssetBase):
    def test_publish_proceeds_when_assets_already_hosted(self) -> None:
        self.seed_chain()
        self.seed_hosted()
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors, assets=[asset_entry()])
        run = self.prepare(path)
        result = self.publish(run)
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["packet"]["assets"]["declared"], 1)

    def test_publish_fails_closed_when_an_upload_is_needed(self) -> None:
        self.seed_chain()
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors, assets=[asset_entry()])
        run = self.prepare(path)
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, weekly_assets.LIVE_PENDING)
        self.assertEqual(self.writes(), 0)

    def test_asset_conflict_blocks_all_writes(self) -> None:
        self.seed_chain()
        self.seed_hosted(size=1)
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        run = self.prepare(self.plan(descriptors, assets=[asset_entry()]))
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["verdict"], "FAIL")
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, "PREFLIGHT_CONFLICT")
        self.assertEqual(self.writes(), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
