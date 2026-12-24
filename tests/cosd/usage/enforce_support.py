"""Shared helpers for the P1-S3b-2 enforcement tests. Everything runs on a temporary COS_STATE_DIR."""
from __future__ import annotations

import json
from datetime import timedelta, timezone
from typing import Any
from unittest import mock

from usage_support import UsageTest


class RecordingAudit:
    """Stands in for TaskAudit: keeps every entry so a test can read what would have been logged."""

    def __init__(self):
        self.records: list[tuple[str, dict[str, Any]]] = []

    def record(self, kind: str, **fields: Any) -> bool:
        self.records.append((kind, fields))
        return True

    def kinds(self) -> list[str]:
        return [kind for kind, _ in self.records]


class EnforceTest(UsageTest):
    def setUp(self):
        super().setUp()
        from cosd.limit_enforcement import LimitEnforcer

        # The mission repository stamps its own events; run it on the test clock so reminders can be timed.
        patcher = mock.patch(
            "cosd.missions.now_str",
            side_effect=lambda clock=None: self.now.astimezone(timezone.utc).isoformat(timespec="milliseconds"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.audit = RecordingAudit()
        self.enf = LimitEnforcer(self.db, self.usage, self.missions, audit=self.audit, clock=self.clock)
        self.add_price()

    def tick(self, **delta) -> None:
        self.now = self.now + timedelta(**(delta or {"seconds": 1}))

    def active_mission(self, mode="api", data_class="internal", **limits) -> str:
        mid = self.make_mission(data_class=data_class)["mission_id"]
        self.custom_limits(mid, mode, **limits)
        self.advance(mid, "PLANNED", "READY", "ACTIVE")
        return mid

    def mission(self, mid: str) -> dict[str, Any]:
        return self.ok(self.missions.get_mission(mid))["mission"]

    def call(self, mid: str, **kw) -> dict[str, Any]:
        args = dict(
            agent_slug="agent",
            provider="p",
            model="m",
            billing_mode="api",
            worst_case_tokens_in=1000,
            worst_case_tokens_out=1000,
            worst_case_seconds=60,
        )
        args.update(kw)
        return self.enf.begin_call(mid, **args)

    def run_call(self, mid: str, *, elapsed=10, tokens_in=500, tokens_out=500, outcome="completed", **kw) -> dict[str, Any]:
        """One whole call: reserve, then settle. Returns the settle result."""
        begun = self.ok(self.call(mid, **kw))
        self.tick()
        return self.enf.end_call(
            begun["reservation"]["entry_id"], elapsed, tokens_in=tokens_in, tokens_out=tokens_out, outcome=outcome
        )

    def add_agent(
        self, slug, *, provider="p", model=None, role="implementer", family=None, mode="api", status="enabled",
        data_classes=("public", "internal"), metadata=None,
    ) -> str:
        meta = {} if metadata is None else dict(metadata)
        if mode is not None:
            meta["billing_mode"] = mode
        res = self.ok(
            self.agents.create_agent(
                slug=slug,
                display_name=slug,
                role=role,
                provider=provider,
                model=model or f"{slug}-model",
                model_family=family or f"fam-{slug}",
                status=status,
                data_classes=list(data_classes),
                metadata=meta,
            )
        )
        return res["agent"]["agent_id"]

    def attempt(self, task_id: str, number: int, state: str = "FAILED") -> None:
        ts = self.now.isoformat(timespec="milliseconds")
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO execution_attempts(task_id, attempt_number, worker_id, state, started_at, heartbeat_at,
                       finished_at) VALUES (?, ?, 'w', ?, ?, ?, ?)""",
                (task_id, number, state, ts, ts, ts),
            )

    def set_task_state(self, task_id: str, state: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE tasks SET state = ? WHERE id = ?", (state, task_id))

    def events(self, mid: str, event_type: str) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            "SELECT details_json FROM mission_events WHERE mission_id = ? AND event_type = ? ORDER BY id", (mid, event_type)
        )
        return [json.loads(r["details_json"]) for r in rows]

    SNAPSHOT_TABLES = ("missions", "tasks", "agents", "usage_ledger", "mission_events", "mission_limits", "model_prices")

    def snapshot(self) -> dict[str, list[tuple]]:
        """Every row of the tables enforcement could touch, by content, so an in-place UPDATE shows up."""
        out = {}
        for table in self.SNAPSHOT_TABLES:
            rows = self.db.query_all(f"SELECT * FROM {table} ORDER BY rowid", ())  # test-only, fixed table names
            out[table] = [tuple(r) for r in rows]
        return out

    def option(self, card: dict[str, Any], option_id: str) -> dict[str, Any] | None:
        return next((o for o in card["options"] if o["id"] == option_id), None)
