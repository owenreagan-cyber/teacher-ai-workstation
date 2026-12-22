"""P1-S2 schema v3: mission lifecycle, completion and review separation (required tests 11-14)."""
from __future__ import annotations

import sqlite3
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v3_support import ALLOWED_MISSION_MOVES, MISSION_STATES, V3Test

from cosd.storage import TaskDatabase


class TransitionTests(V3Test):
    """11. Every ordered pair of states: only the allowed moves succeed."""

    def _events(self, mission_id: str) -> list[dict]:
        return self.ok(self.missions.list_mission_events(mission_id))["events"]

    def test_exhaustive_every_ordered_pair_of_states(self):
        self.assertEqual(set(ALLOWED_MISSION_MOVES), set(MISSION_STATES))
        checked = 0
        for src in MISSION_STATES:
            for dst in MISSION_STATES:
                with self.subTest(move=f"{src}->{dst}"):
                    mission = self.mission_in_state(src)
                    mid = mission["mission_id"]
                    events_before = len(self._events(mid))
                    result = self.missions.transition_mission(
                        mid, dst, expected_version=mission["version"], actor="owen", reason="because"
                    )
                    after = self.ok(self.missions.get_mission(mid))["mission"]
                    allowed = dst in ALLOWED_MISSION_MOVES[src] and dst != "COMPLETED"
                    if allowed:
                        self.assertTrue(result["ok"], result)
                        self.assertEqual(after["state"], dst)
                        self.assertEqual(after["version"], mission["version"] + 1)
                        events = self._events(mid)
                        self.assertEqual(len(events), events_before + 1)
                        last = events[-1]
                        self.assertEqual((last["event_type"], last["previous_state"], last["new_state"]), ("state_changed", src, dst))
                        self.assertEqual(last["actor"], "owen")
                    else:
                        self.refused(result)
                        self.assertEqual(after["state"], src, "a refused move changes nothing")
                        self.assertEqual(after["version"], mission["version"])
                        self.assertEqual(len(self._events(mid)), events_before)
                    checked += 1
        self.assertEqual(checked, 81)

    def test_completed_is_reachable_through_complete_mission_only_from_in_review(self):
        for src in MISSION_STATES:
            with self.subTest(src=src):
                mission = self.mission_in_state(src)
                result = self.missions.complete_mission(mission["mission_id"], expected_version=mission["version"], actor="owen")
                after = self.ok(self.missions.get_mission(mission["mission_id"]))["mission"]
                if src == "IN_REVIEW":
                    self.assertTrue(result["ok"], result)
                    self.assertEqual(after["state"], "COMPLETED")
                else:
                    self.refused(result)
                    self.assertEqual(after["state"], src)

    def test_terminal_states_have_no_moves(self):
        for src in ("COMPLETED", "FAILED", "CANCELLED"):
            mission = self.mission_in_state(src)
            for dst in MISSION_STATES:
                self.refused(
                    self.missions.transition_mission(
                        mission["mission_id"], dst, expected_version=mission["version"], actor="o", reason="r"
                    ),
                    "invalid_transition" if dst != "COMPLETED" else None,
                )

    def test_unknown_and_pause_states_are_refused(self):
        m = self.make_mission()
        for state in ("PAUSED", "paused", "", "active", "ACTIVE; DROP TABLE missions", None):
            self.refused(self.missions.transition_mission(m["mission_id"], state, expected_version=1, actor="o"), "invalid_state")
        self.assertEqual(self.ok(self.missions.get_mission(m["mission_id"]))["mission"]["state"], "DRAFT")

    def test_leaving_blocked_requires_a_reason(self):
        m = self.make_mission()
        mission = self.advance(m["mission_id"], "PLANNED", "READY", "ACTIVE", "BLOCKED", reason="waiting on Owen")
        self.assertEqual(mission["state_reason"], "waiting on Owen")
        for dst in ("ACTIVE", "FAILED", "CANCELLED"):
            self.refused(
                self.missions.transition_mission(m["mission_id"], dst, expected_version=mission["version"], actor="o", reason="  "),
                "reason_required",
            )
        self.assertEqual(self.ok(self.missions.get_mission(m["mission_id"]))["mission"]["state"], "BLOCKED")
        self.ok(self.missions.transition_mission(m["mission_id"], "ACTIVE", expected_version=mission["version"], actor="o", reason="unblocked"))

    def test_timestamps_follow_the_moves(self):
        m = self.make_mission()
        self.assertIsNone(m["started_at"])
        active = self.advance(m["mission_id"], "PLANNED", "READY", "ACTIVE")
        self.assertIsNotNone(active["started_at"])
        cancelled = self.advance(m["mission_id"], "CANCELLED")
        self.assertIsNotNone(cancelled["cancelled_at"])
        self.assertEqual(cancelled["started_at"], active["started_at"])
        done = self.mission_in_state("COMPLETED")
        self.assertIsNotNone(done["completed_at"])

    def test_new_missions_always_start_as_draft(self):
        self.assertEqual(self.make_mission()["state"], "DRAFT")
        now = "2026-01-01T00:00:00.000+00:00"
        for state in sorted(set(MISSION_STATES) - {"DRAFT"}):  # every other state, not a sample
            with self.subTest(state=state), self.assertRaises(sqlite3.IntegrityError):
                with self.db.transaction() as conn:
                    conn.execute(
                        """INSERT INTO missions(mission_id, title, objective, owner, state, content_fingerprint, created_at, updated_at)
                           VALUES (?, 't', 'o', 'owen', ?, 'fp', ?, ?)""",
                        (f"{state}-direct", state, now, now),
                    )
        with self.db.transaction() as conn:  # and the one allowed state really is allowed
            conn.execute(
                """INSERT INTO missions(mission_id, title, objective, owner, state, content_fingerprint, created_at, updated_at)
                   VALUES ('draft-direct', 't', 'o', 'owen', 'DRAFT', 'fp', ?, ?)""",
                (now, now),
            )

    def test_the_database_refuses_a_skipped_transition_even_for_raw_sql(self):
        m = self.make_mission()
        for dst in ("ACTIVE", "IN_REVIEW", "COMPLETED", "FAILED", "READY"):
            with self.subTest(dst=dst):
                with self.assertRaises(sqlite3.IntegrityError):
                    with self.db.transaction() as conn:
                        conn.execute(
                            "UPDATE missions SET state = ?, version = version + 1 WHERE mission_id = ?", (dst, m["mission_id"])
                        )
        self.assertEqual(self.ok(self.missions.get_mission(m["mission_id"]))["mission"]["state"], "DRAFT")

    def test_every_change_must_bump_the_version_and_immutable_fields_stay(self):
        m = self.make_mission()
        for sql, params in (
            ("UPDATE missions SET state = 'PLANNED' WHERE mission_id = ?", (m["mission_id"],)),  # no version bump
            ("UPDATE missions SET title = 'renamed', version = version + 1 WHERE mission_id = ?", (m["mission_id"],)),
            ("UPDATE missions SET completion_criteria_json = '{}', version = version + 1 WHERE mission_id = ?", (m["mission_id"],)),
            ("UPDATE missions SET authority_json = '{\"all\":true}', version = version + 1 WHERE mission_id = ?", (m["mission_id"],)),
            ("UPDATE missions SET owner = 'mallory', version = version + 1 WHERE mission_id = ?", (m["mission_id"],)),
        ):
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.IntegrityError):
                    with self.db.transaction() as conn:
                        conn.execute(sql, params)

    def test_unknown_mission_and_input_validation(self):
        self.refused(self.missions.transition_mission("f" * 32, "PLANNED", expected_version=1, actor="o"), "mission_not_found")
        self.refused(self.missions.get_mission("f" * 32), "mission_not_found")
        m = self.make_mission()
        self.refused(self.missions.transition_mission(m["mission_id"], "PLANNED", expected_version="1", actor="o"), "invalid_version")
        self.refused(self.missions.transition_mission(m["mission_id"], "PLANNED", expected_version=1, actor=""), "actor_required")

    def test_creation_validation(self):
        for kw, code in (
            ({"title": ""}, "invalid_field"),
            ({"title": "x" * 501}, "invalid_field"),
            ({"objective": ""}, "invalid_field"),
            ({"owner": ""}, "invalid_field"),
            ({"data_class": "secret"}, "invalid_field"),
            ({"project_id": "f" * 32}, "project_not_found"),
            ({"completion_criteria": {"run_this_script": True}}, "unknown_completion_predicate"),
            ({"deadline_at": "tomorrow-ish"}, "invalid_field"),
        ):
            with self.subTest(kw=kw):
                args = dict(title="t", objective="o", owner="owen", completion_criteria={"all_required_tasks_completed": True})
                args.update(kw)
                self.refused(self.missions.create_mission(**args), code)
        self.assertEqual(self.count("missions"), 0)


