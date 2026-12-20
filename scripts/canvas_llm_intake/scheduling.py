"""Announcement scheduling and delivery lifecycle (owner-approved architecture).

Canonical lifecycle (Q2W6 hardening):
    DRAFT -> TEACHER_APPROVED -> SCHEDULED_PENDING -> RELEASE_TIME_ELAPSED
          -> POSTED_VERIFIED | DELIVERY_UNVERIFIED
    Any state -> CANCELLED | FAILED

Canvas semantics established during Q2W6:
  * A published announcement with a future ``delayed_post_at`` is scheduled.
  * Canvas reports ``published=true`` and ``posted_at == created_at`` for that
    scheduled state. Neither proves premature publication.
  * On release, Canvas rewrites ``posted_at`` (and ``last_reply_at``) to the
    actual release instant and leaves ``delayed_post_at`` populated. The
    ``posted_at`` transition is the publication signal (``release_observed``).
  * ``release_observed`` is informational: it confirms Canvas published the
    topic, not that any student can see it.
  * Future-scheduled announcements can be returned to course administrators in
    the announcements/admin feed. Admin feed membership is therefore NOT
    conclusive proof of student visibility.
  * Student visibility cannot be established with teacher/admin credentials.
    Without authoritative student-visibility evidence after release, the state
    is DELIVERY_UNVERIFIED — never POSTED_VERIFIED.
  * Published announcements cannot necessarily be changed back to draft
    (Canvas returns HTTP 400 for announcements). Do not toggle published to
    repair scheduling.

Legacy ``classify_announcement`` is retained for callers that only need the
older vocabulary, but it no longer treats admin-feed membership as decisive.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

# ---------------------------------------------------------------- lifecycle
DRAFT = "DRAFT"
TEACHER_APPROVED = "TEACHER_APPROVED"
SCHEDULED_PENDING = "SCHEDULED_PENDING"
RELEASE_TIME_ELAPSED = "RELEASE_TIME_ELAPSED"
POSTED_VERIFIED = "POSTED_VERIFIED"
DELIVERY_UNVERIFIED = "DELIVERY_UNVERIFIED"
FAILED = "FAILED"
CANCELLED = "CANCELLED"

LIFECYCLE_STATES = (
    DRAFT, TEACHER_APPROVED, SCHEDULED_PENDING, RELEASE_TIME_ELAPSED,
    POSTED_VERIFIED, DELIVERY_UNVERIFIED, FAILED, CANCELLED,
)

AUTHORITATIVE_RELEASE_SOURCES = {
    "student_visibility_confirmed",
    "canvas_release_confirmation",
    "owner_confirmed_student_visible",
}

# Legacy vocabulary (kept for existing callers).
HELD_SCHEDULED = "HELD_SCHEDULED"
PREMATURE_LIVE = "PREMATURE_LIVE"
POSTED = "POSTED"
DRAFT_UNPUBLISHED = "DRAFT_UNPUBLISHED"
UNVERIFIED = "UNVERIFIED"


def _parse(ts: str | None) -> datetime | None:
    """Parse an explicit-timezone ISO timestamp; naive or malformed -> None."""
    if not isinstance(ts, str) or not ts.strip():
        return None
    try:
        parsed = datetime.fromisoformat(
            ts.strip().replace("Z", "+00:00").replace("z", "+00:00")
        )
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


RELEASE_OBSERVATION_SOURCE = "CANVAS_POSTED_AT_TRANSITION"


def authoritative_release_evidence_valid(
    evidence: dict[str, Any] | None,
    *,
    announcement_id: int | str | None = None,
    course_id: int | str | None = None,
    title: str | None = None,
) -> bool:
    """Return True only for bound authoritative student-visibility evidence."""
    if not isinstance(evidence, dict):
        return False
    if evidence.get("authoritative") is not True:
        return False
    if evidence.get("source") not in AUTHORITATIVE_RELEASE_SOURCES:
        return False
    ev_announcement = evidence.get("announcement_id")
    ev_course = evidence.get("course_id")
    if ev_announcement in (None, "") or ev_course in (None, ""):
        return False
    # Missing expected identity must fail closed: evidence cannot promote a
    # lifecycle record to POSTED_VERIFIED without an explicit announcement and
    # course binding to compare against.
    if announcement_id in (None, "") or course_id in (None, ""):
        return False
    if str(ev_announcement).strip() != str(announcement_id).strip():
        return False
    if str(ev_course).strip() != str(course_id).strip():
        return False
    if title is not None and evidence.get("title") not in (None, ""):
        if str(evidence.get("title")).strip() != str(title).strip():
            return False
    return True


def observe_release(
    *,
    fresh_readback: bool,
    exists: bool,
    published: bool | None,
    delayed_post_at: str | None,
    posted_at: str | None,
    created_at: str | None,
    intended_release_at: str | None,
    content_matches: bool,
    identity_verified: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Record whether Canvas's own timestamps show a delayed release occurred.

    ``identity_verified`` defaults to false: callers must explicitly establish
    the exact course, announcement id, and title before claiming identity.

    ``release_observed`` is true only when a fresh GET exists, content and
    identity checks pass, ``published`` is explicitly true, ``posted_at``
    differs from ``created_at``, ``posted_at`` is at or after the intended
    delayed release time, and ``posted_at`` is not in the future.

    This is an informational publication indicator. It does NOT establish
    student visibility and must never promote the lifecycle state to
    ``POSTED_VERIFIED``.
    """
    now = now or datetime.now(timezone.utc)
    intended = _parse(intended_release_at or delayed_post_at)
    posted = _parse(posted_at)
    created = _parse(created_at)
    reasons: list[str] = []

    if not fresh_readback:
        reasons.append("no fresh Canvas readback")
    if not exists:
        reasons.append("announcement missing")
    if not content_matches:
        reasons.append("content drift")
    if not identity_verified:
        reasons.append("identity not independently verified")
    if published is not True:
        reasons.append("published is not explicitly true")
    if intended is None:
        reasons.append("no intended delayed release time")
    if posted is None:
        reasons.append("posted_at missing")
    if created is None:
        reasons.append("created_at missing")
    if posted is not None and created is not None:
        if posted == created:
            reasons.append("posted_at equals created_at (delayed release not observed)")
        elif posted < created:
            reasons.append("posted_at precedes created_at")
    if posted is not None and intended is not None and posted < intended:
        reasons.append("posted_at precedes intended release")
    if posted is not None and posted > now:
        reasons.append("posted_at is in the future")

    delta = (posted - intended).total_seconds() if posted and intended else None
    return {
        "release_observed": not reasons,
        "reasons": reasons,
        "intended_release_at": _iso(intended),
        "actual_posted_at": posted_at,
        "delta_seconds": delta,
        "source": RELEASE_OBSERVATION_SOURCE,
        "student_visibility_confirmed": False,
    }


