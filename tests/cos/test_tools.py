"""Every M1 tool against mocked command and API output (synthetic fixtures)."""
from __future__ import annotations

from unittest import mock
import urllib.parse

import json
import os
import stat
import subprocess
from datetime import timedelta
from pathlib import Path

from support import (FIXED_NOW, FakeHttp, FakeOpenRunner, FakeRunner, StateDirTest,
                     fake_helper_app, fixture, make_ctx)

from cos.config import ensure_state_dir
from cos.tools import CmdResult, build_registry
from cos.tools import calendar, mac_status, reminders, status_scripts, storage, time_tool, weather


class RegistryContentsTests(StateDirTest):
    def test_all_m1_tools_registered_read_only(self):
        reg = build_registry(make_ctx(self.config()))
        expected = {"time.now": "P2", "weather.today": "P2", "commute.eta": "P2", "mac.status": "P1", "storage.measure": "P1", "mail.unread": "P0",
                    "calendar.today": "P1", "reminders.due": "P1", "status.daily": "P1",
                    "status.next_action": "P1", "status.local_llm": "P1", "web.search": "P2",
                    "web.fetch": "P2"}
        self.assertEqual({t.name: t.data_class for t in reg.all()}, expected)
        self.assertTrue(all(t.side_effect == "none" for t in reg.all()))
        self.assertTrue(all(t.timeout_s > 0 for t in reg.all()))


class TimeToolTests(StateDirTest):
    def test_now(self):
        info = time_tool.now_info(make_ctx(self.config()), {})
        self.assertEqual(info["date"], "2026-10-01")
        self.assertEqual(info["weekday"], "Thursday")
        self.assertEqual(info["time"], "7:30 AM")
        self.assertEqual(info["display"], "Thursday, October 1, 2026")

    def test_days_until_and_school_days(self):
        info = time_tool.now_info(make_ctx(self.config()), {"days_until": "2026-10-12"})
        self.assertEqual(info["days_until"]["days"], 11)
        self.assertEqual(info["days_until"]["weekday"], "Monday")
        self.assertEqual(info["days_until"]["school_days"], 7)  # Fri, Mon-Fri, Mon

    def test_bad_date(self):
        self.assertIn("error", time_tool.now_info(make_ctx(self.config()), {"days_until": "soon"}))


class WeatherParseTests(StateDirTest):
    def test_partial_or_odd_responses_degrade_without_errors(self):
        out = weather.parse({"current": {"temperature_2m": 50, "is_day": 0},
                             "daily": {"time": ["2026-10-01"], "temperature_2m_max": [60]}})
        self.assertEqual((out["now_f"], out["is_day"], out["tomorrow"], len(out["daily"])), (50, False, None, 1))
        self.assertEqual(out["hourly"], [])
        self.assertIn("through Thursday, 2026-10-01 (1 days)", out["forecast_note"])
        empty = weather.parse({})
        self.assertEqual((empty["daily"], empty["hourly"], empty["sunrise"]), ([], [], None))
        self.assertEqual(empty["forecast_note"], "No daily forecast available.")
        odd = weather.parse({"daily": {"time": ["not a date", "2026-10-02"], "temperature_2m_max": [True, 70]},
                             "hourly": {"time": ["bad"], "temperature_2m": [1]}})
        self.assertEqual([d["date"] for d in odd["daily"]], ["2026-10-02"])
        self.assertEqual(odd["hourly"], [])


