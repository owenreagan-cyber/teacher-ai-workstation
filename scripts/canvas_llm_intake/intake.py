"""Canvas Weekly Intake orchestrator.

Reuses the Phase 3 pacing engine to produce a teacher-reviewable staging packet:

    fetch pacing -> normalize week -> translate subjects -> draft pages /
    assignments / reminders / announcements -> questions -> REVIEW.md

Writes only local staging artifacts under .local/canvas-llm/intake/. Canvas
reads are GET-only (page lookup + duplicate assignment check). No Canvas writes.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.canvas_llm_phase3 import constants as P3
from scripts.canvas_llm_phase3 import pacing_extractor as pe
from scripts.canvas_llm_phase3 import pacing_math as pm
from scripts.canvas_llm_phase3 import pacing_reading as prd
from scripts.canvas_llm_phase3 import pacing_translation as pt
from scripts.canvas_llm_phase3 import pacing_announcement as pa
from scripts.canvas_llm_phase3 import canvas_preview as cp
from scripts.canvas_llm_phase3 import week_workflow as wf
from scripts.canvas_llm_phase3 import assignment_policy as assignment_policy

from . import constants as C
from . import manifest as mf
from . import questions as qs
from . import week_resolution as wr
from . import teacher_input as ti
from . import approval as ap
from . import reminders as rem
from . import owner_overrides as oo
from . import owner_decisions as od
from . import assessment_announcements as aa
from . import policies as pol
from .canvas_readonly import CanvasReadOnly


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug_for(week_code: str) -> str:
    """Derive the canonical weekly page slug from the instructional-weeks export."""
    weeks = json.loads(P3.WEEKS_PATH.read_text(encoding="utf-8")).get("weeks", [])
    entry = next((w for w in weeks if w.get("code") == week_code), None)
    if not entry:
        return ""
    # sourcePath ends with e.g. "q2w2-october-19-23-2026.html" -> strip .html
    return entry.get("sourcePath", "").split("/")[-1].removesuffix(".html")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _content_hash(week_norm: dict[str, Any]) -> str:
    """Stable hash of pacing CONTENT only (week code, dates, days, unit context).

    Excludes the ``source`` metadata (which carries a fetch timestamp), so the
    hash is identical across regenerations of unchanged pacing.
    """
    content = {
        "week": week_norm.get("week", {}),
        "unitContext": week_norm.get("unitContext", {}),
        "days": week_norm.get("days", {}),
    }
    return _hash(json.dumps(content, sort_keys=True, ensure_ascii=False))


def _coerce_days(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Coerce a subject report's days into canvas_preview's {in_class, at_home}."""
    days: dict[str, dict[str, Any]] = {}
    for wd in C.WEEKDAYS:
        day = (report.get("days") or {}).get(wd, {})
        in_class = day.get("in_class") or day.get("lines") or []
        at_home = day.get("at_home")
        days[wd] = {
            "in_class": in_class if in_class else ["(no source)"],
            "at_home": (
                [item for item in at_home if item]
                if isinstance(at_home, list)
                else [at_home] if at_home else None
            ),
        }
    return days


