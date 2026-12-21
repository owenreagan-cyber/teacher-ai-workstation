"""Execute one claimed task through registered handlers.

Invariants this module upholds:

* A result is written only by the worker that still holds the task's live lease (active, unexpired,
  owned, for this attempt) and only while the task is still RUNNING. The check and the write are one
  transaction. Anything else is a *late result*: it is discarded, the task keeps its state (so a
  CANCELLED task stays CANCELLED), and a ``late_result_discarded`` task event records it.
* While a handler runs, the lease is renewed from a short-lived heartbeat thread that is stopped
  when the handler ends.
* A handler that overruns its timeout is abandoned, not waited for. Whatever it returns later is
  never read, and it is told (via ``cancel_check``) to stop. It runs on a daemon thread, so a handler
  that never returns cannot keep the interpreter from exiting.
* Losing the lease never leaves the task RUNNING: the attempt is ended through recovery.
* Audit is best effort, after commit. It cannot change a result or raise.
"""
from __future__ import annotations

import inspect
import logging
import sqlite3
import threading
import time
from concurrent.futures import TimeoutError as FuturesTimeout
from types import SimpleNamespace
from typing import Any

from cos.config import load_config
from cos.policy import KillSwitch

from cosd.tasks import MAX_JSON_BYTES, TaskRegistry, TaskState, _json_dumps, _utc_now, guard_transition

from .checkpoints import latest_checkpoint_db, write_checkpoint
from .dispatcher import ExecutionDenied, HandlerRegistry
from .leases import heartbeat_interval_s, release_if_live, renew_lease
from .recovery import Recovery
from .retry import next_retry_at

LOG = logging.getLogger("cosd")

# A write that hit a transient sqlite error (busy, locked) is retried a bounded number of times:
# one try plus one retry per entry, sleeping that many seconds before it. Patchable in tests.
STORAGE_RETRY_SLEEPS_S = (0.05, 0.15)

# Policy for failures that happen before (or without) a registered handler spec.
_NO_RETRY_SPEC = SimpleNamespace(retryable=False, max_attempts=1)


def _retry_storage(fn):
    """Run fn, retrying sqlite3 errors a bounded number of times. fn must be safe to repeat (its
    transaction rolls back on error). The last error is re-raised."""
    sleeps = tuple(STORAGE_RETRY_SLEEPS_S)
    for attempt in range(len(sleeps) + 1):
        try:
            return fn()
        except sqlite3.Error as exc:
            if attempt == len(sleeps):
                raise
            LOG.warning("storage error, retrying: %s", type(exc).__name__)
            time.sleep(sleeps[attempt])


class _TaskNotRunning(Exception):
    """The task row is no longer RUNNING (for example it was cancelled)."""


class _Execution:
    """Cooperative-stop state shared with one handler run and its heartbeat."""

    def __init__(self, registry: TaskRegistry, task_id: str):
        self._registry = registry
        self._task_id = task_id
        self.abandoned = threading.Event()  # the worker stopped waiting (timeout)
        self.lease_lost = threading.Event()  # the heartbeat could not renew the lease

    def cancel_check(self) -> bool:
        """True once the handler should stop: task cancelled, lease lost, or handler abandoned."""
        if self.abandoned.is_set() or self.lease_lost.is_set():
            return True
        try:
            return self._registry.is_cancelled(self._task_id)  # read-only
        except Exception:  # noqa: BLE001 - a failed read is "no signal", never an error in the handler
            return False


_FALLBACK_KIND = "BaseException"


def _kind_of(exc: BaseException) -> str:
    """The exception's type name, or a literal when it cannot be read.

    Reading a name from a handler's exception runs handler-controlled code (a metaclass can make
    `__name__` raise anything), so it gets its own catch-all and a fallback. It can never raise.
    """
    try:
        name = type(exc).__name__
        return name if type(name) is str else _FALLBACK_KIND
    except BaseException:  # noqa: BLE001 - hostile metaclass
        return _FALLBACK_KIND


