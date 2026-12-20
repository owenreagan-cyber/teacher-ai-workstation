#!/usr/bin/env bash
# Regression tests for the OWNER_APPROVED_POLICY scoped Math/Reading assignment
# policy (2026-11-17), 100-point invariants, structured owner override,
# spelling dual-course set, duplicate/semantic handling, subject protection,
# Q2W6 expected drafts, and every production assignment entrypoint.
# Deterministic, local-only, zero Canvas calls/writes.
set -euo pipefail

echo "Running Canvas workflow assignment policy tests..."

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

PYTHONPYCACHEPREFIX="${TMPDIR:-/tmp}/teacher-ai-workstation-pycache" \
  python3 -m py_compile scripts/canvas_llm_phase3/assignment_policy.py
python3 scripts/canvas_llm_phase3/assignment_policy.py
python3 -m scripts.canvas_llm_phase3.pacing_routing

python3 - <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path('.').resolve()))

from scripts.canvas_llm_phase3 import assignment_policy as policy
from scripts.canvas_llm_phase22 import phase22_workstation as p22
from scripts.canvas_llm_phase22 import assignment_draft_generator as gen
from scripts.canvas_llm_phase22 import canvas_writer
from scripts.canvas_llm_phase22 import pacing_parser as pacing
from scripts.canvas_llm_phase26 import deployment_manifest
from scripts.canvas_llm_deploy import preflight
from scripts.canvas_llm_intake import assignment_reconciliation

SPEC = json.loads(Path(
    'docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.json'
).read_text())
MD = Path('docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.md').read_text()
ROUTING = json.loads(Path(
    'config/curriculum/canvas/assignment-routing-contract-2026-2027.json'
).read_text())

# ---------------------------------------------------------------- provenance
assert SPEC['reconciliationStatus'] == 'OWNER_APPROVED_POLICY_APPLIED'
assert len(SPEC['reconciledDecisions']) == 7
assert all(d['authority'] == 'OWNER_APPROVED_POLICY' for d in SPEC['reconciledDecisions'])
assert any('SUPERSEDED' == d.get('status') for d in SPEC['reconciledDecisions'])
assert not any('Spelling assignment migration' in u for u in SPEC['unresolvedDecisions'])
assert not any('auto-creation breadth' in u for u in SPEC['unresolvedDecisions'])

# --------------------------------------------------- canonical policy kinds
auto = SPEC['assignmentStandard']['autoPrepare']
assert auto['authority'] == 'OWNER_APPROVED_POLICY'
assert auto['decidedAt'] == '2026-11-17'
assert auto['supersedes']['status'] == 'SUPERSEDED'
assert set(auto['allowedKinds']) == {
    'written_assessment', 'fact_assessment', 'mastery_test',
    'fluency_checkout', 'spelling_test', 'chapter_test', 'unit_test',
    'math_homework', 'math_classwork', 'reading_homework', 'reading_classwork',
}
assert set(auto['forbiddenKinds']) == {
    'quiz', 'chapter_activity', 'worksheet', 'homework', 'classwork',
    'practice', 'investigation', 'project', 'review', 'checkup',
}
assert auto['preparation']['preparationIsNotPublication'] is True
assert auto['preparation']['requiresTeacherApproval'] is True
assert auto['preparation']['requiresLiveReadback'] is True
assert auto['universalInvariants'] == {
    'pointsPossible': 100, 'gradingType': 'percent',
    'submissionTypes': ['on_paper'], 'omitFromFinalGrade': False,
    'dueTime': '23:59', 'timezone': 'America/New_York',
    'dueDate': 'same instructional day', 'unlockLock': 'none',
}

# Generic homework/classwork stays forbidden; only scoped kinds auto-prepare.
for forbidden in ('quiz', 'chapter_activity', 'worksheet', 'classwork',
                  'homework', 'practice', 'investigation', 'project',
                  'review', 'checkup', 'mystery_artifact'):
    assert policy.auto_prepare_allowed(forbidden) is False, forbidden
for kind, course, group in (
        ('math_homework', 26404, 'Homework/Class Work'),
        ('math_classwork', 26404, 'Homework/Class Work'),
        ('reading_homework', 26442, 'Homework'),
        ('reading_classwork', 26442, 'Homework')):
    assert policy.auto_prepare_allowed(kind, course=course, group=group) is True, kind
    assert policy.is_scoped_kind(kind) is True

# Wrong course/group fails closed.
assert policy.auto_prepare_allowed('math_homework', course=26442,
                                   group='Homework/Class Work') is False
assert policy.auto_prepare_allowed('reading_classwork', course=26442,
                                   group='Homework/Class Work') is False
assert policy.auto_prepare_allowed('math_homework', course=26404, group='Homework') is False

# Internal generator kinds map explicitly.
assert policy.classify_assignment(kind='homework_accuracy_grade') == 'math_homework'
assert policy.classify_assignment(kind='classwork_accuracy_grade') == 'math_classwork'
assert policy.classify_assignment(kind='reading_homework') == 'reading_homework'
assert policy.classify_assignment(kind='reading_classwork') == 'reading_classwork'
assert policy.classify_assignment(title='SM5: Lesson 49 Homework') == 'math_homework'
assert policy.classify_assignment(title='SM5: Lesson 50 Classwork') == 'math_classwork'
assert policy.classify_assignment(
    title='RM4: Monday Workbook Classwork \u2014 Lesson 59') == 'reading_classwork'
assert policy.classify_assignment(
    title='RM4: Tuesday Comprehension Questions \u2014 Lesson 60') == 'reading_homework'

# Unknown/ambiguous fails closed.
assert policy.classify_assignment(title='test 9') == 'unknown'
assert policy.classify_assignment(title='MATH THNK') == 'unknown'
assert policy.classify_assignment(title='THNK READING') == 'unknown'
assert policy.classify_assignment(title='Craft') == 'unknown'
assert policy.auto_prepare_allowed('unknown') is False

