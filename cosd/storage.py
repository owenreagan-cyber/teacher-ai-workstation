"""SQLite persistence for cosd tasks (WAL, private state dir)."""
from __future__ import annotations

import logging
import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cos.config import FILE_MODE, ensure_private_dir, state_dir

from .migrate_v3 import apply_v3

LOG = logging.getLogger("cosd")

SCHEMA_VERSION = 3
DB_FILENAME = "tasks.sqlite3"
BUSY_TIMEOUT_MS = 5000
BACKUP_NAME_TRIES = 5

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    cancelled_at TEXT,
    requested_by TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'api',
    schema_version INTEGER NOT NULL,
    content_fingerprint TEXT NOT NULL,
    data_class TEXT NOT NULL DEFAULT 'internal'
);

CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    previous_state TEXT,
    new_state TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_metadata (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state);
CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_updated_at ON tasks(updated_at);
CREATE INDEX IF NOT EXISTS idx_tasks_kind ON tasks(kind);
CREATE INDEX IF NOT EXISTS idx_task_events_task_id ON task_events(task_id);
CREATE INDEX IF NOT EXISTS idx_task_events_created_at ON task_events(created_at);
"""

_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS execution_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL,
    worker_id TEXT NOT NULL,
    state TEXT NOT NULL,
    started_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    finished_at TEXT,
    error_json TEXT,
    result_json TEXT,
    UNIQUE(task_id, attempt_number)
);

CREATE TABLE IF NOT EXISTS worker_leases (
    lease_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE,
    worker_id TEXT NOT NULL,
    attempt_id INTEGER NOT NULL REFERENCES execution_attempts(id) ON DELETE CASCADE,
    acquired_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS execution_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    attempt_id INTEGER NOT NULL REFERENCES execution_attempts(id) ON DELETE CASCADE,
    checkpoint_key TEXT NOT NULL,
    checkpoint_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(attempt_id, checkpoint_key)
);

CREATE INDEX IF NOT EXISTS idx_attempts_task_id ON execution_attempts(task_id);
CREATE INDEX IF NOT EXISTS idx_attempts_state ON execution_attempts(state);
CREATE INDEX IF NOT EXISTS idx_leases_expires ON worker_leases(expires_at);
CREATE INDEX IF NOT EXISTS idx_checkpoints_task ON execution_checkpoints(task_id);
"""


def database_path(base: Path | None = None) -> Path:
    root = base or state_dir()
    return root / "cosd" / DB_FILENAME


def _ensure_private_dir(path: Path) -> None:
    ensure_private_dir(path.parent)


def _chmod_db(path: Path) -> None:
    if path.exists():
        os.chmod(path, FILE_MODE)


def _backup_stamp() -> str:
    """A collision-free backup suffix: UTC time with microseconds, pid and 4 random hex characters."""
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{now}.{os.getpid()}.{secrets.token_hex(2)}"


def _backup_version(path: Path) -> int:
    """The schema version stored in a backup copy."""
    conn = sqlite3.connect(str(path))
    try:
        try:
            row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            return 0  # a file that never had a schema_meta table has no stored version
    finally:
        conn.close()
    return int(row[0]) if row else 0


def _write_backup(src: sqlite3.Connection, dest: Path) -> None:
    """Copy the whole database to ``dest`` with SQLite's online backup (a consistent snapshot).

    ``dest`` must not exist: an existing backup is never overwritten. A partial copy is removed.
    """
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
    os.close(fd)
    try:
        os.chmod(dest, FILE_MODE)
        target = sqlite3.connect(str(dest))
        try:
            src.backup(target)
            target.execute("PRAGMA journal_mode = DELETE")  # one self-contained file, no -wal beside it
        finally:
            target.close()
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


