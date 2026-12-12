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
            {"folderPath": PARENT_PATH}, None, sha_payload({"folder": "top"}),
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


def preflight(
    canvas: live.Week9LiveCanvas,
    artifact: str,
    *,
    assets: dict[str, Path],
    replay_status: dict[str, Any] | None = None,
    source_revision_label: str | None = None,
) -> dict[str, Any]:
    """Read-only inspection; no authorization and no writes."""
    folders = canvas.list_folders(COURSE)
    files = canvas.list_files(COURSE)
    reasons: list[str] = []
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
    if activation_ok and assets_ok and replay_ok:
        verdict = WARN if not replay.get("writePathProven") else PASS
    else:
        verdict = FAIL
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
        "parentFolderPresent": any(
            live.Week9LiveCanvas.normalize_folder_name(f.get("full_name")) == "Q2W9 Newsletter"
            for f in folders
        ),
        "childFolderPresent": any(
            live.Week9LiveCanvas.normalize_folder_name(f.get("full_name")) == "Q2W9 Newsletter/Spirit Week"
            for f in folders
        ),
        "publicKeyId": week9_artifact._pinned_key_id(),
        "replayAuthority": replay,
        "activation": {"certified": activation_ok, "reasons": activation_reasons},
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
) -> dict[str, Any]:
    """Execute the approved Stage A operations and independently verify them.

    Raises on any hard failure. A complete packet is written only after the
    folder readback and every download hash have been checked.
    """
    out = Path(out_dir) if out_dir else DEFAULT_OUT
    out.mkdir(parents=True, exist_ok=True)
    clock = clock or (lambda: datetime.now(timezone.utc))
    policy.assert_invariants()
    verified = policy.verify_asset_bytes(assets)
    assets_list = list(verified.items())
    ops = build_stage_a(verified)

    manifest = out / "release-manifest-a.json"
    atomic_write(manifest, {
        "week": "Q2W9", "stage": STAGE_A_STAGE, "courseId": COURSE,
        "artifactIdentity": artifact_identity,
        "sourceCommit": source_revision_label or source_revision(),
        "descriptors": [release.Week9LiveRelease.manifest_entry(op) for op in ops],
    })
    manifest_sha256 = hashlib.sha256(manifest.read_bytes()).hexdigest()
    release_scope = policy.stage_a_release_scope(
        release_manifest_sha256=manifest_sha256,
        artifact_identity=artifact_identity,
        descriptor_ids=[op.descriptorId for op in ops],
        now=now or clock(),
    )
    ledger = release.ReleaseLedger(
        out / "ledger-a", release_id="q2w9-assets",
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
    )

    receipts: list[dict[str, Any]] = []
    urls: dict[str, str] = {}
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
        url = str(record.get("url") or "")
        if not url:
            raise StageAExecutionError(
                f"no Canvas URL for {op.descriptorId}", code="STAGE_A_FILE_URL_MISSING",
            )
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
    parent = next(
        (f for f in folders
         if live.Week9LiveCanvas.normalize_folder_name(f.get("full_name")) == "Q2W9 Newsletter"),
        None,
    )
    child = next(
        (f for f in folders
         if live.Week9LiveCanvas.normalize_folder_name(f.get("full_name")) == "Q2W9 Newsletter/Spirit Week"),
        None,
    )
    if not parent or not child or not child.get("parent_folder_id"):
        raise StageAExecutionError(
            "folder readback is incomplete; refusing to write a completion packet",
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
    parser = argparse.ArgumentParser(description="NS3-V.1 Stage A live asset hosting")
    parser.add_argument("--stage", choices=("preflight", "assets"), default="preflight")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)
    out = Path(out_dir or args.out) if (out_dir or args.out) else DEFAULT_OUT
    out.mkdir(parents=True, exist_ok=True)
    asset_paths = assets if assets is not None else default_assets()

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
    report = preflight(canvas, artifact, assets=asset_paths)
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
        result = run_stage_a(canvas=canvas, artifact_identity=artifact, assets=asset_paths, out_dir=out)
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
