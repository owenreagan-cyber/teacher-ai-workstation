"""Runtime monitoring snapshot for cosd (no secrets)."""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import Any

from cos.config import state_dir
from cos.service import run_status

from . import __version__
from .execution.engine import ExecutionEngine
from .storage import DB_FILENAME
from .tasks import TaskRegistry

LOG = logging.getLogger("cosd")


def _db_sizes(base: Path) -> dict[str, int | None]:
    db = base / "cosd" / DB_FILENAME
    wal = db.with_name(db.name + "-wal")
    out: dict[str, int | None] = {"tasks_db_bytes": None, "wal_bytes": None}
    try:
        if db.is_file():
            out["tasks_db_bytes"] = db.stat().st_size
        if wal.is_file():
            out["wal_bytes"] = wal.stat().st_size
    except OSError:
        pass
    return out


def _model_status(cfg) -> dict[str, Any]:
    """cos status, which also verifies the audit log. An unreadable audit log must not make the
    runtime snapshot unreadable: that is exactly when it needs to report audit_degraded."""
    try:
        return run_status(cfg)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("model status unavailable: %s", type(exc).__name__)
        return {"ok": False, "error": "status unavailable"}


def runtime_snapshot(
    *,
    registry: TaskRegistry,
    engine: ExecutionEngine,
    cfg,
    state_base: Path | None = None,
    started_monotonic: float | None = None,
    provenance: dict[str, Any] | None = None,
    drift: dict[str, Any] | None = None,
    health: dict[str, Any] | None = None,
    recovery: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from .lifecycle import fetch_health, process_alive, read_pid

    base = state_base or state_dir()
    pid_rec = read_pid(base)
    health: dict[str, Any] | None = None
    if pid_rec and process_alive(pid_rec.pid):
        health = fetch_health(pid_rec.host, pid_rec.port)
    try:  # lazy reconciliation: reading status repairs interrupted work first; it can never fail the read
        engine.recovery.run()
    except Exception as exc:  # noqa: BLE001
        LOG.warning("lazy reconciliation failed: %s", type(exc).__name__)
    counts = registry.get_task_counts()
    paused = engine.queue.is_paused()
    leases = engine.list_workers()
    uptime_s = None
    if started_monotonic is not None:
        uptime_s = max(0, int(time.monotonic() - started_monotonic))
    disk = shutil.disk_usage(base)
    return {
        "ok": True,
        "cosd_version": __version__,
        "api_version": "v1",
        "pid": pid_rec.pid if pid_rec else None,
        "health": health,
        "state": (health or {}).get("state") if health else None,
        "state_reasons": (health or {}).get("reasons", []) if health else [],
        "provenance": provenance or {},
        "checkout": drift or {},
        "recovery": recovery or {},
        "uptime_s": uptime_s,
        "task_counts": counts,
        "queue_paused": paused,
        "audit_degraded": bool(registry.audit.degraded),
        "active_leases": len(leases.get("workers", [])) if isinstance(leases, dict) else 0,
        "workers": leases,
        "storage": {
            **_db_sizes(base),
            "disk_free_bytes": disk.free,
            "disk_total_bytes": disk.total,
        },
        "model": _model_status(cfg),
    }
