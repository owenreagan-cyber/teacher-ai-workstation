"""Mutation proof for P1-S2 (a developer tool, not collected by CI: the name does not match test_*.py).

Removes each v3 trigger and each Python-side guard in memory, runs the v3 suite, and lists which
behavioural tests fail. Nothing on disk is edited. Run from the repo root:

    python3 tests/cosd/storage_v3/mutation_proof.py
"""
import io
import logging
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "cosd"))

from cosd import migrate_v3  # noqa: E402

logging.disable(logging.CRITICAL)

# The inventory test only checks that every named object exists; it fails for any removed object by
# construction, so it is not counted as proof. Behavioural tests are.
INVENTORY = ("test_fresh_database_has_every_table_index_trigger_and_view", "test_migration_from_v2_fixture_adds_every_object")


def run_suite() -> list[str]:
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests" / "cosd" / "storage_v3"), pattern="test_v3_*.py", top_level_dir=str(ROOT / "tests" / "cosd" / "storage_v3"))
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    names = []
    for test, _ in result.failures + result.errors:
        case = getattr(test, "test_case", test)  # a failing subTest reports its parent test
        names.append(f"{type(case).__module__.split('.')[-1]}:{type(case).__name__}.{case._testMethodName}")
    return sorted(set(names))


def without(name_regex: str):
    steps = tuple(s for s in migrate_v3.V3_STEPS if not re.search(name_regex, s[1]))
    assert len(steps) == len(migrate_v3.V3_STEPS) - 1, name_regex
    return steps


def trigger_names() -> list[str]:
    out = []
    for _, sql in migrate_v3.V3_STEPS:
        m = re.search(r"CREATE TRIGGER IF NOT EXISTS (\w+)", sql)
        if m:
            out.append(m.group(1))
    return out


def rewritten(old: str, new: str):
    """V3_STEPS with one piece of SQL replaced; ``old`` must occur in exactly one step."""
    assert sum(sql.count(old) for _, sql in migrate_v3.V3_STEPS) == 1, old
    steps = tuple((guard, sql.replace(old, new)) for guard, sql in migrate_v3.V3_STEPS)
    return mock.patch.object(migrate_v3, "V3_STEPS", steps)


