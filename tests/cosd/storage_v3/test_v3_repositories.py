"""P1-S2 schema v3: repository behaviour that the integrity and lifecycle suites do not already pin."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import V3Test


class ProjectAndAgentTests(V3Test):
    def test_project_roundtrip_and_validation(self):
        p = self.ok(self.projects.create_project("Dev HQ", description="d", root_ref="roots/dev", repo_ref="git@x", metadata={"b": 1, "a": 2}))["project"]
        self.assertEqual(len(p["project_id"]), 32)
        self.assertEqual((p["name"], p["status"], p["metadata"]), ("Dev HQ", "active", {"a": 2, "b": 1}))
        self.assertEqual(self.ok(self.projects.get_project(p["project_id"]))["project"], p)
        self.assertEqual([x["project_id"] for x in self.ok(self.projects.list_projects())["projects"]], [p["project_id"]])
        for bad in ("", " ", "x" * 201, None, 5):
            self.refused(self.projects.create_project(bad), "invalid_field")
        self.refused(self.projects.get_project("nope"), "project_not_found")

    def test_agent_roundtrip_and_validation(self):
        aid = self.make_agent("scanner-1", role="scanner", family="local", capabilities=["scan.readonly"], max_concurrency=2)
        a = self.ok(self.agents.get_agent(aid))["agent"]
        self.assertEqual((a["slug"], a["role"], a["status"], a["max_concurrency"], a["config_version"]), ("scanner-1", "scanner", "enabled", 2, 1))
        self.assertEqual(a["capabilities"], ["scan.readonly"])
        self.assertEqual(a["data_classes"], ["public", "internal"])
        self.assertEqual(self.ok(self.agents.get_agent_by_slug("scanner-1"))["agent"]["agent_id"], aid)
        bad_args = (
            {"role": "wizard"},
            {"slug": ""},
            {"slug": "s" * 65},
            {"display_name": ""},
            {"model_family": ""},
            {"max_concurrency": 0},
            {"max_concurrency": 17},
            {"max_concurrency": True},
            {"status": "zombie"},
            {"capabilities": "scan"},
            {"capabilities": [1, 2]},
            {"data_classes": ["secret"]},
        )
        for kw in bad_args:
            with self.subTest(kw=kw):
                args = dict(slug="a-ok", display_name="n", role="general", provider="p", model="m", model_family="f")
                args.update(kw)
                self.refused(self.agents.create_agent(**args), "invalid_field")
        self.assertEqual(self.count("agents"), 1)

    def test_agent_status_changes_bump_config_version_and_are_checked(self):
        aid = self.make_agent("a")
        self.refused(self.agents.set_agent_status(aid, "zombie"), "invalid_field")
        out = self.ok(self.agents.set_agent_status(aid, "disabled"))["agent"]
        self.assertEqual((out["status"], out["config_version"]), ("disabled", 2))
        self.refused(self.agents.set_agent_status("f" * 32, "enabled"), "agent_not_found")
        self.assertEqual([a["slug"] for a in self.ok(self.agents.list_agents(status="disabled"))["agents"]], ["a"])
        self.assertEqual(self.ok(self.agents.list_agents(status="enabled"))["agents"], [])


class MissionQueryTests(V3Test):
    def test_listing_filters_and_bounds(self):
        a = self.make_mission(title="a")
        self.make_mission(title="b")
        self.advance(a["mission_id"], "PLANNED")
        all_ = self.ok(self.missions.list_missions())
        self.assertEqual(all_["total"], 2)
        planned = self.ok(self.missions.list_missions(state="PLANNED"))
        self.assertEqual([m["title"] for m in planned["missions"]], ["a"])
        self.refused(self.missions.list_missions(state="PAUSED"), "invalid_state")
        capped = self.ok(self.missions.list_missions(limit=10_000))
        self.assertEqual(capped["limit"], 100)
        self.assertEqual(self.ok(self.missions.list_missions(limit=1, offset=1))["missions"].__len__(), 1)

    def test_mission_tasks_listing_exposes_the_v3_fields(self):
        m = self.make_mission()
        agent = self.make_agent("impl")
        t = self.make_task(m["mission_id"], agent_id=agent, role="implementer", task_key="build", contract={"required": True}, due_at="2026-12-31T00:00:00+00:00")
        rows = self.ok(self.missions.list_mission_tasks(m["mission_id"]))["tasks"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["id"], row["agent_id"], row["role"], row["task_key"], row["contract"]), (t, agent, "implementer", "build", {"required": True}))
        self.assertEqual(row["due_at"], "2026-12-31T00:00:00.000+00:00")
        self.assertEqual(len(row["contract_hash"]), 64)

    def test_evidence_is_validated_and_hashed(self):
        m = self.make_mission()
        t = self.make_task(m["mission_id"])
        ev = self.ok(self.missions.record_evidence(t, "report", summary="s", payload={"b": 1, "a": 2}))["evidence"]
        self.assertEqual(len(ev["evidence_id"]), 32)
        self.assertEqual(len(ev["content_hash"]), 64)
        again = self.ok(self.missions.record_evidence(t, "report", summary="s", payload={"a": 2, "b": 1}))["evidence"]
        self.assertEqual(ev["content_hash"], again["content_hash"])
        self.refused(self.missions.record_evidence("f" * 32, "report"), "task_not_found")
        self.refused(self.missions.record_evidence(t, ""), "invalid_field")
        self.refused(self.missions.record_evidence(t, "report", attempt_id=9999), "attempt_not_found")

    def test_legacy_tasks_are_untouched_by_the_new_columns(self):
        t = self.make_task(None)
        legacy = self.registry.get_task(t)
        self.assertEqual(sorted(legacy), sorted({
            "id", "idempotency_key", "kind", "title", "description", "state", "priority", "payload", "result", "error",
            "created_at", "updated_at", "started_at", "completed_at", "cancelled_at", "requested_by", "source",
            "schema_version", "data_class",
        }), "API shapes do not change")

    def test_idempotency_replays_still_return_the_existing_task(self):
        first, replay1 = self.registry.create_task(kind="noop", title="t", idempotency_key="k1")
        second, replay2 = self.registry.create_task(kind="noop", title="t", idempotency_key="k1")
        self.assertEqual((replay1, replay2, first["id"]), (False, True, second["id"]))
        m = self.make_mission()["mission_id"]
        from cosd.tasks import TaskError

        with self.assertRaises(TaskError) as cm:
            self.registry.create_task(kind="noop", title="t", idempotency_key="k1", mission_id=m)
        self.assertEqual(cm.exception.http_status, 409, "same key, different content (a mission binding)")


class ApprovalQueryTests(V3Test):
    def test_get_unknown_and_list_events(self):
        repo = self.approvals()
        self.refused(repo.get_approval("nope"), "approval_not_found")
        self.refused(repo.record_event("nope", "approved", actor="o", actor_kind="local_owner"), "approval_not_found")
        self.refused(repo.consume("nope", consumer_type="action", consumer_id="c", consumed_by="e"), "approval_not_found")
        packet = self.ok(repo.create_packet(kind="task_dispatch", subject_type="task", subject_id="t", created_by="o", expires_at="2999-01-01T00:00:00Z"))["approval"]
        self.assertEqual(packet["expires_at"], "2999-01-01T00:00:00.000+00:00", "expiry is normalized so string order is time order")
        events = self.ok(repo.list_events(packet["approval_id"]))["events"]
        self.assertEqual([e["event_type"] for e in events], ["created"])
        self.refused(repo.create_packet(kind="nope", subject_type="task", subject_id="t", created_by="o", expires_at="2999-01-01T00:00:00Z"), "invalid_field")
        self.refused(repo.create_packet(kind="task_dispatch", subject_type="task", subject_id="t", created_by="o", expires_at="soon"), "invalid_expiry")
        self.refused(repo.create_packet(kind="task_dispatch", subject_type="task", subject_id="t", created_by="o", expires_at="2999-01-01T00:00:00"), "invalid_expiry")
        self.refused(repo.create_packet(kind="task_dispatch", subject_type="task", subject_id="t", created_by="o", expires_at="2999-01-01T00:00:00Z", mission_id="f" * 32), "mission_not_found")

    def test_consumer_type_is_checked(self):
        repo = self.approvals()
        packet = self.ok(repo.create_packet(kind="write_action", subject_type="action", subject_id="t", created_by="o", expires_at="2999-01-01T00:00:00Z"))["approval"]
        self.ok(repo.record_event(packet["approval_id"], "approved", actor="o", actor_kind="local_owner"))
        self.refused(repo.consume(packet["approval_id"], consumer_type="somebody", consumer_id="c", consumed_by="e"), "invalid_field")
        self.refused(repo.consume(packet["approval_id"], consumer_type="action", consumer_id="", consumed_by="e"), "invalid_field")
        self.ok(repo.consume(packet["approval_id"], consumer_type="action", consumer_id="c", consumed_by="e"))


if __name__ == "__main__":
    unittest.main()
