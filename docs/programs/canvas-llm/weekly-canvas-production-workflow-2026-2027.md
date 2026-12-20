# Weekly Canvas Production Workflow — 2026–2027

```text
Status: PROPOSED_STANDARD with OWNER_APPROVED_POLICY decisions applied
Reconciled: 2026-11-17 — scoped Math/Reading homework/classwork preparation
  supersedes tests-only; spelling dual-course, weekly announcements for every
  active subject, At Home omission, Homeroom dual role, front page at deployment
Scope: every instructional week, all six 4A courses
Authority base: owner-approved configs + live historical audit Q1W6–Q2W5
Runtime activation: none (this document orchestrates; it does not write to Canvas)
Companion spec: docs/programs/canvas-llm/weekly-canvas-production-workflow-2026-2027.json
Audit evidence: .local/canvas-llm/weekly-consistency-audit-q1w6-q2w5/
```

Every rule below carries an authority label:

| Label | Meaning |
| --- | --- |
| `OWNER_APPROVED_POLICY` | Explicit owner approval in config or mission text. Binding. |
| `LIVE_CANVAS_OBSERVED` | Observed in live Canvas. Evidence, not policy. |
| `HISTORICAL_PRECEDENT` | Older approved example. Reference only. |
| `IMPLEMENTED_CODE` | Enforced by repo code. |
| `PROPOSED_STANDARD` | Introduced by this workflow. Needs Owen's ratification. |
| `SUPERSEDED` | Replaced; do not copy forward. |
| `UNRESOLVED` | Cannot be settled from current evidence. |

**Golden rule:** never promote an observed pattern to permanent policy just because it exists. If the audit and the config disagree, the config wins until Owen says otherwise.

---

## 1. Non-negotiable boundaries

- Canvas is **GET-only** until an explicit deployment approval is recorded for that week.
- No publication, no assignment creation, no announcement send, no module or front-page change outside an approved deployment step.
- No student grades, submissions, rosters, parent accounts, or private records are read.
- Credentials come only from `scripts/canvas_llm_phase22/canvas_credentials.py`; the token is never printed or stored in the repo.
- The authoritative pacing tab is **`4A - Reagan`** in `2026-2027 FPK Pacing Guides`. The similarly named `4B - Reagan` tab belongs to another teacher/prep and is never used.
- Course identity is by **course ID + Reagan section**, never by title alone. Homeroom is **26429**, never the retired 26427.
- Blank pacing cells stay blank. Nothing is invented to fill them.
- Inactive quarter subject pages stay untouched (History in Q2/Q4, Science in Q1/Q3), except the approved History redirect.

---

## 2. Canonical identity and configuration

| Concern | Canonical source | Authority |
| --- | --- | --- |
| Teacher, class, room | `config/fpk/identity.json` | OWNER_APPROVED_POLICY |
| Pacing workbook/tab | `config/fpk/pacing-source.json` | OWNER_APPROVED_POLICY |
| Instructional weeks | `config/curriculum/canvas/instructional-weeks-2026-2027.json` | OWNER_APPROVED_POLICY |
| Course IDs | `config/curriculum/canvas-course-mappings.json` | OWNER_APPROVED_POLICY + LIVE verification |
| Agenda format | `config/curriculum/canvas/weekly-agenda-standard-2026-2027.json` | OWNER_APPROVED_POLICY |
| Agenda behavior rules | `config/curriculum/canvas/agenda-page-rules.json` | OWNER_APPROVED_POLICY |
| Assessment/announcement policy | `config/curriculum/canvas/assessment-announcement-policy-2026-2027.json` | OWNER_APPROVED_POLICY |
| Weekly update contract | `config/curriculum/canvas/weekly-update-announcement-contract-2026-2027.json` | OWNER_APPROVED_POLICY |
| Assignment routing | `config/curriculum/canvas/assignment-routing-contract-2026-2027.json` | OWNER_APPROVED_POLICY |
| Assignment policy gate | `scripts/canvas_llm_phase3/assignment_policy.py` | IMPLEMENTED_CODE |
| Assignment policy test | `tests/canvas-llm-workflow-assignment-policy-test.sh` | IMPLEMENTED_CODE |
| Math patterns | `config/curriculum/canvas/math-work-patterns-2026-2027.json` | OWNER_APPROVED_POLICY |
| Reading/Spelling patterns | `config/curriculum/canvas/reading-spelling-work-patterns-2026-2027.json` | OWNER_APPROVED_POLICY |
| Pacing translation | `config/curriculum/canvas/pacing-translation-rules-2026-2027.json` | OWNER_APPROVED_POLICY |
| Quarter activation | `config/curriculum/canvas/quarter-subject-activation-2026-2027.json` | OWNER_APPROVED_POLICY |
| Fact-test → Power Up map | `config/curriculum/math/saxon-math-5/fact-test-practice-map.json` | OWNER_APPROVED_POLICY |
| Homeroom newsletter content | `config/curriculum/canvas/homeroom-newsletter-content-2026-2027.json` | OWNER_APPROVED_POLICY |
| Birthday authorization | `config/curriculum/canvas/homeroom-birthday-authorization-2026-2027.json` | OWNER_APPROVED_POLICY |
| Historical audit | `.local/canvas-llm/weekly-consistency-audit-q1w6-q2w5/` | LIVE_CANVAS_OBSERVED |

---

## 3. Permanent weekly operating procedure

Ten stages. No stage may be skipped; no stage may silently borrow another stage's authority.

### Stage 1 — Source acquisition

1. Fresh-read the live pacing sheet (`gviz` CSV export, GET). Record the read timestamp.
2. Verify the active tab is `4A - Reagan` and the teacher cell is Owen Reagan.
3. Look up the week in `instructional-weeks-2026-2027.json`; verify Monday–Friday dates.
4. Read only Monday–Friday subject rows for that week.
5. Preserve blanks as blanks. Never infer content for a blank cell.

