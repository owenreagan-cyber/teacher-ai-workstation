# Newsletter Studio 3.0 — Phase NS3-M: Production Activation Hardening

```text
Status: SECURITY CERTIFIED / PRODUCTION ACTIVATION BLOCKED / LIVE RELEASE NOT AUTHORIZED
As of: 2026-12-06 (owner machine)
Live Canvas mutations: ZERO
```

> NS3-N supersedes the replay-registry limitation below: a macOS Keychain
> candidate + authorization claim is now the authoritative replay record, so a
> normal `.local` restore cannot restore a consumed capability. See
> `docs/programs/newsletter-studio-3n.md`. Production activation remains blocked
> on a separate reviewed build-activation mission.

NS3-M closes the NS3-L security gaps without activating live publication:

- authenticated Canvas requests now refuse every redirect and every environment
  proxy, so a bearer token cannot be forwarded to an unapproved origin;
- replay/lock markers are atomically created and fsynced, and the remaining
  rollback limitation is explicit;
- NS3-K tests now fail closed under pytest discovery;
- private QA evidence is indexed by portability category;
- the trusted production writer boundary is re-verified;
- the production-capable release path is certified with fake transport only.

Live publication, front-page changes, announcements, and rollback remain
prohibited.

## 1. Baseline

NS3-L merged through PR #484 at `2b6377d`. The owner checkout remains
`feat/homeroom-newsletter-standard-v2` at `be5eec5` with 54 dirty entries.
NS3-M works in the isolated `taw-ns3m` worktree.

## 2. Authenticated HTTP redirect root cause

Newsletter Studio target verification used
`CanvasReadOnly._get_strict`, which called `urllib.request.urlopen` with an
`Authorization: Bearer <token>` header. Python's default redirect handler
follows GET/HEAD redirects and copies the authorization header to the new
request. The canonical deployment client (`Phase22LiveCanvasClient.request`)
had the same behavior for GET and could follow a redirected POST as a GET.

A compromised Canvas response, an unexpected proxy, or a misconfigured base URL
could therefore deliver the bearer token to a different origin.

## 3. Redirect policy

New shared module:
`scripts/canvas_llm_phase22/safe_http.py`.

Policy:

- **No automatic redirects** for any authenticated Canvas request, including
  GET and HEAD.
- Every 301/302/303/307/308 fails closed before `Location` is parsed and before
  a second request is made.
- Same-origin, cross-origin, relative, malformed, missing-`Location`, loop, and
  HTTPS-to-HTTP downgrade redirects are all refused.
- Environment `HTTP_PROXY`/`HTTPS_PROXY` values are ignored for authenticated
  Canvas requests. A proxy must not receive a token by accident. A future
  explicit proxy path requires separate review.
- Exception text is redacted: token values are replaced with `[REDACTED]`;
  URLs in diagnostics drop userinfo, query, and fragment.
- No client logs or prints `Authorization` headers or bearer tokens.
- HEAD responses redact `Set-Cookie`, `Authorization`, and
  `Proxy-Authorization`; HEAD cannot carry a request body.

Both canonical clients use the safe layer:

- `scripts/canvas_llm_intake/canvas_readonly.py`
- `scripts/canvas_llm_phase22/canvas_connection_manager.py`

`Phase22LiveCanvasClient` now also permits HEAD under the GET allowlist, so a
read-only HEAD probe cannot be confused with a write.

## 4. Redirect adversarial results

`tests/newsletter_studio/test_ns3m_http.py` runs a local loopback mock server
only. No Canvas contact.

| Case | Result |
|---|---|
| Ordinary GET success | PASS |
| Ordinary HEAD success | PASS |
| Same-origin 301/302/307/308 | PASS — refused, no second request |
| Cross-origin 301/302/307/308 | PASS — target receives nothing |
| HTTPS-to-HTTP downgrade | PASS — refused |
| Hostname case normalization | PASS — refused |
| Explicit port variation | PASS — refused |
| Subdomain redirect | PASS — refused |
| Malformed Location | PASS — refused |
| Relative Location | PASS — refused |
| Redirect loop | PASS — refused on first 3xx |
| Missing Location | PASS — refused |
| Environment proxy redirect | PASS — proxy ignored |
| Authentication failure | PASS — redacted |
| Server-echoed token | PASS — redacted |
| Logging/printing redaction | PASS — static check |
| HEAD response header redaction | PASS |
| Token absence at redirected origin | PASS |
| No mutation after redirect | PASS — 307 POST refused |
| Connection loss | PASS — fail closed, no retry |
| Same-origin pagination | PASS |
| Cross-origin pagination Link | PASS — refused |
| Live inventory redirect/pagination | PASS — refused, same-origin guarded |

