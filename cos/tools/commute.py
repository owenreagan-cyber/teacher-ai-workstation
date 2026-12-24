"""commute.eta: the drive time between two of Owen's named places, from Apple Maps or Google Maps.

Owen picks the source with config "commute_provider": "off" (the default), "apple" or "google".
The two places are "commute_from" and "commute_to" (keys of "places", default home and work). On a
school morning (before noon) the trip goes from -> to; after noon it goes back, to -> from.

It only looks things up at the times it is useful, so it can never poll all day:
  - weekdays only, 5:00 to 9:30 and 14:00 to 18:30 local time; outside them it makes no request
    and says so ("active": false)
  - results are kept for 10 minutes
  - Google Maps is billed, so requests are counted per day and stop at "commute_daily_limit"
    (default 40). Apple Maps is free and has no limit.

Privacy: only two coordinates leave the Mac, rounded to 3 decimals (about 100 m). No names, no
addresses. Google Maps needs its API key in the macOS Keychain (service chief-maps-google); it is
sent in a request header and never appears in config, logs, audit records, results or error text.
Apple Maps runs a small helper (cos/helpers/maps-eta) with fixed arguments, never a shell.

"arrive_by" ("commute_arrive_by", "HH:MM") adds a "leave_by" time to a morning trip.
"""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

from cos import egress
from cos.config import REPO_ROOT, Place, ensure_private_subdir, open_private, weather_places
from cos.registry import Tool

KEYCHAIN_SERVICE = "chief-maps-google"
SECURITY = "/usr/bin/security"
GOOGLE_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
HELPER = REPO_ROOT / "cos" / "helpers" / "maps-eta" / "build" / "chief-maps-eta"
CACHE_SECONDS = 10 * 60
WINDOWS = ((5, 0, 9, 30), (14, 0, 18, 30))  # start hour, start minute, end hour, end minute
KEYWORDS = ("commute", "drive", "driving", "traffic", "leave", "leave by", "late", "route",
            "how long to get", "get to work", "get home", "drive home")
SETUP_HINT = ('commute is off: choose Apple Maps or Google Maps ("commute_provider": "apple" or '
              '"google") in Settings or config.json')
GOOGLE_KEY_HINT = ("Google Maps needs its API key in the macOS Keychain: run "
                   "security add-generic-password -s chief-maps-google -a chief -w   (it prompts for the key)")
HELPER_HINT = "Apple Maps helper not built: run scripts/cos-build-maps-helper.sh on the Mac"
SOURCE_NAME = {"apple": "Apple Maps", "google": "Google Maps"}
DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)s")


def _round(v: float) -> float:
    return round(float(v), 3)


def _minutes(seconds) -> int | None:
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds < 0 or seconds > 86_400:
        return None
    return max(1, math.ceil(seconds / 60))


def _clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def window_state(now: datetime) -> tuple[bool, str | None, bool]:
    """(active, why_not, outbound) for this moment. outbound is the from -> to direction."""
    if now.weekday() >= 5:
        return False, "No commute today (weekend).", now.hour < 12
    minute = now.hour * 60 + now.minute
    for sh, sm, eh, em in WINDOWS:
        if sh * 60 + sm <= minute <= eh * 60 + em:
            return True, None, now.hour < 12
    return False, "Drive times show on school mornings and afternoons.", now.hour < 12


# ---------------------------------------------------------------------------------- Google Maps

def keychain_key(ctx) -> str | None:
    """The Google Maps key from the Keychain, or None if missing or unreadable. Fixed argv."""
    try:
        res = ctx.run([SECURITY, "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"], timeout=5)
    except Exception:
        return None
    if res.returncode != 0:
        return None
    return res.stdout.strip() or None


def google_request(origin: Place, dest: Place, key: str) -> tuple[str, bytes, dict]:
    def point(p: Place) -> dict:
        return {"location": {"latLng": {"latitude": _round(p.latitude), "longitude": _round(p.longitude)}}}

    body = {"origin": point(origin), "destination": point(dest), "travelMode": "DRIVE",
            "routingPreference": "TRAFFIC_AWARE", "units": "IMPERIAL"}
    headers = {"Content-Type": "application/json", "X-Goog-Api-Key": key,
               "X-Goog-FieldMask": "routes.duration,routes.staticDuration,routes.distanceMeters"}
    return GOOGLE_URL, json.dumps(body).encode("utf-8"), headers


