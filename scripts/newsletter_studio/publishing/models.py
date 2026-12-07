"""Frozen publication candidates and immutable artifact storage (NS3-D)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
STUDIO_HOME = Path(os.environ.get("NEWSLETTER_STUDIO_HOME") or (REPO_ROOT / ".local" / "newsletter-studio"))
PUBLISH_ROOT = STUDIO_HOME / "publishing"
CANDIDATE_ROOT = PUBLISH_ROOT / "candidates"
APPROVAL_ROOT = PUBLISH_ROOT / "approvals"
PREFLIGHT_ROOT = PUBLISH_ROOT / "preflights"
RELEASE_ROOT = PUBLISH_ROOT / "releases"
RECOVERY_ROOT = PUBLISH_ROOT / "recovery"
ANNOUNCEMENT_ROOT = PUBLISH_ROOT / "announcements"


class PublishingError(ValueError):
    def __init__(self, message: str, *, code: str = "PUBLISHING_ERROR", status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class CandidateTampered(PublishingError):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="CANDIDATE_TAMPERED", status=409)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha_payload(payload: Any) -> str:
    return sha_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PublishingError(f"local publishing record is unreadable: {path.name}", code="BAD_RECORD", status=409) from exc
    if not isinstance(value, dict):
        raise PublishingError(f"local publishing record is malformed: {path.name}", code="BAD_RECORD", status=409)
    return value


def atomic_write(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".tmp-", delete=False, encoding="utf-8")
    try:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()
    os.replace(handle.name, path)
    return path


def atomic_write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".tmp-", delete=False, encoding="utf-8")
    try:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()
    os.replace(handle.name, path)
    return path


def _fsync_directory(path: Path) -> None:
    """Best-effort durability for a newly created directory entry."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        # Some filesystems do not support fsync on directories.
        pass
    finally:
        os.close(fd)


