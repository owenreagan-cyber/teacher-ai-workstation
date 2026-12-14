# Classroom Home — Program Record

```text
Status: M1-02 foundation complete — NOT classroom-ready, NOT deployable
Owner of this document: Teacher AI Workstation (governance only)
Application source: ~/Projects/classroom-home (separate repository)
Runtime approval: not granted for any surface
Student data: blocked — absolute
```

## What this program is

Classroom Home is the teacher's home screen for the classroom Mac. It covers
four experiences from Mission 01, but only one repository:

| Experience | Owner |
| --- | --- |
| Ambient Classroom Home | Classroom Home |
| Teacher Command Center | Classroom Home |
| Student Display / Brightboard | Brightboard Studio (design) + Classroom Home (output window) |
| Lesson Presenter | Classroom / Math Presenter |

Teacher AI Workstation does **not** host the application. It owns:

- the canonical ownership decision (`docs/adr/classroom-home/0001-classroom-home-ownership.md`);
- the app-ecosystem inventory entry;
- the runtime approval record and boundary checklist in this directory;
- the read-only status command `bin/chief-of-staff --classroom-home-status`;
- phase acceptance criteria (M1-03 onward).

## Current state

M1-02 delivered a native SwiftPM package with design tokens, a versioned
recoverable settings store, and a compiling shell. The application has never
been launched. Nothing has been installed on the classroom Mac.

See `m1-02-implementation-record.md` for files, commits and proof.

## Phase sequence

| Phase | Title | State | Gate |
| --- | --- | --- | --- |
| M1-02 | Ownership lock, native foundation, design system | **complete** | this record |
| M1-03 | Native shell and display-role state machine | not started | `m1-03-acceptance-criteria.md` + Owen approval |
| M1-04 | Ambient Classroom Home | not started | needs wallpaper rights check |
| M1-05 | Teacher Command Center v1 | not started | needs schedule + lesson corpus read adapters |
| M1-06 | Student Display v1 + privacy harness | not started | **highest risk**; privacy harness is the gate |
| M1-07 | AirPlay / display certification | deferred | school network only |
| M1-08 | Lesson Presenter + launch contract | not started | no launch contract exists today |
| M1-09 | Integration bus | not started | music contract, CUPS, registry |
| M1-10 | Release engineering + deployment packet | not started | Developer ID + notarisation first |

## Hard boundaries

- No student data, rosters, grades, behaviour records or real curriculum content.
- No AirPlay, no Apple TV discovery, no display automation until M1-07.
- No signing, notarisation, installation or deployment until M1-10.
- No live integrations until M1-09.
- No application launch on the visible desktop at any phase.

## Related

- `runtime-approval-record.md` — what is and is not approved
- `boundary-checklist.md` — filled boundary checklist for this app
- `m1-02-implementation-record.md` — evidence for the completed phase
- `m1-03-acceptance-criteria.md` — next phase definition
