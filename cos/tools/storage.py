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


def level_for(free_pct) -> str:
    """ok/amber/red/critical, or unknown for anything that is not a real number."""
    if isinstance(free_pct, bool) or not isinstance(free_pct, (int, float)) or free_pct != free_pct:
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
    exact = avail_kb / total_kb * 100
    free_pct = round(exact, 1)
    # The level comes from the unrounded figure, so 1.96% free is critical, not red.
    return {"level": level_for(exact), "disk_total_gb": round(total_kb / gb), "disk_free_gb": round(avail_kb / gb, 1),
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
    return normalize(out)


def normalize(m) -> dict:
    """One place that derives level and swap_high, for the live tool and fixtures alike.
    A reading that is not usable gives level unknown, never a crash and never ok."""
    m = dict(m) if isinstance(m, dict) else {}
    if m.get("level") not in ("ok", "amber", "red", "critical"):
        m["level"] = level_for(m.get("disk_free_pct"))
    swap = m.get("swap_used_gb")
    m["swap_high"] = bool(isinstance(swap, (int, float)) and not isinstance(swap, bool) and swap >= SWAP_AMBER_GB)
    return m


def one_line(m: dict) -> str:
    if m.get("level") in (None, "unknown") or any(m.get(k) is None for k in ("disk_free_gb", "disk_total_gb", "disk_free_pct")):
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