class TaskDatabase:
    """Thread-safe SQLite access with explicit transactions."""

    def __init__(self, base: Path | None = None, *, path: Path | None = None):
        self._path = path or database_path(base)
        self._lock = threading.RLock()
        _ensure_private_dir(self._path)
        self._preexisting = self._path.exists() and self._path.stat().st_size > 0
        self._conn = self._connect()
        try:
            self._migrate()
        except BaseException:
            self._conn.close()
            raise

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self._path),
            timeout=BUSY_TIMEOUT_MS / 1000.0,
            isolation_level="IMMEDIATE",
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        _chmod_db(self._path)
        return conn

    @property
    def path(self) -> Path:
        return self._path

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _apply_v2(self) -> None:
        self._conn.executescript(_SCHEMA_V2)
        cols = [r[1] for r in self._conn.execute("PRAGMA table_info(tasks)").fetchall()]
        if "retry_after_at" not in cols:
            self._conn.execute("ALTER TABLE tasks ADD COLUMN retry_after_at TEXT")

    def _apply_v3(self) -> None:
        """One BEGIN IMMEDIATE transaction; the version bump is its last statement (see migrate_v3)."""
        apply_v3(self._conn)

    def _stored_version(self) -> int | None:
        try:
            row = self._conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            return None  # a file with no schema_meta yet
        return int(row["value"]) if row else None

    def _backup_before_v3(self) -> None:
        """Write <db>.pre-v3.<unique suffix> before an existing database is first migrated to v3.

        An existing file is never overwritten; a name collision gets a new name. If the backup cannot
        be written the migration does not run. A copy taken after another process had already migrated
        is not a pre-v3 backup, so it is removed (that process made its own before it migrated).
        """
        try:
            for attempt in range(1, BACKUP_NAME_TRIES + 1):
                dest = self._path.with_name(f"{self._path.name}.pre-v3.{_backup_stamp()}")
                try:
                    _write_backup(self._conn, dest)
                    break
                except FileExistsError:
                    if attempt == BACKUP_NAME_TRIES:
                        raise
            if _backup_version(dest) >= 3:
                dest.unlink()
                return
        except (OSError, sqlite3.Error) as exc:
            raise RuntimeError(
                f"pre-v3 backup failed ({type(exc).__name__}); database was not migrated"
            ) from exc
        LOG.info("wrote pre-v3 database backup %s", dest.name)

    def _set_version(self, version: int, *, insert: bool) -> None:
        if insert:
            self._conn.execute(
                "INSERT INTO schema_meta(key, value) VALUES ('schema_version', ?)", (str(version),)
            )
        else:
            self._conn.execute(
                "UPDATE schema_meta SET value = ? WHERE key = 'schema_version'", (str(version),)
            )
        self._conn.commit()

    def _migrate(self) -> None:
        with self._lock:
            version = self._stored_version()
            if version is not None and version > SCHEMA_VERSION:
                raise RuntimeError(f"database schema {version} newer than cosd {SCHEMA_VERSION}")
            if self._preexisting and SCHEMA_VERSION >= 3 and (version is None or version < 3):
                try:
                    self._backup_before_v3()  # before anything touches an existing file
                except RuntimeError:
                    if (self._stored_version() or 0) >= 3:
                        return  # another process backed up and migrated while this one was trying
                    raise
            self._conn.executescript(_SCHEMA_V1)
            if version is None or version < 2:
                self._apply_v2()
                self._set_version(2, insert=version is None)
            if SCHEMA_VERSION >= 3 and (version is None or version < 3):
                self._apply_v3()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        """Run a statement whose rows will **not** be read (writes, DDL, PRAGMA).

        The lock covers only the ``execute`` call. Reading from the returned
        cursor is unsafe: a concurrent commit on this shared connection resets
        the open statement and the fetch can yield a row whose columns are all
        NULL. Reads must use :meth:`query_one` / :meth:`query_all`.
        """
        with self._lock:
            return self._conn.execute(sql, params)

    def query_one(self, sql: str, params: tuple | list = ()) -> sqlite3.Row | None:
        """Run a read and materialize one row while holding the lock."""
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def query_all(self, sql: str, params: tuple | list = ()) -> list[sqlite3.Row]:
        """Run a read and materialize every row while holding the lock."""
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def executemany(self, sql: str, seq: list[tuple]) -> None:
        with self._lock:
            self._conn.executemany(sql, seq)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._transaction() as conn:
            yield conn

    def integrity_check(self) -> str:
        row = self.query_one("PRAGMA integrity_check")
        return str(row[0]) if row else "unknown"
