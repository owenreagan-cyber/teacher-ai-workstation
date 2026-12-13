"""Quarantine registry for the frozen Q2W9 publishing paths.

The Q2W9 release is certified history. Thirteen executor modules are hashed by
the owner-signed Q2W9 activation record (``week9_artifact.COVERED_FILES``), so
editing any of them invalidates that signature. Two of those modules still
contain the legacy replay authority call sites that read claim state with
``security find-generic-password -w`` — the recurring macOS Keychain dialog.

Those files cannot be changed in place. Instead this module makes the boundary
explicit and machine-checkable:

* the **canonical** weekly publisher is ``weekly_runner`` and it consumes claims
  only through ``keychain_claims`` (attribute channel, zero secret reads);
* every frozen module that still carries a legacy replay call is listed here as
  ``QUARANTINED`` — historical verification only, never a production
  publishing entrypoint;
* ``assert_canonical_authority`` refuses a legacy authority instance inside the
  weekly publisher, so even an injected caller cannot reintroduce the `-w`
  path;
* ``scan`` gives status scripts and the GOLD packet a deterministic answer to
  "which paths could still prompt?".

A future re-certification that removes the legacy call sites must also re-sign a
new activation record with the owner key. That is an owner ceremony, not an
agent action.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing.models import REPO_ROOT, PublishingError

QUARANTINED = "QUARANTINED"
CANONICAL = "CANONICAL"

#: Frozen modules that still contain a legacy ACL-gated replay call site.
LEGACY_MODULES: dict[str, str] = {
    "scripts/newsletter_studio/publishing/replay_authority.py":
        "frozen Q2W9 replay authority; only ``KeychainReplayAuthority`` uses ``-w``",
    "scripts/newsletter_studio/publishing/release_authority.py":
        "frozen Q2W9 signed-authorization registry; defaults to the legacy replay authority",
    "scripts/newsletter_studio/publishing/week9_live_authority.py":
        "frozen Q2W9 capability authority; falls back to the legacy replay authority",
    "scripts/newsletter_studio/publishing/week9_stage_a_runner.py":
        "frozen Q2W9 Stage A runner; reports the legacy authority status",
}

#: The one supported production publisher and its claim authority.
CANONICAL_MODULES: dict[str, str] = {
    "scripts/newsletter_studio/publishing/weekly_runner.py": "canonical weekly publisher",
    "scripts/newsletter_studio/publishing/keychain_claims.py": "prompt-free claim authority",
    "scripts/newsletter_studio/publishing/keychain_cf.py": "in-process attribute reader",
}

_LEGACY_CALL = re.compile(r"default_replay_authority\s*\(")
_SECRET_READ = re.compile(r"find-generic-password[\"'\s,\]]*[^\n]*?-w")

ALLOWED_AUTHORITY_KINDS = frozenset({"macos-keychain-attribute"})


class LegacyPathError(PublishingError):
    def __init__(self, message: str, *, code: str = "LEGACY_PATH_BLOCKED") -> None:
        super().__init__(message, code=code, status=403)


def _reads(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def scan() -> list[dict[str, Any]]:
    """Classify every module in the registry from the working tree."""
    rows: list[dict[str, Any]] = []
    for relative, note in sorted({**LEGACY_MODULES, **CANONICAL_MODULES}.items()):
        path = REPO_ROOT / relative
        text = _reads(path)
        canonical = relative in CANONICAL_MODULES
        rows.append({
            "module": relative,
            "role": CANONICAL if canonical else QUARANTINED,
            "present": path.exists(),
            "note": note,
            "legacyAuthorityCallSites": len(_LEGACY_CALL.findall(text)),
            "secretReadPattern": bool(_SECRET_READ.search(text)),
            "productionPublishingEntrypoint": canonical,
        })
    return rows


def legacy_call_sites() -> list[dict[str, Any]]:
    rows = [row for row in scan() if row["legacyAuthorityCallSites"]]
    return [
        {
            "module": row["module"],
            "callSites": row["legacyAuthorityCallSites"],
            "quarantined": row["role"] == QUARANTINED,
        }
        for row in rows
    ]


def assert_canonical_authority(authority: Any) -> None:
    """Refuse the legacy ACL-gated production authority.

    The default authority is always the prompt-free claim channel. A file-backed
    authority can only be injected explicitly by a test, never selected by
    ``default_authority`` or the CLI, and the GOLD packet labels it ``testOnly``.
    What must never happen is the frozen ``macos-keychain`` authority — the one
    that reads claim state with ``-w`` — silently re-entering the weekly path.
    """
    kind = str(getattr(authority, "kind", "") or "")
    if kind == "macos-keychain":
        raise LegacyPathError(
            "the weekly publisher requires the prompt-free claim authority; the legacy "
            "macos-keychain replay authority reads claim state with -w and is quarantined",
            code="LEGACY_AUTHORITY_REFUSED",
        )


def status() -> dict[str, Any]:
    rows = scan()
    quarantined = [row for row in rows if row["role"] == QUARANTINED]
    canonical = [row for row in rows if row["role"] == CANONICAL]
    return {
        "canonicalPublisher": "scripts/newsletter_studio/publishing/weekly_runner.py",
        "canonicalAuthority": "scripts/newsletter_studio/publishing/keychain_claims.py",
        "canonicalModules": canonical,
        "quarantinedModules": quarantined,
        "quarantinedLegacyCallSites": sum(row["legacyAuthorityCallSites"] for row in quarantined),
        "canonicalLegacyCallSites": sum(row["legacyAuthorityCallSites"] for row in canonical),
        "verdict": "PASS" if not any(row["legacyAuthorityCallSites"] for row in canonical) else "FAIL",
    }
