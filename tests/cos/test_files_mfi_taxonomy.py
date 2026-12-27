# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): tests/test_taxonomy.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Owner-editable taxonomy, academic-year destinations and safe filename generation."""
import os
import tempfile
import unittest
from pathlib import Path

from cos.files.classify import naming
from cos.files.classify import taxonomy as tx
from cos.files.classify.rules import classify

T = tx.load(library_year="2026-2027")


def propose(name, folder="", title=None, content=None, ext=None, t=T):
    ext = ext if ext is not None else os.path.splitext(name)[1].lower()
    c = classify(name, folder, title, content, ext, taxonomy=t)
    return c, naming.make_proposal(c, "/src/" + name, name, t)


class DefaultTaxonomyTests(unittest.TestCase):
    def test_required_vocabulary(self):
        t = tx.builtin()
        self.assertEqual(t.subject_names(), ["Grammar", "Writing", "Math", "Spelling", "Science", "History"])
        self.assertEqual(t.course_names(), ["Math 4", "Math 5", "Course 1"])
        cats = [e.name for e in t.resource_categories]
        for c in ("Decor", "Handwriting", "Morning Work", "Holidays & Seasonal", "Classroom Management",
                  "Review Games & Activities", "Printables & Templates", "Bulletin Boards & Displays"):
            self.assertIn(c, cats)
        self.assertIsNone(t.library_year, "the committed default must not invent a library year")


class OverrideTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.f = Path(self.tmp.name) / "taxonomy.toml"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text, mode=0o600):
        self.f.write_text(text)
        os.chmod(self.f, mode)

    def test_valid_override(self):
        self.write('''
[academic_year]
library_year = "2026-2027"
[[subjects]]
name = "Art"
keywords = ["art", "drawing"]
[[subjects]]
name = "History"
keywords = ["history", "social studies", "timeline"]
folder = "Social Studies/History"
[[resource_categories]]
name = "Decor"
remove = true
[[topics]]
name = "Timelines"
keywords = ["timeline"]
''')
        t = tx.load(self.f)
        self.assertEqual(t.library_year, "2026-2027")
        self.assertIn("Art", t.subject_names())
        self.assertNotIn("Decor", [e.name for e in t.resource_categories])
        c, p = propose("Drawing Practice.pdf", t=t)
        self.assertEqual(c.get("subject"), "Art")
        self.assertEqual(p.proposed_destination, "2026-2027/Art")
        c, p = propose("Timeline Project.docx", t=t)
        self.assertEqual(p.proposed_destination, "2026-2027/Social Studies/History")
        self.assertIn("taxonomy.toml", t.sources)
        self.assertNotEqual(t.fingerprint, tx.builtin().fingerprint)

    def test_invalid_overrides_are_explicit_errors(self):
        bad = {
            "unknown top key": "colour = 'blue'",
            "unknown entry key": "[[subjects]]\nname = 'Art'\nkeywords = ['art']\nweight = 2",
            "wrong type": "[[subjects]]\nname = 'Art'\nkeywords = 'art'",
            "duplicate name": "[[subjects]]\nname='Art'\nkeywords=['art']\n[[subjects]]\nname='art'\nkeywords=['x']",
            "keyword conflict": "[[subjects]]\nname = 'Art'\nkeywords = ['math']",
            "course unknown subject": "[[courses]]\nname = 'Algebra 1'\nsubject = 'Algebra'\nkeywords = ['algebra 1']",
            "bad library year": "[academic_year]\nlibrary_year = '2026-2028'",
            "bad library year text": "[academic_year]\nlibrary_year = 'this year'",
            "folder traversal": "[[subjects]]\nname = 'Art'\nkeywords = ['art']\nfolder = '../../etc'",
            "absolute folder": "[[subjects]]\nname = 'Art'\nkeywords = ['art']\nfolder = '/abs/x'",
            "approved name": "[[resource_categories]]\nname = 'APPROVED'\nkeywords = ['approved']",
            "remove unknown": "[[subjects]]\nname = 'Latin'\nremove = true",
            "subject/category clash": "[[resource_categories]]\nname = 'Math'\nkeywords = ['mathy']",
            "no keywords": "[[topics]]\nname = 'Empty'\nkeywords = []",
            "bad toml": "[[subjects]\nname=",
            "bad max chars": "[library]\nmax_filename_chars = 5",
            "unknown library key": "[library]\nroot = '/'",
        }
        for label, text in bad.items():
            with self.subTest(case=label):
                self.write(text)
                with self.assertRaises(tx.TaxonomyError):
                    tx.load(self.f)

    def test_owner_file_permissions(self):
        self.write("[academic_year]\nlibrary_year = '2026-2027'", mode=0o666)
        with self.assertRaises(tx.TaxonomyError):
            tx.load(self.f)


