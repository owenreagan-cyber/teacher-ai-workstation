# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): tests/test_classification.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
import unittest

from cos.files.classify import naming
from cos.files.classify.models import STATUSES, FieldProposal
from cos.files.classify.rules import classify


class SubjectTests(unittest.TestCase):
    def assertSubject(self, c, subject):
        self.assertEqual(c.get("subject"), subject, c.evidence_dict())
        self.assertTrue(c.fields["subject"].evidence)

    def test_each_subject(self):
        cases = {
            "Grammar": classify("Chapter 5 Parts of Speech.md", "Grammar"),
            "Writing": classify("Opinion Writing Prompt.docx"),
            "Math": classify("Long Division Practice.pdf"),
            "Spelling": classify("Spelling Test Week 4.pdf"),
            "Science": classify("Water Cycle Lab.docx", "Science"),
            "History": classify("Colonial America Notes.docx", "History"),
        }
        for subject, c in cases.items():
            with self.subTest(subject=subject):
                self.assertSubject(c, subject)

    def test_grammar_subsumes_writing(self):
        c = classify("Grammar Writing Assignment.docx")
        self.assertSubject(c, "Grammar")
        self.assertTrue(any("Writing" in n for n in c.notes))

    def test_math_courses(self):
        for name, course in (("Math 4 Lesson 12 Worksheet.pdf", "Math 4"), ("Grade 5 Math Test 3.pdf", "Math 5"),
                             ("5th grade math review.pdf", "Math 5"), ("Course 1 Chapter 2 Ratios.pptx", "Course 1"),
                             ("course1_unit3.docx", "Course 1")):
            with self.subTest(name=name):
                c = classify(name)
                self.assertEqual(c.get("subject"), "Math")
                self.assertEqual(c.get("grade_course"), course)

    def test_categories(self):
        for name, cat in (("Bulletin Board Letters.pdf", "Bulletin Boards & Displays"),
                          ("Door Decor Pennant.pdf", "Decor"), ("Cursive Practice A-Z.pdf", "Handwriting"),
                          ("Morning Work Week 2.pdf", "Morning Work"), ("Thanksgiving Coloring.pdf", "Holidays & Seasonal"),
                          ("Seating Chart.xlsx", "Classroom Management"), ("Jeopardy Review.pptx", "Review Games & Activities"),
                          ("Blank Calendar Template.pdf", "Printables & Templates")):
            with self.subTest(name=name):
                self.assertEqual(classify(name).get("resource_category"), cat)

    def test_unknown_remains_unclassified(self):
        for name in ("notes.txt", "Document (1).txt", "IMG_2034.jpg", "Scan_0001.pdf", "untitled.docx"):
            with self.subTest(name=name):
                c = classify(name)
                self.assertFalse(c.is_classified)
                self.assertIsNone(c.get("subject"))
                self.assertEqual(c.confidence, 0.0)
                self.assertIn("unclassified", " ".join(c.notes))

    def test_content_alone_never_classifies(self):
        c = classify("handout.txt", "", None, "This handout mentions fractions and multiplication.")
        self.assertIsNone(c.get("subject"))
        self.assertTrue(any("weak subject evidence" in n for n in c.notes))

    def test_ambiguous_subject_left_unassigned(self):
        c = classify("Math and Science Night.txt")
        self.assertIsNone(c.get("subject"))
        self.assertTrue(any("ambiguous" in n for n in c.notes))

    def test_word_boundaries(self):
        self.assertIsNone(classify("Aftermath of the storm.txt").get("subject"))
        self.assertIsNone(classify("Mathematician poster.txt").get("subject"))


