"""Projects (Development HQ): a named place that missions can belong to. Storage only; no delete."""
from __future__ import annotations

import json
from typing import Any

from .repo_common import (
    Refusal,
    new_id,
    now_str,
    opt_str,
    page,
    repository_method,
    req_id,
    req_json,
    req_str,
)


def project_dict(row) -> dict[str, Any]:
    return {
        "project_id": row["project_id"],
        "name": row["name"],
        "description": row["description"],
        "root_ref": row["root_ref"],
        "repo_ref": row["repo_ref"],
        "status": row["status"],
        "metadata": json.loads(row["metadata_json"] or "{}"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class ProjectRepository:
    def __init__(self, db):
        self.db = db

    @repository_method
    def create_project(
        self,
        name: str,
        description: str = "",
        root_ref: str | None = None,
        repo_ref: str | None = None,
        metadata: dict | None = None,
    ) -> dict[str, Any]:
        name = req_str("name", name, max_len=200)
        description = req_str("description", description, max_len=16384, min_len=0)
        root_ref = opt_str("root_ref", root_ref, max_len=1024)
        repo_ref = opt_str("repo_ref", repo_ref, max_len=1024)
        metadata_json = req_json("metadata", metadata)
        project_id, now = new_id(), now_str()
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO projects(project_id, name, description, root_ref, repo_ref, status,
                       metadata_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)""",
                (project_id, name, description, root_ref, repo_ref, metadata_json, now, now),
            )
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        return {"ok": True, "project": project_dict(row)}

    @repository_method
    def get_project(self, project_id: str) -> dict[str, Any]:
        project_id = req_id("project_id", project_id)
        row = self.db.query_one("SELECT * FROM projects WHERE project_id = ?", (project_id,))
        if row is None:
            raise Refusal("project_not_found", "project not found")
        return {"ok": True, "project": project_dict(row)}

    @repository_method
    def list_projects(self, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        limit, offset = page(limit, offset)
        rows = self.db.query_all(
            "SELECT * FROM projects ORDER BY created_at DESC, project_id LIMIT ? OFFSET ?", (limit, offset)
        )
        total = self.db.query_one("SELECT COUNT(*) AS c FROM projects")["c"]
        return {"ok": True, "projects": [project_dict(r) for r in rows], "total": total, "limit": limit, "offset": offset}