class AcademicYearDestinationTests(unittest.TestCase):
    def test_spec_examples(self):
        cases = [
            ("Grammar Chapter 5 Sentences.docx", "Grammar", None, "2026-2027/Grammar"),
            ("Math 4 Fractions Practice.pdf", "Math", "Math 4", "2026-2027/Math/Math 4"),
            ("Math 5 Decimals Worksheet.pdf", "Math", "Math 5", "2026-2027/Math/Math 5"),
            ("Course 1 Ratios Notes.pptx", "Math", "Course 1", "2026-2027/Math/Course 1"),
            ("Math 4 Fractions Practice.pdf", "Math", "Math 4", "2026-2027/Math/Math 4"),
            ("Science Unit 2 Ecosystems Test.pdf", "Science", None, "2026-2027/Science"),
            ("History Maps - Thirteen Colonies.pdf", "History", None, "2026-2027/History"),
            ("Writing Rubric - Opinion Writing.docx", "Writing", None, "2026-2027/Writing"),
        ]
        for name, subject, course, dest in cases:
            with self.subTest(name=name):
                c, p = propose(name)
                self.assertEqual(c.get("subject"), subject, c.evidence_dict())
                self.assertEqual(c.get("grade_course"), course)
                self.assertEqual(p.proposed_destination, dest)
                self.assertNotEqual(p.approval_state, "APPROVED")
        # filename evidence alone (0.60) stays below the PROPOSED threshold; folder evidence lifts it
        self.assertEqual(propose("Math 4 Fractions Practice.pdf")[1].approval_state, "NEEDS_REVIEW")
        c, p = propose("Math 4 Fractions Practice.pdf", folder="Math 4/Unit 3")
        self.assertEqual((p.approval_state, round(c.confidence, 2)), ("PROPOSED", 0.8))   # 0.2: folder weight 0.45 -> 0.50
        self.assertEqual(propose("Science Unit 2 Ecosystems Test.pdf")[1].proposed_filename,
                         "Science - Unit 2 - Ecosystems - Test.pdf")
        self.assertEqual(propose("Writing Rubric - Opinion Writing.docx")[0].get("resource_type"), "Rubric")
        self.assertEqual(propose("History Maps - Thirteen Colonies.pdf")[0].get("resource_type"), "Map")

    def test_classroom_resources(self):
        for name, dest in (("Morning Work Week 3.pdf", "2026-2027/Classroom Resources/Morning Work"),
                           ("Thanksgiving Coloring Pages.pdf", "2026-2027/Classroom Resources/Holidays & Seasonal"),
                           ("Door Decor Pennant.pdf", "2026-2027/Classroom Resources/Decor"),
                           ("Word Wall Headers.pdf", "2026-2027/Classroom Resources/Bulletin Boards & Displays"),
                           ("Cursive Letter Formation.pdf", "2026-2027/Classroom Resources/Handwriting"),
                           ("Pacing Guide.pdf", "2026-2027/Planning & Reference")):
            with self.subTest(name=name):
                self.assertEqual(propose(name)[1].proposed_destination, dest)

    def test_answer_keys(self):
        c, p = propose("Math 5 Lesson 42 Answer Key.pdf")
        self.assertEqual((c.get("grade_course"), c.get("resource_type")), ("Math 5", "Answer Key"))
        self.assertEqual(p.proposed_filename, "Math 5 - Lesson 42 - Answer Key.pdf")

    def test_multiple_courses_stay_in_review(self):
        c, p = propose("Math 4 and Math 5 Review Game.pdf")
        self.assertIsNone(c.get("grade_course"))
        self.assertIn("grade_course", c.ambiguities)
        self.assertEqual((p.approval_state, p.action, p.proposed_filename), ("NEEDS_REVIEW", "REVIEW", None))
        self.assertIn("ambiguous", p.reason)
        self.assertEqual(p.proposed_destination, "2026-2027/Math")      # unambiguous part only, as a hint

    def test_ambiguous_subject_and_category_review_only(self):
        for name in ("Math and Science Night.pdf", "Halloween Bingo.pdf"):
            with self.subTest(name=name):
                c, p = propose(name)
                self.assertTrue(c.ambiguities)
                self.assertEqual(p.approval_state, "NEEDS_REVIEW")
                self.assertIsNone(p.proposed_filename)

    def test_document_year_is_explicit_only(self):
        c, p = propose("Math 4 Fractions Test 2024-2025.pdf")
        self.assertEqual(c.get("academic_year"), "2024-2025")
        self.assertEqual(p.proposed_destination, "Previous School Years/2024-2025/Math/Math 4")
        self.assertTrue(p.proposed_filename.endswith("(2024-2025).pdf"))
        c, p = propose("Math 4 Fractions Test.pdf")
        self.assertIsNone(c.get("academic_year"))
        self.assertNotIn("20", p.proposed_filename)            # no year is invented
        self.assertEqual(p.proposed_destination, "2026-2027/Math/Math 4")
        c, p = propose("Math 4 Fractions Test 2027-2028.pdf")
        self.assertEqual(p.approval_state, "NEEDS_REVIEW")      # a future year is never silently filed
        c, _ = propose("Science SY 24-25 plan.pdf")
        self.assertEqual(c.get("academic_year"), "2024-2025")
        short_off = tx.load(override_doc={"academic_year": {"accept_short_form": False}}, library_year="2026-2027")
        self.assertIsNone(propose("Science SY24-25 plan.pdf", t=short_off)[0].get("academic_year"))

    def test_final_is_a_label_not_approval(self):
        for name in ("Math 4 Test FINAL.pdf", "Final Final Math 4 Test (approved).pdf", "Math 4 Test updated v2.pdf",
                     "NEW Math 4 Test copy.pdf"):
            with self.subTest(name=name):
                c, p = propose(name)
                self.assertNotEqual(c.get("status"), "APPROVED")
                self.assertNotEqual(p.approval_state, "APPROVED")
                self.assertNotIn("Final", p.proposed_filename or "")
        self.assertEqual(propose("Math 4 Test FINAL.pdf")[0].get("status"), "LABELED_FINAL")


