"""NS3-V.1 Stage A runner: owner-approved scope, no manual nonce.

The normal command is::

    python3 -m scripts.newsletter_studio.publishing.week9_stage_a_runner \\
        --stage assets --execute

The owner approves the release scope by choosing the Stage A command. The
tracked Stage A policy and the signed production activation record are the
trusted scope boundary. Capability nonces are generated inside the authority
with ``secrets``; no prompt and no external nonce file is read.

Stage A is still exactly bounded:

* Homeroom course ``26429``,
* at most two folders,
* exactly the five pinned PNGs,
* no pages, Front Pages, assignments or announcements.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.newsletter_studio.publishing import (
    replay_authority,
    week9_artifact,
    week9_live_release as release,
    week9_live_transport as live,
    week9_recovery as recovery,
    week9_stage_a as policy,
)
from scripts.newsletter_studio.publishing.models import atomic_write, sha_payload

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = REPO_ROOT / ".local" / "ns3v"
STAGE_A_STAGE = policy.STAGE_A_STAGE
COURSE = policy.COURSE_ID
PARENT_PATH = policy.PARENT_PATH
CHILD_PATH = policy.CHILD_PATH

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"


class StageAExecutionError(policy.StageAPolicyError):
    def __init__(self, message: str, *, code: str = "STAGE_A_EXECUTION_ERROR") -> None:
        super().__init__(message, code=code)


def source_revision() -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return "unknown"
    return result.stdout.strip() or "unknown"


def default_assets(repo_root: str | Path | None = None) -> dict[str, Path]:
    """Resolve the approved asset paths used by the local Stage A operation."""
    root = Path(repo_root) if repo_root else REPO_ROOT
    local = root / ".local"
    candidate = local / "q2w9-week9/newsletter-v2/candidate/ns3d-q2w9-r6-9cd2f365/assets"
    return {
        "spirit-twinkle-tuesday": candidate / "spirit-twinkle-tuesday.png",
        "spirit-winter-wonderland-wednesday": candidate / "spirit-winter-wonderland-wednesday.png",
        "spirit-tinsel-toes-thursday": candidate / "spirit-tinsel-toes-thursday.png",
        "spirit-festive-friday": candidate / "spirit-festive-friday.png",
        "winter-minute-to-win-it-family-picnic": local / "ns3r/art/winter-minute-to-win-it-family-picnic.png",
    }


def build_stage_a(verified: dict[str, bytes]) -> list[release.Operation]:
    """Build only the seven approved Stage A mutations."""
    ops = [
        release.Operation(
            "folder:top", live.COURSE_FOLDER_CREATE, COURSE,
            {
                "folderPath": PARENT_PATH,
                "parentFolderPath": policy.COURSE_FILES_ROOT_PATH,
                "parentFolderId": policy.COURSE_FILES_ROOT_ID,
            },
            None, sha_payload({"folder": "top"}),
        ),
        release.Operation(
            "folder:spirit", live.COURSE_FOLDER_CREATE, COURSE,
            {"folderPath": CHILD_PATH, "parentFolderPath": PARENT_PATH},
            None, sha_payload({"folder": "spirit"}), requires=("folder:top",),
        ),
    ]
    for name, data in verified.items():
        pin = policy.PINNED_ASSETS[name]
        ops.append(release.Operation(
            f"file:{name}", live.COURSE_FILE_UPLOAD, COURSE,
            {
                "filename": pin["filename"], "mime": pin["mime"], "size": pin["size"],
                "sha256": pin["sha256"], "folderPath": CHILD_PATH,
                "parentFolderPath": CHILD_PATH,
            },
            data, pin["sha256"], requires=("folder:spirit",),
        ))
    return ops


def _epoch_paths(out: Path, epoch: int) -> tuple[Path, Path]:
    if int(epoch) <= 0:
        raise StageAExecutionError("release epoch must be a positive integer", code="RELEASE_EPOCH_INVALID")
    if int(epoch) == 1:
        return out / "release-manifest-a.json", out / "ledger-a"
    return out / f"release-manifest-a-r{int(epoch)}.json", out / f"ledger-a-r{int(epoch)}"


def _ledger_epochs(out: Path) -> dict[int, Path]:
    epochs: dict[int, Path] = {}
    base = out / "ledger-a"
    if base.exists():
        epochs[1] = base
    for path in sorted(out.glob("ledger-a-r*")):
        suffix = path.name.removeprefix("ledger-a-r")
        if suffix.isdigit() and int(suffix) > 1:
            epochs[int(suffix)] = path
    return epochs


def _unknown_entries(out: Path, *, include_default: bool = False) -> list[dict[str, Any]]:
    roots: list[Path] = []
    for candidate in ((DEFAULT_OUT, Path(out)) if include_default else (Path(out),)):
        if candidate not in roots:
            roots.append(candidate)
    found: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for root in roots:
        for epoch, ledger_dir in sorted(_ledger_epochs(root).items()):
            path = ledger_dir / "ledger.json"
            if not path.exists():
                continue
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise StageAExecutionError(
                    f"ledger epoch {epoch} is unreadable", code="LEDGER_CORRUPT",
                ) from exc
            entries = document.get("entries") if isinstance(document, dict) else None
            if not isinstance(entries, dict):
                raise StageAExecutionError(
                    f"ledger epoch {epoch} is malformed", code="LEDGER_CORRUPT",
                )
            for descriptor_id, entry in sorted(entries.items()):
                if isinstance(entry, dict) and entry.get("status") == release.UNKNOWN:
                    key = (str(ledger_dir), str(descriptor_id))
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append({
                        "epoch": epoch,
                        "ledgerRoot": str(ledger_dir),
                        "descriptorId": str(descriptor_id),
                        "entry": entry,
                    })
    return found


def _ledger_entries(out: Path) -> list[dict[str, Any]]:
    """Return every recorded operation across all historical epochs."""
    found: list[dict[str, Any]] = []
    for epoch, ledger_dir in sorted(_ledger_epochs(out).items()):
        path = ledger_dir / "ledger.json"
        if not path.exists():
            continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StageAExecutionError(
                f"ledger epoch {epoch} is unreadable", code="LEDGER_CORRUPT",
            ) from exc
        entries = document.get("entries") if isinstance(document, dict) else None
        if not isinstance(entries, dict):
            raise StageAExecutionError(
                f"ledger epoch {epoch} is malformed", code="LEDGER_CORRUPT",
            )
        for descriptor_id, entry in sorted(entries.items()):
            if isinstance(entry, dict):
                found.append({
                    "epoch": epoch,
                    "ledgerRoot": str(ledger_dir),
                    "descriptorId": str(descriptor_id),
                    "entry": entry,
                })
    return found


def _recovery_target(descriptor_id: str) -> tuple[str | None, dict[str, Any] | None]:
    descriptor = str(descriptor_id)
    if descriptor == "folder:top":
        return PARENT_PATH, None
    if descriptor == "folder:spirit":
        return CHILD_PATH, None
    if descriptor.startswith("file:"):
        name = descriptor.split(":", 1)[1]
        pin = policy.PINNED_ASSETS.get(name)
        if pin is not None:
            return CHILD_PATH, {
                "filename": pin["filename"],
                "size": int(pin["size"]),
                "sha256": str(pin["sha256"]),
            }
    return None, None


def preflight(
    canvas: live.Week9LiveCanvas,
    artifact: str,
    *,
    assets: dict[str, Path],
    replay_status: dict[str, Any] | None = None,
    source_revision_label: str | None = None,
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Read-only inspection; no authorization and no writes."""
    folders = canvas.list_folders(COURSE)
    files = canvas.list_files(COURSE)
    root = next(
        (
            folder for folder in folders
            if live.Week9LiveCanvas.normalize_folder_name(folder.get("full_name")) == ""
            and folder.get("parent_folder_id") in (None, "")
        ),
        None,
    )
    parent_state = canvas.inspect_folder_path(
        COURSE, PARENT_PATH, expected_root_id=policy.COURSE_FILES_ROOT_ID, folders=folders,
    )
    child_state = canvas.inspect_folder_path(
        COURSE, CHILD_PATH, expected_root_id=policy.COURSE_FILES_ROOT_ID, folders=folders,
    )
    reasons: list[str] = []
    if not root:
        reasons.append("Course Files root folder is missing")
    else:
        try:
            live.Week9LiveCanvas.assert_folder_owned_by_course(root, COURSE)
        except live.Week9LiveError as exc:
            reasons.append(f"Course Files root ownership: {exc.code}")
    for label, state in (("parent", parent_state), ("child", child_state)):
        if state["present"] and not state["ok"]:
            reasons.append(f"{label} folder is not at the approved nested path: {state['errors']}")
    try:
        verified = policy.verify_asset_bytes(assets)
        asset_records = {
            name: {
                "path": str(assets[name]), "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(), "mime": "image/png",
            }
            for name, data in verified.items()
        }
        assets_ok = True
    except policy.StageAPolicyError as exc:
        asset_records = {}
        assets_ok = False
        reasons.append(f"assets: {exc}")
    activation_reasons = week9_artifact.verify_activation()
    activation_ok = not activation_reasons
    reasons.extend(activation_reasons)
    replay = replay_status or replay_authority.default_replay_authority().status()
    replay_ok = bool(replay.get("available"))
    if not replay_ok:
        reasons.append("Keychain replay authority is unavailable")
    try:
        unknown_entries = _unknown_entries(Path(out_dir) if out_dir else DEFAULT_OUT)
        ledger_ok = True
    except StageAExecutionError as exc:
        unknown_entries = []
        ledger_ok = False
        reasons.append(f"ledger: {exc}")
    if unknown_entries:
        reasons.append(
            f"{len(unknown_entries)} UNKNOWN ledger entry/entries require "
            "read-only reconciliation and a new release epoch"
        )
    if activation_ok and assets_ok and replay_ok and ledger_ok:
        verdict = WARN if not replay.get("writePathProven") else PASS
    else:
        verdict = FAIL
    if unknown_entries and verdict == PASS:
        verdict = WARN
    return {
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
        "verdict": verdict,
        "reasons": reasons,
        "courseId": COURSE,
        "artifactIdentity": artifact,
        "sourceCommit": source_revision_label or source_revision(),
        "folders": [
            {"id": f.get("id"), "fullName": f.get("full_name"), "parentId": f.get("parent_folder_id")}
            for f in folders
        ],
        "fileCount": len(files),
        "assets": asset_records,
        "rootFolder": (
            {"id": root.get("id"), "fullName": root.get("full_name")} if root else None
        ),
        "rootFolderPresent": bool(root),
        "parentFolderPresent": bool(parent_state["present"] and parent_state["ok"]),
        "childFolderPresent": bool(child_state["present"] and child_state["ok"]),
        "parentFolderState": parent_state,
        "childFolderState": child_state,
        "unrelatedArtifacts": sorted(
            {
                str(item.get("id")): item
                for item in (
                    list(parent_state.get("duplicateNameArtifacts") or [])
                    + list(child_state.get("duplicateNameArtifacts") or [])
                )
            }.values(),
            key=lambda item: str(item.get("id")),
        ),
        "publicKeyId": week9_artifact._pinned_key_id(),
        "replayAuthority": replay,
        "activation": {"certified": activation_ok, "reasons": activation_reasons},
        "unknownLedgerEntries": unknown_entries,
    }


