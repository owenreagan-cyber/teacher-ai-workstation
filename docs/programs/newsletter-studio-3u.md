# Newsletter Studio 3.0 — Phase NS3-U: Production Hardening Closeout

```text
Status: ENGINEERING GOLD / OWNER KEYCHAIN ACTION REQUIRED
Blockers: owner-mediated Keychain ceremony only
Live Canvas mutations: 0
Login-Keychain prompts: 0
```

NS3-U verifies the NS3-T baseline, fixes the Bugbot review findings and the
security-relevant advisories, measures the replay-authority cost in an isolated
Keychain, and records exactly what remains before a live Q2W9 release.

## 1. Baseline verification

| Item | Value |
| --- | --- |
| Worktree | `~/Projects/taw-ns3s-q2w9` |
| Branch | `feat/ns3s-q2w9-gold-publish` |
| NS3-T head | `4dd6252` |
| `origin/main` | `fadf911` |
| PR #492 | open, ready, mergeable; `Validate` passed on `48998137857` |
| Bugbot | 1 High + 1 Medium on `4dd6252` |

Re-ran NS3-T evidence: 45/45 transport tests passed at baseline; the signed
activation record verified; no live writes or Keychain prompts.

## 2. Bugbot findings — fixed

| ID | Severity | Finding | Fix |
| --- | --- | --- | --- |
| BB-1 | High | Announcement reconcile marked `ALREADY_SATISFIED` on message hash alone | Reconcile now requires matching title, message, `delayed_post_at` and `published` (create), and title+message (update) |
| BB-2 | Medium | Replay claim survived a local-marker write failure | `consume_capability` now releases the claim on marker failure; executor records `FAILED_CLAIM_HELD` when release itself fails |

Regression tests added for both. New total: **54 transport tests**.

## 3. Replay-authority execution model (isolated measurement)

Probe: `.local/ns3u/keychain_probe.py` — a temporary Keychain in a private temp
directory, deleted afterwards. It never touches or queries the login Keychain.

| Measurement | Result |
| --- | --- |
| `security` calls per consume | **6** |
| Items created per consume | **2** (candidate + authorization) |
| Consume duration | 0.074 s |
| Replay of same capability | blocked, 1 call (`AUTHORIZATION_REPLAY`) |
| Release candidate claim | 2 calls, succeeds |
| Consume after release (new authorization) | 6 calls, succeeds |
| Local rollback / replay | blocked, 1 call |
| Concurrent consume | exactly one winner |
| Missing Keychain | fails closed (5 calls) |
| Prompts observed in isolated run | **0** (noninteractive subprocess) |

Projection for the full release: ~43 mutations → ~86 Keychain items and ~258
`security` calls, about 3.2 s of Keychain time excluding network. This is
acceptable cost but a large item count.

Findings:

- The login Keychain is **not required by design**; an isolated Keychain works
  noninteractively once created.
- Items are created with `-T /usr/bin/security`, which should avoid repeated
  read prompts for the creating tool. This is **not proven** on the owner's login
  Keychain and must not be assumed.
- A dedicated app Keychain would need a stored password (a new secret), so it is
  not clearly stronger.
- A SQLite-backed `INSERT`-unique authority is a candidate for a future reviewed
  change; it is out of scope here because NS3-U forbids an architectural rewrite.

Decision: production remains on the login Keychain. The owner ceremony below is
required.

## 4. Advisory disposition register

Source: independent NS3-T re-review (Critical 0, High 0; 7 Medium, 7 Low).

| ID | Severity | Disposition | Evidence |
| --- | --- | --- | --- |
| MR1 arm/issue/consume outside try | Medium | **Resolved** | All steps inside one `try`; claim release on any no-write failure |
| MR2 claim release not recorded | Medium | **Resolved** | Separate release steps; `claimReleased`/`markerRemoved` in ledger; `FAILED_CLAIM_HELD` |
| MR3 unsigned consumption marker | Medium | **Mitigated / accepted** | Capabilities archived after consume; marker binding checked; replay authority remains authoritative; a local-write attacker able to fabricate markers is outside the documented threat model |
| MR4 approval nonce not one-use | Medium | **Superseded by NS3-V.1** | The nonce is now an internal technical binding, not owner approval. The signed, stage-specific activation record plus the owner key is the owner boundary; every mutation still gets an independent one-use capability. |
| MR5 pagination silent truncation | Medium | **Resolved** | Raises `PAGINATION_INCOMPLETE` / `PAGINATION_LOOP`; real two-page `Link` test |
| MR6 status surface contradiction | Medium | **Mitigated** | Added `week9_artifact status`; dashboard line still describes the legacy transport only. Dashboard integration is follow-up |
| MR7 descriptor/manifest fields unused | Medium | **Resolved** | `execute()` asserts the signed manifest equals the executing manifest |
| ML1 nonce echoed in error | Low | **Resolved** | Error no longer contains the phrase |
| ML2 query-string markers | Low | **Resolved** | Query-key allowlist (`page`, `per_page`, `only_announcements`) and full-URL marker scan |
| ML3 orphan folder id | Low | **Resolved** | Orphan id recorded in the transport audit before failure |
| ML4 audit integrity | Low | **Resolved** | Hash-chained `audit.jsonl`; ledger/lock forced to 0600 |
| ML5 description normalization / upload id fallback | Low | **Mitigated** | Exact name/size/folder fallback when completion has no id; description compare remains fail-closed |
| ML6 null previous Front Page | Low | **Accepted** | Over-strict; all five courses currently have a Front Page; fails closed |
| ML7 capability file permissions | Low | **Resolved by inspection** | `tempfile.NamedTemporaryFile` creates 0600 before `os.replace` |

