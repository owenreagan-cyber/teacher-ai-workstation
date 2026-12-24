"""commute.eta: Apple Maps and Google Maps, the active windows, the daily limit, privacy, config."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
from support import StateDirTest, make_ctx  # noqa: E402

from cos import egress  # noqa: E402
from cos.config import DEFAULT_PLACES, ConfigError, Place, config_from, write_config_value  # noqa: E402
from cos.tools import CmdResult  # noqa: E402
from cos.tools import commute  # noqa: E402

NY = ZoneInfo("America/New_York")
PLACES = {k: Place(k, v["name"], v["latitude"], v["longitude"]) for k, v in DEFAULT_PLACES.items()}
MON_7AM = datetime(2026, 10, 5, 7, 0, tzinfo=NY)    # a Monday
MON_4PM = datetime(2026, 10, 5, 16, 0, tzinfo=NY)
MON_NOON_ISH = datetime(2026, 10, 5, 11, 59, tzinfo=NY)
MON_11AM = datetime(2026, 10, 5, 10, 30, tzinfo=NY)
SAT_7AM = datetime(2026, 10, 3, 7, 0, tzinfo=NY)
KEY = "AIza-test-key-do-not-leak"


def google_body(duration="1680s", static="1500s", meters=27000):
    return json.dumps({"routes": [{"duration": duration, "staticDuration": static, "distanceMeters": meters}]}).encode()


class Fakes:
    """A fake clock, Keychain, Google endpoint and Apple helper, recording every call."""

    def __init__(self, now, key=KEY, google=None, apple=None, helper_exists=True):
        self.now, self.key, self.google, self.apple = now, key, google, apple
        self.http_calls, self.run_calls = [], []
        self.helper_exists = helper_exists

    def run(self, argv, timeout, cwd=None):
        self.run_calls.append(argv)
        if argv[0] == commute.SECURITY:
            return CmdResult(0, self.key + "\n") if self.key else CmdResult(44, "")
        if self.apple is None:
            raise AssertionError("unexpected helper call")
        return CmdResult(0, self.apple)

    def http(self, method, url, *, body=None, headers=None, timeout=30, audit=None):
        self.http_calls.append({"method": method, "url": url, "body": body, "headers": headers})
        if isinstance(self.google, Exception):
            raise self.google
        return self.google


class CommuteTests(StateDirTest):
    def ctx(self, fakes, **cfg):
        base = dict(commute_provider="google", commute_arrive_by="07:30", places=PLACES)
        base.update(cfg)
        ctx = make_ctx(self.config(**base))
        ctx.clock = lambda: fakes.now
        ctx.run = fakes.run
        ctx.http = fakes.http
        return ctx

    def eta(self, fakes, **cfg):
        return commute.eta(self.ctx(fakes, **cfg), {})

    # ---- Google Maps
    def test_google_morning_trip_with_traffic_and_leave_by(self):
        f = Fakes(MON_7AM, google=google_body())
        r = self.eta(f)
        self.assertEqual((r["minutes"], r["typical_minutes"], r["delay_minutes"], r["distance_miles"]), (28, 25, 3, 16.8))
        self.assertEqual((r["source"], r["from"], r["to"], r["outbound"]), ("Google Maps", "Sims, NC", "Clayton, NC", True))
        self.assertEqual((r["leave_by"], r["arrive_by"]), ("7:02 AM", "7:30 AM"))
        call = f.http_calls[0]
        self.assertEqual((call["method"], call["url"]), ("POST", commute.GOOGLE_URL))

    def test_google_sends_only_rounded_coordinates_and_the_key_stays_in_a_header(self):
        f = Fakes(MON_7AM, google=google_body())
        self.eta(f)
        call = f.http_calls[0]
        body = json.loads(call["body"])
        sent = json.dumps(body)
        self.assertIn("35.76", sent)
        self.assertNotIn("Sims", sent)
        self.assertNotIn("Clayton", sent)
        for part in ("origin", "destination"):
            ll = body[part]["location"]["latLng"]
            for v in ll.values():
                self.assertEqual(v, round(v, 3))
        self.assertEqual(call["headers"]["X-Goog-Api-Key"], KEY)
        self.assertNotIn(KEY, call["url"])
        self.assertNotIn(KEY, sent)

    def test_exact_home_coordinates_are_rounded_before_they_leave_the_mac(self):
        exact = {"home": Place("home", "Sims, NC", 35.7612345678, -78.0612345678),
                 "work": Place("work", "Clayton, NC", 35.6512345678, -78.4612345678)}
        f = Fakes(MON_7AM, google=google_body())
        commute.eta(self.ctx(f, places=exact), {})
        body = json.loads(f.http_calls[0]["body"])
        self.assertEqual(body["origin"]["location"]["latLng"], {"latitude": 35.761, "longitude": -78.061})
        self.assertEqual(body["destination"]["location"]["latLng"], {"latitude": 35.651, "longitude": -78.461})
        self.assertNotIn("2345678", json.dumps(body))
        # Apple Maps gets the same rounding
        self.state.mkdir(parents=True, exist_ok=True)
        helper = Path(self.state) / "h2"
        helper.write_text("x")
        old = commute.HELPER
        commute.HELPER = helper
        try:
            a = Fakes(MON_7AM, apple=json.dumps({"ok": True, "travel_s": 600}))
            commute.eta(self.ctx(a, commute_provider="apple", places=exact), {})
        finally:
            commute.HELPER = old
        self.assertEqual(a.run_calls[-1][1:], ["--from", "35.761,-78.061", "--to", "35.651,-78.461"])

    def test_the_key_never_appears_in_results_or_errors(self):
        for g in (google_body(), egress.EgressError("HTTP 403 from routes.googleapis.com", status=403, body=KEY.encode()),
                  b"not json"):
            f = Fakes(MON_7AM, google=g)
            self.assertNotIn(KEY, json.dumps(self.eta(f)))

    def test_google_without_a_key_says_how_to_add_it(self):
        r = self.eta(Fakes(MON_7AM, key=None, google=google_body()))
        self.assertIn("chief-maps-google", r["error"])
        self.assertIn("Keychain", r["error"])

    def test_google_errors_are_plain_words(self):
        r = self.eta(Fakes(MON_7AM, google=egress.EgressError("HTTP 403 from routes.googleapis.com", status=403)))
        self.assertIn("Routes API", r["error"])
        r = self.eta(Fakes(MON_7AM, google=egress.EgressError("HTTP 429 from routes.googleapis.com", status=429)))
        self.assertIn("rate limited", r["error"])
        r = self.eta(Fakes(MON_7AM, google=json.dumps({"routes": []}).encode()))
        self.assertIn("no route", r["error"])
        r = self.eta(Fakes(MON_7AM, google=google_body(duration="soon")))
        self.assertIn("no drive time", r["error"])

    # ---- direction, windows, leave-by
    def test_afternoon_trip_goes_home_and_has_no_leave_by(self):
        f = Fakes(MON_4PM, google=google_body())
        r = self.eta(f)
        self.assertEqual((r["from"], r["to"], r["outbound"], r["leave_by"]), ("Clayton, NC", "Sims, NC", False, None))
        body = json.loads(f.http_calls[0]["body"])
        self.assertEqual(body["origin"]["location"]["latLng"]["latitude"], 35.65)

    def test_outside_the_windows_and_on_weekends_nothing_is_requested(self):
        for now in (SAT_7AM, datetime(2026, 10, 5, 12, 30, tzinfo=NY), datetime(2026, 10, 5, 3, 0, tzinfo=NY),
                    datetime(2026, 10, 5, 22, 0, tzinfo=NY)):
            f = Fakes(now, google=google_body())
            r = self.eta(f)
            self.assertIs(r["active"], False, now)
            self.assertTrue(r["note"])
            self.assertEqual(f.http_calls, [], now)
            self.assertEqual([c for c in f.run_calls if c[0] != commute.SECURITY], [])

    def test_window_edges(self):
        for (h, m), expect in (((4, 59), False), ((5, 0), True), ((9, 30), True), ((9, 31), False),
                               ((13, 59), False), ((14, 0), True), ((18, 30), True), ((18, 31), False)):
            active, _, _ = commute.window_state(datetime(2026, 10, 5, h, m, tzinfo=NY))
            self.assertIs(active, expect, (h, m))

    def test_leave_by_is_absent_when_arrival_time_has_passed_or_is_not_set(self):
        r = self.eta(Fakes(datetime(2026, 10, 5, 7, 45, tzinfo=NY), google=google_body()))
        self.assertIsNone(r["leave_by"])
        self.assertEqual(r["arrive_by"], "7:30 AM")
        r = self.eta(Fakes(MON_7AM, google=google_body()), commute_arrive_by=None)
        self.assertEqual((r["leave_by"], r["arrive_by"]), (None, None))

    # ---- cache and the daily limit
    def test_results_are_kept_for_ten_minutes(self):
        f = Fakes(MON_7AM, google=google_body())
        ctx = self.ctx(f)
        self.assertIs(commute.eta(ctx, {})["cached"], False)
        f.now = MON_7AM.replace(minute=9)
        self.assertIs(commute.eta(ctx, {})["cached"], True)
        self.assertEqual(len(f.http_calls), 1)
        f.now = MON_7AM.replace(minute=11)
        self.assertIs(commute.eta(ctx, {})["cached"], False)
        self.assertEqual(len(f.http_calls), 2)

    def test_google_stops_at_the_daily_limit_and_resets_tomorrow(self):
        f = Fakes(MON_7AM, google=google_body())
        ctx = self.ctx(f, commute_daily_limit=2)
        for minute in (0, 20, 40):
            f.now = MON_7AM.replace(minute=minute)
            r = commute.eta(ctx, {})
        self.assertIn("daily limit", r["error"])
        self.assertEqual(len(f.http_calls), 2)
        f.now = datetime(2026, 10, 6, 7, 0, tzinfo=NY)
        self.assertNotIn("error", commute.eta(ctx, {}))

    def test_a_failed_request_does_not_use_up_the_limit(self):
        f = Fakes(MON_7AM, google=egress.EgressError("HTTP 500", status=500))
        ctx = self.ctx(f, commute_daily_limit=1)
        self.assertIn("error", commute.eta(ctx, {}))
        f.google = google_body()
        self.assertNotIn("error", commute.eta(ctx, {}))

    # ---- Apple Maps
    def test_apple_uses_the_helper_with_fixed_arguments(self):
        self.state.mkdir(parents=True, exist_ok=True)
        helper = Path(self.state) / "chief-maps-eta"
        helper.write_text("#!/bin/sh\n")
        f = Fakes(MON_7AM, apple=json.dumps({"ok": True, "travel_s": 1500, "distance_m": 27000}))
        ctx = self.ctx(f, commute_provider="apple")
        old = commute.HELPER
        commute.HELPER = helper
        try:
            r = commute.eta(ctx, {})
        finally:
            commute.HELPER = old
        self.assertEqual((r["minutes"], r["source"], r["typical_minutes"], r["delay_minutes"]), (25, "Apple Maps", None, None))
        self.assertEqual((r["leave_by"], r["arrive_by"]), ("7:05 AM", "7:30 AM"))
        argv = f.run_calls[-1]
        self.assertEqual(argv, [str(helper), "--from", "35.76,-78.06", "--to", "35.65,-78.46"])
        self.assertEqual(f.http_calls, [], "Apple Maps makes no request from Python")

    def test_apple_helper_problems_are_plain_words(self):
        f = Fakes(MON_7AM, apple="{}")
        r = commute.eta(self.ctx(f, commute_provider="apple"), {})
        self.assertIn("helper not built", r["error"])
        self.state.mkdir(parents=True, exist_ok=True)
        helper = Path(self.state) / "h"
        helper.write_text("x")
        old = commute.HELPER
        commute.HELPER = helper
        try:
            for out, want in ((json.dumps({"ok": False, "error": "no route"}), "no route"), ("garbage", "nothing readable"),
                              (json.dumps({"ok": True, "travel_s": -5}), "no drive time")):
                r = commute.eta(self.ctx(Fakes(MON_7AM, apple=out), commute_provider="apple"), {})
                self.assertIn(want, r["error"])
        finally:
            commute.HELPER = old

    def test_provider_off_is_a_clear_setup_message_and_does_nothing(self):
        f = Fakes(MON_7AM, google=google_body())
        r = self.eta(f, commute_provider="off")
        self.assertIn("commute is off", r["error"])
        self.assertEqual((f.http_calls, f.run_calls), ([], []))

    def test_the_tool_is_read_only_and_takes_no_arguments(self):
        tool = commute.tools(self.ctx(Fakes(MON_7AM)))[0]
        self.assertEqual((tool.name, tool.side_effect, tool.data_class), ("commute.eta", "none", "P2"))
        self.assertEqual(tool.parameters["properties"], {})


class CommuteConfigTests(StateDirTest):
    def cfg(self, **over):
        return config_from(over, self.state)

    def test_defaults_are_off_and_home_to_work(self):
        c = self.cfg()
        self.assertEqual((c.commute_provider, c.commute_from, c.commute_to, c.commute_arrive_by, c.commute_daily_limit),
                         ("off", "home", "work", None, 40))

    def test_valid_values(self):
        c = self.cfg(commute_provider="google", commute_arrive_by="07:30", commute_daily_limit=10)
        self.assertEqual((c.commute_provider, c.commute_arrive_by, c.commute_daily_limit), ("google", "07:30", 10))

    def test_bad_values_are_refused_with_plain_words(self):
        for over, text in (({"commute_provider": "bing"}, "off"), ({"commute_provider": True}, "off"),
                           ({"commute_arrive_by": "7:30"}, "24-hour"), ({"commute_arrive_by": "25:00"}, "24-hour"),
                           ({"commute_arrive_by": 730}, "24-hour"), ({"commute_daily_limit": -1}, "0 to 500"),
                           ({"commute_daily_limit": 501}, "0 to 500"), ({"commute_daily_limit": True}, "0 to 500"),
                           ({"commute_from": "Home!"}, "key of a place"), ({"commute_to": "home"}, "two different"),
                           ({"commute_provider": "apple", "commute_to": "nowhere"}, "not one of your places")):
            with self.assertRaises(ConfigError, msg=over) as cm:
                self.cfg(**over)
            self.assertIn(text, str(cm.exception), over)

    def test_set_through_config_writes_only_known_keys(self):
        write_config_value("commute_provider", "apple", self.state)
        write_config_value("commute_arrive_by", "07:30", self.state)
        written = json.loads((self.state / "config.json").read_text())
        self.assertEqual(written, {"commute_provider": "apple", "commute_arrive_by": "07:30"})
        with self.assertRaises(ConfigError):
            write_config_value("commute_provider", "bing", self.state)


SWIFT = Path(__file__).resolve().parents[2] / "cos" / "helpers" / "maps-eta" / "Sources" / "maps-eta" / "main.swift"


class MapsHelperSourceTests(unittest.TestCase):
    """The Apple Maps helper cannot be built here (no Swift on this machine), so its source is held to
    what it promises: two coordinates in, one JSON line out, nothing else."""

    def code(self):
        import re
        text = SWIFT.read_text(encoding="utf-8")
        return re.sub(r"//.*", "", text)

    def test_it_imports_only_foundation_and_mapkit(self):
        imports = sorted(line.split()[1] for line in self.code().splitlines() if line.startswith("import "))
        self.assertEqual(imports, ["Foundation", "MapKit"])

    def test_it_touches_no_files_starts_no_programs_and_makes_no_other_requests(self):
        code = self.code()
        for banned in ("FileManager", "FileHandle", "Process(", "NSTask", "URLSession", "URLRequest", "write(to",
                       "contentsOf", "UserDefaults", "CommandLine.arguments[", "getenv", "ProcessInfo", "system(",
                       "popen", "dlopen", "NSAppleScript", "Keychain", "SecItem"):
            self.assertNotIn(banned, code, banned)

    def test_it_accepts_exactly_two_coordinates_and_nothing_else(self):
        code = self.code()
        self.assertIn('args.count == 4, args[0] == "--from", args[2] == "--to"', code)
        self.assertIn("(-90.0...90.0).contains(lat), (-180.0...180.0).contains(lon)", code)

    def test_it_prints_one_json_line_and_never_the_coordinates(self):
        code = self.code()
        self.assertEqual(code.count("print("), 1)
        self.assertNotIn("\\(from", code)
        self.assertNotIn("\\(to", code)
        self.assertNotIn("\\(args", code)

    def test_it_gives_up_after_fifteen_seconds(self):
        self.assertIn("addingTimeInterval(15)", self.code())


class CommuteEgressTests(unittest.TestCase):
    def test_google_routes_is_allowed_and_nothing_near_it_is(self):
        self.assertEqual(egress.check_url(commute.GOOGLE_URL), ("https", "routes.googleapis.com", 443))
        for bad in ("http://routes.googleapis.com/x", "https://maps.googleapis.com/x", "https://routes.googleapis.com:8443/x",
                    "https://routes.googleapis.com.evil.example/x", "https://user:pw@routes.googleapis.com/x"):
            with self.assertRaises(egress.EgressDenied, msg=bad):
                egress.check_url(bad)


if __name__ == "__main__":
    unittest.main()
