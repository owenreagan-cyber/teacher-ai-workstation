"""P1-S2 schema v3: integrity (required tests 6-10).

Raw SQL is used on purpose: the triggers, CHECKs and foreign keys must hold even for a writer that
bypasses the repositories.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import V3Test, canonical

from cosd.storage import TaskDatabase
from cosd.tasks import MAX_JSON_BYTES, TaskError

T0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")


class Clock:
    def __init__(self, now: datetime = T0):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


class IntegrityBase(V3Test):
    def raw(self, sql: str, params: tuple = ()) -> None:
        with self.db.transaction() as conn:
            conn.execute(sql, params)

    def assertDbRefuses(self, sql: str, params: tuple = (), *, msg: str | None = None):
        with self.assertRaises(sqlite3.IntegrityError) as cm:
            self.raw(sql, params)
        if msg:
            self.assertIn(msg, str(cm.exception))

    def make_packet(self, repo=None, clock: Clock | None = None, **kw) -> dict:
        repo = repo or self.approvals(clock)
        now = clock.now if clock else datetime.now(timezone.utc)
        args = dict(
            kind="write_action",
            subject_type="action",
            subject_id="canvas-page-1",
            created_by="owen",
            expires_at=iso(now + timedelta(minutes=30)),
            scope={"target": "page"},
            permissions=["canvas.write"],
            target_before_state=[{"id": "page-1", "hash": "abc"}],
        )
        args.update(kw)
        return self.ok(repo.create_packet(**args))["approval"]

    def approve(self, repo, approval_id: str) -> None:
        self.ok(repo.record_event(approval_id, "submitted", actor="cos", actor_kind="system"))
        self.ok(repo.record_event(approval_id, "approved", actor="owen", actor_kind="local_owner"))


class ImmutabilityTests(IntegrityBase):
    """6. Sealed packets and the event tables cannot be changed or removed."""

    def setUp(self):
        super().setUp()
        self.mission = self.make_mission()
        self.task_id = self.make_task(self.mission["mission_id"])
        self.packet = self.make_packet(mission_id=self.mission["mission_id"], task_id=self.task_id)

    def packet_row(self):
        return tuple(self.db.query_one("SELECT * FROM approval_packets WHERE approval_id = ?", (self.packet["approval_id"],)))

    def test_update_of_any_packet_column_is_refused(self):
        before = self.packet_row()
        # every column of the table, primary key included: a new column is covered the day it is added
        columns = [r["name"] for r in self.db.query_all("PRAGMA table_info(approval_packets)")]
        self.assertGreaterEqual(len(columns), 15, columns)
        for column in columns:
            with self.subTest(column=column):
                self.assertDbRefuses(
                    f"UPDATE approval_packets SET {column} = CAST(COALESCE({column}, '') AS TEXT) || 'x' WHERE approval_id = ?",  # test: names from PRAGMA
                    (self.packet["approval_id"],),
                    msg="immutable",
                )
        self.assertEqual(self.packet_row(), before)

    def test_delete_of_a_packet_is_refused(self):
        before = self.packet_row()
        self.assertDbRefuses("DELETE FROM approval_packets WHERE approval_id = ?", (self.packet["approval_id"],), msg="immutable")
        self.assertDbRefuses("DELETE FROM approval_packets", msg="immutable")
        self.assertEqual(self.packet_row(), before)

    def test_replace_cannot_overwrite_a_packet(self):
        before = self.packet_row()
        self.assertDbRefuses(
            """INSERT OR REPLACE INTO approval_packets(approval_id, kind, subject_type, subject_id,
                   packet_json, canonical_hash, nonce, expires_at, created_by, created_at)
               VALUES (?, 'write_action', 'action', 'x', '{}', ?, ?, ?, 'mallory', ?)""",
            (self.packet["approval_id"], "f" * 64, "newnonce", "2999-01-01T00:00:00.000+00:00", "2026-01-01T00:00:00.000+00:00"),
        )
        self.assertEqual(self.packet_row(), before)

    def test_foreign_key_parents_cannot_be_deleted_out_from_under_a_packet(self):
        """No cascade, no SET NULL: removing the mission or the task is refused and the packet stays."""
        before = self.packet_row()
        self.assertDbRefuses("DELETE FROM missions WHERE mission_id = ?", (self.mission["mission_id"],))
        self.assertDbRefuses("DELETE FROM tasks WHERE id = ?", (self.task_id,))
        self.assertDbRefuses("UPDATE approval_packets SET mission_id = NULL WHERE approval_id = ?", (self.packet["approval_id"],))
        self.assertEqual(self.packet_row(), before)
        self.assertEqual(self.packet_row()[4:6], (self.mission["mission_id"], self.task_id))

    def test_cascade_path_into_packets_is_blocked_by_the_trigger_itself(self):
        """Even if a parent delete were allowed, the packet's own DELETE trigger would stop the cascade."""
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("PRAGMA foreign_keys = ON")
        for name in ("trg_approval_packets_no_delete",):
            sql = self.db.query_one("SELECT sql FROM sqlite_master WHERE name = ?", (name,))["sql"]
            conn.execute("CREATE TABLE parents(id TEXT PRIMARY KEY)")
            conn.execute(
                "CREATE TABLE approval_packets(approval_id TEXT PRIMARY KEY, "
                "mission_id TEXT REFERENCES parents(id) ON DELETE CASCADE)"
            )
            conn.execute(sql)
        conn.execute("INSERT INTO parents VALUES ('m')")
        conn.execute("INSERT INTO approval_packets VALUES ('a', 'm')")
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM parents WHERE id = 'm'")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM approval_packets").fetchone()[0], 1)

    def test_event_and_evidence_tables_reject_update_and_delete(self):
        repo = self.approvals()
        self.ok(repo.record_event(self.packet["approval_id"], "submitted", actor="cos", actor_kind="system"))
        self.ok(self.missions.record_evidence(self.task_id, "report", summary="s", payload={"a": 1}))
        self.registry.cancel_task(self.task_id)  # writes a task_events row
        cases = {
            "mission_events": "event_type = 'x'",
            "approval_events": "actor = 'x'",
            "task_events": "event_type = 'x'",
            "task_evidence": "summary = 'x'",
        }
        for table, assignment in cases.items():
            with self.subTest(table=table):
                self.assertGreater(self.count(table), 0)
                self.assertDbRefuses(f"UPDATE {table} SET {assignment}")  # test: fixed names
                self.assertDbRefuses(f"DELETE FROM {table}")
                self.assertDbRefuses(f"DELETE FROM {table} WHERE 1 = 1")

    def test_events_cannot_be_overwritten_by_replace(self):
        self.advance(self.mission["mission_id"], "PLANNED")
        row = self.db.query_one("SELECT * FROM mission_events ORDER BY id LIMIT 1")
        before = tuple(row)
        self.assertDbRefuses(
            """INSERT OR REPLACE INTO mission_events(id, mission_id, event_type, actor, details_json, created_at)
               VALUES (?, ?, 'forged', 'mallory', '{}', '2026-01-01T00:00:00.000+00:00')""",
            (row["id"], self.mission["mission_id"]),
        )
        self.assertEqual(tuple(self.db.query_one("SELECT * FROM mission_events WHERE id = ?", (row["id"],))), before)

    def test_approval_consumptions_are_insert_only(self):
        repo = self.approvals()
        self.approve(repo, self.packet["approval_id"])
        self.ok(repo.consume(self.packet["approval_id"], consumer_type="action", consumer_id="a1", consumed_by="exec"))
        self.assertDbRefuses("UPDATE approval_consumptions SET consumer_id = 'z'")
        self.assertDbRefuses("DELETE FROM approval_consumptions")
        self.assertDbRefuses(
            """INSERT OR REPLACE INTO approval_consumptions(approval_id, consumer_type, consumer_id, consumed_by, consumed_at)
               VALUES (?, 'action', 'a2', 'mallory', ?)""",
            (self.packet["approval_id"], iso(datetime.now(timezone.utc))),
        )
        self.assertEqual(self.count("approval_consumptions"), 1)

    def test_missions_reviews_and_findings_are_never_deleted(self):
        impl = self.make_agent("impl", role="implementer", family="fam-a")
        rev = self.make_agent("rev", role="reviewer", family="fam-b")
        tid = self.make_task(self.mission["mission_id"], agent_id=impl)
        review = self.ok(self.reviews.create_review(self.mission["mission_id"], tid, rev))["review"]
        finding = self.ok(self.reviews.add_finding(review["review_id"], "major", "t"))["finding"]
        self.assertDbRefuses("DELETE FROM missions")
        self.assertDbRefuses("DELETE FROM reviews")
        self.assertDbRefuses("DELETE FROM review_findings")
        self.assertDbRefuses(
            "UPDATE review_findings SET severity = 'info' WHERE finding_id = ?", (finding["finding_id"],)
        )
        self.assertDbRefuses("UPDATE reviews SET mission_id = ? WHERE review_id = ?", (self.make_mission()["mission_id"], review["review_id"]))
        self.assertEqual(self.count("missions"), 2)

    def test_repositories_expose_no_delete(self):
        from cosd.agents import AgentRepository
        from cosd.approvals_storage import ApprovalRepository
        from cosd.dependencies import DependencyRepository
        from cosd.missions import MissionRepository
        from cosd.projects import ProjectRepository
        from cosd.reviews import ReviewRepository

        for cls in (ProjectRepository, AgentRepository, MissionRepository, DependencyRepository, ApprovalRepository, ReviewRepository):
            public = [n for n in dir(cls) if not n.startswith("_")]
            self.assertEqual([n for n in public if "delete" in n.lower() or "remove" in n.lower() or "purge" in n.lower()], [], cls.__name__)