No Critical or High findings. No unresolved release-blocking Medium.

## 5. Release inventory and genuine blockers

Approved inventory is 43 mutations: 2 folder creations, 5 uploads, 5 page
updates, 8 assignments, 6 primary announcements, 3 reminders, 9 delivery
operations, 5 Front Page selections.

Content inventory is complete. The approved reminder bodies exist at
`.local/ns3r/ns3q/build/announcements/reminders/` with schedules
`2026-12-14T21:00Z` (Math, Spelling) and `2026-12-16T21:00Z` (Science).

The only remaining release blocker is the **owner-mediated Keychain ceremony**.
Homeroom R9 is generated from the real Stage A URLs, so its hash is produced
after uploads, as the staged design requires.

### Full-graph rehearsal

`.local/ns3u/rehearse_full.py` ran the complete graph through the production
`Week9LiveCanvas` and `Week9LiveRelease` against the isolated fake Canvas HTTP
server with a synthetic key and file replay authority:

| Check | Result |
| --- | --- |
| Operations | 34 (2 folders, 5 uploads, 5 pages, 8 assignments, 9 announcements, 5 Front Pages) |
| Ledger statuses | all `VERIFIED` |
| Uploaded files | 5, SHA-256 verified |
| Pages | 5 correct bodies |
| Assignments | 8 |
| Announcements | 9 (6 primary + 3 reminders) |
| Front Pages | 5 correct |
| R9 | rendered from the five upload URLs; no placeholders remain |

### Live read-only preflight and exact command

`.local/ns3u/run_live_release.py` performs a read-only preflight by default and
executes only with `--execute`. The default run confirmed all five page
identities and current Front Pages on live Canvas, and computed the current
America/New_York schedule.

```bash
cd ~/Projects/taw-ns3s-q2w9
python3 .local/ns3u/run_live_release.py            # read-only preflight
python3 .local/ns3u/run_live_release.py --execute  # owner ceremony + release
```

`--execute` uses the explicit release-scope authorization and the
login-Keychain replay authority. NS3-V.1 removed the manual nonce prompt; the
capability nonce is generated internally and is not owner-approval evidence.
NS3-V.1 signs a Stage A-only activation record, so the full driver stops after
Stage A. Stage C requires a separately signed content activation record.

## 6. Owner ceremony (to run only after all gates)

1. Artifact fingerprint: printed by `python3 -m scripts.newsletter_studio.publishing.week9_artifact status`.
2. Release manifest fingerprint: SHA-256 of the frozen release manifest.
3. Mutations: 43 (39 with reminders blocked).
4. Capabilities: one per mutation.
5. Expected Keychain items: 86.
6. Expected `security` calls: ~258.
7. Visible dialog: may appear on the first login-Keychain write; not proven either way.
8. Command: the staged release driver (Stage A assets, then Stage B R9, then Stage C content).
9. Stop condition: any dialog denial, any `security` failure, any readback mismatch.
10. Recovery: stop; no retries; claim release only with `FAILED_NO_WRITE`.

## 7. Non-activation

No Canvas mutation, no folder, no upload, no assignment, no announcement, no
Front Page change, and no login-Keychain access occurred in NS3-U.


## 8. Closeout

| Item | Value |
| --- | --- |
| NS3-T base head | `4dd6252` |
| NS3-U final branch head | `a755220` |
| PR #492 | merged as **`a4443d5`** |
| `origin/main` | `a4443d5` |
| Merged-source artifact identity | `4c13714d9a5ef29df875b66079f4490b1eb000c467e2092ee901f54713ef465c` |
| Public key id | `f980381236bfaf08648779a766e25f6d8affdff735ea06d65c9590e42dc2642b` |
| Merged-source verification | certified, no reasons |
| Transport/authorization tests | 54 passed |
| Newsletter unittest suite | 116 passed |
| NS3-K / NS3-O | 26 / 12 passed |
| GitHub CI | pass on `a755220` |
| Live Canvas mutations | 0 |
| Login-Keychain queries/prompts | 0 |

Remaining blockers, in order:

The only remaining dependency is the owner-mediated Keychain ceremony. Homeroom
R9 is generated from real Stage A uploads during execution.

No engineering blocker is known.