class WeatherToolTests(StateDirTest):
    def test_unconfigured_location_reports_how_to_fix(self):
        out = weather.today(make_ctx(self.config()), {})
        self.assertIn("latitude and longitude", out["error"])

    def test_fetch_parse_and_round_coordinates(self):
        http = FakeHttp([fixture("open-meteo.json").encode()])
        out = weather.today(make_ctx(self.config(latitude=35.78712, longitude=-78.64431), http=http), {})
        flat = {k: out[k] for k in ("now_f", "feels_like_f", "conditions", "wind_mph", "high_f", "low_f",
                                    "rain_chance_pct", "day_conditions", "cached", "as_of")}
        self.assertEqual(flat, {"now_f": 61, "feels_like_f": 60, "conditions": "partly cloudy",
                                "wind_mph": 5, "high_f": 75, "low_f": 55, "rain_chance_pct": 10,
                                "day_conditions": "overcast", "cached": False, "as_of": "7:30 AM"})
        self.assertEqual((out["is_day"], out["sunrise"], out["sunset"]), (True, "7:13 AM", "6:58 PM"))
        self.assertEqual(out["tomorrow"], {"date": "2026-10-02", "weekday": "Friday", "high_f": 66, "low_f": 48,
                                           "rain_chance_pct": 60, "conditions": "light rain"})
        self.assertEqual([d["label"] for d in out["daily"]],
                         ["today", "tomorrow", "Saturday", "Sunday", "Monday", "Tuesday", "Wednesday"])
        self.assertEqual(out["daily"][0]["high_f"], out["high_f"])
        self.assertEqual(len(out["hourly"]), 12)
        self.assertEqual(out["hourly"][0]["time"], "7 AM")  # starts at the current hour, skips earlier ones
        self.assertIn("through Wednesday, 2026-10-07", out["forecast_note"])
        self.assertIn("no forecast beyond", out["forecast_note"])
        url = http.calls[0]["url"]
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.assertEqual((query["forecast_days"], query["forecast_hours"]), (["7"], ["12"]))
        self.assertIn("is_day", query["current"][0])
        self.assertIn("sunrise,sunset", query["daily"][0])
        self.assertEqual(query["hourly"], ["temperature_2m,precipitation_probability,weather_code,is_day"])
        self.assertTrue(url.startswith("https://api.open-meteo.com/v1/forecast?"))
        self.assertIn("latitude=35.79", url)
        self.assertIn("longitude=-78.64", url)
        self.assertNotIn("35.787", url)

    def test_cache_for_30_minutes(self):
        cfg = self.config(latitude=35.78, longitude=-78.64)
        ensure_state_dir(self.state)
        http = FakeHttp([fixture("open-meteo.json").encode(), fixture("open-meteo.json").encode()])
        weather.today(make_ctx(cfg, http=http), {})
        cached = weather.today(make_ctx(cfg, http=http, clock=FIXED_NOW + timedelta(minutes=29)), {})
        self.assertTrue(cached["cached"])
        self.assertEqual(len(http.calls), 1)
        fresh = weather.today(make_ctx(cfg, http=http, clock=FIXED_NOW + timedelta(minutes=31)), {})
        self.assertFalse(fresh["cached"])
        self.assertEqual(len(http.calls), 2)
        cache_file = self.state / "cache" / "weather-home.json"  # one cache file per place
        self.assertEqual(stat.S_IMODE(os.stat(cache_file).st_mode), 0o600)

    def test_tool_routes_through_egress_allowlist_by_default(self):
        from cos import egress
        from cos.tools import ToolContext
        self.assertIs(ToolContext(config=self.config()).http, egress.request)


class MacStatusTests(StateDirTest):
    def runner(self, **overrides):
        table = {"batt": fixture("pmset-batt.txt"), "/usr/bin/memory_pressure": fixture("memory-pressure.txt"),
                 "/": fixture("df-k.txt"), "kern.boottime": fixture("boottime.txt")}
        table.update(overrides)
        return FakeRunner(table)

    def test_status_and_one_line(self):
        run = self.runner()
        ctx = make_ctx(self.config(), run=run, loaded_models=lambda: ["qwen3.6:35b"])
        s = mac_status.status(ctx, {})
        self.assertEqual(s["battery_pct"], 80)
        self.assertEqual(s["battery_state"], "AC attached")
        self.assertEqual(s["memory_free_pct"], 60)
        self.assertEqual(s["disk_free_gb"], 1128)
        self.assertEqual(s["uptime"], "2d 14h")
        self.assertEqual(mac_status.one_line(s),
                         "battery 80% (AC attached) · memory 60% free · disk 1128 GB free · up 2d 14h · Ollama: qwen3.6:35b")

    def test_never_lists_processes(self):
        run = self.runner()
        mac_status.status(make_ctx(self.config(), run=run), {})
        for argv, _, _ in run.calls:
            self.assertNotIn("ps", Path(argv[0]).name)
            self.assertTrue(argv[0].startswith("/"), "fixed absolute argv only")

    def test_one_failed_probe_keeps_the_rest(self):
        run = self.runner(**{"/": subprocess.TimeoutExpired("df", 5)})
        ctx = make_ctx(self.config(), run=run, loaded_models=lambda: (_ for _ in ()).throw(OSError()))
        s = mac_status.status(ctx, {})
        self.assertEqual(s["df_error"], "TimeoutExpired")
        self.assertEqual(s["battery_pct"], 80)
        self.assertIn("unavailable", s["ollama_loaded"])

    def test_desktop_mac_without_battery(self):
        self.assertEqual(mac_status.parse_battery("Now drawing from 'AC Power'\n"), {"battery": "unknown"})


