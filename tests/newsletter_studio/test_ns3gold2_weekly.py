#!/usr/bin/env python3
"""NS3 GOLD 2.0 weekly publisher tests against a fake Canvas release.

Covers the reusable weekly pipeline end to end:
pages, assignments, announcements (immediate, scheduled, update, schedule) and
Front Page selection, plus the adversarial cases that delayed Q2W9:

* unauthorized course / invalid plan / unapproved plan
* duplicate assignment and announcement conflicts
* changed page before-state and moved Front Page
* past scheduled announcement (blocked, never posted)
* pagination of the assignment list
* an ambiguous HTTP response after a write (UNKNOWN, never retried)
* two concurrent publishers (one winner, no duplicate)
* a corrupt payload artifact
* a plan that declares assets (owner certification required)
* independent read-only verification

No real Canvas endpoint is contacted. The fake Canvas server is the same one
used by the NS3-T transport certification.
"""
from __future__ import annotations

import hashlib
import json
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.newsletter_studio.test_ns3t_live_transport import FakeCanvasServer  # noqa: E402

from scripts.newsletter_studio.publishing import (  # noqa: E402
    keychain_claims,
    weekly_build,
    release_scope as scope_module,
    replay_authority,
    week9_artifact,
    week9_live_authority as auth,
    week9_live_release as release,
    week9_live_transport as live,
    weekly_plan,
    weekly_runner,
)
from scripts.newsletter_studio.publishing.models import sha_payload, sha_text  # noqa: E402

WEEK = "Q2W8"
SLUG = "q2w8-december-7-11-2026"
TITLE = weekly_plan.canonical_title(WEEK)
MATH, READING, LA, SCIENCE, HOMEROOM = 26404, 26442, 28171, 28166, 26429
MUTATING = ("POST", "PUT", "PATCH", "DELETE")


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.isoformat()


class WeeklyBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ns3gold2-", dir=str(REPO / ".local" / "tmp")))
        self.server = FakeCanvasServer()
        self.server.__enter__()
        self.addCleanup(self.server.__exit__, None, None, None)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.plan_dir = self.tmp / "plan"
        self.plan_dir.mkdir()
        (self.plan_dir / "payloads").mkdir()
        self.out = self.tmp / "out"
        self.keypair = auth.ed25519.generate_keypair(self.tmp / "private.pem", self.tmp / "public.pem")
        self.private = Path(self.keypair["privateKeyPath"])
        self.public = Path(self.keypair["publicKeyPath"])
        pin = mock.patch.object(auth.ed25519, "PUBLIC_KEY_PATH", self.public)
        pin.start()
        self.addCleanup(pin.stop)

        state = self.server.state
        bodies = {}
        for index, course in enumerate((MATH, READING, LA, SCIENCE, HOMEROOM)):
            page_id = str(790000 + index)
            body = f"<p>before {course}</p>"
            bodies[course] = (page_id, body)
            state.seed_page(course, page_id, slug=SLUG, title=TITLE, body=body)
            state.seed_group(course, 60321, "Group")
        state.seed_page(HOMEROOM, "790090", slug="q2w7-december-7-11-2026", title="Q2W7",
                        body="<p>old front page</p>", front_page=True)
        self.state = state
        self.pages = bodies
        self.client = self.make_canvas()

    def make_canvas(self) -> live.Week9LiveCanvas:
        return live.Week9LiveCanvas(
            base_url=self.server.base_url,
            token="SYNTHETIC-TOKEN",
            api_host="127.0.0.1",
            allow_loopback=True,
            clock=now,
        )

    # ---- plan builders -------------------------------------------------
    def page_entry(self, course: int, *, descriptor: str | None = None, body: str | None = None) -> dict:
        page_id, before = self.pages[course]
        html = body if body is not None else f"<h1>Week</h1><p>approved {course}</p>"
        name = f"{descriptor or f'page:{course}'}.html".replace(":", "_")
        (self.plan_dir / "payloads" / name).write_text(html, encoding="utf-8")
        return {
            "descriptorId": descriptor or f"page:{course}",
            "scope": "PAGE_BODY_UPDATE",
            "courseId": course,
            "payloadFile": f"payloads/{name}",
            "payloadSha256": sha_text(html),
            "target": {
                "pageId": page_id, "slug": SLUG, "title": TITLE,
                "published": True, "frontPage": False, "beforeSha256": sha_text(before),
            },
        }

    def assignment_entry(self, course: int = MATH, *, title: str = "Lesson 60",
                         description: str = "<p>Lesson 60</p>") -> dict:
        settings = {
            "courseId": course, "title": title, "assignmentGroupId": 60321,
            "assignmentGroup": "Group", "pointsPossible": 100, "gradingType": "percent",
            "submissionTypes": ["on_paper"], "dueAt": "2026-12-15T04:59:00Z",
            "published": True, "omitFromFinalGrade": False, "description": description,
        }
        return {
            "descriptorId": f"assignment:{course}",
            "scope": "ASSIGNMENT_CREATE",
            "courseId": course,
            "payloadSha256": sha_payload(settings),
            "target": {
                "title": title, "assignmentGroupId": 60321, "assignmentGroup": "Group",
                "settingsSha256": sha_payload(settings), "settings": settings,
            },
        }

    def announcement_entry(self, course: int, *, title: str, message: str,
                           schedule: str | None = None, descriptor: str | None = None) -> dict:
        name = f"{descriptor or f'ann:{course}'}.txt".replace(":", "_")
        (self.plan_dir / "payloads" / name).write_text(message, encoding="utf-8")
        entry = {
            "descriptorId": descriptor or f"announcement:create:{course}",
            "scope": "ANNOUNCEMENT_CREATE",
            "courseId": course,
            "payloadFile": f"payloads/{name}",
            "payloadSha256": sha_text(message),
            "target": {"title": title, "messageSha256": sha_text(message), "published": True},
        }
        if schedule:
            entry["scheduleUtc"] = schedule
        return entry

    def announcement_update_entry(self, course: int = LA, *, announcement_id: str = "4001",
                                  before_title: str = "Week 7", before_message: str = "<p>old</p>",
                                  title: str = "Week 8", message: str = "<p>new</p>") -> dict:
        name = f"ann-update-{course}.txt"
        (self.plan_dir / "payloads" / name).write_text(message, encoding="utf-8")
        return {
            "descriptorId": f"announcement:update:{course}",
            "scope": "ANNOUNCEMENT_UPDATE",
            "courseId": course,
            "payloadFile": f"payloads/{name}",
            "payloadSha256": sha_text(message),
            "target": {
                "announcementId": announcement_id, "title": title,
                "beforeTitle": before_title, "beforeMessageSha256": sha_text(before_message),
                "messageSha256": sha_text(message),
            },
        }

    def seed_announcement(self, course: int = LA, *, announcement_id: str = "4001",
                          title: str = "Week 7", message: str = "<p>old</p>") -> None:
        self.state.topics.setdefault(course, {})[announcement_id] = {
            "id": int(announcement_id), "course_id": course, "title": title, "message": message,
            "is_announcement": True, "published": True, "delayed_post_at": None,
            "posted_at": iso(now()),
        }

    def plan(self, descriptors: list[dict], *, approved: bool = True, assets: list | None = None) -> Path:
        plan = {
            "schemaVersion": 1,
            "week": WEEK,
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
            "assets": assets or [],
            "descriptors": descriptors,
        }
        if approved:
            plan["status"] = "APPROVED"
            plan["ownerApproval"] = weekly_plan.sign_approval(
                plan,
                approved_by="owner-test",
                approved_at=iso(now()),
                private_key_path=self.private,
                public_key_path=self.public,
            )
        path = self.plan_dir / "week.json"
        path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        return path

    def real_activation(self, descriptors: list[dict], *, stage: str = "content") -> Path:
        """Build a genuinely signed activation record with the synthetic key."""
        record = week9_artifact.build_activation_record(
            source_revision="synthetic-weekly-test",
            stage=stage,
            descriptor_ids=[entry["descriptorId"] for entry in descriptors],
            private_key_path=self.private,
            public_key_path=self.public,
        )
        path = self.tmp / f"activation-{stage}.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return path

    def activation_for(self, descriptors: list[dict]):
        record = week9_artifact._verified_activation_for_tests({
            "artifactIdentity": "artifact-weekly-test",
            "releaseStage": scope_module.CONTENT,
            "allowedScopes": sorted(scope_module.CONTENT_SCOPES),
            "allowedCourseIds": sorted(auth.APPROVED_COURSE_IDS),
            "allowedDescriptorIds": sorted(entry["descriptorId"] for entry in descriptors),
        })
        patcher = mock.patch.object(week9_artifact, "assert_activated", return_value=record)
        patcher.start()
        self.addCleanup(patcher.stop)
        return record

    def prepare(self, plan_path: Path, *, require_approved: bool = False) -> weekly_runner.WeeklyRun:
        return weekly_runner.prepare(
            WEEK, plan_path=plan_path, epoch=1, require_approved=require_approved, out_dir=self.out,
        )

    def publish(self, run, *, authority=None, private=None, allow_partial=False):
        return weekly_runner.publish_run(
            run, self.client,
            claim_authority=authority or replay_authority.FileReplayAuthority(self.tmp / "claims"),
            private_key_path=private or self.private,
            public_key_path=self.public,
            allow_partial=allow_partial,
        )

    def writes(self) -> int:
        return sum(1 for item in self.state.requests if item["method"] in MUTATING)

    def full_descriptors(self) -> list[dict]:
        future = iso(now() + timedelta(days=3))
        return [
            self.page_entry(MATH),
            self.page_entry(READING),
            self.page_entry(LA),
            self.page_entry(SCIENCE),
            self.page_entry(HOMEROOM),
            {
                "descriptorId": "frontpage:homeroom",
                "scope": "FRONT_PAGE_SELECTION",
                "courseId": HOMEROOM,
                "payloadSha256": sha_payload({"descriptorId": "frontpage:homeroom"}),
                "target": {
                    "pageId": self.pages[HOMEROOM][0], "slug": SLUG, "title": TITLE,
                    "previousFrontPageId": "790090",
                },
            },
            self.assignment_entry(MATH),
            self.assignment_entry(READING),
            self.announcement_entry(MATH, title="Math week", message="<p>math</p>"),
            self.announcement_entry(READING, title="Reading week", message="<p>reading</p>", schedule=future),
        ]