Output: raw pacing snapshot + normalized week JSON with provenance.

### Stage 2 — Canonical interpretation

1. Translate pacing tokens using `pacing-translation-rules` and the subject work-pattern files.
2. Build a `WeeklyPlan` with one entry per day per active subject.
3. Mark assessments deterministically (test, fact test, mastery test, checkout, spelling test, chapter test, quiz).
4. Derive required assignments through `assignment-routing-contract`.
5. Derive required announcements through the assessment policy and weekly update contract.
6. Record every derived value with `source` and `authority`.

Nothing in this stage may call a model to decide a number, date, course, group, or Power Up.

### Stage 3 — Teacher review

Present the complete Monday–Friday plan for every active subject:

- day-by-day In Class and At Home lines,
- assessments and their exact dates,
- planned assignments and categories,
- planned announcements and notice dates,
- unresolved items.

Wait for Owen's corrections and explicit approval. Corrections are recorded as structured learning examples (§12).

### Stage 4 — Artifact planning

Create a manifest with one entry per required object:

- agenda page (existing QxWx page only),
- assignment,
- assessment announcement,
- weekly subject update,
- Homeroom newsletter update,
- front-page action (when approved).

Each entry carries: course ID, target object ID (or `NEW` for a genuinely new assignment), title, intended action (`update`/`create`), duplicate identity key, and approval state.

### Stage 5 — Local generation

Generate all HTML and announcement drafts locally under `.local/canvas-llm/<week>-build-preview/`. Raw source snapshots and generated artifacts stay in separate directories. No Canvas call happens here.

### Stage 6 — Validation

Run every check and fail closed on any miss:

- pacing fidelity (token-by-token, per day),
- agenda wrapper/IDs/colors/day blocks,
- homework wording and ranges,
- assignment settings (group, points, grading, submission, due, published),
- announcement content and assessment dates,
- links (verified Canvas files only),
- scheduling (Friday 16:00 or approved prior instructional day),
- duplicate identity against live inventory,
- existing-object reconciliation (page exists, module position correct).

### Stage 7 — Teacher approval

Present the full deployment preview: every object, every change, before/after hashes, schedule. Approval is explicit and per-week. There is no implicit approval, no carry-over approval, and no "same as last week" shortcut.

### Stage 8 — Deployment

Only after approval:

1. Update existing pages in place. Never create a weekly page.
2. Create only assignments that do not already exist for that identity.
3. Update the intended announcement when it exists; create only when no intended object exists.
4. Schedule announcements at the approved time.
5. Set approved front pages (active subject pages; Homeroom newsletter page; History only when active or when the redirect is intentionally refreshed).
6. Record every request and ID.

### Stage 9 — Readback

GET every changed object and verify:

- page ID, body hash, published state, module placement;
- assignment ID, course, group, title, points, grading, submission, due date/time, `omit_from_final_grade`;
- announcement ID, title, message hash, published state, delayed-post time;
- front-page ID per course;
- no duplicate objects were introduced.

A readback mismatch is FAIL; report the exact object and stop.

### Stage 10 — Archive

Preserve under the week's local directory:

```text
pacing snapshot, normalized WeeklyPlan, approved HTML, assignment manifest,
announcement manifest, deployment report, before/after hashes, readback evidence
```

The archive is the reproducibility record. If it is missing, the week is not complete.

---

## 4. Agenda HTML standard

Authority: `OWNER_APPROVED_POLICY` from `weekly-agenda-standard-2026-2027.json`, with the Q2W2 date standardization (`LIVE_CANVAS_OBSERVED`, ratified by this workflow as `PROPOSED_STANDARD`).

### 4.1 Required shell

```html
<link rel="stylesheet" href="https://instructure-uploads.s3.amazonaws.com/account_111510000000000001/attachments/219636/canvas_global_app.css">
<div id="kl_wrapper_3" class="kl_circle_left kl_wrapper" style="border-style: none;">
  <div id="kl_banner" class="">
    <p style="color: #ffffff; background-color: #0065a7; text-align: center; margin: 0;">
      <span style="font-size: 18pt;">&nbsp;Weekly Agenda</span><br>
      <span style="font-size: 10pt;">Quarter {Q}, Week {W} | Monday, {Month D} through Friday, {Month D}</span>
    </p>
    <h3 style="background-color: #c51062; color: #ffffff; border-width: 0px !important; border-style: none !important; border-color: currentcolor !important;">Reminders</h3>
    <div style="width: 100%; padding-left: 15px;">
      <p>{assessment name} — {Weekday, Month D}</p>
    </div>
    <div id="kl_activities2" class="">…Monday…</div>
    <div id="kl_custom_block_4" class="">…Tuesday…</div>
    <div id="kl_custom_block_3" class="">…Wednesday…</div>
    <div id="kl_custom_block_2" class="">…Thursday…</div>
    <div id="kl_custom_block_1" class="">…Friday…</div>
  </div>
</div>
<script src="https://instructure-uploads.s3.amazonaws.com/account_111510000000000001/attachments/219635/canvas_global_app.js"></script>
```

Day block order and IDs are fixed. Each day block starts with its own blue `<h3>`; a heading is never nested inside another day block.

### 4.2 Day layout

| Situation | Layout |
| --- | --- |
| In Class + At Home both have content | `display:flex` row, two `width:49%` columns |
| Only In Class has content | single `width:100%` column, no empty At Home column |
| Reading/Spelling | left column holds `Reading` and `Spelling` sub-headings; right column holds `At Home` |
| Language Arts / History / Science | full-width `In Class` only |

`At Home` is the only allowed homework label. `Homework` is not used in the agenda.

**At Home policy** (`OWNER_APPROVED_POLICY`, decided 2026-11-14):