# History/Science chapter tests route to Assignments per the routing contract.
assert policy.classify_assignment(title='HIST4: Chapter 3 Test') == 'chapter_test'
assert policy.classify_assignment(title='SCI4: Chapter 1 Test') == 'chapter_test'
assert policy.classify_assignment(title='ELA4: Chapter 7 Test') == 'chapter_test'
assert policy.default_group('chapter_test', course_id=28165) == 'Assignments'
assert policy.default_group('chapter_test', course_id=28166) == 'Assignments'
assert policy.default_group('chapter_test', course_id=28171) == 'Assessments'
assert policy.default_group('unit_test', course_id=28165) == 'Assignments'
assert policy.default_group('unit_test', course_id=28166) == 'Assignments'
assert policy.assignment_course_binding_errors(
    title='HIST4: Chapter 3 Test', group='Assignments', course_id=28165,
    kind='chapter_test') == []
assert policy.assignment_course_binding_errors(
    title='SCI4: Chapter 1 Test', group='Assignments', course_id=28166,
    kind='chapter_test') == []
assert policy.assignment_course_binding_errors(
    title='HIST4: Chapter 3 Test', group='Assessments', course_id=28165,
    kind='chapter_test')
assert policy.assignment_course_binding_errors(
    title='SCI4: Chapter 1 Test', group='Assessments', course_id=28166,
    kind='chapter_test')

# Subject protection: History stays inactive in Q2; Science is not broadened.
from scripts.canvas_llm_intake import constants as intake_constants
assert 'history' not in intake_constants.active_subject_keys_for_quarter(2)
assert 'science' in intake_constants.active_subject_keys_for_quarter(2)
from scripts.canvas_llm_phase3 import pacing_routing
assert pacing_routing.auto_create_allowed('history', 'chapter_test') is True
assert pacing_routing.auto_create_allowed('history', 'activity') is False
assert pacing_routing.auto_create_allowed('science', 'quiz') is False
assert pacing_routing.auto_create_allowed('science', 'chapter_test') is True
assert pacing_routing.auto_create_allowed('language_arts', 'classroom_practice') is False
assert pacing_routing.auto_create_allowed('math', 'investigation') is False

# ------------------------------------------------------- plan filter behavior
planned = policy.plan_gradebook_assignments([
    {'kind': 'homework'}, {'kind': 'classwork'}, {'kind': 'quiz'},
    {'kind': 'chapter_activity'}, {'kind': 'worksheet'}, {'kind': 'practice'},
    {'kind': 'investigation'}, {'kind': 'project'}, {'kind': 'review'},
    {'kind': 'checkup'},
    {'kind': 'written_assessment'}, {'kind': 'fact_assessment'},
    {'kind': 'mastery_test'}, {'kind': 'fluency_checkout'},
    {'kind': 'spelling_test'}, {'kind': 'chapter_test'}, {'kind': 'unit_test'},
    {'kind': 'math_homework', 'course': 26404, 'assignment_group': 'Homework/Class Work'},
    {'kind': 'math_classwork', 'course': 26404, 'assignment_group': 'Homework/Class Work'},
    {'kind': 'reading_homework', 'course': 26442, 'assignment_group': 'Homework'},
    {'kind': 'reading_classwork', 'course': 26442, 'assignment_group': 'Homework'},
])
assert [p['kind'] for p in planned] == [
    'written_assessment', 'fact_assessment', 'mastery_test', 'fluency_checkout',
    'spelling_test', 'chapter_test', 'unit_test',
    'math_homework', 'math_classwork', 'reading_homework', 'reading_classwork',
]
# A scoped item with a wrong course is dropped.
assert policy.plan_gradebook_assignments([
    {'kind': 'math_homework', 'course': 26442, 'assignment_group': 'Homework/Class Work'},
]) == []
# A fully specified item violating the 100-point invariant is dropped.
assert policy.plan_gradebook_assignments([
    {'kind': 'math_homework', 'course': 26404,
     'assignment_group': 'Homework/Class Work', 'points_possible': 50},
]) == []

# ----------------------------------------------------- structured approval
valid = {
    'owner_identity': 'Owen Reagan',
    'request_id': 'REQ-2026-11-17-001',
    'course': 26404,
    'assignment_type': 'project',
    'assignment_title': 'SM5: Lesson 99 Project',
    'approval_status': 'APPROVED',
    'timestamp': '2026-11-17T12:00:00Z',
}
proposed = {'course': 26404, 'kind': 'project', 'title': 'SM5: Lesson 99 Project'}
assert policy.auto_prepare_allowed('project', approval=valid, proposed=proposed) is True
missing_approval_ok, _ = policy.validate_owner_override(None, proposed)
assert missing_approval_ok is False
mismatched_course = dict(valid, course=28171)
assert policy.auto_prepare_allowed('project', approval=mismatched_course, proposed=proposed) is False
mismatched_title = dict(valid, assignment_title='SM5: Lesson 98 Project')
assert policy.auto_prepare_allowed('project', approval=mismatched_title, proposed=proposed) is False
mismatched_type = dict(valid, assignment_type='classwork')
assert policy.auto_prepare_allowed('project', approval=mismatched_type, proposed=proposed) is False
revoked = dict(valid, revoked_at='2026-11-17T13:00:00Z')
assert policy.auto_prepare_allowed('project', approval=revoked, proposed=proposed) is False
expired = dict(valid, expires_at='2026-01-01T00:00:00Z')
assert policy.auto_prepare_allowed('project', approval=expired, proposed=proposed) is False
pending = dict(valid, approval_status='PENDING')
assert policy.auto_prepare_allowed('project', approval=pending, proposed=proposed) is False
wrong_owner = dict(valid, owner_identity='Someone Else')
assert policy.auto_prepare_allowed('project', approval=wrong_owner, proposed=proposed) is False
missing_field = {k: v for k, v in valid.items() if k != 'request_id'}
assert policy.auto_prepare_allowed('project', approval=missing_field, proposed=proposed) is False

