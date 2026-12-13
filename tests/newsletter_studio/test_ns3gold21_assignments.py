#!/usr/bin/env python3
"""NS3 GOLD 2.1 assignment create/update reconciliation tests.

Every case runs against the fake Canvas release server. The tests prove the
read-only classifier, the stale-local-data refusal, duplicate detection and the
fail-closed live gate. No real Canvas endpoint is contacted.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.newsletter_studio.test_ns3gold2_weekly import MATH, WeeklyBase, iso, now  # noqa: E402
from scripts.newsletter_studio.publishing import weekly_plan  # noqa: E402
from scripts.newsletter_studio.publishing import assignment_updates, weekly_runner  # noqa: E402
from scripts.newsletter_studio.publishing.models import PublishingError  # noqa: E402

DUE = "2026-12-15T04:59:00+00:00"


def settings(**overrides) -> dict:
    value = {
        "title": "Lesson 61",
        "assignmentGroupId": 60321,
        "pointsPossible": 10,
        "gradingType": "points",
        "submissionTypes": ["online_text_entry"],
        "dueAt": DUE,
        "published": True,
        "omitFromFinalGrade": False,
    }
    value.update(overrides)
    return value


def live_record(**overrides) -> dict:
    value = {
        "id": 5001,
        "name": "Lesson 61",
        "description": "<p>lesson</p>",
        "assignment_group_id": 60321,
        "points_possible": 10,
        "grading_type": "points",
        "submission_types": ["online_text_entry"],
        "due_at": DUE,
        "published": True,
        "omit_from_final_grade": False,
    }
    value.update(overrides)
    return value


class UpdateBase(WeeklyBase):
    def seed_assignment(self, record: dict | None = None) -> dict:
        value = record or live_record()
        self.state.assignments.setdefault(MATH, []).append(value)
        return value

    def update(self, **overrides) -> dict:
        entry = {
            "descriptorId": "assignment-update:math:lesson-61",
            "courseId": MATH,
            "assignmentId": "5001",
            "title": "Lesson 61",
            "settings": settings(**overrides),
        }
        before = self.state.assignments.get(MATH) or []
        if before:
            entry["beforeStateSha256"] = assignment_updates.before_state_sha256(before[0])
        return assignment_updates.validate_update(entry)

    def plan_with_update(self, update: dict):
        import json

        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        document = {
            "schemaVersion": 1,
            "week": self.WEEK if hasattr(self, "WEEK") else "Q2W8",
            "stage": "content",
            "status": "DRAFT",
            "timezone": weekly_plan.TIMEZONE,
            "weekWindow": {
                "startUtc": "2026-12-07T05:00:00+00:00",
                "endUtc": "2026-12-12T04:59:00+00:00",
            },
            "releaseEpoch": 1,
            "recoveryEvidenceSha256": None,
            "supersedes": [],
            "assets": [],
            "descriptors": descriptors,
            "assignmentUpdates": [self._raw_update(update)],
        }
        document["status"] = "APPROVED"
        document["ownerApproval"] = weekly_plan.sign_approval(
            document,
            approved_by="owner-test",
            approved_at=iso(now()),
            private_key_path=self.private,
            public_key_path=self.public,
        )
        path = self.plan_dir / "week.json"
        path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        return self.prepare(path)

    @staticmethod
    def _raw_update(update: dict) -> dict:
        return {
            "descriptorId": update["descriptorId"],
            "courseId": update["courseId"],
            "assignmentId": update["assignmentId"],
            "title": update["title"],
            "beforeStateSha256": update["beforeStateSha256"],
            "settings": update["rawSettings"],
        }


class TestUpdateValidation(UpdateBase):
    def test_complete_settings_normalize(self) -> None:
        self.seed_assignment()
        update = self.update()
        self.assertEqual(update["settings"]["pointsPossible"], 10)
        self.assertEqual(update["settings"]["dueAt"], "2026-12-15T04:59:00+00:00")

    def test_missing_field_refused(self) -> None:
        incomplete = settings()
        incomplete.pop("omitFromFinalGrade")
        with self.assertRaises(PublishingError) as ctx:
            assignment_updates.validate_update({
                "descriptorId": "x", "courseId": MATH, "assignmentId": "1", "settings": incomplete,
            })
        self.assertEqual(ctx.exception.code, "ASSIGNMENT_SETTINGS_INCOMPLETE")

    def test_unknown_field_refused(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            assignment_updates.validate_update({
                "descriptorId": "x", "courseId": MATH, "assignmentId": "1",
                "settings": settings(quizQuestions=3),
            })
        self.assertEqual(ctx.exception.code, "ASSIGNMENT_SETTINGS_UNKNOWN")

    def test_naive_due_date_refused(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            assignment_updates.validate_update({
                "descriptorId": "x", "courseId": MATH, "assignmentId": "1",
                "settings": settings(dueAt="2026-12-15T04:59:00"),
            })
        self.assertEqual(ctx.exception.code, "ASSIGNMENT_DUE_INVALID")

    def test_unapproved_course_refused(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            assignment_updates.validate_update({
                "descriptorId": "x", "courseId": 99999, "assignmentId": "1", "settings": settings(),
            })
        self.assertEqual(ctx.exception.code, "ASSIGNMENT_COURSE_NOT_ALLOWED")


class TestUpdateClassification(UpdateBase):
    def test_already_correct_requires_no_update(self) -> None:
        self.seed_assignment()
        result = assignment_updates.classify(self.client, self.update())
        self.assertEqual(result["state"], assignment_updates.ALREADY_CORRECT)
        self.assertEqual(result["changes"], [])

    def test_point_change_is_detected(self) -> None:
        self.seed_assignment()
        result = assignment_updates.classify(self.client, self.update(pointsPossible=20))
        self.assertEqual(result["state"], assignment_updates.NEEDS_UPDATE)
        self.assertEqual(result["changes"], [{"field": "pointsPossible", "from": 10.0, "to": 20.0}])

    def test_due_date_change_is_detected(self) -> None:
        self.seed_assignment()
        result = assignment_updates.classify(self.client, self.update(dueAt="2026-12-16T04:59:00+00:00"))
        self.assertEqual(result["state"], assignment_updates.NEEDS_UPDATE)
        self.assertEqual([item["field"] for item in result["changes"]], ["dueAt"])

    def test_group_change_is_detected(self) -> None:
        self.seed_assignment()
        result = assignment_updates.classify(self.client, self.update(assignmentGroupId=60322))
        self.assertEqual([item["field"] for item in result["changes"]], ["assignmentGroupId"])

    def test_grading_type_change_is_detected(self) -> None:
        self.seed_assignment()
        result = assignment_updates.classify(self.client, self.update(gradingType="percent"))
        self.assertEqual([item["field"] for item in result["changes"]], ["gradingType"])

    def test_publish_state_change_is_detected(self) -> None:
        self.seed_assignment()
        result = assignment_updates.classify(self.client, self.update(published=False))
        self.assertEqual([item["field"] for item in result["changes"]], ["published"])

    def test_submission_type_change_is_detected(self) -> None:
        self.seed_assignment()
        result = assignment_updates.classify(self.client, self.update(submissionTypes=["on_paper"]))
        self.assertEqual([item["field"] for item in result["changes"]], ["submissionTypes"])

    def test_final_grade_exclusion_change_is_detected(self) -> None:
        self.seed_assignment()
        result = assignment_updates.classify(self.client, self.update(omitFromFinalGrade=True))
        self.assertEqual([item["field"] for item in result["changes"]], ["omitFromFinalGrade"])

    def test_teacher_edit_blocks_stale_local_update(self) -> None:
        record = self.seed_assignment()
        update = self.update(pointsPossible=20)
        # The teacher changes the assignment after the update was planned.
        record["points_possible"] = 15
        result = assignment_updates.classify(self.client, update)
        self.assertEqual(result["state"], assignment_updates.STALE_LOCAL_STATE)
        self.assertIn("ASSIGNMENT_BEFORE_STATE_CHANGED", result["reasons"])

    def test_duplicate_title_is_ambiguous(self) -> None:
        self.seed_assignment()
        self.seed_assignment(live_record(id=5002))
        entry = {
            "descriptorId": "assignment-update:math:lesson-61",
            "courseId": MATH,
            "title": "Lesson 61",
            "beforeStateSha256": "a" * 64,
            "settings": settings(),
        }
        result = assignment_updates.classify(self.client, assignment_updates.validate_update(entry))
        self.assertEqual(result["state"], assignment_updates.AMBIGUOUS_DUPLICATE_TITLE)

    def test_missing_assignment_is_reported(self) -> None:
        update = assignment_updates.validate_update({
            "descriptorId": "assignment-update:math:missing",
            "courseId": MATH,
            "title": "Lesson 61",
            "beforeStateSha256": "a" * 64,
            "settings": settings(),
        })
        result = assignment_updates.classify(self.client, update)
        self.assertEqual(result["state"], assignment_updates.NOT_FOUND)

    def test_verify_applied_passes_after_a_change(self) -> None:
        record = self.seed_assignment()
        update = self.update(pointsPossible=20)
        record["points_possible"] = 20
        verification = assignment_updates.verify_applied(self.client, update)
        self.assertEqual(verification["verdict"], "PASS")

    def test_verify_applied_fails_when_change_missing(self) -> None:
        self.seed_assignment()
        verification = assignment_updates.verify_applied(self.client, self.update(pointsPossible=20))
        self.assertEqual(verification["verdict"], "FAIL")
        self.assertEqual(verification["remainingChanges"][0]["field"], "pointsPossible")

    def test_backup_record_captures_before_state(self) -> None:
        record = self.seed_assignment()
        update = self.update()
        backup = assignment_updates.backup_record(update, record)
        self.assertEqual(backup["beforeStateSha256"], assignment_updates.before_state_sha256(record))
        self.assertEqual(backup["raw"]["points_possible"], 10)


class TestUpdatePublishGate(UpdateBase):
    def test_publish_allows_already_correct_updates(self) -> None:
        self.seed_assignment()
        run = self.plan_with_update(self.update())
        result = self.publish(run)
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["packet"]["assignmentUpdates"]["declared"], 1)

    def test_publish_fails_closed_when_update_needed(self) -> None:
        self.seed_assignment()
        run = self.plan_with_update(self.update(pointsPossible=20))
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, assignment_updates.LIVE_PENDING)
        self.assertEqual(self.writes(), 0)

    def test_stale_before_state_blocks_all_writes(self) -> None:
        record = self.seed_assignment()
        update = self.update(pointsPossible=20)
        record["points_possible"] = 15
        run = self.plan_with_update(update)
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["verdict"], "FAIL")
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, "PREFLIGHT_CONFLICT")
        self.assertEqual(self.writes(), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
