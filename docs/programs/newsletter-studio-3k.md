# Newsletter Studio 3.0 — Phase NS3-K: Trusted Production Release Authority

```text
Status: PRODUCTION-CAPABLE / NOT ACTIVATED
Live Canvas writes: ZERO
Owner release authorization: NOT ISSUED
```

NS3-K resolves the NS3-J blocker by separating *simulation*, *read-only*, and
*trusted production* capability. It adds a signed owner release authority and a
single-write page-body executor. The live transport remains unavailable in this
build.

## 1. Root cause of the NS3-J blocker

NS3-J stopped because:

- `BUILD_SUPPORTS_LIVE_WRITES` was `False`;
- the existing release authorization was unsigned local JSON, so a local file,
  browser request, or environment flag could not be distinguished from owner
  authority;
- no trusted live page-body writer existed.

Changing the build constant alone would not have fixed the trust problem.

## 2. Trust layers

| Layer | Can mutate Canvas? | Use |
| --- | --- | --- |
| Read-only Canvas client | No, GET only | Target verification and readback |
| Fake Canvas transport | No | Simulations and contract tests |
| Signed release authority | No, issues a capability | Owner approval boundary |
| `TrustedLivePageBodyWriter` | Gated by build activation | Only future activated releases |
| `execute_page_body_release` | One page-body write through an injected writer | Enforces capability, backup, readback, audit |

There is no global writable Canvas singleton and no generic “turn all endpoints
live” mode.

## 3. Signed owner capability

`scripts/newsletter_studio/publishing/release_authority.py` implements an
Ed25519-signed, short-lived (5-minute default, hard maximum 900 seconds),
single-use authorization.

It binds:

- candidate ID, full manifest hash, HTML SHA-256, content fingerprint,
  source-verification fingerprint;
- production Canvas environment, course ID, page ID, slug, title;
- operation/scope `UPDATE_PAGE_BODY` / `PAGE_BODY_UPDATE`;
- expected before-state body hash, published state, front-page state;
- approval ID and approval nonce hash;
- issued-at, expiry, TTL, one-time authorization ID/nonce, issuer, key ID.

The signer also refuses a target whose course/page/slug/title differs from the
frozen candidate, a target whose `frontPage` is true, and any TTL above 900
seconds or below 1 second.

The owner private key lives at
`~/.config/teacher-ai-workstation/release-authorization-private-key.pem` with
mode `0600`, outside Git. The pinned public key path is
`config/curriculum/canvas/production-release-authorization-public-key.pem`.
No key is installed in this repository yet. Key generation runs under
`umask 077` and refuses to overwrite an existing private or pinned public key.

The owner confirmation phrase is exact:

```text
AUTHORIZE PAGE_BODY_UPDATE <candidate-id> <page-id>
```

A generic “approve” or “continue” does not authorize anything.

## 4. Threat model

Protected against:

- forged or edited approval JSON;
- browser/API payload tampering;
- environment/feature-flag activation;
- candidate, target, before-state, published, or front-page changes;
- wrong operation, expired/future authorization, replay, concurrent execution;
- missing/corrupt backup, missing public key, audit-ledger corruption;
- fake-to-live writer confusion.

Not protected against:

- an attacker who controls the owner OS account and can read the `0600` private
  key;
- a reviewed commit that replaces the pinned public key;
- deliberate re-writing or rollback of the entire `.local` newsletter state
  tree (consumed markers, approval files, release reports), including pointing
  `NEWSLETTER_STUDIO_HOME` at a pre-consumption copy;
- deliberate re-writing of the local audit ledger.

These are explicit trust anchors, not claims of remote immutability. The
consumed-authorization marker, consumed approval nonce, and release reports are
unsigned local files; they prevent replay within one intact state tree, not
against someone who can restore an older copy of that tree. Activation should
consider signing or externalizing the replay markers.

## 5. Single-write executor

`scripts/newsletter_studio/publishing/production_release.py`:

1. validates the signed capability and re-checks the stored approval;
2. requires a healthy audit ledger;
3. rejects an existing completed or partial production release for the same
   candidate;
4. acquires a single-release lock and a candidate-level claim (an uncertain
   result keeps the claim so no second release can start);