# No boolean-only bypass exists.
import inspect
sig = inspect.signature(policy.auto_prepare_allowed)
assert 'owner_requested' not in sig.parameters
assert auto['explicitOwnerRequest']['booleanBypass'] == 'forbidden'
assert set(auto['explicitOwnerRequest']['requiredFields']) == {
    'owner_identity', 'request_id', 'course', 'assignment_type',
    'assignment_title', 'approval_status', 'timestamp',
}

# ------------------------------------------------------------ spelling rule
targets = policy.spelling_targets(9)
assert targets['readingSpelling']['courseId'] == 26442
assert targets['readingSpelling']['assessment']['title'] == 'RM4: Spelling Test 9 - Assessment'
assert targets['readingSpelling']['assessment']['group'] == 'Assessments'
assert targets['readingSpelling']['announcement']['title'] == 'RM4: Spelling Test 9 - Announcement'
assert targets['readingSpelling']['announcement']['gradebook'] is False
assert targets['languageArts']['courseId'] == 28171
assert targets['languageArts']['assessment']['title'] == 'ELA4A Spelling Test 9 - Assessment'
assert targets['languageArts']['announcement'] is None
sph = SPEC['assessmentAnnouncements']['spelling']
assert sph['announcementCourseId'] == 26442
assert sph['languageArtsAnnouncement'] == 'forbidden'
assert 'ACCEPTED' in sph['historicalPlacement']

# ------------------------------------------------ Q2W6 expected drafts
Q2W6 = {
    'week': {'code': 'Q2W6', 'startDate': '2026-11-16', 'endDate': '2026-11-20'},
    'days': {
        'Monday': {'date': '2026-11-16', 'subjects': {
            'math': {'raw': '49'}, 'reading': {'raw': 'L59'},
            'spelling': {'raw': '56'}, 'language_arts': {'raw': ''},
            'history': {'raw': ''}, 'science': {'raw': 'Ch3'}}},
        'Tuesday': {'date': '2026-11-17', 'subjects': {
            'math': {'raw': '50'}, 'reading': {'raw': 'L60'},
            'spelling': {'raw': '56'}, 'language_arts': {'raw': ''},
            'history': {'raw': ''}, 'science': {'raw': 'Ch4'}}},
        'Wednesday': {'date': '2026-11-18', 'subjects': {
            'math': {'raw': 'inv 5'}, 'reading': {'raw': 'RMT 6+CO 6'},
            'spelling': {'raw': 'review'}, 'language_arts': {'raw': ''},
            'history': {'raw': ''}, 'science': {'raw': 'Ch4'}}},
        'Thursday': {'date': '2026-11-19', 'subjects': {
            'math': {'raw': 'test 9'}, 'reading': {'raw': 'L61'},
            'spelling': {'raw': '57'}, 'language_arts': {'raw': ''},
            'history': {'raw': ''}, 'science': {'raw': 'Ch5'}}},
        'Friday': {'date': '2026-11-20', 'subjects': {
            'math': {'raw': 'MATH THNK'}, 'reading': {'raw': 'THNK READING'},
            'spelling': {'raw': 'Craft'}, 'language_arts': {'raw': 'THNK ROCKS'},
            'history': {'raw': ''}, 'science': {'raw': 'Ch5'}}},
    },
}

from scripts.canvas_llm_phase3 import pacing_math as pm
from scripts.canvas_llm_phase3 import pacing_reading as prd
from scripts.canvas_llm_phase3 import pacing_translation as pt

math_report = pm.translate_math_week(Q2W6)
math_titles = [a['title'] for a in math_report['assignments']]
assert math_titles == ['SM5: Lesson 49 Homework', 'SM5: Lesson 50 Classwork'], math_titles
assert all(a['due_date'] == ('2026-11-16' if '49' in a['title'] else '2026-11-17')
           for a in math_report['assignments'])
# Unresolved Math 'test 9' is preserved, never guessed as WA9/FA9/both.
assert not any('Assessment 9' in t for t in math_titles)
assert any('test 9' in u['token'] for u in math_report['unresolved'])
assert math_report['days']['Thursday']['assignments'] == []
assert math_report['days']['Friday']['assignments'] == []
assert 'test 9' in math_report['days']['Thursday']['in_class']
assert 'MATH THNK' in math_report['days']['Friday']['in_class']

reading_report = prd.translate_reading_spelling_week(Q2W6)
reading_titles = [a['title'] for a in reading_report['reading']['assignments']]
standard_reading = [t for t in reading_titles if 'Mastery Test' not in t and 'Fluency Checkout' not in t]
assert sorted(standard_reading) == sorted([
    'RM4: Lesson 59 Workbook',
    'RM4: Lesson 60 Workbook and Comprehension',
    'RM4: Lesson 61 Workbook and Comprehension',
]), standard_reading
assert len(standard_reading) == 3
assert 'RM4: Mastery Test 6' in reading_titles
assert 'RM4: Fluency Checkout 6' in reading_titles
assert len([t for t in reading_titles if t.startswith('RM4: Mastery Test')]) == 1
assert len([t for t in reading_titles if t.startswith('RM4: Fluency Checkout')]) == 1
# Unknown tokens remain questions/verbatim, never speculative assignments.
assert reading_report['spelling']['assignments'] == []
assert any('THNK READING' in u for u in reading_report['unresolved'])
assert any('Craft' in u for u in reading_report['unresolved'])

