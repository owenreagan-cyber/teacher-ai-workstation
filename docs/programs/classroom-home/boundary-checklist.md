# Classroom Home — Boundary Checklist (M1-02)

Filled copy of `docs/app-ecosystem/runtime-app-boundary-checklist.md` for the
M1-02 foundation mission.

```text
Status: foundation mission only — not runtime approval
Runtime approved: no
Student-facing runtime approved: no
```

## Identity

| Field | Value |
| --- | --- |
| App name | Classroom Home |
| Inventory ID | Classroom Home (repo-discovered candidate; outside the 52-concept matrix) |
| Planning lane source doc | `docs/programs/classroom-home/README.md` |
| Implementation packet | `docs/programs/classroom-home/runtime-approval-record.md` |
| Current readiness level | foundation approved (M1-02); runtime not approved |
| Owen approval status | M1-02 scoped mission only |

## Runtime Surfaces

| Surface | Requested? | Granted? |
| --- | --- | --- |
| Static SwiftPM library | yes | **yes** |
| SwiftUI foundation window (builds, never launched) | yes | **yes** |
| Unit tests (headless) | yes | **yes** |
| Second window / output window | no | denied |
| Display detection, AirPlay | no | denied |
| React/Vue/Svelte components | no | denied (not the chosen architecture) |
| Print/export | no | denied |
| Audio playback | no | denied |
| Animations beyond token definitions | no | denied |
| localStorage/UserDefaults runtime writes | no | denied — settings wired in M1-03 |
| Network, including loopback | no | denied |
| Menu bar / login item / scheduler | no | denied |

## Files and Directories

| Allowed at M1-02 | Forbidden |
| --- | --- |
| `~/Projects/classroom-home` package, tests, docs, static check script | Any write to the classroom Mac |
| TAW governance docs, status script, test, manifest entry | Any modification to Brightboard, presenters, Music Studio, Print Studio |
| Per-test temporary settings directories | Real rosters, curriculum, or `~/Library/Application Support` writes |

## Data Boundaries

| Type | Allowed | Forbidden |
| --- | --- | --- |
| Fake/local labels | yes (token names, fixture ids) | — |
| Student names/rosters | — | **absolute** |
| Grades/behavior/accommodations | — | **absolute** |
| Real curriculum content | — | **absolute** |
| Copied worksheets/tests | — | **absolute** |
| Artwork copied from Brightboard | — | **blocked pending rights/provenance** |

## Integration and AI

| Check | Status |
| --- | --- |
| Drive/NAS/iCloud/Canvas | blocked |
| API/OAuth/network | blocked |
| Scanning/OCR/embeddings/RAG | blocked |
| AI generation | blocked |
| Local model/Ollama | blocked |
| Music Studio loopback contract | blocked (M1-09) |
| CUPS print dispatch | blocked (M1-09) |

## Production Registry

| Check | Expected | Observed |
| --- | --- | --- |
| Record count | exactly 1 | unchanged — not touched by this mission |
| BLOCKED-NO-WRITES.sentinel | intact | intact |
| --write active | no | no |
| Writer scripts | none | none |

## Validation Requirements

Before merge:

- [x] `swift build` PASS (classroom-home)
- [x] `swift test` PASS — 54 tests, 0 failures
- [x] `bash scripts/verify-structure.sh` PASS — 50 / 0 / 0
- [x] `bin/chief-of-staff --classroom-home-status` PASS
- [x] `bash tests/classroom-home-status-test.sh` PASS
- [x] `--app-runtime-approval-gate-status` unchanged
- [x] Dashboard / validate-all / phase-1 / smoke PASS
- [x] No file created outside the two repositories and test temporary directories

## Rollback / Cleanup

- [x] Revert plan: delete the TAW branch; delete `~/Projects/classroom-home` (local-only, no remote)
- [ ] Branch deletion after merge
- [ ] Final main dashboard proof

## Sign-Off

| Role | Status |
| --- | --- |
| Owen explicit runtime approval | **required** |
| Chief of Staff runtime execution | **never** |

## Cross-Links

- Approval gate: `docs/app-ecosystem/runtime-implementation-approval-gate.md`
- Readiness matrix: `docs/app-ecosystem/app-production-readiness-matrix.md`
- Ownership decision: `docs/adr/classroom-home/0001-classroom-home-ownership.md`