class ApprovalConsumptionTests(IntegrityBase):
    """7. Single use, under contention, and never after expiry, revocation or rejection."""

    def test_status_is_derived_from_the_latest_event(self):
        repo = self.approvals()
        packet = self.make_packet(repo)
        aid = packet["approval_id"]
        statuses = [self.ok(repo.get_approval(aid))["approval"]["status"]]
        for event, kind in (("submitted", "system"), ("approved", "local_owner")):
            self.ok(repo.record_event(aid, event, actor="a", actor_kind=kind))
            statuses.append(self.ok(repo.get_approval(aid))["approval"]["status"])
        self.assertEqual(statuses, ["PENDING", "SUBMITTED", "APPROVED"])
        view = self.db.query_one("SELECT status FROM approval_status WHERE approval_id = ?", (aid,))
        self.assertEqual(view["status"], "APPROVED")
        cols = [r["name"] for r in self.db.query_all("PRAGMA table_info(approval_packets)")]
        self.assertNotIn("status", cols, "status is a view over events, never a mutable column")

    def test_consumption_denied_events_do_not_change_status(self):
        repo = self.approvals()
        aid = self.make_packet(repo)["approval_id"]
        self.approve(repo, aid)
        self.refused(repo.consume(aid, consumer_type="action", consumer_id="x", consumed_by="e", expected_hash="0" * 64))
        self.assertEqual(self.ok(repo.get_approval(aid))["approval"]["status"], "APPROVED")
        self.ok(repo.consume(aid, consumer_type="action", consumer_id="x", consumed_by="e"))

    def test_50_threads_consume_one_approval_exactly_one_wins(self):
        repo = self.approvals()
        aid = self.make_packet(repo)["approval_id"]
        self.approve(repo, aid)
        results: list[dict] = []
        errors: list[BaseException] = []
        barrier = threading.Barrier(50)
        dbs: list[TaskDatabase] = []

        def worker(i: int):
            try:
                db = TaskDatabase(self.state)  # its own connection: real cross-connection contention
                dbs.append(db)
                from cosd.approvals_storage import ApprovalRepository

                r = ApprovalRepository(db)
                barrier.wait(timeout=20)
                results.append(r.consume(aid, consumer_type="task_attempt", consumer_id=f"attempt-{i}", consumed_by=f"w{i}"))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        for db in dbs:
            db.close()
        self.assertEqual(errors, [], "nothing raises past the repository boundary")
        self.assertEqual(len(results), 50)
        winners = [r for r in results if r.get("ok")]
        self.assertEqual(len(winners), 1, results)
        losers = [r for r in results if not r.get("ok")]
        self.assertEqual(len(losers), 49)
        for r in losers:
            self.assertEqual(r["status"], "refused", r)
            self.assertEqual(r["error"]["error"], "approval_not_consumable")
        self.assertEqual(self.count("approval_consumptions"), 1)
        row = self.db.query_one("SELECT * FROM approval_consumptions")
        self.assertEqual(row["consumer_id"], winners[0]["consumption"]["consumer_id"])
        events = [r["event_type"] for r in self.db.query_all("SELECT event_type FROM approval_events WHERE approval_id = ? ORDER BY id", (aid,))]
        self.assertEqual(events.count("consumed"), 1)
        self.assertEqual(self.ok(repo.get_approval(aid))["approval"]["status"], "CONSUMED")

    def test_50_threads_on_one_shared_connection(self):
        repo = self.approvals()
        aid = self.make_packet(repo)["approval_id"]
        self.approve(repo, aid)
        results: list[dict] = []
        errors: list[BaseException] = []
        barrier = threading.Barrier(50)

        def worker(i: int):
            try:
                barrier.wait(timeout=20)
                results.append(repo.consume(aid, consumer_type="action", consumer_id=f"c{i}", consumed_by="w"))
            except BaseException as exc:  # noqa: BLE001 - a worker that dies must fail the test
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertFalse(any(t.is_alive() for t in threads), "a worker did not finish")
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 50, "every worker must get an answer")
        self.assertEqual(sum(1 for r in results if r.get("ok")), 1)
        losers = [r for r in results if not r.get("ok")]
        self.assertEqual(len(losers), 49)
        self.assertEqual({r.get("status") for r in losers}, {"refused"}, losers[:2])
        self.assertEqual({r["error"]["error"] for r in losers}, {"approval_not_consumable"}, losers[:2])
        self.assertEqual(self.count("approval_consumptions"), 1)

    def test_unique_approval_id_is_the_database_backstop(self):
        repo = self.approvals()
        aid = self.make_packet(repo)["approval_id"]
        self.approve(repo, aid)
        self.ok(repo.consume(aid, consumer_type="action", consumer_id="a", consumed_by="e"))
        info = self.db.query_all("PRAGMA index_list(approval_consumptions)")
        unique_cols = []
        for idx in info:
            if idx["unique"]:
                unique_cols.append([c["name"] for c in self.db.query_all(f"PRAGMA index_info({idx['name']})")])  # test: name from PRAGMA
        self.assertIn(["approval_id"], unique_cols, "UNIQUE(approval_id): single use, whatever the consumer")
        self.assertDbRefuses(
            """INSERT INTO approval_consumptions(approval_id, consumer_type, consumer_id, consumed_by, consumed_at)
               VALUES (?, 'task_attempt', 'another-consumer', 'e', ?)""",
            (aid, iso(datetime.now(timezone.utc))),
        )

    def test_unapproved_expired_revoked_and_rejected_cannot_be_consumed(self):
        clock = Clock()
        repo = self.approvals(clock)

        def attempt(aid: str, label: str):
            return repo.consume(aid, consumer_type="action", consumer_id=label, consumed_by="e")

        pending = self.make_packet(repo, clock)["approval_id"]
        self.refused(attempt(pending, "pending"), "approval_not_consumable")

        submitted = self.make_packet(repo, clock)["approval_id"]
        self.ok(repo.record_event(submitted, "submitted", actor="cos", actor_kind="system"))
        self.refused(attempt(submitted, "submitted"), "approval_not_consumable")

        rejected = self.make_packet(repo, clock)["approval_id"]
        self.ok(repo.record_event(rejected, "rejected", actor="owen", actor_kind="local_owner"))
        self.refused(attempt(rejected, "rejected"), "approval_not_consumable")

        revoked = self.make_packet(repo, clock)["approval_id"]
        self.approve(repo, revoked)
        self.ok(repo.record_event(revoked, "revoked", actor="owen", actor_kind="local_owner"))
        self.refused(attempt(revoked, "revoked"), "approval_not_consumable")

        expired = self.make_packet(repo, clock, expires_at=iso(clock.now + timedelta(seconds=60)))["approval_id"]
        self.approve(repo, expired)
        clock.advance(seconds=61)
        self.refused(attempt(expired, "expired"), "approval_not_consumable")
        self.assertEqual(self.ok(repo.get_approval(expired))["approval"]["effective_status"], "EXPIRED")

        self.assertEqual(self.count("approval_consumptions"), 0)

    def test_the_database_refuses_consumption_of_unconsumable_approvals_too(self):
        """The same rule as a trigger, for a writer that skips the repository."""
        clock = Clock()
        repo = self.approvals(clock)
        revoked = self.make_packet(repo, clock)["approval_id"]
        self.approve(repo, revoked)
        self.ok(repo.record_event(revoked, "revoked", actor="owen", actor_kind="local_owner"))
        pending = self.make_packet(repo, clock)["approval_id"]
        expiring = self.make_packet(repo, clock, expires_at=iso(clock.now + timedelta(seconds=5)))["approval_id"]
        self.approve(repo, expiring)
        sql = """INSERT INTO approval_consumptions(approval_id, consumer_type, consumer_id, consumed_by, consumed_at)
                 VALUES (?, 'action', 'raw', 'x', ?)"""
        for aid, when in (
            (revoked, iso(clock.now)),
            (pending, iso(clock.now)),
            (expiring, iso(clock.now + timedelta(seconds=10))),
        ):
            self.assertDbRefuses(sql, (aid, when))
        self.assertEqual(self.count("approval_consumptions"), 0)

    def test_event_order_is_enforced(self):
        repo = self.approvals()
        aid = self.make_packet(repo)["approval_id"]
        self.refused(repo.record_event(aid, "created", actor="x", actor_kind="system"), "invalid_approval_transition")
        self.ok(repo.record_event(aid, "rejected", actor="owen", actor_kind="local_owner"))
        for event in ("approved", "submitted", "revoked", "rejected"):
            self.refused(repo.record_event(aid, event, actor="owen", actor_kind="local_owner"), "invalid_approval_transition")
        self.assertDbRefuses(
            """INSERT INTO approval_events(approval_id, event_type, actor, actor_kind, details_json, created_at)
               VALUES (?, 'approved', 'x', 'local_owner', '{}', ?)""",
            (aid, iso(datetime.now(timezone.utc))),
        )

    def test_only_the_owner_or_a_device_can_approve(self):
        repo = self.approvals()
        aid = self.make_packet(repo)["approval_id"]
        self.refused(repo.record_event(aid, "approved", actor="agent-7", actor_kind="system"), "approval_actor_not_allowed")
        self.refused(repo.record_event(aid, "approved", actor="", actor_kind="local_owner"), "approval_actor_not_allowed")
        self.ok(repo.record_event(aid, "approved", actor="owen", actor_kind="local_owner"))

    def test_packet_is_sealed_with_a_canonical_hash_and_a_unique_nonce(self):
        repo = self.approvals()
        a = self.make_packet(repo)
        b = self.make_packet(repo)
        row = self.db.query_one("SELECT * FROM approval_packets WHERE approval_id = ?", (a["approval_id"],))
        self.assertEqual(row["canonical_hash"], hashlib.sha256(row["packet_json"].encode("utf-8")).hexdigest())
        self.assertEqual(row["packet_json"], canonical(json.loads(row["packet_json"])))
        self.assertNotEqual(a["nonce"], b["nonce"])
        self.assertNotEqual(a["canonical_hash"], b["canonical_hash"])
        self.assertEqual(len(a["approval_id"]), 32)

    def test_a_packet_cannot_be_created_already_expired(self):
        clock = Clock()
        repo = self.approvals(clock)
        self.refused(
            repo.create_packet(
                kind="write_action",
                subject_type="action",
                subject_id="s",
                created_by="owen",
                expires_at=iso(clock.now - timedelta(seconds=1)),
            ),
            "invalid_expiry",
        )
        self.assertEqual(self.count("approval_packets"), 0)

    def test_expected_hash_cross_check(self):
        repo = self.approvals()
        packet = self.make_packet(repo)
        self.approve(repo, packet["approval_id"])
        self.refused(
            repo.consume(packet["approval_id"], consumer_type="action", consumer_id="a", consumed_by="e", expected_hash="1" * 64),
            "approval_hash_mismatch",
        )
        self.ok(
            repo.consume(
                packet["approval_id"],
                consumer_type="action",
                consumer_id="a",
                consumed_by="e",
                expected_hash=packet["canonical_hash"],
            )
        )