DF_DATA = "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/disk3s5 {total} {used} {avail} 50% /System/Volumes/Data\n"
GB = 1024 * 1024


class StorageMeasureTests(StateDirTest):
    def runner(self, free_gb: float, total_gb: int = 1000, swap="total = 2048.00M  used = 1024.50M  free = 1023.50M  (encrypted)\n", **extra):
        avail = int(free_gb * GB)
        table = {"/System/Volumes/Data": DF_DATA.format(total=total_gb * GB, used=total_gb * GB - avail, avail=avail),
                 "vm.swapusage": swap, "/usr/bin/memory_pressure": fixture("memory-pressure.txt")}
        table.update(extra)
        return FakeRunner(table)

    def measure(self, free_gb, **kw):
        return storage.measure(make_ctx(self.config(), run=self.runner(free_gb, **kw)), {})

    def test_levels_at_the_thresholds(self):
        for free_gb, level in ((400, "ok"), (150, "ok"), (149, "amber"), (80, "amber"), (79, "red"),
                               (20, "red"), (19, "critical"), (1, "critical")):
            self.assertEqual(self.measure(free_gb)["level"], level, free_gb)

    def test_reading_fields(self):
        m = self.measure(100)
        self.assertEqual((m["disk_total_gb"], m["disk_free_gb"], m["disk_free_pct"]), (1000, 100.0, 10.0))
        self.assertEqual(m["swap_used_gb"], 1.0)
        self.assertEqual(m["memory_free_pct"], 60)
        self.assertFalse(m["swap_high"])
        self.assertIn("level amber", storage.one_line(m))

    def test_high_swap_is_flagged_in_gigabytes(self):
        self.assertTrue(self.measure(400, swap="total = 20480.00M  used = 9216.00M  free = 11264.00M  (encrypted)\n")["swap_high"])
        self.assertTrue(self.measure(400, swap="total = 20.00G  used = 12.00G  free = 8.00G  (encrypted)\n")["swap_high"])

    def test_level_uses_the_unrounded_free_percentage(self):
        # 1.96% free rounds to 2.0 for display but is still critical
        self.assertEqual(self.measure(19.6)["level"], "critical")
        self.assertEqual(self.measure(79.6)["level"], "red")
        self.assertEqual(self.measure(149.6)["level"], "amber")

    def test_garbage_readings_are_unknown_and_never_crash(self):
        for bad in (float("nan"), None, "10", True):
            self.assertEqual(storage.level_for(bad), "unknown", bad)
        m = storage.normalize({"disk_free_pct": "10", "swap_used_gb": None})
        self.assertEqual((m["level"], m["swap_high"]), ("unknown", False))
        self.assertEqual(storage.normalize("not a dict")["level"], "unknown")
        self.assertEqual(storage.one_line({"level": "amber"}), "storage unavailable")

    def test_a_failed_disk_probe_is_unknown_never_ok(self):
        run = self.runner(400, **{"/System/Volumes/Data": subprocess.TimeoutExpired("df", 5)})
        m = storage.measure(make_ctx(self.config(), run=run), {})
        self.assertEqual(m["level"], "unknown")
        self.assertEqual(m["df_error"], "TimeoutExpired")
        self.assertEqual(storage.one_line(m), "storage unavailable")

    def test_reads_the_data_volume_with_fixed_commands_only(self):
        run = self.runner(400)
        storage.measure(make_ctx(self.config(), run=run), {})
        argvs = [a for a, _, _ in run.calls]
        self.assertIn(["/bin/df", "-k", "/System/Volumes/Data"], argvs)
        for argv in argvs:
            self.assertTrue(argv[0].startswith("/"))
            self.assertNotIn(Path(argv[0]).name, ("du", "find", "ps", "rm", "mv"))

    def test_registered_read_only(self):
        tool = {t.name: t for t in storage.tools(make_ctx(self.config()))}["storage.measure"]
        self.assertEqual(tool.side_effect, "none")


