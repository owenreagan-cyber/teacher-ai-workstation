"""Shared helpers for the P1-S3b-1 usage tests. Everything runs on a temporary COS_STATE_DIR."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tests" / "cosd" / "storage_v3"))
from v3_support import V3Test  # noqa: E402

PRICE_FROM = "2026-01-01T00:00:00+00:00"


class UsageTest(V3Test):
    def setUp(self):
        super().setUp()
        from cosd.usage import UsageRepository

        self.now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=timezone.utc)
        self.clock = lambda: self.now
        self.usage = UsageRepository.open(self.db, clock=self.clock)

    def later(self, **delta) -> str:
        return (self.now + timedelta(**delta)).isoformat(timespec="milliseconds")

    def add_price(self, provider="p", model="m", price_in=1_000_000, price_out=1_000_000, effective_from=PRICE_FROM):
        return self.ok(
            self.usage.add_price(provider, model, price_in, price_out, effective_from, "test fixture", "owen")
        )["price"]

    def custom_limits(self, mission_id: str, mode="api", **kw) -> dict[str, Any]:
        args = dict(
            max_cost_microusd=1_000_000,
            max_tokens=10_000_000,
            max_runtime_seconds=100_000,
            max_attempts=100,
            deadline_at=self.later(days=1),
        )
        args.update(kw)
        return self.ok(self.usage.set_initial_limits(mission_id, mode, "owen", **args))["limits"]

    def mission_with_limits(self, mode="api", **kw) -> str:
        mid = self.make_mission()["mission_id"]
        self.custom_limits(mid, mode, **kw)
        return mid

    def reserve(self, mission_id: str, **kw) -> dict[str, Any]:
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
        return self.usage.reserve(mission_id, **args)

    def totals(self, mission_id: str) -> dict[str, Any]:
        return self.ok(self.usage.mission_totals(mission_id))["totals"]