| Subject | Rule |
| --- | --- |
| Math | Include unfinished-classwork instructions where established. Include exact assigned homework where supported. Omit the entire At Home section when no homework exists. |
| Reading/Spelling | Same as Math: unfinished classwork where established, exact assigned reading homework where supported, omit the section when there is none. |
| Language Arts | Omit At Home when no homework is assigned. |
| Science | Omit At Home when no homework is assigned. |
| History | Omit At Home when no homework is assigned. |

Never invent homework. If the teacher-reviewed WeeklyPlan has no homework for a day, the day renders as full-width In Class with no At Home heading and no empty column.

### 4.3 Content rules

- Reminders contain assessment names and dates only. No study instructions, no resource links, no fact-skill detail.
- No invented content. Blank pacing cells produce no agenda item.
- Non-instructional days (holiday, no school) show exactly that fact, e.g. `Labor Day — No School`.
- Assessment names use the canonical forms: `Written Assessment N`, `Fact Assessment N`, `Mastery Test N`, `Fluency Checkout N`, `Spelling Test N`, `Chapter N Test`.
- Number ranges use en dashes in parent-facing text (`Problems 1–10`, `Lessons 51–60`).
- No `Reminders & Resources`, no resource section, no subject-agenda links, no study guides.
- Do not use Q2W5 Math as a template: its Thursday heading is nested inside Wednesday and Wednesday duplicates Lesson 46.
- At Home content is limited to the approved plan: unfinished-classwork instructions where established, and exact assigned homework where supported. No generic filler.

### 4.4 Page lifecycle

- One existing `QxWx` page per course per week. **Never create a weekly page.**
- Update in place; preserve the page ID.
- Verify unique identity before writing (title, slug, course, module position).
- Duplicate page → FAIL; do not create a replacement.
- Missing page → FAIL; do not create a replacement.

### 4.5 Module and front-page policy

- QxWx page stays in `2026-2027 Agenda Pages` at its established position.
- Active subject pages become the course front page when the week is activated (Friday 4:00 PM ET per rollover policy, or the approved owner-selected time).
- Inactive quarter subject pages keep their existing front page untouched.
- Homeroom newsletter page becomes the Homeroom front page at deployment (owner decision, this mission).

---

## 5. Assessment announcement procedures

All announcements use the Canvas stylesheet/script includes and the established greeting/closing. One intended announcement per event.

### 5.1 Math assessments

Authority: `OWNER_APPROVED_POLICY` — assessment policy `mathAssessment`.

Pairing:

- Written assessment = cumulative.
- Fact assessment = 40 facts of the mapped skill.
- Two separate gradebook assignments: `Written Assessments` and `Fact Assessments`.
- Normally same day.
- **One combined announcement.**

Required content, in order:

1. Greeting.
2. Written assessment name and date.
3. Explicit statement that the written assessment is cumulative.
4. Fact assessment name and date.
5. Exact fact skill (from the pacing fact test number).
6. Correct Power Up letter from `fact-test-practice-map.json#tests.N.powerUpCode`.
7. Verified Canvas Power Up PDF link (file must be fetched and confirmed; never invent an ID).
8. Closing.

Scheduling:

- Title template is `PROPOSED_STANDARD`; the pairing and required content are `OWNER_APPROVED_POLICY`.
- First notice ~5 days before (target 5, minimum 3).
- Reminder 1–2 days before.
- Send 4:00 PM ET; move earlier across weekends/holidays.
- If the window is compressed, send the notice that is still possible and record the exception. Never omit both.

Numbering: the announcement title includes both assessment names and the date, e.g. `Written Assessment 9 & Fact Assessment 9 — Thursday, November 19`. The title must contain both numbers.

### 5.2 Reading assessments

Authority: `OWNER_APPROVED_POLICY` — assessment policy `readingAssessment`.

Pairing:

- Reading Mastery Test N + Fluency Checkout N on the same day.
- Two separate assignments: `Assessments` (Mastery) and `Check Out` (Fluency).
- One combined announcement with two distinct sections.

Mastery Test section: review the correct lesson/story range; list only supported vocabulary, concepts, story details, and practiced skills. Never invent story titles or vocabulary.

Fluency Checkout section: use the owner-approved goal for the applicable checkout.

- Checkouts 1–7: **100 words in less than one minute with no more than 2 errors** (OWNER_APPROVED_POLICY).
- Checkouts 8–13: target `UNRESOLVED`; do not extrapolate. Ask Owen.

Checkout 14 does not exist.

Title: `Reading Mastery Test N & Fluency Checkout N — {Weekday, Month D}`.

### 5.3 Spelling tests — dual-course rule

Authority: `OWNER_APPROVED_POLICY`, decided 2026-11-14.

For every Spelling Test N, prepare exactly this object set:

| Course | Object | Title | Kind |
| --- | --- | --- | --- |
| Reading/Spelling **26442** | Assessment (group `Assessments`) | `RM4: Spelling Test N - Assessment` | Gradebook |
| Reading/Spelling **26442** | Announcement | `RM4: Spelling Test N - Announcement` | Family communication |
| Language Arts **28171** | Assessment (group `Assessments`) | `ELA4A Spelling Test N - Assessment` | Gradebook |

Rules:

- **No spelling announcement in Language Arts.** The Language Arts object is the assessment only.
- The Reading/Spelling announcement carries the family-facing spelling guidance; the Language Arts assessment is the gradebook mirror.
- Practice range: Lessons **N-4 through N-1** for Spelling Test N (supported range).
- Cumulative word list from `config/curriculum/spelling/cumulative-test-word-lists.json`; include only verified words.
- Test 25 is gated: no announcement or assignment without explicit owner approval.
- Historical placement of spelling assessments in Language Arts is **accepted**. It is not a defect and must not be repaired retroactively.
- First notice 4–5 days before; reminder 1–2 days before when the week allows.
- Canvas announcement title: `RM4: Spelling Test N - Announcement`; the body carries the exact date and practice guidance.