# All seven Q2W6 drafts obey the universal settings.
q2w6_drafts = math_report['assignments'] + reading_report['reading']['assignments']
assert len(q2w6_drafts) == 7, [a['title'] for a in q2w6_drafts]
for a in q2w6_drafts:
    assert a['points_possible'] == 100, a
    assert a['grading_type'] == 'percent', a
    assert a['submission_types'] == 'on_paper', a
    assert a['omit_from_final_grade'] is False, a
    assert a['due_time'] in ('11:59 PM', '23:59'), a
    assert a['timezone'] == 'America/New_York', a
    assert a['preview_only'] is True, a
assert all(a.get('authority') != 'PUBLISHED' for a in q2w6_drafts)

# Language Arts is untouched by the scoped policy.
la_report = pt.translate_subject_week(Q2W6, 'language_arts')
assert la_report['assignments'] == []
assert 'THNK ROCKS' in json.dumps(la_report['unresolved'])

# ---------------------------------------- entrypoint 1: phase22 spec builder
rows = [
    {'subject': 'math', 'weekday': 'Monday', 'entry_date': '2026-10-12', 'lesson': '31', 'tests': '', 'title': 'Lesson 31', 'notes': ''},
    {'subject': 'math', 'weekday': 'Tuesday', 'entry_date': '2026-10-13', 'lesson': '32', 'tests': '', 'title': 'Lesson 32', 'notes': ''},
    {'subject': 'math', 'weekday': 'Thursday', 'entry_date': '2026-10-15', 'lesson': '34', 'tests': '', 'title': 'Lesson 34', 'notes': ''},
    {'subject': 'math', 'weekday': 'Friday', 'entry_date': '2026-10-16', 'lesson': '', 'tests': '5', 'title': 'Test 5', 'notes': ''},
    {'subject': 'reading', 'weekday': 'Monday', 'entry_date': '2026-10-12', 'lesson': '37', 'tests': '', 'title': 'Lesson 37', 'notes': ''},
    {'subject': 'reading', 'weekday': 'Friday', 'entry_date': '2026-10-16', 'lesson': '', 'tests': '4', 'title': 'Reading Test 4', 'notes': ''},
    {'subject': 'spelling', 'weekday': 'Friday', 'entry_date': '2026-10-16', 'lesson': '', 'tests': '35', 'title': 'Spelling Test 35', 'notes': ''},
    {'subject': 'language-arts', 'weekday': 'Thursday', 'entry_date': '2026-10-15', 'lesson': '7.2', 'tests': '', 'title': 'Chapter 7 Lesson 2', 'notes': ''},
]
specs = p22.selected_graded_assignment_specs(rows, {'quarter': 2, 'code': 'Q2W1'})
titles = [s['title'] for s in specs]
assert 'SM5: Lesson 31 Homework' in titles, titles
assert 'SM5: Lesson 32 Classwork' in titles, titles
assert 'SM5: Written Assessment 5' in titles and 'SM5: Fact Assessment 5' in titles
assert 'RM4: Mastery Test 4' in titles and 'RM4: Fluency Checkout 4' in titles
assert 'RM4: Monday Workbook Classwork \u2014 Lesson 37' in titles, titles
assert 'RM4: Spelling Test 35 - Assessment' in titles
assert 'ELA4A Spelling Test 35 - Assessment' in titles
assert not any('Classroom Practice' in t for t in titles)
spelling_specs = [s for s in specs if 'Spelling Test' in s['title']]
assert len(spelling_specs) == 2
assert sorted((s['subject'], s['title']) for s in spelling_specs) == [
    ('language-arts', 'ELA4A Spelling Test 35 - Assessment'),
    ('reading', 'RM4: Spelling Test 35 - Assessment'),
]
assert all('Spelling Test 35' in s['title'] for s in spelling_specs)
assert not any('Spelling Test 4 -' in s['title'] for s in spelling_specs)
# Exact spelling numbers are preserved across structured source values.
for source_test in ('5', '6', '35', '56'):
    spelling_rows = [{'subject': 'spelling', 'weekday': 'Friday', 'entry_date': '2026-10-16',
             'lesson': '', 'tests': source_test,
             'title': f'Spelling Test {source_test}', 'notes': ''}]
    got = p22.selected_graded_assignment_specs(spelling_rows, {'quarter': 2, 'code': 'Q2W1'})
    got_titles = [s['title'] for s in got]
    assert got_titles == [
        f'RM4: Spelling Test {source_test} - Assessment',
        f'ELA4A Spelling Test {source_test} - Assessment',
    ], (source_test, got_titles)
    assert [s['subject'] for s in got] == ['reading', 'language-arts']
    assert all(s['row']['tests'] == source_test for s in got)
# Forbidden cross-subject spelling sources are rejected and never expanded.
for forbidden_subject, prefix in (('history', 'HIST4:'), ('science', 'SCI4:'),
                                  ('math', 'SM5:')):
    forbidden_rows = [{'subject': forbidden_subject, 'weekday': 'Friday', 'entry_date': '2026-10-16',
             'lesson': '', 'tests': '5',
             'title': f'{prefix} Spelling Test 5 - Assessment', 'notes': ''}]
    got = p22.selected_graded_assignment_specs(forbidden_rows, {'quarter': 2, 'code': 'Q2W1'})
    got_titles = [s['title'] for s in got]
    assert not any('Spelling Test' in t for t in got_titles), (forbidden_subject, got_titles)
    assert not any(s['subject'] in {'reading', 'language-arts'} or
                   s['title'].startswith(('RM4:', 'ELA4A')) for s in got), (forbidden_subject, got)

# ------------------------------------------------- entrypoint 2: draft gen
week_meta = {'code': 'Q1W2', 'startsOn': '2026-08-10', 'endsOn': '2026-08-14'}
plan = pacing.parse_rows_to_plan(week_meta, rows[:4] + rows[4:7])
drafts = gen.generate_drafts_from_plan(plan)
assert drafts
assert all(gen.gradebook_allowed(d) for d in drafts)
for d in drafts:
    lowered = d.title.lower()
    assert 'quiz' not in lowered and 'project' not in lowered
    assert 'investigation' not in lowered and 'classroom practice' not in lowered
