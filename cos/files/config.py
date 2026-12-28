"""The owner's hand-written list of approved folders. Nothing in Master Chief writes it."""
from __future__ import annotations

import json
import os


def load_config(files_dir: str) -> tuple[tuple, str, str]:
    """(approved roots, quarantine root, problem). Any problem means no roots at all."""
    path = os.path.join(files_dir, "config.json")
    if not os.path.lexists(path):
        return (), "", "no folders are approved yet"
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        roots, held = data.get("roots", []), data.get("quarantine_root", "")
        if not (isinstance(roots, list) and all(isinstance(r, str) and os.path.isabs(r) for r in roots)):
            raise ValueError("roots")
        if not (isinstance(held, str) and (not held or os.path.isabs(held))):
            raise ValueError("quarantine_root")
    except (OSError, ValueError, AttributeError) as exc:
        return (), "", f"config.json cannot be read: {type(exc).__name__}"
    return tuple(roots), held, ""


def load_personal_drive(files_dir: str) -> str:
    """The owner's "personal_drive" entry, or "". Whether it really is one is decided by cos.files.drive."""
    try:
        with open(os.path.join(files_dir, "config.json"), encoding="utf-8") as f:
            value = json.load(f).get("personal_drive", "")
    except (OSError, ValueError, AttributeError):
        return ""
    return value if isinstance(value, str) else ""
