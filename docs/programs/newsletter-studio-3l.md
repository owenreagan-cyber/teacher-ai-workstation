# Newsletter Studio 3.0 — Phase NS3-L: Owner Key Ceremony and Activation Certification

```text
Status: KEY SETUP COMPLETE / TRUST ANCHOR VERIFIED / SIMULATION CERTIFIED
As of: 2026-12-06 (owner machine)
Live release: NOT AUTHORIZED
Live Canvas writes: ZERO
Build activation: BLOCKED BY DESIGN
```

NS3-L finishes the owner-side setup for the NS3-K signed release authority. It
installs an owner-generated Ed25519 key, pins the public key in a reviewed
commit, certifies the production-capable workflow against fake transport, and
leaves live publication separately unauthorized.

This phase does not publish Q2W9, does not select the front page, does not
create or schedule announcements, does not issue a production authorization,
and does not sign a live publication capability.

## 1. What was already true after NS3-K

- `release_authority.py` issues an Ed25519-signed, short-lived (maximum 900 s),
  single-use capability bound to candidate, manifest/HTML/content/verification
  hashes, Canvas environment, course/page/slug/title, operation, before-state,
  published/front-page state, approval nonce, issuer, and key ID.
- `production_release.py` performs one `PAGE_BODY_UPDATE` through an injected
  writer with backup-before-write, audit health, candidate claim, replay
  protection, readback, and read-only reconciliation.
- `BUILD_SUPPORTS_LIVE_WRITES` is `False`; the trusted live writer constructor
  refuses to exist in this build.
- No production key, approval, capability, or live write had been created.

## 2. Key ceremony

Performed with the reviewed NS3-K generator (`generate_keypair`), which uses
OpenSSL Ed25519, `umask 077`, atomic refuse-to-overwrite semantics, and writes
the public key from the private key.

| Item | Result |
| --- | --- |
| Private key | `~/.config/teacher-ai-workstation/release-authorization-private-key.pem` |
| Private key mode | `0600` |
| Private directory mode | `0700` |
| Public pin | `config/curriculum/canvas/production-release-authorization-public-key.pem` |
| Public key mode | `0644` |
| Key ID (SHA-256 of normalized PEM text) | `f980381236bfaf08648779a766e25f6d8affdff735ea06d65c9590e42dc2642b` |
| Owner private key in Git | No |
| Owner private key in `.local` evidence | No |
| Synthetic rehearsal keypair in `.local` | Created under an ignored rehearsal home, then deleted after certification |

The private key is not printed, copied into the repository, or exported to a
cloud-synchronized folder. It is an unencrypted PEM protected by owner-only
file permissions; that is the reviewed single-owner Mac model. A future
hardening phase may move it to an OS keychain or hardware-backed key, which
would be a new trust design, not an NS3-L change.

## 3. Trust anchor

The pinned public key is installed by this reviewed NS3-L change (a normal
commit once merged) and its SHA-256 key ID is recorded in
`config/curriculum/canvas/production-release-authorization.json`.

Verification performed in NS3-L:

- the PEM parses as an Ed25519 public key;
- the configured `trustAnchor.keyId` equals the SHA-256 of the pinned PEM;
- the private key signs a synthetic payload that the pin verifies;
- a changed payload, malformed signature, and an unrelated key all fail;
- an unsigned forged authorization fails against the real pin;
- the private key is absent from the Git index.

### Trust boundary

Protected against:

- accidental or forged local approval files;
- modified browser/API payloads;
- environment-variable or CLI activation;
- a changed candidate, target, before-state, operation, or Canvas environment;
- expired, future-dated, replayed, or approval-revoked capabilities;
- a fake writer or a non-canonical client being treated as live;
- a page changing between verification and transmission.

Not protected against:

- an attacker who controls the owner OS account and can read the `0600`
  private key;
- an attacker who can rewrite the pinned public key in a reviewed commit;
- rollback of the entire `.local` replay-marker tree;
- a hardware-level compromise of the Mac.

The repository pin plus the owner OS account is the root of trust. This is an
honest single-owner boundary, not a claim of remote immutability or a hardware
root.