def audit_fix_mutations():
    """The guards added for the PR 512 audit. Several live inside an older trigger, so removing the
    whole trigger would not show that the new clause is tested."""
    import importlib

    from cosd import agents, storage

    cj = importlib.import_module("cosd.canonical_json")

    def one_second_stamp():
        return storage.datetime.now(storage.timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    return [
        ("agents CHECK on model_family", rewritten(
            "CHECK(typeof(model_family) = 'text' AND length(model_family) BETWEEN 1 AND 64\n"
            "        AND length(CAST(model_family AS BLOB)) = length(model_family) AND model_family NOT GLOB '*[^a-z0-9._-]*')",
            "CHECK(length(trim(model_family)) BETWEEN 1 AND 120)")),
        ("review trigger: same-mission clause", rewritten("IS NOT NEW.mission_id;", "IS NOT NEW.mission_id AND 0;")),
        ("task insert trigger: parent-mission clause", rewritten(
            "WHERE id = NEW.parent_task_id AND mission_id IS NOT NEW.mission_id", "WHERE 0")),
        ("consumption trigger: consumed_at shape", rewritten(
            "  OR typeof(NEW.consumed_at) <> 'text'\n"
            "  OR length(CAST(NEW.consumed_at AS BLOB)) <> 29  -- the repository's shape, so text order is time order\n"
            "  OR NEW.consumed_at NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]+00:00'\n",
            "")),
        ("transition trigger: approver actor", rewritten(
            "AND NEW.actor_kind IN ('local_owner','device') AND length(trim(NEW.actor)) > 0", "")),
        ("canonical_json: string-key check", mock.patch.object(cj, "_string_key", lambda key, name: str(key))),
        ("canonical_json: node budget raised", mock.patch.object(cj, "MAX_JSON_NODES", 1_000_000)),
        ("canonical_json: NFC normalization", mock.patch.object(cj, "_nfc", lambda text: text)),
        ("agents: family normalization", mock.patch.object(agents, "normalize_family", lambda value: value)),
        ("storage: one-second backup name", mock.patch.object(storage, "_backup_stamp", one_second_stamp)),
    ]


def report(label: str, failing: list[str]) -> bool:
    # the migration module's object-inventory tests fail for any removed object by construction, so only
    # failures in the integrity / lifecycle / containment / repository modules count as behavioural proof
    behavioural = [n for n in failing if not n.startswith("test_v3_migration:")]
    flag = "CAUGHT " if behavioural else "NOT CAUGHT"
    print(f"{flag}  {label}  [{len(behavioural)} behavioural failure(s)]")
    for n in behavioural[:3]:
        print(f"           - {n}")
    return bool(behavioural)


def main() -> int:
    base = run_suite()
    print(f"unmutated suite: {len(base)} failing\n")
    if base:
        return 1
    missed = []
    print("== each trigger removed ==")
    for trig in trigger_names():
        with mock.patch.object(migrate_v3, "V3_STEPS", without(rf"CREATE TRIGGER IF NOT EXISTS {trig}\b")):
            if not report(trig, run_suite()):
                missed.append(trig)

    print("\n== each Python-side guard removed ==")
    from cosd import approvals_storage, completion, missions, repo_common, reviews
    import cosd.missions as m
    import cosd.dependencies as d

    class AnyMove(dict):
        def __getitem__(self, key):
            return frozenset(m.MISSION_STATES)

    always_met = lambda snap: completion.CompletionResult(True, ())  # noqa: E731
    guards = {
        "missions._ALLOWED permits every move": mock.patch.object(m, "_ALLOWED", AnyMove()),
        "evaluate_completion always passes": mock.patch.object(m, "evaluate_completion", always_met),
        "reviews: python family check disabled": mock.patch.object(reviews, "_family", lambda v: object()),
        "begin_write is a no-op (no BEGIN IMMEDIATE)": mock.patch.object(repo_common, "begin_write", lambda conn: None),
    }
    for label, patcher in guards.items():
        # modules that did `from .repo_common import begin_write` hold their own reference
        extra = []
        if "begin_write" in label:
            for mod in (m, d, approvals_storage, reviews):
                extra.append(mock.patch.object(mod, "begin_write", lambda conn: None))
        with patcher:
            for e in extra:
                e.start()
            try:
                if not report(label, run_suite()):
                    missed.append(label)
            finally:
                for e in extra:
                    e.stop()

    print("\n== each audit-fix guard removed ==")
    for label, patcher in audit_fix_mutations():
        with patcher:
            if not report(label, run_suite()):
                missed.append(label)

    print("\n== migration written with executescript instead (test 4 must fail) ==")

    def executescript_apply(conn):
        conn.commit()
        script = ";\n".join(s[1] for s in migrate_v3.V3_STEPS if s[0] is None or s[0] not in {r[1] for r in conn.execute("PRAGMA table_info(tasks)")})
        script += ";\nUPDATE schema_meta SET value = '3' WHERE key = 'schema_version';"
        conn.executescript(script)

    from cosd import storage

    with mock.patch.object(storage, "apply_v3", executescript_apply):
        failing = run_suite()
    cut = [n for n in failing if "FailureInjectionTests" in n]
    print("  (all failing:", len(failing), ")")
    print(("CAUGHT " if cut else "NOT CAUGHT") + f"  executescript migration  [{len(cut)} failure injection failure(s)]")
    for n in cut[:3]:
        print(f"           - {n}")
    if not cut:
        missed.append("executescript")

    print(f"\nmutations not caught by a behavioural test: {missed or 'none'}")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
