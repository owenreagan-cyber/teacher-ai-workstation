"""Mission limit presets (P1-S3b-1).

Small, Standard and Large are the sizes Owen picks from when a mission is created. These are
STARTING VALUES, deliberately strict. They are proposals made before Chief has any real cost history
and should be tuned after real use. Money is an integer number of micro-dollars (1 USD = 1,000,000).
"""
from __future__ import annotations

from typing import Final

MICRO = 1_000_000

PRESETS: Final[dict[str, dict[str, int]]] = {
    "small": {
        "max_cost_microusd": 1 * MICRO,
        "max_tokens": 200_000,
        "max_runtime_seconds": 30 * 60,
        "max_attempts": 6,
        "deadline_hours": 24,
    },
    "standard": {
        "max_cost_microusd": 5 * MICRO,
        "max_tokens": 1_000_000,
        "max_runtime_seconds": 2 * 60 * 60,
        "max_attempts": 15,
        "deadline_hours": 72,
    },
    "large": {
        "max_cost_microusd": 20 * MICRO,
        "max_tokens": 5_000_000,
        "max_runtime_seconds": 8 * 60 * 60,
        "max_attempts": 40,
        "deadline_hours": 168,
    },
}