assert any('Lesson' in d.title and 'Homework' in d.title for d in drafts)
assert any('Spelling Test' in d.title for d in drafts)

# ----------------------------------------------------- entrypoint 3: writer
VALID_DUE = '2026-11-16T23:59:00-05:00'
FIXTURE_NOW = datetime(2026, 11, 16, 12, 0, tzinfo=timezone.utc)
test_clock = policy.isolated_test_clock(FIXTURE_NOW)
test_clock.__enter__()
homework = canvas_writer.create_assignment_live(
    course_id=26404, title='SM5: Lesson 49 Homework', description='#12-30 evens',
    assignment_group='Homework/Class Work', due_at=VALID_DUE, approved=False,
    client=None, test_mode=True, now=FIXTURE_NOW,
)
assert 'assignment_policy' not in homework.blockers, homework.blockers
assert 'settings:' not in ' '.join(homework.blockers), homework.blockers
assert 'teacher_approval_missing' in homework.blockers, homework.blockers
blocked = canvas_writer.create_assignment_live(
    course_id=26404, title='SM5: Lesson 49 Quiz', description='x',
    assignment_group='Homework/Class Work', due_at=VALID_DUE, approved=False,
    test_mode=True, now=FIXTURE_NOW,
)
assert 'assignment_policy' in blocked.blockers, blocked.blockers
bad_settings = canvas_writer.create_assignment_live(
    course_id=26404, title='SM5: Lesson 49 Homework', description='x',
    assignment_group='Homework/Class Work', points=50,
    due_at=VALID_DUE, approved=False, test_mode=True, now=FIXTURE_NOW,
)
assert any('settings:' in b for b in bad_settings.blockers), bad_settings.blockers
allowed = canvas_writer.create_assignment_live(
    course_id=26404, title='SM5: Written Assessment 99', description='x',
    assignment_group='Written Assessments',
    due_at='2026-11-19T23:59:00-05:00', approved=False, test_mode=True,
    now=FIXTURE_NOW,
)
assert 'assignment_policy' not in allowed.blockers, allowed.blockers
assert 'settings:' not in ' '.join(allowed.blockers), allowed.blockers

# ------------------------------------------------- actual payload validation
class NoWriteClient:
    transport = 'mock'
    def __init__(self):
        self.calls = 0
    def create_assignment(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError('invalid payload must not reach Canvas write transport')

invalid_cases = [
    (dict(due_at=''), FIXTURE_NOW),
    (dict(due_at='not-a-date'), FIXTURE_NOW),
    (dict(due_at='2020-01-01T23:59:00-05:00'), FIXTURE_NOW),
    (dict(due_at='2026-11-17T23:59:00-08:00'), FIXTURE_NOW),
    (dict(due_at='2026-11-17T23:59:00'), FIXTURE_NOW),
    (dict(due_at='2026-11-22T23:59:00-05:00'), FIXTURE_NOW),  # weekend, outside calendar
    (dict(due_at='2026-11-16T23:58:00-05:00'), FIXTURE_NOW),
    # Approved-calendar dates that are already past at write time must block.
    (dict(due_at='2026-11-16T23:59:00-05:00'),
     datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)),
    (dict(due_at='2026-09-08T23:59:00-04:00'), FIXTURE_NOW),
]
for case, clock in invalid_cases:
    no_write = NoWriteClient()
    result = canvas_writer.create_assignment_live(
        course_id=26404, title='SM5: Lesson 49 Homework', description='x',
        assignment_group='Homework/Class Work', approved=True,
        client=no_write, test_mode=True, now=clock, **case,
    )
    assert result.write_status == 'BLOCKED', (case, result.to_dict())
    assert any(b.startswith('settings:') for b in result.blockers), (case, result.blockers)
    assert no_write.calls == 0, (case, no_write.calls)

for label, kwargs in (
    ('kind_override_conflict', dict(
        title='SM5: Lesson 49 Quiz', assignment_kind='written_assessment')),
    ('group_mismatch', dict(
        title='SM5: Lesson 49 Homework', assignment_group='Homework')),
    ('course_mismatch', dict(
        title='SM5: Lesson 49 Homework', course_id=26442)),
    ('spelling_cross_course', dict(
        title='ELA4A Spelling Test 56 - Assessment', course_id=26442,
        assignment_group='Assessments')),
    ('missing_due', dict(due_at='')),
    ('bad_settings_submission', dict(submission_type='online_url')),
    ('malformed_title_int', dict(title=123)),
    ('malformed_title_none', dict(title=None)),
    ('malformed_group_list', dict(assignment_group=['Homework/Class Work'])),
    ('malformed_group_int', dict(assignment_group=42)),
    ('malformed_description_dict', dict(description={'text': 'x'})),
):
    no_write = NoWriteClient()
    base = dict(course_id=26404, title='SM5: Lesson 49 Homework', description='x',
                assignment_group='Homework/Class Work', due_at=VALID_DUE,
                approved=True, client=no_write, test_mode=True, now=FIXTURE_NOW)
    base.update(kwargs)
    result = canvas_writer.create_assignment_live(**base)
    assert result.write_status == 'BLOCKED', (label, result.to_dict())
    assert result.blockers, (label, result.blockers)
    assert no_write.calls == 0, (label, no_write.calls)


# Valid payload is normalized and the exact transmitted values match the validated payload.
from scripts.canvas_llm_phase22 import canvas_connection_manager as transport_mod
transport_mod.MOCK_LIVE_STORE['assignments'].clear()
recorded = []
class RecordingClient(transport_mod.MockPhase22CanvasClient):
    def create_assignment(self, course_id, **kwargs):
        recorded.append((course_id, dict(kwargs)))
        return super().create_assignment(course_id, **kwargs)

