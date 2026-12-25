"""mail.unread: off by default, fixed read-only script, headers only, names without addresses."""
from __future__ import annotations

import json
import types
import unittest
from datetime import datetime, timedelta, timezone

from support import FIXED_NOW, StateDirTest, make_ctx

from cos.tools import CmdResult, build_registry, mail

NOW = FIXED_NOW


def iso(delta_hours: float) -> str:
    return (NOW - timedelta(hours=delta_hours)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def item(sender, subject, hours_ago, flagged=False):
    return {"sender": sender, "subject": subject, "received": iso(hours_ago), "flagged": flagged}


class Runner:
    def __init__(self, stdout="", returncode=0, stderr="", raises=None):
        self.stdout, self.returncode, self.stderr, self.raises, self.calls = stdout, returncode, stderr, raises, []

    def __call__(self, argv, timeout, cwd=None):
        self.calls.append(list(argv))
        if self.raises:
            raise self.raises
        return CmdResult(self.returncode, self.stdout, self.stderr)


def payload(*items, status="ok"):
    return json.dumps({"status": status, "items": list(items)})


class MailTests(StateDirTest):
    def read(self, runner, enabled=True):
        return mail.unread(make_ctx(self.config(mail_enabled=enabled), run=runner), {})

    def test_off_by_default_and_never_runs_anything(self):
        runner = Runner(payload())
        out = self.read(runner, enabled=False)
        self.assertIn("mail is off", out["error"])
        self.assertEqual(runner.calls, [])

    def test_reads_with_one_fixed_osascript_call(self):
        runner = Runner(payload(item("A <a@x.test>", "Hi", 1)))
        self.read(runner)
        self.assertEqual(len(runner.calls), 1)
        argv = runner.calls[0]
        self.assertEqual(argv[:3], ["/usr/bin/osascript", "-l", "JavaScript"])
        self.assertEqual(argv[3], "-e")
        self.assertEqual(argv[4], mail.SCRIPT)

    def test_script_reads_headers_only_and_never_launches_mail(self):
        s = mail.SCRIPT
        for field in (".sender()", ".subject()", ".dateReceived()", ".flaggedStatus()"):
            self.assertIn(field, s)
        for forbidden in ("content()", ".source()", "attachments", "emailAddress", "send(", "delete", "move(", "readStatus = ", "make("):
            self.assertNotIn(forbidden, s)
        self.assertIn("mail.running()", s)

    def test_senders_lose_their_address_and_subjects_are_clipped(self):
        out = self.read(Runner(payload(
            item('"Jane Parent" <jane@example.test>', "x" * 300, 2),
            item("bare@example.test", "  spaced   out  ", 3),
            item("Plain Name", "", 4))))
        names = [m["sender"] for m in out["items"]]
        self.assertEqual(names, ["Jane Parent", "(sender)", "Plain Name"])
        tidy = self.read(Runner(payload(item('"Evil\nName\t" <x@y.test>', "s", 1))))
        self.assertEqual(tidy["items"][0]["sender"], "Evil Name")
        self.assertEqual(len(out["items"][0]["subject"]), mail.SUBJECT_CAP)
        self.assertEqual(out["items"][1]["subject"], "spaced out")
        self.assertEqual(out["items"][2]["subject"], "(no subject)")
        self.assertNotIn("@", json.dumps(out))

    def test_flagged_first_then_newest_capped_and_counted(self):
        items = [item(f"S{i} <s{i}@x.test>", f"m{i}", i + 1) for i in range(12)]
        items.append(item("Flag <f@x.test>", "flagged one", 40, flagged=True))
        out = self.read(Runner(payload(*items)))
        self.assertEqual(out["unread_count"], 13)
        self.assertEqual(out["flagged_count"], 1)
        self.assertEqual(len(out["items"]), mail.MAX_ITEMS)
        self.assertEqual(out["items"][0]["subject"], "flagged one")
        self.assertEqual(out["items"][1]["subject"], "m0")

    def test_old_and_future_messages_are_left_out(self):
        out = self.read(Runner(payload(item("Old <o@x.test>", "old", 80), item("Soon <s@x.test>", "future", -30), item("Ok <k@x.test>", "ok", 5))))
        self.assertEqual([m["subject"] for m in out["items"]], ["ok"])

    def test_hidden_characters_never_reach_a_result(self):
        evil = "Re:\x1b[2J\x07 \u202eevil\u200b text\x00"
        out = self.read(Runner(payload(item("Mal\u202elory <m@x.test>", evil, 1))))
        for field in (out["items"][0]["sender"], out["items"][0]["subject"]):
            self.assertEqual([c for c in field if ord(c) < 32 or 0x7f <= ord(c) <= 0x9f or c in "\u202e\u200b"], [])
        self.assertEqual(out["items"][0]["subject"], "Re: [2J evil text")
        sneaky = self.read(Runner(payload(item("A <a@x.test>", "hi\u061c\u2060\U000e0041\ufe0f there", 1))))
        self.assertEqual(sneaky["items"][0]["subject"], "hi there")

    def test_one_line_says_100_plus_when_capped(self):
        self.assertEqual(mail.one_line({"unread_count": 100, "flagged_count": 0, "capped": True}), "100+ unread in the last 2 days")

    def test_window_is_48_hours_with_a_small_clock_skew(self):
        out = self.read(Runner(payload(item("A <a@x.test>", "inside", 48.05), item("B <b@x.test>", "outside", 48.2))))
        self.assertEqual([m["subject"] for m in out["items"]], ["inside"])

    def test_a_flooded_inbox_is_capped_in_the_script_and_reported(self):
        self.assertIn(f"out.length < {mail.SCRIPT_CAP}", mail.SCRIPT)
        out = self.read(Runner(payload(*[item(f"S{i} <s@x.test>", f"m{i}", 1) for i in range(mail.SCRIPT_CAP)])))
        self.assertTrue(out["capped"])

    def test_programming_and_fixture_errors_are_not_swallowed(self):
        with self.assertRaises(TypeError):
            self.read(Runner(raises=TypeError("bug")))

    def test_not_running_denied_and_garbage_are_clear_errors(self):
        self.assertIn("not open", self.read(Runner(payload(status="not_running")))["error"])
        denied = self.read(Runner("", 1, "execution error: Not authorized to send Apple events to Mail. (-1743) SECRET TEXT"))
        self.assertIn("Automation", denied["error"])
        self.assertNotIn("SECRET", denied["error"])
        self.assertEqual(self.read(Runner("", 1, "boom"))["error"], "Mail could not be read")
        self.assertIn("unexpected", self.read(Runner("not json"))["error"])
        self.assertIn("unexpected", self.read(Runner('{"status": "ok"}'))["error"])
        self.assertIn("OSError", self.read(Runner(raises=OSError("x")))["error"])

    def test_registered_read_only_and_local_only(self):
        tool = {t.name: t for t in mail.tools(make_ctx(self.config()))}["mail.unread"]
        self.assertEqual((tool.side_effect, tool.data_class), ("none", "P0"))

    def test_one_line(self):
        self.assertEqual(mail.one_line({"unread_count": 0}), "No unread mail in the last 2 days")
        self.assertEqual(mail.one_line({"unread_count": 5, "flagged_count": 2}), "5 unread in the last 2 days, 2 flagged")


class MailCannotReachTheWebTests(StateDirTest):
    """Mail headers can name students and parents. The model sees them (locally) when it answers, but
    every tool that can send text to the internet is closed to the model, so a header can never be
    turned into a search query or a web address. This is the real guarantee behind "local only"."""

    def test_egress_tools_are_never_offered_to_or_callable_by_the_model(self):
        from cos import agent
        from cos.policy import KillSwitch, PolicyGate
        reg = build_registry(make_ctx(self.config(mail_enabled=True)))
        egress_tools = [t for t in reg.all() if t.name.startswith("web.")]
        self.assertEqual(sorted(t.name for t in egress_tools), ["web.fetch", "web.search"])
        for t in egress_tools:
            self.assertTrue(t.fast_path_only, t.name)
        offered = {t.name for t in agent.select_tools("search the web for my unread email from the parent", reg)}
        self.assertNotIn("web.search", offered)
        self.assertNotIn("web.fetch", offered)
        gate = PolicyGate(reg, KillSwitch(self.state))
        for name, args in (("web.search", {"query": "Jane Parent", "query_source": "typed"}),
                           ("web.fetch", {"url": "https://example.test/", "url_source": "typed"})):
            self.assertFalse(gate.decide(name, args, subject="tool_call").allowed, name)


class MailConfigTests(StateDirTest):
    def test_defaults_off_and_must_be_a_boolean(self):
        from cos.config import ConfigError, SETTABLE, config_from, config_values
        self.assertFalse(self.config().mail_enabled)
        self.assertTrue(config_from({"mail_enabled": True}, self.state).mail_enabled)
        for bad in ("yes", 1, None):
            with self.assertRaises(ConfigError):
                config_from({"mail_enabled": bad}, self.state)
        self.assertIn("mail_enabled", SETTABLE)
        self.assertIs(config_values(self.config(mail_enabled=True))["mail_enabled"], True)


class MailFixtureAndHomeTests(StateDirTest):
    def test_fixture_mail_reads_through_the_same_normalizer_when_enabled(self):
        from pathlib import Path
        from cos import fixture
        fixtures = Path(__file__).resolve().parents[2] / "evals" / "fixtures" / "default"
        clock = datetime.fromisoformat("2026-10-01T14:30:00-04:00")
        for enabled, expect_error in ((False, True), (True, False)):
            ctx = make_ctx(self.config(mail_enabled=enabled), clock=clock)
            tool = {t.name: t for t in mail.tools(ctx)}["mail.unread"]
            out = fixture._reader(tool, ctx, fixtures)({})
            self.assertEqual("error" in out, expect_error)
        self.assertEqual((out["unread_count"], out["flagged_count"]), (3, 1))
        self.assertEqual(out["items"][0]["subject"], "Fire drill schedule")  # flagged first
        self.assertNotIn("@", json.dumps(out).replace("(sender)", ""))

    def test_home_mail_section_carries_only_the_known_fields(self):
        from cos import home
        got = home.mail_data({"unread_count": 2, "items": [], "secret": "x", "flagged_count": 0,
                              "window_hours": 48, "as_of": "9:00 AM"})
        self.assertEqual(sorted(got), ["as_of", "capped", "enabled", "flagged_count", "items", "unread_count", "window_hours"])
        self.assertIs(got["enabled"], True)

    def test_mail_off_is_a_normal_state_not_an_unavailable_card(self):
        from cos import cli, home
        rt = types.SimpleNamespace(config=self.config(mail_enabled=False), registry=None, gate=None, ctx=None)
        source = {s.name: s for s in home.default_sources(rt)}["mail"]
        self.assertEqual(source.fetch(), {"enabled": False})
        self.assertIn("mail", home.SECTIONS)


if __name__ == "__main__":
    unittest.main()
