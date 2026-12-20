"""One configured state root for Canvas Planner runtime state.

Production defaults to the installed Teacher AI Workstation checkout's
``.local`` directory. Tests must set ``TAW_STATE_ROOT`` to a fixture or pass a
fixture root explicitly to higher-level services.

Explicit override contract (D-027, shared with ``scripts/state-root.sh``):
  - Values must be literal absolute paths. Tilde (``~``) is not expanded.
  - Paths are canonicalized (``..``/``.`` and symlinks resolved) before the
    filesystem-root check, so ``/``, ``/tmp/..`` and symlinks resolving to
    ``/`` are rejected.
  - Invalid configurations fail clearly instead of silently falling back to
    another persistent state directory.
  - Both this module and ``scripts/state-root.sh`` return the same canonical
    absolute path for the same valid input.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

STATE_ROOT_ENV = "TAW_STATE_ROOT"
DEFAULT_STATE_ROOT = Path("/Users/owen/Projects/teacher-ai-workstation/.local")


class StateRootError(ValueError):
    """Raised when an explicit state-root override is invalid."""


def _probe_writable(directory: Path) -> None:
    """Create and remove a unique temporary probe file inside *directory*."""
    try:
        fd, probe_name = tempfile.mkstemp(prefix=".state-root-write-check.", dir=str(directory))
    except OSError as exc:
        raise OSError(f"cannot create write probe: {exc}") from exc
    try:
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("ok")
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
    finally:
        try:
            os.unlink(probe_name)
        except FileNotFoundError:
            pass


def validate_explicit_state_root(value: str, env_name: str) -> Path:
    """Validate an explicitly configured state-root override.

    Invalid configurations fail clearly instead of silently falling back to
    another persistent state directory. Missing variables are the caller's
    responsibility (each caller keeps its own backward-compatible default).
    Returns the canonical resolved absolute path.
    """
    if value is None or value == "":
        raise StateRootError(
            f"{env_name} is set but empty; refusing to fall back to another persistent directory"
        )
    raw = Path(value)
    if not raw.is_absolute():
        raise StateRootError(f"{env_name} must be an absolute path: {value!r}")
    lexical = Path(os.path.normpath(value))
    if lexical == Path("/"):
        raise StateRootError(f"{env_name} must not be the filesystem root")
    if raw.exists() and not raw.is_dir():
        raise StateRootError(f"{env_name} exists and is not a directory: {raw}")
    try:
        path = raw.resolve(strict=False)
    except OSError as exc:
        raise StateRootError(f"{env_name} cannot be resolved: {value!r}: {exc}") from exc
    if path == Path("/"):
        raise StateRootError(f"{env_name} must not be the filesystem root")
    if path.exists() and not path.is_dir():
        raise StateRootError(f"{env_name} exists and is not a directory: {path}")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StateRootError(f"{env_name} cannot be created: {path}: {exc}") from exc
    try:
        path = path.resolve(strict=True)
    except OSError as exc:
        raise StateRootError(f"{env_name} cannot be resolved: {path}: {exc}") from exc
    if path == Path("/"):
        raise StateRootError(f"{env_name} must not be the filesystem root")
    if not path.is_dir():
        raise StateRootError(f"{env_name} exists and is not a directory: {path}")
    if not os.access(path, os.W_OK | os.X_OK):
        raise StateRootError(f"{env_name} is not writable: {path}")
    try:
        _probe_writable(path)
    except OSError as exc:
        raise StateRootError(f"{env_name} is not writable: {path}: {exc}") from exc
    return path


def state_root() -> Path:
    """Return the single configured local-state root.

    An explicitly set TAW_STATE_ROOT is validated; invalid values fail clearly.
    When unset, production keeps the installed-checkout default unchanged.
    """
    if STATE_ROOT_ENV in os.environ:
        return validate_explicit_state_root(os.environ[STATE_ROOT_ENV], STATE_ROOT_ENV)
    return DEFAULT_STATE_ROOT


def intake_root() -> Path:
    return state_root() / "canvas-llm" / "intake"


def deployment_root() -> Path:
    return state_root() / "canvas-llm" / "deployments"


def planner_root() -> Path:
    return state_root() / "canvas-planner"
