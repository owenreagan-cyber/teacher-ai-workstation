# M1-03 — Acceptance Criteria

```text
Phase: M1-03 — Native shell and display-role state machine
Status: NOT STARTED — this document defines the gate, it does not authorise work
Runtime approval: not granted
```

## Goal

Give Classroom Home a real window model and a display-role state machine that is
correct on one screen and on two, **without** AirPlay and **without** a student
surface. M1-03 is the scaffolding every later phase stands on.

## In scope

1. Three window roles exist as coordinators: `home`, `teacher`, `output`.
   Only `home` and `teacher` may create visible content in this phase.
2. `DisplayRoleStateMachine` in `ClassroomHomeCore` with the states
   `singleScreen`, `mirrored`, `extended`, `outputMissing`, `recovering`.
3. Screen observation via `NSApplication.didChangeScreenParametersNotification`
   and `NSWindow.didChangeScreenNotification`, funnelled through one observer.
4. Verified placement: an output window is only considered "on the external
   display" after its frame is confirmed inside that screen's `visibleFrame`.
   A screen appearing is **not** treated as extended mode.
5. Appearance handling: `.system` / `.light` / `.dark`, manual override wins.
6. Settings wired to the shell (the M1-02 `SettingsStore` becomes live), with
   load-on-launch and save-on-change, still atomic and recoverable.
7. Menu bar item: presence toggle only. No login item, no scheduler.
8. Graceful single-screen behaviour: when only one screen exists, the output
   window must not be created at all.

## Out of scope

Student content, timers, announcements, ambient wallpapers, schedule, lessons,
music, printing, registry, AirPlay initiation, Apple TV discovery, signing,
packaging, deployment, login items, background jobs, network.

## Required components

| Component | Location | Responsibility |
| --- | --- | --- |
| `DisplayRoleStateMachine` | `Core/Display/` | pure state transitions from screen facts |
| `ScreenTopology` | `Core/Display/` | value type: count, frames, visible frames, isCloned |
| `ScreenObserver` | executable | translates AppKit notifications into `ScreenTopology` |
| `HomeWindowCoordinator` | executable | ambient/teacher home window lifecycle |
| `OutputWindowCoordinator` | executable | creates/destroys the output window; placement verification |
| `SettingsCoordinator` | executable | binds `SettingsStore` to the UI |

The state machine must be **pure and synchronous**: given a `ScreenTopology` and
an event, return the next state. No AppKit inside Core.

## State machine contract

| Event | From | To | Rule |
| --- | --- | --- | --- |
| topology has 1 screen | any | `singleScreen` | output window is destroyed, not hidden |
| topology has ≥2 and frames overlap identically | any | `mirrored` | treat as single logical screen |
| topology has ≥2 distinct frames | `singleScreen` | `extended` | placement permitted |
| output window missing while presenting | `extended` | `outputMissing` | show holding state on home window |
| screen parameters changed | `extended` | `recovering` | re-verify placement before resuming |
| placement verified | `recovering` | `extended` | resume with last committed projection |
| placement failed | `recovering` | `outputMissing` | stay in safe state |

Transitions must be table-tested, including the awkward cases: clone that reports
two screens, screen that disappears mid-transition, and a window dragged to a
third screen.

## Test matrix (all headless)

- [ ] State machine: 5 states × 7 events, table-driven, no AppKit.
- [ ] Clone detection: two screens with identical frames resolve to `mirrored`.
- [ ] Placement verification: window partly off-screen is not "placed".
- [ ] Output window is never created on a single-screen topology.
- [ ] Settings round-trip through the live coordinator writes atomically.
- [ ] Corrupt settings at launch recovers and the app still starts.
- [ ] Appearance override wins over system appearance.
- [ ] No student content can be constructed in M1-03 (the student view type does
      not exist yet; a structure check asserts it).

## Performance budgets

Measured on the development host, then re-measured on the classroom Mac before
any phase is called complete.

| Budget | Target | Blocking? |
| --- | --- | --- |
| Cold start to first paint | < 1.0 s | yes |
| Resident memory, idle | < 120 MB | yes |
| Resident memory, two windows | < 160 MB | yes |
| Idle CPU | < 0.5 % | yes |
| 8-hour idle soak | no growth > 10 MB | yes |

## Forbidden in M1-03

- Creating a student-facing view of any kind.
- Initiating AirPlay or enumerating AirPlay devices.
- Auto-enabling launch at login.
- Writing outside `~/Library/Application Support/ClassroomHome`.
- Any network call, including loopback.
- Launching the app on a visible desktop during automated validation.

## Definition of done

1. `swift build`, `swift test`, `bash scripts/verify-structure.sh` PASS.
2. New tests cover every row of the state machine table.
3. Budgets measured and recorded with the measurement method.
4. `bin/chief-of-staff --classroom-home-status` PASS and updated for M1-03.
5. Boundary checklist completed for M1-03.
6. Independent review of the display-role logic (a second model family).
7. Owen approves the phase result before M1-04 begins.

## Approval gate

M1-03 may not begin from this document alone. It requires an explicit Owen
mission prompt naming M1-03 and the surfaces above. This file defines the target;
it does not grant it.