class EventKitToolTests(StateDirTest):
    def setUp(self):
        super().setUp()
        ensure_state_dir(self.state)
        self.app = fake_helper_app(self.state)

    def ctx(self, table):
        self.runner = FakeOpenRunner(table)
        return make_ctx(self.config(), run=self.runner, eventkit_app=self.app)

    def test_calendar_today(self):
        out = calendar.today(self.ctx({("events", "--days", "1"): fixture("eventkit-events.json")}), {})
        self.assertEqual(out["count"], 3)
        titles = [(e["title"], e["start"]) for e in out["events"]]
        self.assertEqual(titles, [("Spirit Week", None), ("Planning block", "8:00 AM"),
                                  ("Staff meeting", "3:30 PM")])
        self.assertEqual(set(out["events"][1]), {"title", "all_day", "start", "end", "start_iso", "calendar"})

    def test_launched_through_launchservices_only(self):
        calendar.today(self.ctx({("events", "--days", "1"): fixture("eventkit-events.json")}), {})
        argv = self.runner.calls[0]
        self.assertEqual(argv[:8], ["/usr/bin/open", "-W", "-n", "-g", "-j",
                                    "--env", "COS_EVENTKIT_NO_PROMPT=1", "--stdout"])
        self.assertEqual(argv[argv.index("--args") - 1], str(self.app))
        self.assertNotIn(str(self.app / "Contents" / "MacOS" / "eventkit-reader"), argv)
        self.assertEqual(sorted((self.state / "eventkit").iterdir()), [], "temp output removed")

    def test_packaged_app_uses_the_copy_the_build_script_installs(self):
        # The packaged app's bundle never holds the helper; the build script installs a copy under the state folder.
        installed = self.state / "helpers"
        fake_helper_app(installed)
        runner = FakeOpenRunner({("events", "--days", "1"): fixture("eventkit-events.json")})
        ctx = make_ctx(self.config(), run=runner)  # no explicit eventkit_app, like the real app
        self.assertEqual(calendar.helper_app(ctx), installed / "ChiefOfStaffEventKitReader.app")
        self.assertEqual(calendar.today(ctx, {})["count"], 3)
        argv = runner.calls[0]
        self.assertEqual(argv[argv.index("--args") - 1], str(installed / "ChiefOfStaffEventKitReader.app"))

    def test_installed_copy_beats_the_project_build_when_both_exist(self):
        project_build = fake_helper_app(self.state / "project-build")
        installed = fake_helper_app(self.state / "helpers")
        ctx = make_ctx(self.config(), run=FakeOpenRunner({}))
        with mock.patch.object(calendar, "DEFAULT_APP", project_build):
            self.assertEqual(calendar.helper_app(ctx), installed)
            installed_exe = installed / "Contents" / "MacOS" / "eventkit-reader"
            installed_exe.unlink()  # a half-removed install falls back instead of launching it
            self.assertEqual(calendar.helper_app(ctx), project_build)

    def test_reminders_use_the_installed_copy_too(self):
        installed = fake_helper_app(self.state / "helpers")
        runner = FakeOpenRunner({("reminders", "--due-within-days", "1"): fixture("eventkit-reminders.json")})
        ctx = make_ctx(self.config(), run=runner)
        reminders.due(ctx, {})
        argv = runner.calls[0]
        self.assertEqual(argv[argv.index("--args") - 1], str(installed))

    def test_falls_back_to_the_project_build_and_an_explicit_app_wins(self):
        ctx = make_ctx(self.config(), run=FakeOpenRunner({}))
        self.assertEqual(calendar.helper_app(ctx), calendar.DEFAULT_APP)  # nothing installed yet
        fake_helper_app(self.state / "helpers")
        self.assertEqual(calendar.helper_app(make_ctx(self.config(), eventkit_app=self.app)), self.app)

    def test_nothing_installed_says_how_to_set_it_up(self):
        runner = FakeOpenRunner({})
        ctx = make_ctx(self.config(), run=runner)
        out = calendar.today(ctx, {})
        self.assertIn("cos-build-eventkit-helper.sh", out["error"])
        self.assertEqual(runner.calls, [], "nothing is launched when it is not set up")

    def test_every_launch_disables_prompting(self):
        table = {("events", "--days", "1"): fixture("eventkit-events.json"),
                 ("reminders", "--due-within-days", "1"): fixture("eventkit-reminders.json")}
        ctx = self.ctx(table)
        calendar.today(ctx, {})
        reminders.due(ctx, {})
        for argv in self.runner.calls:
            i = argv.index("--env")
            self.assertEqual(argv[i + 1], "COS_EVENTKIT_NO_PROMPT=1")
            self.assertLess(i, argv.index("--args"))

    def test_test_suite_cannot_reach_real_helper(self):
        self.assertFalse(calendar.DEFAULT_APP.exists())
        with self.assertRaises(AssertionError):
            subprocess.run(["/usr/bin/open", "-W", "--args", "status"])

    def test_reminders_due(self):
        out = reminders.due(self.ctx({("reminders", "--due-within-days", "1"): fixture("eventkit-reminders.json")}), {})
        self.assertEqual((out["count"], out["overdue"]), (3, 1))
        self.assertEqual([(r["title"], r["due"], r["overdue"]) for r in out["reminders"]],
                         [("Return library books", "Tue Sep 29", True),
                          ("Order printer toner", "today", False),
                          ("Copy math packets", "2:00 PM", False)])

    def test_access_denied_explains_live_check(self):
        out = calendar.today(self.ctx({("events", "--days", "1"): fixture("eventkit-denied.json")}), {})
        self.assertIn("EventKit access denied", out["error"])
        self.assertIn("cos-m1-live-checks", out["error"])
        self.assertIn("System Settings", out["error"])

    def test_undetermined_access_is_not_told_to_open_settings(self):
        data = json.dumps({"status": "not_determined", "message": "no answer yet"})
        out = calendar.today(self.ctx({("events", "--days", "1"): data}), {})
        self.assertIn("not_determined", out["error"])
        self.assertNotIn("System Settings", out["error"])
        self.assertIn("cos-m1-live-checks", out["error"])

    def test_restricted_access_is_not_told_to_open_settings(self):
        data = json.dumps({"status": "restricted", "message": "managed"})
        out = calendar.today(self.ctx({("events", "--days", "1"): data}), {})
        self.assertIn("restricted", out["error"])
        self.assertIn("policy", out["error"])
        self.assertNotIn("System Settings, Privacy", out["error"])

    def test_wrong_launch_refusal_is_reported(self):
        data = json.dumps({"status": "wrong_launch", "message": "launched as a child of pid 686"})
        out = calendar.today(self.ctx({("events", "--days", "1"): data}), {})
        self.assertIn("refused", out["error"])

    def test_no_output_within_timeout(self):
        runner = lambda argv, timeout, cwd=None: CmdResult(1, "")  # helper wrote nothing
        ctx = make_ctx(self.config(), run=runner, eventkit_app=self.app)
        with self.assertRaises(calendar.HelperError) as cm:
            calendar.call_helper(ctx, ["reminders", "--due-within-days", "1"], timeout=0.2)
        self.assertIn("no JSON", str(cm.exception))

    def test_helper_not_built(self):
        ctx = make_ctx(self.config(), eventkit_app=self.state / "missing.app")
        err = calendar.today(ctx, {})["error"]
        self.assertIn("not set up", err)
        self.assertIn("bash scripts/cos-build-eventkit-helper.sh", err)
        self.assertIn("click Allow", err)

    def test_long_titles_capped(self):
        data = json.dumps({"status": "ok", "events": [{"title": "x" * 500, "all_day": True}]})
        out = calendar.today(self.ctx({("events", "--days", "1"): data}), {})
        self.assertEqual(len(out["events"][0]["title"]), calendar.TITLE_CAP)