class ConstraintTests(IntegrityBase):
    """8. Foreign keys, CHECK constraints, task_key uniqueness and the dependency self-edge."""

    def test_foreign_keys(self):
        now = "2026-01-01T00:00:00.000+00:00"
        self.assertDbRefuses(
            """INSERT INTO missions(mission_id, title, objective, owner, state, content_fingerprint, project_id,
                   created_at, updated_at) VALUES ('m1', 't', 'o', 'owen', 'DRAFT', 'fp', 'no-such-project', ?, ?)""",
            (now, now),
        )
        self.assertDbRefuses(
            """INSERT INTO tasks(id, kind, title, state, payload_json, created_at, updated_at, schema_version,
                   content_fingerprint, mission_id) VALUES ('t1', 'k', 't', 'QUEUED', '{}', ?, ?, 3, 'fp', 'no-such-mission')""",
            (now, now),
        )
        self.assertDbRefuses(
            """INSERT INTO tasks(id, kind, title, state, payload_json, created_at, updated_at, schema_version,
                   content_fingerprint, agent_id) VALUES ('t2', 'k', 't', 'QUEUED', '{}', ?, ?, 3, 'fp', 'no-such-agent')""",
            (now, now),
        )
        self.assertDbRefuses(
            """INSERT INTO task_evidence(evidence_id, task_id, kind, created_at) VALUES ('e1', 'no-task', 'k', ?)""",
            (now,),
        )

    def test_referenced_parents_cannot_be_deleted(self):
        project = self.ok(self.projects.create_project("p"))["project"]
        agent = self.make_agent("a1")
        mission = self.make_mission(project_id=project["project_id"])
        self.make_task(mission["mission_id"], agent_id=agent)
        self.assertDbRefuses("DELETE FROM projects WHERE project_id = ?", (project["project_id"],))
        self.assertDbRefuses("DELETE FROM agents WHERE agent_id = ?", (agent,))

    def test_check_constraints(self):
        now = "2026-01-01T00:00:00.000+00:00"
        base = "INSERT INTO agents(agent_id, slug, display_name, role, provider, model, model_family, {col}, created_at, updated_at) VALUES (?, ?, 'n', {role}, 'p', 'm', 'f', {val}, ?, ?)"
        self.assertDbRefuses(base.format(col="max_concurrency", role="'general'", val="0"), ("a1", "s1", now, now))
        self.assertDbRefuses(base.format(col="max_concurrency", role="'general'", val="17"), ("a2", "s2", now, now))
        self.assertDbRefuses(base.format(col="max_concurrency", role="'wizard'", val="1"), ("a3", "s3", now, now))
        self.assertDbRefuses(base.format(col="status", role="'general'", val="'zombie'"), ("a4", "s4", now, now))
        self.assertDbRefuses(base.format(col="capabilities_json", role="'general'", val="'not json'"), ("a5", "s5", now, now))
        self.assertDbRefuses(
            """INSERT INTO missions(mission_id, title, objective, owner, state, content_fingerprint, created_at, updated_at)
               VALUES ('m', 't', 'o', 'owen', 'PAUSED', 'fp', ?, ?)""",
            (now, now),
        )
        self.assertDbRefuses(
            """INSERT INTO missions(mission_id, title, objective, owner, state, content_fingerprint, created_at, updated_at)
               VALUES ('m', '', 'o', 'owen', 'DRAFT', 'fp', ?, ?)""",
            (now, now),
        )
        self.assertDbRefuses(
            """INSERT INTO missions(mission_id, title, objective, owner, state, content_fingerprint, data_class, created_at, updated_at)
               VALUES ('m', 't', 'o', 'owen', 'DRAFT', 'fp', 'secret', ?, ?)""",
            (now, now),
        )
        self.assertDbRefuses(
            """INSERT INTO tasks(id, kind, title, state, payload_json, created_at, updated_at, schema_version,
                   content_fingerprint, role) VALUES ('t', 'k', 't', 'QUEUED', '{}', ?, ?, 3, 'fp', 'overlord')""",
            (now, now),
        )

    def test_agent_slug_is_unique(self):
        self.make_agent("same")
        res = self.agents.create_agent(
            slug="same", display_name="x", role="general", provider="p", model="m", model_family="f"
        )
        self.refused(res, "agent_slug_taken")

    def test_task_key_unique_within_a_mission_only(self):
        m1 = self.make_mission()["mission_id"]
        m2 = self.make_mission()["mission_id"]
        self.make_task(m1, task_key="implement")
        with self.assertRaises(TaskError) as cm:
            self.make_task(m1, task_key="implement")
        self.assertEqual((cm.exception.kind, cm.exception.http_status), ("conflict", 409))
        self.make_task(m2, task_key="implement")  # another mission: fine
        self.make_task(m1, task_key="review")
        self.make_task(m1)  # no key: any number
        self.make_task(m1)
        self.make_task(None, kind="legacy")
        self.make_task(None, kind="legacy")
        index = self.db.query_one("SELECT sql FROM sqlite_master WHERE name = 'idx_tasks_mission_key'")["sql"]
        self.assertIn("UNIQUE", index.upper())
        self.assertIn("WHERE", index.upper())

    def test_task_key_requires_a_mission(self):
        with self.assertRaises(TaskError) as cm:
            self.make_task(None, task_key="orphan")
        self.assertEqual(cm.exception.kind, "usage")

    def test_unknown_mission_agent_or_parent_is_refused_cleanly(self):
        before = self.count("tasks")
        for kw in ({"mission_id": "f" * 32}, {"agent_id": "f" * 32}, {"parent_task_id": "f" * 32}):
            with self.assertRaises(TaskError) as cm:
                self.registry.create_task(kind="noop", title="t", **kw)
            self.assertEqual(cm.exception.kind, "usage", kw)
        self.assertEqual(self.count("tasks"), before)

    def test_terminal_mission_takes_no_new_tasks(self):
        m = self.make_mission()["mission_id"]
        self.advance(m, "CANCELLED")
        with self.assertRaises(TaskError) as cm:
            self.make_task(m)
        self.assertEqual(cm.exception.kind, "conflict")

    def test_dependency_self_edge_is_refused_by_repository_and_database(self):
        m = self.make_mission()["mission_id"]
        t = self.make_task(m)
        self.refused(self.dependencies.add_dependency(t, t), "self_dependency")
        self.assertDbRefuses(
            "INSERT INTO task_dependencies(task_id, depends_on_task_id, created_at) VALUES (?, ?, ?)",
            (t, t, "2026-01-01T00:00:00.000+00:00"),
        )

    def test_mission_binding_and_contract_cannot_be_rewritten(self):
        m1 = self.make_mission()["mission_id"]
        m2 = self.make_mission()["mission_id"]
        agent = self.make_agent("binder", role="implementer", family="family-a")
        other_agent = self.make_agent("binder2", role="implementer", family="family-b")
        parent = self.make_task(m1, task_key="p")
        t = self.make_task(m1, task_key="k", contract={"required": True}, agent_id=agent, role="implementer",
                           parent_task_id=parent)
        for sql, value in (
            ("UPDATE tasks SET mission_id = ? WHERE id = ?", m2),
            ("UPDATE tasks SET mission_id = NULL WHERE id = ? AND ? IS NOT NULL", None),
            ("UPDATE tasks SET task_key = ? WHERE id = ?", "other"),
            ("UPDATE tasks SET task_key = NULL WHERE id = ? AND ? IS NOT NULL", None),
            ("UPDATE tasks SET agent_id = ? WHERE id = ?", other_agent),
            ("UPDATE tasks SET agent_id = NULL WHERE id = ? AND ? IS NOT NULL", None),
            ("UPDATE tasks SET role = ? WHERE id = ?", "reviewer"),
            ("UPDATE tasks SET role = NULL WHERE id = ? AND ? IS NOT NULL", None),
            ("UPDATE tasks SET parent_task_id = ? WHERE id = ?", self.make_task(m1, task_key="q")),
            ("UPDATE tasks SET parent_task_id = NULL WHERE id = ? AND ? IS NOT NULL", None),
            ("UPDATE tasks SET contract_json = ? WHERE id = ?", '{"required":false}'),
            ("UPDATE tasks SET contract_hash = ? WHERE id = ?", "0" * 64),
        ):
            with self.subTest(sql=sql):
                if value is None:  # the "SET col = NULL" cases: bind only the task id (and a dummy for the guard)
                    self.assertDbRefuses(sql, (t, t), msg="immutable")
                else:
                    self.assertDbRefuses(sql, (value, t), msg="immutable")
        legacy = self.make_task(None)
        self.assertDbRefuses("UPDATE tasks SET mission_id = ? WHERE id = ?", (m1, legacy))

    def test_legacy_state_updates_still_work_on_mission_tasks(self):
        t = self.make_task(self.make_mission()["mission_id"])
        self.finish_task(t)
        self.assertEqual(self.registry.get_task(t)["state"], "COMPLETED")


