"""The file bridge over a real daemon on a random port, against a synthetic home. No real file moves."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from support import CosdStateTest, http_json

from cos.files.guard import GuardConfig
from cos.files.schedule import Gate
from cosd.auth import ensure_token
from cosd.server import CosdHTTPServer, Handler


class Bridge(CosdStateTest):
    def setUp(self):
        super().setUp()
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="cosbridge-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        etc, agents = self.path("etc"), self.path("Library/LaunchAgents")
        self.root, held = self.path("Sorting"), self.path("Held")
        for d in (etc, agents, self.root, held, self.path("Projects")):
            os.makedirs(d)
        self.write("etc/dev-paths.txt", "/nonexistent/source\n")
        self.files = [self.write(f"Sorting/doc{n}.txt", f"doc {n}") for n in range(3)]
        self.open_paths: set = set()
        guard = GuardConfig(
            home=self.home, restic_etc=etc, restic_bin=self.path("nobin"), launch_agents=agents,
            projects=self.path("Projects"), home_bin=self.path("bin"), opencode_db=self.path("no.db"),
            app_workspace_dirs=(), protected=(), scan_processes=False)
        self.files_dir = os.path.join(os.path.realpath(self.state), "files")
        self.configure({"roots": [self.root], "quarantine_root": held})
        self.token = ensure_token(self.state).token
        self.server = CosdHTTPServer(("127.0.0.1", 0), Handler, state_base=self.state)
        self.waiting = ""
        test = self

        class QuietGate(Gate):            # never probes the real Mac
            def reason(self):
                return test.waiting

        self.server.files_options = {"guard": guard, "is_open": lambda p: p in self.open_paths, "gate": QuietGate}
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def path(self, rel):
        return os.path.join(self.home, rel)

    def write(self, rel, text):
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        Path(p).write_text(text)
        return p

    def configure(self, data):
        os.makedirs(self.files_dir, exist_ok=True)
        Path(self.files_dir, "config.json").write_text(data if isinstance(data, str) else json.dumps(data))

    def call(self, path, body=None, *, token=None):
        return http_json(self.port, "/v1/files" + path, method="GET" if body is None else "POST",
                         body=body, token=self.token if token is None else token)

    def moves(self):
        return [{"src": p, "dst": self.path(f"Sorting/sorted/{os.path.basename(p)}"), "reason": "tidy",
                 "evidence": "synthetic"} for p in self.files]

    def plan(self, items=None, kind="move"):
        status, body = self.call("/batches", {"kind": kind, "items": items or self.moves()})
        self.assertEqual(status, 200, body)
        return body["batch"]

    def decide(self, batch, action, **extra):
        body = {"plan_hash": batch["plan_hash"], **extra}
        return self.call(f"/batches/{batch['batch_id']}/{action}", body)

    def status_of(self, batch):
        return self.call(f"/batches/{batch['batch_id']}")[1]["batch"]["status"]

    def events(self, batch):
        from cosd.approvals_storage import ApprovalRepository
        repo = ApprovalRepository(self.server.task_registry.db)
        return [e["event_type"] for e in repo.list_events(batch["approval_id"])["events"]]

    def assertUntouched(self):
        for n, p in enumerate(self.files):
            self.assertEqual(Path(p).read_text(), f"doc {n}")

    def test_storage_screen_shows_pending_batches_and_measuring_moves_nothing(self):
        batch = self.plan()
        status, body = self.call("/storage")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["pending"], [{"batch_id": batch["batch_id"], "kind": "move", "files": 3}])
        status, body = self.call("/measure", {})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["trend"]), 1)
        self.assertUntouched()

    def test_measuring_obeys_the_stop_flag(self):
        os.remove(os.path.join(self.files_dir, "config.json"))      # no folder walk to stop it instead
        Path(os.path.realpath(self.state), "STOP").write_text("")
        self.assertEqual(self.call("/measure", {})[0], 409)

    # ---- looking through the approved folders only asks ----
    def worksheet(self):
        sheet = self.write("Sorting/Math 4 Unit 3 Lesson 2 Fractions Worksheet.txt",
                           "Math 4 Unit 3 Lesson 2\nFractions Worksheet\nAdd the fractions.\n")
        override = Path(self.files_dir, "taxonomy.toml")
        override.write_text("[academic_year]\nlibrary_year = '2026-2027'\n")
        os.chmod(override, 0o600)
        return sheet

    def test_propose_makes_a_pending_batch_and_moves_nothing(self):
        sheet = self.worksheet()
        status, body = self.call("/propose", {})
        self.assertEqual(status, 200, body)
        self.assertEqual([i["src"] for i in body["batch"]["items"]], [sheet], body)
        self.assertEqual(body["batch"]["status"], "PENDING")
        self.assertTrue(os.path.isfile(sheet))

    def test_propose_without_approved_folders_reads_nothing(self):
        os.remove(os.path.join(self.files_dir, "config.json"))
        status, body = self.call("/propose", {})
        self.assertEqual((status, body["error_kind"]), (409, "no_folders"))
        self.assertFalse(os.path.exists(os.path.join(self.files_dir, "hash-cache.json")))

    def test_propose_waits_when_the_mac_is_busy(self):
        self.worksheet()
        self.waiting = "class hours: sorting waits until 3:30"
        status, body = self.call("/propose", {})
        self.assertEqual((status, body["error"]), (409, self.waiting), body)
        self.assertFalse(os.path.exists(os.path.join(self.files_dir, "batches")))

    def test_a_layout_makes_one_waiting_batch_and_moves_nothing(self):
        files, root = self.files_dir, self.root
        with open(os.path.join(files, "layout.json"), "w") as f:
            json.dump({"root": root, "folders": {"Sorted": ["txt"]}}, f)
        status, body = self.call("/propose", {})
        self.assertEqual((status, body["batch"]["kind"], body["batch"]["status"]), (200, "make_folder", "PENDING"))
        self.assertFalse(os.path.exists(os.path.join(root, "Sorted")))
        self.assertTrue(self.call("/propose", {})[1]["waiting"])
        with open(os.path.join(files, "layout.json"), "w") as f:
            f.write("{")
        self.assertEqual(self.call("/propose", {})[0], 409)

    def test_propose_obeys_the_stop_flag(self):
        self.worksheet()
        Path(os.path.realpath(self.state), "STOP").write_text("")
        self.assertEqual(self.call("/propose", {})[0], 409)

    # ---- the normal path --------------------------------------------------------------------------
    def test_plan_moves_nothing_then_approve_applies_once_and_undo_reverses(self):
        batch = self.plan()
        self.assertEqual((batch["status"], batch["can_approve"]), ("PENDING", True))
        self.assertEqual(self.events(batch), ["created"])
        self.assertUntouched()
        status, body = self.decide(batch, "approve")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["batch"]["status"], "applied")
        self.assertFalse(os.path.exists(self.files[0]))
        self.assertEqual(self.events(batch), ["created", "approved", "consumed"])
        self.assertEqual(self.decide(batch, "approve")[0], 409)
        status, body = self.call(f"/batches/{batch['batch_id']}/undo", {})
        self.assertEqual(status, 200, body)
        self.assertUntouched()
        self.assertEqual(self.decide(batch, "approve")[0], 409)      # undone is not approvable again
        self.assertUntouched()

    def test_undo_is_refused_while_a_moved_file_is_protected_or_open(self):
        batch = self.plan()
        self.decide(batch, "approve")
        moved = batch["items"][0]["dst"]
        listed = Path(self.files_dir, "protected-paths.txt")
        for block, unblock in ((lambda: listed.write_text(moved + "\n"), listed.unlink),
                               (lambda: self.open_paths.add(moved), self.open_paths.clear)):
            block()
            status, body = self.call(f"/batches/{batch['batch_id']}/undo", {})
            self.assertEqual((status, body["error_kind"]), (409, "not_applicable"), body)
            self.assertTrue(os.path.exists(moved))
            unblock()
        self.assertEqual(self.call(f"/batches/{batch['batch_id']}/undo", {})[0], 200)
        self.assertUntouched()

    def test_overview_lists_batches_without_approving_anything(self):
        batch = self.plan()
        status, body = self.call("")
        self.assertEqual(status, 200, body)
        self.assertEqual([b["batch_id"] for b in body["batches"]], [batch["batch_id"]])
        self.assertEqual(body["roots"], [self.root])
        self.assertUntouched()

    # ---- what must refuse ---------------------------------------------------------------------------
    def test_wrong_or_missing_plan_hash_moves_nothing(self):
        batch = self.plan()
        for value in ("0" * 64, "", None):
            status, body = self.call(f"/batches/{batch['batch_id']}/approve", {"plan_hash": value})
            self.assertEqual((status, body["error_kind"]), (409, "plan_changed"))
        self.assertUntouched()
        self.assertEqual(self.events(batch), ["created"])

    def test_a_stale_plan_hash_cannot_reject_or_edit_either(self):
        batch = self.plan()
        stale = {**batch, "plan_hash": "0" * 64}
        for action, extra in (("reject", {}), ("edit", {"items": [{"src": self.files[0]}]})):
            status, body = self.decide(stale, action, **extra)
            self.assertEqual((status, body["error_kind"]), (409, "plan_changed"), action)
        self.assertEqual(self.status_of(batch), "PENDING")
        self.assertEqual(len(self.call("")[1]["batches"]), 1)

    def test_a_declined_batch_cannot_be_edited_back_to_life(self):
        batch = self.plan()
        self.decide(batch, "reject")
        self.assertEqual(self.decide(batch, "edit", items=[{"src": self.files[0]}])[0], 409)
        self.assertEqual(len(self.call("")[1]["batches"]), 1)     # no new request was made

    def test_not_now_cannot_be_approved_afterwards(self):
        batch = self.plan()
        self.assertEqual(self.decide(batch, "reject")[0], 200)
        self.assertEqual(self.status_of(batch), "REJECTED")
        self.assertEqual(self.decide(batch, "approve")[0], 409)
        self.assertUntouched()

    def test_expired_request_cannot_be_approved(self):
        from datetime import datetime, timedelta, timezone
        self.server.files_options["clock"] = lambda: datetime.now(timezone.utc) - timedelta(hours=25)
        batch = self.plan()
        del self.server.files_options["clock"]
        self.assertEqual(self.decide(batch, "approve")[0], 409)
        self.assertUntouched()

    def test_a_block_at_apply_time_records_no_approval(self):
        batch = self.plan()
        self.open_paths.add(self.files[1])
        status, body = self.decide(batch, "approve")
        self.assertEqual((status, body["error_kind"]), (409, "not_applicable"))
        self.assertEqual(self.events(batch), ["created"])
        self.assertUntouched()
        self.open_paths.clear()
        self.assertEqual(self.decide(batch, "approve")[0], 200)

    def test_a_refused_approval_record_moves_nothing(self):
        from cosd.approvals_storage import ApprovalRepository
        batch = self.plan()
        real = ApprovalRepository.consume
        ApprovalRepository.consume = lambda *a, **k: {"ok": False, "status": "refused",
                                                      "error": {"error": "approval_not_consumable"}}
        self.addCleanup(setattr, ApprovalRepository, "consume", real)
        status, body = self.decide(batch, "approve")
        self.assertEqual((status, body["error_kind"]), (409, "approval_not_consumable"))
        self.assertEqual(self.events(batch), ["created", "approved", "revoked"])
        self.assertUntouched()

    def test_an_approval_request_for_another_batch_is_not_accepted(self):
        first = self.plan()
        second = self.plan()
        sidecar = Path(self.files_dir, "batches", second["batch_id"] + ".approval")
        sidecar.write_text(first["approval_id"])
        status, body = self.decide(second, "approve")
        self.assertEqual((status, body["error_kind"]), (409, "approval_mismatch"))
        self.assertUntouched()

    def test_pause_stops_approval_without_spending_it(self):
        batch = self.plan()
        self.assertEqual(self.call("/pause", {"paused": True})[0], 200)
        self.assertEqual(self.decide(batch, "approve")[0], 409)
        self.assertEqual(self.events(batch), ["created"])
        self.assertEqual(self.call("/pause", {"paused": False})[0], 200)
        self.assertEqual(self.decide(batch, "approve")[0], 200)

    # ---- configuration fails closed -------------------------------------------------------------------
    def test_no_config_or_a_broken_one_blocks_everything(self):
        for data in (None, "{not json", {"roots": "everything"}, {"roots": ["relative"]}, []):
            if data is None:
                os.unlink(os.path.join(self.files_dir, "config.json"))
            else:
                self.configure(data)
            batch = self.plan()
            self.assertFalse(batch["can_approve"], data)
            self.assertEqual({i["verdict"] for i in batch["items"]}, {"BLOCK"}, data)
            self.assertEqual(self.decide(batch, "approve")[0], 409)
        self.assertUntouched()

    def test_a_config_that_cannot_be_read_yields_no_folders(self):
        from cosd.files_bridge import load_config
        for data in ("{not json", json.dumps({"roots": [self.root], "quarantine_root": 5})):
            self.configure(data)
            roots, held, problem = load_config(self.files_dir)
            self.assertEqual((roots, held), ((), ""), data)
            self.assertIn("cannot be read", problem)

    def test_the_protected_paths_file_is_obeyed(self):
        Path(self.files_dir, "protected-paths.txt").write_text(f"# mine\n{self.files[0]}\n")
        batch = self.plan()
        self.assertEqual([i["verdict"] == "ALLOW" for i in batch["items"]], [False, True, True])

    def test_the_daemons_own_state_can_never_be_moved(self):
        self.configure({"roots": [os.path.realpath(self.state)]})
        mine = os.path.join(self.files_dir, "config.json")
        batch = self.plan([{"src": mine, "dst": os.path.join(self.files_dir, "moved.json")}], kind="rename")
        self.assertEqual(batch["items"][0]["verdict"], "BLOCK")

    # ---- edit -----------------------------------------------------------------------------------------
    def test_edit_keeps_a_subset_and_retires_the_old_request(self):
        batch = self.plan()
        other = self.path("Sorting/other/doc0.txt")
        status, body = self.decide(batch, "edit", items=[{"src": self.files[0], "dst": other}])
        self.assertEqual(status, 200, body)
        new = body["batch"]
        self.assertEqual([(i["src"], i["dst"], i["reason"]) for i in new["items"]],
                         [(self.files[0], other, "tidy")])
        self.assertEqual(self.status_of(batch), "REJECTED")
        self.assertUntouched()

    def test_a_quarantine_batch_can_be_edited(self):
        batch = self.plan([{"src": p, "reason": "old", "school": True} for p in self.files], kind="quarantine")
        status, body = self.decide(batch, "edit", items=[{"src": self.files[1], "dst": "/ignored"}])
        self.assertEqual(status, 200, body)
        item = body["batch"]["items"][0]
        self.assertEqual((item["src"], item["hold_days"]), (self.files[1], 90))
        self.assertIn("99 - Potential Deletion Review", item["dst"])
        self.assertUntouched()

    def test_an_edit_that_loses_a_race_leaves_no_new_request_waiting(self):
        from cosd.files_bridge import BridgeError, FilesBridge
        batch = self.plan()
        real = FilesBridge.reject

        def decided_meanwhile(bridge, batch_id, plan_hash):
            if batch_id == batch["batch_id"]:
                raise BridgeError(409, "not_pending", "decided meanwhile")
            return real(bridge, batch_id, plan_hash)

        FilesBridge.reject = decided_meanwhile
        self.addCleanup(setattr, FilesBridge, "reject", real)
        self.assertEqual(self.decide(batch, "edit", items=[{"src": self.files[0]}])[0], 409)
        others = [b for b in self.call("")[1]["batches"] if b["batch_id"] != batch["batch_id"]]
        self.assertEqual([b["status"] for b in others], ["REJECTED"])

    def test_an_unexpected_fault_still_answers_and_is_audited(self):
        from cosd.files_bridge import FilesBridge
        real = FilesBridge.plan

        def boom(*a, **k):
            raise KeyError("/secret/name.txt")

        FilesBridge.plan = boom
        self.addCleanup(setattr, FilesBridge, "plan", real)
        status, body = self.call("/batches", {"kind": "move", "items": self.moves()})
        self.assertEqual((status, body["error_kind"]), (500, "internal"))
        lines = "".join(p.read_text() for p in Path(self.state).rglob("*.jsonl"))
        self.assertIn("files.plan", lines)
        self.assertNotIn("name.txt", lines + json.dumps(body))

    def test_edit_cannot_add_a_file(self):
        batch = self.plan(self.moves()[:2])
        extra = {"src": self.files[2], "dst": self.path("Sorting/x.txt")}
        twice = [{"src": self.files[0]}, {"src": self.files[0]}]
        for items in ([extra], twice, [], ["x"]):
            self.assertEqual(self.decide(batch, "edit", items=items)[0], 400, items)
        self.assertEqual(self.status_of(batch), "PENDING")

    # ---- who may call ----------------------------------------------------------------------------------
    def test_no_token_or_a_wrong_one_is_refused(self):
        batch = self.plan()
        for token in ("", "wrong"):
            self.assertEqual(self.call("", token=token)[0], 401)
            status, _ = self.call(f"/batches/{batch['batch_id']}/approve",
                                  {"plan_hash": batch["plan_hash"]}, token=token)
            self.assertEqual(status, 401)
        self.assertUntouched()

    def test_a_paired_device_is_refused_even_when_authorized(self):
        batch = self.plan()
        self.server.device_auth = SimpleNamespace(
            authenticate_device_token=lambda token: SimpleNamespace(kind="device"),
            authorize=lambda principal, permission: None)
        for path, data in (("", None), (f"/batches/{batch['batch_id']}/approve",
                                        json.dumps({"plan_hash": batch["plan_hash"]}).encode())):
            req = Request(f"http://127.0.0.1:{self.port}/v1/files{path}", data=data,
                          method="POST" if data else "GET", headers={"Authorization": "Chief-Device x"})
            with self.assertRaises(HTTPError) as caught:
                urlopen(req, timeout=5)
            self.assertEqual(caught.exception.code, 403)
        self.assertUntouched()

    def test_audit_lines_carry_no_file_names(self):
        batch = self.plan()
        self.decide(batch, "approve")
        lines = "".join(p.read_text() for p in Path(self.state).rglob("*.jsonl"))
        self.assertIn("files.approve", lines)
        self.assertNotIn("doc0.txt", lines)

    def test_bad_paths_are_refused(self):
        for src in ("relative/path", self.root + "/../Sorting/doc0.txt", 7):
            status, _ = self.call("/batches", {"kind": "move", "items": [{"src": src, "dst": self.path("Sorting/z")}]})
            self.assertEqual(status, 400, src)
        self.assertEqual(self.call("/batches", {"kind": "delete", "items": self.moves()})[0], 400)
        self.assertEqual(self.call("/batches/../../etc")[0], 404)


class GuardianProposals(Bridge):
    def bridge(self):
        from cosd.files_bridge import FilesBridge
        return FilesBridge(self.server.task_registry.db, self.state, **self.server.files_options)

    def test_proposals_become_one_pending_batch_and_move_nothing(self):
        later = __import__("time").time() + 400 * 86400
        downloads = os.path.join(self.root, "Downloads")
        got = self.write("Sorting/Downloads/setup.dmg", "x" * 100)
        bridge = self.bridge()
        out = bridge.propose_cleanup(downloads, now=later, last_used=lambda p: {x: 0.0 for x in p})
        self.assertEqual((out["batch"]["status"], out["proposed"]), ("PENDING", 4))
        self.assertTrue(os.path.exists(got) and all(os.path.exists(f) for f in self.files))
        again = bridge.propose_cleanup(downloads, now=later, last_used=lambda p: {x: 0.0 for x in p})
        self.assertEqual((again["batch"], again["waiting"]), (None, True))

    def test_downloads_outside_the_approved_folders_is_not_read(self):
        later = __import__("time").time() + 400 * 86400
        self.write("Elsewhere/setup.dmg", "x")
        os.symlink(self.path("Elsewhere"), os.path.join(self.root, "Linked"))
        for folder in (self.path("Elsewhere"), self.root + "/../Elsewhere", os.path.join(self.root, "Linked")):
            out = self.bridge().propose_cleanup(folder, now=later, last_used=lambda p: {})
            proposed = out["batch"] and [i["src"] for i in out["batch"]["items"]]
            self.assertFalse(proposed and any("Elsewhere" in s or "Linked" in s for s in proposed), folder)


class GuardianRoutes(Bridge):
    def setUp(self):
        super().setUp()

        def volumes():                      # never probes the real disks
            if self.broken:
                raise OSError("no disk tool")
            return []
        self.broken = False
        self.server.files_options["volumes"] = volumes

    def test_unreadable_volumes_do_not_break_the_status(self):
        self.broken = True
        status, body = self.call("/guardian")
        self.assertEqual((status, body["volumes"], body["waiting"]), (200, [], "could not read the volumes"))

    def test_off_until_turned_on_and_only_the_owner(self):
        status, body = self.call("/guardian")
        self.assertEqual((status, body["settings"]["enabled"]), (200, False))
        self.assertEqual(self.call("/guardian", {"at": "nope"})[0], 400)
        status, body = self.call("/guardian", {"enabled": True, "amber": 20})
        self.assertEqual((status, body["settings"]["enabled"], body["settings"]["amber"]), (200, True, 20))
        self.assertEqual(self.call("/guardian", token="wrong")[0], 401)


if __name__ == "__main__":
    unittest.main()