### 5.4 Language Arts (Shurley) assessments

Authority: `OWNER_APPROVED_POLICY` + `HISTORICAL_PRECEDENT`.

- Only a Shurley Chapter Test triggers an announcement. Checkups and Reviews do not.
- Title: `Shurley English Chapter N Test — {Weekday, Month D}`.
- First notice + reminder. Include the concrete skill list only when it is supported by the approved source.
- Do not expand unexplained pacing codes (`HG`, bare `N.M` beyond the approved translation).
- Classroom Practice is agenda-only (not a gradebook assignment and not an announcement trigger).

### 5.5 History and Science assessments

- Respect quarter activation: History Q1/Q3, Science Q2/Q4.
- Only announce when the pacing token is clearly a test/quiz.
- Science "Check" is not a quiz.
- Use only supported wording; do not manufacture a template where no live pattern exists.
- History in Q2/Q4: maintain the approved redirect message when the inactive page is refreshed; do not send instructional announcements.

---

## 6. Weekly subject update procedure

Authority: `OWNER_APPROVED_POLICY` — `weekly-update-announcement-contract-2026-2027.json`.

For every active subject, create or update **exactly one** weekly agenda announcement for the upcoming week. The weekly update is not a notification that a page exists; it must contain the complete verified agenda.

Required elements (`OWNER_APPROVED_POLICY`, decided 2026-11-14):

1. Brief previous-week recap.
2. Upcoming-week preview.
3. Message directing families to the updated Canvas page.
4. Complete verified upcoming agenda embedded in the announcement.
5. Appropriate closing.

Structure:

1. Greeting: `Good afternoon,`
2. Concise recap of the week completed (when appropriate).
3. Brief preview of upcoming instruction and assessments.
4. Transition: `The Canvas {Subject} page has been updated. Please see the upcoming week ahead.`
5. The **entire verified agenda HTML**, byte-for-byte as it appears on the page (same wrapper, all five days, Reminders, and every At Home section that the page renders).
6. `Have a great weekend!`
7. `Mr. Reagan`

Forbidden:

- replacing the agenda with a link;
- omitting a weekday, Reminders, or At Home;
- rebuilding the agenda separately from the page;
- adding unsupported information;
- sending two competing updates for the same week.

Scheduling:

- Friday 4:00 PM ET before the instructional week.
- If Friday is not instructional, use the prior instructional day.
- One announcement per active subject course, including Homeroom as its own family newsletter announcement.
- History only when active; Science only when active.
- If an announcement already exists for the week, update it in place; do not create a second one.

Validation: the embedded agenda hash must equal the live page agenda hash. The Q2W1 and Q2W5 Math mismatches are the cautionary examples.

### 6.1 Missed Friday deadline — ASAP delivery (OWNER_APPROVED_POLICY)

Approved 2026-11-15. Timezone: `America/New_York`.

When the normal Friday 4:00 PM weekly announcement deadline has passed, resolve delivery using the actual local date and time at deployment preparation — never a hardcoded date.

| Local time | Action |
| --- | --- |
| 08:00 through 19:59:59 | `PUBLISH_IMMEDIATELY` after deployment authorization |
| Before 08:00 | `SCHEDULE_TODAY_08_00` |
| 20:00 or later | `SCHEDULE_NEXT_DAY_08_00` |

```python
if time >= 08:00 and time < 20:00:
    action = "PUBLISH_IMMEDIATELY"
elif time < 08:00:
    action = "SCHEDULE_TODAY_08_00"
else:
    action = "SCHEDULE_NEXT_DAY_08_00"
```

Examples:

- Saturday 10:00 AM → immediate publication.
- Saturday 7:00 PM → immediate publication.
- Saturday 10:00 PM → Sunday 8:00 AM.
- Sunday 6:00 AM → Sunday 8:00 AM.
- Sunday 10:00 AM → immediate publication.
- Sunday 9:00 PM → Monday 8:00 AM.

Applies to: Math, Reading/Spelling, Language Arts, Science, and active History weekly updates, plus the Homeroom newsletter announcement.

Does **not** apply to: Math/Reading assessment first notices or reminders, Spelling assessment scheduling, or other custom announcements. Assessment reminders retain their separate five-day first-notice and two-day reminder policy at 4:00 PM ET.

Execution always requires explicit deployment authorization. The decision is recomputed at deployment time by `scripts/canvas_llm_phase3/announcement_scheduling.py`; the Q2W6 package records the preparation-time intent only.

---

## 7. Assignment standard — scoped Math/Reading preparation

Authority: `OWNER_APPROVED_POLICY`, decided **2026-11-17**. This supersedes the 2026-11-14 tests-only restriction.

**Automatically prepare gradebook assignments for tests/assessments explicitly identified in the approved pacing and the teacher-reviewed WeeklyPlan, AND for legitimate pacing-derived Math homework, Math classwork, Reading workbook classwork, and Reading comprehension work.**

Preparation is **not** publication. Teacher approval and post-write live readback remain mandatory for every object.

Never auto-create gradebook assignments for:

- quizzes,
- chapter activities,
- worksheets,
- investigations,
- projects,
- ordinary practice,
- Language Arts classroom practice,
- Science chapter work or quizzes,
- History activities,
- any unknown or ambiguous object.

Those items remain eligible for weekly agenda presentation. They are **not** gradebook objects unless Owen explicitly requests one with a complete structured approval.

### 7.1 Objects that do auto-prepare