def parse_google(raw: bytes) -> dict:
    try:
        data = json.loads(raw)
        route = data["routes"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ValueError("Google Maps found no route between those places")

    def secs(v):
        m = DURATION_RE.fullmatch(v) if isinstance(v, str) else None
        return float(m.group(1)) if m else None

    minutes = _minutes(secs(route.get("duration")))
    if minutes is None:
        raise ValueError("Google Maps returned no drive time")
    typical = _minutes(secs(route.get("staticDuration")))
    meters = route.get("distanceMeters")
    return {"minutes": minutes, "typical_minutes": typical,
            "distance_miles": round(meters / 1609.344, 1) if isinstance(meters, (int, float)) and meters >= 0 else None}


def google_eta(ctx, origin: Place, dest: Place) -> dict:
    key = keychain_key(ctx)
    if not key:
        return {"error": GOOGLE_KEY_HINT}
    url, body, headers = google_request(origin, dest, key)
    try:
        raw = ctx.http("POST", url, body=body, headers=headers, timeout=10, audit=ctx.audit)
    except egress.EgressError as e:
        hint = {400: "; check the places", 401: "; check the API key", 403: "; check the API key and that "
                "the Routes API is enabled", 429: "; rate limited, try later"}.get(e.status, "")
        return {"error": f"Google Maps request failed ({str(e)[:80]}){hint}"}
    try:
        return parse_google(raw)
    except ValueError as e:
        return {"error": str(e)}


# ---------------------------------------------------------------------------------- Apple Maps

def apple_eta(ctx, origin: Place, dest: Place, helper: Path | None = None) -> dict:
    exe = helper or HELPER
    if not exe.exists():
        return {"error": HELPER_HINT}
    argv = [str(exe), "--from", f"{_round(origin.latitude)},{_round(origin.longitude)}",
            "--to", f"{_round(dest.latitude)},{_round(dest.longitude)}"]
    try:
        res = ctx.run(argv, timeout=20)
    except Exception as e:
        return {"error": f"Apple Maps helper did not run ({type(e).__name__})"}
    try:
        out = json.loads(res.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": "Apple Maps helper returned nothing readable"}
    if not isinstance(out, dict) or out.get("ok") is not True:
        why = str(out.get("error", "unknown"))[:100] if isinstance(out, dict) else "unknown"
        return {"error": f"Apple Maps could not give a drive time ({why})"}
    minutes = _minutes(out.get("travel_s"))
    if minutes is None:
        return {"error": "Apple Maps returned no drive time"}
    meters = out.get("distance_m")
    return {"minutes": minutes, "typical_minutes": None,
            "distance_miles": round(meters / 1609.344, 1) if isinstance(meters, (int, float)) and meters >= 0 else None}


# ---------------------------------------------------------------------------------- the tool

def _budget(cfg, now: datetime, *, spend: bool) -> bool:
    """Count one Google request against today's limit. False when the limit is already reached."""
    path = ensure_private_subdir("cache", cfg.state_dir) / "commute_usage.json"
    today = now.date().isoformat()
    try:
        usage = json.loads(path.read_text(encoding="utf-8"))
        count = usage["count"] if usage.get("date") == today and isinstance(usage.get("count"), int) else 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        count = 0
    if count >= cfg.commute_daily_limit:
        return False
    if spend:
        with open_private(path, "w") as fh:
            json.dump({"date": today, "count": count + 1}, fh)
    return True


def _leave_by(cfg, now: datetime, minutes: int, outbound: bool) -> tuple[str | None, str | None]:
    """("7:05 AM", "7:30 AM") for a morning trip when commute_arrive_by is set and still ahead."""
    if not outbound or not cfg.commute_arrive_by:
        return None, None
    hh, mm = (int(x) for x in cfg.commute_arrive_by.split(":"))
    arrive = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if arrive <= now:
        return None, _clock(arrive)
    return _clock(arrive - timedelta(minutes=minutes)), _clock(arrive)


def _finish(cfg, now: datetime, base: dict, res: dict, outbound: bool, cached: bool) -> dict:
    delay = (res["minutes"] - res["typical_minutes"]) if res.get("typical_minutes") is not None else None
    leave, arrive = _leave_by(cfg, now, res["minutes"], outbound)
    return {**base, **res, "delay_minutes": max(0, delay) if delay is not None else None,
            "leave_by": leave, "arrive_by": arrive, "cached": cached, "as_of": _clock(now)}


def eta(ctx, args: dict) -> dict:
    cfg = ctx.config
    provider = cfg.commute_provider
    if provider not in SOURCE_NAME:
        return {"error": SETUP_HINT}
    places = weather_places(cfg)
    a, b = places.get(cfg.commute_from), places.get(cfg.commute_to)
    if a is None or b is None:
        return {"error": f"commute places not found: {cfg.commute_from!r}, {cfg.commute_to!r}"}
    now = ctx.clock()
    active, why, outbound = window_state(now)
    base = {"provider": provider, "source": SOURCE_NAME[provider], "workday": now.weekday() < 5}
    if not active:
        return {**base, "active": False, "note": why}
    origin, dest = (a, b) if outbound else (b, a)
    base.update({"active": True, "outbound": outbound, "from": origin.name, "to": dest.name})
    cache_file = ensure_private_subdir("cache", cfg.state_dir) / f"commute-{provider}-{origin.key}-{dest.key}.json"
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        age = now.timestamp() - cached["fetched_at"]
        if 0 <= age < CACHE_SECONDS and isinstance(cached["eta"].get("minutes"), int):
            return _finish(cfg, now, base, cached["eta"], outbound, True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    if provider == "google":
        if not _budget(cfg, now, spend=False):
            return {"error": f"Google Maps daily limit reached ({cfg.commute_daily_limit} requests); "
                             "it resets tomorrow, or raise commute_daily_limit"}
        res = google_eta(ctx, origin, dest)
        if "error" not in res:
            _budget(cfg, now, spend=True)
    else:
        res = apple_eta(ctx, origin, dest)
    if "error" in res:
        return res
    with open_private(cache_file, "w") as fh:
        json.dump({"fetched_at": now.timestamp(), "eta": res}, fh)
    return _finish(cfg, now, base, res, outbound, False)


def tools(ctx):
    return [Tool(
        name="commute.eta",
        description=("Drive time to work in the morning, or home in the afternoon, with current traffic "
                     "from Apple Maps or Google Maps (whichever Owen chose), and when to leave to arrive "
                     "on time. Only available on school mornings and afternoons."),
        parameters={"type": "object", "properties": {}, "additionalProperties": False},
        side_effect="none", data_class="P2", timeout_s=30,
        func=lambda args: eta(ctx, args), keywords=KEYWORDS,
    )]
