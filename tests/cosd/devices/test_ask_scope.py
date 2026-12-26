"""F-02: what a caller of /v1/ask may reach depends on who is asking."""
from __future__ import annotations

import os
import unittest

from device_support import DeviceStateTest, http_json_auth

from cos.cli import build_runtime
from cos.service import PUBLIC_TOOLS, public_runtime, run_ask
from cosd.ask_scope import AskScopeError, is_public_only, scoped_session_id
from cosd.devices import LOCAL_OWNER_PRINCIPAL
from cosd.devices.authorization import Principal
from cosd.devices.permissions import permissions_for


def principal(profile: str, device_id: str = "dev-1") -> Principal:
    return Principal(kind="device", device_id=device_id, profile=profile, permissions=permissions_for(profile))


class ScopeRules(unittest.TestCase):
    def test_who_is_public_only(self):
        self.assertFalse(is_public_only(LOCAL_OWNER_PRINCIPAL))
        self.assertFalse(is_public_only(principal("personal")))
        for profile in ("school", "partner"):
            self.assertTrue(is_public_only(principal(profile)), profile)

    def test_owner_and_personal_keep_their_session_ids(self):
        self.assertEqual(scoped_session_id(LOCAL_OWNER_PRINCIPAL, "mine"), "mine")
        self.assertEqual(scoped_session_id(principal("personal"), "mine"), "mine")
        self.assertIsNone(scoped_session_id(principal("school"), None))

    def test_public_only_ids_are_namespaced_per_device_and_cannot_collide(self):
        a = scoped_session_id(principal("school", "dev-a"), "chat")
        b = scoped_session_id(principal("school", "dev-b"), "chat")
        self.assertNotEqual(a, b)
        self.assertNotEqual(a, "chat")
        self.assertLessEqual(len(a), 40)
        # Asking for the owner's session id gets that device's own private copy, never the owner's.
        self.assertNotEqual(scoped_session_id(principal("school", "dev-a"), "owner-notes"), "owner-notes")

    def test_too_long_ids_are_refused(self):
        with self.assertRaises(AskScopeError):
            scoped_session_id(principal("school"), "a" * 29)
        with self.assertRaises(AskScopeError):
            scoped_session_id(principal("school"), "")


class PublicRuntime(DeviceStateTest):
    def test_public_runtime_has_only_public_tools_and_leaves_the_original_alone(self):
        rt = build_runtime()
        before = sorted(t.name for t in rt.registry.all())
        pub = public_runtime(rt)
        self.assertEqual({t.name for t in pub.registry.all()}, set(PUBLIC_TOOLS))
        self.assertEqual(sorted(t.name for t in rt.registry.all()), before)
        for private in ("mail.unread", "calendar.today", "reminders.due", "mac.status", "storage.measure", "commute.eta"):
            self.assertIsNone(pub.registry.get(private), private)
            self.assertIsNotNone(rt.registry.get(private), private)

    def test_the_brief_does_not_leak_private_data_to_a_public_only_caller(self):
        rt = build_runtime()
        _, owner = run_ask(rt, question="give me my brief")
        _, public = run_ask(rt, question="give me my brief", public_only=True)
        self.assertIn("Test Event A", owner["text"])
        for secret in ("Test Event A", "Test Event B", "Field trip forms due Friday", "Fire drill schedule"):
            self.assertNotIn(secret, public["text"])

    def test_public_only_agent_prompt_has_no_memory_files(self):
        from cos.cli import make_agent, make_public_responder

        rt = build_runtime()
        full = make_agent(rt).system_prompt
        bare = make_public_responder(public_runtime(rt)).agent.system_prompt
        self.assertLess(len(bare), len(full))


class AskOverHttp(DeviceStateTest):
    def setUp(self):
        super().setUp()
        self.srv = self.start_server()

    def tearDown(self):
        self.srv.stop()
        super().tearDown()

    def ask(self, token, scheme, body, path="/v1/ask"):
        return http_json_auth(self.srv.port, path, authorization=f"{scheme} {token}", method="POST", body=body)

    def sessions(self):
        folder = self.state / "sessions"
        return sorted(p.stem for p in folder.glob("*.jsonl")) if folder.exists() else []

    def test_school_device_session_is_private_and_reported_back_under_its_own_name(self):
        _, issued = self.make_device(device_profile="school", display_name="room 12")
        status, body = self.ask(issued.token, "Chief-Device", {"question": "what time is it", "session_id": "mine"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["session_id"], "mine")
        names = self.sessions()
        self.assertEqual(len(names), 1)
        self.assertNotEqual(names[0], "mine")
        self.assertTrue(names[0].startswith("x"))

    def test_owner_session_stays_as_named_and_is_not_readable_by_a_school_device(self):
        status, body = self.ask(self.srv.token, "Bearer", {"question": "what time is it", "session_id": "ownerchat"})
        self.assertEqual(status, 200, body)
        self.assertIn("ownerchat", self.sessions())
        _, issued = self.make_device(device_profile="school", display_name="room 13")
        status, body = self.ask(issued.token, "Chief-Device", {"question": "what time is it", "session_id": "ownerchat"})
        self.assertEqual(status, 200, body)
        # The school device wrote to its own copy; the owner's file still has exactly one turn.
        owner_file = self.state / "sessions" / "ownerchat.jsonl"
        self.assertEqual(len(owner_file.read_text().strip().splitlines()), 1)

    def test_the_server_applies_the_scope_on_both_endpoints(self):
        _, school = self.make_device(device_profile="school", display_name="room 14")
        _, personal = self.make_device(device_profile="personal", display_name="my iPad")
        asks = {"question": "give me my brief"}
        _, owner_body = self.ask(self.srv.token, "Bearer", asks)
        _, personal_body = self.ask(personal.token, "Chief-Device", asks)
        _, school_body = self.ask(school.token, "Chief-Device", asks)
        self.assertIn("Test Event A", owner_body["text"])
        self.assertIn("Test Event A", personal_body["text"])
        self.assertNotIn("Test Event A", school_body["text"])
        import http.client, json

        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=10)
        conn.request("POST", "/v1/ask/stream", body=json.dumps(asks), headers={"Authorization": f"Chief-Device {school.token}", "Content-Type": "application/json"})
        streamed = conn.getresponse().read().decode()
        conn.close()
        self.assertIn("done", streamed)
        self.assertNotIn("Test Event A", streamed)

    def test_stream_endpoint_applies_the_same_rules(self):
        _, issued = self.make_device(device_profile="partner", display_name="phone")
        too_long = self.ask(issued.token, "Chief-Device", {"question": "hi", "session_id": "z" * 30}, path="/v1/ask/stream")
        self.assertEqual(too_long[0], 400)
        self.assertEqual(self.sessions(), [])


if __name__ == "__main__":
    unittest.main()
