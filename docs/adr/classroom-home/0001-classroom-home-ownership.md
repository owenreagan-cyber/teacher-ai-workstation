# ADR-0001: Classroom Home Is a Separate Native Repository

**Status:** Accepted (M1-02 mission, 2026-12-13)
**Date:** 2026-12-13
**Context:** Mission 01 established four connected experiences — Ambient Classroom Home, Teacher Command Center, Student Display / Brightboard, and Lesson Presenter. Five existing repositories each held part of that surface, with no owner for the home screen, the ambient experience, or the student output window. Building any of them inside an existing product would have duplicated an authority that already exists elsewhere.
**Decision:** Classroom Home is a **new, separate repository** (`~/Projects/classroom-home`) written in **native SwiftUI** with a Swift Package Manager **Core / UI / executable** split, macOS 14 minimum. Teacher AI Workstation retains governance, the app-ecosystem inventory entry and the Chief of Staff status command; it does not host the application source.
**Consequences:**

- One owner per surface: Classroom Home owns the home screen, ambient mode and the student output window; Brightboard owns board design and approved content; presenters own lesson packages and playback; Music Studio owns playback and its safety verdict; School Print Studio owns print authoring with CUPS as transport; Classroom Command Center owns games.
- Classroom Home becomes the **intended successor** to Math Presenter's read-only `CommandCenter` shell. That shell is **not removed and not modified** in M1-02; it is recorded as superseded in intent only.
- Deployment stays in `~/ClassroomM1-Deployment` under the existing packet standard; the classroom Mac's `~/Classroom/applications/registry.json` remains the installed-version authority.
- A macOS app in a governance repository would have imported release, signing and build concerns into a docs/status tree already carrying 54 uncommitted changes across 26 worktrees. Separation keeps both histories clean.

**Rejected alternatives:**

- *Extend `classroom-presenter-studio/apps/command-center-macos`* — conflates presenter platform with the classroom home; that repo also has no remote and is frozen at Phase 1b HOLD.
- *Extend `classroom-command-center`* — React/Vite browser app; requires Node, which is absent on the classroom Mac; its `/control` + `/display` split duplicates the very surfaces Classroom Home must own.
- *Build in `teacher-ai-workstation/apps/`* — would put a signed, notarised release artefact inside the governance repo and couple app release cadence to governance merges.

**Blocked runtime:** ambient mode, display-role state machine, student output, AirPlay, integrations, signing and deployment. Each has its own later phase and none is authorised by this ADR.

**Validation hooks:** `bin/chief-of-staff --classroom-home-status`; `docs/programs/classroom-home/`; `scripts/classroom-home-status.sh`.

---

## ADR-0002 (sub-decision): Theme families are tokens, not applications

**Status:** Accepted (M1-02)
**Decision:** The three visual directions from Mission 01 (Quiet System, Classroom Studio, Ambient Scenic) ship as **three token sets behind one design system**, with `studio` as the default, rather than as three separate shells.
**Consequences:** Appearance is data. Adding a fourth family is a palette plus a test run, not a new codebase. Any new family must satisfy the same contrast obligations or it fails the build.
**Validation:** `Tests/ClassroomHomeCoreTests/ContrastTests.swift`, `DesignTokenTests.swift`.
