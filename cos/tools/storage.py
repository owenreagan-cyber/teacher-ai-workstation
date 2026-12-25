"""storage.measure: how full the Mac's disk, swap and memory are, as one consistent reading.

Read-only. Fixed argv only (df, sysctl, memory_pressure); no folder is walked and no process is listed.
The same three probes are taken together every time, on the user's own data volume (not the sealed
system volume), so two readings are comparable.

level (by free space on the data volume):
  ok        15% or more free
  amber     8% up to 15%
  red       2% up to 8%
  critical  under 2%
"""
from __future__ import annotations

import re

from cos.registry import Tool
from cos.tools.mac_status import parse_memory

KEYWORDS = ("storage", "disk", "space", "full", "swap", "memory", "ram", "drive", "free")
DATA_VOLUME = "/System/Volumes/Data"
AMBER_PCT, RED_PCT, CRITICAL_PCT = 15.0, 8.0, 2.0
SWAP_AMBER_GB = 8.0


def level_for(free_pct: float | None) -> str:
    if free_pct is None:
        return "unknown"
    if free_pct < CRITICAL_PCT:
        return "critical"
    if free_pct < RED_PCT:
        return "red"
    if free_pct < AMBER_PCT:
        return "amber"
    return "ok"


def parse_data_volume(text: str) -> dict:
    """total, used and free of the data volume from `df -k`, in GB (1 GB = 1024^3 bytes)."""
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 2:
        return {}
    cols = lines[1].split()
    try:
        total_kb, avail_kb = int(cols[1]), int(cols[3])
    except (IndexError, ValueError):
        return {}
    if total_kb <= 0:
        return {}
    gb = 1024 * 1024
    free_pct = round(avail_kb / total_kb * 100, 1)
    return {"disk_total_gb": round(total_kb / gb), "disk_free_gb": round(avail_kb / gb, 1),
            "disk_used_gb": round((total_kb - avail_kb) / gb, 1), "disk_free_pct": free_pct}


def parse_swap(text: str) -> dict:
    """`vm.swapusage`: total = 2048.00M  used = 1024.50M  free = 1023.50M  (encrypted)"""
    m = re.search(r"used\s*=\s*([\d.]+)([MGK])", text)
    if not m:
        return {}
    value, unit = float(m.group(1)), m.group(2)
    gb = value / 1024 if unit == "M" else value if unit == "G" else value / 1024 / 1024
    return {"swap_used_gb": round(gb, 1)}


def measure(ctx, args: dict) -> dict:
    out: dict = {}
    probes = (
        (["/bin/df", "-k", DATA_VOLUME], parse_data_volume),
        (["/usr/sbin/sysctl", "-n", "vm.swapusage"], parse_swap),
        (["/usr/bin/memory_pressure"], parse_memory),
    )
    for argv, parser in probes:
        try:
            res = ctx.run(argv, timeout=5)
            out.update(parser(res.stdout))
        except Exception as e:  # noqa: BLE001 - one failed probe must not hide the rest
            out[f"{argv[0].rsplit('/', 1)[-1]}_error"] = type(e).__name__
    out["level"] = level_for(out.get("disk_free_pct"))
    out["swap_high"] = out.get("swap_used_gb", 0) >= SWAP_AMBER_GB
    return out


def one_line(m: dict) -> str:
    if m.get("level") in (None, "unknown"):
        return "storage unavailable"
    text = f"{m['disk_free_gb']} GB free of {m['disk_total_gb']} GB ({m['disk_free_pct']}%), level {m['level']}"
    if m.get("swap_used_gb") is not None:
        text += f", swap {m['swap_used_gb']} GB"
    if m.get("memory_free_pct") is not None:
        text += f", memory {m['memory_free_pct']}% free"
    return text


def tools(ctx):
    return [Tool(
        name="storage.measure",
        description="How full the Mac's disk is (data volume), swap used, and memory free, with a level "
                    "of ok, amber, red or critical. Read-only.",
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        side_effect="none", data_class="P1", timeout_s=20,
        func=lambda args: measure(ctx, args), keywords=KEYWORDS,
    )]