## 5. Replay-marker integrity

Consumed authorization, approval-nonce, lock, and claim markers across
`release_authority.py`, `approvals.py`, `production_release.py`, `transport.py`,
`release.py`, and `front_page.py` now use `durable_exclusive_write`:

- `O_CREAT|O_EXCL` atomic creation;
- partial-write loop;
- file `fsync`;
- best-effort directory `fsync`;
- mode `0600`;
- corrupt or empty marker files fail closed because any existing marker blocks
  replay.

This is best-effort durable across a crash and durable across an ordinary
process restart. A crash between marker creation and the write can leave a
zero-byte/partial marker, which fails closed because any existing marker blocks
replay. Directory fsync is best-effort. It is **not rollback-resistant**. Restoring an older copy of the entire `.local` state tree
can remove a consumed marker and allow replay within the 900-second capability
TTL. The local architecture cannot establish a monotonic high-water mark.

Production activation is therefore explicitly blocked until one of these
exists:

- an OS-backed monotonic replay registry (for example a macOS Keychain-backed
  high-water mark with reviewed access); or
- an external append-only release service with trusted sequencing.

`authority_status()` reports:

```json
{
  "productionActivationBlocked": true,
  "replayRegistry": {
    "atomicExclusiveWrite": true,
    "fileAndDirectoryFsync": true,
    "rollbackResistant": false,
    "requiredForActivation": "OS-backed or external monotonic replay registry ..."
  }
}
```

The local hash-chained audit ledger remains tamper-evident for casual edits, not
remote-immutable.

## 6. Replay and concurrency results

`tests/newsletter_studio/test_ns3m_replay.py`:

| Case | Result |
|---|---|
| Durable atomic marker, `0600` | PASS |
| Consumed marker survives process restart | PASS |
| Corrupt marker reported, activation blocked | PASS |
| Concurrent consumption — one winner | PASS |
| Approval nonce replay refused | PASS |
| Lock/claim `0600` and duplicate refusal | PASS |
| Rollback limitation explicit | PASS |
| Expired/wrong candidate/target/operation | PASS (NS3-K suite) |
| Audit corruption / missing backup | PASS (NS3-K suite) |
| Ambiguous write / reconciliation | PASS (NS3-K suite) |

## 7. Test discovery correction

NS3-K `ok()` now raises `AssertionError` immediately instead of only appending
to a module list. Direct invocation still reports the full result; pytest now
fails closed.

| Runner | Result |
|---|---|
| Direct `test_ns3k.py` | PASS 22 |
| Direct `test_ns3l.py` | PASS 12 |
| Direct `test_ns3m_http.py` | PASS 20 |
| Direct `test_ns3m_replay.py` | PASS 13 |
| Local pytest on NS3-K/L/M | PASS 67 |
| CI direct invocation | PASS |
| CI pytest | Runs when pytest is installed; otherwise NOT RUN (direct CI invocation is authoritative) |

A pytest collection of NS3-L also exposed a shared-import state leak: the
NS3-L no-production-authorization test could see an NS3-K temp home. It now
uses the repository default owner state root, not another test's temp home.

## 8. Private QA evidence index

The NS3-L status warnings come from a fresh worktree without historical
private evidence. They are classified, not hidden:

| Category | Meaning | NS3-M status |
|---|---|---|
| A | Evidence exists in another authorized private location | 16 warnings are A/B |
| B | Evidence not carried into this worktree | Yes — symlinks intentionally absent |
| C | Evidence cannot be reproduced | None known |
| D | A currently required certification was not executed | None |

The private index is `.local/ns3m/evidence-index.json` (`0600`, ignored). It maps
each warning to the prior NS3-C/D/E/F/G/H evidence location and records that no
category-D gap exists. No status check was weakened.

