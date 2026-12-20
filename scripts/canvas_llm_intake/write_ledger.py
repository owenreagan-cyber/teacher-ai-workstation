"""Write-attempt ledger reconciliation (success, rejected, unknown, GETs).

Entries must be well-formed objects with a string method and either an explicit
integer HTTP status (100-599) or ``None`` for an unknown outcome. Malformed
entries/status values are reported as validation errors and counted as
UNKNOWN; they are never classified as a valid HTTP response.
"""
from __future__ import annotations

from collections import Counter
from typing import Any


def classify_write(entry: dict[str, Any]) -> str:
    if not isinstance(entry, dict):
        return "UNKNOWN"
    status = entry.get("status")
    if status is None:
        return "UNKNOWN"
    if isinstance(status, bool) or not isinstance(status, int):
        return "UNKNOWN"
    if not (100 <= status <= 599):
        return "UNKNOWN"
    if 200 <= status < 300:
        return "SUCCESS"
    return "REJECTED"


def _entry_errors(index: int, entry: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(entry, dict):
        return [f"entry {index} is not an object"]
    method = entry.get("method")
    if not isinstance(method, str) or not method.strip():
        errors.append(f"entry {index} method must be a non-empty string")
    status = entry.get("status")
    if status is not None:
        if isinstance(status, bool) or not isinstance(status, int):
            errors.append(f"entry {index} status must be an integer HTTP code or null")
        elif not (100 <= status <= 599):
            errors.append(f"entry {index} status {status} is outside HTTP 100-599")
    return errors


def summarize_writes(
    writes: list[dict[str, Any]],
    *,
    get_count: int | None = None,
) -> dict[str, Any]:
    validation_errors: list[str] = []
    if not isinstance(writes, list):
        return {
            "attempts": 0,
            "successful": 0,
            "rejected": 0,
            "unknown": 0,
            "total_attempts": 0,
            "methods": {},
            "get_requests": get_count if get_count is not None else "UNKNOWN",
            "rejected_writes": [],
            "unknown_writes": [],
            "invalid_entries": [],
            "validation_errors": ["writes ledger must be a list"],
            "valid": False,
            "accounting_complete": False,
        }
    entries: list[Any] = list(writes)
    outcomes_values: list[str] = []
    invalid_entries: list[int] = []
    for index, entry in enumerate(entries):
        errors = _entry_errors(index, entry)
        validation_errors.extend(errors)
        if errors:
            invalid_entries.append(index)
        outcomes_values.append(classify_write(entry))
    outcomes = Counter(outcomes_values)
    methods = Counter(
        entry.get("method") for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("method"), str)
    )
    unknown = [
        entry for entry, outcome in zip(entries, outcomes_values)
        if outcome == "UNKNOWN"
    ]
    rejected = [
        entry for entry, outcome in zip(entries, outcomes_values)
        if outcome == "REJECTED"
    ]
    return {
        "attempts": len(entries),
        "successful": outcomes.get("SUCCESS", 0),
        "rejected": outcomes.get("REJECTED", 0),
        "unknown": outcomes.get("UNKNOWN", 0),
        "total_attempts": len(entries),
        "methods": dict(methods),
        "get_requests": get_count if get_count is not None else "UNKNOWN",
        "rejected_writes": rejected,
        "unknown_writes": unknown,
        "invalid_entries": invalid_entries,
        "validation_errors": validation_errors,
        "valid": not validation_errors,
        "accounting_complete": outcomes.get("UNKNOWN", 0) == 0 and not validation_errors,
    }


def reconcile(
    writes: list[dict[str, Any]],
    *,
    expected_success: int | None = None,
    expected_rejected: int | None = None,
    expected_unknown: int | None = None,
    get_count: int | None = None,
    require_complete: bool = False,
) -> dict[str, Any]:
    summary = summarize_writes(writes, get_count=get_count)
    mismatches = list(summary["validation_errors"])
    if expected_success is not None and summary["successful"] != expected_success:
        mismatches.append(f"successful {summary['successful']} != {expected_success}")
    if expected_rejected is not None and summary["rejected"] != expected_rejected:
        mismatches.append(f"rejected {summary['rejected']} != {expected_rejected}")
    if expected_unknown is not None and summary["unknown"] != expected_unknown:
        mismatches.append(f"unknown {summary['unknown']} != {expected_unknown}")
    if expected_unknown is None and summary["unknown"] > 0:
        mismatches.append(
            f"unknown writes present ({summary['unknown']}); explicit expected_unknown required"
        )
    if require_complete and not summary["accounting_complete"]:
        mismatches.append("complete accounting is required but unknown/invalid outcomes remain")
    summary["mismatches"] = mismatches
    summary["reconciled"] = not mismatches
    return summary


def command_self_test() -> int:
    writes = [
        {"method": "PUT", "status": 200},
        {"method": "POST", "status": 201},
        {"method": "PUT", "status": 400},
        {"method": "PUT", "status": None},
    ]
    s = reconcile(writes, expected_success=2, expected_rejected=1,
                  expected_unknown=1, get_count=22)
    assert s["reconciled"], s
    assert s["successful"] == 2 and s["rejected"] == 1 and s["unknown"] == 1
    assert s["attempts"] == 4 and s["accounting_complete"] is False
    # Malformed entries/statuses are never valid HTTP responses and block reconciliation.
    bad = summarize_writes([
        {"method": "PUT", "status": "200"},
        {"method": "PUT", "status": 200},
        "not-an-entry",
    ])
    assert bad["successful"] == 1 and bad["unknown"] == 2, bad
    assert not bad["valid"] and not bad["accounting_complete"]
    assert "not an object" in " ".join(bad["validation_errors"])
    unconfirmed = reconcile([{"method": "PUT", "status": None}])
    assert unconfirmed["reconciled"] is False
    assert any("expected_unknown" in m for m in unconfirmed["mismatches"])
    missing = reconcile([{"method": "PUT", "status": None}], expected_unknown=1)
    assert missing["reconciled"] is True
    assert missing["accounting_complete"] is False
    non_list = summarize_writes({"writes": []})
    assert not non_list["valid"] and non_list["validation_errors"]
    print("PASS write ledger self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
