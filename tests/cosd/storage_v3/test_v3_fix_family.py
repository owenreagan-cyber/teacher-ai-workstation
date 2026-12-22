"""Audit S2-2: model families are canonical ASCII ids, in the repository and in the database."""
from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v3_integrity import IntegrityBase

TS = "2026-01-02T03:04:05.000+00:00"

# every one of these is refused at agent creation and by the database
BAD_EVERYWHERE = (
    "GPT\u20114",  # non-breaking hyphen
    "gpt\u200b",  # zero-width space
    "gp\u200dt",  # zero-width joiner
    "\ufeffgpt",  # byte order mark
    "gpt 4",
    "gpt  4",
    "gpt\t4",
    "\u00c4",
    "\u00e4",
    "a/b",
    "",
    "   ",
    "f" * 65,
    None,
)
# the repository normalizes these; the database refuses them as given
NORMALIZED = (("\uff47\uff50\uff54", "gpt"), ("  GPT-4\t", "gpt-4"), ("Claude", "claude"), ("\u3000gpt\u3000", "gpt"))


class ModelFamilyTests(IntegrityBase):
    def create(self, slug: str, family, role: str = "implementer"):
        return self.agents.create_agent(
            slug=slug, display_name=slug, role=role, provider="p", model="m", model_family=family
        )

    def raw_agent(self, slug: str, family) -> None:
        self.raw(
            """INSERT INTO agents(agent_id, slug, display_name, role, provider, model, model_family,
                   created_at, updated_at) VALUES (?, ?, 'n', 'reviewer', 'p', 'm', ?, ?, ?)""",
            (slug, slug, family, TS, TS),
        )

    def test_the_repository_refuses_what_it_cannot_normalize(self):
        for i, family in enumerate(BAD_EVERYWHERE):
            with self.subTest(family=repr(family)):
                self.refused(self.create(f"bad-{i}", family), "invalid_field")
        self.assertEqual(self.count("agents"), 0)

    def test_the_repository_stores_the_normalized_form(self):
        for i, (given, stored) in enumerate(NORMALIZED):
            with self.subTest(family=repr(given)):
                self.assertEqual(self.ok(self.create(f"n-{i}", given))["agent"]["model_family"], stored)

    def test_the_database_refuses_unnormalized_families(self):
        bad = BAD_EVERYWHERE + tuple(given for given, _ in NORMALIZED) + ("gpt\x00x", b"gpt")
        for i, family in enumerate(bad):
            with self.subTest(family=repr(family)):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.raw_agent(f"raw-{i}", family)
        self.assertEqual(self.count("agents"), 0)
        self.raw_agent("good", "gpt-4.1_x")
        self.assertDbRefuses("UPDATE agents SET model_family = 'GPT' WHERE agent_id = 'good'")

    def test_fullwidth_reviewer_is_the_same_family(self):
        mid = self.make_mission()["mission_id"]
        impl = self.make_agent("impl", family="gpt")
        task = self.make_task(mid, agent_id=impl)
        rev = self.make_agent("rev", role="reviewer", family="\uff47\uff50\uff54")
        self.refused(self.reviews.create_review(mid, task, rev), "reviewer_same_model_family")


class RawReviewTriggerTests(IntegrityBase):
    def setUp(self):
        super().setUp()
        self.mid = self.make_mission()["mission_id"]
        self.other = self.make_mission(title="other")["mission_id"]
        impl = self.make_agent("impl", family="fam-a")
        self.task = self.make_task(self.mid, agent_id=impl)
        self.same = self.make_agent("same", role="reviewer", family="FAM-A")
        self.rev = self.make_agent("rev", role="reviewer", family="fam-b")

    def raw_review(self, mission_id: str, reviewer: str) -> None:
        self.raw(
            """INSERT INTO reviews(review_id, mission_id, subject_task_id, reviewer_agent_id, state, summary,
                   created_at, updated_at) VALUES ('r1', ?, ?, ?, 'PENDING', '', ?, ?)""",
            (mission_id, self.task, reviewer, TS, TS),
        )

    def test_raw_review_from_the_same_family_is_refused(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError, "model family"):
            self.raw_review(self.mid, self.same)

    def test_raw_review_filed_under_another_mission_is_refused(self):
        with self.assertRaisesRegex(sqlite3.IntegrityError, "mission of its subject task"):
            self.raw_review(self.other, self.rev)
        self.assertEqual(self.count("reviews"), 0)
        self.raw_review(self.mid, self.rev)
        self.assertEqual(self.count("reviews"), 1)


if __name__ == "__main__":
    unittest.main()
