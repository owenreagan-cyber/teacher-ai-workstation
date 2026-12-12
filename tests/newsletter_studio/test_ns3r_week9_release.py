"""NS3-R Front Page and 37-operation Week 9 fake release tests."""
from __future__ import annotations

import copy, hashlib, json, sys, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from scripts.newsletter_studio.publishing import week9_release as w9  # noqa: E402

ROOT = REPO / ".local/ns3r"
PACKAGE_PATH = ROOT / "week9-package.json"
PREFLIGHT_PATH = ROOT / "ns3q/preflight.json"
PACKAGE = json.loads(PACKAGE_PATH.read_text()) if PACKAGE_PATH.exists() else {}
PREFLIGHT = json.loads(PREFLIGHT_PATH.read_text()) if PREFLIGHT_PATH.exists() else {}
BUILD = ROOT / "ns3q/build"
ASSETS = ROOT / "newsletter-r8/assets"
SIM = ROOT / "newsletter-r8/newsletter.simulated.html"
NOW = datetime(2026, 12, 12, 6, 0, tzinfo=timezone.utc)
ORDER = {w9.PAGE_BODY_UPDATE: 0, w9.COURSE_FOLDER_CREATE: 1, w9.COURSE_FILE_UPLOAD: 2,
         w9.ASSIGNMENT_CREATE: 3, w9.ANNOUNCEMENT_CREATE: 4, w9.ANNOUNCEMENT_SCHEDULE: 5,
         w9.FRONT_PAGE_SELECTION: 6}