class FieldTests(unittest.TestCase):
    def test_fields_and_evidence(self):
        c = classify("Math 4 - Unit 3 - Fractions Worksheet (Draft) 2024-2025.pdf", "Math", "Fractions", "fractions")
        self.assertEqual(c.get("subject"), "Math")
        self.assertEqual(c.get("grade_course"), "Math 4")
        self.assertEqual(c.get("unit_chapter"), "Unit 3")
        self.assertEqual(c.get("topic"), "Fractions")
        self.assertEqual(c.get("resource_type"), "Worksheet")
        self.assertEqual(c.get("academic_year"), "2024-2025")
        self.assertEqual(c.get("status"), "DRAFT")
        for name, f in c.fields.items():
            with self.subTest(field=name):
                self.assertTrue(f.evidence)
                self.assertTrue(0 < f.confidence <= 0.95)
                for e in f.evidence:
                    self.assertIn(e.source, ("filename", "title", "folder", "content", "extension"))

    def test_grade_and_years(self):
        self.assertEqual(classify("Grade 4 Science Review.pdf").get("grade_course"), "Grade 4")
        self.assertEqual(classify("4th Grade History Map.pdf").get("grade_course"), "Grade 4")
        self.assertEqual(classify("Science SY24-25 plan.pdf").get("academic_year"), "2024-2025")
        self.assertIsNone(classify("Science 2024-2027 plan.pdf").get("academic_year"))

    def test_answer_key_beats_test(self):
        self.assertEqual(classify("Spelling Test Answer Key.pdf").get("resource_type"), "Answer Key")

    def test_extension_evidence(self):
        c = classify("Ratios.pptx", "Math", extension=".pptx")
        self.assertEqual(c.get("resource_type"), "Slides")

    def test_never_approved(self):
        self.assertNotIn("APPROVED", STATUSES)
        with self.assertRaises(ValueError):
            FieldProposal("APPROVED", 0.9, [object()])
        with self.assertRaises(ValueError):
            FieldProposal("Math", 0.9, [])
        for name in ("Approved Final Math Test.pdf", "APPROVED.docx", "approved copy.txt"):
            c = classify(name)
            self.assertNotEqual(c.get("status"), "APPROVED")


class ProposalTests(unittest.TestCase):
    def test_proposed_name_and_folder(self):
        from cos.files.classify import taxonomy as tx
        t = tx.load(library_year="2026-2027")
        name = "Math 4 - Unit 3 - Fractions Worksheet.txt"
        c = classify(name, "Math", taxonomy=t)
        p = naming.make_proposal(c, "/x/" + name, name, t)
        self.assertEqual(p.proposed_filename, "Math 4 - Unit 3 - Fractions - Worksheet.txt")
        self.assertEqual(p.proposed_destination, "2026-2027/Math/Math 4")
        self.assertEqual(p.approval_state, "PROPOSED")
        # without a configured library year the year folder is never invented: review only
        p = naming.make_proposal(classify(name, "Math"), "/x/" + name, name)
        self.assertEqual(p.proposed_destination, "Math/Math 4")
        self.assertEqual(p.approval_state, "NEEDS_REVIEW")
        self.assertIn("library academic year not configured", p.reason)

    def test_unclassified_gets_review_not_a_name(self):
        c = classify("notes.txt")
        p = naming.make_proposal(c, "/x/notes.txt", "notes.txt")
        self.assertIsNone(p.proposed_filename)
        self.assertIsNone(p.proposed_destination)
        self.assertEqual((p.action, p.approval_state), ("REVIEW", "NEEDS_REVIEW"))

    def test_low_confidence_needs_review(self):
        c = classify("Spelling List Week 4.xlsx")
        p = naming.make_proposal(c, "/x", "Spelling List Week 4.xlsx")
        self.assertEqual(p.approval_state, "NEEDS_REVIEW")

    def test_no_duplicated_fragments_or_separators(self):
        c = classify("Classroom Rules Poster (Draft).txt")
        name = naming.proposed_filename(c, "Classroom Rules Poster (Draft).txt")
        self.assertEqual(name.count("(Draft)"), 1)
        c = classify("Morning Work - Week 1.csv")
        self.assertEqual(naming.proposed_filename(c, "Morning Work - Week 1.csv"), "Morning Work - Week 1.csv")
        for bad in ("a/b: Math Test.pdf", "Math\x00Test.pdf"):
            n = naming.proposed_filename(classify(bad), bad)
            self.assertNotIn("/", n)
            self.assertNotIn(":", n)
            self.assertNotIn("\x00", n)


if __name__ == "__main__":
    unittest.main()
