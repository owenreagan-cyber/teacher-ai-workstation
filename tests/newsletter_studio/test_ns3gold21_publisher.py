#!/usr/bin/env python3
"""NS3 GOLD 2.1 canonical publisher, quarantine and GOLD-report tests.

Proves that one publisher is canonical, the frozen legacy paths are explicitly
quarantined, a legacy authority cannot re-enter the weekly path, and the
operator-facing commands behave read-only by default.
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.newsletter_studio.test_ns3gold2_weekly import MATH, WeeklyBase  # noqa: E402
from scripts.newsletter_studio.publishing import (  # noqa: E402
    keychain_claims,
    legacy_paths,
    replay_authority,
    week9_artifact,
    week9_live_transport as live,
    weekly_plan,
    weekly_runner,
)
from scripts.newsletter_studio.publishing.models import PublishingError  # noqa: E402


def run_cli(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = weekly_runner.main(list(args))
    return code, out.getvalue(), err.getvalue()


class TestQuarantine(unittest.TestCase):
    def test_registry_classifies_canonical_and_quarantined(self) -> None:
        status = legacy_paths.status()
        self.assertEqual(status["verdict"], "PASS")
        canonical = {row["module"] for row in status["canonicalModules"]}
        self.assertIn("scripts/newsletter_studio/publishing/weekly_runner.py", canonical)
        self.assertIn("scripts/newsletter_studio/publishing/keychain_claims.py", canonical)
        quarantined = {row["module"] for row in status["quarantinedModules"]}
        self.assertIn("scripts/newsletter_studio/publishing/replay_authority.py", quarantined)
        self.assertTrue(all(not row["productionPublishingEntrypoint"] for row in status["quarantinedModules"]))
        self.assertEqual(status["canonicalLegacyCallSites"], 0)

    def test_legacy_authority_is_refused_by_the_canonical_publisher(self) -> None:
        with self.assertRaises(PublishingError) as ctx:
            legacy_paths.assert_canonical_authority(replay_authority.KeychainReplayAuthority())
        self.assertEqual(ctx.exception.code, "LEGACY_AUTHORITY_REFUSED")
        legacy_paths.assert_canonical_authority(keychain_claims.KeychainClaimAuthority())

    def test_every_quarantined_module_is_a_covered_component(self) -> None:
        covered = set(week9_artifact.COVERED_FILES)
        for row in legacy_paths.status()["quarantinedModules"]:
            self.assertIn(row["module"], covered, "a quarantined module must be a frozen covered component")

    def test_default_authority_is_the_prompt_free_channel(self) -> None:
        authority = keychain_claims.default_authority()
        self.assertIn(authority.kind, {"macos-keychain-attribute", "unavailable"})
        self.assertNotEqual(authority.kind, "macos-keychain")


class TestQ2W9StillCertified(unittest.TestCase):
    def test_historical_activation_is_preserved_and_fails_closed(self) -> None:
        record = json.loads(week9_artifact.ACTIVATION_PATH.read_text(encoding="utf-8"))
        self.assertEqual(record["releaseStage"], "assets")
        self.assertEqual(record["status"], "CERTIFIED")
        reasons = week9_artifact.verify_activation()
        self.assertTrue(reasons)
        self.assertTrue(any("does not match the certified artifact" in reason for reason in reasons))
        self.assertFalse(any("signature" in reason.lower() for reason in reasons))

    def test_covered_files_record_a_deliberate_runtime_change(self) -> None:
        hashes = week9_artifact.component_hashes()
        record = json.loads(week9_artifact.ACTIVATION_PATH.read_text(encoding="utf-8"))
        # The historical activation file was not overwritten; current runtime
        # component hashes differ so it fails closed until re-certification.
        self.assertTrue(set(record["componentSha256"]) <= set(hashes))
        self.assertNotEqual(hashes, record["componentSha256"])
        self.assertIn(
            "scripts/newsletter_studio/publishing/front_page_release.py", hashes,
        )


class TestCli(unittest.TestCase):
    def test_legacy_status_is_read_only(self) -> None:
        code, out, _ = run_cli("--week", "Q2W9", "--legacy-status")
        self.assertEqual(code, 0)
        self.assertIn("Canonical publisher", out)

    def test_gold_without_a_packet_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(weekly_runner, "WEEKLY_ROOT", Path(tmp)):
                code, _, err = run_cli("--week", "Q2W9", "--gold")
        self.assertEqual(code, 2)
        self.assertIn("no GOLD packet", err)

    def test_gold_reports_pending_production(self) -> None:
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            epoch = Path(tmp) / "q2w8" / "epoch-1"
            epoch.mkdir(parents=True)
            manifest = b'{"week":"Q2W8"}\n'
            (epoch / "execution-manifest.json").write_bytes(manifest)
            (epoch / "gold-packet.json").write_text(json.dumps({
                "verdict": "PASS", "mutationCount": 3, "alreadySatisfied": 0,
                "executionManifestSha256": hashlib.sha256(manifest).hexdigest(),
                "claimAuthorityKind": "macos-keychain-attribute",
                "claimAuthoritySecretReads": 0, "orchestratorCertified": True,
                "postWriteVerification": {"verdict": "PASS"},
                "timings": {"prepare": 0.01},
            }), encoding="utf-8")
            (epoch / "verification.json").write_text(json.dumps({"verdict": "PASS"}), encoding="utf-8")
            with mock.patch.object(weekly_runner, "WEEKLY_ROOT", Path(tmp)):
                code, out, _ = run_cli("--week", "Q2W8", "--gold")
        self.assertEqual(code, 0)
        self.assertIn("Engineering verdict: GOLD", out)
        self.assertIn("Production verdict: PENDING", out)

    def test_gold_packet_without_a_matching_execution_manifest_is_not_gold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            epoch = Path(tmp) / "q2w8" / "epoch-1"
            epoch.mkdir(parents=True)
            (epoch / "execution-manifest.json").write_bytes(b"different bytes")
            (epoch / "gold-packet.json").write_text(json.dumps({
                "verdict": "PASS", "executionManifestSha256": "0" * 64,
                "claimAuthorityKind": "macos-keychain-attribute",
            }), encoding="utf-8")
            with mock.patch.object(weekly_runner, "WEEKLY_ROOT", Path(tmp)):
                code, out, _ = run_cli("--week", "Q2W8", "--gold")
        self.assertEqual(code, 1)
        self.assertIn("NOT GOLD", out)
        self.assertIn("Execution manifest verified: False", out)

    def test_tampered_gold_packet_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            epoch = Path(tmp) / "q2w8" / "epoch-1"
            epoch.mkdir(parents=True)
            (epoch / "gold-packet.json").write_text("{not json", encoding="utf-8")
            with mock.patch.object(weekly_runner, "WEEKLY_ROOT", Path(tmp)):
                code, _, err = run_cli("--week", "Q2W8", "--gold")
        self.assertEqual(code, 2)
        self.assertIn("unreadable", err)

    def test_unknown_week_is_refused(self) -> None:
        code, _, err = run_cli("--week", "Q2W10", "--status")
        self.assertEqual(code, 2)
        self.assertIn("canonical", err)

    def test_status_reports_prompt_free_authority(self) -> None:
        code, out, _ = run_cli("--week", "Q2W8", "--status")
        self.assertEqual(code, 0)
        self.assertIn("macos-keychain-attribute", out)
        self.assertIn("secretReads=0", out)
        self.assertIn("pending certification", out)

    def test_status_json_is_machine_readable(self) -> None:
        code, out, _ = run_cli("--week", "Q2W8", "--status", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["claimAuthority"]["kind"], "macos-keychain-attribute")
        self.assertEqual(payload["legacyPaths"]["verdict"], "PASS")
        self.assertFalse(payload["assetHosting"]["liveUploadCertified"])

    def test_week_codes_come_from_the_canonical_calendar(self) -> None:
        self.assertIn("Q2W8", weekly_plan.week_codes())
        self.assertNotIn("Q2W10", weekly_plan.week_codes())

    def test_corrupt_local_ledger_does_not_retry_or_crash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "epoch-1"
            (out / "ledger").mkdir(parents=True)
            (out / "ledger" / "ledger.json").write_text("{corrupt", encoding="utf-8")
            run = weekly_runner.WeeklyRun(
                week="Q2W8", plan={}, plan_path=Path(tmp) / "plan.json", epoch=1,
                out_dir=out, manifest_path=Path(tmp) / "frozen.json", manifest={},
                operations=[], plan_meta={"blocked": []},
            )
            result = weekly_runner.reconcile_unknown(run)
        self.assertEqual(result["unknown"], [])
        self.assertIn("--verify", result["next"])


class TestInstrumentation(WeeklyBase):
    def test_publish_packet_reports_stage_and_capability_timing(self) -> None:
        descriptors = [self.page_entry(MATH)]
        self.activation_for(descriptors)
        result = self.publish(self.prepare(self.plan(descriptors)))
        packet = result["packet"]
        instrumentation = packet["instrumentation"]
        self.assertEqual(instrumentation["operationCount"], 1)
        self.assertEqual(instrumentation["capabilityIssuanceCount"], 1)
        self.assertGreaterEqual(instrumentation["capabilityIssuanceSeconds"], 0.0)
        self.assertEqual(instrumentation["secretReads"], 0)
        self.assertIn("postWriteVerification", packet["timings"])
        self.assertIn("overallSeconds", packet)
        self.assertEqual(instrumentation["operationTimings"][0]["descriptorId"], f"page:{MATH}")
        for key in ("prepare", "preflight", "backup", "execute"):
            self.assertIn(key, packet["timings"])


class TestTimezoneNormalization(WeeklyBase):
    def test_offsets_normalize_to_the_same_instant(self) -> None:
        self.assertTrue(live._same_instant("2026-12-15T08:00:00-05:00", "2026-12-15T13:00:00Z"))
        self.assertFalse(live._same_instant("2026-12-15T08:00:00-05:00", "2026-12-15T08:00:00Z"))

    def test_naive_schedule_is_refused_before_any_epoch_is_frozen(self) -> None:
        entry = self.announcement_entry(MATH, title="Naive", message="<p>x</p>",
                                        schedule="2026-12-15T08:00:00")
        self.activation_for([entry])
        with self.assertRaises(weekly_plan.WeekPlanError) as ctx:
            self.prepare(self.plan([entry]))
        self.assertIn("timezone-aware", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