class TestWeeklyRelease(WeeklyBase):
    def test_full_week_publishes_and_verifies_without_duplicates(self) -> None:
        descriptors = self.full_descriptors()
        self.activation_for(descriptors)
        run = self.prepare(self.plan(descriptors))
        result = self.publish(run)
        self.assertEqual(result["verdict"], "PASS", result["packet"].get("receipts"))
        statuses = {item["descriptorId"]: item["status"] for item in result["packet"]["receipts"]}
        self.assertEqual(set(statuses.values()), {release.VERIFIED}, statuses)

        # Pages updated, one assignment per course, one announcement each,
        # front page moved.
        self.assertEqual(self.state.pages[MATH][self.pages[MATH][0]]["body"], "<h1>Week</h1><p>approved 26404</p>")
        self.assertEqual(len(self.state.assignments[MATH]), 1)
        self.assertEqual(len(self.state.assignments[READING]), 1)
        self.assertEqual(self.state.front_pages[HOMEROOM], self.pages[HOMEROOM][0])

        verify = weekly_runner.verify_run(run, self.client, expect_published=True)
        self.assertEqual(verify["verdict"], "PASS", verify)
        self.assertEqual(len(verify["verified"]), len(descriptors))
        scopes = {entry["scope"] for entry in descriptors}
        self.assertEqual(
            scopes,
            {"PAGE_BODY_UPDATE", "ASSIGNMENT_CREATE", "ANNOUNCEMENT_CREATE", "FRONT_PAGE_SELECTION"},
            "the end-to-end release did not exercise every weekly operation kind",
        )

        # A second publish must not duplicate anything.
        second = self.publish(run)
        self.assertIn(second["verdict"], ("PASS", "WARN"))
        self.assertEqual(second["packet"]["mutationCount"], 0)
        self.assertEqual(len(self.state.assignments[MATH]), 1)
        self.assertEqual(len(self.state.assignments[READING]), 1)
        titles = [item["title"] for course in (MATH, READING) for item in self.state.topics.get(course, {}).values()]
        self.assertEqual(sorted(titles), ["Math week", "Reading week"])

    def test_draft_plan_is_previewable_but_not_publishable(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        run = self.prepare(self.plan(descriptors, approved=False))
        preview = weekly_runner.preview_run(run, self.client)
        self.assertEqual(preview["verdict"], "PASS")
        self.assertEqual(self.writes(), 0)
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, "OWNER_APPROVAL_REQUIRED")
        self.assertEqual(self.writes(), 0)

    def test_stale_owner_approval_is_rejected(self) -> None:
        descriptors = [self.page_entry(MATH)]
        path = self.plan(descriptors)
        document = json.loads(path.read_text())
        document["descriptors"][0]["target"]["beforeSha256"] = "9" * 64
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            weekly_plan.load_plan(WEEK, path=path)
        self.assertEqual(ctx.exception.code, "WEEK_PLAN_INVALID")
        self.assertIn("ownerApproval.planSha256", str(ctx.exception))

    def test_draft_can_be_previewed_then_approved_and_published(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors, approved=False)
        preview_dir = self.tmp / "preview"
        draft = weekly_runner.prepare(WEEK, plan_path=path, out_dir=preview_dir, scratch=True)
        self.assertEqual(weekly_runner.preview_run(draft, self.client)["verdict"], "PASS")
        self.assertEqual(self.writes(), 0)
        # Owner approves the same content; the status transition must not be
        # blocked by the preview evidence.
        approved = json.loads(path.read_text())
        approved["status"] = "APPROVED"
        approved["ownerApproval"] = weekly_plan.sign_approval(
            approved, approved_by="owner-test", approved_at=iso(now()),
            private_key_path=self.private, public_key_path=self.public,
        )
        path.write_text(json.dumps(approved), encoding="utf-8")
        run = self.prepare(path)
        result = self.publish(run)
        self.assertEqual(result["verdict"], "PASS", result["packet"].get("receipts"))
        self.assertEqual(self.writes(), 1)

    def test_orchestrator_change_invalidates_the_owner_approval(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors)
        plan, _ = weekly_plan.load_plan(WEEK, path=path, require_approved=True)
        self.assertEqual(plan["ownerApproval"]["orchestratorSha256"], weekly_build.orchestrator_sha256())
        with mock.patch.object(weekly_build, "orchestrator_sha256", return_value="0" * 64):
            with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
                weekly_plan.load_plan(WEEK, path=path, require_approved=True)
            self.assertIn("orchestrator changed", str(ctx.exception))
            with self.assertRaises(weekly_plan.WeekPlanError):
                self.prepare(path)
        # With the real sources, the approval is valid again.
        run = self.prepare(path)
        self.assertEqual(self.publish(run)["verdict"], "PASS")
        self.assertEqual(self.writes(), 1)

    def test_cli_approve_signs_the_exact_plan_content(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors, approved=False)
        rc = weekly_runner.main([
            "--week", WEEK, "--approve", "--plan", str(path),
            "--private-key", str(self.private), "--public-key", str(self.public),
            "--approved-by", "owner-test", "--json",
        ])
        self.assertEqual(rc, 0)
        plan, _ = weekly_plan.load_plan(WEEK, path=path, require_approved=True)
        self.assertEqual(plan["status"], "APPROVED")
        self.assertEqual(plan["ownerApproval"]["planSha256"], weekly_plan.plan_fingerprint(plan))

    def test_plan_can_be_reapproved_after_an_edit(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors)
        document = json.loads(path.read_text())
        document["descriptors"][0]["target"]["beforeSha256"] = "8" * 64
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError):
            weekly_plan.load_plan(WEEK, path=path, require_approved=True)
        rc = weekly_runner.main([
            "--week", WEEK, "--approve", "--plan", str(path),
            "--private-key", str(self.private), "--public-key", str(self.public),
            "--approved-by", "owner-test", "--json",
        ])
        self.assertEqual(rc, 0)
        plan, _ = weekly_plan.load_plan(WEEK, path=path, require_approved=True)
        self.assertEqual(plan["descriptors"][0]["target"]["beforeSha256"], "8" * 64)

    def test_unsigned_or_forged_approval_is_refused(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors)
        document = json.loads(path.read_text())
        document["ownerApproval"]["signature"] = "00" * 64
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            weekly_plan.load_plan(WEEK, path=path, require_approved=True)
        self.assertIn("signature", str(ctx.exception).lower())
        self.assertEqual(self.writes(), 0)

    def test_wrong_stage_activation_fails_before_any_local_evidence(self) -> None:
        descriptors = [self.page_entry(MATH)]
        assets = week9_artifact._verified_activation_for_tests({
            "artifactIdentity": "artifact-assets-test",
            "releaseStage": scope_module.ASSETS,
            "allowedScopes": sorted(scope_module.STAGE_SCOPES[scope_module.ASSETS]),
            "allowedCourseIds": sorted(scope_module.STAGE_COURSES[scope_module.ASSETS]),
            "allowedDescriptorIds": sorted(entry["descriptorId"] for entry in descriptors),
        })
        patcher = mock.patch.object(week9_artifact, "assert_activated", return_value=assets)
        patcher.start()
        self.addCleanup(patcher.stop)
        run = self.prepare(self.plan(descriptors))
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, "ACTIVATION_STAGE_MISMATCH")
        self.assertFalse((self.out / "execution-manifest.json").exists())
        self.assertEqual(self.writes(), 0)

    def test_publish_through_a_real_signed_content_activation(self) -> None:
        descriptors = [self.page_entry(MATH), self.assignment_entry(MATH)]
        activation = self.real_activation(descriptors)
        with weekly_runner.activation_file(activation):
            run = self.prepare(self.plan(descriptors))
            self.assertEqual(
                run.manifest.get("week"), WEEK,
            )
            result = self.publish(run)
        self.assertEqual(result["verdict"], "PASS", result["packet"].get("receipts"))
        self.assertEqual(self.state.pages[MATH][self.pages[MATH][0]]["body"],
                         "<h1>Week</h1><p>approved 26404</p>")

    def test_malformed_plan_is_rejected_before_any_epoch_is_frozen(self) -> None:
        cases = []
        page = self.page_entry(MATH)
        del page["target"]["frontPage"]
        cases.append(page)
        assignment = self.assignment_entry(MATH)
        assignment["target"]["settings"].pop("pointsPossible")
        cases.append(assignment)
        front = {
            "descriptorId": "frontpage:x", "scope": "FRONT_PAGE_SELECTION", "courseId": HOMEROOM,
            "payloadSha256": sha_payload({"descriptorId": "frontpage:x"}),
            "target": {"pageId": self.pages[HOMEROOM][0], "previousFrontPageId": "790090"},
        }
        cases.append(front)
        for entry in cases:
            self.activation_for([entry])
            with self.assertRaises(weekly_plan.WeekPlanError):
                self.prepare(self.plan([entry]))

    def test_unauthorized_course_is_refused_without_writing(self) -> None:
        descriptors = [self.page_entry(MATH)]
        descriptors[0]["courseId"] = 99999
        self.activation_for(descriptors)
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            self.prepare(self.plan(descriptors))
        self.assertEqual(ctx.exception.code, "WEEK_PLAN_INVALID")
        self.assertIn("not an approved course", str(ctx.exception))
        self.assertEqual(self.writes(), 0)

    def test_wrong_week_page_identity_is_refused(self) -> None:
        descriptors = [self.page_entry(MATH)]
        descriptors[0]["target"]["slug"] = "q2w9-december-14-18-2026"
        self.activation_for(descriptors)
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            self.prepare(self.plan(descriptors))
        self.assertIn("canonical", str(ctx.exception))
        self.assertEqual(self.writes(), 0)

    def test_plan_with_assets_is_preflightable_but_publish_fails_closed(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors, assets=[{
            "descriptorId": "asset:q2w8:x",
            "courseId": 26429,
            "filename": "x.png", "mime": "image/png", "size": 10,
            "sha256": "a" * 64, "folderPath": "Course Files / Q2W8 Newsletter / Spirit Week",
            "parentFolderPath": "Course Files / Q2W8 Newsletter",
        }])
        run = self.prepare(path)
        self.assertEqual(len(run.assets), 1)
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["assets"]["checks"][0]["state"], "FOLDER_ABSENT")
        self.assertFalse(report["assets"]["liveUploadCertified"])
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            weekly_runner.publish_run(run, self.client)
        self.assertEqual(ctx.exception.code, "ASSET_HOSTING_LIVE_PENDING_CERTIFICATION")
        self.assertEqual(self.writes(), 0)