def _apply_day_overrides(
    quarter: int,
    week: int,
    subject: str,
    days: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Apply active owner overrides to a subject's coerced day map.

    Overrides may set in_class, set/clear at_home, or mark a day blank/pending.
    Source snapshots are never touched; only the regenerated draft is affected.
    """
    overrides = oo.load_overrides(quarter, week)
    for wd in C.WEEKDAYS:
        rec = overrides.get(f"{subject}|{wd}")
        if not rec or not rec.get("active", True):
            continue
        status = rec.get("status")
        if status == oo.STATUS_OWNER_CONFIRMED_BLANK:
            days[wd] = {"in_class": [], "at_home": None}
            continue
        if status == oo.STATUS_PENDING_SOURCE:
            days[wd] = {"in_class": ["(pending)"], "at_home": None}
            continue
        in_class = rec.get("in_class")
        if in_class is not None:
            days[wd]["in_class"] = list(in_class) if in_class else ["(no source)"]
        at_home = rec.get("at_home")
        if at_home is not None:
            days[wd]["at_home"] = [at_home] if at_home else None
    return days


def build_intake(
    *,
    quarter: int,
    week: int,
    fresh: bool = True,
    canvas: CanvasReadOnly | None = None,
    include_canvas_context: bool = True,
    normalized_override: dict[str, Any] | None = None,
    source_meta_override: dict[str, Any] | None = None,
    page_lookup_override: dict[str, Any] | None = None,
    assignment_classifications: dict[str, str] | None = None,
    decisions_override: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
    owner_publication_time: str | None = None,
    notice_times: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run the full intake for one week and persist the staging packet.

    Returns a summary dict. No Canvas writes occur.

    ``normalized_override`` + ``page_lookup_override`` +
    ``assignment_classifications`` allow faithful offline regeneration from an
    already-staged source snapshot (the source snapshot itself is never
    modified). ``decisions_override`` allows deterministic tests without local
    state.
    """
    week_code = wr.week_code_for(quarter, week)
    m = mf.new_manifest(
        quarter=quarter,
        week=week,
        week_code=week_code,
        date_range={},
    )

    # ---- 1. Source fetch + normalize (reuse Phase 3) ---------------------
    if normalized_override is None:
        rows, meta = pe.fetch_pacing(fresh=fresh)
        week_norm = pe.extract_week(rows, week_code, meta)
    else:
        week_norm = normalized_override
        meta = source_meta_override or (week_norm.get("source") or {})
    m["source_retrieved_at"] = meta.get("readTimestampUtc") or _now()
    # Content-only hash (excludes the timestamp-bearing ``source`` metadata) so
    # the source hash is STABLE across regenerations of identical pacing. This
    # is what makes stale-edit detection and UNCHANGED-delta detection reliable.
    m["source_hash"] = _content_hash(week_norm)
    m["date_range"] = {
        "start": week_norm.get("week", {}).get("startDate", ""),
        "end": week_norm.get("week", {}).get("endDate", ""),
    }
    mf.advance_status(m, "NORMALIZED")

    d = mf.staging_dir(quarter, week)
    src_dir = d / "source"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "pacing-snapshot.json").write_text(
        json.dumps({
            "retrieved_at": m["source_retrieved_at"],
            "spreadsheet_id": P3.SPREADSHEET_ID,
            "tab": "4A - Reagan",
            "normalized": week_norm,
            "hash": m["source_hash"],
        }, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (d / "normalized").mkdir(parents=True, exist_ok=True)
    (d / "normalized" / "week.json").write_text(
        json.dumps(week_norm, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # ---- 2. Active subjects ---------------------------------------------
    # Phase 3 reports reading + spelling separately; the intake models them as
    # one combined Reading/Spelling course (26442). Normalize + de-duplicate.
    phase3_active = wf.active_subjects(week_code, week_norm)
    _merge = {"reading": "reading_spelling", "spelling": "reading_spelling"}
    active: list[str] = []
    for s in phase3_active:
        key = _merge.get(s, s)
        if key not in active:
            active.append(key)
    m["subjects"] = {s: {"state": "PENDING"} for s in active}

    # Auditable owner decisions (e.g. a stale Science unit-test rename). Loaded
    # before drafting so the page, reminders, announcement, and assignment all
    # consume the same record. Source snapshots are never modified.
    decisions = (
        decisions_override if decisions_override is not None
        else od.load_decisions(quarter, week)
    )
    science_override = od.science_assessment_override(decisions)
    # Semantic decisions (Math "Test 8" -> WA8/FA8) touch a working copy only.
    # week_norm has already been hashed and written; this copy is not saved
    # back over the source snapshot.
    working_week, semantic_applications = od.apply_translation_working_copy(week_norm, decisions)
    m["semantic_applications"] = semantic_applications

    # ---- 3. Translate + draft per subject --------------------------------
    subject_reports: dict[str, dict[str, Any]] = {}
    assignments: list[dict[str, Any]] = []
    drafts_dir = d / "drafts"
    drafts_dir.mkdir(parents=True, exist_ok=True)
    pages: dict[str, Any] = {}

    for subject in active:
        report = _translate_subject(subject, working_week)
        if subject == "math":
            report = _apply_math_semantic_display(report, decisions, semantic_applications)
        subject_reports[subject] = report
        m["subjects"][subject]["deterministic"] = report.get("deterministic", False)
        m["subjects"][subject]["unresolved"] = len(report.get("unresolved") or [])
        # Reading/Spelling carries its assignments under reading.* / spelling.*.
        sub_assignments = list(report.get("assignments") or [])
        if subject == "reading_spelling":
            sub_assignments = list((report.get("reading") or {}).get("assignments") or [])
            sub_assignments += list((report.get("spelling") or {}).get("assignments") or [])
        for a in sub_assignments:
            norm = _normalize_assignment(subject, a)
            if not _assignment_policy_allows(subject, norm):
                continue
            if assignment_classifications is not None:
                norm["duplicate_classification"] = assignment_classifications.get(
                    norm["title"], "UNVERIFIED"
                )
            assignments.append(norm)

    # Owner-directed Science assessment assignment (manual-only course). It is
    # only created when an auditable owner decision exists; there is never a
    # second speculative Science assignment.
    science_proposal = aa.science_assignment_proposal(week_norm, science_override)
    if science_proposal is not None:
        norm = _normalize_assignment("science", science_proposal)
        if not _assignment_policy_allows("science", norm):
            science_proposal = None
        else:
            if assignment_classifications is not None:
                norm["duplicate_classification"] = assignment_classifications.get(
                    norm["title"], "UNVERIFIED"
                )
            else:
                norm["duplicate_classification"] = "UNVERIFIED"
            assignments.append(norm)

    # Page HTML + assignments files. Capture the agenda HTML per subject so the
    # announcement's agenda_hash binds to the exact page HTML (§26 invariant).
    # Owner overrides (day-level in_class/at_home/status) are applied here so
    # page + announcement + reminder drafts reflect Owen's edits.
    page_html: dict[str, str] = {}
    for subject in active:
        report = subject_reports[subject]
        days = _coerce_days(report)
        days = _apply_day_overrides(quarter, week, subject, days)
        reminders = _reminders_for(working_week, subject, quarter=quarter, week=week,
                                   science_override=science_override)
        if subject == "reading_spelling":
            html = cp.build_combined_reading_spelling_html(
                week_code,
                _apply_day_overrides(quarter, week, "reading_spelling", _coerce_days(report.get("reading", {}))),
                _apply_day_overrides(quarter, week, "spelling", _coerce_days(report.get("spelling", {}))),
                reminders=reminders,
            )
            fname = "reading-page.html"
        else:
            html = cp.build_agenda_html(week_code, days, reminders=reminders)
            fname = f"{subject}-page.html"
        (drafts_dir / fname).write_text(html, encoding="utf-8")
        page_html[subject] = html
        pages[subject] = {
            "file": f"drafts/{fname}",
            "body_chars": len(html),
            "reminders": reminders,
            "agenda_hash": _hash(html),
        }


    # ---- 4. Announcements (weekly-update drafts; no POST) -----------------
    announcements = _draft_weekly_announcements(working_week, subject_reports, pages, page_html)
    (drafts_dir / "announcements.json").write_text(
        json.dumps(announcements, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # ---- 4b. Assessment announcements (drafts only; no POST) --------------
    # Reading, fluency, spelling, science, and the Math/Language Arts
    # two-notice pairs. A stored owner time is applied only to the notice
    # whose duplicate identity matches. Future policy times are not replaced.
    stored_times = load_owner_publication_times(quarter, week)
    if owner_publication_time is None:
        owner_publication_time = stored_times.get("release")
    if notice_times is None:
        notice_times = dict(stored_times.get("notices") or {})
    assessment_reminders: list[dict[str, Any]] = []
    paired_notices = aa.draft_two_notice_announcements(
        working_week, source_hash=m["source_hash"], decisions=decisions, now=now,
        notice_times=notice_times,
    )
    covered_math_dates = {
        item.get("assessment_date")
        for item in paired_notices
        if item.get("family") == "math_assessment"
    }
    for reminder in rem.draft_math_assessment_reminders(working_week):
        if reminder.get("assessment_date") not in covered_math_dates:
            assessment_reminders.append(reminder)
    assessment_reminders += aa.draft_assessment_announcements(
        working_week, source_hash=m["source_hash"], decisions=decisions,
    )
    assessment_reminders += paired_notices
    aa.annotate_unscheduled_reminders(
        assessment_reminders, now=now, notice_times=notice_times,
    )
    (drafts_dir / "assessment-reminders.json").write_text(
        json.dumps(assessment_reminders, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # ---- 4c. Student-facing policy audit (fail closed) --------------------
    # Thales Academy does not provide study guides for any class. Reject both
    # promises/references and negative disclaimers before anything can be
    # approved or published.
    policy_texts: dict[str, str] = {}
    for subject_name, html in page_html.items():
        policy_texts[f"{subject_name}:page"] = html
    for assignment in assignments:
        policy_texts[f"assignment:{assignment.get('title', '')}"] = " ".join(
            str(assignment.get(key, ""))
            for key in ("title", "description", "student_instructions")
        )
    for announcement in announcements:
        policy_texts[f"weekly_announcement:{announcement.get('course', '')}"] = " ".join(
            str(announcement.get(key, ""))
            for key in (
                "title", "greeting", "week_in_review", "next_week_overview",
                "transition", "closing",
            )
        ) + page_html.get(_subject_key(announcement.get("course", "")), "")
    for reminder in assessment_reminders:
        policy_texts[f"assessment_announcement:{reminder.get('title', '')}"] = " ".join(
            str(reminder.get(key, ""))
            for key in ("title", "body", "preparation", "assessment_title")
        )
    pol.assert_clean_student_facing_texts(policy_texts)

    # ---- 5. Canvas GET-only context (page lookup + duplicate prevention) --
    page_lookup: dict[str, Any] = {}
    dup_check: dict[str, Any] = {}
    if page_lookup_override is not None:
        # Offline regeneration: reuse the previously resolved page ids. No
        # Canvas GET occurs and no id is invented.
        page_lookup = dict(page_lookup_override)
        pages["page_lookup"] = page_lookup
    elif canvas is not None and include_canvas_context:
        slug = _slug_for(week_code)
        for subject in active:
            cid = _course_id(subject)
            if cid is None:
                page_lookup[subject] = {"status": "NO_COURSE_MAPPING"}
                continue
            found = canvas.find_page(cid, slug)
            if found is not None:
                page_lookup[subject] = {
                    "status": "FOUND",
                    "course_id": cid,
                    "page_id": found.get("page_id"),
                    "url": found.get("url"),
                    "front_page": found.get("front_page"),
                }
            else:
                page_lookup[subject] = {"status": "MISSING_OR_AMBIGUOUS", "course_id": cid, "slug": slug}
            existing = canvas.list_assignments(cid)
            for a in [x for x in assignments if x["course_id"] == cid]:
                key = a["title"]
                exact_matches = [
                    item for item in existing
                    if item.get("name") == key
                ]

                semantic_key = assignment_policy.semantic_identity(key)
                semantic_matches = [
                    item for item in existing
                    if item.get("name") != key
                    and semantic_key is not None
                    and assignment_policy.semantic_identity(
                        item.get("name") or ""
                    ) == semantic_key
                ]

                if (
                    len(exact_matches) > 1
                    or len(semantic_matches) > 1
                    or (exact_matches and semantic_matches)
                ):
                    classification = "DUPLICATE"
                elif exact_matches:
                    classification = "EXISTS_EXACT"
                elif semantic_matches:
                    classification = "SEMANTIC_MATCH_REVIEW"
                else:
                    classification = "NEW_PROPOSAL"

                a["duplicate_classification"] = classification

                if exact_matches or semantic_matches:
                    a["duplicate_existing_ids"] = [
                        item["id"]
                        for item in exact_matches + semantic_matches
                        if item.get("id") is not None
                    ]
            dup_check[subject] = {
                "existing_assignment_count": len(existing),
                "proposed": sum(1 for a in assignments if a["course_id"] == cid),
            }
        pages["page_lookup"] = page_lookup

    announcements = _finalize_weekly_announcements(
        announcements, week_norm=week_norm, page_html=page_html, page_lookup=page_lookup,
        now=now, owner_publication_time=owner_publication_time,
    )
    (drafts_dir / "announcements.json").write_text(
        json.dumps(announcements, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # ---- 6. Questions + teacher input ------------------------------------
    questions = qs.generate_questions(
        week=week_norm,
        subject_reports=subject_reports,
        assessment_events=[],
        reminder_events=[],
    )

    # Apply teacher input: answer questions, reject/restore assignments, add
    # reminders, replace announcement wording. Source + normalized source are
    # never modified.
    teacher_input = ti.load_input(quarter, week)
    questions = qs.apply_question_answers(questions, teacher_input.get("question_answers", {}))
    rejections = {
        a for _sub, block in teacher_input.get("subjects", {}).items()
        for a in block.get("reject_assignments", [])
    }
    assignments = [a for a in assignments if a["title"] not in rejections]

    # Export only the final teacher-filtered and reconciled assignments.
    (drafts_dir / "assignments.json").write_text(
        json.dumps(assignments, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    for subject in active:
        block = teacher_input.get("subjects", {}).get(subject, {})
        for r in block.get("add_reminder", []):
            pages[subject]["reminders"].append(r)
        if block.get("replace_announcement"):
            for ann in announcements:
                if ann["course"] == _subject_label(subject):
                    ann["transition"] = block["replace_announcement"]

    qs.write_questions(quarter, week, questions)
    m["questions"] = [q["question_id"] for q in questions]
    open_questions = qs.unresolved_questions(questions)

    # ---- 7. Approvals + READY_TO_PUBLISH gate -----------------------------
    approvals = ap.load_approvals(quarter, week, active)
    # Invalidate any approval whose artifact OR source changed (hash binding).
    draft_hashes = _draft_hashes(active, subject_reports, assignments, announcements, pages, assessment_reminders)
    for subject in active:
        ap.invalidate_if_stale(approvals, subject=subject,
                               draft_hashes=draft_hashes.get(subject, {}),
                               source_hash=m.get("source_hash"))
    ap.save_approvals(quarter, week, approvals)

    # Blocking question: any OPEN question that blocks publish (marker semantics
    # or ambiguous token). For Q2W2 the FA6* marker is the blocking one.
    has_blocking = bool(open_questions) or any(
        a.get("duplicate_classification") in {
            "DUPLICATE", "SEMANTIC_MATCH_REVIEW", "UNVERIFIED"
        }
        for a in assignments
    )
    artifacts = {s: {"page", "announcement"} for s in active}
    for s in active:
        if any(a["course"] == s for a in assignments):
            artifacts[s].add("assignments")
    # Assessment reminders require approval when drafted for a subject.
    reminder_courses = {r["course"] for r in assessment_reminders}
    for s in active:
        if _subject_label(s) in reminder_courses:
            artifacts[s].add("assessment_reminder")
    ready, blockers = ap.ready_to_publish(
        approvals, subjects=active, has_blocking_questions=has_blocking, artifacts=artifacts,
    )
    blockers.extend(od.semantic_publication_blockers(semantic_applications))
    blockers.extend(
        f"assignment {a.get('title')!r}: "
        f"{a.get('duplicate_classification')} requires reconciliation"
        for a in assignments
        if a.get("duplicate_classification") in {
            "DUPLICATE", "SEMANTIC_MATCH_REVIEW", "UNVERIFIED"
        }
    )
    known_identities = {item.get("duplicate_identity") for item in assessment_reminders}
    for identity in notice_times or {}:
        if identity not in known_identities:
            blockers.append(f"owner time does not match a notice identity: {identity}")
    if blockers:
        ready = False

    # ---- 8. Finalize manifest + review ------------------------------------
    mf.advance_status(m, "DRAFTED")
    if open_questions:
        mf.advance_status(m, "NEEDS_INPUT")
    elif ready:
        mf.advance_status(m, "READY_TO_PUBLISH")
    else:
        mf.advance_status(m, "READY_FOR_REVIEW")
    m["page_lookup"] = page_lookup
    m["assignment_count"] = len(assignments)
    m["announcement_count"] = len(announcements)
    m["assessment_reminder_count"] = len(assessment_reminders)
    m["approval_summary"] = _approval_summary(approvals)
    m["ready_to_publish"] = ready
    m["publish_blockers"] = blockers
    mf.save_manifest(quarter, week, m)

    _write_review(
        quarter, week, m, subject_reports, assignments, announcements, questions,
        pages, approvals, ready, blockers, page_lookup, assessment_reminders,
    )

    return {
        "week_code": week_code,
        "quarter": quarter,
        "week": week,
        "date_range": m["date_range"],
        "status": m["status"],
        "source_hash": m["source_hash"],
        "active_subjects": active,
        "pages": pages,
        "assignment_count": len(assignments),
        "announcement_count": len(announcements),
        "assessment_reminder_count": len(assessment_reminders),
        "open_questions": len(open_questions),
        "answered_questions": len(questions) - len(open_questions),
        "ready_to_publish": ready,
        "publish_blockers": blockers,
        "draft_hashes": draft_hashes,
        "canvas_writes": 0,
    }


_SUBJECT_LABELS = {
    "math": "Math",
    "reading_spelling": "Reading/Spelling",
    "language_arts": "Language Arts",
    "science": "Science",
    "history": "History",
}


def _subject_label(subject: str) -> str:
    return _SUBJECT_LABELS.get(subject, subject)


def _subject_key(label: str) -> str:
    for key, value in _SUBJECT_LABELS.items():
        if value == label:
            return key
    return label.lower().replace("/", "_").replace(" ", "_")


def _draft_hashes(
    active: list[str],
    subject_reports: dict[str, dict[str, Any]],
    assignments: list[dict[str, Any]],
    announcements: list[dict[str, Any]],
    pages: dict[str, Any],
    assessment_reminders: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, str]]:
    """Compute a draft hash per subject granularity for approval binding."""
    reminders = assessment_reminders or []
    hashes: dict[str, dict[str, str]] = {}
    for subject in active:
        # Page hash binds to the FULL rendered page HTML (reminders are a proxy;
        # the page_html dict already holds agenda_hash). Prefer the full body hash
        # when available so an edit to In Class/At Home actually invalidates page approval.
        page_hash = pages.get(subject, {}).get("agenda_hash") or _hash(
            json.dumps(pages.get(subject, {}).get("reminders", []), sort_keys=True))
        sub_assignments = [a for a in assignments if a["course"] == subject]
        assign_hash = _hash(json.dumps(sub_assignments, sort_keys=True, ensure_ascii=False))
        ann = next((a for a in announcements if a["course"] == _subject_label(subject)), None)
        ann_hash = _hash(json.dumps(ann or {}, sort_keys=True, ensure_ascii=False))
        # Assessment reminder hash: bind to all reminders drafted for this subject.
        sub_rems = [r for r in reminders if r.get("course") == _subject_label(subject)]
        rem_hash = _hash(json.dumps(sub_rems, sort_keys=True, ensure_ascii=False)) if sub_rems else ""
        hashes[subject] = {
            "page": page_hash,
            "assignments": assign_hash,
            "announcement": ann_hash,
            "assessment_reminder": rem_hash,
        }
    return hashes


def _approval_summary(approvals: dict[str, Any]) -> dict[str, Any]:
    """Compact per-subject approval state for the manifest."""
    out: dict[str, Any] = {}
    for s, entry in (approvals.get("subjects") or {}).items():
        out[s] = {g: entry.get(g, {}).get("state", "PENDING") for g in ap.GRANULARITIES}
    return out


def _course_id(subject: str) -> int | None:
    mapping = {
        "math": "math",
        "reading_spelling": "reading",
        "language_arts": "language-arts",
        "science": "science",
        "history": "history",
    }
    return C.course_id_for_subject(mapping.get(subject, subject))


def _apply_math_semantic_display(
    report: dict[str, Any],
    decisions: list[dict[str, Any]],
    applications: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Show owner assessment names only when that decision was applied."""
    applied_ids = {
        record.get("decision_id")
        for record in applications or []
        if record.get("applied") is True and record.get("conflict") is not True
    }
    for decision in od.semantic_decisions(decisions, subject="math"):
        if decision.get("decision_id") not in applied_ids:
            continue
        day_name = decision.get("day") or ""
        day = (report.get("days") or {}).get(day_name)
        if not isinstance(day, dict):
            continue
        if decision.get("date") and day.get("date") and decision.get("date") != day.get("date"):
            continue
        if decision.get("source_value") and day.get("source_value") not in (None, "", decision.get("source_value")):
            if day.get("source") not in (None, "", decision.get("source_value"), decision.get("owner_value")):
                continue
        labels = [decision.get("written_title"), decision.get("fact_title")]
        labels = [str(label) for label in labels if label]
        if not labels:
            continue
        day["in_class"] = labels
        day["semantic_decision_id"] = decision.get("decision_id", "")
        day["source_value"] = decision.get("source_value", day.get("source"))
    return report


def load_owner_publication_times(quarter: int, week: int) -> dict[str, Any]:
    """Read owner-selected times. Missing file means no time was selected."""
    path = mf.staging_dir(quarter, week) / "planner" / "owner-publication-times.json"
    if not path.exists():
        return {"release": None, "notices": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"release": None, "notices": {}}
    if not isinstance(data, dict):
        return {"release": None, "notices": {}}
    notices = data.get("notices") if isinstance(data.get("notices"), dict) else {}
    return {"release": data.get("release"), "notices": dict(notices)}


def _finalize_weekly_announcements(
    announcements: list[dict[str, Any]],
    *,
    week_norm: dict[str, Any],
    page_html: dict[str, str],
    page_lookup: dict[str, Any],
    now: datetime | None,
    owner_publication_time: str | None,
) -> list[dict[str, Any]]:
    """Store the exact composed family message on each weekly announcement."""
    from scripts.canvas_llm_deploy.plan import compose_announcement_body
    from scripts.canvas_llm_rollover.schedule import resolve_publication_time

    week_code = (week_norm.get("week") or {}).get("code", "")
    week_start = (week_norm.get("week") or {}).get("startDate", "")
    publication = None
    if week_start:
        publication = resolve_publication_time(
            week_start, now=now, owner_selected_at=owner_publication_time,
        )
    for item in announcements:
        subject = _subject_key(item.get("course", ""))
        html = page_html.get(subject, "")
        message = compose_announcement_body(item, html)
        item["message"] = message
        item["message_hash"] = _hash(message)
        item["course_id"] = _course_id(subject)
        item["page_id"] = (page_lookup.get(subject) or {}).get("page_id")
        item["week_code"] = week_code
        item["approval_state"] = "PENDING"
        item["preview_only"] = True
        if publication and publication.get("requires_owner_time"):
            item["schedule_state"] = "OWNER_TIME_REQUIRED"
            item["scheduled"] = False
            item["delayed_post_at"] = None
        elif publication:
            item["schedule_state"] = "FUTURE_SCHEDULED"
            item["scheduled"] = True
            item["delayed_post_at"] = publication.get("scheduled_at")
        else:
            item["schedule_state"] = "BLOCKED"
            item["scheduled"] = False
            item["delayed_post_at"] = None
        item["duplicate_identity"] = pa.announcement_identity(
            item.get("course", ""), "weekly_update", week_code, week_start or item.get("course", ""), "WEEKLY",
        )
    return announcements


def _translate_subject(subject: str, week_norm: dict[str, Any]) -> dict[str, Any]:
    if subject == "math":
        return pm.translate_math_week(week_norm)
    if subject == "reading_spelling":
        return prd.translate_reading_spelling_week(week_norm)
    if subject == "language_arts":
        return pt.translate_subject_week(week_norm, "language_arts")
    if subject == "science":
        return pt.translate_subject_week(week_norm, "science")
    if subject == "history":
        return pt.translate_subject_week(week_norm, "history")
    return {"subject": subject, "deterministic": False, "days": {}, "assignments": [], "unresolved": []}


def _assignment_policy_allows(subject: str, item: dict[str, Any]) -> bool:
    """Defense-in-depth gate before an assignment enters the intake bundle.

    Preparation is not publication: every item still requires teacher approval
    and a live readback before deployment.
    """
    if item.get("source_course_error"):
        return False
    title = item.get("title") or ""
    group = item.get("assignment_group") or ""
    kind = assignment_policy.classify_assignment(title=title, group=group)
    course = item.get("course_id")
    proposed = {
        "course": course,
        "kind": kind,
        "title": title,
        "assignment_group": group,
    }
    if not assignment_policy.auto_prepare_allowed(
        kind, course=course, group=group, proposed=proposed
    ):
        return False
    if assignment_policy.assignment_course_binding_errors(
        title=title, group=group, course_id=course, kind=kind
    ):
        return False
    expected_course = _course_id(subject)
    dual_spelling_ela = (
        subject == "reading_spelling"
        and isinstance(course, int)
        and not isinstance(course, bool)
        and course == 28171
        and title.strip().upper().startswith("ELA4A SPELLING TEST")
    )
    if course != expected_course and not dual_spelling_ela:
        return False
    return True


_COURSE_ID_TO_SUBJECT = {
    26404: "math",
    26442: "reading_spelling",
    28171: "language_arts",
    28165: "history",
    28166: "science",
    26429: "homeroom",
}


def _normalize_assignment(subject: str, a: dict[str, Any]) -> dict[str, Any]:
    """Normalize a proposed assignment to the canonical intake schema.

    Per-assignment source course binding is preserved so the dual-course
    Spelling set stays in 26442 (Reading/Spelling) and 28171 (Language Arts).
    """
    cid = _course_id(subject)
    course_label = subject
    source_course_error = None
    raw_course = a.get("course_id", a.get("course"))
    if raw_course is not None:
        raw_course_id = None
        if isinstance(raw_course, int) and not isinstance(raw_course, bool):
            raw_course_id = raw_course
        elif isinstance(raw_course, str) and raw_course.strip().isdigit():
            raw_course_id = int(raw_course.strip())
        if raw_course_id is None or raw_course_id not in _COURSE_ID_TO_SUBJECT:
            source_course_error = f"invalid source course identifier: {raw_course!r}"
            cid = None
        else:
            cid = raw_course_id
            course_label = _COURSE_ID_TO_SUBJECT[raw_course_id]
    due = a.get("due_date", "")
    group = a.get("assignment_group", "")
    kind = assignment_policy.classify_assignment(title=a.get("title", ""), group=group)
    item = {
        "course": course_label,
        "course_id": cid,
        "title": a.get("title", ""),
        "assignment_group": group,
        "policy_kind": a.get("policyKind") or kind,
        "description": a.get("description", ""),
        "due_date": due,
        "points_possible": a.get("points_possible", C.ASSIGNMENT_DEFAULTS["points_possible"]),
        "grading_type": a.get("grading_type", C.ASSIGNMENT_DEFAULTS["grading_type"]),
        "submission_types": a.get("submission_types", list(C.ASSIGNMENT_DEFAULTS["submission_types"])),
        "omit_from_final_grade": C.ASSIGNMENT_DEFAULTS["omit_from_final_grade"],
        "due_time": C.ASSIGNMENT_DEFAULTS["due_time"],
        "timezone": C.ASSIGNMENT_DEFAULTS["timezone"],
        "student_instructions": a.get("student_instructions", ""),
        "source_reason": a.get("source_reason") or a.get("authority", "OWNER_POLICY"),
        "confidence": "high" if a.get("authority") == "OWNER_POLICY" else "medium",
        "requires_teacher_approval": True,
        "preview_only": True,
    }
    if source_course_error:
        item["source_course_error"] = source_course_error
    if a.get("owner_decision_id"):
        item["owner_decision_id"] = a["owner_decision_id"]
    if a.get("provenance"):
        item["provenance"] = a["provenance"]
    item["draft_hash"] = _hash(json.dumps(item, sort_keys=True, ensure_ascii=False))
    return item


def _reminders_for(
    week_norm: dict[str, Any],
    subject: str,
    *,
    quarter: int | None = None,
    week: int | None = None,
    science_override: dict[str, Any] | None = None,
) -> list[str]:
    """Source-derived Reminders block for one subject (never an empty box)."""
    if science_override is None and quarter is not None and week is not None:
        science_override = od.science_assessment_override(od.load_decisions(quarter, week))
    return rem.weekly_reminders(week_norm, subject, science_override=science_override)


def _draft_weekly_announcements(
    week_norm: dict[str, Any],
    subject_reports: dict[str, dict[str, Any]],
    pages: dict[str, Any],
    page_html: dict[str, str],
) -> list[dict[str, Any]]:
    """Draft one weekly-update announcement per active course (no POST).

    ``agenda_hash`` binds to the exact staged page HTML, so
    ``weekly_update_agenda_hash == page_agenda_hash`` (§26 invariant).
    """
    week_code = week_norm.get("week", {}).get("code", "")
    labels = {
        "math": "Math",
        "reading_spelling": "Reading/Spelling",
        "language_arts": "Language Arts",
        "science": "Science",
        "history": "History",
    }
    # Subject-isolated narrative (lazy import avoids an intake <-> rollover cycle).
    from scripts.canvas_llm_rollover import narrative as _narrative
    prior_norm = _prior_week_norm(week_norm)
    out: list[dict[str, Any]] = []
    for subject in subject_reports:
        label = labels.get(subject, subject)
        agenda_hash = _hash(page_html.get(subject, ""))
        item = {
            "course": label,
            "title": f"{label} Canvas Weekly Update",
            "greeting": "Good afternoon,",
            "week_in_review": _narrative.week_in_review(subject, prior_norm),
            "next_week_overview": _narrative.next_week_overview(subject, week_norm),
            "transition": f"The Canvas {label} page has been updated. Please see the upcoming week ahead.",
            "closing": "Have a great weekend!\n\nMr. Reagan",
            "agenda_hash": agenda_hash,
            "page_agenda_hash": pages.get(subject, {}).get("agenda_hash", ""),
            "hash_consistent": agenda_hash == pages.get(subject, {}).get("agenda_hash", ""),
            "preview_only": True,
        }
        # Bind the full composed message (greeting + narratives + transition +
        # exact agenda HTML + closing) so the staged artifact carries the same
        # content hash the deployment/rollover layer will verify.
        from scripts.canvas_llm_deploy.plan import compose_announcement_body
        item["message_hash"] = _hash(compose_announcement_body(item, page_html.get(subject, "")))
        out.append(item)
    return out


def _prior_week_norm(week_norm: dict[str, Any]) -> dict[str, Any] | None:
    """Load the immediately-preceding instructional week's normalized data."""
    code = (week_norm or {}).get("week", {}).get("code", "")
    if not code:
        return None
    from . import week_resolution as _wr
    weeks = sorted(
        (w for w in _wr.load_weeks() if _wr._week_start(w) is not None),
        key=lambda w: _wr._week_start(w),
    )
    idx = next((i for i, w in enumerate(weeks) if w.get("code") == code), None)
    if idx is None or idx == 0:
        return None
    prev = weeks[idx - 1]
    p = mf.staging_dir(int(prev["quarter"]), int(prev["week"])) / "normalized" / "week.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _write_review(
    quarter: int,
    week: int,
    m: dict[str, Any],
    subject_reports: dict[str, dict[str, Any]],
    assignments: list[dict[str, Any]],
    announcements: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    pages: dict[str, Any],
    approvals: dict[str, Any],
    ready: bool,
    blockers: list[str],
    page_lookup: dict[str, Any],
    assessment_reminders: list[dict[str, Any]] | None = None,
) -> None:
    labels = {
        "math": "MATH",
        "reading_spelling": "READING / SPELLING",
        "language_arts": "LANGUAGE ARTS",
        "science": "SCIENCE",
        "history": "HISTORY",
    }
    lines = [
        f"# {m['week_code']} — Canvas Weekly Intake Review",
        "",
        f"Dates: {m['date_range'].get('start')} → {m['date_range'].get('end')}",
        f"Status: {m['status']}",
        f"Source hash: {m['source_hash'][:12]}…",
        f"Ready to publish: {'YES' if ready else 'NO'}",
        "",
    ]
    for subject, report in subject_reports.items():
        lines.append(f"## {labels.get(subject, subject.upper())}")
        unresolved = report.get("unresolved") or []
        if unresolved:
            lines.append(f"- Ambiguities: {len(unresolved)}")
        else:
            lines.append("- No unresolved tokens")
        sub_assignments = [a for a in assignments if a["course"] == subject]
        if sub_assignments:
            lines.append(f"- Assignments proposed: {len(sub_assignments)}")
            for a in sub_assignments:
                dup = a.get("duplicate_classification", "")
                dup_txt = f" [{dup}]" if dup else ""
                lines.append(f"  - {a['title']} ({a['assignment_group']}, due {a['due_date']}){dup_txt}")
        else:
            lines.append("- Assignments proposed: 0")
        rem = pages.get(subject, {}).get("reminders", [])
        if rem:
            lines.append(f"- Reminders: {', '.join(rem)}")
        # Page lookup state
        pl = page_lookup.get(subject, {})
        if pl:
            lines.append(f"- Page: {pl.get('status')}" + (f" (id {pl.get('page_id')})" if pl.get('page_id') else ""))
        # Approval states
        appr = (approvals.get("subjects") or {}).get(subject, {})
        states = ", ".join(f"{g}:{appr.get(g, {}).get('state', 'PENDING')}" for g in ap.GRANULARITIES)
        lines.append(f"- Approvals: {states}")
        lines.append("")

    lines.append("## GLOBAL QUESTIONS")
    open_qs = [q for q in questions if q.get("status", "OPEN") == "OPEN"]
    answered_qs = [q for q in questions if q.get("status") == "ANSWERED"]
    if open_qs:
        for q in open_qs:
            lines.append(f"- Q{q['question_id']} [OPEN]: {q['reason']} (recommended: {q['recommended_default']})")
    else:
        lines.append("- None open.")
    if answered_qs:
        lines.append("")
        lines.append("## ANSWERED QUESTIONS")
        for q in answered_qs:
            lines.append(f"- Q{q['question_id']}: {q.get('answer')}")

    lines.append("")
    lines.append("## APPROVAL SUMMARY")
    for s in subject_reports:
        appr = (approvals.get("subjects") or {}).get(s, {})
        parts = []
        for g in ap.GRANULARITIES:
            st = appr.get(g, {}).get("state", "PENDING")
            parts.append(f"{g}:{st}")
        lines.append(f"- {labels.get(s, s.upper())}: " + ", ".join(parts))

    if assessment_reminders:
        lines.append("")
        lines.append("## ASSESSMENT ANNOUNCEMENTS")
        for r in assessment_reminders:
            lines.append(f"- {r['title']} ({r['course']}, due {r.get('assessment_date', '')})")
            if r.get("power_up"):
                lines.append(f"  - Power Up {r['power_up']}")
            if r.get("content_status") and r.get("content_status") != "READY":
                lines.append(f"  - Content status: {r['content_status']}")
            for gap in r.get("blocked_sections") or []:
                lines.append(f"  - BLOCKED SOURCE: {gap}")

    lines.append("")
    lines.append("## READY_TO_PUBLISH GATE")
    if ready:
        lines.append("- PASS — all required artifacts approved, no blockers.")
    else:
        lines.append("- NOT READY")
        for b in blockers:
            lines.append(f"  - {b}")

    lines.append("")
    lines.append("> No Canvas writes occurred. Approval is required before publishing.")

    d = mf.staging_dir(quarter, week)
    (d / "REVIEW.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def command_self_test() -> int:
    from . import week_resolution, canvas_readonly, questions, constants
    from . import teacher_input, approval, reminders, scheduling
    from . import owner_decisions, assessment_announcements, policies
    from . import assignment_reconciliation

    week_resolution.command_self_test()
    canvas_readonly.command_self_test()
    questions.command_self_test()
    teacher_input.command_self_test()
    approval.command_self_test()
    reminders.command_self_test()
    scheduling.command_self_test()
    owner_decisions.command_self_test()
    assessment_announcements.command_self_test()
    policies.command_self_test()
    assignment_reconciliation.command_self_test()
    constants.course_id_for_subject  # import smoke
    # Synthetic end-to-end via fixture (exercised in tests/).
    print("PASS intake orchestrator self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