| Archetype | Kind | Course | Group | Title |
| --- | --- | --- | --- | --- |
| Math lesson homework | `math_homework` / `homework_accuracy_grade` | 26404 | Homework/Class Work | `SM5: Lesson N Homework` |
| Math classwork | `math_classwork` / `classwork_accuracy_grade` | 26404 | Homework/Class Work | `SM5: Lesson N Classwork` |
| Reading workbook classwork | `reading_classwork` | 26442 | Homework | `RM4: {weekday} Workbook Classwork — Lesson N` |
| Reading comprehension | `reading_homework` | 26442 | Homework | `RM4: {weekday} Comprehension Questions — Lesson N` |
| Math written assessment | `written_assessment` | 26404 | Written Assessments | `SM5: Written Assessment N` |
| Math fact assessment | `fact_assessment` | 26404 | Fact Assessments | `SM5: Fact Assessment N` |
| Reading mastery test | `mastery_test` | 26442 | Assessments | `RM4: Mastery Test N` |
| Reading fluency checkout | `fluency_checkout` | 26442 | Check Out | `RM4: Fluency Checkout N` |
| Spelling test — Reading assessment | `spelling_test` | 26442 | Assessments | `RM4: Spelling Test N - Assessment` |
| Spelling test — LA assessment | `spelling_test` | 28171 | Assessments | `ELA4A Spelling Test N - Assessment` |
| Language Arts chapter test | `chapter_test` | 28171 | Assessments | `ELA4: Chapter N Test` |
| History test | `chapter_test` / `unit_test` | 28165 | Assignments | `HIST4: Chapter N Test` |
| Science unit test | `unit_test` | 28166 | Assignments | `SCI4: Unit Test — {unit}` |

Spelling also creates `RM4: Spelling Test N - Announcement` in 26442. There is no spelling announcement in 28171.

History chapter/unit assessments auto-prepare only when the reviewed WeeklyPlan explicitly marks them as tests and History is the active quarter subject. History remains inactive and protected in Q2. A chapter activity, worksheet, or review is agenda-only.

Generic `homework` and `classwork` are **not** auto-prepare kinds. Only the four subject-scoped kinds above are permitted, and only in their verified course/group.

### 7.2 Agenda-only items (no automatic gradebook object)

| Item | Course | Where it appears |
| --- | --- | --- |
| Math investigation | 26404 | Agenda In Class only |
| Language Arts classroom practice | 28171 | Agenda In Class only |
| Science chapter work / quiz | 28166 | Agenda In Class only |
| History chapter activity / worksheet | 28165 | Agenda In Class only |
| Any quiz, project, worksheet, review, checkup, or ordinary practice | any | Agenda only |

Math homework/classwork titles stay canonical and short. Put problem details (for example problems 1-10) in the assignment description, not the title. Reading carries the weekday in its canonical title.

### 7.3 Settings when an assignment is prepared

| Field | Value |
| --- | --- |
| Points | 100 |
| Grading type | Percent |
| Submission | On Paper |
| Final grade | Included (`omit_from_final_grade = false`) |
| Due time | 23:59 America/New_York |
| Due date | Same calendar day as the instructional day |
| Availability | No unlock/lock dates |
| Published | Preparation previews are not published; live assignment creation after teacher approval currently transmits `published=true` (teacher approval is the publication gate) |

**Paper homework rule:** ordinary paper homework assigned on a school day is due that same day at 11:59 PM ET.

### 7.4 Explicit owner request

If Owen explicitly requests an object the automatic policy does not cover, follow that instruction and its approval requirements. Record the request, the object, the approval, and the reason. The explicit request does not broaden the automatic policy to a batch of unrelated assignments.

### 7.5 Duplicate and semantic-duplicate protection

Exact identity: `course + kind + canonical title`. Before creating, GET the course assignments and match on identity. If an exact match exists, update it; never create a second object with the same identity.

Semantic identity: `course + kind family + lesson/test number`. A weekday or legacy-title difference (for example an existing Thursday Lesson 60 and a proposed Tuesday Lesson 60) is a **duplicate candidate**, not permission to POST another assignment and not permission to rename the existing object. Preserve the live assignment ID, due date, group, and user work, then surface an owner decision.

Unresolved pacing tokens (for example Math `test 9` or Thanksgiving/activity tokens) are preserved as questions. Never guess Written Assessment 9, Fact Assessment 9, or any speculative assignment from an ambiguous token.

### 7.6 Entrypoint inventory and protection

| Entrypoint | Role | Protection |
| --- | --- | --- |
| `scripts/canvas_llm_phase3/pacing_math.py` | Math WeeklyPlan translation | Filters assignment lists through `plan_gradebook_assignments`; canonical short titles + descriptions |
| `scripts/canvas_llm_phase3/pacing_reading.py` | Reading/Spelling translation | Filters lists; emits workbook/comprehension work and dual-course spelling assessments |
| `scripts/canvas_llm_phase3/pacing_translation.py` | LA/History/Science translation | Filters lists; Classroom Practice remains agenda-only |
| `scripts/canvas_llm_phase3/pacing_routing.py` | Auto-create routing decision | Delegates to the canonical gate with verified course/group |
| `scripts/canvas_llm_phase22/phase22_workstation.py` | Graded spec builder used by Phase 23/24/26 and live deployment | `_policy_filter_specs` keeps permitted scoped work and expands spelling to dual-course |
| `scripts/canvas_llm_phase22/assignment_draft_generator.py` | Draft preview generator | `gradebook_allowed` filters every draft |
| `scripts/canvas_llm_phase22/canvas_writer.py` | Live assignment POST | Refuses disallowed kinds/settings unless a structured owner approval matches |
| `scripts/canvas_llm_phase23/phase23_content_engine.py` | Weekly packet builder | Filters specs again in `build_assignments` |
| `scripts/canvas_llm_phase26/` | Deployment manifest, readiness, export | Omits/excludes disallowed assignments; counts only permitted objects |
| `scripts/canvas_llm_intake/` | Weekly intake + reconciliation | Policy gate before drafting; semantic duplicate review; no writes |
| `bin/canvas-week` | Read-only planning loop | Delegates to gated Phase 3 planners |
| `bin/canvas-launch` | Deployment wrapper | Delegates to Phase 22 spec builder and gated writer |
| `scripts/canvas_llm_deploy/coordinator.py` | Guarded production deployment | Policy + universal-settings check before `create_assignment` |
| `scripts/canvas_llm_deploy/preflight.py` | Duplicate preflight | Blocks exact, near, and semantic duplicate candidates |
| `scripts/canvas_llm_phase22/live_q1w2_deployment.py` | Historical Q1W2 live harness | **UNSUPPORTED** for the standard workflow; policy gate applies |
| `scripts/canvas-llm/canvas_learning_agent.py` | Phase 21D sandbox learning agent | **SANDBOX_ONLY**; explicit `--allow-writes` plus approval phrase, not a production path |

