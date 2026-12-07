# Newsletter Studio 3.0 — Phase NS3-N: Trusted Replay Authority

```text
Status: ENGINEERING CERTIFIED / TRUST ANCHOR VERIFIED / REPLAY AUTHORITY CERTIFIED
Certification source: isolated temporary-Keychain tests (7-day evidence TTL)
Production activation: BLOCKED (build activation mission not performed)
Live release: NOT AUTHORIZED
Live Canvas mutations: ZERO
As of: 2026-12-07 (owner machine)
```

NS3-N resolves the NS3-M rollout blocker: a normal `.local` state restore could
erase local replay markers and make a signed capability reusable. The authority
is now a macOS Keychain claim, outside the rollback-prone application state.

This phase does not publish, does not issue a production authorization, does
not flip `BUILD_SUPPORTS_LIVE_WRITES`, and does not touch the front page,
announcements, assignments, or rollback.

## 1. Exact blocker

NS3-M made local markers atomic, `0600`, and fsynced. They are durable across a
normal restart but are still local files. Restoring an older `.local` tree can
remove a consumed-authorization marker, a consumed approval nonce, a candidate
claim, and the release report. The signed capability could then be replayed
inside its remaining TTL.

A local hash chain cannot fix a whole-tree rollback. NS3-N therefore moved the
authoritative consumption decision outside `.local`.

## 2. Architecture

New module:
`scripts/newsletter_studio/publishing/replay_authority.py`.

The macOS Keychain is the authoritative registry. Each consumption creates two
items under the service
`com.teacher-ai-workstation.newsletter.release-authority`:

| Item account | Purpose |
| --- | --- |
| `candidate:<candidateId>:<operation>` | Prevents a second authorization or reissue for the same candidate/operation |
| `authorization:<authorizationId>` | Prevents replay of the exact signed capability |

Each payload contains only public binding metadata and a SHA-256 binding hash:
authorization ID, candidate ID, operation, binding hash, consumed-at, actor.
No Canvas token, private key, student data, or full newsletter content is
stored.

The binding includes the signed authorization ID, candidate ID, manifest hash,
HTML SHA-256, content hash, verification hash, Canvas environment, course,
page, slug, title, scope, operation, before-state hash, published/front-page
expectations, issued-at, expiry, nonce, issuer, key ID, approval ID, approval
nonce hash, and signature algorithm.

## 3. Why this is trustworthy

The relevant Keychain behavior was proven on this Mac against an isolated
temporary keychain, not the login Keychain:

- `security add-generic-password` **without `-U`** creates an item only if it
  does not already exist.
- A duplicate add is refused atomically.
- `security find-generic-password` with an explicit keychain path retrieves the
  item; a missing item returns macOS status 44.
- A locked keychain fails closed.
- The temporary keychain is not added to the login search list; items added to
  it are not visible without the explicit path.
- The owner login Keychain is only probed read-only for a nonexistent item to
  report availability; no item is created by status.

A normal `.local` restore does not touch the Keychain. A consumed capability
therefore remains consumed even if the entire local application state is
restored.

The status command does not write to the login Keychain. It trusts the
`CERTIFIED` status only when a fresh private evidence file from the isolated
temporary-Keychain tests exists (`.local/ns3n/keychain-certification.json`,
7-day TTL). Without that evidence it reports `AVAILABLE / WRITE PATH UNPROVEN`,
not `CERTIFIED`.

## 4. Atomicity and concurrency

- A per-process `flock` lock serializes consumers on the owner machine.
- The Keychain `add` without `-U` is the atomic create-if-absent decision.
- Concurrent consumers produce exactly one winner; the others fail with
  `AUTHORIZATION_REPLAY` or `RELEASE_ALREADY_EXISTS`.
- Cross-process testing uses two independent Python processes against the same
  temporary keychain; exactly one wins.
- A candidate claim is created before the authorization claim. A new
  authorization for the same candidate/operation cannot silently override an
  unresolved release.

## 5. Commit and crash semantics

The commit point is the successful Keychain candidate + authorization claim.

Before a Canvas PUT is transmitted, the capability is durably unavailable for
another independent write.

- Crash before the Keychain claim: no consumption, no write; a retry is safe.
- Crash after the Keychain claim but before the local marker/report: the
  capability is consumed and cannot be replayed. If the write outcome is
  ambiguous, report `PARTIAL_UNKNOWN` and reconcile read-only.
- Crash after a successful write: the claim remains; a new authorization is
  blocked.
- No automatic retry. No automatic rollback.
- A proven no-write failure (`WriteNotSent`, `BeforeStateChanged`) releases the
  candidate claim only if the claim binding matches. The authorization claim
  remains consumed.
- An ambiguous write never releases the candidate claim.

## 6. Failure behavior

