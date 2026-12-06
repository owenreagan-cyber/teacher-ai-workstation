#!/usr/bin/env python3
"""NS3-L owner-key, trust-anchor, and activation-readiness tests.

These tests never issue a production authorization and never contact Canvas.
They verify the pinned Ed25519 trust anchor, the owner-key posture when the
private key is present on the owner machine, and that the build still refuses
live writes.

In CI the owner private key is intentionally absent. The suite then verifies the
public pin and activation barriers and records the private-key checks as
``NOT RUN`` rather than pretending they passed.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.newsletter_studio.publishing import (  # noqa: E402
    production_release,
    release_authority,
    transport,
)

CONFIG_PATH = REPO_ROOT / "config" / "curriculum" / "canvas" / "production-release-authorization.json"
PUBLIC_KEY_REL = Path("config/curriculum/canvas/production-release-authorization-public-key.pem")
FAILURES: list[str] = []
NOT_RUN: list[str] = []


def ok(condition: bool, message: str) -> None:
    # Raise immediately so a developer running pytest also fails closed; the
    # custom main() catches and records the failure for the full report.
    if not condition:
        raise AssertionError(message)


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True)


def _openssl() -> str | None:
    return release_authority._openssl()


def test_pinned_trust_anchor() -> None:
    public = REPO_ROOT / PUBLIC_KEY_REL
    ok(public.exists(), "pinned production release public key is missing")
    if not public.exists():
        return
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    pem = public.read_text(encoding="utf-8")
    key_id = release_authority._public_key_id(pem)
    ok(config.get("algorithm") == "ed25519", "config algorithm is not ed25519")
    ok(config.get("activation", {}).get("publicKeyInstalled") is True, "config does not record the installed public key")
    ok(config.get("activation", {}).get("buildSupportsLiveWrites") is False, "config does not keep live writes disabled")
    ok(config.get("activation", {}).get("ownerAuthorizationIssued") is False, "config must not claim an owner authorization")
    ok(config.get("trustAnchor", {}).get("keyId") == key_id, "config keyId does not match the pinned public key")
    ok(config.get("trustAnchor", {}).get("privateKeyMode") == "0600", "documented private-key mode is not 0600")
    mode = stat.S_IMODE(public.stat().st_mode)
    ok(mode & 0o022 == 0, f"pinned public key is group/world writable: {oct(mode)}")
    if _openssl():
        result = subprocess.run([_openssl(), "pkey", "-pubin", "-in", str(public), "-noout"], capture_output=True, text=True)
        ok(result.returncode == 0, "pinned public key is not a valid public key")
    else:
        NOT_RUN.append("openssl public-key parse")
    tracked = _git("ls-files", "--error-unmatch", str(PUBLIC_KEY_REL))
    ok(tracked.returncode == 0, "pinned public key is not tracked by git")


def test_no_private_key_is_tracked() -> None:
    tracked = _git("ls-files")
    ok(tracked.returncode == 0, "could not read the git index")
    names = tracked.stdout.splitlines()
    leaked = [
        name for name in names
        if "release-authorization-private" in name or (name.endswith(".pem") and "private" in name)
    ]
    ok(not leaked, f"private key material is tracked: {leaked}")
    content_scan = _git("grep", "-I", "-l", "-E", "-e", "-----BEGIN [A-Z ]*PRIVATE KEY-----")
    ok(content_scan.returncode in (0, 1), f"private-key content scan failed: {content_scan.stderr.strip()}")
    known_detection_files = {"bin/chief-of-staff", "setup/98-final-audit.sh"}
    offenders = sorted(set(content_scan.stdout.splitlines()) - known_detection_files)
    ok(not offenders, f"tracked files contain a private-key PEM block: {offenders}")
    private = release_authority.PRIVATE_KEY_PATH.resolve()
    ok(str(private).startswith(str(REPO_ROOT.resolve()) + os.sep) is False, "default private-key path points inside the repository")


def test_activation_barriers_remain_closed() -> None:
    ok(transport.BUILD_SUPPORTS_LIVE_WRITES is False, "BUILD_SUPPORTS_LIVE_WRITES is not False")
    ok(production_release.is_trusted_live_writer(object()) is False, "an arbitrary object is treated as a trusted live writer")
    status = release_authority.authority_status()
    ok(status["liveWritesEnabled"] is False, "authority status reports live writes enabled")
    ok(status["buildSupportsLiveWrites"] is False, "authority status reports an activated build")
    ok(status["publicKeyInstalled"] is True, "authority status does not see the pinned public key")
    ok(status["mode"] == "PRODUCTION-CAPABLE / NOT ACTIVATED", "authority mode is not the non-activated mode")
    ok(status["liveReleaseAuthorized"] is False, "authority status claims a live release is authorized")
    ok("LIVE RELEASE NOT AUTHORIZED" in status["displayStatus"], "authority display status does not say live release is unauthorized")
    if release_authority.PRIVATE_KEY_PATH.exists():
        ok(status["privateKeyMatchesPin"] is True, "installed private key does not match the pinned public key")
        ok(status["privateKeyReady"] is True, "installed private key is not reported ready")
    else:
        ok(status["privateKeyMatchesPin"] is None, "missing private key should not claim a pin match")
    try:
        transport.build_transport(mode="production")
        ok(False, "production transport was constructed in a disabled build")
    except transport.LiveTransportUnavailable as exc:
        ok(exc.code == "LIVE_WRITES_DISABLED", f"production transport refusal code: {exc.code}")
    try:
        production_release.TrustedLivePageBodyWriter(object())
        ok(False, "trusted live writer was constructed in a disabled build")
    except transport.LiveTransportUnavailable as exc:
        ok(exc.code == "LIVE_WRITES_DISABLED", f"trusted writer refusal code: {exc.code}")


def test_owner_private_key_posture_when_present() -> None:
    private = release_authority.PRIVATE_KEY_PATH
    public = REPO_ROOT / PUBLIC_KEY_REL
    if not private.exists():
        NOT_RUN.append("owner private-key permissions and key-match self-test (private key not installed)")
        return
    mode = stat.S_IMODE(private.stat().st_mode)
    ok(mode == 0o600, f"owner private key mode is {oct(mode)}, expected 0o600")
    parent_mode = stat.S_IMODE(private.parent.stat().st_mode)
    ok(parent_mode == 0o700, f"owner private-key directory mode is {oct(parent_mode)}, expected 0o700")
    ok(private.stat().st_uid == os.getuid(), "owner private key is owned by another user")
    if not public.exists():
        ok(False, "cannot verify the private key without the pinned public key")
        return
    data = b"ns3-l key-match self-test, not a release authorization"
    signature = release_authority._sign(data, private)
    ok(release_authority._verify(data, signature, public) == [], "owner private key does not match the pinned public key")
    ok(bool(release_authority._verify(data + b"-changed", signature, public)), "modified self-test payload was accepted")
    ok(bool(release_authority._verify(data, "not-base64!!", public)), "malformed signature was accepted")
    with tempfile.TemporaryDirectory(prefix="ns3l-other-key-") as tmp:
        other_private = Path(tmp) / "private.pem"
        other_public = Path(tmp) / "public.pem"
        release_authority.generate_keypair(other_private, other_public)
        ok(bool(release_authority._verify(data, signature, other_public)), "signature verified with an unrelated public key")


def test_keygen_refuses_overwrite() -> None:
    if not _openssl():
        NOT_RUN.append("keygen overwrite test (openssl unavailable)")
        return
    with tempfile.TemporaryDirectory(prefix="ns3l-overwrite-") as tmp:
        private = Path(tmp) / "private.pem"
        public = Path(tmp) / "public.pem"
        release_authority.generate_keypair(private, public)
        for label, first, second in (
            ("private", private, public),
            ("public", Path(tmp) / "other-private.pem", public),
        ):
            try:
                release_authority.generate_keypair(first, second)
                ok(False, f"keygen overwrote an existing {label} key")
            except release_authority.ReleaseAuthorityError as exc:
                ok(exc.code == "KEY_EXISTS", f"keygen overwrite refusal code: {exc.code}")


def test_unsigned_record_fails_against_real_pin() -> None:
    public = REPO_ROOT / PUBLIC_KEY_REL
    if not public.exists() or not _openssl():
        NOT_RUN.append("unsigned-record rejection (pin or openssl unavailable)")
        return
    forged = {
        "schemaVersion": 1,
        "authorizationId": "rel-auth-" + "0" * 32,
        "candidateId": "synthetic-not-a-release",
        "signatureAlgorithm": "ed25519",
        "keyId": release_authority._public_key_id(public.read_text(encoding="utf-8")),
        "issuer": release_authority.ISSUER,
        "signature": "AAAA",
    }
    reasons = release_authority.verify_authorization_signature(forged, public_key_path=public)
    ok(bool(reasons), "an unsigned forged authorization verified against the real pinned key")


def test_environment_cannot_activate_the_build() -> None:
    old = {key: os.environ.get(key) for key in ("BUILD_SUPPORTS_LIVE_WRITES", "NEWSLETTER_STUDIO_LIVE_WRITES", "CANVAS_LIVE_WRITES")}
    try:
        for key in old:
            os.environ[key] = "1"
        ok(transport.BUILD_SUPPORTS_LIVE_WRITES is False, "environment variable changed the compiled build flag")
        status = release_authority.authority_status()
        ok(status["liveWritesEnabled"] is False and status["buildSupportsLiveWrites"] is False, "environment variable activated the authority status")
        try:
            transport.build_transport(mode="production")
            ok(False, "environment variable constructed a production transport")
        except transport.LiveTransportUnavailable as exc:
            ok(exc.code == "LIVE_WRITES_DISABLED", f"environment production transport code: {exc.code}")
        try:
            production_release.TrustedLivePageBodyWriter(object())
            ok(False, "environment variable constructed a trusted live writer")
        except transport.LiveTransportUnavailable as exc:
            ok(exc.code == "LIVE_WRITES_DISABLED", f"environment trusted writer code: {exc.code}")
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_ordinary_application_cannot_reach_the_executor() -> None:
    roots = [REPO_ROOT / name for name in ("apps", "scripts", "bin", "tools", "cos", "setup", ".github")]
    allowed_files = {
        REPO_ROOT / "scripts" / "newsletter_studio" / "publishing" / "production_release.py",
        REPO_ROOT / "tests" / "newsletter_studio" / "test_ns3k.py",
        REPO_ROOT / "tests" / "newsletter_studio" / "test_ns3l.py",
    }
    suffixes = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".html", ".sh", ".json"}
    symbols = ("execute_page_body_release", "TrustedLivePageBodyWriter", "build_trusted_live_writer")
    offenders = []
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path in allowed_files or path.suffix not in suffixes:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if any(symbol in text for symbol in symbols):
                offenders.append(str(path.relative_to(REPO_ROOT)))
    ok(not offenders, f"ordinary application code references the production executor: {offenders}")


def test_activated_build_still_rejects_noncanonical_client() -> None:
    from scripts.canvas_llm_deploy.client import LiveDeployClient

    class SubclassFake(LiveDeployClient):
        def __init__(self) -> None:  # bypass credential loading
            pass
        def get_page(self, course_id, page_ref):
            return {}
        def update_page(self, course_id, page_ref, *, body, published=True, front_page=False):
            return {}

    old = transport.BUILD_SUPPORTS_LIVE_WRITES
    transport.BUILD_SUPPORTS_LIVE_WRITES = True
    try:
        for client, label in ((object(), "arbitrary object"), (SubclassFake(), "LiveDeployClient subclass")):
            try:
                production_release.build_trusted_live_writer(client)
                ok(False, f"a {label} was accepted in an activated build")
            except transport.OperationNotAuthorized:
                ok(True, f"activated build rejects a {label}")
        try:
            production_release.TrustedLivePageBodyWriter(object())
            ok(False, "the private construction token was bypassed")
        except transport.OperationNotAuthorized:
            ok(True, "activated build requires the module construction token")
        forged = object.__new__(production_release.TrustedLivePageBodyWriter)
        forged._client = object()
        ok(production_release.is_trusted_live_writer(forged) is False, "an object.__new__ writer bypassed the trusted registry")
        real = object.__new__(LiveDeployClient)
        writer = production_release.build_trusted_live_writer(real)
        ok(production_release.is_trusted_live_writer(writer) is True, "the canonical live client was not accepted")
    finally:
        transport.BUILD_SUPPORTS_LIVE_WRITES = old


def test_missing_keys_are_reported() -> None:
    with tempfile.TemporaryDirectory(prefix="ns3l-missing-") as tmp:
        missing_public = Path(tmp) / "missing-public.pem"
        missing_private = Path(tmp) / "missing-private.pem"
        status = release_authority.authority_status(public_key_path=missing_public, private_key_path=missing_private)
        ok(status["publicKeyInstalled"] is False, "missing public key is reported as installed")
        ok(status["privateKeyReady"] is False, "missing private key is reported as ready")
        joined = " ".join(status["blockers"])
        ok("public key is not installed" in joined, "missing public-key blocker is absent")
        ok("private key is not installed" in joined, "missing private-key blocker is absent")


def test_wrong_and_corrupted_keys_fail_closed() -> None:
    if not _openssl():
        NOT_RUN.append("wrong/corrupted key tests (openssl unavailable)")
        return
    public = REPO_ROOT / PUBLIC_KEY_REL
    if not public.exists():
        NOT_RUN.append("wrong-key rejection against the real pin (pin unavailable)")
        return
    with tempfile.TemporaryDirectory(prefix="ns3l-wrong-key-") as tmp:
        other_private = Path(tmp) / "other-private.pem"
        other_public = Path(tmp) / "other-public.pem"
        release_authority.generate_keypair(other_private, other_public)
        data = b"ns3-l wrong-key self-test"
        signature = release_authority._sign(data, other_private)
        ok(bool(release_authority._verify(data, signature, public)), "a signature from another key verified against the real pin")

        corrupted = Path(tmp) / "corrupted.pem"
        corrupted.write_text("not a key\n", encoding="utf-8")
        os.chmod(corrupted, 0o600)
        try:
            release_authority._sign(data, corrupted)
            ok(False, "corrupted private key signed successfully")
        except release_authority.ReleaseAuthorityError as exc:
            ok(exc.code == "SIGNING_FAILED", f"corrupted key failure code: {exc.code}")


def test_no_production_authorization_exists() -> None:
    tracked = _git("ls-files", "--", "*rel-auth-*")
    ok(not tracked.stdout.strip(), f"a signed authorization record is tracked: {tracked.stdout.splitlines()}")
    # Use the repository's default owner state root, not a temp home another
    # test may have installed in this process. Under pytest both test modules
    # share imports, so release_authority.AUTHORITY_ROOT can be test-scoped.
    root = REPO_ROOT / ".local" / "newsletter-studio" / "publishing" / "release-authority"
    if not root.exists():
        return
    issued = list(root.glob("rel-auth-*.json"))
    consumed = list((root / "consumed").glob("rel-auth-*.json")) if (root / "consumed").exists() else []
    ok(not issued and not consumed, f"a production authorization record exists locally: {issued + consumed}")


def main() -> int:
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_") and callable(value)]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            import traceback

            FAILURES.append(f"{test.__name__} raised {type(exc).__name__}: {exc}")
            traceback.print_exc()
    for item in NOT_RUN:
        print(f"NOT RUN: {item}")
    if FAILURES:
        print(f"FAIL {len(FAILURES)} issue(s):")
        for item in FAILURES:
            print(f"  - {item}")
        return 1
    print(f"PASS {len(tests)} NS3-L trust-anchor and activation tests ({len(NOT_RUN)} NOT RUN)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