---

## 8. Homeroom newsletter procedure

Authority: `OWNER_APPROVED_POLICY` + explicit owner decision in this mission.

Architecture: **one rolling family newsletter, updated weekly in the existing QxWx Homeroom page slot**, which becomes the Homeroom course front page when deployed.

Dual role (`OWNER_APPROVED_POLICY`, decided 2026-11-14): the weekly Homeroom newsletter is **both** the Homeroom weekly agenda page **and** the Homeroom family announcement. Use the same approved content for both objects. One weekly newsletter, one page, one announcement.

Preserved design and content:

- approved gradient header, palette, and section cards;
- Important Dates;
- birthday section (authorized roster only);
- evergreen family sections;
- Family Quick Links;
- classroom updates;
- approved flyer links only.

Weekly procedure:

1. GET the live Homeroom page inventory + current front page.
2. Resolve the existing QxWx page. Do not create a page.
3. Start from the last approved newsletter body.
4. Update the week badge and date range.
5. Remove expired events; add newly approved upcoming dates.
6. Refresh the intro only with supported events.
7. Load birthdays from the owner-approved private roster; never from git, logs, or a model.
8. Ensure exactly one birthday section and one card per student.
9. Preserve all approved links; never add an empty or placeholder link, and never leave a blank flyer iframe.
10. Validate: one birthday section, unique section headings, no expired dates, no duplicate blocks, balanced HTML.
11. Deploy only after approval; update the page in place; publish the family announcement with the same approved content; set the page as the Homeroom front page; read back.

Cadence: **weekly rolling**, owner-approved 2026-11-14. `agenda-page-rules.json` and `canvas-course-mappings.json` were reconciled to `weekly` with `OWNER_APPROVED_POLICY` provenance. The earlier monthly record is superseded.

Birthday privacy: names and dates stay in the authorized private roster and the generated page; they never enter git, tests, logs, or model prompts.

---

## 9. Duplicate prevention and object identity

Announcement identity:

```text
course + announcement family + source event + assessment date + notice type
```

Examples:

```text
26404 | math_assessment | WA9+FA9 | 2026-11-19 | FIRST_NOTICE
26404 | math_assessment | WA9+FA9 | 2026-11-19 | REMINDER
26442 | reading_assessment | MT6+FCO6 | 2026-11-18 | FIRST_NOTICE
26404 | weekly_update | Q2W6 | 2026-11-16 | WEEKLY
```

Rules:

- **Create** only when no object with the identity exists.
- **Update in place** when it exists (same ID), preserving `posted_at` semantics where Canvas allows.
- **Do not duplicate** a weekly update because a page changed; update the existing announcement.
- **Do not backdate** new objects to fix history.
- If two objects already share an identity, stop and report; do not choose one silently.

Page identity: course + QxWx slug. One page only.

Assignment identity: course + archetype + canonical title. One object only.

---

## 10. Approval, deployment, and safety gates

| Gate | Required proof |
| --- | --- |
| G1 Teacher review | Owen approves the Monday–Friday plan |
| G2 Local build | Artifacts generated locally, no Canvas writes |
| G3 Validation | All checks PASS; zero unresolved content items |
| G4 Deployment approval | Explicit per-week approval naming the objects |
| G5 Deployment | Only the approved objects, only the approved times |
| G6 Readback | Every changed object re-GET and verified |
| G7 Archive | Complete evidence package saved locally |

Deployment never includes: creating weekly pages, changing inactive subjects, editing historical announcements, or modifying assignment groups.

If any gate fails, stop. Do not "fix forward" inside a deployment.

---

## 11. Readback verification

For every page:

- ID, course, slug, title, published, module ID/position, body hash, front-page state.

For every assignment:

- ID, course, group, title, points 100, grading percent, submission `on_paper`, due date/time 23:59 ET, `omit_from_final_grade=false`, published.

For every announcement:

- ID, course, title, message hash, published, `delayed_post_at`, no duplicate identity.

For the Homeroom newsletter:

- page ID, front-page true, one birthday section, no duplicate blocks, balanced wrapper.

Mismatch behavior: FAIL, report the object, stop. No partial-success claims.

---

## 12. Local model participation and teacher corrections

Deterministic system owns: pacing values, dates, course identity, assignment settings, assessment numbers, Power Up mappings, due dates, scheduling, object identity.

Local model may: translate terse entries, draft family-facing prose, match approved style, suggest improvements, explain differences between weeks.

Local model may not: change numbers, dates, courses, groups, Power Ups, due dates, schedules, or object identity; invent curriculum; select resources.

Every teacher correction becomes a structured learning example:

```json
{
  "source_entry": "7.5",
  "initial_interpretation": "Chapter 7, Lesson 5",
  "teacher_correction": "…",
  "approved_interpretation": "…",
  "subject": "language_arts",
  "week": "Q2W5",
  "provenance": "teacher review 2026-11-…",
  "approved_at": "…"
}
```

Learning examples are recorded, not auto-trained. A correction changes future output only after it is approved and the relevant rule/config is updated.

