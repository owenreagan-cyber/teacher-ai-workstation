#!/usr/bin/env python3
"""Regression guard for the canonical publisher's transport constructor wiring.

``week9_live_transport`` exposes ``from_env`` and ``from_env_read_only`` as
**module-level** factories. ``Week9LiveCanvas`` has no such classmethods, so
calling ``live.Week9LiveCanvas.from_env_read_only()`` raised ``AttributeError``
and broke ``--preflight``/``--publish`` at argument-routing time.

These tests fail fast if that wiring regresses.
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.newsletter_studio.publishing import week9_live_transport as live  # noqa: E402
from scripts.newsletter_studio.publishing import weekly_runner  # noqa: E402

FAILURES: list[str] = []
RUNNER_PATH = Path(weekly_runner.__file__)


def ok(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def test_transport_exposes_module_level_factories() -> None:
    for name in ("from_env", "from_env_read_only"):
        factory = getattr(live, name, None)
        ok(callable(factory), f"week9_live_transport.{name} must be a module-level callable")
        ok(inspect.isfunction(factory), f"week9_live_transport.{name} must be a function")


def test_transport_class_has_no_env_factories() -> None:
    """The class must not advertise constructors it does not implement."""
    for name in ("from_env", "from_env_read_only"):
        ok(
            not hasattr(live.Week9LiveCanvas, name),
            f"Week9LiveCanvas.{name} unexpectedly exists; update the caller assumptions",
        )


def test_runner_never_calls_env_factory_as_classmethod() -> None:
    source = RUNNER_PATH.read_text(encoding="utf-8")
    offenders = [
        token
        for token in ("Week9LiveCanvas.from_env(", "Week9LiveCanvas.from_env_read_only(")
        if token in source
    ]
    ok(not offenders, f"weekly_runner calls a non-existent classmethod: {offenders}")


def test_runner_uses_module_level_factories() -> None:
    source = RUNNER_PATH.read_text(encoding="utf-8")
    for token in ("live.from_env()", "live.from_env_read_only()"):
        ok(token in source, f"weekly_runner is expected to call {token}")


def main() -> int:
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            import traceback

            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} publisher constructor-wiring tests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
