#!/usr/bin/env python3
"""Release guards for the Homeroom newsletter.

Small, deterministic helpers that decide whether a correction announcement may
be created. They exist so duplicate publication is tested, not just described in
a runbook.

Usage:
    python3 -m scripts.homeroom_newsletter.release
"""
from __future__ import annotations

import re
import sys
from typing import Iterable

CORRECTION_PREFIX = "updated 4th grade happenings"

CREATE = "CREATE"
SKIP_EXISTING = "SKIP_EXISTING"
BLOCK_DUPLICATES = "BLOCK_DUPLICATES"


def normalize_title(title: str) -> str:
    text = re.sub(r"[^a-z0-9]+", " ", (title or "").casefold())
    return re.sub(r"\s+", " ", text).strip()


def is_correction_title(title: str) -> bool:
    return normalize_title(title).startswith(CORRECTION_PREFIX)


def classify_announcement(existing_titles: Iterable[str], proposed_title: str) -> str:
    """Return CREATE, SKIP_EXISTING, or BLOCK_DUPLICATES.

    Two or more equivalent correction announcements block a new one: a human
    must reconcile them first. Exactly one means the correction already exists.
    """
    proposed = normalize_title(proposed_title)
    matches = [
        title for title in existing_titles
        if normalize_title(title) == proposed
        or (is_correction_title(proposed) and is_correction_title(title))
    ]
    if len(matches) >= 2:
        return BLOCK_DUPLICATES
    if matches:
        return SKIP_EXISTING
    return CREATE


def command_self_test() -> int:
    assert classify_announcement([], "Updated 4th Grade Happenings — December 7–11") == CREATE
    assert classify_announcement(
        ["Updated 4th Grade Happenings — December 7–11"],
        "Updated 4th Grade Happenings — December 7–11",
    ) == SKIP_EXISTING
    assert classify_announcement(
        ["Updated 4th Grade Happenings — December 7–11", "Updated 4th Grade Happenings — Dec 7-11"],
        "Updated 4th Grade Happenings — December 7–11",
    ) == BLOCK_DUPLICATES
    assert classify_announcement(
        ["Class 4-A — Week of December 7–11", "4th Grade Happenings - Week 6"],
        "Updated 4th Grade Happenings — December 7–11",
    ) == CREATE
    print("PASS homeroom release self-test")
    return 0


if __name__ == "__main__":
    sys.exit(command_self_test())