client = RecordingClient()
valid_payload = {
    'course_id': 26404, 'title': 'SM5: Lesson 49 Homework',
    'description': '#12-30 evens', 'assignment_group': 'Homework/Class Work',
    'points_possible': 100, 'grading_type': 'percent', 'submission_type': 'on_paper',
    'due_at': '2026-11-16T23:59:00-05:00', 'counts_toward_final_grade': True,
    'published': True,
}
validated = policy.validate_live_assignment_payload(
    valid_payload, now=FIXTURE_NOW, test_mode=True)
assert validated['ok'], validated
assert validated['normalized_payload']['due_at'] == '2026-11-16T23:59:00-05:00'
# Explicit UTC representation of the exact 23:59 ET instant normalizes to ET.
utc_validated = policy.validate_live_assignment_payload(dict(
    valid_payload, due_at='2026-11-17T04:59:00Z'), now=FIXTURE_NOW,
    test_mode=True)
assert utc_validated['ok'], utc_validated
assert utc_validated['normalized_payload']['due_at'] == '2026-11-16T23:59:00-05:00'
valid_result = canvas_writer.create_assignment_live(
    course_id=26404, title='SM5: Lesson 49 Homework', description='#12-30 evens',
    assignment_group='Homework/Class Work', due_at='2026-11-16T23:59:00-05:00',
    approved=True, client=client, test_mode=True, now=FIXTURE_NOW,
)
assert valid_result.write_status == 'WRITTEN', valid_result.to_dict()
assert len(recorded) == 1
call_course, call_kwargs = recorded[0]
assert call_course == valid_payload['course_id']
for key in ('title', 'description', 'assignment_group'):
    assert call_kwargs[key] == valid_payload[key]
assert call_kwargs['points'] == 100
assert call_kwargs['grading_type'] == 'percent'
assert call_kwargs['submission_type'] == 'on_paper'
assert call_kwargs['due_at'] == validated['normalized_payload']['due_at']
assert call_kwargs['counts_toward_final_grade'] is True
assert call_kwargs['published'] is True

# History/Science chapter tests pass only in the contract group Assignments.
HISTORY_NOW = FIXTURE_NOW
for title, course_id, due_at in (
    ('HIST4: Chapter 3 Test', 28165, '2027-01-11T23:59:00-05:00'),
    ('SCI4: Chapter 1 Test', 28166, '2027-01-12T23:59:00-05:00'),
):
    recorded.clear()
    good = canvas_writer.create_assignment_live(
        course_id=course_id, title=title, description='x',
        assignment_group='Assignments', due_at=due_at, approved=True,
        client=client, test_mode=True, now=HISTORY_NOW,
    )
    assert good.write_status == 'WRITTEN', (title, good.to_dict())
    assert len(recorded) == 1
    assert recorded[0][0] == course_id
    assert recorded[0][1]['assignment_group'] == 'Assignments'
    bad_client = NoWriteClient()
    bad = canvas_writer.create_assignment_live(
        course_id=course_id, title=title, description='x',
        assignment_group='Assessments', due_at=due_at, approved=True,
        client=bad_client, test_mode=True, now=HISTORY_NOW,
    )
    assert bad.write_status == 'BLOCKED'
    assert any(b.startswith('course_binding:') for b in bad.blockers), bad.blockers
    assert bad_client.calls == 0
test_clock.__exit__(None, None, None)

# Dual-course Spelling binding preserved through intake normalization.
from scripts.canvas_llm_phase3 import pacing_reading as prd_binding
from scripts.canvas_llm_intake import intake as intake_binding
spelling_set = prd_binding.spelling_assignment_set(56, '2026-11-20')
assert [(a['title'], a['course']) for a in spelling_set] == [
    ('RM4: Spelling Test 56 - Assessment', 26442),
    ('ELA4A Spelling Test 56 - Assessment', 28171),
]
normalized_spelling = [intake_binding._normalize_assignment('reading_spelling', a)
                       for a in spelling_set]
assert [(a['course_id'], a['course']) for a in normalized_spelling] == [
    (26442, 'reading_spelling'), (28171, 'language_arts')]
assert all(intake_binding._assignment_policy_allows('reading_spelling', a)
           for a in normalized_spelling)
assert not intake_binding._assignment_policy_allows('reading_spelling', {
    'title': 'ELA4A Spelling Test 56 - Assessment', 'course_id': 26442,
    'assignment_group': 'Assessments'})
for bad_course in ('bogus', 99999, True):
    malformed = intake_binding._normalize_assignment('reading_spelling', {
        'course': bad_course, 'title': 'RM4: Lesson 59 Workbook',
        'assignment_group': 'Homework', 'due_date': '2026-11-16',
        'points_possible': 100, 'grading_type': 'percent',
        'submission_types': 'on_paper', 'omit_from_final_grade': False,
    })
    assert malformed.get('source_course_error'), (bad_course, malformed)
    assert malformed['course_id'] is None, (bad_course, malformed)
    assert not intake_binding._assignment_policy_allows('reading_spelling', malformed)
# History/Science intake normalization preserves the contract group binding.
for subject, course_id, title in (
    ('history', 28165, 'HIST4: Chapter 3 Test'),
    ('science', 28166, 'SCI4: Chapter 1 Test'),
):
    good_item = intake_binding._normalize_assignment(subject, {
        'course': course_id, 'title': title, 'assignment_group': 'Assignments',
        'due_date': '2027-01-11', 'points_possible': 100,
        'grading_type': 'percent', 'submission_types': 'on_paper',
        'omit_from_final_grade': False,
    })
    assert good_item['course_id'] == course_id and good_item['course'] == subject
    assert intake_binding._assignment_policy_allows(subject, good_item), good_item
    bad_item = intake_binding._normalize_assignment(subject, {
        'course': course_id, 'title': title, 'assignment_group': 'Assessments',
        'due_date': '2027-01-11', 'points_possible': 100,
        'grading_type': 'percent', 'submission_types': 'on_paper',
        'omit_from_final_grade': False,
    })
    assert not intake_binding._assignment_policy_allows(subject, bad_item)

