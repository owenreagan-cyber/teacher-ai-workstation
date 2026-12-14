# Classroom Home — Runtime Approval Record

```text
App: Classroom Home
Bundle identifier: com.owen.classroom-home
Repository: ~/Projects/classroom-home (separate from this repo)
Inventory reference: docs/app-ecosystem-inventory-and-prototype-build-list.md
  § Repo-Discovered Candidates → "Classroom Home"
Readiness level: foundation_approved (M1-02) — runtime NOT approved
Runtime approved: no
Student-facing runtime approved: no
Student data: blocked — absolute
Signed artefact approved: none exists
Last updated: 2026-12-13
```

## Approval state

| Question | Answer |
| --- | --- |
| May the package be built and unit-tested? | **Yes** (M1-02 mission) |
| May the application be launched on a visible desktop? | **No** |
| May it be installed on the classroom Mac? | **No** |
| May it present a student-facing surface? | **No** |
| May it use AirPlay or detect displays? | **No** |
| May it call any network service? | **No** |
| May it read student data or real curriculum? | **No — absolute** |
| May it be signed, notarised or packaged for release? | **Not in M1-02** |

## Approved surfaces (M1-02)

- SwiftPM package with `ClassroomHomeCore`, `ClassroomHomeUI`, `ClassroomHome`.
- Design tokens and contrast validation.
- Versioned settings model, atomic writer, corrupt-file recovery.
- A single foundation window that compiles. It was never launched.
- Read-only documentation of future phases.

## Denied surfaces (not approved by this record)

| Surface | Status | Phase |
| --- | --- | --- |
| Second window / output window | denied | M1-03 / M1-06 |
| Display-role state machine | denied | M1-03 |
| Ambient mode, clock, wallpaper | denied | M1-04 |
| Schedule, lesson launching, app launcher | denied | M1-05 |
| Student display, timers, announcements | denied | M1-06 |
| AirPlay, mirroring, extended display | denied — deferred until school | M1-07 |
| PDF lesson rendering, URL/document launch contract | denied | M1-08 |
| Music control, print dispatch, registry read | denied | M1-09 |
| Signing, notarisation, deployment packet | denied | M1-10 |
| Menu bar item, login item, background jobs | denied | not scheduled |
| Any network call (including loopback) | denied | not scheduled |

## Conditions attached to every future phase

1. A scoped mission prompt naming the phase and its surfaces.
2. A completed copy of `boundary-checklist.md`.
3. `bin/chief-of-staff --classroom-home-status` PASS before merge.
4. For M1-06 and later: an independent adversarial review of the student-surface
   privacy boundary.
5. For M1-07 and later: physical verification on the school network; no claim of
   AirPlay behaviour may be made from a development host.

## Non-claims

This record does **not** assert that Classroom Home is classroom-ready,
deployable, accessible in practice, performant on the classroom Mac, or
compatible with any Apple TV. Those are separate, later certifications.

## Sign-off

| Role | Status |
| --- | --- |
| Owen explicit runtime approval | **required** |
| Chief of Staff runtime execution | **never** |