def _resolve_existing_upload(
    canvas: live.Week9LiveCanvas, op: release.Operation,
) -> str | None:
    child_folder = canvas.resolve_folder_id(COURSE, CHILD_PATH)
    name = op.descriptorId.split(":", 1)[1]
    match = next(
        (
            f for f in canvas.list_files(COURSE)
            if str(f.get("display_name") or f.get("filename")) == f"{name}.png"
            and int(f.get("size") or -1) == int(op.target["size"])
            and str(f.get("folder_id") or "") == child_folder
        ),
        None,
    )
    return str((match or {}).get("id") or "") or None


def run_stage_a(
    *,
    canvas: live.Week9LiveCanvas,
    artifact_identity: str,
    assets: dict[str, Path],
    out_dir: str | Path | None = None,
    private_key_path: str | Path | None = None,
    public_key_path: str | Path | None = None,
    replay_authority_override: Any | None = None,
    clock=None,
    source_revision_label: str | None = None,
    now: datetime | None = None,
    epoch: int = 1,
    scan_default_state: bool = False,
) -> dict[str, Any]:
    """Execute the approved Stage A operations and independently verify them.

    Raises on any hard failure. A complete packet is written only after the
    folder readback and every download hash have been checked.

    A prior ``UNKNOWN`` operation blocks the run. The caller must reconcile
    Canvas read-only and then use a higher ``epoch``; the original ledger and
    audit chain are never reused or rewritten.
    """
    out = Path(out_dir) if out_dir else DEFAULT_OUT
    out.mkdir(parents=True, exist_ok=True)
    clock = clock or (lambda: datetime.now(timezone.utc))
    policy.assert_invariants()
    activation = week9_artifact.assert_activated()
    if activation.get("artifactIdentity") != artifact_identity:
        raise StageAExecutionError(
            "executing artifact identity does not match the certified activation record",
            code="ARTIFACT_IDENTITY_MISMATCH",
        )
    epoch = int(epoch)
    manifest_path, ledger_root = _epoch_paths(out, epoch)
    existing_epochs = _ledger_epochs(out)
    reuse_epoch = epoch in existing_epochs
    if epoch > 1 and not reuse_epoch:
        latest_epoch = max(existing_epochs) if existing_epochs else 0
        if epoch != latest_epoch + 1:
            raise StageAExecutionError(
                f"release epoch must be the next sequential epoch {latest_epoch + 1}",
                code="RELEASE_EPOCH_NOT_SEQUENTIAL",
            )
    claim_roots = [out]
    if scan_default_state and Path(out).resolve() != Path(DEFAULT_OUT).resolve():
        claim_roots.append(DEFAULT_OUT)
    for root in claim_roots:
        for recorded in _ledger_entries(root):
            entry = recorded["entry"]
            status = str(entry.get("status") or "")
            if status == release.FAILED_CLAIM_HELD or (
                status == release.FAILED and bool(entry.get("writeAttempted"))
            ):
                raise StageAExecutionError(
                    f"{recorded['descriptorId']} in epoch {recorded['epoch']} may still hold a "
                    "replay claim or an ambiguous write; manual reconciliation is required",
                    code="RECOVERY_CLAIM_HELD",
                )
    unknowns = _unknown_entries(
        out,
        include_default=bool(
            scan_default_state and Path(out).resolve() != Path(DEFAULT_OUT).resolve()
        ),
    )
    if epoch > 1 and not unknowns and not reuse_epoch:
        raise StageAExecutionError(
            "a later release epoch requires a validated UNKNOWN recovery record",
            code="RECOVERY_EVIDENCE_REQUIRED",
        )
    supersedes: list[dict[str, Any]] = []
    for unknown in unknowns:
        if epoch <= int(unknown["epoch"]):
            raise StageAExecutionError(
                f"{unknown['descriptorId']} is UNKNOWN in ledger epoch {unknown['epoch']}; "
                "run the read-only recovery command and retry in a new epoch",
                code="RECOVERY_EPOCH_REQUIRED",
            )
        intended_path, file_target = _recovery_target(str(unknown["descriptorId"]))
        if intended_path is None:
            raise StageAExecutionError(
                f"{unknown['descriptorId']} is UNKNOWN and has no reviewed recovery path",
                code="RECOVERY_UNSUPPORTED",
            )
        approved = recovery.assert_recovery_allows_proceed(
            canvas,
            descriptor_id=str(unknown["descriptorId"]),
            course_id=COURSE,
            intended_path=intended_path,
            expected_root_id=policy.COURSE_FILES_ROOT_ID,
            ledger_root=str(unknown["ledgerRoot"]),
            out_dir=out,
            file_target=file_target,
        )
        supersedes.append({**unknown, "recovery": approved})
    verified = policy.verify_asset_bytes(assets)
    assets_list = list(verified.items())
    ops = build_stage_a(verified)

    recovery_evidence = None
    supersedes_evidence: list[dict[str, Any]] = []
    if epoch > 1:
        supersedes_evidence = [
            {
                "epoch": int(item["epoch"]),
                "descriptorId": str(item["descriptorId"]),
                "recoveryReportSha256": item["recovery"].get("reportSha256"),
                "recoveryDecision": item["recovery"].get("decision"),
                "originalLedgerSha256": item["recovery"].get("originalLedgerSha256"),
                "revalidatedStateSha256": item["recovery"].get("revalidatedStateSha256"),
            }
            for item in supersedes
        ]
        recovery_evidence = recovery.recovery_evidence_sha256(supersedes_evidence)

    manifest = manifest_path
    atomic_write(manifest, {
        "week": "Q2W9", "stage": STAGE_A_STAGE, "courseId": COURSE,
        "artifactIdentity": artifact_identity,
        "sourceCommit": source_revision_label or source_revision(),
        "releaseEpoch": epoch,
        "recoveryEvidenceSha256": recovery_evidence,
        "supersedes": [
            {
                "epoch": item["epoch"],
                "ledgerRoot": item["ledgerRoot"],
                "descriptorId": item["descriptorId"],
                "recoveryReportSha256": item["recovery"].get("reportSha256"),
                "recoveryDecision": item["recovery"].get("decision"),
                "originalLedgerSha256": item["recovery"].get("originalLedgerSha256"),
                "revalidatedStateSha256": item["recovery"].get("revalidatedStateSha256"),
            }
            for item in supersedes
        ],
        "descriptors": [release.Week9LiveRelease.manifest_entry(op) for op in ops],
    })
    manifest_sha256 = hashlib.sha256(manifest.read_bytes()).hexdigest()
    recovery_token = None
    if epoch > 1:
        recovery_token = recovery._seal_release_recovery(
            manifest_sha256=manifest_sha256,
            release_epoch=epoch,
            stage=STAGE_A_STAGE,
            supersedes=supersedes_evidence,
            validated=len(supersedes_evidence),
            ledger_roots=sorted({str(item["ledgerRoot"]) for item in supersedes}),
        )
    release_scope = policy.stage_a_release_scope(
        release_manifest_sha256=manifest_sha256,
        artifact_identity=artifact_identity,
        descriptor_ids=[op.descriptorId for op in ops],
        now=now or clock(),
    )
    ledger = release.ReleaseLedger(
        ledger_root, release_id="q2w9-assets",
        manifest_sha256=manifest_sha256, artifact_identity=artifact_identity,
    )
    executor = release.Week9LiveRelease(
        canvas=canvas,
        ledger=ledger,
        release_manifest_path=manifest,
        artifact_identity=artifact_identity,
        allowed_scopes=policy.STAGE_A_SCOPES,
        release_scope=release_scope,
        private_key_path=private_key_path,
        public_key_path=public_key_path,
        replay_authority=replay_authority_override,
        clock=clock,
        recovery_validation=recovery_token,
    )

    receipts: list[dict[str, Any]] = []
    urls: dict[str, str] = {}
    # Re-validate each recovery decision immediately before the first mutation.
    # The manifest is already bound to the evidence; a Canvas change between
    # reconciliation and execution fails closed instead of authorizing a retry.
    for item in supersedes:
        intended_path, file_target = _recovery_target(str(item["descriptorId"]))
        recovery.assert_recovery_allows_proceed(
            canvas,
            descriptor_id=str(item["descriptorId"]),
            course_id=COURSE,
            intended_path=str(intended_path),
            expected_root_id=policy.COURSE_FILES_ROOT_ID,
            ledger_root=str(item["ledgerRoot"]),
            out_dir=out,
            file_target=file_target,
        )
    for op in ops:
        result = executor.execute(op)
        receipts.append({"descriptorId": op.descriptorId, **result})
        if op.scope != live.COURSE_FILE_UPLOAD:
            continue
        name = op.descriptorId.split(":", 1)[1]
        file_id = str((result.get("receipt") or {}).get("fileId") or "")
        if not file_id:
            file_id = str(_resolve_existing_upload(canvas, op) or "")
        if not file_id:
            raise StageAExecutionError(
                f"no Canvas file id for {op.descriptorId}", code="STAGE_A_FILE_ID_MISSING",
            )
        record = canvas.get_file(COURSE, file_id)
        try:
            url = canvas.stable_file_url(COURSE, record)
        except live.Week9LiveError as exc:
            raise StageAExecutionError(
                f"no Canvas URL for {op.descriptorId}", code="STAGE_A_FILE_URL_MISSING",
            ) from exc
        urls[name] = url
        digest, size = canvas.download_file_sha256(COURSE, file_id)
        result.setdefault("receipt", {})
        result["receipt"].update({
            "fileId": file_id, "downloadSha256": digest, "downloadSize": size,
        })
        if digest != op.payloadSha256 or int(size) != int(op.target["size"]):
            raise StageAExecutionError(
                f"download hash/size mismatch for {op.descriptorId}",
                code="STAGE_A_READBACK_MISMATCH",
            )

    folders = canvas.list_folders(COURSE)
    try:
        parent = canvas.resolve_folder(
            COURSE, PARENT_PATH,
            expected_root_id=policy.COURSE_FILES_ROOT_ID, folders=folders,
        )
        child = canvas.resolve_folder(
            COURSE, CHILD_PATH,
            expected_root_id=policy.COURSE_FILES_ROOT_ID, folders=folders,
        )
    except live.Week9LiveError as exc:
        raise StageAExecutionError(
            f"folder readback is incomplete: {exc.code}",
            code="STAGE_A_FOLDER_READBACK_INCOMPLETE",
        ) from exc
    if not child.get("parent_folder_id") or str(child.get("parent_folder_id")) != str(parent.get("id")):
        raise StageAExecutionError(
            "child folder is not directly beneath the approved parent",
            code="STAGE_A_FOLDER_READBACK_INCOMPLETE",
        )
    if str(parent.get("parent_folder_id")) != str(policy.COURSE_FILES_ROOT_ID):
        raise StageAExecutionError(
            "parent folder is not directly beneath the Course Files root",
            code="STAGE_A_FOLDER_READBACK_INCOMPLETE",
        )
    parent_chain = canvas.folder_chain_ids(COURSE, parent, folders=folders)
    child_chain = canvas.folder_chain_ids(COURSE, child, folders=folders)
    if parent_chain[-1] != str(policy.COURSE_FILES_ROOT_ID) or \
            child_chain[-1] != str(policy.COURSE_FILES_ROOT_ID):
        raise StageAExecutionError(
            "folder parent chain does not reach the approved Course Files root",
            code="STAGE_A_FOLDER_READBACK_INCOMPLETE",
        )

    statuses = [str(entry.get("status") or "") for entry in receipts]
    if any(status not in (release.VERIFIED, release.ALREADY_SATISFIED) for status in statuses):
        verdict = FAIL
    elif any(status == release.ALREADY_SATISFIED for status in statuses):
        verdict = WARN
    else:
        verdict = PASS
    packet = {
        "schemaVersion": 1,
        "stage": STAGE_A_STAGE,
        "verdict": verdict,
        "completedAt": datetime.now(timezone.utc).isoformat(),
        "releaseIdentity": artifact_identity,
        "sourceCommit": source_revision_label or source_revision(),
        "courseId": COURSE,
        "releaseEpoch": epoch,
        "supersedes": supersedes,
        "releaseScope": release_scope.as_record(),
        "authorizationMode": executor.authorization_mode,
        "parentFolder": {"id": parent.get("id"), "fullName": parent.get("full_name")},
        "childFolder": {
            "id": child.get("id"), "fullName": child.get("full_name"),
            "parentFolderId": child.get("parent_folder_id"),
        },
        "files": {
            name: {
                "url": urls.get(name, ""), "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data), "mime": "image/png",
            }
            for name, data in assets_list
        },
        "receipts": receipts,
        "preservedArtifacts": [
            artifact
            for item in supersedes
            for artifact in (item["recovery"].get("preservedArtifacts") or [])
        ],
        "ledger": ledger.snapshot(),
        "mutationCount": sum(1 for entry in receipts if entry.get("status") == release.VERIFIED),
        "alreadySatisfied": sum(1 for entry in receipts if entry.get("status") == release.ALREADY_SATISFIED),
        "keychain": {"authority": (replay_authority_override or replay_authority.default_replay_authority()).kind},
    }
    atomic_write(out / "stage-a-packet.json", packet)
    atomic_write(out / "asset-manifest.json", packet["files"])
    return {
        "verdict": verdict,
        "packet": packet,
        "packetPath": str(out / "stage-a-packet.json"),
        "returnCode": 0,
    }