class RaceTests(V3Test):
    """12. Stale versions and racing transitions."""

    def test_stale_version_is_rejected(self):
        m = self.make_mission()
        mid = m["mission_id"]
        self.ok(self.missions.transition_mission(mid, "PLANNED", expected_version=m["version"], actor="o"))
        res = self.missions.transition_mission(mid, "READY", expected_version=m["version"], actor="o")
        self.refused(res, "stale_version")
        self.assertEqual(self.ok(self.missions.get_mission(mid))["mission"]["state"], "PLANNED")
        too_new = self.missions.transition_mission(mid, "READY", expected_version=99, actor="o")
        self.refused(too_new, "stale_version")

    def test_two_racing_transitions_yield_one_winner_and_one_clean_refusal(self):
        for round_no in range(15):
            mission = self.mission_in_state("ACTIVE")
            mid, version = mission["mission_id"], mission["version"]
            barrier = threading.Barrier(2)
            results: dict[str, dict] = {}
            errors: list[BaseException] = []

            def racer(target: str):
                try:
                    db = TaskDatabase(self.state)  # its own connection: a genuine cross-connection race
                    try:
                        from cosd.missions import MissionRepository

                        repo = MissionRepository(db)
                        barrier.wait(timeout=10)
                        results[target] = repo.transition_mission(mid, target, expected_version=version, actor=f"racer-{target}")
                    finally:
                        db.close()
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=racer, args=(t,)) for t in ("IN_REVIEW", "FAILED")]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
            self.assertEqual(errors, [], f"round {round_no}: nothing raises")
            winners = [t for t, r in results.items() if r.get("ok")]
            losers = [t for t, r in results.items() if not r.get("ok")]
            self.assertEqual((len(winners), len(losers)), (1, 1), results)
            loser = results[losers[0]]
            self.assertEqual(loser["status"], "refused")
            self.assertIn(loser["error"]["error"], ("stale_version", "invalid_transition"))
            after = self.ok(self.missions.get_mission(mid))["mission"]
            self.assertEqual(after["state"], winners[0])
            self.assertEqual(after["version"], version + 1)
            moves = [e for e in self.ok(self.missions.list_mission_events(mid))["events"] if e["new_state"] in ("IN_REVIEW", "FAILED")]
            self.assertEqual(len(moves), 1)

    def test_many_racers_one_winner(self):
        mission = self.mission_in_state("ACTIVE")
        mid, version = mission["mission_id"], mission["version"]
        barrier = threading.Barrier(8)
        results: list[dict] = []

        def racer(i: int):
            db = TaskDatabase(self.state)
            try:
                from cosd.missions import MissionRepository

                repo = MissionRepository(db)
                barrier.wait(timeout=10)
                results.append(repo.transition_mission(mid, "CANCELLED", expected_version=version, actor=f"r{i}"))
            finally:
                db.close()

        threads = [threading.Thread(target=racer, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(len(results), 8)
        self.assertEqual(sum(1 for r in results if r.get("ok")), 1)
        for r in results:
            if not r.get("ok"):
                self.assertEqual(r["status"], "refused")

    def test_the_transition_is_one_conditional_write(self):
        text = (Path(__file__).resolve().parents[3] / "cosd" / "missions.py").read_text(encoding="utf-8")
        self.assertIn("WHERE mission_id = ? AND state = ? AND version = ?", text)


class CompletionTests(V3Test):
    """13. COMPLETED follows only a passing evaluate_completion."""

    def to_review(self, mission_id: str) -> dict:
        return self.advance(mission_id, "PLANNED", "READY", "ACTIVE", "IN_REVIEW")

    def complete(self, mission: dict) -> dict:
        return self.missions.complete_mission(mission["mission_id"], expected_version=mission["version"], actor="owen")

    def test_cannot_be_set_directly(self):
        m = self.make_mission()
        self.finish_task(self.make_task(m["mission_id"]))
        mission = self.to_review(m["mission_id"])
        self.refused(
            self.missions.transition_mission(m["mission_id"], "COMPLETED", expected_version=mission["version"], actor="o", reason="done"),
            "completion_requires_evaluation",
        )
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE missions SET state = 'COMPLETED', version = version + 1 WHERE mission_id = ?", (m["mission_id"],)
                )
        self.assertEqual(self.ok(self.missions.get_mission(m["mission_id"]))["mission"]["state"], "IN_REVIEW")
        self.ok(self.complete(mission))

    def test_a_passing_evaluation_is_recorded_in_the_same_transaction(self):
        mission = self.mission_in_state("IN_REVIEW")
        done = self.ok(self.complete(mission))["mission"]
        events = self.ok(self.missions.list_mission_events(done["mission_id"]))["events"]
        self.assertEqual([e["event_type"] for e in events][-2:], ["completion_evaluated", "state_changed"])
        self.assertEqual(events[-2]["details"]["met"], True)
        self.assertEqual((events[-1]["previous_state"], events[-1]["new_state"]), ("IN_REVIEW", "COMPLETED"))

    def test_a_mission_without_an_end_point_is_refused_at_creation(self):
        """Resource safety: no mission may exist that nothing can ever finish."""
        before = self.count("missions")
        for criteria in (None, {}):
            with self.subTest(criteria=criteria):
                refusal = self.refused(
                    self.missions.create_mission(title="t", objective="o", owner="owen", completion_criteria=criteria),
                    "no_completion_criteria",
                )
                self.assertIn("end point", refusal["error"]["message"])
        self.refused(self.missions.create_mission(title="t", objective="o", owner="owen"), "no_completion_criteria")
        self.assertEqual(self.count("missions"), before, "a refused mission leaves nothing behind")
        self.ok(self.missions.create_mission(  # one allowlisted criterion is enough
            title="t", objective="o", owner="owen", completion_criteria={"all_required_tasks_completed": True}
        ))

    def test_a_raw_inserted_mission_without_criteria_still_cannot_complete(self):
        """Defense in depth: even a row that skipped the repository cannot be declared complete."""
        now = "2026-01-01T00:00:00.000+00:00"
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO missions(mission_id, title, objective, owner, state, content_fingerprint, created_at, updated_at)
                   VALUES ('raw-no-criteria', 't', 'o', 'owen', 'DRAFT', 'fp', ?, ?)""",
                (now, now),
            )
        self.finish_task(self.make_task("raw-no-criteria"))
        mission = self.advance("raw-no-criteria", "PLANNED", "READY", "ACTIVE", "IN_REVIEW")
        self.refused(self.complete(mission), "no_completion_criteria")
        self.assertEqual(self.ok(self.missions.get_mission("raw-no-criteria"))["mission"]["state"], "IN_REVIEW")

    def test_unmet_criteria_block_completion_and_are_listed(self):
        m = self.make_mission()
        task = self.make_task(m["mission_id"])
        mission = self.to_review(m["mission_id"])
        res = self.refused(self.complete(mission), "completion_criteria_not_met")
        self.assertEqual([u["code"] for u in res["error"]["unmet"]], ["all_required_tasks_completed"])
        self.assertEqual(self.ok(self.missions.get_mission(m["mission_id"]))["mission"]["state"], "IN_REVIEW")
        self.finish_task(task)
        self.ok(self.complete(mission))

    def test_a_mission_with_no_required_tasks_is_not_vacuously_complete(self):
        m = self.make_mission()
        mission = self.to_review(m["mission_id"])
        res = self.refused(self.complete(mission), "completion_criteria_not_met")
        self.assertEqual(res["error"]["unmet"][0]["code"], "all_required_tasks_completed")

    def test_only_required_tasks_count(self):
        m = self.make_mission()
        done = self.make_task(m["mission_id"])
        self.make_task(m["mission_id"], contract={"required": False})  # optional: stays QUEUED
        self.finish_task(done)
        mission = self.to_review(m["mission_id"])
        self.ok(self.complete(mission))

    def test_failed_or_cancelled_required_task_blocks(self):
        m = self.make_mission()
        t = self.make_task(m["mission_id"])
        self.registry.cancel_task(t)
        mission = self.to_review(m["mission_id"])
        self.refused(self.complete(mission), "completion_criteria_not_met")

    def test_required_reviews_and_blocking_findings(self):
        m = self.make_mission(completion_criteria={"all_required_tasks_completed": True, "required_reviews_accepted": True})
        mid = m["mission_id"]
        impl = self.make_agent("impl", family="fam-a")
        rev = self.make_agent("rev", role="reviewer", family="fam-b")
        task = self.make_task(mid, agent_id=impl)
        self.finish_task(task)
        mission = self.to_review(mid)
        res = self.refused(self.complete(mission), "completion_criteria_not_met")
        self.assertIn("required_reviews_accepted", [u["code"] for u in res["error"]["unmet"]])

        review = self.ok(self.reviews.create_review(mid, task, rev))["review"]
        self.refused(self.complete(mission), "completion_criteria_not_met")  # PENDING is not accepted
        self.ok(self.reviews.start_review(review["review_id"]))
        finding = self.ok(self.reviews.add_finding(review["review_id"], "blocker", "SQL built from strings", evidence=[{"file": "x.py"}]))["finding"]
        self.ok(self.reviews.decide_review(review["review_id"], "ACCEPTED", summary="ok"))
        res = self.refused(self.complete(mission), "completion_criteria_not_met")
        self.assertEqual([u["code"] for u in res["error"]["unmet"]], ["no_open_blocking_findings"])
        self.ok(self.reviews.resolve_finding(finding["finding_id"], "resolved", resolved_by="owen", note="fixed"))
        self.ok(self.complete(mission))

    def test_minor_findings_and_acknowledged_blockers_do_not_block(self):
        m = self.make_mission(completion_criteria={"all_required_tasks_completed": True, "required_reviews_accepted": True})
        mid = m["mission_id"]
        impl = self.make_agent("impl", family="fam-a")
        rev = self.make_agent("rev", role="reviewer", family="fam-b")
        task = self.make_task(mid, agent_id=impl)
        self.finish_task(task)
        review = self.ok(self.reviews.create_review(mid, task, rev))["review"]
        self.ok(self.reviews.start_review(review["review_id"]))
        self.ok(self.reviews.add_finding(review["review_id"], "minor", "nit"))
        self.ok(self.reviews.add_finding(review["review_id"], "info", "fyi"))
        b = self.ok(self.reviews.add_finding(review["review_id"], "blocker", "deferred by owner"))["finding"]
        self.ok(self.reviews.decide_review(review["review_id"], "ACCEPTED"))
        mission = self.to_review(mid)
        self.refused(self.complete(mission), "completion_criteria_not_met")
        self.ok(self.reviews.resolve_finding(b["finding_id"], "deferred", resolved_by="owen", note="later"))
        self.ok(self.complete(mission))

    def test_a_later_changes_requested_review_withdraws_acceptance(self):
        m = self.make_mission(completion_criteria={"all_required_tasks_completed": True, "required_reviews_accepted": True})
        mid = m["mission_id"]
        impl = self.make_agent("impl", family="fam-a")
        rev = self.make_agent("rev", role="reviewer", family="fam-b")
        task = self.make_task(mid, agent_id=impl)
        self.finish_task(task)
        first = self.ok(self.reviews.create_review(mid, task, rev))["review"]
        self.ok(self.reviews.start_review(first["review_id"]))
        self.ok(self.reviews.decide_review(first["review_id"], "ACCEPTED"))
        second = self.ok(self.reviews.create_review(mid, task, rev))["review"]
        self.ok(self.reviews.start_review(second["review_id"]))
        self.ok(self.reviews.decide_review(second["review_id"], "CHANGES_REQUESTED"))
        mission = self.to_review(mid)
        self.refused(self.complete(mission), "completion_criteria_not_met")

    def test_required_evidence(self):
        m = self.make_mission(completion_criteria={"all_required_tasks_completed": True, "required_evidence": ["scan_report", "test_log"]})
        mid = m["mission_id"]
        task = self.make_task(mid)
        self.finish_task(task)
        mission = self.to_review(mid)
        res = self.refused(self.complete(mission), "completion_criteria_not_met")
        self.assertEqual(res["error"]["unmet"][0]["code"], "required_evidence_present")
        self.assertEqual(res["error"]["unmet"][0]["missing"], ["scan_report", "test_log"])
        self.ok(self.missions.record_evidence(task, "scan_report", summary="clean"))
        self.refused(self.complete(mission), "completion_criteria_not_met")
        self.ok(self.missions.record_evidence(task, "test_log", summary="green", payload={"passed": 12}))
        self.ok(self.complete(mission))

    def test_evaluate_completion_is_a_pure_function_over_allowlisted_predicates(self):
        from cosd import completion
        from cosd.completion import FindingFact, ReviewFact, Snapshot, TaskFact, evaluate_completion

        snap = Snapshot(
            criteria={"all_required_tasks_completed": True, "required_reviews_accepted": True, "required_evidence": ["r"]},
            tasks=(TaskFact("t1", "COMPLETED", True), TaskFact("t2", "QUEUED", False)),
            reviews=(ReviewFact("r1", "t1", "ACCEPTED", 1),),
            findings=(FindingFact("f1", "minor", "open"),),
            evidence_kinds=frozenset({"r"}),
        )
        first = evaluate_completion(snap)
        self.assertEqual(first, evaluate_completion(snap))
        self.assertTrue(first.met)
        self.assertEqual(first.unmet, ())
        self.assertEqual(completion.ALLOWED_PREDICATES, frozenset({"all_required_tasks_completed", "required_reviews_accepted", "required_evidence"}) | {"no_open_blocking_findings"})
        bad = Snapshot(
            criteria={"all_required_tasks_completed": True, "run_shell": "rm -rf /"},
            tasks=(TaskFact("t1", "COMPLETED", True),),
            reviews=(),
            findings=(),
            evidence_kinds=frozenset(),
        )
        res = evaluate_completion(bad)
        self.assertFalse(res.met)
        self.assertEqual([u["code"] for u in res.unmet], ["unknown_predicate"])
        self.assertFalse(evaluate_completion(Snapshot(criteria={}, tasks=(), reviews=(), findings=(), evidence_kinds=frozenset())).met)
        source = Path(completion.__file__).read_text(encoding="utf-8")
        for forbidden in ("sqlite3", "import os", "subprocess", "open(", "datetime", "random", "eval(", "exec("):
            self.assertNotIn(forbidden, source.split("def load_snapshot")[0], f"evaluate_completion must stay pure ({forbidden})")


class ReviewSeparationTests(V3Test):
    """14. A reviewer from the implementer's model family is refused (D-010)."""

    def setUp(self):
        super().setUp()
        self.mid = self.make_mission()["mission_id"]
        self.impl = self.make_agent("impl", role="implementer", family="Claude")
        self.task = self.make_task(self.mid, agent_id=self.impl)

    def test_same_family_is_refused(self):
        same = self.make_agent("rev-same", role="reviewer", family="Claude")
        self.refused(self.reviews.create_review(self.mid, self.task, same), "reviewer_same_model_family")
        self.assertEqual(self.count("reviews"), 0)

    def test_family_comparison_ignores_case_and_whitespace(self):
        for i, family in enumerate(("claude", "CLAUDE", "  Claude  ", "cLaUdE\t")):
            agent = self.make_agent(f"rev-{i}", role="reviewer", family=family)
            self.refused(self.reviews.create_review(self.mid, self.task, agent), "reviewer_same_model_family")

    def test_a_different_family_is_accepted(self):
        other = self.make_agent("rev-other", role="reviewer", family="DeepSeek")
        review = self.ok(self.reviews.create_review(self.mid, self.task, other))["review"]
        self.assertEqual((review["state"], review["reviewer_agent_id"]), ("PENDING", other))

    def test_the_implementer_cannot_review_itself(self):
        self_review = self.make_agent("impl-as-reviewer", role="reviewer", family="Claude")
        self.refused(self.reviews.create_review(self.mid, self.task, self_review), "reviewer_same_model_family")
        self.refused(self.reviews.create_review(self.mid, self.task, self.impl), "reviewer_not_a_reviewer")

    def test_unknown_implementer_fails_closed(self):
        reviewer = self.make_agent("rev", role="reviewer", family="DeepSeek")
        orphan = self.make_task(self.mid)  # no agent assigned: its family is unknown
        self.refused(self.reviews.create_review(self.mid, orphan, reviewer), "implementer_unknown")

    def test_reviewer_must_be_an_enabled_reviewer(self):
        disabled = self.make_agent("rev-off", role="reviewer", family="DeepSeek", status="disabled")
        self.refused(self.reviews.create_review(self.mid, self.task, disabled), "reviewer_unavailable")
        scanner = self.make_agent("scan", role="scanner", family="DeepSeek")
        self.refused(self.reviews.create_review(self.mid, self.task, scanner), "reviewer_not_a_reviewer")
        self.refused(self.reviews.create_review(self.mid, self.task, "f" * 32), "agent_not_found")

    def test_task_must_belong_to_the_mission(self):
        other = self.make_mission()["mission_id"]
        reviewer = self.make_agent("rev", role="reviewer", family="DeepSeek")
        self.refused(self.reviews.create_review(other, self.task, reviewer), "task_not_in_mission")
        self.refused(self.reviews.create_review(self.mid, "f" * 32, reviewer), "task_not_found")
        self.refused(self.reviews.create_review("f" * 32, self.task, reviewer), "mission_not_found")

    def test_the_database_enforces_separation_for_raw_inserts_too(self):
        same = self.make_agent("rev-same", role="reviewer", family="claude")
        orphan = self.make_task(self.mid)
        other = self.make_agent("rev-other", role="reviewer", family="DeepSeek")
        now = "2026-01-01T00:00:00.000+00:00"
        sql = """INSERT INTO reviews(review_id, mission_id, subject_task_id, reviewer_agent_id, state, created_at, updated_at)
                 VALUES (?, ?, ?, ?, 'PENDING', ?, ?)"""
        for rid, task, reviewer in (("raw1", self.task, same), ("raw2", orphan, other)):
            with self.assertRaises(sqlite3.IntegrityError, msg=rid):
                with self.db.transaction() as conn:
                    conn.execute(sql, (rid, self.mid, task, reviewer, now, now))
        self.assertEqual(self.count("reviews"), 0)

    def test_review_lifecycle_and_terminal_immutability(self):
        reviewer = self.make_agent("rev", role="reviewer", family="DeepSeek")
        rid = self.ok(self.reviews.create_review(self.mid, self.task, reviewer))["review"]["review_id"]
        self.refused(self.reviews.decide_review(rid, "ACCEPTED"), "invalid_review_transition")  # not started
        self.ok(self.reviews.start_review(rid))
        self.refused(self.reviews.start_review(rid), "invalid_review_transition")
        self.refused(self.reviews.decide_review(rid, "PENDING"), "invalid_review_decision")
        self.ok(self.reviews.decide_review(rid, "REJECTED", summary="no"))
        for call in (
            lambda: self.reviews.decide_review(rid, "ACCEPTED"),
            lambda: self.reviews.cancel_review(rid),
            lambda: self.reviews.start_review(rid),
        ):
            self.refused(call(), "invalid_review_transition")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute("UPDATE reviews SET state = 'ACCEPTED' WHERE review_id = ?", (rid,))
        got = self.ok(self.reviews.get_review(rid))["review"]
        self.assertEqual((got["state"], got["summary"]), ("REJECTED", "no"))
        self.assertIsNotNone(got["decided_at"])
        types = [e["event_type"] for e in self.ok(self.missions.list_mission_events(self.mid))["events"]]
        self.assertIn("review_created", types)
        self.assertIn("review_decided", types)

    def test_findings_are_append_only_in_substance(self):
        reviewer = self.make_agent("rev", role="reviewer", family="DeepSeek")
        rid = self.ok(self.reviews.create_review(self.mid, self.task, reviewer))["review"]["review_id"]
        f = self.ok(self.reviews.add_finding(rid, "blocker", "t", evidence=[{"a": 1}]))["finding"]
        self.refused(self.reviews.add_finding(rid, "catastrophic", "t"), "invalid_field")
        self.refused(self.reviews.add_finding(rid, "major", ""), "invalid_field")
        self.refused(self.reviews.resolve_finding(f["finding_id"], "open", resolved_by="o"), "invalid_finding_status")
        self.refused(self.reviews.resolve_finding(f["finding_id"], "resolved", resolved_by=""), "actor_required")
        self.ok(self.reviews.resolve_finding(f["finding_id"], "wont_fix", resolved_by="owen", note="n"))
        self.refused(self.reviews.resolve_finding(f["finding_id"], "resolved", resolved_by="owen"), "invalid_finding_transition")
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.transaction() as conn:
                conn.execute("UPDATE review_findings SET status = 'open' WHERE finding_id = ?", (f["finding_id"],))


if __name__ == "__main__":
    unittest.main()