class TestWeeklyAdversarial(WeeklyBase):
    def test_duplicate_assignment_conflict_blocks_every_write(self) -> None:
        descriptors = [self.page_entry(MATH), self.assignment_entry(MATH, title="Lesson 60")]
        self.activation_for(descriptors)
        self.state.assignments[MATH] = [{
            "id": 1, "name": "Lesson 60", "description": "<p>a different task</p>",
            "assignment_group_id": 60321, "points_possible": 50, "grading_type": "points",
            "submission_types": ["online_text_entry"], "due_at": None, "published": True,
            "omit_from_final_grade": False,
        }]
        run = self.prepare(self.plan(descriptors))
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("ASSIGNMENT_CONFLICT", {item["reason"] for item in report["conflicts"]})
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, "PREFLIGHT_CONFLICT")
        self.assertEqual(self.writes(), 0)

    def test_duplicate_announcement_conflict_blocks_every_write(self) -> None:
        descriptors = [self.announcement_entry(MATH, title="Math week", message="<p>new</p>")]
        self.activation_for(descriptors)
        self.state.topics[MATH] = {"4009": {
            "id": 4009, "course_id": MATH, "title": "Math week", "message": "<p>old</p>",
            "is_announcement": True, "published": True, "delayed_post_at": None,
            "posted_at": iso(now()),
        }}
        run = self.prepare(self.plan(descriptors))
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["verdict"], "FAIL")
        with self.assertRaises(weekly_runner.WeeklyReleaseError):
            self.publish(run)
        self.assertEqual(self.writes(), 0)

    def test_changed_page_before_state_blocks_the_release(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        page_id = self.pages[MATH][0]
        self.state.pages[MATH][page_id]["body"] = "<p>someone edited this</p>"
        run = self.prepare(self.plan(descriptors))
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("PAGE_BEFORE_STATE_CHANGED", {item["reason"] for item in report["conflicts"]})
        self.assertEqual(self.writes(), 0)

    def test_moved_front_page_blocks_the_release(self) -> None:
        descriptors = [{
            "descriptorId": "frontpage:homeroom",
            "scope": "FRONT_PAGE_SELECTION",
            "courseId": HOMEROOM,
            "payloadSha256": sha_payload({"descriptorId": "frontpage:homeroom"}),
            "target": {
                "pageId": self.pages[HOMEROOM][0], "slug": SLUG, "title": TITLE,
                "previousFrontPageId": "790090",
            },
        }]
        self.activation_for(descriptors)
        self.state.front_pages[HOMEROOM] = "790091"
        self.state.pages[HOMEROOM]["790091"] = {
            "page_id": "790091", "url": "moved", "title": "Moved", "body": "", "published": True,
        }
        run = self.prepare(self.plan(descriptors))
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("FRONT_PAGE_BEFORE_STATE_CHANGED", {item["reason"] for item in report["conflicts"]})
        self.assertEqual(self.writes(), 0)

    def test_past_schedule_is_blocked_and_never_posted(self) -> None:
        past = iso(now() - timedelta(hours=2))
        descriptors = [self.announcement_entry(MATH, title="Late", message="<p>late</p>", schedule=past)]
        self.activation_for(descriptors)
        run = self.prepare(self.plan(descriptors))
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["blocked"][0]["reason"], "SCHEDULE_IN_PAST")
        self.assertEqual(report["verdict"], "WARN")
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, "PARTIAL_RELEASE_BLOCKED")
        self.assertEqual(self.writes(), 0)
        self.assertEqual(len(self.state.topics.get(MATH, {})), 0)

    def test_pagination_finds_the_existing_assignment(self) -> None:
        descriptors = [self.assignment_entry(MATH, title="Lesson 60")]
        self.activation_for(descriptors)
        settings = descriptors[0]["target"]["settings"]
        self.state.behaviors["paginate_assignments"] = True
        for index in range(5):
            self.state.assignments.setdefault(MATH, []).append({
                "id": 900 + index, "name": f"Other {index}", "description": "",
                "assignment_group_id": 60321, "points_possible": 10, "grading_type": "points",
                "submission_types": ["on_paper"], "due_at": None, "published": True,
                "omit_from_final_grade": False,
            })
        self.state.assignments[MATH].append({
            "id": 999, "name": "Lesson 60", "description": settings["description"],
            "assignment_group_id": 60321, "points_possible": 100, "grading_type": "percent",
            "submission_types": ["on_paper"], "due_at": settings["dueAt"], "published": True,
            "omit_from_final_grade": False,
        })
        run = self.prepare(self.plan(descriptors))
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["checks"][0]["state"], "ALREADY_SATISFIED")
        result = self.publish(run)
        self.assertEqual(result["packet"]["mutationCount"], 0)

    def test_ambiguous_response_after_write_is_never_retried(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        self.state.behaviors["mutate_then_fail"] = True
        run = self.prepare(self.plan(descriptors))
        with self.assertRaises(Exception):
            self.publish(run)
        checkpoint = json.loads((self.out / "recovery-checkpoint.json").read_text())
        self.assertEqual(checkpoint["errorCode"], "CANVAS_HTTP_ERROR")
        ledger = json.loads((self.out / "ledger" / "ledger.json").read_text())
        self.assertEqual(ledger["entries"][descriptors[0]["descriptorId"]]["status"], release.UNKNOWN)
        writes_after_failure = self.writes()
        with self.assertRaises(Exception):
            self.publish(run)
        self.assertEqual(self.writes(), writes_after_failure, "an UNKNOWN operation was retried")

    def test_concurrent_publishers_have_one_winner_and_no_duplicate(self) -> None:
        descriptors = [self.announcement_entry(MATH, title="Only once", message="<p>once</p>")]
        self.activation_for(descriptors)
        plan_path = self.plan(descriptors)
        run_a = self.prepare(plan_path)
        run_b = weekly_runner.prepare(
            WEEK, plan_path=plan_path, epoch=1, out_dir=self.tmp / "out-b",
        )
        authorities = [
            replay_authority.FileReplayAuthority(self.tmp / "claims", timeout_seconds=5),
        ]
        authorities[0].lock_path = self.tmp / "lock-a"
        second = replay_authority.FileReplayAuthority(self.tmp / "claims", timeout_seconds=5)
        second.lock_path = self.tmp / "lock-b"
        results: list[str] = []
        barrier = threading.Barrier(2)

        def worker(run, authority):
            barrier.wait()
            try:
                result = self.publish(run, authority=authority)
                results.append(result["verdict"])
            except Exception as exc:  # noqa: BLE001
                results.append(getattr(exc, "code", type(exc).__name__))

        threads = [
            threading.Thread(target=worker, args=(run_a, authorities[0])),
            threading.Thread(target=worker, args=(run_b, second)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(len(self.state.topics.get(MATH, {})), 1, f"duplicate announcement: {results}")
        self.assertTrue(any(value in ("PASS", "WARN") for value in results), results)

    def test_an_epoch_cannot_be_refrozen_with_different_content(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        self.prepare(self.plan(descriptors))
        frozen = self.out / "frozen-content.json"
        before = frozen.read_bytes()
        changed = [self.page_entry(MATH, body="<p>different content</p>")]
        self.plan(changed)
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.prepare(self.plan(changed))
        self.assertEqual(ctx.exception.code, "EPOCH_FROZEN_MANIFEST_CONFLICT")
        self.assertEqual(frozen.read_bytes(), before, "frozen epoch evidence was rewritten")
        self.assertEqual(self.writes(), 0)

    def test_corrupt_payload_artifact_is_refused(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors)
        payload = self.plan_dir / descriptors[0]["payloadFile"]
        payload.write_text("<p>tampered</p>", encoding="utf-8")
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.prepare(path)
        self.assertEqual(ctx.exception.code, "PAYLOAD_MISMATCH")
        self.assertEqual(self.writes(), 0)

    def test_invalid_signing_key_is_rejected(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        other = auth.ed25519.generate_keypair(self.tmp / "other-private.pem", self.tmp / "other-public.pem")
        run = self.prepare(self.plan(descriptors))
        with self.assertRaises(Exception) as ctx:
            self.publish(run, private=Path(other["privateKeyPath"]))
        self.assertIn("KEY_MISMATCH", str(ctx.exception).upper() + getattr(ctx.exception, "code", ""))
        self.assertEqual(self.writes(), 0)

    def test_epoch_two_without_recovery_evidence_is_refused(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        path = self.plan(descriptors)
        document = json.loads(path.read_text())
        document["releaseEpoch"] = 2
        document["status"] = "DRAFT"
        document.pop("ownerApproval", None)
        path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaises(weekly_plan.WeekPlanError):
            self.prepare(path, require_approved=True)
        self.assertEqual(self.writes(), 0)


KEYCHAIN_AVAILABLE = platform.system() == "Darwin" and bool(shutil.which("security"))


class TestWeeklyKeychainIntegration(WeeklyBase):
    @unittest.skipUnless(KEYCHAIN_AVAILABLE, "macOS Keychain unavailable")
    def test_publish_through_isolated_keychain_does_zero_secret_reads(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="ns3gold2-claims-", dir=str(REPO / ".local" / "tmp")))
        keychain = tmp / "claims.keychain-db"
        password = secrets.token_hex(16)
        security = shutil.which("security")
        subprocess.run([security, "create-keychain", "-p", password, str(keychain)], check=True, capture_output=True)
        subprocess.run([security, "unlock-keychain", "-p", password, str(keychain)], check=True, capture_output=True)
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.addCleanup(subprocess.run, [security, "delete-keychain", str(keychain)], capture_output=True)
        descriptors = [self.page_entry(MATH), self.assignment_entry(MATH),
                       self.announcement_entry(MATH, title="Keychain", message="<p>kc</p>")]
        self.activation_for(descriptors)
        authority = keychain_claims.KeychainClaimAuthority(
            keychain_path=keychain, lock_path=tmp / "claims.lock", timeout_seconds=5,
            service=keychain_claims.SERVICE + ".weekly-test",
        )
        run = self.prepare(self.plan(descriptors))
        result = self.publish(run, authority=authority)
        self.assertEqual(result["verdict"], "PASS", result["packet"].get("receipts"))
        self.assertEqual(authority.secret_reads, 0, "publishing requested ACL-gated secret data")
        self.assertEqual(result["packet"]["claimAuthoritySecretReads"], 0)


class TestWeeklyEvidenceHygiene(WeeklyBase):
    def test_release_evidence_contains_no_bearer_tokens(self) -> None:
        descriptors = [self.page_entry(MATH), self.announcement_entry(MATH, title="T", message="<p>m</p>")]
        self.activation_for(descriptors)
        result = self.publish(self.prepare(self.plan(descriptors)))
        self.assertEqual(result["verdict"], "PASS")
        for path in sorted(self.out.rglob("*")):
            if not path.is_file():
                continue
            raw = path.read_bytes()
            self.assertNotIn(b"SYNTHETIC-TOKEN", raw, f"Canvas token leaked into {path}")
            self.assertNotIn(b'"claimToken"', raw, f"claim bearer token leaked into {path}")


class TestRecoveryAndScheduling(WeeklyBase):
    def test_schedule_closing_before_publish_stops_before_any_write(self) -> None:
        future = iso(now() + timedelta(hours=1))
        descriptors = [self.announcement_entry(MATH, title="Window", message="<p>w</p>", schedule=future)]
        self.activation_for(descriptors)
        run = self.prepare(self.plan(descriptors))
        run.operations[0].scheduleUtc = iso(now() - timedelta(minutes=5))
        with self.assertRaises(weekly_runner.WeeklyReleaseError) as ctx:
            self.publish(run)
        self.assertEqual(ctx.exception.code, "SCHEDULE_WINDOW_CLOSED")
        self.assertEqual(self.writes(), 0)

    def test_front_page_restore_is_backed_up_before_the_change(self) -> None:
        descriptors = [{
            "descriptorId": "frontpage:restore",
            "scope": "FRONT_PAGE_RESTORE",
            "courseId": HOMEROOM,
            "payloadSha256": sha_payload({"descriptorId": "frontpage:restore"}),
            "target": {
                "pageId": self.pages[HOMEROOM][0], "slug": SLUG, "title": TITLE,
                "currentFrontPageId": "790090",
            },
        }]
        self.activation_for(descriptors)
        result = self.publish(self.prepare(self.plan(descriptors)))
        self.assertEqual(result["verdict"], "PASS", result["packet"].get("receipts"))
        self.assertEqual(self.state.front_pages[HOMEROOM], self.pages[HOMEROOM][0])
        snapshots = sorted((self.out / "backups" / "frontPages").glob("frontpage_restore-*.json"))
        self.assertEqual(len(snapshots), 1, "Front Page before-state was not backed up")
        self.assertEqual(json.loads(snapshots[0].read_text())["frontPageId"], "790090")

    def test_verify_warns_for_a_blocked_only_plan(self) -> None:
        past = iso(now() - timedelta(hours=2))
        descriptors = [self.announcement_entry(MATH, title="Late", message="<p>late</p>", schedule=past)]
        self.activation_for(descriptors)
        run = self.prepare(self.plan(descriptors))
        result = weekly_runner.verify_run(run, self.client)
        self.assertEqual(result["verdict"], "WARN")
        self.assertEqual(result["notApplied"], [])


class TestAnnouncementUpdate(WeeklyBase):
    def test_update_is_applied_and_the_before_state_is_backed_up(self) -> None:
        self.seed_announcement()
        descriptors = [self.announcement_update_entry()]
        self.activation_for(descriptors)
        result = self.publish(self.prepare(self.plan(descriptors)))
        self.assertEqual(result["verdict"], "PASS", result["packet"].get("receipts"))
        self.assertEqual(self.state.topics[LA]["4001"]["message"], "<p>new</p>")
        self.assertEqual(self.state.topics[LA]["4001"]["title"], "Week 8")
        snapshots = sorted((self.out / "backups" / "announcements").glob("announcement_update_28171-*.json"))
        self.assertEqual(len(snapshots), 1, "announcement before-state was not backed up")
        snapshot = json.loads(snapshots[0].read_text())
        self.assertEqual(snapshot["message"], "<p>old</p>")
        self.assertEqual(snapshot["messageSha256"], sha_text("<p>old</p>"))
        recorded = result["packet"]["announcementBackups"]["announcement:update:28171"]["snapshots"]
        self.assertEqual(recorded[0]["messageSha256"], sha_text("<p>old</p>"))

    def test_update_with_a_changed_before_state_is_refused(self) -> None:
        self.seed_announcement(message="<p>already changed</p>")
        descriptors = [self.announcement_update_entry()]
        self.activation_for(descriptors)
        run = self.prepare(self.plan(descriptors))
        report = weekly_runner.preflight_run(run, self.client)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertIn("ANNOUNCEMENT_BEFORE_STATE_CHANGED", {item["reason"] for item in report["conflicts"]})
        self.assertEqual(self.writes(), 0)

    def test_schedule_is_applied_to_an_existing_announcement(self) -> None:
        self.seed_announcement()
        future = iso(now() + timedelta(days=2))
        descriptors = [{
            "descriptorId": "announcement:schedule:la",
            "scope": "ANNOUNCEMENT_SCHEDULE",
            "courseId": LA,
            "payloadSha256": sha_payload({"descriptorId": "announcement:schedule:la"}),
            "target": {"announcementId": "4001", "beforeSchedule": None, "scheduleUtc": future},
            "scheduleUtc": future,
        }]
        self.activation_for(descriptors)
        result = self.publish(self.prepare(self.plan(descriptors)))
        self.assertEqual(result["verdict"], "PASS", result["packet"].get("receipts"))
        self.assertTrue(self.state.topics[LA]["4001"]["delayed_post_at"])


class TestWeeklyPlanContract(unittest.TestCase):
    def test_unknown_week_is_refused(self) -> None:
        with self.assertRaises(weekly_runner.weekly_plan.WeekPlanError) as ctx:
            weekly_plan.week_record("Q2W10")
        self.assertEqual(ctx.exception.code, "WEEK_NOT_IN_CANONICAL_CALENDAR")

    def test_cli_status_reports_claim_authority_without_secret_reads(self) -> None:
        self.assertEqual(weekly_runner.main(["--week", "Q2W10", "--status"]), 2)
        self.assertEqual(weekly_runner.main(["--week", WEEK, "--status"]), 0)

    def test_skeleton_contains_no_invented_content(self) -> None:
        plan = weekly_plan.skeleton(WEEK)
        self.assertEqual(plan["descriptors"], [])
        self.assertEqual(plan["assets"], [])
        self.assertEqual(plan["status"], "DRAFT")
        self.assertEqual(plan["canonicalSlug"], SLUG)


def main() -> int:
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