class StatusScriptTests(StateDirTest):
    def test_output_passed_through_unchanged(self):
        text = fixture("status-daily.txt")
        run = FakeRunner({"--daily-status": text})
        cfg = self.config()
        out = status_scripts.run_status(make_ctx(cfg, run=run), "--daily-status")
        self.assertEqual(out["output"], text)
        self.assertEqual((out["exit_code"], out["truncated"]), (0, False))
        argv, timeout, cwd = run.calls[0]
        self.assertEqual(argv, [str(cfg.repo_root / "bin" / "chief-of-staff"), "--daily-status"])
        self.assertEqual((timeout, cwd), (status_scripts.TIMEOUT_S, cfg.repo_root))

    def test_size_limit(self):
        run = FakeRunner({"--next-action": "y" * 10_000})
        out = status_scripts.run_status(make_ctx(self.config(), run=run), "--next-action")
        self.assertEqual(len(out["output"]), status_scripts.OUTPUT_CAP)
        self.assertTrue(out["truncated"])

    def test_timeout(self):
        run = FakeRunner({"--local-llm-workstation-status": subprocess.TimeoutExpired("x", 20)})
        out = status_scripts.run_status(make_ctx(self.config(), run=run), "--local-llm-workstation-status")
        self.assertIn("timed out", out["error"])

    def test_only_the_three_approved_flags(self):
        flags = [flag for _, flag, _, _ in status_scripts.SCRIPTS]
        self.assertEqual(flags, ["--daily-status", "--next-action", "--local-llm-workstation-status"])


if __name__ == "__main__":
    import unittest
    unittest.main()
