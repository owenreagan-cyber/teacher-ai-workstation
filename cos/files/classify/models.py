# Ported from Mac File Intelligence 0.2.6 (commit 2cf51e6): src/mfi/classification/models.py
# Changes: imports rewritten; curriculum names made generic; see cos/files/reader/__init__.py.
"""Classification data model. Scores are heuristic evidence weights, not calibrated probabilities."""
from __future__ import annotations

import dataclasses
from typing import Optional

CLASSIFIER_NAME = "rules"
CLASSIFIER_VERSION = "rules-0.2.6"

# The taxonomy (subjects, courses, categories, resource types, topics) is owner-editable TOML:
# see mfi/classification/taxonomy.py and mfi/data/taxonomy_default.toml.

# Document lifecycle labels inferred from names. They describe what a filename SAYS, not a
# verified state: "final" in a name is LABELED_FINAL, never approval. APPROVED is a human
# decision and is never produced by any classifier.
STATUSES = ("DRAFT", "LABELED_FINAL", "LABELED_REVISION", "ARCHIVED", "POSSIBLE_COPY")
FORBIDDEN_STATUSES = ("APPROVED",)

FIELDS = ("subject", "grade_course", "academic_year", "unit_chapter", "lesson", "topic", "resource_type",
          "resource_category", "status")


@dataclasses.dataclass
class Evidence:
    source: str      # filename | folder | title | heading | content | extension
    matched: str     # the keyword or pattern text that matched
    weight: float

    def as_dict(self):
        return {"source": self.source, "matched": self.matched, "weight": round(self.weight, 3)}


@dataclasses.dataclass
class FieldProposal:
    value: str
    confidence: float
    evidence: list[Evidence]

    def __post_init__(self):
        if self.value in FORBIDDEN_STATUSES:
            raise ValueError("classification may never produce APPROVED")
        if not self.evidence:
            raise ValueError("every proposed field requires supporting evidence")


@dataclasses.dataclass
class Classification:
    fields: dict[str, Optional[FieldProposal]]
    notes: list[str] = dataclasses.field(default_factory=list)
    ambiguities: list[str] = dataclasses.field(default_factory=list)   # fields left unassigned as ambiguous
    identifiers: list[str] = dataclasses.field(default_factory=list)   # explicit unit/lesson/... ids in the name
    publisher: Optional[str] = None
    # MFI 0.2.5: reasons a human should look before any later action, WITHOUT leaving a field empty
    # (e.g. the document's own heading names a different course than its folder)
    review: list[str] = dataclasses.field(default_factory=list)
    # MFI 0.2.5: what the document ALONE supports (no source-folder category, no family hint), so
    # reports can separate document evidence from inherited folder evidence. None = not computed.
    document_only: Optional[dict] = None
    # MFI 0.2.6: a combined level the document names ("Math 5/4"); never read as a single course unless the
    # owner's taxonomy maps it. None when the document names none.
    combined_level: Optional[str] = None
    # MFI 0.2.6: a short phrase from the document's OWN title or opening heading, usable as a descriptive name
    # component when the original file name says too little: {"value": str, "source": "title"|"heading"}.
    title_hint: Optional[dict] = None
    # MFI 0.2.6: how the proposed file name was built beyond the classified fields: "title" (a phrase from
    # the document's own title or heading), "kept_original" (the evidence was too weak for a descriptive
    # name, so the original name is kept) or None. Set by naming.make_proposal.
    name_basis: Optional[str] = None
    classifier: str = CLASSIFIER_NAME
    classifier_version: str = CLASSIFIER_VERSION

    def get(self, name: str) -> Optional[str]:
        f = self.fields.get(name)
        return f.value if f else None

    @property
    def is_classified(self) -> bool:
        return bool(self.fields.get("subject") or self.fields.get("resource_category"))

    @property
    def confidence(self) -> float:
        prim = [f.confidence for k in ("subject", "resource_category") if (f := self.fields.get(k))]
        return round(max(prim), 3) if prim else 0.0

    def evidence_dict(self) -> dict:
        out = {k: {"value": f.value, "confidence": round(f.confidence, 3),
                   "evidence": [e.as_dict() for e in f.evidence]}
               for k, f in self.fields.items() if f}
        if self.notes:
            out["_notes"] = self.notes
        if self.ambiguities:
            out["_ambiguous"] = self.ambiguities
        if self.review:
            out["_review"] = self.review
        if self.combined_level:
            out["_combined_level"] = self.combined_level
        if self.title_hint:
            out["_title_hint"] = self.title_hint
        if self.name_basis:
            out["_name_basis"] = self.name_basis
        if self.document_only is not None:
            out["_document_only"] = self.document_only
            out["_basis"] = self.basis()
        return out

    def basis(self) -> dict:
        """Per key field: 'document' when the document alone supports the same value,
        'source-assisted' when the value needs folder/source/family evidence (0.2.5)."""
        if self.document_only is None:
            return {}
        out = {}
        for k in ("subject", "grade_course", "resource_type", "resource_category"):
            v = self.get(k)
            if v:
                out[k] = "document" if self.document_only.get(k) == v else "source-assisted"
        return out


@dataclasses.dataclass
class Proposal:
    source_path: str
    proposed_filename: Optional[str]
    proposed_destination: Optional[str]
    action: str
    reason: str
    confidence: float
    approval_state: str
    classifier_version: str = CLASSIFIER_VERSION

    def __post_init__(self):
        if self.approval_state == "APPROVED":
            raise ValueError("proposals are never created APPROVED; approval is a human action")
