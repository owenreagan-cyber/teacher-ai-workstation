"""Index, classify, then propose moves. Read-only: the result is a list of requests for the engine.

A file is proposed only when every check agrees: the walk and the comparisons finished, the file
was read completely, the filing rules are confident, nothing is known to depend on it, linked files
(a worksheet and its key, say) all move together, and no name collides.
"""
from __future__ import annotations

import os
from typing import Callable, Optional

from cos.files import classifier
from cos.files.classify import taxonomy as tx
from cos.files.index import build_index
from cos.files.plan import collisions, dependencies, families
from cos.files.reader.limits import Limits, app_dir


def _row(n: int, rec: dict) -> dict:
    fields = rec["fields"]
    return {"id": n, "original_filename": rec["name"], "extension": os.path.splitext(rec["name"])[1].lower(),
            "sha256": rec["sha256"], "hash_status": "OK" if rec["sha256"] else "", "_text": rec["text"],
            "privacy_state": "CONTENT_WITHHELD" if rec["state"] in (classifier.PROTECTED, classifier.WITHHELD)
            else "CLEAR",
            **{k: fields.get(k) for k in ("subject", "grade_course", "unit_chapter", "lesson", "topic",
                                          "resource_type")}}


def plan_moves(records: list, *, complete: bool = True) -> tuple[list, list]:
    """(requests, held back). A held-back entry says why a confident proposal is not offered."""
    rows = [_row(n, r) for n, r in enumerate(records)]
    rels, info = families.relationships(rows)
    content_rels, content_info = families.content_relationships(rows, rels)
    rels = rels + content_rels
    complete = complete and info["pairwise_complete"] and content_info.get("pairwise_complete", True)
    named = dependencies.referenced_by_name(rows)

    wanted: dict = {}
    for n, rec in enumerate(records):
        if rec["state"] == classifier.PROPOSED and rec["folder"] and rec["proposed_name"]:
            folder = os.path.normpath(os.path.join(rec["root"], rec["folder"]))
            dst = os.path.normpath(os.path.join(folder, rec["proposed_name"]))
            # inside the root by name AND after following any link among the folders that exist
            inside = os.path.realpath(dst).startswith(os.path.realpath(rec["root"]) + os.sep)
            if os.path.dirname(dst) == folder and dst.startswith(rec["root"] + os.sep) and inside and dst != rec["path"]:
                wanted[n] = (folder, rec["proposed_name"])
    existing = {n: (os.path.dirname(r["path"]), r["name"]) for n, r in enumerate(records)}
    clashing = collisions.find(wanted, existing)

    why: dict = {}
    for n in wanted:
        rec = records[n]
        dst = os.path.join(*wanted[n])
        reasons = [dependencies.DESCRIPTIONS.get(d, d)
                   for d in dependencies.path_findings(rec["path"], rec["root"])]
        if not complete:
            reasons.append("could not verify: the folder was not read or compared completely")
        if n in named:
            reasons.append(dependencies.DESCRIPTIONS[dependencies.DEP_REFERENCED])
        if n in clashing or os.path.lexists(dst):
            reasons.append("another file has or would have that name")
        if reasons:
            why[n] = reasons
    for rel in rels:
        if rel["type"] not in families.LINK_TYPES and any(i in wanted for i in rel["file_ids"]):
            for i in rel["file_ids"]:
                why.setdefault(i, []).append(dependencies.DESCRIPTIONS[dependencies.DEP_DUPLICATE])
    # linked files stay together or all stay put; repeated because one held group can hold another
    groups = families.linked_groups(rels)
    changed = True
    while changed:
        changed = False
        for group in groups:
            members = list(group["file_ids"] if isinstance(group, dict) else group)
            together = (all(m in wanted and m not in why for m in members)
                        and len({wanted[m][0] for m in members}) == 1)
            if not together:
                for m in members:
                    if m in wanted and m not in why:
                        why[m] = [dependencies.DESCRIPTIONS[dependencies.DEP_LINKED_UNPLACED]]
                        changed = True

    requests = [{"src": records[n]["path"], "dst": os.path.join(*wanted[n]), "reason": records[n]["reason"][:300],
                 "evidence": records[n]["evidence"][:600]} for n in sorted(wanted) if n not in why]
    held = [{"path": records[n]["path"], "why": sorted(set(why[n]))} for n in sorted(why) if n in wanted]
    return requests, held


def run(roots, *, files_dir: Optional[str] = None, limits: Limits = Limits(max_scan_seconds=90), taxonomy: Optional[tx.Taxonomy] = None,
        beat: Callable[[], None] = lambda: None, gate=None,
        second_look: Optional[Callable] = None) -> dict:
    """`gate` makes the classifier wait (class hours, a call, memory). `second_look(records)` may add
    suggestions; it runs before the text is dropped."""
    if gate:
        gate.check()
        beat = gate.beat
    files_dir = files_dir or str(app_dir())
    index = build_index(list(roots), limits=limits, files_dir=files_dir, beat=beat)
    taxonomy = taxonomy or classifier.load_taxonomy(files_dir)
    records = classifier.classify_index(index, limits=limits, taxonomy=taxonomy, beat=beat)
    requests, held = plan_moves(records, complete=index["complete"])
    note = ""
    if second_look:
        try:
            second_look(records)
        except Exception as exc:  # noqa: BLE001 - suggestions are optional; the rules' result stands
            note = "no model suggestions: " + (str(exc)[:120] or type(exc).__name__)
    protected = index["protected"] + [{"path": r["path"], "why": "content"} for r in records
                                      if r["state"] == classifier.PROTECTED]
    for rec in records:
        rec.pop("text", None)
    return {"complete": index["complete"], "limits_reached": index["limits_reached"], "records": records, "note": note,
            "requests": requests, "held": held, "protected": protected, "skipped": index["skipped"],
            "hashed": index["hashed"], "reused": index["reused"]}
