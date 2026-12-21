"""Subprocess fixture for test_lease_and_timeout.InterpreterExitTests (not a test module).

Registers a handler that blocks forever, runs one task to its timeout, prints the resulting status,
then simply returns from the script. The interpreter must then exit promptly: a hung handler thread
must not hold it open.

usage: hung_handler_script.py <repo_root> <state_dir>
Run with COS_STATE_DIR / COS_FIXTURE_DIR / COSD_CREDENTIAL_PROVIDER set by the caller.
"""
import sys
import threading
from pathlib import Path

repo_root, state_dir = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo_root)

from cosd.execution.dispatcher import HandlerSpec  # noqa: E402
from cosd.execution.engine import ExecutionEngine  # noqa: E402

engine = ExecutionEngine.open(Path(state_dir))
forever = threading.Event()  # never set: the handler blocks for the life of the process
engine.handlers._handlers["hang"] = HandlerSpec(
    "hang", 0.3, 1, "safe_replay", False, {}, lambda payload, checkpoint: forever.wait()
)
task_id = engine.registry.create_task(kind="hang", title="hang")[0]["id"]
out = engine.execute_task(task_id)
print(out["status"], flush=True)
