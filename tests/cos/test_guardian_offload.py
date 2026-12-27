"""Offload against a folder standing in for the NAS, with a fake Restic. Nothing real is contacted."""
import json
import os
import shutil
import tempfile
import unittest

from cos.guardian import offload as O


class OffloadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.repo = os.path.join(self.home, "nas", "repo")
        self.staging = os.path.join(self.home, "nas", "staging")
        os.makedirs(self.repo)
        open(os.path.join(self.repo, "config"), "w").close()
        self.files = [self.put(f"Cold/f{i}.bin", f"cold {i}") for i in range(2)]
        self.argv, self.corrupt, self.exit, self.approved = [], False, {}, []

    def put(self, rel, data):
        path = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(data)
        return path

    def restic(self, argv, env, timeout, may_run):
        self.argv.append(argv)
        verb = argv[7]
        if self.exit.get(verb):
            return self.exit[verb], ""
        store = os.path.join(self.repo, "data")
        if verb == "backup":
            with open(argv[argv.index("--files-from-verbatim") + 1]) as f:
                for path in f.read().splitlines():
                    target = store + path
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    shutil.copy(path, target)
            return 0, json.dumps({"message_type": "summary", "snapshot_id": "abc123"}) + "\n"
        target = argv[argv.index("--target") + 1]
        shutil.copytree(store, target, dirs_exist_ok=True)
        if self.corrupt:
            with open(target + self.files[0], "w") as f:
                f.write("damaged")
        return 0, ""

    def plan(self, files=None, free=10 ** 12):
        return O.plan(files or self.files, repo=self.repo, staging=self.staging, free_bytes=lambda p: free)

    def offload(self, proposal, consume=None):
        runner = O.Offload(os.path.join(self.home, "state"), password_file="/nonexistent/pw",
                           run=self.restic, home=self.home)
        return runner.copy_and_verify(proposal, consume or self.approved.append)

    def test_copies_verifies_and_removes_nothing(self):
        proposal = self.plan()
        out = self.offload(proposal)
        self.assertEqual([r["src"] for r in out["quarantine"]], self.files)
        self.assertEqual(self.approved, [proposal["plan_hash"]])
        self.assertTrue(all(os.path.exists(f) for f in self.files))
        self.assertEqual([a[7] for a in self.argv], ["backup", "restore"])
        self.assertEqual(self.argv[0][1:5], ["-r", self.repo, "--password-file", "/nonexistent/pw"])

    def test_a_mismatch_or_a_changed_source_fails(self):
        self.corrupt = True
        with self.assertRaises(O.OffloadRefused):
            self.offload(self.plan())
        shutil.rmtree(self.staging)
        self.corrupt = False
        real = self.restic

        def changing(argv, *rest):
            result = real(argv, *rest)
            if argv[7] == "restore":
                self.put("Cold/f1.bin", "edited meanwhile")
            return result
        self.restic = changing
        with self.assertRaises(O.OffloadRefused):
            self.offload(self.plan())

    def test_a_failed_restic_step_stops(self):
        for verb in ("backup", "restore"):
            self.exit = {verb: 1}
            with self.assertRaisesRegex(O.OffloadRefused, f"restic {verb} failed"):
                self.offload(self.plan())
            shutil.rmtree(self.staging, ignore_errors=True)

    def test_nothing_runs_without_approval_of_the_exact_list(self):
        def refuse(plan_hash):
            raise RuntimeError("no approval")
        with self.assertRaises(RuntimeError):
            self.offload(self.plan(), refuse)
        changed = self.plan()
        changed["items"] = changed["items"][:1]
        with self.assertRaises(O.OffloadRefused):
            self.offload(changed)
        self.assertEqual((self.argv, self.approved), ([], []))

    def test_planning_refuses_a_missing_repository_no_room_and_secrets(self):
        with self.assertRaises(O.OffloadRefused):
            self.plan(free=O.MARGIN)
        with self.assertRaises(O.OffloadRefused):
            self.plan([self.put("Cold/.env", "A=1")])
        os.remove(os.path.join(self.repo, "config"))
        with self.assertRaises(O.OffloadRefused):
            self.plan()
        self.assertFalse(os.path.exists(self.staging))

    def test_only_backup_and_restore_can_run(self):
        runner = O.Offload(self.home, password_file="x", run=self.restic)
        for verb in ("init", "forget", "prune"):
            with self.assertRaises(O.OffloadRefused):
                runner._restic(self.repo, verb)
        self.assertEqual(self.argv, [])

    def test_an_existing_staging_folder_is_not_reused(self):
        os.makedirs(self.staging)
        with self.assertRaises(O.OffloadRefused):
            self.offload(self.plan())


if __name__ == "__main__":
    unittest.main()
