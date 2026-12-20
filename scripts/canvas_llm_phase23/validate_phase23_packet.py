#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.canvas_planner.state_root import StateRootError  # noqa: E402

try:
    from scripts.canvas_llm_phase23.phase23_content_engine import validate_packet  # noqa: E402
except StateRootError as exc:
    if __name__ != "__main__":
        raise
    print(f"FAIL: {exc}", file=sys.stderr)
    raise SystemExit(2)


def main() -> int:
    failures = 0
    for raw in sys.argv[1:]:
        path = Path(raw)
        packet = json.loads(path.read_text(encoding="utf-8"))
        validation, risks = validate_packet(packet)
        for finding in validation["findings"]:
            print(f"{finding['severity'].upper()}: {finding['code']} {finding['message']}")
        for risk in risks:
            print(f"{risk.severity.upper()}: {risk.code} {risk.message}")
        print(f"PASS: {validation['passCount']}")
        print(f"WARN: {validation['warnCount']}")
        print(f"FAIL: {validation['failCount']}")
        failures += validation["failCount"]
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
