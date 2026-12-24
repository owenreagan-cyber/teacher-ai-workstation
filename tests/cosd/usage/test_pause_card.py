"""P1-S3b-2: the pause-and-ask card, Owen's answer, and the reminders (required tests 3 to 6, 10)."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from enforce_support import EnforceTest  # noqa: E402


class PausedBase(EnforceTest):
    def setUp(self):
        super().setUp()
        self.main = self.add_agent("main", provider="p", model="m", family="fam-main")

    def paused(self, data_class="internal", **limits) -> str:
        """A mission paused on its attempt limit, last call made by the agent ``main``."""
        mid = self.active_mission(data_class=data_class, max_attempts=1, **limits)
        self.ok(self.call(mid, agent_slug="main"))
        self.refused(self.call(mid, agent_slug="main"), "attempts_exhausted")
        return mid

    def card(self, mid: str) -> dict:
        return self.ok(self.enf.pause_card(mid))["card"]

    def ids(self, card: dict) -> list[str]:
        return [o["id"] for o in card["options"]]

    def candidates(self, card: dict, option_id: str) -> list[str]:
        option = self.option(card, option_id)
        return [] if option is None else [c["slug"] for c in option["candidates"]]



class CardTests(PausedBase):
    def test_the_card_shows_why_what_was_spent_and_how_far_the_mission_got(self):
        mid = self.paused()
        card = self.card(mid)
        self.assertEqual(card["reason"], {"kind": "limit", "code": "attempts_exhausted"})
        self.assertEqual(card["spent"]["attempts"], {"used": 1, "limit": 1})
        self.assertEqual(card["spent"]["cost_microusd"]["limit"], 1_000_000)
        self.assertEqual(card["progress"], {"tasks_completed": 0, "tasks_total": 0, "tasks_open": 0})
        self.assertTrue(card["answer_required"])
        self.assertFalse(card["spending_while_waiting"])

    def test_the_card_always_offers_diagnose_raise_and_cancel(self):
        card = self.card(self.paused())
        for option in ("stop_and_diagnose", "raise_limit_once", "cancel_mission"):
            self.assertIn(option, self.ids(card))
        self.assertEqual(self.option(card, "raise_limit_once")["requires_approval"], "owner_sealed_card")

    def test_the_diagnose_job_is_read_only_one_attempt_and_five_percent_of_the_budget(self):
        mid = self.paused(max_cost_microusd=2_000_000, max_tokens=4_000_000, max_runtime_seconds=7200)
        diagnose = self.option(self.card(mid), "stop_and_diagnose")
        self.assertTrue(diagnose["read_only"])
        self.assertEqual(
            diagnose["cap"], {"cost_microusd": 100_000, "tokens": 200_000, "runtime_seconds": 360, "attempts": 1}
        )

    def test_a_cheaper_model_is_offered_only_when_it_is_enabled_priced_and_really_cheaper(self):
        self.add_agent("cheap", provider="p", model="cheap-model", mode="api")
        self.add_price("p", "cheap-model", 100_000, 100_000)
        self.add_agent("pricey", provider="p", model="pricey-model", mode="api")
        self.add_price("p", "pricey-model", 5_000_000, 5_000_000)
        self.add_agent("off", provider="p", model="off-model", mode="api", status="disabled")
        self.add_price("p", "off-model", 1, 1)
        self.add_agent("unpriced", provider="p", model="unpriced-model", mode="api")
        card = self.card(self.paused())
        self.assertEqual(self.candidates(card, "switch_cheaper_model"), ["cheap"])

    def test_an_equally_priced_model_is_not_cheaper(self):
        self.add_agent("same-price", provider="p", model="same-model", mode="api")
        self.add_price("p", "same-model", 1_000_000, 1_000_000)  # exactly the main model's price
        self.add_agent("one-cheaper", provider="p", model="a-bit-less", mode="api")
        self.add_price("p", "a-bit-less", 1_000_000, 999_999)
        card = self.card(self.paused())
        self.assertEqual(self.candidates(card, "switch_cheaper_model"), ["one-cheaper"])

    def test_an_agent_with_no_billing_mode_is_never_offered(self):
        self.add_agent("mystery", provider="q", mode=None)
        self.add_agent("known", provider="q", mode="subscription")
        card = self.card(self.paused())
        self.assertEqual(self.candidates(card, "switch_other_cloud"), ["known"])

    def test_student_data_gets_no_cloud_option_at_all(self):
        """D-022: a sensitive mission is offered local, stop and diagnose, raise and cancel only."""
        self.add_agent("cloud-q", provider="q", mode="api", data_classes=("public", "internal", "sensitive"))
        self.add_agent("cloud-p", provider="p", model="cheap-model", mode="api", data_classes=("public", "internal", "sensitive"))
        self.add_price("p", "cheap-model", 100_000, 100_000)
        self.add_agent("sub", provider="r", mode="subscription", data_classes=("public", "internal", "sensitive"))
        self.add_agent("local-ok", provider="ollama", mode="local", data_classes=("public", "internal", "sensitive"))
        self.add_agent("local-no", provider="ollama", mode="local", data_classes=("public", "internal"))
        card = self.card(self.paused(data_class="sensitive"))
        self.assertEqual(self.candidates(card, "run_local"), ["local-ok"])
        for option in ("switch_cheaper_model", "switch_other_cloud"):
            self.assertNotIn(option, self.ids(card))
        self.assertEqual(self.option(card, "stop_and_diagnose")["runs_on"], "local")
        for option in card["options"]:
            for cand in option["candidates"]:
                self.assertEqual(cand["billing_mode"], "local")

    def test_an_internal_mission_is_not_offered_an_agent_that_may_not_touch_its_data(self):
        self.add_agent("narrow", provider="q", model="narrow-model", mode="api", data_classes=("public",))
        self.add_price("q", "narrow-model", 1, 1)
        self.add_agent("narrow-cheap", provider="p", model="narrow-cheap-model", mode="api", data_classes=("public",))
        self.add_price("p", "narrow-cheap-model", 1, 1)  # cheaper than the main model, but may not touch internal data
        card = self.card(self.paused())
        for option in card["options"]:
            self.assertEqual([c["slug"] for c in option["candidates"] if c["slug"].startswith("narrow")], [], option["id"])
        self.assertNotIn("switch_other_cloud", self.ids(card))
        self.assertNotIn("switch_cheaper_model", self.ids(card))

    def test_the_reviewer_is_never_offered_the_implementers_model_family(self):
        """D-010: a switch cannot break review independence."""
        mid = self.active_mission(max_attempts=1)
        impl = self.add_agent("impl", provider="p", model="m2", family="fam-shared", role="implementer")
        self.add_price("p", "m2")
        rev = self.add_agent("rev", provider="q", role="reviewer", family="fam-rev")
        self.make_task(mid, payload={"a": 1}, agent_id=impl, role="implementer")
        self.make_task(mid, payload={"a": 2}, agent_id=rev, role="reviewer")
        self.add_agent("impl-same", provider="r", role="implementer", family="fam-rev")  # the reviewer's family
        self.add_agent("impl-other", provider="r", role="implementer", family="fam-other")
        self.add_agent("rev-same", provider="r", role="reviewer", family="fam-shared")  # the implementer's family
        self.add_agent("rev-other", provider="r", role="reviewer", family="fam-fresh")
        self.ok(self.call(mid, agent_slug="impl", provider="p", model="m2"))
        self.refused(self.call(mid, agent_slug="impl", provider="p", model="m2"), "attempts_exhausted")
        card = self.card(mid)
        offered = self.candidates(card, "switch_other_cloud")
        self.assertIn("impl-other", offered)
        self.assertNotIn("impl-same", offered)
        self.assertNotIn("rev-same", offered, "roles other than the current agent's are not offered")
        self.assertNotIn("rev-other", offered)

    def test_a_reviewer_switch_avoids_the_implementers_family(self):
        mid = self.active_mission(max_attempts=1)
        impl = self.add_agent("impl", provider="p", model="m3", family="fam-shared", role="implementer")
        self.make_task(mid, payload={"a": 1}, agent_id=impl, role="implementer")
        self.add_agent("reviewer-now", provider="p", model="m", family="fam-rev", role="reviewer")  # priced as p/m already
        self.add_agent("rev-same", provider="r", role="reviewer", family="fam-shared")
        self.add_agent("rev-other", provider="r", role="reviewer", family="fam-fresh")
        self.ok(self.call(mid, agent_slug="reviewer-now"))
        self.refused(self.call(mid, agent_slug="reviewer-now"), "attempts_exhausted")
        offered = self.candidates(self.card(mid), "switch_other_cloud")
        self.assertEqual(offered, ["rev-other"])

    def test_a_switch_never_creates_or_enables_an_agent(self):
        self.add_agent("off", provider="q", mode="api", status="disabled")
        self.add_agent("gone", provider="q2", mode="api", status="unavailable")
        mid = self.paused()
        before = self.snapshot()
        card = self.card(mid)
        self.assertNotIn("switch_other_cloud", self.ids(card))
        self.assertEqual(self.snapshot(), before, "no agent was created, enabled or changed")
        statuses = {r["slug"]: r["status"] for r in self.db.query_all("SELECT slug, status FROM agents", ())}
        self.assertEqual((statuses["off"], statuses["gone"]), ("disabled", "unavailable"))

    def test_the_recommendation_follows_the_spec(self):
        loop = self.active_mission()
        for _ in range(5):
            self.run_call(loop, agent_slug="main")
        self.assertEqual(self.card(loop)["recommended"], "stop_and_diagnose")
        # good progress with budget spent, and a cheaper model to move to
        self.add_agent("cheap", provider="p", model="cheap-model", mode="api")
        self.add_price("p", "cheap-model", 100_000, 100_000)
        mid = self.paused()
        for _ in range(2):
            self.finish_task(self.make_task(mid, payload={"n": _}))
        self.assertEqual(self.card(mid)["recommended"], "switch_cheaper_model")
        # little done: find out why first
        quiet = self.paused()
        self.make_task(quiet, payload={"n": 99})
        self.assertEqual(self.card(quiet)["recommended"], "stop_and_diagnose")

    def test_a_suspected_loop_recommends_diagnose_even_when_most_work_is_done(self):
        self.add_agent("cheap", provider="p", model="cheap-model", mode="api")
        self.add_price("p", "cheap-model", 100_000, 100_000)
        mid = self.active_mission()
        for n in range(2):
            self.finish_task(self.make_task(mid, payload={"n": n}))
        for _ in range(5):
            self.run_call(mid, agent_slug="main")
        card = self.card(mid)
        self.assertEqual(card["reason"], {"kind": "loop", "code": "no_progress"})
        self.assertIn("switch_cheaper_model", self.ids(card), "the cheaper model was available")
        self.assertEqual(card["recommended"], "stop_and_diagnose")

    def test_good_progress_with_no_cheaper_model_recommends_a_local_one(self):
        self.add_agent("local", provider="ollama", mode="local")
        mid = self.paused()
        self.finish_task(self.make_task(mid, payload={"n": 1}))
        self.assertEqual(self.card(mid)["recommended"], "run_local")

    def test_estimates_are_labelled_and_empty_when_there_is_no_basis(self):
        self.add_agent("cheap", provider="p", model="cheap-model", mode="api")
        self.add_price("p", "cheap-model", 100_000, 100_000)
        mid = self.paused()  # one call was reserved but never settled: no price history yet
        for option in self.card(mid)["options"]:
            self.assertIsInstance(option["estimate"]["basis"], str)
            self.assertTrue(option["estimate"]["basis"].strip(), option["id"])
        cheaper = self.option(self.card(mid), "switch_cheaper_model")["estimate"]
        self.assertTrue(cheaper["estimate"])
        self.assertIsNone(cheaper["microusd"])
        self.assertEqual(cheaper["basis"], "no price history to estimate from")

    def test_an_estimate_uses_the_missions_own_history_scaled_by_price(self):
        self.add_agent("cheap", provider="p", model="cheap-model", mode="api")
        self.add_price("p", "cheap-model", 100_000, 100_000)  # a tenth of the main model's price
        mid = self.active_mission(max_attempts=2)
        done = self.ok(self.call(mid, agent_slug="main"))["reservation"]["entry_id"]
        self.ok(self.enf.end_call(done, 10, tokens_in=1000, tokens_out=1000, outcome="completed"))  # costs 2000
        self.ok(self.call(mid, agent_slug="main"))
        self.refused(self.call(mid, agent_slug="main"), "attempts_exhausted")
        for n in range(3):
            self.make_task(mid, payload={"n": n})
        estimate = self.option(self.card(mid), "switch_cheaper_model")["estimate"]
        self.assertEqual(estimate["microusd"], 2000 * 3 // 10)
        self.assertTrue(estimate["estimate"])

    def test_a_mission_that_is_not_paused_by_enforcement_has_no_card(self):
        mid = self.active_mission()
        self.refused(self.enf.pause_card(mid), "not_paused")
        self.advance(mid, "BLOCKED", reason="waiting on a person")
        self.refused(self.enf.pause_card(mid), "not_paused")

    def test_building_the_card_writes_nothing(self):
        mid = self.paused()
        self.make_task(mid, payload={"n": 1})
        before = self.snapshot()
        self.card(mid)
        self.card(mid)
        self.assertEqual(self.snapshot(), before)


class DecisionTests(PausedBase):
    def test_only_the_local_owner_may_answer(self):
        mid = self.paused()
        for kind in ("device", "system"):
            self.refused(self.enf.decide(mid, "cancel_mission", "x", kind), "owner_only")
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")
        self.assertEqual(self.events(mid, "limit_decision"), [])

    def test_an_option_that_was_not_offered_is_refused(self):
        mid = self.paused(data_class="sensitive")
        self.refused(self.enf.decide(mid, "switch_other_cloud", "owen", "local_owner", candidate_slug="x"), "option_not_offered")
        self.refused(self.enf.decide(mid, "not_an_option", "owen", "local_owner"), "invalid_field")

    def test_a_switch_must_name_an_agent_the_card_offered(self):
        self.add_agent("other", provider="q", mode="api")
        self.add_agent("not-offered", provider="q", mode="api", status="disabled")
        mid = self.paused()
        self.refused(self.enf.decide(mid, "switch_other_cloud", "owen", "local_owner"), "candidate_not_offered")
        self.refused(self.enf.decide(mid, "switch_other_cloud", "owen", "local_owner", candidate_slug="not-offered"), "candidate_not_offered")
        self.refused(self.enf.decide(mid, "stop_and_diagnose", "owen", "local_owner", candidate_slug="other"), "invalid_field")

    def test_a_candidate_offered_under_one_option_is_refused_under_another(self):
        self.add_agent("cheap", provider="p", model="cheap-model", mode="api")
        self.add_price("p", "cheap-model", 100_000, 100_000)
        self.add_agent("other", provider="q", mode="api")
        self.add_agent("local", provider="ollama", mode="local")
        mid = self.paused()
        card = self.card(mid)
        self.assertEqual(self.candidates(card, "switch_cheaper_model"), ["cheap"])
        self.assertEqual(self.candidates(card, "switch_other_cloud"), ["other"])
        self.assertEqual(self.candidates(card, "run_local"), ["local"])
        for option, wrong in (("switch_cheaper_model", "other"), ("switch_other_cloud", "cheap"), ("run_local", "other"), ("switch_other_cloud", "local")):
            with self.subTest(option=option, candidate=wrong):
                self.refused(self.enf.decide(mid, option, "owen", "local_owner", candidate_slug=wrong), "candidate_not_offered")
        self.assertEqual(self.events(mid, "limit_decision"), [])

    def test_a_switch_is_recorded_and_the_mission_stays_paused(self):
        self.add_agent("other", provider="q", mode="api")
        mid = self.paused()
        done = self.ok(self.enf.decide(mid, "switch_other_cloud", "owen", "local_owner", reason="try another", candidate_slug="other"))
        self.assertFalse(done["decision"]["applied"])
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")
        event = self.events(mid, "limit_decision")[0]
        self.assertEqual((event["candidate_slug"], event["reason"]), ("other", "try another"))
        self.refused(self.call(mid), "mission_blocked")
        decisions = [f for kind, f in self.audit.records if kind == "usage.decision"]
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["candidate_slug"], "other")
        self.assertNotIn("try another", json.dumps(decisions[0]), "Owen's words stay in the mission, not the log")

    def test_cancelling_ends_the_mission_and_keeps_the_ledger(self):
        mid = self.paused()
        ledger = self.count("usage_ledger")
        done = self.ok(self.enf.decide(mid, "cancel_mission", "owen", "local_owner"))
        self.assertTrue(done["decision"]["applied"])
        self.assertEqual(self.mission(mid)["state"], "CANCELLED")
        self.assertEqual(self.count("usage_ledger"), ledger)
        self.refused(self.enf.pause_card(mid), "not_paused")

    def test_raising_a_limit_needs_a_sealed_approval_this_slice_does_not_have(self):
        mid = self.paused()
        self.refused(self.enf.decide(mid, "raise_limit_once", "owen", "local_owner"), "approval_required")
        self.assertEqual(self.limits_revision(mid), 1)
        self.assertEqual(self.mission(mid)["state"], "BLOCKED")

    def limits_revision(self, mid: str) -> int:
        return self.ok(self.usage.get_limits(mid))["limits"]["revision"]

    def test_a_decision_after_the_mission_moved_on_is_refused(self):
        mid = self.paused()
        self.ok(self.enf.decide(mid, "cancel_mission", "owen", "local_owner"))
        self.refused(self.enf.decide(mid, "cancel_mission", "owen", "local_owner"), "not_paused")


class ReminderTests(PausedBase):
    def test_the_reminder_schedule_is_one_hour_then_daily(self):
        from cosd.pause_card import reminder_times

        paused = "2026-12-23T12:00:00.000+00:00"
        at = lambda **d: self.now + timedelta(**d)  # noqa: E731
        cases = [
            (dict(minutes=1), "2026-12-23T13:00:00.000+00:00"),
            (dict(hours=1), "2026-12-23T13:00:00.000+00:00"),
            (dict(hours=1, minutes=1), "2026-12-24T13:00:00.000+00:00"),
            (dict(hours=25), "2026-12-24T13:00:00.000+00:00"),
            (dict(hours=25, minutes=1), "2026-12-25T13:00:00.000+00:00"),
        ]
        for delta, expected in cases:
            with self.subTest(delta=delta):
                got = reminder_times(paused, at(**delta).isoformat(timespec="milliseconds"))
                self.assertEqual(got["first_at"], "2026-12-23T13:00:00.000+00:00")
                self.assertEqual(got["next_at"], expected)

    def due(self) -> list[str]:
        return [d["mission_id"] for d in self.ok(self.enf.due_reminders())["due"]]

    def test_a_reminder_is_due_after_one_hour_and_then_daily_until_answered(self):
        mid = self.paused()
        self.assertEqual(self.due(), [])
        self.tick(minutes=59)
        self.assertEqual(self.due(), [])
        self.tick(minutes=2)
        self.assertEqual(self.due(), [mid])
        self.ok(self.enf.mark_reminded(mid))
        self.assertEqual(self.due(), [])
        self.tick(hours=23)
        self.assertEqual(self.due(), [])
        self.tick(hours=2)
        self.assertEqual(self.due(), [mid])
        self.ok(self.enf.mark_reminded(mid))
        self.tick(days=1, hours=1)
        self.assertEqual(self.due(), [mid])

    def test_a_reminder_is_due_exactly_on_the_hour_and_exactly_on_each_day_after(self):
        mid = self.paused()
        self.tick(minutes=59, seconds=59)
        self.assertEqual(self.due(), [])
        self.tick(seconds=1)
        self.assertEqual(self.due(), [mid], "due exactly one hour after the pause")
        self.ok(self.enf.mark_reminded(mid))
        self.tick(hours=23, minutes=59, seconds=59)
        self.assertEqual(self.due(), [])
        self.tick(seconds=1)
        self.assertEqual(self.due(), [mid], "due exactly a day after the first reminder")

    def test_an_answered_pause_sends_no_more_reminders(self):
        self.add_agent("other", provider="q", mode="api")
        mid = self.paused()
        self.tick(hours=2)
        self.assertEqual(self.due(), [mid])
        self.ok(self.enf.decide(mid, "switch_other_cloud", "owen", "local_owner", candidate_slug="other"))
        self.assertEqual(self.due(), [])

    def test_only_enforcement_pauses_get_reminders(self):
        mid = self.active_mission()
        self.advance(mid, "BLOCKED", reason="waiting on a person")
        self.tick(hours=5)
        self.assertEqual(self.due(), [])
        self.refused(self.enf.mark_reminded(mid), "not_paused")


if __name__ == "__main__":
    unittest.main()
