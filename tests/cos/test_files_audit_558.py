"""Fixes from the independent audit of the reader and classifier. Synthetic names and text only."""
import os
import tempfile
import unittest

from cos.files import classifier
from cos.files.classify import naming, privacy
from cos.files.classify import taxonomy as tx
from cos.files.classify.rules import classify
from cos.files.index import build_index


class WithheldMetadataTests(unittest.TestCase):
    def test_no_key_from_a_document_is_kept(self):
        kept = privacy.scrub_metadata({"form_controls": {"Student Alex Example": 1}, "tables": {"Alex": 2},
                                       "layout": {"pages": 2, "Alex Example": 9}})
        self.assertNotIn("Alex", str(kept))
        self.assertEqual(kept.get("layout"), {"pages": 2})
        self.assertNotIn("layout", privacy.scrub_metadata({"layout": {"pages": "Alex"}}))


class NameRuleTests(unittest.TestCase):
    def test_trailing_dots_spaces_and_dotfiles_do_not_slip_past(self):
        base = privacy.default_policy()
        ext = next(e for r in base.rules if "file" in r.applies_to for e in sorted(r.extensions))
        expected = base.check_file_name("zzz" + ext)
        self.assertIsNotNone(expected)
        for name in ("zzz" + ext + " ", "zzz" + ext + ".", "zzz" + ext + "\t", "zzz" + ext + "\u00a0", "zzz" + ext + "\n", "ZZZ" + ext.upper() + " . ", ext):
            self.assertEqual(base.check_file_name(name), expected, repr(name))

    def test_rules_are_read_in_the_same_form_as_names(self):
        self.assertEqual(privacy._strings(["E\u0301LE\u0300VES. "], "x", lower=True), ["\u00e9l\u00e8ves"])


class EmptyRuleTests(unittest.TestCase):
    def test_a_rule_that_normalizes_to_nothing_is_refused(self):
        for entry in (".", " . ", "..."):
            with self.assertRaises(privacy.PrivacyConfigError, msg=repr(entry)):
                privacy._strings([entry], "x", lower=True)


class ProposedNameTests(unittest.TestCase):
    def test_an_extension_keeps_letters_and_digits_only(self):
        found = classify("Math 4 Unit 3 Fractions Worksheet.pdf", taxonomy=tx.builtin())
        name = naming.proposed_filename(found, "Math Worksheet.p\u202e\nd f", tx.builtin())
        self.assertTrue(name.endswith(".pdf"), repr(name))

    def test_a_file_with_no_text_is_not_classified_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.realpath(tmp)
            open(os.path.join(root, "Math 4 Unit 3 Fractions Worksheet.txt"), "w").close()
            record = classifier.classify_index(build_index([root], files_dir=os.path.join(root, ".state")))[0]
            self.assertEqual(record["state"], classifier.UNREAD)


if __name__ == "__main__":
    unittest.main()