## 4. Cryptographic self-tests

Run with synthetic payloads only. No production authorization was issued.

| Test | Result |
| --- | --- |
| Valid signature verifies | PASS |
| Modified payload rejected | PASS |
| Malformed signature rejected | PASS |
| Unrelated public key rejected | PASS |
| Unsigned forged authorization rejected | PASS |
| Missing pinned key rejected | PASS |
| Corrupted private key fails closed | PASS |
| Insecure private-key permissions rejected | PASS |
| Key generation refuses overwrite | PASS |

## 5. Activation readiness

`BUILD_SUPPORTS_LIVE_WRITES` remains `False`. That is deliberate and is not an
ad hoc workaround.

- Ordinary Newsletter Studio code does not import or call the production
  executor or the trusted live writer.
- Browser requests cannot activate a compiled module constant.
- Environment variables and local JSON files cannot enable live writes.
- `TrustedLivePageBodyWriter` requires a module-private construction token, the
  exact canonical `LiveDeployClient` type (subclasses are rejected), and an
  activated build. Direct construction, `object.__new__`, and subclass fakes do
  not enter the trusted-writer registry.
- `is_trusted_live_writer` requires an exact-class registry member and the
  activated build flag. The executor rejects any untrusted writer that declares
  `transport = "live"`. A non-live fake produces `SIMULATED VERIFIED` only.

Certifying the executable live path requires a separate reviewed activation
mission. That mission must intentionally change the build constant, wire the
canonical client, prove source revision and tests, and re-run this key and
adversarial suite. NS3-L does not do that.

## 6. Fake production rehearsal

A synthetic candidate, synthetic approval, synthetic Ed25519 credential, and a
recording fake writer were used. The rehearsal did not route through a live
Canvas HTTP mutation client.

Result: **SIMULATION CERTIFIED**.

Verified:

- exactly one page-body write call;
- no other mutation method was called;
- title, slug, published state, and front-page state preserved;
- body replaced and read back exactly;
- backup hash matched the before-state and the backup file was `0600`;
- authorization was consumed;
- audit ledger verified;
- no announcement store was created;
- the build remained disabled;
- the candidate HTML remained intact;
- lock, claim, and consumed markers were created owner-only (`0600`).

Evidence is private at
`.local/ns3l/fake-rehearsal-certification.json` (`0600`).

## 7. Q2W9 binding and candidate integrity

The frozen candidate `ns3d-q2w9-r5-3985d4e3` was verified read-only and was not
re-frozen, regenerated, or edited.

| Item | Result |
| --- | --- |
| Candidate | `ns3d-q2w9-r5-3985d4e3` (FROZEN) |
| HTML SHA-256 | `016e28bd27a9c33fe2c10b2128bae6a983a42ae089ec6bebe427181bb5dba08e` |
| Content hash | `3985d4e3daaacf595a4890c5b22a92b031726acf313bcb7f72471df9e0c5e010` |
| Sections | 18 |
| Family Quick Links | 11 |
| Renderer validation | PASS |
| Content integrity | PASS (75 phrases, 14 sections, 0 leaks, 0 missing) |
| Target | course 26429 / page 798104 / `q2w9-december-14-18-2026` |
| Planned operation | `PAGE_BODY_UPDATE` |
| Front page | DEFERRED |
| Announcements | DEFERRED |
| Local verification | CURRENT LOCAL VERIFIED |
| Canvas live state | HISTORICALLY VERIFIED (NS3-H; not re-fetched in NS3-L) |

Evidence is private at `.local/ns3l/candidate-integrity.json` (`0600`).

## 8. Owner authorization workflow (documented, not executed)

The future release session must:

1. display the exact candidate ID and frozen manifest;
2. display the current read-only Canvas course/page identity;
3. display the current page-body SHA-256;
4. display the intended replacement SHA-256;
5. show that the existing page is published;
6. explain that the page body becomes immediately visible;
7. list excluded operations: create/delete page, title, slug, published state,
   front page, announcements, assignments, rollback;