| Condition | Result |
| --- | --- |
| Keychain locked/unavailable | `REPLAY_AUTHORITY_UNAVAILABLE`; no write |
| Keychain item corrupt/mismatched | `REPLAY_AUTHORITY_CORRUPT`; no write |
| Duplicate authorization | `AUTHORIZATION_REPLAY`; no write |
| Candidate already claimed by another authorization | `RELEASE_ALREADY_EXISTS`; no write |
| Concurrent consumer | one winner; others fail closed |
| Local state restored | Keychain claim survives; replay refused |
| Full Keychain restore or owner deletion | Residual trust limit; documented below |

## 7. Local rollback and remaining limits

Resolved:

- restoring `.local` no longer restores a consumed capability;
- restoring the local release report/claim does not remove the Keychain claim;
- a new authorization for the same candidate cannot override the Keychain
  candidate claim.

Still not proved:

- a full restore of the owner's Keychain itself, or owner-level deletion of the
  Keychain items, can remove the claims;
- the Keychain has no general compare-and-swap or monotonic counter; the
  guarantee is per-item atomic creation plus the process lock;
- the item ACL trusts the `/usr/bin/security` CLI, which any process under the
  owner account can invoke;
- the owner OS account remains the root of trust.

These are explicit limits, not hidden claims. A full Keychain restore is an
owner-level backup action, not a normal application-state restore.

## 8. Integration

`release_authority.consume_signed_authorization` now:

1. rejects an existing local marker;
2. consumes the Keychain candidate + authorization claims;
3. writes the local marker as secondary evidence;
4. fails closed if the Keychain or local evidence write fails.

The executor passes an optional `replay_authority`; production defaults to the
macOS Keychain. A trusted live writer is rejected unless the authority kind is
`macos-keychain`, so a test authority cannot be injected into a live release.
Synthetic tests and rehearsals explicitly inject the test-only
`FileReplayAuthority`, which is never selected by `default_replay_authority()`.

On a proven no-write failure, the executor calls `release_replay_claim` only
after the failure is known to be pre-transmission. An ambiguous write keeps the
claim.

## 9. Test evidence

`tests/newsletter_studio/test_ns3n.py` runs actual macOS Keychain tests in an
isolated temporary keychain. It never creates items in the login Keychain under
the production service.

| Test | Result |
| --- | --- |
| Default authority is Keychain (or unavailable), never file-test | PASS |
| File authority is test-only and single-use | PASS |
| Keychain first consumption | PASS |
| Keychain duplicate rejected | PASS |
| Candidate claim blocks new authorization | PASS |
| Corrupt/mismatched item rejected | PASS |
| Locked Keychain fails closed | PASS |
| `.local` restore cannot replay through Keychain | PASS |
| Cross-process consumers: one winner | PASS |
| Keychain add is atomic with independent locks | PASS |
| Proven no-write candidate release is binding-scoped | PASS |
| Payload contains no Canvas token/private key | PASS |
| Login Keychain status probe is read-only | PASS |
| Live release with a test authority rejected | PASS |

`test_ns3n.py` has 12 tests (the actual Keychain subset runs on macOS). On
non-macOS or without the `security` CLI, the Keychain tests report `NOT RUN`;
the file authority and status-contract tests still run.

## 10. Production build readiness

`BUILD_SUPPORTS_LIVE_WRITES` remains `False`. No production build was activated
and no live mutation entrypoint was invoked.

Status:

```text
ENGINEERING CERTIFIED
TRUST ANCHOR VERIFIED
REPLAY AUTHORITY CERTIFIED (isolated temporary-Keychain evidence)
PRODUCTION ACTIVATION BLOCKED — build activation mission not performed
LIVE RELEASE NOT AUTHORIZED
```

The replay-authority blocker is resolved. The remaining activation dependency is
a separately reviewed build-activation mission, followed by a fresh read-only
target check, fresh approval, signed capability, preflight, backup, one write,
readback, and audit.

## 11. Owner actions and recovery

- If the Keychain is locked, unlock it before a future release; the release fails
  closed while locked.
- If a crash leaves a candidate claim after a **proven** no-write failure, the
  owner may remove only the matching candidate item:
  `security delete-generic-password -s com.teacher-ai-workstation.newsletter.release-authority -a 'candidate:<candidate-id>:PAGE_BODY_UPDATE'`
- Never remove a candidate claim after an ambiguous write. Reconcile read-only
  first.
- Do not delete authorization items to "retry"; they are the replay evidence.
- A full Keychain restore is a trust-limit event; stop and review before any
  release.

## 12. Commands

```bash
bin/chief-of-staff --newsletter-production-authority-status
python3 tests/newsletter_studio/test_ns3n.py
python3 tests/newsletter_studio/test_ns3c.py  # baseline
bash scripts/newsletter-studio-status.sh
```

## 13. Final boundary

NS3-N certifies the replay authority and engineering boundary. It does **not**
authorize publication. `LIVE RELEASE NOT AUTHORIZED` remains the correct status.