class _HandlerAborted(Exception):
    """A handler raised a BaseException that is not an Exception (SystemExit, KeyboardInterrupt, ...).

    Carries only the original type name, which becomes the error name in the failure record.
    """

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class _HandlerRun:
    """One handler call on a daemon thread.

    Not a ThreadPoolExecutor: its worker threads are joined at interpreter exit, so a handler that
    never returns would hold the whole process open. A daemon thread is simply abandoned.
    result() behaves like Future.result(timeout): it returns the value, re-raises what the handler
    raised, or raises TimeoutError. A result that arrives after a timeout is kept here and never read.
    """

    def __init__(self, call):
        self._call = call
        self._done = threading.Event()
        self._completed = False  # set only when the handler returned normally
        self._value: Any = None
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._target, name="cosd-handler", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _target(self) -> None:
        try:
            value = self._call()
            self._value = value  # recorded only on normal return
            self._completed = True
        except Exception as exc:  # noqa: BLE001 - handed to the caller of result(), like a Future
            self._error = exc
        except BaseException as exc:  # noqa: BLE001 - SystemExit, KeyboardInterrupt, GeneratorExit
            # A handler's BaseException must not escape into the worker, where `except Exception`
            # would miss it and strand the task RUNNING. It becomes an ordinary handler error.
            self._error = _HandlerAborted(_kind_of(exc))
        finally:
            self._done.set()

    def result(self, timeout: float | None) -> Any:
        if not self._done.wait(timeout):
            raise FuturesTimeout()
        if self._error is not None:
            raise self._error
        if not self._completed:
            # Done, but neither a normal return nor a recorded error: the handler was aborted and the
            # conversion itself failed. Never report that as a success.
            raise _HandlerAborted(_FALLBACK_KIND)
        return self._value