8. require the exact phrase
   `AUTHORIZE PAGE_BODY_UPDATE <candidate-id> <page-id>`;
9. issue a short-lived signed capability;
10. run a fresh read-only preflight;
11. back up the verified before-state;
12. execute exactly one page-body update;
13. verify live readback;
14. preserve the append-only audit record.

NS3-L documents and tests this procedure only. Steps 9–13 were not executed
against live Canvas, and no capability was issued.

## 9. Key recovery and rotation

| Situation | Procedure |
| --- | --- |
| Lost private key | Old capabilities cannot be re-signed. Generate a new key in a reviewed PR, replace the pin, and record the old key ID as retired. Never attempt to recover the private key from a backup or chat. |
| Corrupted private key | Treat as lost. Do not overwrite the pin silently; replace it through review. |
| Public-key mismatch | Stop. Do not auto-replace. Confirm the intended owner key, verify the fingerprint with the owner, and install through a reviewed commit. |
| Compromised key | Revoke outstanding approvals, stop release use, rotate the pin, preserve audit records, and record the incident. Existing signed capabilities expire within 900 seconds and are single-use. |
| Rotation | New keypair, new public pin, new `trustAnchor.keyId`, fresh self-test, reviewed commit. No automatic rotation. |
| Historical audit | Never delete or rewrite the append-only ledger. Preserve it with the retired key ID. |

There is no secure automatic recovery for a lost unencrypted key. That is a
documented limitation, not a hidden workaround.

## 10. Remaining dependencies before a live release

1. A separately reviewed activation mission that changes
   `BUILD_SUPPORTS_LIVE_WRITES` and wires the canonical live client.
2. A fresh read-only live target verification.
3. A fresh `PAGE_BODY_UPDATE` approval for the exact candidate.
4. An owner-issued signed capability with the exact confirmation phrase.
5. A fresh preflight, verified backup, one write, readback, and audit check.

Until all five exist, the correct state is `LIVE RELEASE NOT AUTHORIZED`.

## 11. Status vocabulary

```text
ENGINEERING READY
KEY SETUP COMPLETE
TRUST ANCHOR VERIFIED
SIMULATION CERTIFIED
LIVE RELEASE NOT AUTHORIZED
LIVE PUBLISHED VERIFIED
BLOCKED
```

Never display `LIVE PUBLISHED` from a simulation. Never claim key installation
is a published newsletter.

## 12. Commands and tests

```bash
bin/chief-of-staff --newsletter-production-authority-status
python3 tests/newsletter_studio/test_ns3l.py
python3 tests/newsletter_studio/test_ns3k.py
bash scripts/newsletter-studio-status.sh
```

## 13. Known limitations

- The pinned public key and the private key live on the same owner account;
  this is not a hardware-backed root and does not protect against a compromised
  owner session.
- An in-process attacker can mutate module state (for example the trusted-writer
  registry or the build flag). The boundary is accidental operation, malformed
  input, and injected data, not arbitrary code execution in the Python process.
- The key ID is a SHA-256 of the normalized PEM text, not an OpenSSL DER
  fingerprint. It is self-consistent with the pin and status script, but it is
  not directly comparable to `openssl pkey -pubin -outform DER | sha256sum`.
- There is no capability revocation command. A capability is invalidated by
  expiry, single-use consumption, or revoking the underlying approval.
- A synthetic rehearsal capability is labeled `canvasEnvironment: production`
  because the issuer has no environment switch. It is signed by a synthetic key,
  is isolated in the rehearsal home, and cannot verify against the owner pin.
- The replay markers under `.local` are unsigned local files; restoring an old
  copy can re-enable an unexpired capability. Capabilities are capped at 900
  seconds and single-use to limit this window.
- The canonical Canvas client uses `urllib`; non-GET redirects are refused by
  the standard handler, but a GET redirect could still carry the bearer token.
  Activation review must confirm redirect behavior or refuse redirects before
  live use.
- Certification evidence is private and checkout-specific; it is not
  reproducible from the repository alone. The committed tests are the
  reproducible proof.
- No production authorization, approval, or live write exists after NS3-L.
