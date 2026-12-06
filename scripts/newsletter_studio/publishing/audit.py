"""Append-only, tamper-evident release audit ledger (NS3-E).

Every meaningful release transition is written as one JSON line. Each event
carries the hash of the previous event, so deleting, reordering, or editing an
event breaks verification at a known point.

Honest scope of the guarantee: hash chaining plus a head anchor detects
accidental or casual edits, reordering, and deletion anywhere in the chain,
including the newest event. It does **not** make local files immune to
deletion of the whole ledger (events plus head anchor) or to an attacker who
rewrites every hash. Verification therefore reports ``LOCAL_TAMPER_EVIDENT``
rather than claiming remote immutability.

The ledger never records credentials, cookies, bearer tokens, or student data.
``record`` redacts known-sensitive keys defensively before writing.
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing.models import (
    PUBLISH_ROOT,
    PublishingError,
    sha_payload,
    sha_text,
)

LEDGER_ROOT = PUBLISH_ROOT / "ledger"
EVENTS_FILE = LEDGER_ROOT / "events.jsonl"
SEGMENTS_DIR = LEDGER_ROOT / "segments"
SEGMENTS_INDEX = SEGMENTS_DIR / "index.json"
GENESIS_HASH = "0" * 64
HEAD_FILE = LEDGER_ROOT / "head.json"

EVENT_TYPES = (
    "CANDIDATE_FROZEN",
    "CANDIDATE_SUPERSEDED",
    "APPROVAL_CREATED",
    "APPROVAL_REVOKED",
    "APPROVAL_EXPIRED",
    "PREFLIGHT_STARTED",
    "PREFLIGHT_PASSED",
    "PREFLIGHT_FAILED",
    "TARGET_VERIFIED",
    "BACKUP_CREATED",
    "OPERATION_ATTEMPTED",
    "OPERATION_ACKNOWLEDGED",
    "READBACK_MATCHED",
    "READBACK_MISMATCHED",
    "RECONCILIATION_STARTED",
    "RECONCILIATION_COMPLETED",
    "RECOVERY_PREPARED",
    "RELEASE_FINALIZED",
    "LEDGER_ROTATED",
    "AUTOMATION_RUN",
)

SENSITIVE_KEY_MARKERS = (
    "token", "secret", "password", "cookie", "authorization", "credential",
    "bearer", "apikey", "api_key", "private_key",
)


class LedgerError(PublishingError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="AUDIT_LEDGER_ERROR", status=409)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        clean = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(marker in lowered for marker in SENSITIVE_KEY_MARKERS):
                clean[key] = "[redacted]"
            else:
                clean[key] = _redact(item)
        return clean
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def _acquire(file_handle) -> None:
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows fallback is best effort
        return
    fcntl.flock(file_handle.fileno(), fcntl.LOCK_EX)


def _release(file_handle) -> None:
    try:
        import fcntl
    except ImportError:  # pragma: no cover
        return
    fcntl.flock(file_handle.fileno(), fcntl.LOCK_UN)


def _read_events_file(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LedgerError(f"audit ledger is unreadable: {path.name}") from exc
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LedgerError(f"audit ledger line {line_number} is not valid JSON") from exc
        if not isinstance(value, dict):
            raise LedgerError(f"audit ledger line {line_number} is not an event object")
        events.append(value)
    return events


def _anchor() -> dict[str, Any]:
    """Return the hash and sequence the active ledger must continue from."""
    if not SEGMENTS_INDEX.exists():
        return {"lastHash": GENESIS_HASH, "lastSequence": 0}
    try:
        index = json.loads(SEGMENTS_INDEX.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LedgerError("audit ledger rotation index is unreadable") from exc
    segments = index.get("segments") or []
    if not segments:
        return {"lastHash": GENESIS_HASH, "lastSequence": 0}
    last = segments[-1]
    return {"lastHash": last.get("lastHash") or GENESIS_HASH, "lastSequence": int(last.get("lastSequence") or 0)}


def _load_head() -> dict[str, Any] | None:
    if not HEAD_FILE.exists():
        return None
    try:
        value = json.loads(HEAD_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise LedgerError("audit ledger head anchor is unreadable")
    if not isinstance(value, dict):
        raise LedgerError("audit ledger head anchor is malformed")
    return value


def _write_head(event: dict[str, Any]) -> None:
    atomic = HEAD_FILE.parent
    atomic.mkdir(parents=True, exist_ok=True)
    payload = {"schemaVersion": 1, "sequence": int(event["sequence"]), "eventHash": event["eventHash"], "updatedAt": _now()}
    temp = tempfile.NamedTemporaryFile("w", dir=atomic, prefix=".tmp-", delete=False, encoding="utf-8")
    try:
        json.dump(payload, temp, ensure_ascii=False, indent=2)
        temp.write("\n")
        temp.flush()
        os.fsync(temp.fileno())
    finally:
        temp.close()
    os.replace(temp.name, HEAD_FILE)


def _assert_head(events: list[dict[str, Any]]) -> None:
    head = _load_head()
    if head is None:
        if events:
            raise LedgerError("audit ledger head anchor is missing; refusing to append or rotate")
        return
    if not events:
        raise LedgerError("audit ledger events are missing but the head anchor exists; restore the ledger before appending")
    try:
        anchored_sequence = int(head.get("sequence") or 0)
    except (TypeError, ValueError) as exc:
        raise LedgerError("audit ledger head anchor sequence is malformed") from exc
    last = events[-1]
    if int(last.get("sequence") or 0) != anchored_sequence or last.get("eventHash") != head.get("eventHash"):
        raise LedgerError("audit ledger tail does not match the head anchor; refusing to append")


def _event_hash(event: dict[str, Any]) -> str:
    body = dict(event)
    body.pop("eventHash", None)
    return sha_payload(body)


def record(
    event_type: str,
    *,
    week: str | None = None,
    candidate_id: str | None = None,
    scope: str | None = None,
    operation: str | None = None,
    target: dict[str, Any] | None = None,
    source_fingerprint: str | None = None,
    approval_id: str | None = None,
    transport: str | None = None,
    before_state_sha256: str | None = None,
    after_state_sha256: str | None = None,
    result: str = "RECORDED",
    detail: str = "",
    metadata: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Append one event and return it. Raises ``LedgerError`` on failure."""
    kind = str(event_type or "").strip().upper()
    if kind not in EVENT_TYPES:
        raise LedgerError(f"unknown audit event type: {event_type}")
    LEDGER_ROOT.mkdir(parents=True, exist_ok=True)
    EVENTS_FILE.touch(exist_ok=True)
    with open(EVENTS_FILE, "a+b") as handle:
        _acquire(handle)
        try:
            handle.seek(0)
            raw = handle.read()
            existing = []
            for line in raw.decode("utf-8").splitlines():
                if line.strip():
                    try:
                        existing.append(json.loads(line))
                    except json.JSONDecodeError as exc:
                        raise LedgerError("audit ledger is corrupt; refusing to append") from exc
            _assert_head(existing)
            anchor = _anchor()
            if existing:
                problems = _verify_chain(existing, expected_prev=anchor["lastHash"], expected_sequence=anchor["lastSequence"])
                if problems:
                    raise LedgerError("audit ledger chain is invalid; refusing to append")
                previous = existing[-1]
                prev_hash = previous["eventHash"]
                sequence = int(previous.get("sequence") or 0) + 1
            else:
                prev_hash = anchor["lastHash"]
                sequence = anchor["lastSequence"] + 1
            stamp = (now or datetime.now(timezone.utc)).isoformat()
            event = {
                "schemaVersion": 1,
                "eventId": f"evt-{uuid.uuid4().hex}",
                "sequence": sequence,
                "at": stamp,
                "type": kind,
                "week": week,
                "candidateId": candidate_id,
                "scope": scope,
                "operation": operation,
                "target": _redact(target or {}),
                "sourceFingerprint": source_fingerprint,
                "approvalId": approval_id,
                "transport": transport,
                "beforeStateSha256": before_state_sha256,
                "afterStateSha256": after_state_sha256,
                "result": result,
                "detail": str(detail or "")[:2000],
                "metadata": _redact(metadata or {}),
                "prevHash": prev_hash,
            }
            event["eventHash"] = _event_hash(event)
            line = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
            handle.seek(0, os.SEEK_END)
            handle.write(line.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
            _write_head(event)
            return event
        finally:
            _release(handle)


def _verify_chain(events: list[dict[str, Any]], *, expected_prev: str, expected_sequence: int) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    prev = expected_prev
    sequence = expected_sequence
    for event in events:
        sequence += 1
        try:
            actual_sequence = int(event.get("sequence") or 0)
        except (TypeError, ValueError):
            failures.append({"sequence": event.get("sequence"), "reason": f"sequence is not an integer; expected {sequence}"})
            actual_sequence = -1
        if actual_sequence != sequence:
            failures.append({"sequence": event.get("sequence"), "reason": f"expected sequence {sequence}"})
        if event.get("prevHash") != prev:
            failures.append({"sequence": event.get("sequence"), "reason": "previous hash does not match the prior event"})
        computed = _event_hash(event)
        if event.get("eventHash") != computed:
            failures.append({"sequence": event.get("sequence"), "reason": "event hash does not match event contents"})
        prev = str(event.get("eventHash") or "")
    return failures


def verify(*, deep: bool = True) -> dict[str, Any]:
    """Verify the full ledger, including rotated segments. Read-only."""
    result: dict[str, Any] = {
        "ok": True,
        "status": "VERIFIED",
        "assurance": "LOCAL_TAMPER_EVIDENT",
        "events": 0,
        "segments": 0,
        "headHash": GENESIS_HASH,
        "lastSequence": 0,
        "failures": [],
        "recent": [],
        "detail": "No audit events have been recorded yet.",
    }
    failures: list[dict[str, Any]] = []
    prev = GENESIS_HASH
    sequence = 0
    segments = 0
    if SEGMENTS_INDEX.exists():
        try:
            index = json.loads(SEGMENTS_INDEX.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            index = None
            failures.append({"sequence": None, "reason": "rotation index is unreadable"})
        segments_list = (index or {}).get("segments") if isinstance(index, dict) else None
        if not isinstance(segments_list, list):
            failures.append({"sequence": None, "reason": "rotation index has no valid segments list"})
            segments_list = []
        for entry in segments_list:
            if not isinstance(entry, dict):
                failures.append({"sequence": None, "reason": "rotation index contains a non-object segment entry"})
                continue
            path = LEDGER_ROOT / str(entry.get("file") or "")
            if not path.exists():
                failures.append({"sequence": entry.get("lastSequence"), "reason": f"rotated segment is missing: {entry.get('file')}"})
                continue
            try:
                events = _read_events_file(path)
            except LedgerError as exc:
                failures.append({"sequence": entry.get("lastSequence"), "reason": str(exc)})
                continue
            failures.extend(_verify_chain(events, expected_prev=prev, expected_sequence=sequence))
            if events:
                prev = str(events[-1].get("eventHash") or "")
                sequence = int(events[-1].get("sequence") or sequence)
            segments += 1
    active: list[dict[str, Any]] = []
    if EVENTS_FILE.exists():
        try:
            active = _read_events_file(EVENTS_FILE)
        except LedgerError as exc:
            failures.append({"sequence": None, "reason": str(exc)})
    failures.extend(_verify_chain(active, expected_prev=prev, expected_sequence=sequence))
    if active:
        prev = str(active[-1].get("eventHash") or "")
        sequence = int(active[-1].get("sequence") or sequence)
    try:
        head = _load_head()
    except LedgerError as exc:
        failures.append({"sequence": sequence, "reason": str(exc)})
        head = None
    if head is None:
        if sequence > 0:
            failures.append({"sequence": sequence, "reason": "ledger head anchor is missing; the chain cannot be anchored"})
    else:
        try:
            anchored_sequence = int(head.get("sequence") or 0)
        except (TypeError, ValueError):
            anchored_sequence = -1
            failures.append({"sequence": sequence, "reason": "ledger head anchor sequence is malformed"})
        if anchored_sequence != sequence or head.get("eventHash") != prev:
            failures.append({
                "sequence": sequence,
                "reason": "ledger head does not match the recorded head anchor (trailing events may have been deleted)",
            })
    result.update({
        "events": sequence,
        "segments": segments,
        "headHash": prev,
        "lastSequence": sequence,
        "headAnchored": head is not None,
        "failures": failures,
        "recent": [*active[-5:]][::-1],
    })
    if failures:
        result["ok"] = False
        result["status"] = "TAMPERED_OR_CORRUPT"
        result["detail"] = f"{len(failures)} audit chain failure(s); publication authorization is blocked."
    elif sequence:
        result["detail"] = f"{sequence} events verified across {segments + 1} file(s)."
    return result


def require_healthy() -> dict[str, Any]:
    health = verify()
    if not health["ok"]:
        raise LedgerError(health["detail"])
    return health


def rotate(*, keep: int = 1000, now: datetime | None = None) -> dict[str, Any]:
    """Archive older events into an immutable segment and keep the active tail.

    The chain is preserved: the first retained event still points at the last
    archived event's hash, and ``verify`` walks segments before the active file.
    """
    if keep < 1:
        raise LedgerError("rotation must keep at least one active event")
    LEDGER_ROOT.mkdir(parents=True, exist_ok=True)
    EVENTS_FILE.touch(exist_ok=True)
    with open(EVENTS_FILE, "a+b") as handle:
        _acquire(handle)
        try:
            handle.seek(0)
            events = []
            for line in handle.read().decode("utf-8").splitlines():
                if line.strip():
                    events.append(json.loads(line))
            if len(events) <= keep:
                return {"rotated": False, "reason": "ledger is below the rotation threshold", "events": len(events)}
            _assert_head(events)
            anchor = _anchor()
            problems = _verify_chain(events, expected_prev=anchor["lastHash"], expected_sequence=anchor["lastSequence"])
            if problems:
                raise LedgerError("audit ledger chain is invalid; refusing to rotate")
            archived = events[:-keep]
            retained = events[-keep:]
            stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
            SEGMENTS_DIR.mkdir(parents=True, exist_ok=True)
            segment_name = f"segment-{archived[0]['sequence']:08d}-{archived[-1]['sequence']:08d}-{stamp}.jsonl"
            segment_path = SEGMENTS_DIR / segment_name
            if segment_path.exists():
                raise LedgerError("rotation target already exists")
            payload = "".join(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for item in archived)
            temp = tempfile.NamedTemporaryFile("w", dir=SEGMENTS_DIR, prefix=".tmp-", delete=False, encoding="utf-8")
            try:
                temp.write(payload)
                temp.flush()
                os.fsync(temp.fileno())
            finally:
                temp.close()
            os.replace(temp.name, segment_path)
            index = {"schemaVersion": 1, "segments": []}
            if SEGMENTS_INDEX.exists():
                index = json.loads(SEGMENTS_INDEX.read_text(encoding="utf-8"))
            index.setdefault("segments", []).append({
                "file": str(Path("segments") / segment_name),
                "firstSequence": int(archived[0]["sequence"]),
                "lastSequence": int(archived[-1]["sequence"]),
                "firstHash": archived[0]["eventHash"],
                "lastHash": archived[-1]["eventHash"],
                "archivedAt": _now(),
            })
            temp_index = tempfile.NamedTemporaryFile("w", dir=SEGMENTS_DIR, prefix=".tmp-", delete=False, encoding="utf-8")
            try:
                json.dump(index, temp_index, ensure_ascii=False, indent=2)
                temp_index.write("\n")
                temp_index.flush()
                os.fsync(temp_index.fileno())
            finally:
                temp_index.close()
            os.replace(temp_index.name, SEGMENTS_INDEX)
            temp_active = tempfile.NamedTemporaryFile("w", dir=EVENTS_FILE.parent, prefix=".tmp-", delete=False, encoding="utf-8")
            try:
                temp_active.write("".join(json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n" for item in retained))
                temp_active.flush()
                os.fsync(temp_active.fileno())
            finally:
                temp_active.close()
            os.replace(temp_active.name, EVENTS_FILE)
            summary = {
                "rotated": True,
                "segment": segment_name,
                "archivedEvents": len(archived),
                "retainedEvents": len(retained),
            }
        finally:
            _release(handle)
    # Append the rotation marker only after the exclusive lock is released; a
    # second flock on the same file would deadlock on Linux.
    record(
        "LEDGER_ROTATED",
        result="ROTATED",
        detail=f"Archived {summary['archivedEvents']} events into {summary['segment']}; retained {summary['retainedEvents']}.",
        metadata={"segment": summary["segment"], "archivedEvents": summary["archivedEvents"], "retainedEvents": summary["retainedEvents"]},
        now=now,
    )
    health = verify()
    summary.update({"healthy": health["ok"], "events": health["events"]})
    return summary


def export_report(*, limit: int = 200) -> dict[str, Any]:
    """Return a read-only, exportable local audit report (no secrets)."""
    health = verify()
    events: list[dict[str, Any]] = []
    if SEGMENTS_INDEX.exists():
        try:
            index = json.loads(SEGMENTS_INDEX.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            index = {"segments": []}
        for entry in index.get("segments") or []:
            path = LEDGER_ROOT / str(entry.get("file") or "")
            if path.exists():
                try:
                    events.extend(_read_events_file(path))
                except LedgerError:
                    continue
    if EVENTS_FILE.exists():
        try:
            events.extend(_read_events_file(EVENTS_FILE))
        except LedgerError:
            pass
    events.sort(key=lambda item: int(item.get("sequence") or 0))
    tail = events[-limit:] if limit else events
    return {
        "health": health,
        "exportedAt": _now(),
        "count": len(tail),
        "totalEvents": len(events),
        "events": tail,
        "assurance": "LOCAL_TAMPER_EVIDENT",
        "caveat": "Hash chaining detects editing, reordering, and insertion. It cannot prevent deletion of the whole local ledger.",
    }


def _cli(argv: list[str]) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Newsletter Studio release audit ledger (read-only)")
    parser.add_argument("--verify", action="store_true", help="verify the hash chain")
    parser.add_argument("--report", action="store_true", help="print a recent-events report")
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args(argv)
    if args.report:
        report = export_report(limit=args.limit)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["health"]["ok"] else 1
    health = verify()
    print(f"{'PASS' if health['ok'] else 'FAIL'}: audit ledger {health['status']} — {health['detail']}")
    for item in health["failures"]:
        print(f"FAIL: sequence {item.get('sequence')}: {item.get('reason')}")
    return 0 if health["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli(__import__("sys").argv[1:]))
