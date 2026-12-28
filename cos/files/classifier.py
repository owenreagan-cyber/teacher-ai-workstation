"""files.classify: secrets first, then personal records, then filing rules. Read-only and offline.

No model is called here. A file that holds a key or personal data is withheld before the rules see
it: its text is dropped and it is never proposed for a move. A file that was not read completely
(a picture, a scanned page, an unknown format) is never proposed either.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from cos.files.classify import naming, rules
from cos.files.classify import taxonomy as tx
from cos.files.classify.privacy import detect_sensitive_text
from cos.files.reader import base
from cos.files.reader.extract import extract
from cos.files.reader.limits import TAXONOMY_FILENAME, Limits, app_dir

SECRET_SIGNS = ("credential_label", "api_key_like")

PROPOSED = "PROPOSED"
NEEDS_REVIEW = "NEEDS_REVIEW"
PROTECTED = "PROTECTED_SECRET"
WITHHELD = "WITHHELD_PERSONAL"
UNREAD = "NOT_FULLY_READ"


def load_taxonomy(files_dir: Optional[str] = None) -> tx.Taxonomy:
    return tx.load(Path(files_dir or app_dir()) / TAXONOMY_FILENAME)


def classify_index(index: dict, *, limits: Limits = Limits(), taxonomy: Optional[tx.Taxonomy] = None,
                   beat: Callable[[], None] = lambda: None) -> list:
    """One record per indexed file. `text` stays in memory for the planner and is never stored."""
    taxonomy = taxonomy or load_taxonomy()
    records = []
    for item in index["files"]:
        beat()
        rec = {"root": item["root"], "path": item["path"], "rel": item["rel"], "name": item["name"],
               "sha256": item["sha256"], "state": NEEDS_REVIEW, "folder": None, "proposed_name": None,
               "reason": "", "evidence": "", "confidence": 0.0, "fields": {}, "text": ""}
        records.append(rec)
        result = extract(item["meta"], limits)
        secret = detect_sensitive_text(item["name"], result.title, result.text)
        reasons = list(result.sensitive_reasons or []) + [s for s in secret if s not in (result.sensitive_reasons or [])]
        if any(s in SECRET_SIGNS for s in reasons):
            rec.update(state=PROTECTED, reason="looks like it holds a password or key; left in place")
            continue
        if result.sensitive or reasons:
            rec.update(state=WITHHELD, reason="looks like it holds personal or student data; left in place")
            continue
        # no text at all (a scan, a picture-only page) is not "read": it is never classified by name alone
        complete = result.status == base.OK and result.inspection == base.INSPECTION_COMPLETE
        if not complete:
            rec.update(state=UNREAD, reason="not fully read (" + result.status.lower() + "), so not proposed")
            continue
        folder = item["rel"].rsplit("/", 1)[0] if "/" in item["rel"] else ""
        found = rules.classify(item["name"], folder, result.title, result.text, taxonomy=taxonomy)
        proposal = naming.make_proposal(found, item["path"], item["name"], taxonomy)
        rec.update(state=PROPOSED if proposal.approval_state == "PROPOSED" else NEEDS_REVIEW,
                   folder=proposal.proposed_destination, proposed_name=proposal.proposed_filename,
                   reason=proposal.reason, confidence=proposal.confidence,
                   evidence=", ".join(sorted({f"{k}={v.value}" for k, v in found.fields.items() if v})),
                   fields={k: v.value for k, v in found.fields.items() if v}, text=result.text or "")
    return records
