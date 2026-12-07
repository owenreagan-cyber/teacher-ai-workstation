# Newsletter Studio 3.0 — Phase NS3-O: Production Activation Certification

```text
Status: WRITE-CAPABILITY BOUNDARY ENFORCED / PRODUCTION ARTIFACT CERTIFIED IN ISOLATION
Production activation: NOT AUTHORIZED
Live Canvas mutations: ZERO
```

NS3-O closes the final activation gap found by independent review: the signed
capability and Keychain replay authority were enforced only in the release
executor, while the canonical writer/client could be called directly with an
environment live flag and a Canvas token. That direct path is now blocked.

This phase does not publish Q2W9, does not change the front page, does not
create announcements, and does not issue a production capability.

## 1. Write-capability boundary

New module:
`scripts/newsletter_studio/publishing/write_capability.py`.

- The executor validates the signed capability and consumes the Keychain
  candidate + authorization claims.
- Public `consume_signed_authorization` verifies the pinned signature and never
  arms a write capability. The executor mints only after full candidate/target/
  before-state/approval validation and Keychain consumption.
- Only after that does it mint a process/thread-local, one-use write capability
  bound to the signed authorization, candidate, course, page, operation
  `PAGE_BODY_UPDATE`, before-state hash, and expected published/front-page
  state. The context is opaque; diagnostics return a copy.
- `TrustedLivePageBodyWriter.update_page_body` must consume the writer phase.
- `Phase22LiveCanvasClient.request` must see the writer phase and consumes the
  client phase for exactly one `PUT` to the authorized page path.
- The page PUT is body-only: `wiki_page[body]` is required; the only other
  permitted field is `wiki_page[published]` and it must match the authorized
  published state. `wiki_page[title]`, `wiki_page[front_page]`, and any other
  field are rejected.
- Any direct `LiveDeployClient.update_page`, any mutation to a different page,
  front page, announcement, assignment, page create/delete, or a second PUT
  fails closed with `RELEASE_CAPABILITY_REQUIRED`,
  `RELEASE_CAPABILITY_CONSUMED`, or `OPERATION_NOT_AUTHORIZED`.
- The executor clears the capability context in its `finally` path.

The public production entrypoint accepts no caller-supplied verification key,
replay authority, clock, or state root. It uses the pinned public key and the
trusted macOS Keychain authority; a fake writer uses only the local test
authority. Synthetic key, replay-authority, clock, and state-root injection
lives in the test harness, not in the installed production entrypoint. The
`writer` object remains a caller parameter, but a write still requires the
consumed capability context. Legacy environment + token paths cannot perform
a page-body write without the consumed signed capability.

Python-private names are not a sandbox. Code executing as the same OS user can
still import private helpers, invoke `security`, or read the owner key. The
strong boundary is the separate production artifact/process and the owner OS
account, not a Python module variable.

## 2. Tests

`tests/newsletter_studio/test_ns3o.py`:

| Test | Result |
| --- | --- |
| Direct trusted writer without capability | PASS — no fake PUT |
| Trusted writer with a minted capability | PASS — exactly one fake PUT |
| Writer reuse of the same capability | PASS — consumed refusal |
| Direct canonical client without capability | PASS — no network |
| Minted context without the trusted writer | PASS — writer required |
| Writer-consumed client PUT | PASS — exactly one fake PUT; second refused |
| Wrong course/page | PASS — refused |
| Front-page PUT under page-body capability | PASS — refused |
| Direct `LiveDeployClient.update_page` | PASS — no network, capability required |
| Public mint / unsigned consume | PASS — refused; no context |
| Page PUT title/published/front-page field | PASS — refused; body-only |
| Diagnostic snapshot mutation / context reuse | PASS — snapshot is a copy |

The existing NS3-K/L/M/N suites pass unchanged in behavior; the NS3-M mutation
redirect test now supplies the authorized capability and still refuses the
redirect.

## 3. Production artifact

The production artifact is built privately from the merged source revision:

- runtime tree only (no tests/docs/server/app surfaces);
- `BUILD_SUPPORTS_LIVE_WRITES=True` only in the artifact;
- public key pinned to `f9803812…c2642b`;
- operation allowlist `PAGE_BODY_UPDATE`;
- canonical `LiveDeployClient` construction certified with synthetic env;
- one fake production-writer PUT and a fake-writer end-to-end
  `SIMULATED_VERIFIED`;
- no live mutation entrypoint invoked;
- artifact payload/tarball hashes and the Q2W9 packet are private under
  `.local/ns3o`, mode `0600`, not committed.

The legacy environment prerequisites remain additional barriers for the
canonical client, not a substitute for the signed capability and Keychain.

Status never queries the owner login Keychain. A login Keychain search from a
status command can raise a `SecurityAgent` password dialog; the only bounded
owner-mediated Keychain action is the explicit release consume.

## 4. Q2W9 packet

The private packet records:

- course 26429, page 798104, slug `q2w9-december-14-18-2026`;
- published `true`;
- current body SHA-256 `fce415ea…e28143`;
- front page 798102 (Q2W8), unchanged;
- 24 announcements, 0 same-title Q2W9;
- candidate `ns3d-q2w9-r5-3985d4e3`, HTML `016e28bd…5dba08e`, content
  `3985d4e3…e0c5e010`;
- only `PAGE_BODY_UPDATE`; front page and announcements deferred;
- immediate visibility warning because the page is already published;
- no signed capability, approval, or authorization.

The owner must run a fresh read-only preflight immediately before any release.

## 5. Remaining owner action

1. Review the private artifact manifest/tarball and Q2W9 packet.
2. Unlock the Keychain for the release session.
3. Set the documented live-mode/approval environment and resolve Canvas
   credentials through the canonical loader.
4. Run a fresh read-only preflight.
5. Issue one short-lived signed `PAGE_BODY_UPDATE` capability with the exact
   confirmation phrase.
6. Run the production artifact executor with `TrustedLivePageBodyWriter` and the
   macOS Keychain replay authority.
7. Verify readback, published/front-page preservation, audit, and no
   announcements.

No live release is authorized by this document.
