# Whole-System Safe Enhancement Discovery

Last updated: 2026-07-03

```text
Status: backlog / classification only
Authority: not implementation approval
Source: whole-system coherence maintenance mission 2026-07-03
```

## Purpose

Classify safe future enhancements discovered during whole-system coherence maintenance. **No item below authorizes implementation.**

## Classification Key

| Class | Meaning |
| --- | --- |
| **safe docs/status** | Documentation, status scripts, tests, cross-links — no runtime |
| **Owen decision needed** | Product/architecture choice required before any work |
| **blocked** | Forbidden or requires explicit implementation mission |

## Safe Docs/Status Enhancements (Future Missions)

| Enhancement | Rationale | Risk |
| --- | --- | --- |
| Periodic whole-system coherence maintenance | Keep counts, cross-links, and lane closures current | Low |
| Command index auto-sync check | Harden `--commands` vs manifest parity | Low |
| Expected WARNs quarterly review | Register new targeted-command WARNs early | Low |
| Safe local document indexing planning refinement | Clarify indexing boundaries without scanning | Low |
| Markdown frontmatter Owen review worksheet | Human decision doc for field promotion — no schema | Low |
| Per-app classroom utility Owen mission worksheets | One candidate at a time from matrix | Low |
| Phase 26 test local-state isolation hardening | Ensure Phase 26 test/status commands honor temporary state roots and never write repo `.local/`; tracked separately from PR #507 | Low |

## Owen Decision Needed

| Item | Decision | Blocked until |
| --- | --- | --- |
| Production registry Option A (writer/`--write`) | Approve or reject writer tooling design | Owen mission |
| Production registry Option B (second record) | Approve second `resource-*` record | Worksheet + mission |
| Production registry Option C (metadata pilot expansion) | Expand pilot scope | Owen mission |
| Manual text asset directory tree | Storage layout for Owen-typed files | Architecture choice |
| Unified discovery orchestrator vs lane status | Central service vs per-lane status only | Architecture choice |

## Blocked (Do Not Start Without Explicit Mission)

| Item | Reason |
| --- | --- |
| Frontmatter parser / validator / active schema | Planning-only field ideas today |
| Discovery/classification runtime | External intake classified as blocked |
| Real curriculum ingestion | Constitution + intake boundaries |
| Student data workflows | Absolute prohibition |
| Drive / NAS / iCloud / Canvas integrations | Integration gate |
| Embeddings / RAG / OCR | Hard boundaries |
| AI generation / Ollama execution | Implementation gate |
| Production registry automated writes | Parked; sentinel intact |
| Runtime classroom utility apps | Per-app missions blocked |
| Presentation Engine render/export | Runtime blocked |

## Related

| Document | Role |
| --- | --- |
| `docs/whole-system-coherence-maintenance-report.md` | Maintenance audit record |
| `docs/whole-system-master-roadmap-build-state-report.md` | 15-lane posture |
| `docs/proposals/index.md` | Ledger |

## Non-Activation

Backlog classification only. Does not schedule or authorize work.
