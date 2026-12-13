"""Prompt-free macOS Keychain claim authority for weekly Canvas releases.

Why this module exists
----------------------
The Q2W9 replay authority (``replay_authority.py``) is part of the signed
``week9_artifact.COVERED_FILES`` set. Any byte change to it invalidates the
owner-certified Q2W9 activation record, so it is frozen historical evidence and
must not be edited. It also reads each claim with ``security
find-generic-password -w`` — four to six ACL-gated secret reads per consume.
Those reads are the recurring "wants to use your confidential information"
prompt: every new responsible-process identity (a new interpreter path, a
different harness, a re-signed helper) can be asked again, and "Always Allow"
does not reliably stick.

This module is the permanent replacement for the *weekly* publishing path. It
uses the Keychain **attribute channel** instead of the secret channel:

* ``security find-generic-password`` without ``-w``/``-g`` prints item
  attributes (service, account, comment, dates). Attribute reads are not gated
  by the item ACL: they raise no SecurityAgent dialog and they succeed even
  while the keychain is locked.
* The claim state needed for replay protection (authorization id, signed
  binding hash, claim-token hash) is encoded in the item **comment** attribute,
  so ``consume`` and ``release_candidate`` never request secret data.
* The only ACL-gated operations left are ``add`` (creates the item with this
  caller as the trusted application) and ``delete`` (does not require data
  access). Neither raises the "confidential information" prompt on an unlocked
  login keychain.

Measured behaviour (isolated temporary keychain, this machine):

===========================================  ======  ==================
operation                                    rc      prompt possible
===========================================  ======  ==================
attribute read (no ``-w``), keychain locked  0       no
attribute read (no ``-w``), unlocked         0       no
``-w`` read, keychain locked                 128     yes (interactive)
``-w`` read, unlocked + ACL mismatch         dialog  yes
add (atomic create-if-absent), unlocked      0/45    no
add on a locked keychain                     block   yes — pre-checked and
                                                     refused before the call
delete                                      0/44    no
===========================================  ======  ==================

The lock state is read with ``SecKeychainGetStatus`` (ctypes) before creating an
item, because ``add-generic-password`` on a locked keychain blocks on a dialog.
A locked keychain therefore fails immediately with ``reason="locked"`` instead
of prompting or hanging.

The claim token is never stored in clear text and never appears in process
arguments: only ``sha256(token)`` is written. The stored password bytes are
non-secret binding metadata (they contain no Canvas token, key, student data or
bearer value) and are never read by the release path.

Security properties preserved (same or stronger than the Q2W9 authority):

* ``add-generic-password`` without ``-U`` is an atomic create-if-absent.
* Two items per claim (candidate + authorization) plus an exclusive file lock.
* A candidate claimed by another authorization blocks a new claim.
* A consumed authorization cannot be replayed, including after a ``.local``
  restore. Owner-level deletion of the candidate/authorization items (or a full
  Keychain restore) is the remaining trust limit, exactly as documented for the
  Q2W9 authority. This module does not claim to defeat an owner who can delete
  Keychain items.
* Legacy items with no claim comment fail closed and require owner review.
* Wrong claim token, wrong binding, locked keychain and corrupt items all fail
  closed without writing.
* ``-A`` (allow any application) and ``-U`` (update) are never used, and only
  ``/usr/bin/security`` is trusted for the item.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import platform
import re
import secrets
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import keychain_cf
from scripts.newsletter_studio.publishing.models import sha_text
from scripts.newsletter_studio.publishing.replay_authority import (
    ALLOWED_RELEASE_PROOFS,
    AUTHORIZATION_ID_RE,
    ReplayAuthorityError,
    _LockMixin,
    authorization_account,
    binding_sha256,
    candidate_account,
)

SERVICE = "com.teacher-ai-workstation.newsletter.weekly-claims.v2"
#: Legacy Q2W9 claim service. Items here were written by the frozen
#: ``replay_authority.KeychainReplayAuthority`` and store their state in the
#: password payload (no comment). They are still authoritative replay evidence,
#: so the claim authority consults this service through the attribute channel
#: (never ``-w``) and fails closed when it finds anything it cannot bind.
LEGACY_SERVICE = "com.teacher-ai-workstation.newsletter.release-authority"
SCHEMA_VERSION = 1
SECURITY_PATH = Path("/usr/bin/security")
COMMENT_PREFIX = "ns3gold2"
DEFAULT_STATE_DIR = Path.home() / "Library" / "Application Support" / "TeacherAIWorkstation" / "weekly-claims"

_ICMT_RE = re.compile(r'^\s*"icmt"<blob>="(.*)"\s*$', re.MULTILINE)
_ACCT_RE = re.compile(r'^\s*"acct"<blob>="(.*)"\s*$', re.MULTILINE)

#: Set to True by a caller that has been explicitly authorized by the owner to
#: perform an ACL-gated secret read for diagnosis. Normal code never sets it.
ALLOW_INTERACTIVE_DIAGNOSTIC = False

#: ``kSecUnlockStateStatus`` from Security.framework.
_KCS_UNLOCKED = 0x1
_SECURITY_LIB: ctypes.CDLL | None = None
_SECURITY_LIB_LOADED = False


def _security_library() -> ctypes.CDLL | None:
    global _SECURITY_LIB, _SECURITY_LIB_LOADED
    if _SECURITY_LIB_LOADED:
        return _SECURITY_LIB
    _SECURITY_LIB_LOADED = True
    try:
        library = ctypes.CDLL(ctypes.util.find_library("Security") or "Security")
        library.SecKeychainOpen.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
        library.SecKeychainOpen.restype = ctypes.c_int32
        library.SecKeychainCopyDefault.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        library.SecKeychainCopyDefault.restype = ctypes.c_int32
        library.SecKeychainGetStatus.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        library.SecKeychainGetStatus.restype = ctypes.c_int32
        library.CFRelease.argtypes = [ctypes.c_void_p]
        _SECURITY_LIB = library
    except (OSError, AttributeError):
        _SECURITY_LIB = None
    return _SECURITY_LIB


def _attribute_channel_label() -> str:
    """Report the read channel without probing the Keychain."""
    state = keychain_cf.peek()
    if state.get("status") == "ready":
        return "corefoundation-secitembcopymatching"
    if state.get("status") == "unavailable":
        return "security-cli-attributes"
    return "not-probed"


def keychain_lock_state(keychain_path: str | Path | None = None) -> str | None:
    """Return ``unlocked`` / ``locked`` / ``None`` without prompting.

    Uses ``SecKeychainGetStatus`` directly. The ``security`` CLI cannot report
    this without asking for the keychain password, so a locked keychain would
    otherwise make ``add-generic-password`` block on a SecurityAgent dialog.
    ``None`` means the state could not be determined; callers then fall back to
    the CLI (which may prompt only in that degraded case).
    """
    target = "login" if keychain_path is None else str(Path(keychain_path).expanduser())
    library = _security_library()
    if library is None:
        return None
    reference = ctypes.c_void_p()
    if keychain_path is None:
        status = library.SecKeychainCopyDefault(ctypes.byref(reference))
    else:
        status = library.SecKeychainOpen(target.encode("utf-8"), ctypes.byref(reference))
    if status != 0 or not reference:
        return None
    try:
        flags = ctypes.c_uint32(0)
        if library.SecKeychainGetStatus(reference, ctypes.byref(flags)) != 0:
            return None
        return "unlocked" if flags.value & _KCS_UNLOCKED else "locked"
    finally:
        library.CFRelease(reference)


class ClaimAuthorityError(ReplayAuthorityError):
    """Keychain claim error. Subclasses the legacy error for code translation."""


def claim_payload(record: dict[str, Any], *, actor: str, claim_token: str) -> dict[str, Any]:
    """Non-secret claim record. Contains no bearer value."""
    return {
        "schemaVersion": SCHEMA_VERSION,
        "authorizationId": str(record.get("authorizationId")),
        "candidateId": record.get("candidateId"),
        "operation": record.get("operation"),
        "bindingSha256": binding_sha256(record),
        "claimTokenSha256": sha_text(claim_token),
        "consumedAt": datetime.now(timezone.utc).isoformat(),
        "actor": actor,
    }


def claim_comment(payload: dict[str, Any]) -> str:
    authorization_id = str(payload.get("authorizationId") or "")
    if not AUTHORIZATION_ID_RE.fullmatch(authorization_id):
        raise ClaimAuthorityError("authorization id is invalid for the claim authority", code="REPLAY_AUTHORITY_BAD_BINDING")
    return "|".join((
        COMMENT_PREFIX,
        f"auth={authorization_id}",
        f"binding={str(payload.get('bindingSha256') or '')}",
        f"claim={str(payload.get('claimTokenSha256') or '')}",
    ))


def parse_claim_comment(comment: str) -> dict[str, str]:
    if not comment or not comment.startswith(COMMENT_PREFIX + "|"):
        return {}
    fields: dict[str, str] = {}
    for part in comment.split("|")[1:]:
        key, _, value = part.partition("=")
        if key in ("auth", "binding", "claim"):
            fields[key] = value
    return fields


class KeychainClaimAuthority(_LockMixin):
    """Attribute-channel claim authority.

    ``keychain_path=None`` targets the owner login Keychain. Tests must inject an
    isolated temporary keychain.
    """

    kind = "macos-keychain-attribute"

    def __init__(
        self,
        *,
        keychain_path: str | Path | None = None,
        lock_path: str | Path | None = None,
        timeout_seconds: float = 2.0,
        service: str = SERVICE,
    ) -> None:
        self.service = str(service)
        self.keychain_path = Path(keychain_path).expanduser() if keychain_path else None
        self.lock_path = Path(lock_path).expanduser() if lock_path else DEFAULT_STATE_DIR / "claims.lock"
        self.timeout_seconds = timeout_seconds
        self.cli = str(SECURITY_PATH) if SECURITY_PATH.exists() else shutil.which("security")
        self.login_keychain = self.keychain_path is None
        #: ACL-gated secret-data reads issued by this instance. Stays 0.
        self.secret_reads = 0
        #: Keychain CLI process invocations issued by this instance.
        self.invocations = 0
        #: Attribute reads served by the in-process CoreFoundation channel.
        self.attribute_reads_cf = 0
        #: Attribute reads that had to fall back to the ``security`` CLI.
        self.attribute_reads_cli = 0
        #: Attribute reads of the legacy claim service (compatibility checks).
        self.legacy_reads = 0
        #: Login-Keychain channel cross-check (once per process).
        self._login_channel_verified = False
        self._login_positive_verified = False
        self._fast_channel_disabled = False
        #: Number of times the fast channel disagreed with the CLI authority.
        self.channel_mismatches = 0

    # -- process plumbing -------------------------------------------------
    def _args(self, args: list[str]) -> list[str]:
        if not self.cli:
            raise ClaimAuthorityError("macOS security CLI is unavailable", code="REPLAY_AUTHORITY_UNAVAILABLE")
        result = [self.cli, *args]
        if self.keychain_path is not None:
            result.append(str(self.keychain_path))
        return result

    def _run(self, args: list[str], *, secret_read: bool = False) -> subprocess.CompletedProcess:
        if secret_read:
            if self.login_keychain and not ALLOW_INTERACTIVE_DIAGNOSTIC:
                raise ClaimAuthorityError(
                    "refusing an interactive secret read of the login Keychain",
                    code="REPLAY_AUTHORITY_INTERACTIVE_BLOCKED",
                )
            self.secret_reads += 1
        self.invocations += 1
        try:
            return subprocess.run(
                self._args(args), capture_output=True, text=True, timeout=15, check=False,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            error = ClaimAuthorityError(
                "claim authority command failed (locked or awaiting authorization)",
                code="REPLAY_AUTHORITY_UNAVAILABLE",
            )
            error.reason = "locked_or_blocked"
            raise error from exc

    @staticmethod
    def _unavailable(result: subprocess.CompletedProcess) -> ClaimAuthorityError:
        stderr = (result.stderr or "").lower()
        locked = "cancel" in stderr or result.returncode in (36, 128)
        error = ClaimAuthorityError(
            "claim authority is locked; unlock the keychain and retry"
            if locked else "claim authority is unavailable",
            code="REPLAY_AUTHORITY_UNAVAILABLE",
        )
        error.reason = "locked" if locked else "unavailable"
        return error

    # -- Keychain primitives ---------------------------------------------
    def _locked_error(self) -> ClaimAuthorityError:
        error = ClaimAuthorityError(
            "the keychain is locked; unlock it and retry (no prompt was raised)",
            code="REPLAY_AUTHORITY_UNAVAILABLE",
        )
        error.reason = "locked"
        return error

    def _missing(self) -> None:
        """A missing item is only trusted when the keychain is not locked.

        ``SecItemCopyMatching`` for attributes normally works while locked, but
        a locked login keychain can surface as item-not-found. Treating that as
        "claim absent" would skip replay checks, so refuse instead.
        """
        if self.login_keychain and keychain_lock_state(None) == "locked":
            raise self._locked_error()
        return None

    def _cli_metadata(self, account: str, account_service: str) -> dict[str, str] | None:
        """``security`` attribute read (never ``-w``/``-g``)."""
        self.attribute_reads_cli += 1
        result = self._run(["find-generic-password", "-a", account, "-s", account_service])
        if result.returncode == 0:
            stdout = result.stdout or ""
            comment = _ICMT_RE.search(stdout)
            acct = _ACCT_RE.search(stdout)
            return {
                "account": acct.group(1) if acct else account,
                "comment": comment.group(1) if comment else "",
            }
        if result.returncode == 44 or "could not be found" in (result.stderr or "").lower():
            return self._missing()
        raise self._unavailable(result)

    def _fast_metadata(self, account: str, target_service: str) -> dict[str, str] | None:
        attributes = keychain_cf.read_attributes(
            service=target_service,
            account=account,
            keychain_path=str(self.keychain_path) if self.keychain_path is not None else None,
        )
        self.attribute_reads_cf += 1
        if attributes is None:
            return self._missing()
        return {"account": attributes.get("account") or account, "comment": attributes.get("comment") or ""}

    def _verify_login_channel(self, account: str, target_service: str) -> dict[str, str] | None:
        """Prove the in-process channel agrees with the CLI on the login Keychain.

        A negative-only probe cannot detect a channel that silently resolves to
        a different store. This positive control compares one real answer from
        both channels once per process; any disagreement permanently disables
        the fast path and the CLI attribute read is used instead.
        """
        self._login_channel_verified = True
        cli = self._cli_metadata(account, target_service)
        try:
            fast = self._fast_metadata(account, target_service)
            fast_ok = True
        except OSError:
            fast_ok = False
            fast = None
        if not fast_ok or (fast is None) != (cli is None) or (fast or {}).get("comment") != (cli or {}).get("comment"):
            self._fast_channel_disabled = True
            if fast_ok:
                self.channel_mismatches += 1
            return cli
        return fast

    def _metadata(self, account: str, *, service: str | None = None) -> dict[str, str] | None:
        """Attribute-only read. No prompt, works while locked.

        Uses the in-process CoreFoundation attribute channel when it is
        available (no process spawn, no secret data) and falls back to the
        ``security`` CLI attribute read otherwise. ``-w``/``-g`` are never used.
        """
        target_service = service or self.service
        if self.login_keychain and not self._login_channel_verified:
            return self._verify_login_channel(account, target_service)
        if self._fast_channel_disabled:
            return self._cli_metadata(account, target_service)
        try:
            result = self._fast_metadata(account, target_service)
        except OSError:
            self._fast_channel_disabled = True
            return self._cli_metadata(account, target_service)
        # Positive control: the first time a real login-Keychain item is found,
        # confirm the fast channel agrees with the CLI before trusting it.
        if self.login_keychain and not self._login_positive_verified and result is not None:
            cli = self._cli_metadata(account, target_service)
            if (cli or {}).get("comment") != result.get("comment"):
                self._fast_channel_disabled = True
                self.channel_mismatches += 1
                return cli
            self._login_positive_verified = True
        return result

    def _legacy_metadata(self, account: str) -> dict[str, str] | None:
        """Attribute-only look at the frozen Q2W9 claim service.

        The legacy items have no binding comment, so any hit is treated as
        unverifiable historical evidence and fails closed. This is the
        compatibility path: historical claims keep blocking replay, and an
        unreadable historical claim is never silently accepted as absent.
        """
        self.legacy_reads += 1
        return self._metadata(account, service=LEGACY_SERVICE)

    def read_payload(self, account: str) -> dict[str, Any] | None:
        """ACL-gated diagnostic read. Never used by the release path.

        Refuses the login Keychain unless the owner explicitly armed
        ``ALLOW_INTERACTIVE_DIAGNOSTIC``. Isolated keychains are allowed for
        tests.
        """
        result = self._run(["find-generic-password", "-a", account, "-s", self.service, "-w"], secret_read=True)
        if result.returncode == 0:
            try:
                value = json.loads((result.stdout or "").strip())
            except json.JSONDecodeError as exc:
                raise ClaimAuthorityError("claim item is corrupt", code="REPLAY_AUTHORITY_CORRUPT") from exc
            if not isinstance(value, dict):
                raise ClaimAuthorityError("claim item is malformed", code="REPLAY_AUTHORITY_CORRUPT")
            return value
        if result.returncode == 44 or "could not be found" in (result.stderr or "").lower():
            return None
        raise self._unavailable(result)

    def _add(self, account: str, payload: dict[str, Any]) -> str:
        # Creating an item in a locked keychain is itself interactive: the
        # CLI tries to unlock it and blocks on a dialog. Refuse first.
        if keychain_lock_state(self.keychain_path) == "locked":
            error = ClaimAuthorityError(
                "the keychain is locked; unlock it and retry (no prompt was raised)",
                code="REPLAY_AUTHORITY_UNAVAILABLE",
            )
            error.reason = "locked"
            raise error
        value = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        result = self._run([
            "add-generic-password", "-a", account, "-s", self.service,
            "-j", claim_comment(payload),
            "-w", value,
            "-T", self.cli or "/usr/bin/security",
        ])
        if result.returncode == 0:
            return "added"
        if result.returncode == 45 or "already exists" in (result.stderr or "").lower():
            return "exists"
        raise self._unavailable(result)

    def _delete(self, account: str) -> bool:
        result = self._run(["delete-generic-password", "-a", account, "-s", self.service])
        if result.returncode == 0:
            return True
        if result.returncode == 44 or "could not be found" in (result.stderr or "").lower():
            return False
        raise self._unavailable(result)

    @staticmethod
    def _describe(metadata: dict[str, str]) -> dict[str, Any]:
        comment = metadata.get("comment", "") or ""
        fields = parse_claim_comment(comment)
        prefixed = comment.startswith(COMMENT_PREFIX)
        complete = (
            prefixed
            and bool(AUTHORIZATION_ID_RE.fullmatch(fields.get("auth", "") or ""))
            and bool(re.fullmatch(r"[a-f0-9]{64}", fields.get("binding", "") or ""))
            and bool(re.fullmatch(r"[a-f0-9]{64}", fields.get("claim", "") or ""))
        )
        return {
            "authorizationId": fields.get("auth", ""),
            "bindingSha256": fields.get("binding", ""),
            "claimTokenSha256": fields.get("claim", ""),
            # No claim comment at all: written by the frozen legacy authority.
            "legacy": not prefixed,
            # Has our prefix but does not carry a complete, well-formed binding.
            "malformed": prefixed and not complete,
        }

    # -- public protocol --------------------------------------------------
    def claim_state(self, record: dict[str, Any]) -> str:
        """Read-only classification from the attribute channel.

        ``ABSENT`` | ``CONSUMED_BY_THIS_AUTHORIZATION`` | ``CLAIMED_BY_OTHER`` |
        ``LEGACY_UNVERIFIED`` | ``MALFORMED_CLAIM`` | ``UNAVAILABLE``.
        """
        accounts = (candidate_account(record), authorization_account(record))
        for account in accounts:
            metadata = self._metadata(account)
            if metadata is None:
                continue
            described = self._describe(metadata)
            if described["malformed"]:
                return "MALFORMED_CLAIM"
            if described["legacy"]:
                return "LEGACY_UNVERIFIED"
            if (described["authorizationId"] == str(record.get("authorizationId") or "")
                    and described["bindingSha256"] == binding_sha256(record)):
                return "CONSUMED_BY_THIS_AUTHORIZATION"
            return "CLAIMED_BY_OTHER"
        for account in accounts:
            if self._legacy_metadata(account) is not None:
                return "LEGACY_UNVERIFIED"
        return "ABSENT"

    def consume(self, record: dict[str, Any], *, actor: str = "weekly-release") -> dict[str, Any]:
        candidate = candidate_account(record)
        authorization = authorization_account(record)
        claim_token = secrets.token_hex(32)
        payload = claim_payload(record, actor=actor, claim_token=claim_token)
        binding_sha = payload["bindingSha256"]
        claim_sha = payload["claimTokenSha256"]
        fd = self._acquire_lock()
        try:
            prior_candidate = self._metadata(candidate)
            if prior_candidate is not None:
                prior = self._describe(prior_candidate)
                if prior["malformed"]:
                    raise ClaimAuthorityError(
                        "candidate claim comment is incomplete or malformed; refusing to proceed",
                        code="REPLAY_AUTHORITY_CORRUPT",
                    )
                if prior["legacy"]:
                    raise ClaimAuthorityError(
                        "candidate already has a claim recorded without binding metadata; "
                        "owner review is required before this operation can run",
                        code="REPLAY_AUTHORITY_CORRUPT",
                    )
                if prior["authorizationId"] == payload["authorizationId"] and prior["bindingSha256"] == binding_sha:
                    raise ClaimAuthorityError("authorization has already been consumed", code="AUTHORIZATION_REPLAY")
                raise ClaimAuthorityError(
                    f"candidate already has a release claim: {prior['authorizationId'] or 'unknown'}",
                    code="RELEASE_ALREADY_EXISTS",
                )
            prior_authorization = self._metadata(authorization)
            if prior_authorization is not None:
                prior = self._describe(prior_authorization)
                if prior["malformed"]:
                    raise ClaimAuthorityError(
                        "authorization claim comment is incomplete or malformed; refusing to proceed",
                        code="REPLAY_AUTHORITY_CORRUPT",
                    )
                if prior["legacy"]:
                    raise ClaimAuthorityError(
                        "this authorization was already consumed by a legacy claim; replay is refused",
                        code="AUTHORIZATION_REPLAY",
                    )
                if prior["bindingSha256"] == binding_sha:
                    raise ClaimAuthorityError("authorization has already been consumed", code="AUTHORIZATION_REPLAY")
                raise ClaimAuthorityError("authorization replay record does not match the signed binding", code="REPLAY_AUTHORITY_CORRUPT")

            # Historical Q2W9 claims live in the frozen legacy service. Only the
            # authorization account is checked: it is the durable replay record
            # the legacy authority always writes, and it is keyed by a random
            # authorization id, so a future week cannot collide with it. The
            # legacy candidate account is keyed by descriptor id (week-scoped
            # reuse would collide) and an orphan there is only possible after a
            # hard kill between the legacy adds; that is an owner-review case,
            # not a silent pass, and is documented in the GOLD 2.1 doc.
            # It is read
            # through the attribute channel only (the legacy payload is never
            # requested, so this cannot prompt). A hit fails closed; the new
            # claim is never recorded over unverifiable history.
            if self._legacy_metadata(authorization) is not None:
                raise ClaimAuthorityError(
                    "a legacy Keychain claim already exists for this authorization; "
                    "owner review is required before it can be released",
                    code="AUTHORIZATION_REPLAY",
                )

            if self._add(candidate, payload) == "exists":
                raise ClaimAuthorityError("candidate was claimed concurrently", code="RELEASE_ALREADY_EXISTS")
            try:
                authorization_result = self._add(authorization, payload)
            except BaseException:
                self._cleanup(candidate)
                raise
            if authorization_result == "exists":
                self._cleanup(candidate)
                raise ClaimAuthorityError("authorization was consumed concurrently", code="AUTHORIZATION_REPLAY")

            # One readback proves the comment channel round-tripped the signed
            # binding. A successful atomic ``add`` already proves creation, so a
            # second full describe adds no security and only costs a round trip.
            written_candidate = self._metadata(candidate)
            if written_candidate is None or not str(written_candidate.get("comment") or "").startswith(COMMENT_PREFIX):
                self._cleanup(candidate)
                raise ClaimAuthorityError("claim verification failed", code="REPLAY_AUTHORITY_CORRUPT")
            written = self._metadata(authorization)
            if written is None:
                raise ClaimAuthorityError("claim verification failed", code="REPLAY_AUTHORITY_CORRUPT")
            observed = self._describe(written)
            if (
                observed["authorizationId"] != payload["authorizationId"]
                or observed["bindingSha256"] != binding_sha
                or observed["claimTokenSha256"] != claim_sha
            ):
                raise ClaimAuthorityError("claim verification failed", code="REPLAY_AUTHORITY_CORRUPT")
            return {
                "authority": self.kind,
                "authorizationId": payload["authorizationId"],
                "bindingSha256": binding_sha,
                "claimToken": claim_token,
                "candidateAccount": candidate,
                "consumedAt": payload["consumedAt"],
                "secretReads": self.secret_reads,
                "attributeReadsCf": self.attribute_reads_cf,
                "attributeReadsCli": self.attribute_reads_cli,
                "legacyReads": self.legacy_reads,
            }
        finally:
            self._release_lock(fd)

    def _cleanup(self, account: str) -> bool:
        try:
            self._delete(account)
            return True
        except ClaimAuthorityError:
            return False

    def release_candidate(self, record: dict[str, Any], *, proof: str, claim_token: str) -> bool:
        if proof not in ALLOWED_RELEASE_PROOFS or not claim_token:
            raise ClaimAuthorityError(
                "candidate release requires the approved proof and consuming claim token",
                code="REPLAY_AUTHORITY_BAD_BINDING",
            )
        candidate = candidate_account(record)
        fd = self._acquire_lock()
        try:
            existing = self._metadata(candidate)
            if existing is None:
                return False
            observed = self._describe(existing)
            if observed["malformed"]:
                raise ClaimAuthorityError(
                    "candidate claim comment is incomplete or malformed; refusing to release",
                    code="REPLAY_AUTHORITY_CORRUPT",
                )
            if observed["legacy"]:
                raise ClaimAuthorityError(
                    "candidate claim predates binding metadata; owner review is required",
                    code="REPLAY_AUTHORITY_CORRUPT",
                )
            if (
                observed["authorizationId"] != str(record.get("authorizationId") or "")
                or observed["bindingSha256"] != binding_sha256(record)
                or not secrets.compare_digest(observed["claimTokenSha256"], sha_text(claim_token))
            ):
                raise ClaimAuthorityError(
                    "candidate claim does not match this consuming attempt",
                    code="REPLAY_AUTHORITY_CLAIM_MISMATCH",
                )
            return self._delete(candidate)
        finally:
            self._release_lock(fd)

    def probe(self) -> dict[str, Any]:
        if not self.cli or platform.system() != "Darwin":
            return {"available": False, "detail": "macOS security CLI is unavailable"}
        try:
            self._metadata("__ns3gold2_probe__")
        except ClaimAuthorityError as exc:
            return {"available": False, "detail": f"claim authority probe failed: {exc.code}"}
        return {
            "available": True,
            "detail": "attribute channel available; no secret data read",
            "lockState": keychain_lock_state(self.keychain_path) or "unknown",
        }

    def status(self) -> dict[str, Any]:
        available = bool(self.cli) and platform.system() == "Darwin"
        detail = "macOS Keychain claim authority available" if available else "macOS Keychain claim authority is unavailable"
        login_probe = "not_run"
        probed = False
        if available and self.keychain_path is not None:
            probe = self.probe()
            available = bool(probe["available"])
            probed = True
            login_probe = "ok" if available else "failed"
            if not available:
                detail = f"macOS Keychain claim authority probe failed: {probe['detail']}"
        elif available:
            # Deliberately does not query the login Keychain: report it as
            # unprobed rather than as working.
            detail = "security CLI available; login Keychain state not probed by status"
        return {
            "kind": self.kind,
            "available": available,
            "probed": probed,
            "service": self.service,
            "legacyService": LEGACY_SERVICE,
            "legacyClaimsChecked": True,
            "keychainPath": str(self.keychain_path) if self.keychain_path else "login",
            # Rollback resistance is only claimed when this instance actually
            # proved the claim path against a keychain it can see.
            "rollbackResistant": bool(available and probed),
            "fullKeychainRestoreResistant": False,
            "productionActivationBlocked": True,
            "loginProbe": login_probe,
            "accessModel": "keychain-attribute-channel",
            "secretDataReadsInNormalPath": self.secret_reads,
            "attributeReadChannel": _attribute_channel_label(),
            "attributeReadsCf": self.attribute_reads_cf,
            "attributeReadsCli": self.attribute_reads_cli,
            "legacyAttributeReads": self.legacy_reads,
            "fastChannelDisabled": self._fast_channel_disabled,
            "fastChannelMismatches": self.channel_mismatches,
            "detail": detail,
        }


class UnavailableClaimAuthority:
    kind = "unavailable"

    def consume(self, record: dict[str, Any], *, actor: str = "weekly-release") -> dict[str, Any]:
        raise ClaimAuthorityError("claim authority is unavailable", code="REPLAY_AUTHORITY_UNAVAILABLE")

    def release_candidate(self, record: dict[str, Any], *, proof: str, claim_token: str = "") -> bool:
        return False

    def claim_state(self, record: dict[str, Any]) -> str:
        return "UNAVAILABLE"

    def status(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "available": False,
            "service": SERVICE,
            "keychainPath": "unavailable",
            "probed": False,
            "rollbackResistant": False,
            "fullKeychainRestoreResistant": False,
            "productionActivationBlocked": True,
            "secretDataReadsInNormalPath": 0,
            "detail": "macOS Keychain claim authority is unavailable on this platform",
        }


def default_authority() -> Any:
    """Production claim authority, or a fail-closed unavailable one."""
    if platform.system() == "Darwin" and (SECURITY_PATH.exists() or shutil.which("security")):
        return KeychainClaimAuthority()
    return UnavailableClaimAuthority()
