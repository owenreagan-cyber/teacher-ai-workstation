"""NS3-V Stage A policy: exact Homeroom asset hosting.

This module is part of the certified artifact. It pins the Stage A course, the
folder hierarchy, the two allowed operation scopes, and the exact bytes of the
five approved illustrations. A Stage A run cannot upload a file whose size or
SHA-256 differs from these constants, even if the file on disk was altered.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import week9_live_authority as authority
from scripts.newsletter_studio.publishing.models import PublishingError

COURSE_ID = 26429
PARENT_PATH = "Course Files / Q2W9 Newsletter"
CHILD_PATH = "Course Files / Q2W9 Newsletter / Spirit Week"
STAGE_A_SCOPES = frozenset({
    authority.COURSE_FOLDER_CREATE,
    authority.COURSE_FILE_UPLOAD,
})

# Frozen from the approved R8 candidate asset manifest.
PINNED_ASSETS: dict[str, dict[str, Any]] = {
    "spirit-twinkle-tuesday": {
        "filename": "spirit-twinkle-tuesday.png", "mime": "image/png",
        "size": 113590,
        "sha256": "56ff5ada3f8b1dbba22bffab1c56968d2789a878594d6a769d1f73be6536c73f",
    },
    "spirit-winter-wonderland-wednesday": {
        "filename": "spirit-winter-wonderland-wednesday.png", "mime": "image/png",
        "size": 111818,
        "sha256": "50bcbf61e3539002c7798a7a4aa94918213d3e36752f16bf79d81855596b58d2",
    },
    "spirit-tinsel-toes-thursday": {
        "filename": "spirit-tinsel-toes-thursday.png", "mime": "image/png",
        "size": 76133,
        "sha256": "d43586ae4bdf347d3b4b55e2c8cbc4186411a7f81d367adcc0eca92016c3b2a5",
    },
    "spirit-festive-friday": {
        "filename": "spirit-festive-friday.png", "mime": "image/png",
        "size": 100344,
        "sha256": "582c9b52bc9d767b56f920c2517436f051f723faa669be4af1030f6fb2b0506f",
    },
    "winter-minute-to-win-it-family-picnic": {
        "filename": "winter-minute-to-win-it-family-picnic.png", "mime": "image/png",
        "size": 119718,
        "sha256": "a6aa3232407229d2f6398a1cc826ca542b47f9c802ab0271b183bff2da6a2a63",
    },
}


class StageAPolicyError(PublishingError):
    def __init__(self, message: str, *, code: str = "STAGE_A_POLICY_ERROR") -> None:
        super().__init__(message, code=code, status=403)


def assert_invariants() -> None:
    if COURSE_ID != 26429:
        raise StageAPolicyError("Stage A course must be 26429")
    if STAGE_A_SCOPES != frozenset({authority.COURSE_FOLDER_CREATE, authority.COURSE_FILE_UPLOAD}):
        raise StageAPolicyError("Stage A scope set is not the approved pair")
    if set(PINNED_ASSETS) != {
        "spirit-twinkle-tuesday", "spirit-winter-wonderland-wednesday",
        "spirit-tinsel-toes-thursday", "spirit-festive-friday",
        "winter-minute-to-win-it-family-picnic",
    }:
        raise StageAPolicyError("Stage A asset set changed")
    for entry in PINNED_ASSETS.values():
        if not entry["filename"].endswith(".png") or entry["mime"] != "image/png":
            raise StageAPolicyError("Stage A asset MIME/name policy changed")


def verify_asset_bytes(paths: dict[str, Path]) -> dict[str, bytes]:
    """Load each approved file and prove size and SHA-256 against the pin."""
    assert_invariants()
    if set(paths) != set(PINNED_ASSETS):
        raise StageAPolicyError("Stage A asset paths do not match the approved set")
    verified: dict[str, bytes] = {}
    for key, path in paths.items():
        pin = PINNED_ASSETS[key]
        data = Path(path).read_bytes()
        if len(data) != int(pin["size"]):
            raise StageAPolicyError(f"{key} size changed: {len(data)} != {pin['size']}", code="ASSET_BYTES_CHANGED")
        digest = hashlib.sha256(data).hexdigest()
        if digest != pin["sha256"]:
            raise StageAPolicyError(f"{key} SHA-256 changed", code="ASSET_BYTES_CHANGED")
        verified[key] = data
    return verified