5. GETs the exact page and requires exact ID, title, slug, course, published
   state, front-page state, and before-state hash;
6. writes a complete backup under `.local` with mode `0600` and verifies its
   hash and size;
7. consumes the authorization and approval nonce;
8. performs exactly one page-body write;
9. reads back and verifies identity, preserved state, and either the exact HTML
   hash or the approved semantic contract (visible text, links, section order);
10. writes the release report and final audit event while still holding the
    lock, then releases it.

`LIVE PUBLISHED — VERIFIED` is returned only for the gated
`TrustedLivePageBodyWriter` class in an activated build. Any injected fake,
including one that declares `transport = "live"`, is labeled
`SIMULATED VERIFIED — READBACK VERIFIED` and is never presented as live.

No retries, no automatic rollback, no front-page parameter, no announcement,
no assignment, no page creation, no deletion, no title/slug change.

A fake writer always produces `SIMULATED_VERIFIED — READBACK VERIFIED`.
`LIVE PUBLISHED — VERIFIED` is only possible with the gated
`TrustedLivePageBodyWriter`, which is unavailable in this build.

## 6. Page-only scope

Only `PAGE_BODY_UPDATE` is executable. `FRONT_PAGE_SELECTION`,
`ANNOUNCEMENT_CREATE`, `ANNOUNCEMENT_UPDATE`, `ANNOUNCEMENT_SCHEDULE`, and
`ROLLBACK_EXECUTE` cannot be authorized by this capability. Front-page and
announcement approvals remain separate and are not part of the page-body
executor.

## 7. Activation prerequisites

Live writes remain disabled. A future release requires **all** of:

1. A separate reviewed activation mission that intentionally changes
   `BUILD_SUPPORTS_LIVE_WRITES` and wires `TrustedLivePageBodyWriter` to the
   canonical live client, with full tests and PR governance.
2. Owner generation of the Ed25519 key at the documented private path.
3. Installation of the public key in a reviewed commit.
4. A fresh live target check and a fresh `PAGE_BODY_UPDATE` approval for the
   exact candidate.
5. An owner-issued signed capability with the exact confirmation phrase.
6. A fresh passing preflight, verified backup, one write, readback, and audit
   verification.

No production key, approval, capability, or live token is created in NS3-K.

## 8. Status language

Use:

```text
SIMULATED VERIFIED
PRODUCTION-CAPABLE BUT NOT AUTHORIZED
LIVE PUBLISHED — VERIFIED
BLOCKED
```

Never display `LIVE PUBLISHED` from a simulation. The ordinary Studio has no
live Publish button in this phase.

## 9. Commands

```bash
# Read-only authority status
bin/chief-of-staff --newsletter-production-authority-status
python3 -m scripts.newsletter_studio.publishing.release_authority status

# Owner-only key generation (NOT run in NS3-K)
python3 -m scripts.newsletter_studio.publishing.release_authority keygen \
  --private-key ~/.config/teacher-ai-workstation/release-authorization-private-key.pem \
  --public-key config/curriculum/canvas/production-release-authorization-public-key.pem

# Owner-signed capability (NOT run in NS3-K)
python3 -m scripts.newsletter_studio.publishing.release_authority issue \
  --candidate <candidate> --before <before-sha> \
  --course 26429 --page <page-id> --slug <slug> --title <title> \
  --confirmation "AUTHORIZE PAGE_BODY_UPDATE <candidate> <page-id>"
```

The signed capability is not a Canvas token and is not stored in a candidate or
approval manifest.

## 10. Tests

`tests/newsletter_studio/test_ns3k.py` covers signature forgery, wrong keys,
tampered payloads, candidate/target/before-state binding, expiry, future dating,
revocation, replay, cross-candidate use, wrong operation, concurrent lock,
missing/corrupt backup, audit corruption, lost response and read-only
reconciliation, Canvas-normalized readback, malformed readback, private-key
permissions, fake-to-live isolation, process restart, and the disabled build
flag.

## 11. Current Q2W9 status

The Q2W9 candidate remains frozen and unreleased. No signed capability exists,
no live public key is installed, and no live write occurred. The NS3-J checkpoint
remains the release reference; NS3-K adds the missing trust architecture without
authorizing publication.
