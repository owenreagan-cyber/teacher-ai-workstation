"""The agent registry: configurations, not processes (D-023). Storage only; no delete.

An agent row names a role, a provider and a model family (used for D-010 reviewer separation), and
bounds what it may do. Nothing here starts a process or calls a model.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from typing import Any

from .repo_common import (
    Refusal,
    enum,
    new_id,
    now_str,
    opt_str,
    page,
    repository_method,
    req_id,
    req_int,
    req_json,
    req_str,
    str_list,
)

AGENT_ROLES = frozenset({"coordinator", "implementer", "reviewer", "scanner", "general"})
AGENT_STATUSES = frozenset({"enabled", "disabled", "unavailable"})
DATA_CLASSES = frozenset({"public", "internal", "sensitive"})
_MODEL_FAMILY = re.compile(r"[a-z0-9._-]{1,64}")  # the database CHECK holds the same rule


def normalize_family(value: Any) -> str:
    """The canonical family id (NFKC, stripped, casefolded). Anything else is refused, never repaired."""
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value).strip().casefold()
        if _MODEL_FAMILY.fullmatch(text):
            return text
    raise Refusal("invalid_field", "model_family must be 1 to 64 characters from a-z, 0-9, '.', '_' and '-'")


def agent_dict(row) -> dict[str, Any]:
    return {
        "agent_id": row["agent_id"],
        "slug": row["slug"],
        "display_name": row["display_name"],
        "role": row["role"],
        "provider": row["provider"],
        "model": row["model"],
        "model_family": row["model_family"],
        "handler_kind": row["handler_kind"],
        "status": row["status"],
        "capabilities": json.loads(row["capabilities_json"]),
        "allowed_tools": json.loads(row["allowed_tools_json"]),
        "allowed_handlers": json.loads(row["allowed_handlers_json"]),
        "data_classes": json.loads(row["data_classes_json"]),
        "permission_ceiling": json.loads(row["permission_ceiling_json"]),
        "max_concurrency": row["max_concurrency"],
        "metadata": json.loads(row["metadata_json"]),
        "config_version": row["config_version"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class AgentRepository:
    def __init__(self, db):
        self.db = db

    @repository_method
    def create_agent(
        self,
        slug: str,
        display_name: str,
        role: str,
        provider: str,
        model: str,
        model_family: str,
        handler_kind: str | None = None,
        status: str = "enabled",
        capabilities: list | None = None,
        allowed_tools: list | None = None,
        allowed_handlers: list | None = None,
        data_classes: list | None = None,
        permission_ceiling: list | None = None,
        max_concurrency: int = 1,
        metadata: dict | None = None,
    ) -> dict[str, Any]:
        slug = req_str("slug", slug, max_len=64)
        display_name = req_str("display_name", display_name, max_len=120)
        role = enum("role", role, AGENT_ROLES)
        provider = req_str("provider", provider, max_len=120)
        model = req_str("model", model, max_len=200)
        model_family = normalize_family(model_family)
        handler_kind = opt_str("handler_kind", handler_kind, max_len=64)
        status = enum("status", status, AGENT_STATUSES)
        max_concurrency = req_int("max_concurrency", max_concurrency, lo=1, hi=16)
        columns = (
            req_json("capabilities", str_list("capabilities", capabilities), kind=list),
            req_json("allowed_tools", str_list("allowed_tools", allowed_tools), kind=list),
            req_json("allowed_handlers", str_list("allowed_handlers", allowed_handlers), kind=list),
            req_json(
                "data_classes",
                str_list("data_classes", data_classes, default=["public", "internal"], allowed=DATA_CLASSES),
                kind=list,
            ),
            req_json("permission_ceiling", str_list("permission_ceiling", permission_ceiling), kind=list),
            req_json("metadata", metadata),
        )
        agent_id, now = new_id(), now_str()
        with self.db.transaction() as conn:
            try:
                conn.execute(
                    """INSERT INTO agents(agent_id, slug, display_name, role, provider, model, model_family,
                           handler_kind, status, capabilities_json, allowed_tools_json, allowed_handlers_json,
                           data_classes_json, permission_ceiling_json, max_concurrency, metadata_json,
                           config_version, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                    (agent_id, slug, display_name, role, provider, model, model_family, handler_kind, status,
                     *columns[:5], max_concurrency, columns[5], now, now),
                )
            except sqlite3.IntegrityError as exc:
                if "agents.slug" in str(exc):
                    raise Refusal("agent_slug_taken", "an agent with that slug already exists") from None
                raise
            row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
        return {"ok": True, "agent": agent_dict(row)}

    @repository_method
    def get_agent(self, agent_id: str) -> dict[str, Any]:
        agent_id = req_id("agent_id", agent_id)
        row = self.db.query_one("SELECT * FROM agents WHERE agent_id = ?", (agent_id,))
        if row is None:
            raise Refusal("agent_not_found", "agent not found")
        return {"ok": True, "agent": agent_dict(row)}

    @repository_method
    def get_agent_by_slug(self, slug: str) -> dict[str, Any]:
        slug = req_str("slug", slug, max_len=64)
        row = self.db.query_one("SELECT * FROM agents WHERE slug = ?", (slug,))
        if row is None:
            raise Refusal("agent_not_found", "agent not found")
        return {"ok": True, "agent": agent_dict(row)}

    @repository_method
    def list_agents(self, status: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        limit, offset = page(limit, offset)
        if status is not None:
            status = enum("status", status, AGENT_STATUSES)
        rows = self.db.query_all(
            """SELECT * FROM agents WHERE (? IS NULL OR status = ?)
               ORDER BY slug LIMIT ? OFFSET ?""",
            (status, status, limit, offset),
        )
        return {"ok": True, "agents": [agent_dict(r) for r in rows], "limit": limit, "offset": offset}

    @repository_method
    def set_agent_status(self, agent_id: str, status: str) -> dict[str, Any]:
        agent_id = req_id("agent_id", agent_id)
        status = enum("status", status, AGENT_STATUSES)
        with self.db.transaction() as conn:
            cur = conn.execute(
                """UPDATE agents SET status = ?, config_version = config_version + 1, updated_at = ?
                   WHERE agent_id = ?""",
                (status, now_str(), agent_id),
            )
            if cur.rowcount != 1:
                raise Refusal("agent_not_found", "agent not found")
            row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
        return {"ok": True, "agent": agent_dict(row)}