---

## 12.1 Announcement lifecycle and delivery verification (OWNER_APPROVED_POLICY)

Canonical states:

`DRAFT → TEACHER_APPROVED → SCHEDULED_PENDING → RELEASE_TIME_ELAPSED → POSTED_VERIFIED | DELIVERY_UNVERIFIED`

Plus `FAILED` and `CANCELLED`.

| State | Meaning |
| --- | --- |
| DRAFT | Local content, not approved |
| TEACHER_APPROVED | Owen approved content and intended delivery |
| SCHEDULED_PENDING | Canvas ID returned and a future `delayed_post_at` verified by GET |
| RELEASE_TIME_ELAPSED | Intended release passed; fresh GET required |
| POSTED_VERIFIED | Authoritative Canvas signal confirms release |
| DELIVERY_UNVERIFIED | Release passed, but teacher/admin evidence cannot establish student visibility |
| FAILED | Write rejected, object missing, duplicate identity, or verification failed |
| CANCELLED | Authorized cancellation confirmed |

Canvas semantics:

- Scheduled = `published=true` with a future `delayed_post_at`.
- `posted_at == created_at` does **not** prove premature publication.
- On release, Canvas rewrites `posted_at` (and `last_reply_at`) to the actual release instant and **retains** `delayed_post_at`. The `posted_at` transition is the publication signal.
- `delayed_post_at` alone cannot distinguish a scheduled announcement from a released one, before or after release.
- Future-scheduled announcements are returned to course administrators; admin active-feed membership is **not** student-visibility proof.
- Published announcements may reject `published=false` (HTTP 400). Do not toggle published or delete/recreate to repair scheduling without explicit owner authorization.

Release observation (`release_observed`):

- Informational publication indicator in the lifecycle evidence.
- True only when a fresh GET succeeded, the announcement exists, `posted_at` differs from `created_at`, `posted_at` is at or after the intended delayed release time, and content and identity checks pass.
- Records the intended release timestamp, the actual `posted_at`, the delta in seconds, and the evidence source (`CANVAS_POSTED_AT_TRANSITION`).
- **Never** promotes `DELIVERY_UNVERIFIED` to `POSTED_VERIFIED`. It confirms Canvas published the topic; it does not confirm student visibility.
- Immediate publication (no delayed time, or `posted_at == created_at`) is not a delayed release observation.
- Duplicate-check unavailability blocks release observation because identity is not independently verified.

Publication vs. visibility:

| Dimension | Established by |
| --- | --- |
| Canvas publication | Fresh GET + `posted_at` transition (`release_observed`) |
| Release observed | Intended release timestamp vs. actual `posted_at` |
| Student visibility | Independent student-side evidence only; never inferred from teacher/admin fields or admin-feed membership |
| Content integrity | Semantic HTML comparison and exact Canvas file IDs |
| Lifecycle state | Canonical evaluator; `DELIVERY_UNVERIFIED` without student-visibility evidence |

Post-release verification (GET-only):

1. Fresh GET of the exact announcement.
2. Confirm existence, course, and title.
3. Verify semantic content, including exact Canvas file IDs.
4. Compare intended release time with now.
5. Inspect available publication fields.
6. Record evidence, including `release_observed`.
7. Return `POSTED_VERIFIED` only with an authoritative release signal; otherwise `DELIVERY_UNVERIFIED`. `release_observed` alone is not an authoritative signal.

HTML normalization:

- Canvas may rewrite `/files/ID/...` to `/courses/COURSE/files/ID/...` and add `data-api-endpoint` / `data-api-returntype`.
- Compare semantic HTML after normalizing only these known Canvas transformations.
- Verify the exact file ID, course, and accessibility; never ignore meaningful text or link-target differences.

Writes are reconciled with separate counters for successful, rejected, unknown, total attempts, and GET requests. A request without a captured status is `UNKNOWN`; never invent a status.

Implementation: `scripts/canvas_llm_intake/scheduling.py`, `announcement_verification.py`, `write_ledger.py`.
Q2W6 evidence: `.local/canvas-llm/q2w6-deployment/` (Reading reminder 168496, Math reminder 168497; historical only).

Q2W6 historical reconciliation (from `.local/canvas-llm/q2w6-deployment/monitor/release-investigation-2026-11-15.json`, raw snapshots unchanged):

| Reminder | Course | Intended release | Actual `posted_at` | Canvas publication | Student visibility | Lifecycle |
| --- | ---: | --- | --- | --- | --- | --- |
| Reading `168496` | 26442 | `2026-11-15T21:00:00Z` | `2026-11-15T21:00:01Z` | CONFIRMED | UNVERIFIED | `DELIVERY_UNVERIFIED` |
| Math `168497` | 26404 | `2026-11-15T21:00:00Z` | `2026-11-15T21:00:01Z` | CONFIRMED | UNVERIFIED | `DELIVERY_UNVERIFIED` |

Both reminders retained `delayed_post_at` and `published=true` after release. Publication is confirmed; delivery to students is not independently verified.

---

## 12.2 Announcement monitor (OWNER_APPROVED_POLICY)

Command:

```bash
bin/chief-of-staff --announcement-status
```

Read-only. Reuses the canonical lifecycle, content verification, and write-ledger modules. It does not create, publish, delete, reschedule, or repair announcements.

Records live at `.local/canvas-llm/announcement-monitor/records.json`; snapshots are separate from deployment write history. Q2W6 seeds the two reminders (`168496`, `168497`) and writes a reference snapshot under `.local/canvas-llm/q2w6-deployment/monitor/`.

Status output separates the dimensions instead of collapsing them into one state:

```text
Canvas publication: CONFIRMED
Release observed: YES — posted_at 2026-11-15T21:00:01Z (+1.0s vs intended 2026-11-15T21:00:00Z)
Student visibility: NOT INDEPENDENTLY VERIFIED
Content integrity: PASS
Lifecycle: DELIVERY_UNVERIFIED
```