def durable_exclusive_write(path: Path, payload: dict[str, Any]) -> Path:
    """Create a replay/lock marker exactly once and fsync it before returning.

    ``O_CREAT|O_EXCL`` is the atomic replay guard. The file fsync and the
    best-effort directory fsync make the marker durable across an ordinary
    process restart. A crash can still leave a zero-byte or partial marker,
    which fails closed because any existing marker blocks replay. This does
    **not** make the marker rollback-resistant: restoring an older copy of the
    state tree can remove it.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        data = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short marker write")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    _fsync_directory(path.parent)
    return path


def week_slug_safe(week: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", week.lower()).strip("-")


def candidate_dir(candidate_id: str) -> Path:
    if not re.fullmatch(r"ns3d-[a-z0-9-]+", str(candidate_id or "")):
        raise PublishingError("candidate id is invalid", code="BAD_CANDIDATE_ID")
    return CANDIDATE_ROOT / candidate_id


def manifest_hash(manifest: dict[str, Any]) -> str:
    body = dict(manifest)
    body.pop("manifestHash", None)
    return sha_payload(body)


def _theme_hash(plan: dict[str, Any]) -> str:
    return sha_payload({"theme": plan.get("theme"), "layout": plan.get("layout"), "design": plan.get("design")})


def _verification_hash(preparation: dict[str, Any]) -> str:
    payload = []
    for event in preparation.get("events") or []:
        payload.append({
            "eventId": event.get("eventId"),
            "versionHash": event.get("versionHash"),
            "source": event.get("source"),
            "sourceFingerprint": event.get("sourceFingerprint"),
            "verification": event.get("verification"),
            "approval": (event.get("approval") or {}).get("status"),
            "resolution": event.get("resolution"),
        })
    return sha_payload(payload)


def _source_fingerprints(preparation: dict[str, Any]) -> dict[str, str]:
    return {
        str(source.get("id")): str(source["sourceFingerprint"])
        for source in preparation.get("sources") or []
        if source.get("sourceFingerprint")
    }


def list_candidates(week: str | None = None) -> list[dict[str, Any]]:
    if not CANDIDATE_ROOT.exists():
        return []
    records = []
    for path in sorted(CANDIDATE_ROOT.glob("ns3d-*/manifest.json")):
        try:
            manifest = _read_json(path)
        except PublishingError:
            continue
        if week and manifest.get("week") != week:
            continue
        records.append(manifest)
    records.sort(key=lambda item: (str(item.get("week")), int(item.get("revision") or 0)))
    return records


def load_candidate(candidate_id: str, *, verify: bool = True) -> tuple[dict[str, Any], Path]:
    directory = candidate_dir(candidate_id)
    manifest = _read_json(directory / "manifest.json")
    if manifest.get("candidateId") != candidate_id:
        raise CandidateTampered("candidate manifest id does not match its directory")
    if verify:
        if manifest.get("manifestHash") != manifest_hash(manifest):
            raise CandidateTampered("candidate manifest hash does not match")
        html_path = directory / "newsletter.html"
        if not html_path.exists():
            raise CandidateTampered("candidate HTML artifact is missing")
        if sha_text(html_path.read_text(encoding="utf-8")) != manifest.get("htmlSha256"):
            raise CandidateTampered("candidate HTML changed after freeze")
        print_path = directory / "print.html"
        if print_path.exists() and sha_text(print_path.read_text(encoding="utf-8")) != manifest.get("printHtmlSha256"):
            raise CandidateTampered("candidate print HTML changed after freeze")
    return manifest, directory


def _next_revision(week: str) -> int:
    existing = [int(item.get("revision") or 0) for item in list_candidates(week)]
    return max(existing) + 1 if existing else 1


def freeze_candidate(
    *, week: str, plan: dict[str, Any], preview: dict[str, Any],
    preparation: dict[str, Any], target: dict[str, Any],
    print_certification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    summary = preview.get("summary") or {}
    if summary.get("validationResult") == "FAIL":
        raise PublishingError("candidate validation failed; fix issues before freezing", code="VALIDATION_FAILED", status=409)
    html = preview.get("html") or ""
    print_html = preview.get("printPreview") or ""
    if not html or not print_html:
        raise PublishingError("candidate render is empty", code="EMPTY_CANDIDATE")
    content_hash = (preview.get("fingerprint") or {}).get("contentHash")
    if not content_hash:
        raise PublishingError("candidate content fingerprint is missing", code="MISSING_FINGERPRINT")
    print_fingerprint = preview.get("printFingerprint") or {}
    if print_fingerprint.get("sourceFingerprint") != content_hash:
        raise PublishingError("print and digital fingerprints do not match", code="PRINT_FINGERPRINT_MISMATCH")
    revision = _next_revision(week)
    candidate_id = f"ns3d-{week_slug_safe(week)}-r{revision}-{content_hash[:8]}"
    directory = candidate_dir(candidate_id)
    if directory.exists():
        raise PublishingError("candidate already exists and is immutable", code="CANDIDATE_EXISTS", status=409)
    directory.mkdir(parents=True, exist_ok=False)
    atomic_write_text(directory / "newsletter.html", html)
    atomic_write_text(directory / "print.html", print_html)
    atomic_write(directory / "plan.json", plan)
    evidence_source = target.get("evidenceSource")
    if evidence_source and Path(evidence_source).exists():
        try:
            baseline = json.loads(Path(evidence_source).read_text(encoding="utf-8"))
            baseline_body = baseline.get("body") or ""
            if sha_text(baseline_body) == target.get("baselineBodySha256"):
                atomic_write_text(directory / "baseline.html", baseline_body)
        except (OSError, json.JSONDecodeError):
            pass
    manifest = {
        "schemaVersion": 1,
        "candidateId": candidate_id,
        "week": week,
        "revision": revision,
        "status": "FROZEN",
        "createdAt": _now(),
        "course": target.get("course") or {},
        "target": target,
        "contentHash": content_hash,
        "structureHash": (preview.get("fingerprint") or {}).get("structureHash"),
        "htmlSha256": sha_text(html),
        "printHtmlSha256": sha_text(print_html),
        "printFingerprint": print_fingerprint,
        "themeHash": _theme_hash(plan),
        "verificationHash": _verification_hash(preparation),
        "sourceFingerprints": _source_fingerprints(preparation),
        "eventSummary": preparation.get("eventSummary") or {},
        "sectionCount": (preview.get("fingerprint") or {}).get("sectionCount"),
        "linkCount": (preview.get("fingerprint") or {}).get("linkCount"),
        "quickLinks": summary.get("quickLinks"),
        "validationResult": summary.get("validationResult"),
        "validationChecks": summary.get("checks") or [],
        "contrastFailures": summary.get("contrastFailures"),
        "requiredSections": summary.get("sections") or {},
        "printCertification": print_certification or {
            "status": "NOT_RUN", "document": "PASS",
            "detail": "Digital/print document fingerprint matches; PDF page certification has not run.",
        },
        "theme": plan.get("theme"),
        "layout": plan.get("layout"),
        "design": plan.get("design"),
        "planHash": sha_payload(plan),
        "plan": plan,
    }
    manifest["manifestHash"] = manifest_hash(manifest)
    atomic_write(directory / "manifest.json", manifest)
    return manifest


def candidate_public(manifest: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "candidateId", "week", "revision", "status", "createdAt", "course", "target",
        "contentHash", "structureHash", "htmlSha256", "printHtmlSha256", "themeHash",
        "verificationHash", "sourceFingerprints", "eventSummary", "sectionCount",
        "linkCount", "quickLinks", "validationResult", "contrastFailures",
        "requiredSections", "printCertification", "theme", "layout", "design", "manifestHash",
    )
    return {key: manifest.get(key) for key in keys}