## 9. Trusted production writer

Re-verified:

- exact `TrustedLivePageBodyWriter` class, module-private construction token,
  `WeakSet` registry;
- exact canonical `LiveDeployClient` type (subclasses rejected);
- executor rejects an untrusted writer declaring `transport="live"` with
  `LIVE_WRITES_DISABLED` before any GET or write;
- no ordinary browser route imports or calls the executor;
- no environment-only or local-JSON-only activation;
- exact signed capability, candidate, course/page, before-state, operation, and
  published/front-page binding remain required;
- backup-before-write, readback, audit, and no-retry behavior remain.

## 10. Production build readiness

`BUILD_SUPPORTS_LIVE_WRITES` remains `False`. No production build is available
in this phase, and no live mutation entrypoint was invoked.

Readiness status:

```text
ENGINEERING READY
TRUST ANCHOR VERIFIED
SECURITY CERTIFIED
PRODUCTION ACTIVATION BLOCKED — replay registry is not rollback-resistant
LIVE RELEASE NOT AUTHORIZED
```

The following remain pending before activation:

1. OS-backed or external monotonic replay authority.
2. Separately reviewed build-activation mission.
3. Fresh read-only Canvas target verification.
4. Fresh `PAGE_BODY_UPDATE` approval and signed capability.
5. Fresh preflight, backup, one write, readback, audit.

## 11. Synthetic release rehearsal

One bounded fake-transport rehearsal used a synthetic candidate, synthetic
approval, synthetic Ed25519 credential, and a recording fake writer.

Result: `SIMULATED VERIFIED`.

Verified: one body write, no other mutation, title/slug/published/front-page
preserved, backup `0600` and hash-matched, one consumed authorization, replay
refused, audit healthy, no announcement, no unrelated object, build disabled.

Evidence: `.local/ns3m/fake-rehearsal-certification.json` (`0600`, ignored).

Never labeled `LIVE PUBLISHED`.

## 12. Q2W9 operation invariants

The frozen candidate remains `ns3d-q2w9-r5-3985d4e3`. The only future operation
is `PAGE_BODY_UPDATE` on course 26429 / page 798104 / slug
`q2w9-december-14-18-2026`.

Deferred and prohibited in this phase:

- title or slug change;
- page creation or deletion;
- published-state change;
- front-page selection (Q2W8 remains the front page);
- announcement creation or scheduling;
- rollback.

No Q2W9 re-freeze or HTML regeneration occurred.

## 13. Known residual risks

- `.local` replay state is not rollback-resistant; activation is blocked.
- The owner private key shares the owner account with the state tree; OS account
  compromise defeats the key.
- No hardware-backed root or capability revocation command.
- `canvas_live_inventory.py` is migrated. Legacy standalone Canvas clients
  outside the Newsletter Studio/canonical deployment path still use `urllib`
  directly (`scripts/canvas-llm/canvas_api_client.py`,
  `scripts/canvas_llm_grade_check/reader.py`, and the metadata-fetch scripts).
  Do not use them for production release; a follow-up should migrate them to
  `safe_http` or retire them.
- The key ID is a SHA-256 of PEM text, not a DER fingerprint.
- CI does not run pytest because pytest is not a project dependency; local
  pytest is supplementary and direct CI invocation is authoritative.

## 14. Commands

```bash
bin/chief-of-staff --newsletter-production-authority-status
python3 tests/newsletter_studio/test_ns3m_http.py
python3 tests/newsletter_studio/test_ns3m_replay.py
python3 tests/newsletter_studio/test_ns3k.py
python3 tests/newsletter_studio/test_ns3l.py
python3 -m pytest tests/newsletter_studio/test_ns3k.py \
  tests/newsletter_studio/test_ns3l.py \
  tests/newsletter_studio/test_ns3m_http.py \
  tests/newsletter_studio/test_ns3m_replay.py -q
bash scripts/newsletter-studio-status.sh
```

## 15. Final boundary

This phase certifies the security boundary. It does **not** authorize or perform
publication. `LIVE RELEASE NOT AUTHORIZED` remains the correct status.
