"""Write-attempt ledger reconciliation (success, rejected, unknown, GETs)."""
from __future__ import annotations

from collections import Counter
from typing import Any


def classify_write(entry: dict[str, Any]) -> str:
    status = entry.get("status")
    if status is None:
        return "UNKNOWN"
    if isinstance(status, int) and 200 <= status < 300:
        return "SUCCESS"
    return "REJECTED"


def summarize_writes(
    writes: list[dict[str, Any]],
    *,
    get_count: int | None = None,
) -> dict[str, Any]:
    outcomes = Counter(classify_write(w) for w in writes)
    methods = Counter(w.get("method") for w in writes)
    unknown = [w for w in writes if classify_write(w) == "UNKNOWN"]
    rejected = [w for w in writes if classify_write(w) == "REJECTED"]
    return {
        "attempts": len(writes),
        "successful": outcomes.get("SUCCESS", 0),
        "rejected": outcomes.get("REJECTED", 0),
        "unknown": outcomes.get("UNKNOWN", 0),
        "total_attempts": len(writes),
        "methods": dict(methods),
        "get_requests": get_count if get_count is not None else "UNKNOWN",
        "rejected_writes": rejected,
        "unknown_writes": unknown,
        "accounting_complete": outcomes.get("UNKNOWN", 0) == 0,
    }


def reconcile(
    writes: list[dict[str, Any]],
    *,
    expected_success: int | None = None,
    expected_rejected: int | None = None,
    expected_unknown: int | None = None,
    get_count: int | None = None,
) -> dict[str, Any]:
    summary = summarize_writes(writes, get_count=get_count)
    mismatches = []
    if expected_success is not None and summary["successful"] != expected_success:
        mismatches.append(f"successful {summary['successful']} != {expected_success}")
    if expected_rejected is not None and summary["rejected"] != expected_rejected:
        mismatches.append(f"rejected {summary['rejected']} != {expected_rejected}")
    if expected_unknown is not None and summary["unknown"] != expected_unknown:
        mismatches.append(f"unknown {summary['unknown']} != {expected_unknown}")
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
    print("PASS write ledger self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
