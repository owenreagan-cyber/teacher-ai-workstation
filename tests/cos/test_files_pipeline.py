"""files.index, files.classify, files.plan, backup.status, cache.clean on synthetic files only."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from unittest import mock

from cos.files import classifier, propose
from cos.files.classify import taxonomy as tx
from cos.files.plan import families
from cos.files.index import IndexRefused, build_index
from cos.files.reader.limits import Limits
from cos.tools import files as T

WORKSHEET = "Math 4 Unit 3 Lesson 2\nFractions Worksheet\nAdd the fractions. Show your work.\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="files-pipe-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "lib")
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.root)
        os.makedirs(os.path.join(self.state, "files"))
        env = mock.patch.dict(os.environ, {"COS_STATE_DIR": self.state})
        env.start()
        self.addCleanup(env.stop)
        for target in ("cos.config.state_dir", "cos.tools.files.state_dir"):
            p = mock.patch(target, lambda: self.state)
            p.start()
            self.addCleanup(p.stop)
        quiet = mock.patch("cos.files.schedule.Gate.reason", lambda self: "")     # never probes the real Mac
        quiet.start()
        self.addCleanup(quiet.stop)
        model = mock.patch.object(T, "_second_look", lambda gate: None)             # no model in tests
        model.start()
        self.addCleanup(model.stop)
        override = os.path.join(self.tmp, "taxonomy.toml")
        with open(override, "w") as f:
            f.write("[academic_year]\nlibrary_year = '2026-2027'\n")
        os.chmod(override, 0o600)
        self.taxonomy = tx.load(__import__("pathlib").Path(override))

    def put(self, rel, text="x\n"):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def run_all(self, **kw):
        return propose.run([self.root], taxonomy=self.taxonomy, **kw)

    def state_of(self, result, name):
        return next(r for r in result["records"] if r["name"] == name)["state"]


class IndexTests(Base):
    def test_no_approved_folder_reads_nothing(self):
        with self.assertRaises(IndexRefused):
            build_index([])
        self.assertEqual(T.index_tool(None, {}), {"ok": False, "error": "no folders are approved yet"})

    def test_hash_is_cached_until_the_file_changes(self):
        path = self.put("a.txt", "one")
        first = build_index([self.root])
        again = build_index([self.root])
        self.assertEqual((first["hashed"], again["hashed"], again["reused"]), (1, 0, 1))
        with open(path, "w") as f:
            f.write("changed")
        after = build_index([self.root])
        self.assertEqual(after["hashed"], 1)
        self.assertNotEqual(after["files"][0]["sha256"], first["files"][0]["sha256"])

    def test_restricted_names_are_never_listed_and_credentials_go_to_review(self):
        self.put("class roster.txt", "names")
        secret = self.put("credentials.json", "{}")
        self.put("ok.txt")
        index = build_index([self.root])
        self.assertEqual([f["name"] for f in index["files"]], ["ok.txt"])
        self.assertEqual([p["path"] for p in index["protected"]], [secret])

    def test_a_cut_short_walk_is_not_complete_and_proposes_nothing(self):
        for i in range(4):
            self.put(f"Math 4 Unit {i} Fractions Worksheet.txt", WORKSHEET)
        result = self.run_all(limits=Limits(max_files=2))
        self.assertFalse(result["complete"])
        self.assertEqual(result["requests"], [])
        self.assertTrue(any("could not verify" in " ".join(h["why"]) for h in result["held"]))

    def test_beat_can_stop_the_walk(self):
        self.put("a.txt")

        def stop():
            raise RuntimeError("stopped")
        with self.assertRaises(RuntimeError):
            build_index([self.root], beat=stop)


class ReaderSafetyTests(Base):
    def test_office_files_are_read_only_by_the_screening_reader(self):
        from cos.files.reader import docx, pptx, xlsx
        with mock.patch("importlib.util.find_spec", return_value=object()):     # as if all were installed
            for ex in (docx.DocxExtractor(), pptx.PptxExtractor(), xlsx.XlsxExtractor()):
                self.assertEqual(ex.availability()[1], "stdlib-ooxml", type(ex).__name__)

    def test_a_screening_fault_drops_the_text(self):
        from cos.files.reader import extract
        self.put("Math 4 Unit 3 Fractions Worksheet.txt", WORKSHEET)
        with mock.patch.object(extract, "screen", side_effect=AttributeError("x")):
            result = self.run_all()
        self.assertEqual(result["records"][0]["state"], classifier.UNREAD)
        self.assertEqual(result["requests"], [])

    def test_stop_applies_during_the_walk(self):
        for i in range(3):
            self.put(f"f{i}.txt")
        seen = []

        def stop():
            seen.append(1)
            raise RuntimeError("stopped")
        with self.assertRaises(RuntimeError), mock.patch("cos.files.index._sha256", side_effect=AssertionError):
            build_index([self.root], beat=stop)
        self.assertEqual(len(seen), 1)

    def test_a_link_inside_the_folder_cannot_lead_a_move_outside(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.root, "Math"))
        record = {"root": self.root, "path": os.path.join(self.root, "Page.txt"), "name": "Page.txt",
                  "sha256": "a", "state": classifier.PROPOSED, "folder": "Math", "proposed_name": "Page.txt",
                  "reason": "", "evidence": "", "fields": {}, "text": ""}
        self.assertEqual(propose.plan_moves([record])[0], [])
        record.update(folder="Other", proposed_name="../../escape.txt")
        self.assertEqual(propose.plan_moves([record])[0], [])


class ClassifyTests(Base):
    def test_a_clear_worksheet_is_proposed_inside_its_folder(self):
        src = self.put("Math 4 Unit 3 Lesson 2 Fractions Worksheet.txt", WORKSHEET)
        result = self.run_all()
        self.assertEqual(len(result["requests"]), 1, result)
        request = result["requests"][0]
        self.assertEqual(request["src"], src)
        self.assertTrue(request["dst"].startswith(self.root + os.sep))
        self.assertTrue(os.path.isfile(src))
        self.assertNotIn("text", result["records"][0])

    def test_a_key_inside_a_file_protects_it_before_filing(self):
        self.put("Math 4 Unit 3 Fractions Worksheet.txt", WORKSHEET + "-----BEGIN RSA " + "PRIVATE KEY-----\n")   # fake header, built here

        result = self.run_all()
        self.assertEqual(result["records"][0]["state"], classifier.PROTECTED)
        self.assertEqual(result["records"][0]["fields"], {})
        self.assertEqual(result["requests"], [])
        self.assertEqual(result["protected"][0]["why"], "content")

    def test_personal_data_is_withheld(self):
        self.put("Math 4 Unit 3 Fractions Worksheet.txt", WORKSHEET + "Date of birth: 1/2/2016\n")
        result = self.run_all()
        self.assertEqual(result["records"][0]["state"], classifier.WITHHELD)
        self.assertEqual(result["requests"], [])

    def test_a_file_that_was_not_read_is_not_proposed(self):
        self.put("Math 4 Unit 3 Fractions Worksheet.png", "not really a picture")
        result = self.run_all()
        self.assertEqual(result["records"][0]["state"], classifier.UNREAD)
        self.assertEqual(result["requests"], [])

    def test_a_word_document_is_read(self):
        path = os.path.join(self.root, "Math 4 Unit 3 Lesson 2 Fractions Worksheet.docx")
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>")
            z.writestr("word/document.xml",
                       f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>Date of birth: 1/2/2016</w:t>'
                       "</w:r></w:p></w:body></w:document>")
        self.assertEqual(self.run_all()["records"][0]["state"], classifier.WITHHELD)

    def test_an_existing_file_of_that_name_holds_the_move(self):
        self.put("Math 4 Unit 3 Lesson 2 Fractions Worksheet.txt", WORKSHEET)
        dst = self.run_all()["requests"][0]["dst"]
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w") as f:
            f.write("something else\n")
        self.assertNotIn(dst, [r["dst"] for r in self.run_all()["requests"]])


class LinkedTests(Base):
    def record(self, name, state=classifier.PROPOSED, folder="Math"):
        return {"root": self.root, "path": os.path.join(self.root, name), "name": name, "sha256": name,
                "state": state, "folder": folder, "proposed_name": name, "reason": "", "evidence": "",
                "fields": {"subject": "Math"}, "text": ""}

    def pair(self, key_state=classifier.PROPOSED, key_folder="Math"):
        sheet = self.record("Unit 3 Fractions Worksheet.txt")
        key = self.record("Unit 3 Fractions Worksheet Answer Key.txt", state=key_state, folder=key_folder)
        sheet["fields"]["resource_type"], key["fields"]["resource_type"] = "Worksheet", "Answer Key"
        rels, _ = families.relationships([propose._row(0, sheet), propose._row(1, key)])
        self.assertIn(rels[0]["type"], families.LINK_TYPES)      # the fixture really is a linked pair
        return [sheet, key]

    def test_a_linked_pair_moves_together(self):
        self.assertEqual(len(propose.plan_moves(self.pair())[0]), 2)

    def test_a_worksheet_stays_while_its_key_cannot_move(self):
        requests, held = propose.plan_moves(self.pair(key_state=classifier.NEEDS_REVIEW))
        self.assertEqual((requests, len(held)), ([], 1))

    def test_a_linked_pair_bound_for_two_folders_stays(self):
        requests, held = propose.plan_moves(self.pair(key_folder="Keys"))
        self.assertEqual((requests, len(held)), ([], 2))

    def test_two_files_never_get_one_name(self):
        a, b = self.record("Alpha Page.txt"), self.record("Zebra Notes.txt")
        a["proposed_name"] = b["proposed_name"] = "Same.txt"
        a["fields"], b["fields"] = {}, {}
        requests, held = propose.plan_moves([a, b])
        self.assertEqual((requests, len(held)), ([], 2))

    def test_duplicates_are_left_for_a_person(self):
        a, b = self.record("One Sheet.txt"), self.record("Another Page.txt")
        b["sha256"] = a["sha256"]
        requests, held = propose.plan_moves([a, b])
        self.assertEqual(requests, [])
        self.assertEqual(sorted(h["path"] for h in held), sorted([a["path"], b["path"]]))

    def test_a_folder_cannot_escape_the_root(self):
        self.assertEqual(propose.plan_moves([self.record("Page.txt", folder="../outside")])[0], [])


class CommandTests(Base):
    def test_five_commands_and_no_model_is_offered_one(self):
        tools = T.tools(None)
        self.assertEqual([t.name for t in tools],
                         ["files.index", "files.classify", "files.plan", "backup.status", "cache.clean"])
        self.assertTrue(all(t.fast_path_only and t.side_effect == "none" for t in tools))
        from cos.tools import ToolContext, build_registry
        names = {t.name for t in build_registry(ToolContext(config=mock.MagicMock())).all()}
        self.assertFalse(names & {t.name for t in tools})
        self.assertTrue(all(not t.parameters["properties"] for t in tools))

    def test_the_cli_runs_them(self):
        from cos import cli
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["files", "index"])
        self.assertEqual((code, json.loads(out.getvalue())["ok"]), (1, False))

    def test_the_cli_obeys_stop_for_every_action(self):
        from cos import cli
        import contextlib
        import io
        with open(os.path.join(self.state, "STOP"), "w") as f:
            f.write("test")
        for action in ("index", "classify", "plan", "backup", "cache"):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["files", action]), cli.EXIT_STOPPED, action)

    def test_commands_move_nothing(self):
        src = self.put("Math 4 Unit 3 Lesson 2 Fractions Worksheet.txt", WORKSHEET)
        with open(os.path.join(self.state, "files", "config.json"), "w") as f:
            json.dump({"roots": [self.root]}, f)

        def snapshot():
            out = {}
            for folder, _dirs, names in os.walk(self.tmp):
                for n in names:
                    with open(os.path.join(folder, n), "rb") as f:
                        out[os.path.join(folder, n)] = f.read()
            return out
        before = snapshot()
        self.assertTrue(T.classify_tool(None, {})["ok"])
        self.assertTrue(T.plan_tool(None, {})["ok"])
        self.assertTrue(os.path.isfile(src))
        after = snapshot()
        # the only writes are the hash cache and the protected review list; nothing else changes
        self.assertEqual({os.path.basename(p) for p in set(after) - set(before)},
                         {"hash-cache.json", "protected-review.json"})
        self.assertEqual({p: after[p] for p in before}, before)

    def test_backup_status_leaves_out_paths_and_reasons(self):
        folder = os.path.join(self.tmp, "status")
        os.makedirs(folder)
        with open(os.path.join(folder, "dev.json"), "w") as f:
            json.dump({"result": "SUCCESS", "last_success_at": "2026-12-01T00:00:00Z", "reason": "/private/x",
                       "missing_sources": ["/private/y"], "log": "/private/z"}, f)
        with open(os.path.join(folder, "bad.json"), "w") as f:
            f.write("not json")
        out = T.backup_status(None, {}, status_dir=folder)
        for seeded in ("/private/", "reason", '"log"'):
            self.assertNotIn(seeded, json.dumps(out))
        self.assertEqual(out["repos"][1], {"repo": "dev", "result": "SUCCESS", "attempt_at": "",
                                           "last_success_at": "2026-12-01T00:00:00Z", "verification": "",
                                           "missing_sources": 1})
        self.assertEqual([r["result"] for r in out["repos"]], ["unreadable", "SUCCESS"])
        self.assertFalse(T.backup_status(None, {}, status_dir=folder + "-none")["ok"])

    def test_cache_clean_runs_nothing(self):
        ran = AssertionError("ran a command")
        with mock.patch.object(subprocess, "Popen", side_effect=ran), \
                mock.patch.object(os, "system", side_effect=ran), mock.patch.object(os, "popen", side_effect=ran), \
                mock.patch.object(os, "posix_spawn", side_effect=ran), \
                mock.patch.object(T.shutil, "which", return_value="/usr/bin/true"):
            out = T.cache_clean(None, {})
        self.assertFalse(out["ran"])
        self.assertEqual(len(out["proposals"]), 4)


if __name__ == "__main__":
    unittest.main()