def _cli(argv: list[str] | None = None, *, assets: dict[str, Path] | None = None,
         out_dir: str | Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="NS3-V.2 Stage A live asset hosting and recovery")
    parser.add_argument("--stage", choices=("preflight", "assets"), default="preflight")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--reconcile-unknown", action="store_true",
                        help="read-only reconciliation of UNKNOWN ledger entries; writes no Canvas state")
    parser.add_argument("--epoch", type=int, default=1,
                        help="release epoch; a retry after UNKNOWN requires a higher epoch")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    out = Path(out_dir or args.out) if (out_dir or args.out) else DEFAULT_OUT
    out.mkdir(parents=True, exist_ok=True)
    asset_paths = assets if assets is not None else default_assets()

    if args.reconcile_unknown:
        canvas = live.from_env_read_only()
        reports = []
        unsupported = []
        try:
            for unknown in _unknown_entries(out):
                intended_path, file_target = _recovery_target(str(unknown["descriptorId"]))
                if intended_path is None:
                    unsupported.append(str(unknown["descriptorId"]))
                    continue
                if file_target is not None:
                    reports.append(recovery.reconcile_unknown_file(
                        canvas,
                        descriptor_id=str(unknown["descriptorId"]),
                        course_id=COURSE,
                        intended_path=intended_path,
                        expected_root_id=policy.COURSE_FILES_ROOT_ID,
                        filename=file_target["filename"],
                        size=file_target["size"],
                        sha256=file_target["sha256"],
                        ledger_root=str(unknown["ledgerRoot"]),
                        out_dir=out,
                    ))
                else:
                    reports.append(recovery.reconcile_unknown_folder(
                        canvas,
                        descriptor_id=str(unknown["descriptorId"]),
                        course_id=COURSE,
                        intended_path=intended_path,
                        expected_root_id=policy.COURSE_FILES_ROOT_ID,
                        ledger_root=str(unknown["ledgerRoot"]),
                        out_dir=out,
                    ))
        except recovery.RecoveryError as exc:
            print(json.dumps({
                "stage": "recovery", "verdict": FAIL,
                "code": exc.code, "reason": str(exc),
            }, indent=2))
            return 1
        blocked = [item for item in reports if not item.get("allowedToProceed")]
        print(json.dumps({
            "stage": "recovery",
            "verdict": FAIL if blocked or unsupported else PASS,
            "unsupportedDescriptors": unsupported,
            "reconciled": [
                {
                    "descriptorId": item["descriptorId"],
                    "decision": item["decision"],
                    "allowedToProceed": item["allowedToProceed"],
                    "reportSha256": item["reportSha256"],
                    "reportPath": item["reportPath"],
                    "preservedArtifacts": item["preservedArtifacts"],
                }
                for item in reports
            ],
            "nextEpoch": max(list(_ledger_epochs(out)) or [0]) + 1,
            "nothingToReconcile": not reports and not unsupported,
        }, indent=2))
        if unsupported or blocked:
            return 2
        return 0

    activation_reasons = week9_artifact.verify_activation()
    if activation_reasons:
        print(json.dumps({
            "stage": args.stage, "verdict": FAIL,
            "reasons": activation_reasons,
        }, indent=2))
        return 1

    canvas = live.from_env(
        allowed_scopes=policy.STAGE_A_SCOPES if args.stage == "assets" else None,
    )
    artifact = week9_artifact.assert_activated()["artifactIdentity"]
    report = preflight(canvas, artifact, assets=asset_paths, out_dir=out)
    atomic_write(out / "preflight.json", report)
    if args.stage == "preflight":
        print(json.dumps({"stage": "preflight", "verdict": report["verdict"], "preflight": report}, indent=2))
        return 0 if report["verdict"] in (PASS, WARN) else 1
    if not args.execute:
        print(json.dumps({
            "stage": "assets", "verdict": FAIL,
            "reason": "--execute is required for a write stage",
        }, indent=2))
        return 2
    try:
        result = run_stage_a(
            canvas=canvas, artifact_identity=artifact, assets=asset_paths,
            out_dir=out, epoch=args.epoch, scan_default_state=True,
        )
    except Exception as exc:  # noqa: BLE001 - CLI must surface a FAIL verdict
        print(json.dumps({
            "stage": "assets", "verdict": FAIL,
            "code": getattr(exc, "code", type(exc).__name__),
            "reason": str(exc),
        }, indent=2))
        return 1
    print(json.dumps({
        "stage": "assets",
        "verdict": result["verdict"],
        "packet": result["packetPath"],
        "parentFolderId": result["packet"]["parentFolder"],
        "childFolderId": result["packet"]["childFolder"],
        "files": result["packet"]["files"],
        "mutationCount": result["packet"]["mutationCount"],
        "alreadySatisfied": result["packet"]["alreadySatisfied"],
    }, indent=2))
    return int(result["returnCode"])


def main(argv: list[str] | None = None) -> int:
    return _cli(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