class DependencyGraphTests(IntegrityBase):
    """9. Cycles, the 500-task bound and cross-mission edges."""

    def setUp(self):
        super().setUp()
        self.mid = self.make_mission()["mission_id"]
        self.a, self.b, self.c = (self.make_task(self.mid, task_key=k) for k in "abc")

    def test_a_chain_is_accepted_and_listed(self):
        self.ok(self.dependencies.add_dependency(self.a, self.b))
        self.ok(self.dependencies.add_dependency(self.b, self.c))
        deps = self.ok(self.dependencies.list_dependencies(self.a))["dependencies"]
        self.assertEqual([d["depends_on_task_id"] for d in deps], [self.b])
        self.assertEqual(deps[0]["dependency_kind"], "finish_to_start")

    def test_three_task_cycle_is_rejected(self):
        self.ok(self.dependencies.add_dependency(self.a, self.b))
        self.ok(self.dependencies.add_dependency(self.b, self.c))
        self.refused(self.dependencies.add_dependency(self.c, self.a), "dependency_cycle")
        self.assertEqual(self.count("task_dependencies"), 2)

    def test_two_task_cycle_and_longer_cycle(self):
        self.ok(self.dependencies.add_dependency(self.a, self.b))
        self.refused(self.dependencies.add_dependency(self.b, self.a), "dependency_cycle")
        tasks = [self.make_task(self.mid) for _ in range(6)]
        for x, y in zip(tasks, tasks[1:]):
            self.ok(self.dependencies.add_dependency(x, y))
        self.refused(self.dependencies.add_dependency(tasks[-1], tasks[0]), "dependency_cycle")

    def test_the_database_closes_the_cycle_door_too(self):
        self.ok(self.dependencies.add_dependency(self.a, self.b))
        self.ok(self.dependencies.add_dependency(self.b, self.c))
        self.assertDbRefuses(
            "INSERT INTO task_dependencies(task_id, depends_on_task_id, created_at) VALUES (?, ?, ?)",
            (self.c, self.a, "2026-01-01T00:00:00.000+00:00"),
        )

    def test_duplicate_edge_is_refused(self):
        self.ok(self.dependencies.add_dependency(self.a, self.b))
        self.refused(self.dependencies.add_dependency(self.a, self.b), "dependency_exists")

    def test_cross_mission_edge_is_rejected(self):
        other = self.make_mission()["mission_id"]
        x = self.make_task(other)
        self.refused(self.dependencies.add_dependency(self.a, x), "cross_mission_dependency")
        legacy = self.make_task(None)
        self.refused(self.dependencies.add_dependency(self.a, legacy), "cross_mission_dependency")
        self.refused(self.dependencies.add_dependency(legacy, self.a), "cross_mission_dependency")
        self.assertDbRefuses(
            "INSERT INTO task_dependencies(task_id, depends_on_task_id, created_at) VALUES (?, ?, ?)",
            (self.a, x, "2026-01-01T00:00:00.000+00:00"),
        )
        self.assertEqual(self.count("task_dependencies"), 0)

    def test_unknown_task_and_bad_kind(self):
        self.refused(self.dependencies.add_dependency(self.a, "f" * 32), "task_not_found")
        self.refused(self.dependencies.add_dependency(self.a, self.b, kind="whenever"), "invalid_dependency_kind")

    def test_the_500_task_bound_is_enforced(self):
        full = self.make_mission()["mission_id"]
        for _ in range(500):
            self.make_task(full)
        self.assertEqual(self.db.query_one("SELECT COUNT(*) AS c FROM tasks WHERE mission_id = ?", (full,))["c"], 500)
        with self.assertRaises(TaskError) as cm:
            self.make_task(full)
        self.assertEqual(cm.exception.kind, "conflict")
        self.assertIn("500", str(cm.exception))
        self.assertDbRefuses(
            """INSERT INTO tasks(id, kind, title, state, payload_json, created_at, updated_at, schema_version,
                   content_fingerprint, mission_id) VALUES ('x501', 'k', 't', 'QUEUED', '{}', ?, ?, 3, 'fp', ?)""",
            ("2026-01-01T00:00:00.000+00:00", "2026-01-01T00:00:00.000+00:00", full),
        )
        self.assertEqual(self.db.query_one("SELECT COUNT(*) AS c FROM tasks WHERE mission_id = ?", (full,))["c"], 500)
        # a full mission still takes dependencies among its 500 tasks, and the legacy path has no bound
        ids = [r["id"] for r in self.db.query_all("SELECT id FROM tasks WHERE mission_id = ? LIMIT 2", (full,))]
        self.ok(self.dependencies.add_dependency(ids[0], ids[1]))
        for _ in range(3):
            self.make_task(None)