# ------------------------------------------- entrypoint 4: phase26 manifest
packet = {'packetId': 'test', 'assignments': [
    {'title': 'SM5: Lesson 49 Homework', 'subject': 'math', 'group': 'Homework/Class Work'},
    {'title': 'RM4: Monday Workbook Classwork \u2014 Lesson 59', 'subject': 'reading', 'group': 'Homework'},
    {'title': 'SM5: Written Assessment 99', 'subject': 'math', 'group': 'Written Assessments'},
    {'title': 'SM5: Lesson 49 Quiz', 'subject': 'math', 'group': 'Homework/Class Work'},
]}
manifest = deployment_manifest.build_deployment_manifest('Q2W6', packet, [])
omitted = [o for o in manifest['policyOperations'] if o['status'] == 'omitted']
assert [o['title'] for o in omitted] == ['SM5: Lesson 49 Quiz'], omitted
assert manifest['mode'] == 'preview-only'

# ------------------------------------------------ entrypoint 6: phase26 readiness
from scripts.canvas_llm_phase26 import readiness
ready = readiness.calculate_readiness(
    [{'assignmentPolicy': 'enabled', 'readinessState': 'Ready'}],
    {'resolvedResources': []},
    {'assignments': packet['assignments'], 'pages': []},
    {'subjectApprovals': []},
)
assert ready['assignmentsPreviewed'] == 3, ready

# ------------------------------------- duplicate / semantic-match handling
assert preflight.classify_assignment(
    'SM5: Lesson 49 Homework', ['SM5: Lesson 49 Homework']) == 'EXACT_MATCH'
assert preflight.classify_assignment(
    'SM5: Lesson 49 Homework', ['SM5: Lesson 49 Homework (Retake)']) == 'AMBIGUOUS'
assert preflight.classify_assignment(
    'SM5: Lesson 49 Homework', ['SM5: Lesson 48 Homework']) == 'NEW'
assert preflight.classify_assignment(
    'RM4: Tuesday Comprehension Questions \u2014 Lesson 60',
    ['RM4: Thursday Comprehension Questions \u2014 Lesson 60']) == 'SEMANTIC_MATCH'
assert preflight.classify_assignment(
    'RM4: Mastery Test 6', ['RM4: Reading Mastery Test 6']) == 'SEMANTIC_MATCH'

# Full reconciliation fixture: existing Lesson 59, a manually created
# Thursday Lesson 60, and existing Mastery Test 6 / Fluency Checkout 6.
class FakeClient:
    def get_course(self, cid): return {'id': cid, 'name': 'Reading'}
    def list_assignment_groups(self, cid):
        return [{'id': 'g-hw', 'name': 'Homework'},
                {'id': 'g-as', 'name': 'Assessments'},
                {'id': 'g-co', 'name': 'Check Out'}]
    def list_assignments(self, cid):
        return [
            {'id': '5001', 'course_id': cid, 'name': 'RM4: Monday Workbook Classwork \u2014 Lesson 59',
             'assignment_group_id': 'g-hw', 'due_at': '2026-11-17T04:59:00Z',
             'points_possible': 100.0, 'grading_type': 'percent',
             'submission_types': ['on_paper'], 'omit_from_final_grade': False,
             'published': True},
            {'id': '5002', 'course_id': cid, 'name': 'RM4: Thursday Comprehension Questions \u2014 Lesson 60',
             'assignment_group_id': 'g-hw', 'due_at': '2026-11-18T04:59:00Z',
             'points_possible': 100.0, 'grading_type': 'percent',
             'submission_types': ['on_paper'], 'omit_from_final_grade': False,
             'published': True},
            {'id': '5003', 'course_id': cid, 'name': 'RM4: Mastery Test 6',
             'assignment_group_id': 'g-as', 'due_at': '2026-11-19T04:59:00Z',
             'points_possible': 100.0, 'grading_type': 'percent',
             'submission_types': ['on_paper'], 'omit_from_final_grade': False,
             'published': True},
            {'id': '5004', 'course_id': cid, 'name': 'RM4: Fluency Checkout 6',
             'assignment_group_id': 'g-co', 'due_at': '2026-11-19T04:59:00Z',
             'points_possible': 100.0, 'grading_type': 'percent',
             'submission_types': ['on_paper'], 'omit_from_final_grade': False,
             'published': True},
        ]

reconciliation_proposals = [
    {'course': 'reading_spelling', 'course_id': 26442,
     'title': 'RM4: Monday Workbook Classwork \u2014 Lesson 59',
     'assignment_group': 'Homework', 'due_date': '2026-11-16',
     'points_possible': 100, 'grading_type': 'percent',
     'submission_types': ['on_paper'], 'omit_from_final_grade': False},
    {'course': 'reading_spelling', 'course_id': 26442,
     'title': 'RM4: Tuesday Comprehension Questions \u2014 Lesson 60',
     'assignment_group': 'Homework', 'due_date': '2026-11-17',
     'points_possible': 100, 'grading_type': 'percent',
     'submission_types': ['on_paper'], 'omit_from_final_grade': False},
    {'course': 'reading_spelling', 'course_id': 26442,
     'title': 'RM4: Mastery Test 6',
     'assignment_group': 'Assessments', 'due_date': '2026-11-18',
     'points_possible': 100, 'grading_type': 'percent',
     'submission_types': ['on_paper'], 'omit_from_final_grade': False},
    {'course': 'reading_spelling', 'course_id': 26442,
     'title': 'RM4: Fluency Checkout 6',
     'assignment_group': 'Check Out', 'due_date': '2026-11-18',
     'points_possible': 100, 'grading_type': 'percent',
     'submission_types': ['on_paper'], 'omit_from_final_grade': False},
]
recon = assignment_reconciliation.reconcile(2, 6, client=FakeClient(),
                                            proposals=reconciliation_proposals)