- **Canvas publication** is `CONFIRMED` only when `release_observed` is true; `NOT DUE` before the intended release; `NOT CONFIRMED` when no release transition is visible.
- **Student visibility** is `INDEPENDENTLY VERIFIED` only with authoritative student-side evidence (state `POSTED_VERIFIED`); otherwise `NOT INDEPENDENTLY VERIFIED`.
- **Content integrity** reports the semantic comparison result.
- `release_observed` is informational and never changes the lifecycle state.

Duplicate-check contract:

- A successful listing GET with an empty list means **zero duplicates**, but it does **not** verify the intended announcement identity.
- Identity passes only when the course inventory contains exactly one row with the expected announcement ID and exactly one row with the expected title, the same row satisfies both, and every row's course context matches. Zero matches or multiple matches fail identity and block release observation.
- `CanvasReadOnly.list_announcements` raises `CanvasTransportError` on HTTP or transport failure; it never converts an error into `[]`.
- `CanvasReadOnly.get_announcement` returns `None` only for HTTP 404 and raises on other failures.
- A duplicate-check failure, malformed listing entry, or unverified identity is recorded as a verification error and shown in `VERIFICATION ERRORS`. It does not produce a PASS, blocks release observation, and never silently prints `Verification errors: none`.

Monitoring behavior:

- Future announcements are checked only inside a 24-hour horizon and at most once per 15 minutes.
- Distant future announcements are not polled.
- After release, a fresh GET is required. A 60-minute post-release cooldown prevents repeated checks.
- Retry policy: transport failures, `408`, `429`, and `5xx` get bounded retries (2 retries, 3 attempts). Permanent `4xx` errors (401/403/400/422) are attempted once. Every attempt — success, 404, failure, retry, and duplicate listing — is counted in `Canvas GET requests`.
- Missing object, title drift, content drift, scheduled-timestamp drift, duplicate identity, and persistent errors surface as `FAILED` with an evidence note.
- No automatic repair is attempted.

`DELIVERY_UNVERIFIED` means the release time passed but teacher/admin credentials cannot establish student visibility. It is not a failure. Owen may need to confirm in Canvas or the classroom.

The existing Friday scheduler was **not modified**. A proposed future schedule is weekday 07:00 and 13:00 plus release-aware checks; installing or changing it requires Owen's approval.

---

## 13. Archive requirements

Every completed week keeps:

```text
.local/canvas-llm/<week>-build-preview/
  manifest.json            every object, ID, action, hash, schedule
  report.md                build report
  validation/              machine-readable checks
  source/                  raw pacing + raw Canvas snapshots
  <subject>/*.html         generated artifacts
```

Plus a deployment archive with before/after hashes and readback evidence. The historical audit shows why: Q1W9's audit directory is the only reason the Math page's late timestamp could be reconciled.

---

## 14. Historical lessons encoded as rules

| Lesson | Rule now |
| --- | --- |
| Q1W8–Q2W1 Reading/Spelling lost At Home columns | At Home present whenever homework exists; omitted entirely when none exists |
| Q2W2 changed subtitle and RS labels | One subtitle form, one RS sub-heading pattern |
| Q1W9 short "Agenda Updated" announcements | Weekly update must embed the full agenda |
| Q2W1/Q2W5 Math announcement ≠ page | Validate embedded agenda hash against the live page |
| Q1W6/Q2W2 reminters only | First notice + reminder, or record the exception |
| Spelling tests were placed in Language Arts only | Dual-course set: 26442 assessment + 26442 announcement + 28171 assessment; historical placement accepted and not repaired |
| Q2W5 Math nested Thursday heading | Day heading belongs to its own block; no template reuse |
| Q2W5 duplicate birthday fragment | One birthday section; balanced wrapper |
| Homeroom newsletter moved between surfaces | One weekly page slot; front page at deployment |
| Q1W6/Q2W3 page/pacing mismatches | Pacing is the source of truth; overrides must be explicit |
| Monthly cadence config vs weekly live | Weekly practice recorded; config update unresolved |
| Homework/classwork/quizzes became gradebook assignments | Tests-only auto-prepare; agenda-only for everything else |

---

## 15. Open owner decisions

See `.local/canvas-llm/weekly-consistency-audit-q1w6-q2w5/unresolved-decisions.json`.

Highlights:

1. Ratify the weekday subtitle form and update the machine-readable standard.
2. Ratify mandatory Reading/Spelling sub-headings.
3. Decide whether historical weekly-update gaps are left as history (recommended) or backfilled.
4. Confirm Q1W6/Q1W7/Q2W5 page-vs-pacing intent.
5. ~~Ratify weekly Homeroom cadence and update the monthly config.~~ Resolved 2026-11-14: configuration updated to weekly.

Resolved by the 2026-11-14 reconciliation and no longer open:

- gradebook assignments are tests only;
- spelling uses the dual-course object set;
- every active subject gets one weekly agenda announcement;
- At Home sections are omitted entirely when no homework exists;
- the Homeroom newsletter is both the weekly page and the family announcement;
- historical spelling placement in Language Arts is accepted and is not repaired.

Until the remaining five are answered, the workflow is `PROPOSED_STANDARD` with the reconciled rules binding as `OWNER_APPROVED_POLICY`.

### Technical follow-up (not an owner decision)

`scripts/canvas_llm_phase22/assignment_draft_generator.py` is migrated and filters every draft through the gate. Remaining legacy items: the Phase 22/23/24 monthly newsletter demos still serialize monthly objects (historical fixtures, not the weekly production path); the Phase 21D sandbox agent and Q1W2 live harness are sandbox/historical and excluded from the standard workflow. None is an assignment-policy bypass.