def sha(t): return hashlib.sha256(t.encode()).hexdigest()
def sha_b(b): return hashlib.sha256(b).hexdigest()
def sha_p(p): return sha(json.dumps(p, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def payload_for(d):
    s, t = d["scope"], d["target"]
    if s == w9.PAGE_BODY_UPDATE:
        return SIM.read_text() if d["descriptorId"] == "page:Homeroom" else (BUILD / f"pages/{d['descriptorId'].split(':',1)[1]}.html").read_text()
    if s == w9.COURSE_FILE_UPLOAD:
        return (ASSETS / t["filename"]).read_bytes()
    if s == w9.ASSIGNMENT_CREATE:
        return {"settings": t["settings"], "descriptionHtml": t["descriptionHtml"]}
    if s == w9.ANNOUNCEMENT_CREATE:
        return t["messageHtml"]
    return {}


def ph(p):
    return sha(p) if isinstance(p, str) else sha_b(p) if isinstance(p, bytes) else sha_p(p)


@unittest.skipUnless(PACKAGE_PATH.exists() and PREFLIGHT_PATH.exists(), "NS3-R local package is not present")
class NS3RFrontPageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.auth = w9.Week9TestAuthority(state_root=Path(self.tmp.name) / "state", key=b"ns3r-test", clock=lambda: NOW)
        self.service = w9.Week9FakeCanvas(preflight=PREFLIGHT, now=NOW)
        self.release = w9.Week9Release(package=PACKAGE, authority=self.auth, service=self.service,
                                      audit_path=Path(self.tmp.name) / "audit.jsonl")
        self.descriptors = {d["descriptorId"]: d for d in PACKAGE["descriptors"]}

    def tearDown(self):
        self.tmp.cleanup()

    def custom(self, descriptor):
        pkg = copy.deepcopy(PACKAGE)
        pkg["descriptors"] = [descriptor]
        pkg["packageId"] = sha_p({k: v for k, v in pkg.items() if k != "packageId"})
        return pkg, w9.Week9Release(package=pkg, authority=self.auth, service=self.service,
                                    audit_path=Path(self.tmp.name) / "audit-custom.jsonl")

    def run_custom(self, descriptor, payload=None):
        payload = payload_for(descriptor) if payload is None else payload
        pkg, release = self.custom(descriptor)
        auth = self.auth.issue(packageId=pkg["packageId"], descriptor=descriptor, payloadSha256=ph(payload),
                               beforeSha256=descriptor.get("beforeSha256") or descriptor["target"].get("beforeSha256"))
        return release, auth, payload

    def test_full_37_operation_sequence(self):
        receipts = []
        for d in sorted(PACKAGE["descriptors"], key=lambda x: (ORDER[x["scope"]], PACKAGE["descriptors"].index(x))):
            p = payload_for(d)
            a = self.auth.issue(packageId=PACKAGE["packageId"], descriptor=d, payloadSha256=ph(p),
                                beforeSha256=d.get("beforeSha256") or d["target"].get("beforeSha256"),
                                scheduleUtc=d["target"].get("scheduleUtc"))
            receipts.append(self.release.execute(a, p))
        self.assertEqual(len(receipts), 43)
        self.assertTrue(all(r["status"] == "SIMULATED VERIFIED" for r in receipts))
        self.assertEqual(self.service.write_counts[w9.FRONT_PAGE_SELECTION], 5)
        self.assertEqual(self.service.write_counts[w9.COURSE_FILE_UPLOAD], 5)
        self.assertEqual(self.service.write_counts[w9.COURSE_FOLDER_CREATE], 2)
        self.assertEqual(self.service.write_counts[w9.ANNOUNCEMENT_SCHEDULE], 9)
        self.assertEqual(self.service.write_counts[w9.ANNOUNCEMENT_CREATE], 9)

    def test_wrong_previous_front_page_rejected(self):
        d = copy.deepcopy(self.descriptors["frontpage:Math"])
        d["target"]["currentFrontPageId"] = "798999"
        d["beforeSha256"] = sha("798999")
        release, auth, payload = self.run_custom(d)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_BEFORE_STATE")

    def test_wrong_front_page_target_rejected(self):
        d = copy.deepcopy(self.descriptors["frontpage:Math"])
        d["target"]["pageId"] = "798081"
        release, auth, payload = self.run_custom(d)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertIn(ctx.exception.code, ("PAGE_MISMATCH", "PAGE_NOT_FOUND"))

    def test_wrong_front_page_course_rejected(self):
        d = copy.deepcopy(self.descriptors["frontpage:Math"])
        d["courseId"] = 26429
        release, auth, payload = self.run_custom(d)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertIn(ctx.exception.code, ("PAGE_NOT_FOUND", "PAGE_MISMATCH"))

    def test_front_page_under_page_scope_rejected(self):
        d = copy.deepcopy(self.descriptors["frontpage:Math"])
        d["operation"] = "UPDATE_PAGE_BODY"
        with self.assertRaises(w9.Week9Error) as ctx:
            self.run_custom(d)
        self.assertEqual(ctx.exception.code, "WRONG_OPERATION_SCOPE")

    def test_front_page_restore(self):
        # select Math Q2W9, then restore Q2W8
        d = self.descriptors["frontpage:Math"]
        p = {}
        a = self.auth.issue(packageId=PACKAGE["packageId"], descriptor=d, payloadSha256=sha_p(p), beforeSha256=d["beforeSha256"])
        self.release.execute(a, p)
        restore = {"descriptorId": "frontpage:restore:Math", "scope": w9.FRONT_PAGE_RESTORE, "operation": "RESTORE_FRONT_PAGE",
                   "courseId": 26404, "target": {"previousPageId": "798081", "previousPageSlug": "q2w8-december-7-11-2026",
                   "previousPageTitle": "Q2W8 - December 7–11, 2026", "currentFrontPageId": "798083"},
                   "payloadSha256": sha_p({}), "beforeSha256": sha("798083")}
        pkg, release = self.custom(restore)
        a2 = self.auth.issue(packageId=pkg["packageId"], descriptor=restore, payloadSha256=sha_p({}), beforeSha256=restore["beforeSha256"])
        result = release.execute(a2, {})
        self.assertEqual(result["status"], "SIMULATED VERIFIED")
        self.assertEqual(self.service.front_page(26404).page_id, "798081")

    def test_front_page_restore_wrong_current_rejected(self):
        d = self.descriptors["frontpage:Math"]
        a = self.auth.issue(packageId=PACKAGE["packageId"], descriptor=d, payloadSha256=sha_p({}), beforeSha256=d["beforeSha256"])
        self.release.execute(a, {})
        restore = {"descriptorId": "frontpage:restore:bad", "scope": w9.FRONT_PAGE_RESTORE, "operation": "RESTORE_FRONT_PAGE",
                   "courseId": 26404, "target": {"previousPageId": "798081", "previousPageSlug": "q2w8-december-7-11-2026",
                   "previousPageTitle": "Q2W8 - December 7–11, 2026", "currentFrontPageId": "798081"},
                   "payloadSha256": sha_p({}), "beforeSha256": sha("798081")}
        release, auth, payload = self.run_custom(restore)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "FRONT_PAGE_BEFORE_STATE")

    def test_restore_under_selection_scope_rejected(self):
        d = copy.deepcopy(self.descriptors["frontpage:Math"])
        d["operation"] = "RESTORE_FRONT_PAGE"
        with self.assertRaises(w9.Week9Error) as ctx:
            self.run_custom(d)
        self.assertEqual(ctx.exception.code, "WRONG_OPERATION_SCOPE")

    def test_folder_outside_approved_path_rejected(self):
        d = copy.deepcopy(self.descriptors["folder:q2w9-newsletter"])
        d["target"]["folderPath"] = "Course Files / Unapproved"
        release, auth, payload = self.run_custom(d)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "FOLDER_NOT_APPROVED")

    def test_front_page_selection_preserves_body_and_title(self):
        d = self.descriptors["frontpage:Math"]
        before = self.service.pages[(26404, "798083")]
        body, title = before.body, before.title
        a = self.auth.issue(packageId=PACKAGE["packageId"], descriptor=d, payloadSha256=sha_p({}), beforeSha256=d["beforeSha256"])
        self.release.execute(a, {})
        after = self.service.pages[(26404, "798083")]
        self.assertEqual((after.body, after.title), (body, title))
        self.assertEqual(len([p for p in self.service.pages.values() if p.course_id == 26404 and p.front_page]), 1)

    def test_restore_wrong_identity_rejected(self):
        d = self.descriptors["frontpage:Math"]
        a = self.auth.issue(packageId=PACKAGE["packageId"], descriptor=d, payloadSha256=sha_p({}), beforeSha256=d["beforeSha256"])
        self.release.execute(a, {})
        restore = {"descriptorId": "frontpage:restore:identity", "scope": w9.FRONT_PAGE_RESTORE, "operation": "RESTORE_FRONT_PAGE",
                   "courseId": 26404, "target": {"previousPageId": "798081", "previousPageSlug": "wrong-slug",
                   "previousPageTitle": "Q2W8 - December 7–11, 2026", "currentFrontPageId": "798083"},
                   "payloadSha256": sha_p({}), "beforeSha256": sha("798083")}
        release, auth, payload = self.run_custom(restore)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "PAGE_MISMATCH")

    def test_folder_child_requires_parent(self):
        d = self.descriptors["folder:spirit-week"]
        release, auth, payload = self.run_custom(d)
        with self.assertRaises(w9.Week9Error) as ctx:
            release.execute(auth, payload)
        self.assertEqual(ctx.exception.code, "PARENT_FOLDER_MISSING")

    def test_schedule_resolves_created_title(self):
        create = self.descriptors["announcement:create:Homeroom:weekly:5"]
        p = payload_for(create)
        a = self.auth.issue(packageId=PACKAGE["packageId"], descriptor=create, payloadSha256=ph(p))
        self.release.execute(a, p)
        sched = self.descriptors["announcement:schedule:Homeroom:weekly:5"]
        a2 = self.auth.issue(packageId=PACKAGE["packageId"], descriptor=sched, payloadSha256=sha_p({}), scheduleUtc="2026-12-12T13:00:00Z")
        self.release.execute(a2, {})
        a3 = [x for x in self.service.announcements.values() if x.title == "Class 4-A — Week of December 14–18"][0]
        self.assertEqual(a3.delayed_post_at, "2026-12-12T13:00:00Z")


if __name__ == "__main__":
    unittest.main(verbosity=2)