class _LeaseHeartbeat:
    """Renews the lease while a handler runs. Stops when the handler ends or the lease is lost."""

    def __init__(self, db, *, lease_id: str, worker_id: str, attempt_id: int, execution: _Execution):
        self._db = db
        self._lease_id = lease_id
        self._worker_id = worker_id
        self._attempt_id = attempt_id
        self._execution = execution
        self._stop = threading.Event()
        self._started = False
        self._thread = threading.Thread(target=self._loop, name="cosd-lease-heartbeat", daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._started = True

    def stop(self) -> None:
        self._stop.set()
        if self._started:
            self._thread.join(timeout=2.0)  # bounded: a renewal in flight finishes, a later one cannot revive anything

    def _loop(self) -> None:
        while not self._stop.wait(heartbeat_interval_s()):
            try:
                with self._db.transaction() as conn:
                    renew_lease(conn, lease_id=self._lease_id, worker_id=self._worker_id)
                    conn.execute(
                        "UPDATE execution_attempts SET heartbeat_at = ? WHERE id = ? AND finished_at IS NULL",
                        (_utc_now(), self._attempt_id),
                    )
            except RuntimeError:  # lease lost: do not keep trying, tell the handler to stop
                self._execution.lease_lost.set()
                return
            except Exception as exc:  # noqa: BLE001 - transient (e.g. database busy); the TTL bounds this
                LOG.warning("lease heartbeat failed: %s", type(exc).__name__)


class WorkerRunner:
    def __init__(self, registry: TaskRegistry, handlers: HandlerRegistry):
        self.registry = registry
        self.handlers = handlers
        self._recovery = Recovery(registry, handlers)

    def _audit(self, kind: str, **fields) -> None:
        self.registry.audit.record(kind, **fields)  # best effort, after commit; never raises

    def _reconcile_lazily(self) -> None:
        try:
            self._recovery.run()
        except Exception as exc:  # noqa: BLE001 - executing a task must not fail because tidying failed
            LOG.warning("lazy reconciliation failed: %s", type(exc).__name__)

    def kill_switch_active(self) -> bool:
        return KillSwitch(load_config().state_dir).is_set()

    def _governance(self) -> None:
        if self.kill_switch_active():
            raise ExecutionDenied("kill switch active", permanent=False)

    @staticmethod
    def _bind(spec, payload, checkpoint, execution: _Execution):
        """Call the handler as its signature allows: cancel_check only if it declares it."""
        try:
            declares = "cancel_check" in inspect.signature(spec.execute).parameters
        except (TypeError, ValueError):
            declares = False
        if declares:
            return lambda: spec.execute(payload, checkpoint, cancel_check=execution.cancel_check)
        return lambda: spec.execute(payload, checkpoint)

    def _storage_unavailable(self, stage: str) -> dict[str, Any]:
        """Non-success status for a storage error that outlived the bounded retries.

        Nothing further is written. The lease and the attempt are left as they are: the heartbeat is
        stopped, so the lease expires, and lazy reconciliation then repairs the task.
        """
        return {
            "ok": False,
            "status": "storage_unavailable",
            "reason": "storage_error",
            "stage": stage,
            "result_saved": False,
            "error": {"error": "task storage unavailable", "retriable": True},
        }

    def execute_claimed(
        self,
        *,
        task_id: str,
        attempt_id: int,
        worker_id: str,
        lease_id: str,
    ) -> dict[str, Any]:
        try:
            return self._execute_claimed(
                task_id=task_id, attempt_id=attempt_id, worker_id=worker_id, lease_id=lease_id
            )
        except sqlite3.OperationalError as exc:  # transient (busy, locked, I/O): worth retrying later
            LOG.warning("task storage error during execution: %s", type(exc).__name__)
            return self._storage_unavailable("execute")
        except sqlite3.Error as exc:
            # ProgrammingError, IntegrityError and the rest are code or schema problems that a retry
            # cannot fix: report a non-retriable failure, in the shape of any other failed result.
            # Nothing is written; the lease and attempt are left for lazy reconciliation.
            kind = _kind_of(exc)
            LOG.warning("permanent task storage error during execution: %s", kind)
            return {
                "ok": False,
                "status": "failed",
                "error": {"error": kind, "retriable": False},
                "retry_after_at": None,
            }

    def _execute_claimed(
        self,
        *,
        task_id: str,
        attempt_id: int,
        worker_id: str,
        lease_id: str,
    ) -> dict[str, Any]:
        task = self.registry.get_task(task_id)
        try:
            spec = self.handlers.get(task["kind"])
        except ExecutionDenied as exc:
            return self._fail(
                task_id, attempt_id, worker_id, lease_id, _NO_RETRY_SPEC,
                error={"error": str(exc), "retriable": False},
                permanent=True,
            )
        try:
            self._governance()
        except ExecutionDenied as exc:
            # Raced with the kill switch after the claim. Fail with the handler's REAL retry policy
            # so a non-retryable handler is never retried and max_attempts is honoured. The reported
            # flag must match the decision _fail will make, or the error record lies about it.
            return self._fail(
                task_id, attempt_id, worker_id, lease_id, spec,
                error={"error": str(exc), "retriable": spec.retryable},
                permanent=False,
            )
        attempt = self.registry.db.query_one(
            "SELECT * FROM execution_attempts WHERE id = ?", (attempt_id,)
        )
        if not attempt or attempt["worker_id"] != worker_id:
            raise RuntimeError("attempt ownership mismatch")
        def start() -> None:
            with self.registry.db.transaction() as conn:
                started = conn.execute(
                    """UPDATE execution_attempts SET state = 'RUNNING', heartbeat_at = ?
                       WHERE id = ? AND finished_at IS NULL""",
                    (_utc_now(), attempt_id),
                )
                renew_lease(conn, lease_id=lease_id, worker_id=worker_id)
                if started.rowcount != 1:
                    raise RuntimeError("attempt already finished")

        try:
            _retry_storage(start)
        except RuntimeError:
            return self._lease_lost(task_id, attempt_id, worker_id, lease_id, outcome="start")
        except sqlite3.Error as exc:
            LOG.warning("could not start attempt: %s", type(exc).__name__)
            return self._storage_unavailable("start")
        if self.registry.is_cancelled(task_id):
            # Cancelled between the claim and now: never start the handler. The fenced settle below
            # finishes the attempt, releases the lease and records the discard.
            return self._fail(
                task_id, attempt_id, worker_id, lease_id, _NO_RETRY_SPEC,
                error={"error": "task cancelled before start", "retriable": False},
                permanent=True,
            )
        self._reconcile_lazily()
        checkpoint = latest_checkpoint_db(
            self.registry.db, attempt_id=attempt_id, checkpoint_key="progress"
        )

        execution = _Execution(self.registry, task_id)
        call = self._bind(spec, task["payload"], checkpoint, execution)
        heartbeat = _LeaseHeartbeat(
            self.registry.db, lease_id=lease_id, worker_id=worker_id, attempt_id=attempt_id, execution=execution
        )
        # Never waited for past its timeout: a hung handler must not hold the worker (and its task
        # RUNNING), nor the process at exit.
        run = _HandlerRun(call)
        failure: tuple[dict, bool] | None = None
        out: Any = None
        try:
            heartbeat.start()
            run.start()
            out = run.result(spec.timeout_s)
        except FuturesTimeout:
            execution.abandoned.set()  # the abandoned thread's later result is never read
            failure = ({"error": "timeout", "retriable": spec.retryable}, False)
        except ExecutionDenied as exc:
            failure = ({"error": str(exc), "retriable": not exc.permanent}, exc.permanent)
        except Exception as exc:  # noqa: BLE001
            name = exc.kind if isinstance(exc, _HandlerAborted) else type(exc).__name__
            failure = ({"error": name, "retriable": spec.retryable}, False)
        finally:
            heartbeat.stop()
        if failure is not None:
            return self._fail(
                task_id, attempt_id, worker_id, lease_id, spec, error=failure[0], permanent=failure[1]
            )

        if isinstance(out, dict) and "_checkpoint" in out:
            cp = out.pop("_checkpoint")
            return self._checkpoint(task_id, attempt_id, worker_id, lease_id, cp, partial=out)

        return self._complete(task_id, attempt_id, worker_id, lease_id, result=out)

    # -- checkpoint -----------------------------------------------------------------------
    def _checkpoint(
        self, task_id: str, attempt_id: int, worker_id: str, lease_id: str, cp: dict, *, partial: Any
    ) -> dict[str, Any]:
        def save() -> None:
            with self.registry.db.transaction() as conn:
                # First write of the transaction, so it is also the lease fence.
                renew_lease(conn, lease_id=lease_id, worker_id=worker_id)
                row = conn.execute("SELECT state FROM tasks WHERE id = ?", (task_id,)).fetchone()
                if not row or row["state"] != TaskState.RUNNING.value:
                    raise _TaskNotRunning()
                write_checkpoint(
                    conn,
                    task_id=task_id,
                    attempt_id=attempt_id,
                    checkpoint_key=cp["checkpoint_key"],
                    data=cp["data"],
                )
                marked = conn.execute(
                    """UPDATE execution_attempts SET state = 'CHECKPOINTED', heartbeat_at = ?
                       WHERE id = ? AND worker_id = ? AND finished_at IS NULL""",
                    (_utc_now(), attempt_id, worker_id),
                )
                if marked.rowcount != 1:
                    raise RuntimeError("attempt already finished")

        try:
            _retry_storage(save)
        except _TaskNotRunning:
            return self._fail(
                task_id, attempt_id, worker_id, lease_id, _NO_RETRY_SPEC,
                error={"error": "task is no longer running", "retriable": False},
                permanent=True,
            )
        except RuntimeError:  # lease lost: nothing was written
            return self._lease_lost(task_id, attempt_id, worker_id, lease_id, outcome="checkpointed")
        except (KeyError, TypeError, ValueError):  # bad or oversized checkpoint: never strand the task RUNNING
            return self._fail(
                task_id, attempt_id, worker_id, lease_id, _NO_RETRY_SPEC,
                error={"error": "checkpoint could not be saved", "retriable": False},
                permanent=True,
            )
        except sqlite3.Error as exc:  # nothing was written; lazy reconciliation repairs it after the TTL
            LOG.warning("could not save checkpoint: %s", type(exc).__name__)
            return self._storage_unavailable("checkpoint")
        return {"ok": True, "status": "checkpointed", "partial": partial}

    # -- settle ---------------------------------------------------------------------------
    def _discard_event(self, conn, task_id: str, attempt_id: int, reason: str, outcome: str, now: str) -> str | None:
        """Record a late result that changed nothing. Returns the task's (unchanged) state."""
        row = conn.execute("SELECT state FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            return None
        conn.execute(
            """INSERT INTO task_events(task_id, event_type, previous_state, new_state, details_json, created_at)
               VALUES (?, 'late_result_discarded', ?, NULL, ?, ?)""",
            (task_id, row["state"], _json_dumps({"attempt_id": attempt_id, "reason": reason, "outcome": outcome}), now),
        )
        return row["state"]

    def _discarded(self, task_id: str, reason: str) -> dict[str, Any]:
        try:
            row = _retry_storage(
                lambda: self.registry.db.query_one("SELECT state FROM tasks WHERE id = ?", (task_id,))
            )
        except sqlite3.Error:
            row = None  # the discard still has to be reported; the state is simply unknown
        return {
            "ok": False,
            "status": "discarded",
            "reason": reason,
            "task_state": row["state"] if row else None,
            # same shape as a failed result's error, so existing clients show a clear message
            "error": {"error": f"result discarded: {reason}", "retriable": False},
        }

    def _lease_lost(
        self, task_id: str, attempt_id: int, worker_id: str, lease_id: str, *, outcome: str
    ) -> dict[str, Any]:
        """The worker can no longer hold its lease, so nothing is written for it. Record that, give up
        its own lease row, and reconcile so the task is never left RUNNING with an unfinished attempt."""
        def record() -> None:
            with self.registry.db.transaction() as conn:
                self._discard_event(conn, task_id, attempt_id, "lease_lost", outcome, _utc_now())

        try:
            _retry_storage(record)
        except sqlite3.Error as exc:  # the event is a record only; reconciling matters more
            LOG.warning("could not record lease loss: %s", type(exc).__name__)
        self._relinquish_and_reconcile(task_id, worker_id, lease_id)
        return self._discarded(task_id, "lease_lost")

    def _relinquish_and_reconcile(self, task_id: str, worker_id: str, lease_id: str) -> None:
        try:
            with self.registry.db.transaction() as conn:
                # Only this worker's own lease row: a lease that was taken over is not ours to touch.
                conn.execute(
                    """UPDATE worker_leases SET state = 'expired'
                       WHERE lease_id = ? AND worker_id = ? AND task_id = ? AND state = 'active'""",
                    (lease_id, worker_id, task_id),
                )
            self._recovery.reconcile_task(task_id)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("reconciliation after lease loss failed: %s", type(exc).__name__)

    def _settle(
        self,
        *,
        task_id: str,
        attempt_id: int,
        worker_id: str,
        lease_id: str,
        outcome: str,
        attempt_state: str,
        attempt_result_json: str | None,
        attempt_error_json: str | None,
        task_sql: str,
        task_params: tuple,
        new_task_state: str,
        event_type: str,
        event_details: dict,
        now: str,
    ) -> dict[str, Any] | None:
        """Fence and write a result in ONE transaction. None means it was written.

        Otherwise the result is discarded and the discard dict is returned.
        """
        guard_transition(TaskState.RUNNING.value, new_task_state)

        def write() -> str | None:
            reason: str | None = None
            with self.registry.db.transaction() as conn:
                # The fence is the first statement: one UPDATE that releases the lease only if it is
                # active, unexpired and ours for this attempt. It also takes the write lock.
                if not release_if_live(
                    conn, lease_id=lease_id, task_id=task_id, worker_id=worker_id, attempt_id=attempt_id
                ):
                    reason = "lease_lost"
                else:
                    ended = conn.execute(
                        """UPDATE execution_attempts SET state = ?, finished_at = ?, heartbeat_at = ?,
                           result_json = ?, error_json = ? WHERE id = ? AND worker_id = ? AND finished_at IS NULL""",
                        (attempt_state, now, now, attempt_result_json, attempt_error_json, attempt_id, worker_id),
                    )
                    if ended.rowcount != 1:
                        reason = "attempt_finished"
                    else:
                        # Only a RUNNING task can take a result; CANCELLED (or anything else) is left as is.
                        moved = conn.execute(task_sql + " AND state = 'RUNNING'", task_params)
                        if moved.rowcount == 1:
                            conn.execute(
                                """INSERT INTO task_events(task_id, event_type, previous_state, new_state, details_json, created_at)
                                   VALUES (?, ?, ?, ?, ?, ?)""",
                                (task_id, event_type, TaskState.RUNNING.value, new_task_state, _json_dumps(event_details), now),
                            )
                        else:
                            reason = "task_not_running"
                            conn.execute(
                                """UPDATE execution_attempts SET state = 'FAILED', result_json = NULL, error_json = ?
                                   WHERE id = ?""",
                                (_json_dumps({"discarded": True, "reason": reason, "outcome": outcome}), attempt_id),
                            )
                if reason is not None:
                    self._discard_event(conn, task_id, attempt_id, reason, outcome, now)
            return reason

        try:
            reason = _retry_storage(write)
        except sqlite3.Error as exc:  # rolled back as a whole: nothing was written
            LOG.warning("could not settle result: %s", type(exc).__name__)
            return self._storage_unavailable("settle")
        if reason is None:
            return None
        if reason == "lease_lost":  # this worker's attempt may still be unfinished: end it through recovery
            self._relinquish_and_reconcile(task_id, worker_id, lease_id)
        return self._discarded(task_id, reason)

    def _complete(
        self,
        task_id: str,
        attempt_id: int,
        worker_id: str,
        lease_id: str,
        *,
        result: dict,
    ) -> dict[str, Any]:
        now = _utc_now()
        try:
            result_json = _json_dumps(result)
        except (TypeError, ValueError):
            # A result json cannot encode must fail the attempt now, not strand the task RUNNING.
            return self._fail(
                task_id, attempt_id, worker_id, lease_id, _NO_RETRY_SPEC,
                error={"error": "result is not JSON-serialisable", "retriable": False},
                permanent=True,
            )
        if len(result_json.encode("utf-8")) > MAX_JSON_BYTES:
            # Never persist (or report as complete) a result that exceeds the task-result limit.
            return self._fail(
                task_id, attempt_id, worker_id, lease_id, _NO_RETRY_SPEC,
                error={"error": "result exceeds task-result size limit", "retriable": False},
                permanent=True,
            )
        discarded = self._settle(
            task_id=task_id,
            attempt_id=attempt_id,
            worker_id=worker_id,
            lease_id=lease_id,
            outcome="completed",
            attempt_state="COMPLETED",
            attempt_result_json=result_json,
            attempt_error_json=None,
            task_sql="""UPDATE tasks SET state = ?, updated_at = ?, completed_at = ?, result_json = ?,
                        retry_after_at = NULL WHERE id = ?""",
            task_params=(TaskState.COMPLETED.value, now, now, result_json, task_id),
            new_task_state=TaskState.COMPLETED.value,
            event_type="completed",
            event_details={"attempt_id": attempt_id},
            now=now,
        )
        if discarded is not None:
            if discarded.get("status") == "storage_unavailable":
                discarded["result"] = result  # never lose a result silently: hand it back, unsaved
            return discarded
        self._audit("cosd_task_completed", task_id=task_id, attempt_id=attempt_id)
        return {"ok": True, "status": "completed", "result": result}

    def _fail(
        self,
        task_id: str,
        attempt_id: int,
        worker_id: str,
        lease_id: str,
        spec,
        *,
        error: dict,
        permanent: bool,
    ) -> dict[str, Any]:
        now = _utc_now()
        err_json = _json_dumps(error)
        try:
            row = _retry_storage(
                lambda: self.registry.db.query_one(
                    "SELECT attempt_number FROM execution_attempts WHERE id = ?", (attempt_id,)
                )
            )
        except sqlite3.Error as exc:
            LOG.warning("could not read attempt number: %s", type(exc).__name__)
            return self._storage_unavailable("settle")
        attempt_number = row["attempt_number"] if row else 1
        retry_at = None
        if not permanent and error.get("retriable") and spec.retryable:
            retry_at = next_retry_at(attempt_number, max_attempts=spec.max_attempts)
            if not retry_at:
                permanent = True
        discarded = self._settle(
            task_id=task_id,
            attempt_id=attempt_id,
            worker_id=worker_id,
            lease_id=lease_id,
            outcome="failed",
            attempt_state="FAILED" if permanent or not retry_at else "RETRY_WAIT",
            attempt_result_json=None,
            attempt_error_json=err_json,
            task_sql="UPDATE tasks SET state = ?, updated_at = ?, error_json = ?, retry_after_at = ? WHERE id = ?",
            task_params=(TaskState.FAILED.value, now, err_json, retry_at, task_id),
            new_task_state=TaskState.FAILED.value,
            event_type="failed",
            event_details={"error": error, "retry_after_at": retry_at},
            now=now,
        )
        if discarded is not None:
            return discarded
        self._audit("cosd_task_failed", task_id=task_id, attempt_id=attempt_id)
        return {"ok": False, "status": "failed", "error": error, "retry_after_at": retry_at}