def evaluate_announcement_lifecycle(
    *,
    now: datetime | None = None,
    exists: bool = True,
    published: bool | None = None,
    delayed_post_at: str | None = None,
    posted_at: str | None = None,
    created_at: str | None = None,
    intended_release_at: str | None = None,
    fresh_readback: bool = True,
    teacher_approved: bool = False,
    content_matches: bool = True,
    duplicate_identity: bool = False,
    identity_verified: bool = False,
    cancelled: bool = False,
    authoritative_release_evidence: dict[str, Any] | None = None,
    in_admin_active_feed: bool | None = None,
    announcement_id: int | str | None = None,
    course_id: int | str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Resolve the canonical lifecycle state with explicit evidence.

    ``fresh_readback=False`` after the intended release means the required GET
    has not happened yet: state is RELEASE_TIME_ELAPSED.

    ``release_observed`` in the returned evidence records Canvas's own delayed
    release transition. It is informational and never promotes the state to
    POSTED_VERIFIED on its own.

    ``identity_verified`` defaults to false; callers must explicitly establish
    the exact course, announcement id, and title before claiming identity.
    """
    now = now or datetime.now(timezone.utc)
    invalid_fields = [
        name for name, value in (
            ("delayed_post_at", delayed_post_at),
            ("posted_at", posted_at),
            ("created_at", created_at),
            ("intended_release_at", intended_release_at),
        )
        if value not in (None, "") and _parse(value) is None
    ]
    if invalid_fields:
        return {
            "state": FAILED,
            "evidence": {
                "now": now.isoformat() if now.tzinfo else None,
                "reason": "invalid timestamp: " + ", ".join(invalid_fields),
                "invalid_fields": invalid_fields,
            },
        }
    delayed = _parse(delayed_post_at)
    release = _parse(intended_release_at or delayed_post_at)
    observation = observe_release(
        fresh_readback=fresh_readback,
        exists=exists,
        published=published,
        delayed_post_at=delayed_post_at,
        posted_at=posted_at,
        created_at=created_at,
        intended_release_at=intended_release_at or delayed_post_at,
        content_matches=content_matches,
        identity_verified=identity_verified,
        now=now,
    )

    evidence = {
        "now": now.isoformat(),
        "exists": exists,
        "published": published,
        "delayed_post_at": delayed_post_at,
        "posted_at": posted_at,
        "created_at": created_at,
        "posted_equals_created": bool(posted_at and created_at and posted_at == created_at),
        "intended_release_at": intended_release_at or delayed_post_at,
        "fresh_readback": fresh_readback,
        "admin_active_feed": in_admin_active_feed,
        "admin_feed_is_visibility_proof": False,
        "duplicate_identity": duplicate_identity,
        "content_matches": content_matches,
        "release_observed": observation["release_observed"],
        "release_observation": observation,
        "student_visibility_verified": False,
    }

    if cancelled:
        return {"state": CANCELLED, "evidence": evidence}
    if not exists:
        return {"state": FAILED, "evidence": {**evidence, "reason": "announcement missing"}}
    if duplicate_identity:
        return {"state": FAILED, "evidence": {**evidence, "reason": "duplicate identity blocked"}}
    if not content_matches:
        return {"state": FAILED, "evidence": {**evidence, "reason": "content drift"}}

    if delayed is not None and delayed > now:
        return {"state": SCHEDULED_PENDING, "evidence": evidence}

    if published is False and release is None:
        state = TEACHER_APPROVED if teacher_approved else DRAFT
        return {"state": state, "evidence": evidence}

    if release is None:
        # No scheduled time. An immediate publish still needs authoritative
        # release evidence before POSTED_VERIFIED.
        release = _parse(posted_at)

    if release is not None and now < release:
        return {"state": SCHEDULED_PENDING, "evidence": evidence}

    if not fresh_readback:
        return {"state": RELEASE_TIME_ELAPSED, "evidence": evidence}

    if authoritative_release_evidence_valid(
        authoritative_release_evidence,
        announcement_id=announcement_id,
        course_id=course_id,
        title=title,
    ):
        return {"state": POSTED_VERIFIED,
                "evidence": {**evidence,
                             "student_visibility_verified": True,
                             "release_evidence": authoritative_release_evidence}}
    reason = "teacher/admin API cannot establish student visibility"
    if authoritative_release_evidence is not None:
        reason = "authoritative release evidence is not bound to this announcement"
    return {"state": DELIVERY_UNVERIFIED,
            "evidence": {**evidence,
                         "reason": reason,
                         "release_evidence_valid": False}}


def can_transition_to_draft(*, is_announcement: bool, published: bool | None) -> bool:
    """Canvas cannot reliably unpublish an announcement; do not toggle to draft."""
    if is_announcement and published:
        return False
    return True


def classify_announcement(
    *,
    delayed_post_at: str | None,
    posted_at: str | None,
    published: bool | None,
    in_active_feed: bool = False,
    now: datetime | None = None,
) -> str:
    """Legacy visibility classifier.

    Future ``delayed_post_at`` is always HELD_SCHEDULED. Admin-feed membership
    is ignored because Canvas returns future-scheduled announcements to admins.
    """
    now = now or datetime.now(timezone.utc)
    delayed = _parse(delayed_post_at)
    if delayed is not None and delayed > now:
        return HELD_SCHEDULED
    if published is False:
        return DRAFT_UNPUBLISHED
    if in_active_feed or posted_at is not None:
        return POSTED
    return UNVERIFIED


def is_held(data: dict[str, Any], *, now: datetime | None = None) -> bool:
    return classify_announcement(
        delayed_post_at=data.get("delayed_post_at"),
        posted_at=data.get("posted_at"),
        published=data.get("published"),
        in_active_feed=bool(data.get("in_active_feed")),
        now=now,
    ) == HELD_SCHEDULED


def command_self_test() -> int:
    tz = timezone.utc
    now = datetime(2026, 11, 15, 16, 0, tzinfo=tz)
    future = "2026-11-15T21:00:00Z"
    past = "2026-11-15T12:00:00Z"

    # Scheduled state, even with posted_at == created_at and admin feed.
    r = evaluate_announcement_lifecycle(
        now=now, published=True, delayed_post_at=future,
        posted_at="2026-11-15T11:00:00Z", created_at="2026-11-15T11:00:00Z",
        in_admin_active_feed=True)
    assert r["state"] == SCHEDULED_PENDING, r
    assert r["evidence"]["admin_feed_is_visibility_proof"] is False

    # Release elapsed, no fresh readback yet.
    r = evaluate_announcement_lifecycle(
        now=now, published=True, delayed_post_at=past, fresh_readback=False)
    assert r["state"] == RELEASE_TIME_ELAPSED, r

    # Fresh readback but no authoritative visibility evidence.
    r = evaluate_announcement_lifecycle(
        now=now, published=True, delayed_post_at=past, fresh_readback=True)
    assert r["state"] == DELIVERY_UNVERIFIED, r

    # Authoritative evidence.
    r = evaluate_announcement_lifecycle(
        now=now, published=True, delayed_post_at=past, fresh_readback=True,
        announcement_id=1, course_id=26404,
        authoritative_release_evidence={"authoritative": True,
                                        "source": "student_visibility_confirmed",
                                        "announcement_id": 1, "course_id": 26404})
    assert r["state"] == POSTED_VERIFIED, r
    unbound = evaluate_announcement_lifecycle(
        now=now, published=True, delayed_post_at=past, fresh_readback=True,
        authoritative_release_evidence={"authoritative": True,
                                        "source": "student_visibility_confirmed"})
    assert unbound["state"] == DELIVERY_UNVERIFIED, unbound

    # Failure states.
    assert evaluate_announcement_lifecycle(now=now, exists=False)["state"] == FAILED
    assert evaluate_announcement_lifecycle(now=now, content_matches=False)["state"] == FAILED
    assert evaluate_announcement_lifecycle(now=now, duplicate_identity=True)["state"] == FAILED
    assert evaluate_announcement_lifecycle(now=now, cancelled=True)["state"] == CANCELLED

    # Draft / approved.
    assert evaluate_announcement_lifecycle(now=now, published=False)["state"] == DRAFT
    assert evaluate_announcement_lifecycle(now=now, published=False,
                                           teacher_approved=True)["state"] == TEACHER_APPROVED

    # Announcements cannot be toggled back to draft.
    assert can_transition_to_draft(is_announcement=True, published=True) is False
    assert can_transition_to_draft(is_announcement=True, published=False) is True

    # Legacy classifier no longer treats admin feed as premature.
    assert classify_announcement(delayed_post_at=future, posted_at="2026-11-15T11:00:00Z",
                                 published=True, in_active_feed=True, now=now) == HELD_SCHEDULED

    # Release observation: Q2W6 post-release transition (posted_at moved to release).
    obs = observe_release(
        fresh_readback=True, exists=True, published=True,
        delayed_post_at="2026-11-15T21:00:00Z",
        posted_at="2026-11-15T21:00:01Z",
        created_at="2026-11-15T16:19:40Z",
        intended_release_at="2026-11-15T21:00:00Z",
        content_matches=True,
        identity_verified=True,
        now=datetime(2026, 11, 15, 23, 0, tzinfo=tz))
    assert obs["release_observed"] is True, obs
    assert obs["delta_seconds"] == 1.0, obs
    assert obs["source"] == RELEASE_OBSERVATION_SOURCE
    assert obs["student_visibility_confirmed"] is False

    # Before release, posted_at still equals created_at: no release observed.
    obs = observe_release(
        fresh_readback=True, exists=True, published=True,
        delayed_post_at=future, posted_at="2026-11-15T16:19:40Z",
        created_at="2026-11-15T16:19:40Z", intended_release_at=future,
        content_matches=True, now=datetime(2026, 11, 15, 23, 0, tzinfo=tz))
    assert obs["release_observed"] is False
    assert any("equals created_at" in r for r in obs["reasons"])

    # Immediate publication (no delayed time) is not a delayed release.
    obs = observe_release(
        fresh_readback=True, exists=True, published=True, delayed_post_at=None,
        posted_at="2026-11-15T16:04:54Z", created_at="2026-11-15T16:04:54Z",
        intended_release_at=None, content_matches=True,
        now=datetime(2026, 11, 15, 23, 0, tzinfo=tz))
    assert obs["release_observed"] is False

    # Release observation requires content and identity verification.
    for overrides in ({"content_matches": False, "identity_verified": True},
                      {"content_matches": True, "identity_verified": False}):
        obs = observe_release(
            fresh_readback=True, exists=True, published=True,
            delayed_post_at="2026-11-15T21:00:00Z",
            posted_at="2026-11-15T21:00:01Z",
            created_at="2026-11-15T16:19:40Z",
            intended_release_at="2026-11-15T21:00:00Z",
            now=datetime(2026, 11, 15, 23, 0, tzinfo=tz),
            **overrides)
        assert obs["release_observed"] is False, overrides

    # Published must be explicitly true; a future posted_at never confirms.
    for overrides, label in (
            ({"published": None}, "published not explicitly true"),
            ({"published": False}, "published false")):
        obs = observe_release(
            fresh_readback=True, exists=True,
            delayed_post_at="2026-11-15T21:00:00Z",
            posted_at="2026-11-15T21:00:01Z",
            created_at="2026-11-15T16:19:40Z",
            intended_release_at="2026-11-15T21:00:00Z",
            content_matches=True, now=datetime(2026, 11, 15, 23, 0, tzinfo=tz),
            **overrides)
        assert obs["release_observed"] is False, label

    obs = observe_release(
        fresh_readback=True, exists=True, published=True,
        delayed_post_at="2026-11-15T21:00:00Z",
        posted_at="2026-11-15T21:00:01Z",
        created_at="2026-11-15T16:19:40Z",
        intended_release_at="2026-11-15T21:00:00Z",
        content_matches=True,
        now=datetime(2026, 11, 15, 21, 0, 0, tzinfo=tz))
    assert obs["release_observed"] is False
    assert any("future" in r for r in obs["reasons"])

    obs = observe_release(
        fresh_readback=True, exists=True, published=True,
        delayed_post_at="2026-11-15T21:00:00Z",
        posted_at="2026-11-15T20:59:59Z",
        created_at="2026-11-15T16:19:40Z",
        intended_release_at="2026-11-15T21:00:00Z",
        content_matches=True,
        now=datetime(2026, 11, 15, 23, 0, tzinfo=tz))
    assert obs["release_observed"] is False
    assert any("precedes intended" in r for r in obs["reasons"])

    # Release observed is informational only: state stays DELIVERY_UNVERIFIED.
    r = evaluate_announcement_lifecycle(
        now=datetime(2026, 11, 15, 23, 0, tzinfo=tz), published=True,
        delayed_post_at="2026-11-15T21:00:00Z",
        posted_at="2026-11-15T21:00:01Z",
        created_at="2026-11-15T16:19:40Z",
        intended_release_at="2026-11-15T21:00:00Z", fresh_readback=True,
        identity_verified=True)
    assert r["state"] == DELIVERY_UNVERIFIED, r
    assert r["evidence"]["release_observed"] is True
    assert r["evidence"]["student_visibility_verified"] is False

    print("PASS announcement lifecycle self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