class NamingTests(unittest.TestCase):
    def test_extension_preserved_exactly(self):
        self.assertTrue(propose("Math 4 Fractions Practice.PDF")[1].proposed_filename.endswith(".PDF"))
        self.assertTrue(propose("Course 1 Ratios Slides.Pptx")[1].proposed_filename.endswith(".Pptx"))

    def test_identifiers_and_publisher_preserved_without_repeats(self):
        p = propose("Grammar Chapter 7 Lesson 2 Sentences.docx")[1]
        self.assertEqual(p.proposed_filename, "Grammar - Chapter 7 - Lesson 2 - Sentences.docx")
        p = propose("Math 4 Unit 6 Lesson 3 Fractions Worksheet.pdf")[1]
        self.assertEqual(p.proposed_filename, "Math 4 - Unit 6 - Lesson 3 - Fractions - Worksheet.pdf")

    def test_length_bounded(self):
        long = "Math 4 " + " ".join(f"Unit {i}" for i in range(1, 60)) + " Fractions Worksheet.pdf"
        name = propose(long)[1].proposed_filename
        self.assertLessEqual(len(name), T.max_filename_chars + len(".pdf"))
        self.assertTrue(name.endswith(".pdf"))
        self.assertFalse(name[:-4].endswith(("-", " ")))

    def test_application_managed_files_never_renamed(self):
        for name in ("index.html", "package.json", "Info.plist", "README.md", "settings.yaml", "notes.db"):
            with self.subTest(name=name):
                c, p = propose(name, folder="Math 4 website")
                self.assertEqual((p.action, p.proposed_filename, p.proposed_destination), ("NONE", None, None))
                self.assertIn("application-managed", p.reason)

    def test_unclassified_stays_unclassified(self):
        for name in ("IMG_2034.jpg", "Scan_0001.pdf", "untitled.docx"):
            with self.subTest(name=name):
                c, p = propose(name)
                self.assertFalse(c.is_classified)
                self.assertEqual((p.action, p.approval_state), ("REVIEW", "NEEDS_REVIEW"))

    def test_library_year_unset_never_invented(self):
        t = tx.builtin()
        c, p = propose("Math 4 Fractions Practice.pdf", t=t)
        self.assertEqual(p.proposed_destination, "Math/Math 4")
        self.assertEqual(p.approval_state, "NEEDS_REVIEW")


if __name__ == "__main__":
    unittest.main()