by_title = {r['title']: r for r in recon['results']}
assert by_title['RM4: Monday Workbook Classwork \u2014 Lesson 59']['classification'] == 'MATCH'
lesson60 = by_title['RM4: Tuesday Comprehension Questions \u2014 Lesson 60']
assert lesson60['classification'] == 'SEMANTIC_MATCH_REVIEW', lesson60
assert lesson60['live'][0]['assignment_id'] == '5002'
assert lesson60['live'][0]['due_at'] == '2026-11-18T04:59:00Z'
assert lesson60['live'][0]['assignment_group'] == 'Homework'
assert 'owner_action' in lesson60
assert by_title['RM4: Mastery Test 6']['classification'] == 'MATCH'
assert by_title['RM4: Fluency Checkout 6']['classification'] == 'MATCH'
assert recon['counts']['CREATE_REQUIRED'] == 0
assert recon['canvas_writes'] == 0
assert recon['bundle_status'] == 'BLOCKED'
assert any('semantic duplicate candidate' in b for b in recon['blockers'])
# Existing assessments are never scheduled for a second POST.
assert not any('Mastery Test 6' in p for p in recon['pending_actions'])
assert not any('Fluency Checkout 6' in p for p in recon['pending_actions'])

# ------------------------------------------ no Canvas writes during intake
from scripts.canvas_llm_intake import status as intake_status
zw = intake_status._zero_write_proof()
assert zw['write_free'] is True, zw
from scripts.canvas_llm_intake import intake as intake_mod
for subject in ('math', 'reading_spelling'):
    report = intake_mod._translate_subject(subject, Q2W6)
    assert report.get('deterministic') is True
assert intake_mod._assignment_policy_allows('math', {
    'course_id': 26404, 'title': 'SM5: Lesson 49 Homework',
    'assignment_group': 'Homework/Class Work'}) is True
assert intake_mod._assignment_policy_allows('math', {
    'course_id': 26404, 'title': 'SM5: Lesson 49 Quiz',
    'assignment_group': 'Homework/Class Work'}) is False

# ------------------------------------------------------- Homeroom cadence
agenda_rules = json.loads(Path('config/curriculum/canvas/agenda-page-rules.json').read_text())
mappings = json.loads(Path('config/curriculum/canvas-course-mappings.json').read_text())
assert agenda_rules['confirmedPolicies']['homeroomNewsletterCadence']['cadence'] == 'weekly'
assert agenda_rules['confirmedPolicies']['homeroomNewsletterCadence']['authority'] == 'OWNER_APPROVED_POLICY'
homeroom_map = next(c for c in mappings['currentProduction']['courses'] if c['subjectId'] == 'homeroom')
assert homeroom_map['newsletterCadence'] == 'weekly'
assert SPEC['homeroomNewsletter']['cadence'] == 'weekly'
assert SPEC['homeroomNewsletter']['cadenceConfigConflict']['status'] == 'RESOLVED'

# -------------------------------------------------- weekly announcement shape
wu = SPEC['weeklyUpdate']
assert wu['everyActiveSubject'] is True
for element in ('brief previous-week recap', 'upcoming-week preview',
                'message directing families to the updated Canvas page',
                'complete verified upcoming agenda embedded in the announcement',
                'appropriate closing'):
    assert element in wu['requiredElements'], element
assert wu['schedule'] == {'day': 'Friday', 'time': '16:00 America/New_York',
                          'fallback': 'prior instructional day'}

# ---------------------------------------------------- wrappers / no bypass
launch = Path('bin/canvas-launch').read_text()
week_wrapper = Path('bin/canvas-week').read_text()
assert 'canvas_launcher.py' in launch
assert 'week_workflow' in week_wrapper
assert 'create_assignment' not in week_wrapper

# ------------------------------------------------------- Markdown sync
for phrase in ('SM5: Lesson N Homework',
               'SM5: Lesson N Classwork',
               'RM4: {weekday} Workbook Classwork \u2014 Lesson N',
               'RM4: {weekday} Comprehension Questions \u2014 Lesson N',
               'Preparation is **not** publication',
               'Semantic identity',
               'Preserve the live assignment ID',
               'No spelling announcement in Language Arts',
               'For every active subject, create or update **exactly one**',
               'Omit the entire At Home section when no homework exists',
               'both** the Homeroom weekly agenda page **and** the Homeroom family announcement',
               'weekly rolling'):
    assert phrase in MD, f'Markdown missing: {phrase}'

# Routing contract keeps History/Science protected and adds scoped keys.
assert ROUTING['courses']['history']['autoCreateOnlyFor'] == ['chapter_test', 'unit_test']
assert ROUTING['courses']['science']['autoCreateOnlyFor'] == ['chapter_test', 'unit_test']
assert 'reading_classwork' in ROUTING['courses']['reading_spelling']['routing']
assert 'reading_homework' in ROUTING['courses']['reading_spelling']['routing']
PY

echo "PASS scoped Math/Reading assignment policy"
echo "PASS 100-point percent on-paper invariants"
echo "PASS structured owner override"
echo "PASS spelling dual-course set"
echo "PASS Q2W6 expected drafts (2 Math, 3 Reading, 2 Reading assessments)"
echo "PASS unresolved Math test 9 + unknown token preservation"
echo "PASS duplicate and semantic-match handling"
echo "PASS forbidden kinds and subject protection"
echo "PASS phase22 spec builder"
echo "PASS phase22 draft generator"
echo "PASS phase22 live writer gate"
echo "PASS phase26 deployment manifest + readiness"
echo "PASS no Canvas writes during intake"
echo "PASS Homeroom weekly cadence"
echo "PASS weekly announcement requirements"
echo "PASS Canvas workflow assignment policy tests complete"