class JsonTests(IntegrityBase):
    """10. Bounded, canonicalized, and hashed from the canonical form."""

    def over(self) -> dict:
        return {"blob": "x" * (MAX_JSON_BYTES + 10)}

    def test_oversized_json_is_refused_everywhere_and_nothing_is_written(self):
        mission = self.make_mission()
        mid = mission["mission_id"]
        task = self.make_task(mid)
        packet = self.make_packet()
        impl = self.make_agent("impl", family="fam-a")
        rev = self.make_agent("rev", role="reviewer", family="fam-b")
        tid = self.make_task(mid, agent_id=impl)
        review = self.ok(self.reviews.create_review(mid, tid, rev))["review"]
        tables = ("projects", "agents", "missions", "approval_packets", "task_evidence", "review_findings", "tasks", "mission_events", "approval_events")
        before = {t: self.count(t) for t in tables}
        big = self.over()
        refusals = [
            self.projects.create_project("p", metadata=big),
            self.agents.create_agent(slug="big", display_name="b", role="general", provider="p", model="m", model_family="f", metadata=big),
            self.agents.create_agent(slug="big2", display_name="b", role="general", provider="p", model="m", model_family="f", capabilities=["x" * (MAX_JSON_BYTES + 1)]),
            self.missions.create_mission(title="t", objective="o", owner="o", scope=big),
            self.missions.create_mission(title="t", objective="o", owner="o", authority=big),
            self.missions.create_mission(title="t", objective="o", owner="o", completion_criteria={"all_required_tasks_completed": True, "pad": big}),
            self.missions.record_evidence(task, "report", payload=big),
            self.approvals().create_packet(kind="write_action", subject_type="action", subject_id="s", created_by="o", expires_at=iso(datetime.now(timezone.utc) + timedelta(hours=1)), scope=big),
            self.approvals().record_event(packet["approval_id"], "submitted", actor="cos", actor_kind="system", details=big),
            self.reviews.add_finding(review["review_id"], "major", "t", evidence=[big]),
        ]
        for result in refusals:
            self.refused(result)
            self.assertIn(result["error"]["error"], ("json_too_large", "unknown_completion_predicate"))
        self.assertEqual({t: self.count(t) for t in tables}, before)
        with self.assertRaises(TaskError) as cm:
            self.registry.create_task(kind="noop", title="t", contract=big)
        self.assertEqual(cm.exception.http_status, 413)

    def test_json_exactly_at_the_limit_is_accepted(self):
        pad = MAX_JSON_BYTES - len(canonical({"p": ""}))
        res = self.projects.create_project("p", metadata={"p": "x" * pad})
        self.ok(res)
        self.refused(self.projects.create_project("p2", metadata={"p": "x" * (pad + 1)}), "json_too_large")

    def test_size_is_measured_in_utf8_bytes(self):
        text = "é" * (MAX_JSON_BYTES // 2)  # 2 bytes each: fits in characters, not in bytes once wrapped
        self.refused(self.projects.create_project("p", metadata={"p": text}), "json_too_large")

    def test_non_canonical_input_is_normalized(self):
        scope = {"b": 1, "a": [2, {"z": 1, "y": "é"}], "n": None}
        mission = self.make_mission(scope=scope)
        row = self.db.query_one("SELECT scope_json FROM missions WHERE mission_id = ?", (mission["mission_id"],))
        self.assertEqual(row["scope_json"], '{"a":[2,{"y":"é","z":1}],"b":1,"n":null}')
        self.assertEqual(mission["scope"], scope)

    def test_non_json_values_are_refused(self):
        for bad in ({"a": float("nan")}, {"a": float("inf")}, {"a": {1, 2}}, {1: "non-str key", "a": 1}, {"a": b"bytes"}, {"a": object()}):
            with self.subTest(bad=repr(bad)):
                self.refused(self.projects.create_project("p", metadata=bad), "invalid_json")
        self.refused(self.projects.create_project("p", metadata=["not", "an", "object"]), "invalid_json")
        deep: object = {}
        for _ in range(5000):
            deep = {"d": deep}
        self.refused(self.projects.create_project("p", metadata=deep), "invalid_json")
        self.assertEqual(self.count("projects"), 0)

    def test_identical_content_gives_identical_hash(self):
        m = self.make_mission()["mission_id"]
        c1 = {"required": True, "steps": ["a", "b"], "limits": {"max": 3, "min": 1}}
        c2 = {"limits": {"min": 1, "max": 3}, "steps": ["a", "b"], "required": True}
        t1 = self.make_task(m, contract=c1)
        t2 = self.make_task(m, contract=c2)
        t3 = self.make_task(m, contract={**c1, "required": False})
        rows = {tid: self.db.query_one("SELECT contract_json, contract_hash FROM tasks WHERE id = ?", (tid,)) for tid in (t1, t2, t3)}
        self.assertEqual(rows[t1]["contract_json"], rows[t2]["contract_json"])
        self.assertEqual(rows[t1]["contract_hash"], rows[t2]["contract_hash"])
        self.assertNotEqual(rows[t1]["contract_hash"], rows[t3]["contract_hash"])
        self.assertEqual(rows[t1]["contract_hash"], hashlib.sha256(canonical(c1).encode("utf-8")).hexdigest())

    def test_content_fingerprints_of_missions_are_order_independent(self):
        a = self.make_mission(scope={"x": 1, "y": 2}, title="same")
        b = self.make_mission(scope={"y": 2, "x": 1}, title="same")
        c = self.make_mission(scope={"y": 2, "x": 3}, title="same")
        self.assertEqual(a["content_fingerprint"], b["content_fingerprint"])
        self.assertNotEqual(a["content_fingerprint"], c["content_fingerprint"])

    def test_a_task_without_a_contract_has_no_hash(self):
        t = self.make_task(self.make_mission()["mission_id"])
        row = self.db.query_one("SELECT contract_json, contract_hash FROM tasks WHERE id = ?", (t,))
        self.assertEqual((row["contract_json"], row["contract_hash"]), ("{}", None))

    def test_the_database_also_checks_json_validity_and_size(self):
        now = "2026-01-01T00:00:00.000+00:00"
        self.assertDbRefuses(
            "INSERT INTO projects(project_id, name, metadata_json, created_at, updated_at) VALUES ('p', 'n', 'not json', ?, ?)",
            (now, now),
        )
        self.assertDbRefuses(
            "INSERT INTO projects(project_id, name, metadata_json, created_at, updated_at) VALUES ('p', 'n', ?, ?, ?)",
            (json.dumps({"x": "y" * (MAX_JSON_BYTES + 1)}), now, now),
        )


PROTECTED_HISTORY = (
    "mission_events",
    "task_events",
    "approval_packets",
    "approval_events",
    "task_evidence",
    "reviews",
    "review_findings",
)


class TriggersStandAloneTests(IntegrityBase):
    """The triggers hold without help from foreign keys.

    A writer that skips the repositories can also switch foreign keys off, which removes the RESTRICT
    that would otherwise block most of these writes. Here only the trigger can refuse them.
    """

    def setUp(self):
        super().setUp()
        self.mid = self.make_mission()["mission_id"]
        impl = self.make_agent("impl", role="implementer", family="fam-a")
        rev = self.make_agent("rev", role="reviewer", family="fam-b")
        self.tid = self.make_task(self.mid, agent_id=impl)
        self.ok(self.missions.record_evidence(self.tid, "report", summary="s"))
        review = self.ok(self.reviews.create_review(self.mid, self.tid, rev))["review"]
        self.ok(self.reviews.add_finding(review["review_id"], "major", "t"))
        packet = self.make_packet()
        # a denied attempt leaves a 'consumption_denied' event, the one event type the order trigger skips
        self.refused(
            self.approvals().consume(packet["approval_id"], consumer_type="action", consumer_id="c", consumed_by="e"),
            "approval_not_consumable",
        )
        self.conn = sqlite3.connect(str(self.db.path), isolation_level=None)
        self.addCleanup(self.conn.close)
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.assertEqual(self.conn.execute("PRAGMA foreign_keys").fetchone()[0], 0)

    def counts(self, tables) -> dict:
        return {t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}  # test: fixed names

    def test_history_cannot_be_deleted_with_foreign_keys_off(self):
        tables = PROTECTED_HISTORY + ("missions",)
        before = self.counts(tables)
        for table in tables:
            with self.subTest(table=table):
                self.assertGreater(before[table], 0)
                with self.assertRaises(sqlite3.IntegrityError):
                    self.conn.execute(f"DELETE FROM {table}")  # test: fixed names
        self.assertEqual(self.counts(tables), before)

    def test_history_cannot_be_replaced_with_foreign_keys_off(self):
        """INSERT OR REPLACE deletes the old row without firing DELETE triggers."""
        before = self.counts(PROTECTED_HISTORY)
        # approval_events: aim at the 'consumption_denied' row, which the event-order trigger does not
        # cover, so only trg_approval_events_no_replace can refuse it
        only = {"approval_events": "WHERE event_type = 'consumption_denied'"}
        for table in PROTECTED_HISTORY:
            with self.subTest(table=table):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.conn.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM {table} {only.get(table, '')}")  # test: fixed
        self.assertEqual(self.counts(PROTECTED_HISTORY), before)


class WriteLockFirstTests(IntegrityBase):
    """Every read-then-write repository step takes SQLite's write lock before it reads."""

    def first_statement(self, call) -> str:
        statements: list[str] = []
        self.db._conn.set_trace_callback(statements.append)
        try:
            self.assertTrue(call()["ok"])
        finally:
            self.db._conn.set_trace_callback(None)
        return statements[0].strip().upper()

    def test_first_statement_is_begin_immediate(self):
        m = self.make_mission()
        mid = m["mission_id"]
        a, b = self.make_task(mid), self.make_task(mid)
        impl = self.make_agent("impl", role="implementer", family="fam-a")
        rev = self.make_agent("rev", role="reviewer", family="fam-b")
        reviewed = self.make_task(mid, agent_id=impl)
        repo = self.approvals()
        packet = self.make_packet(repo)
        self.approve(repo, packet["approval_id"])
        other = self.make_packet(repo)
        review = self.ok(self.reviews.create_review(mid, reviewed, rev))["review"]
        calls = {
            "transition_mission": lambda: self.missions.transition_mission(mid, "PLANNED", expected_version=m["version"], actor="o"),
            "record_evidence": lambda: self.missions.record_evidence(a, "report"),
            "add_dependency": lambda: self.dependencies.add_dependency(a, b),
            "create_review": lambda: self.reviews.create_review(mid, reviewed, rev),
            "start_review": lambda: self.reviews.start_review(review["review_id"]),
            "add_finding": lambda: self.reviews.add_finding(review["review_id"], "minor", "t"),
            "record_event": lambda: repo.record_event(other["approval_id"], "submitted", actor="cos", actor_kind="system"),
            "consume": lambda: repo.consume(packet["approval_id"], consumer_type="action", consumer_id="c", consumed_by="e"),
        }
        for name, call in calls.items():
            with self.subTest(method=name):
                self.assertEqual(self.first_statement(call), "BEGIN IMMEDIATE")

    def first_statement_any(self, call) -> str:
        """Like first_statement, for calls that do not return the repository result shape."""
        statements: list[str] = []
        self.db._conn.set_trace_callback(statements.append)
        try:
            call()
        finally:
            self.db._conn.set_trace_callback(None)
        self.assertTrue(statements, "the call ran no SQL at all, so it proves nothing")
        return statements[0].strip().upper()

    def test_the_other_read_then_write_steps_also_lock_first(self):
        mid = self.make_mission()["mission_id"]
        impl = self.make_agent("impl2", role="implementer", family="fam-a")
        rev = self.make_agent("rev2", role="reviewer", family="fam-b")
        subject = self.make_task(mid, agent_id=impl)
        review = self.ok(self.reviews.create_review(mid, subject, rev))["review"]["review_id"]
        self.ok(self.reviews.start_review(review))
        finding = self.ok(self.reviews.add_finding(review, "minor", "t"))["finding"]["finding_id"]
        resolution = self.make_task(mid)
        cancel_me = self.ok(self.reviews.create_review(mid, subject, rev))["review"]["review_id"]
        done = self.make_mission()
        self.finish_task(self.make_task(done["mission_id"]))
        in_review = self.advance(done["mission_id"], "PLANNED", "READY", "ACTIVE", "IN_REVIEW")
        calls = {
            "create_mission": lambda: self.missions.create_mission("t", "o", "owen", completion_criteria={"all_required_tasks_completed": True}),
            "create_agent": lambda: self.agents.create_agent("lockfirst", "Lock First", "implementer", "local", "m", "fam-z"),
            "create_task": lambda: self.registry.create_task(kind="noop", title="t", mission_id=mid, task_key="lock-first"),
            "complete_mission": lambda: self.missions.complete_mission(done["mission_id"], expected_version=in_review["version"], actor="owen"),
            "resolve_finding": lambda: self.reviews.resolve_finding(finding, "resolved", "owen", resolution_task_id=resolution),
            "decide_review": lambda: self.reviews.decide_review(review, "ACCEPTED"),
            "cancel_review": lambda: self.reviews.cancel_review(cancel_me),
        }
        for name, call in calls.items():
            with self.subTest(method=name):
                self.assertEqual(self.first_statement_any(call), "BEGIN IMMEDIATE")

    def test_create_task_locks_first_even_next_to_the_500_task_bound(self):
        mid = self.make_mission()["mission_id"]
        for i in range(499):
            self.registry.create_task(kind="noop", title="t", mission_id=mid, task_key=f"k{i}")
        self.assertEqual(
            self.first_statement_any(lambda: self.registry.create_task(kind="noop", title="t", mission_id=mid, task_key="k499")),
            "BEGIN IMMEDIATE",
        )
        with self.assertRaises(Exception) as caught:  # the 501st is refused: the bound holds under the same lock
            self.registry.create_task(kind="noop", title="t", mission_id=mid, task_key="k500")
        self.assertIn("500", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
