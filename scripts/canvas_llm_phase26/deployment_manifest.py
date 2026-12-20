from __future__ import annotations

from typing import Any

from scripts.canvas_llm_phase3 import assignment_policy as policy


def build_deployment_manifest(week_code: str, production_packet: dict[str, Any], subject_workspaces: list[dict[str, Any]]) -> dict[str, Any]:
    operations: list[dict[str, Any]] = []
    policy_operations: list[dict[str, Any]] = []
    for assignment in production_packet.get("assignments", []) or []:
        title = assignment.get("title") or ""
        group = assignment.get("group") or assignment.get("assignment_group")
        kind = policy.classify_assignment(title=title, group=group)
        if not policy.auto_prepare_allowed(
            kind,
            course=assignment.get("course_id"),
            group=group,
            proposed={
                "course": assignment.get("course_id"),
                "kind": kind,
                "title": title,
                "assignment_group": group,
            },
        ):
            policy_operations.append({
                "type": "assignment",
                "title": title,
                "subject": assignment.get("subject"),
                "status": "omitted",
                "reason": "assignment-policy",
            })
    for subject in subject_workspaces:
        status = "ready"
        reason = ""
        if subject.get("readinessState") == "Blocked":
            status = "blocked"
            reason = "blocked-resource"
        elif subject.get("readinessState") == "Needs Review":
            status = "needs-review"
            reason = "unresolved-resource"
        elif subject.get("approvalState") != "Approved":
            status = "needs-review"
            reason = "approval-pending"
        operations.append({"type": "page", "subject": subject["title"], "status": status, "reason": reason})
        if subject.get("assignmentPolicy", "enabled") == "disabled":
            operations.append({"type": "assignment", "subject": subject["title"], "status": "omitted", "reason": "assignment-disabled"})
        elif subject.get("readinessState") == "Blocked":
            operations.append({"type": "assignment", "subject": subject["title"], "status": "blocked", "reason": "blocked-resource"})
        else:
            operations.append({"type": "assignment", "subject": subject["title"], "status": "ready", "reason": ""})
    return {
        "weekCode": week_code,
        "mode": "preview-only",
        "operations": operations,
        "packetId": production_packet.get("packetId"),
        "policyOperations": policy_operations,
    }

