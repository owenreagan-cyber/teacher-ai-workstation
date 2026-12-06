"""Custom theme management for Newsletter Studio 3.0 (NS3-B).

Built-in themes live in the owner-approved registry and are never mutated here.
Teacher-created themes live in a separate local store with stable ids, atomic
writes, and bounded, validated token/design records.
"""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scripts.homeroom_newsletter import theme_engine

STORE_SCHEMA_VERSION = 1
MAX_LABEL = 56
_ID_RE = re.compile(r"^custom-[a-z0-9-]{2,80}$")
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RGBA_RE = re.compile(r"^rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*(?:,\s*(?:0|1|0?\.\d+)\s*)?\)$")
_GRADIENT_RE = re.compile(
    r"^linear-gradient\(\s*\d{1,3}deg\s*,\s*#[0-9a-fA-F]{3,6}\s+\d{1,3}%\s*,\s*"
    r"#[0-9a-fA-F]{3,6}\s+\d{1,3}%\s*,\s*#[0-9a-fA-F]{3,6}\s+\d{1,3}%\s*\)$"
)

_COLOR_PATHS = {
    "background", "cardSurface", "cardBorder", "primaryText", "secondaryText",
    "heading", "headingAccent", "bannerSolid", "bannerText", "bannerMuted",
    "eyebrow", "badgeText", "badgeStrongBackground", "badgeStrongText", "link", "linkOnDark",
    "border", "mutedSurface", "footerAccent",
}
_TEXT_PATHS = {"heroEmoji", "decorationLine"}
_LIST_PATHS = {"motifGlyphs"}
_GRADIENT_PATHS = {"bannerGradient", "dividerGradient"}
_RGBA_PATHS = {"badgeBackground"}
_NESTED_COLORS = {
    ("quickLinks", "background"), ("quickLinks", "heading"),
    ("quickLinks", "tileBackground"), ("quickLinks", "tileText"),
    ("quickLinks", "tileBorder"),
    ("tiles", "background"), ("tiles", "border"), ("tiles", "dateLabel"),
    ("tiles", "title"), ("tiles", "subtitle"),
    ("birthday", "background"), ("birthday", "border"), ("birthday", "name"),
    ("birthday", "date"),
    ("footer", "background"), ("footer", "text"),
}
CALLOUT_KEYS = ("evergreen", "berry", "gold", "neutral", "ice")
CALLOUT_FIELDS = ("background", "border", "heading")

_LOCK = threading.Lock()


class ThemeStoreError(ValueError):
    def __init__(self, message: str, *, code: str = "THEME_ERROR", status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(label: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")
    return (text or "theme")[:24].strip("-")


def new_theme_id(label: str) -> str:
    return f"custom-{_slug(label)}-{uuid.uuid4().hex[:8]}"


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".tmp-", delete=False, encoding="utf-8")
    try:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        handle.close()
    os.replace(handle.name, path)


def _clean_label(value: Any) -> str:
    if not isinstance(value, str):
        raise ThemeStoreError("Theme name must be text.", code="BAD_THEME_NAME")
    label = value.replace("\r\n", "\n").strip()
    if "<" in label or ">" in label:
        raise ThemeStoreError("Theme name cannot contain HTML.", code="HTML_REJECTED")
    if not label:
        raise ThemeStoreError("Theme name is required.", code="BAD_THEME_NAME")
    if len(label) > MAX_LABEL:
        raise ThemeStoreError(f"Theme name is too long (max {MAX_LABEL}).", code="TOO_LONG")
    return label


def _colour(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _HEX_RE.match(value):
        raise ThemeStoreError(f"{field} must be a hex colour.", code="BAD_COLOUR")
    return value


def _rgba(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _RGBA_RE.match(value.replace(" ", "")):
        raise ThemeStoreError(f"{field} must be an rgba colour.", code="BAD_COLOUR")
    return value


def _gradient(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _GRADIENT_RE.match(value):
        raise ThemeStoreError(f"{field} must be a simple three-stop linear gradient.", code="BAD_GRADIENT")
    return value


def _short_text(value: Any, field: str, limit: int = 24) -> str:
    if not isinstance(value, str):
        raise ThemeStoreError(f"{field} must be text.", code="BAD_TOKEN")
    text = value.strip()
    if "<" in text or ">" in text or len(text) > limit:
        raise ThemeStoreError(f"{field} must be plain text (max {limit} characters).", code="BAD_TOKEN")
    return text


def _glyphs(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not value or len(value) > 6:
        raise ThemeStoreError(f"{field} must be a list of 1-6 glyphs.", code="BAD_TOKEN")
    return [_short_text(item, field, limit=8) for item in value]


def validate_tokens(tokens: Any) -> dict[str, Any]:
    """Whitelist every token path and reject anything that could carry HTML/CSS."""
    if not isinstance(tokens, dict):
        raise ThemeStoreError("Theme tokens must be an object.", code="BAD_TOKENS")
    cleaned: dict[str, Any] = {}
    for key, value in tokens.items():
        if key in _COLOR_PATHS:
            cleaned[key] = _colour(value, key)
        elif key in _GRADIENT_PATHS:
            cleaned[key] = _gradient(value, key)
        elif key in _RGBA_PATHS:
            cleaned[key] = _rgba(value, key)
        elif key in _TEXT_PATHS:
            cleaned[key] = _short_text(value, key)
        elif key in _LIST_PATHS:
            cleaned[key] = _glyphs(value, key)
        elif key == "quickLinks" or key == "tiles" or key == "birthday" or key == "footer":
            if not isinstance(value, dict):
                raise ThemeStoreError(f"{key} must be an object.", code="BAD_TOKENS")
            nested: dict[str, Any] = {}
            for child, child_value in value.items():
                if (key, child) not in _NESTED_COLORS:
                    raise ThemeStoreError(f"unknown theme token: {key}.{child}", code="BAD_TOKENS")
                nested[child] = _colour(child_value, f"{key}.{child}")
            cleaned[key] = nested
        elif key == "callouts":
            if not isinstance(value, dict):
                raise ThemeStoreError("callouts must be an object.", code="BAD_TOKENS")
            callouts: dict[str, Any] = {}
            for tone, record in value.items():
                if tone not in CALLOUT_KEYS or not isinstance(record, dict):
                    raise ThemeStoreError(f"unknown callout: {tone}", code="BAD_TOKENS")
                callouts[tone] = {}
                for field, field_value in record.items():
                    if field not in CALLOUT_FIELDS:
                        raise ThemeStoreError(f"unknown callout token: {tone}.{field}", code="BAD_TOKENS")
                    callouts[tone][field] = _colour(field_value, f"callouts.{tone}.{field}")
            cleaned[key] = callouts
        else:
            raise ThemeStoreError(f"unknown theme token: {key}", code="BAD_TOKENS")
    return cleaned


def _merge_tokens(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_tokens(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _base_record(registry: dict[str, Any], theme_id: str) -> dict[str, Any]:
    if theme_id not in registry["themes"]:
        raise ThemeStoreError(f"unknown base theme: {theme_id}", code="UNKNOWN_THEME", status=404)
    return copy.deepcopy(registry["themes"][theme_id])


def _validate_complete(tokens: dict[str, Any], design: dict[str, Any], *, theme_id: str) -> None:
    theme_engine.validate_token_shape(tokens, theme_id=theme_id)
    theme_engine.validate_design_shape(design)
    failures = [pair for pair in theme_engine.required_contrast_pairs(tokens) if not pair["passes"]]
    if failures:
        labels = ", ".join(pair["label"] for pair in failures[:4])
        raise ThemeStoreError(
            f"This palette does not meet WCAG AA contrast: {labels}. Adjust the colours and try again.",
            code="CONTRAST_FAILED",
        )


def load_store(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Load custom themes. A corrupt store is quarantined, never silently lost."""
    if not path.exists():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schemaVersion") != STORE_SCHEMA_VERSION:
            raise ValueError("unsupported theme store schema")
        themes = data.get("themes")
        if not isinstance(themes, dict):
            raise ValueError("theme store has no themes")
        return {key: value for key, value in themes.items() if isinstance(value, dict)}, None
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        target = path.with_suffix(f".corrupt-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json")
        try:
            path.replace(target)
        except OSError:
            target = path
        return {}, {
            "path": str(path),
            "quarantined": str(target),
            "message": "The custom theme store could not be read. It was quarantined and the built-in themes are still available.",
            "error": type(exc).__name__,
        }


def save_store(path: Path, themes: dict[str, dict[str, Any]]) -> None:
    _atomic_write(path, {"schemaVersion": STORE_SCHEMA_VERSION, "themes": themes})


def catalog(
    registry: dict[str, Any],
    *,
    store_path: Path,
    layout_registry: dict[str, Any],
) -> dict[str, Any]:
    custom, warning = load_store(store_path)
    builtins = []
    for theme_id, record in registry["themes"].items():
        builtins.append({
            "id": theme_id,
            "label": record.get("label"),
            "status": record.get("status"),
            "seasonal": record.get("seasonal"),
            "description": record.get("description"),
            "months": record.get("months") or [],
            "builtin": True,
            "tokens": copy.deepcopy(record.get("tokens") or {}),
            "design": copy.deepcopy(record.get("design") or {}),
            "swatch": {
                "banner": record["tokens"]["bannerSolid"],
                "surface": record["tokens"]["cardSurface"],
                "accent": record["tokens"]["headingAccent"],
            },
        })
    custom_records = []
    for theme_id, record in custom.items():
        tokens = record.get("tokens") or {}
        if not isinstance(tokens, dict):
            continue
        custom_records.append({
            "id": theme_id,
            "label": record.get("label"),
            "status": "CUSTOM",
            "seasonal": "Teacher custom",
            "description": f"Custom palette based on {record.get('baseThemeId')}.",
            "months": [],
            "builtin": False,
            "baseThemeId": record.get("baseThemeId"),
            "tokens": copy.deepcopy(tokens),
            "design": copy.deepcopy(record.get("design") or {}),
            "revision": record.get("revision", 1),
            "updatedAt": record.get("updatedAt"),
            "swatch": {
                "banner": tokens.get("bannerSolid", "#333333"),
                "surface": tokens.get("cardSurface", "#FFFFFF"),
                "accent": tokens.get("headingAccent", "#334455"),
            },
        })
    custom_records.sort(key=lambda item: str(item.get("label") or "").lower())
    return {
        "themes": builtins + custom_records,
        "customThemes": custom_records,
        "builtinCount": len(builtins),
        "warning": warning,
        "layouts": [
            {
                "id": layout_id,
                "label": record.get("label"),
                "status": record.get("status"),
                "description": record.get("description"),
                "design": copy.deepcopy(record.get("design") or {}),
            }
            for layout_id, record in layout_registry["layouts"].items()
        ],
        "designOptions": theme_engine.design_options(layout_registry),
    }


def _build_record(
    *,
    theme_id: str,
    label: str,
    base_theme_id: str,
    tokens: dict[str, Any],
    design: dict[str, Any],
    revision: int,
    created_at: str | None = None,
) -> dict[str, Any]:
    cleaned_tokens = validate_tokens(tokens)
    cleaned_design = theme_engine.validate_design_shape(design)
    _validate_complete(cleaned_tokens, cleaned_design, theme_id=theme_id)
    return {
        "id": theme_id,
        "label": _clean_label(label),
        "baseThemeId": base_theme_id,
        "tokens": cleaned_tokens,
        "design": cleaned_design,
        "revision": revision,
        "createdAt": created_at or _now(),
        "updatedAt": _now(),
    }


def create(
    *,
    registry: dict[str, Any],
    store_path: Path,
    label: Any,
    base_theme_id: Any,
    tokens: Any = None,
    design: Any = None,
) -> dict[str, Any]:
    base_id = str(base_theme_id or "classic-school")
    base = _base_record(registry, base_id)
    name = _clean_label(label)
    theme_id = new_theme_id(name)
    with _LOCK:
        custom, _warning = load_store(store_path)
        while theme_id in custom:
            theme_id = new_theme_id(name)
        record = _build_record(
            theme_id=theme_id,
            label=name,
            base_theme_id=base_id,
            tokens=tokens if tokens is not None else base["tokens"],
            design=design if design is not None else (base.get("design") or {}),
            revision=1,
        )
        custom[theme_id] = record
        save_store(store_path, custom)
    return record


def update(
    *,
    registry: dict[str, Any],
    store_path: Path,
    theme_id: Any,
    label: Any = None,
    tokens: Any = None,
    design: Any = None,
) -> dict[str, Any]:
    key = str(theme_id or "")
    if not _ID_RE.match(key):
        raise ThemeStoreError("That is a built-in theme. Duplicate it to edit it.", code="BUILTIN_THEME", status=409)
    if key in registry["themes"]:
        raise ThemeStoreError("Built-in themes are protected and cannot be overwritten.", code="BUILTIN_THEME", status=409)
    with _LOCK:
        custom, _warning = load_store(store_path)
        current = custom.get(key)
        if not current:
            raise ThemeStoreError("Custom theme not found.", code="THEME_NOT_FOUND", status=404)
        record = _build_record(
            theme_id=key,
            label=label if label is not None else current.get("label"),
            base_theme_id=current.get("baseThemeId") or "classic-school",
            tokens=tokens if tokens is not None else current.get("tokens"),
            design=design if design is not None else current.get("design"),
            revision=int(current.get("revision") or 0) + 1,
            created_at=current.get("createdAt"),
        )
        custom[key] = record
        save_store(store_path, custom)
    return record


def duplicate(
    *,
    registry: dict[str, Any],
    store_path: Path,
    theme_id: Any,
    label: Any = None,
) -> dict[str, Any]:
    key = str(theme_id or "")
    with _LOCK:
        custom, _warning = load_store(store_path)
        if key in registry["themes"]:
            source = registry["themes"][key]
            source_label = source.get("label") or key
            tokens = copy.deepcopy(source["tokens"])
            design = copy.deepcopy(source.get("design") or {})
            base_id = key
        elif key in custom:
            source = custom[key]
            source_label = source.get("label") or key
            tokens = copy.deepcopy(source["tokens"])
            design = copy.deepcopy(source.get("design") or {})
            base_id = source.get("baseThemeId") or "classic-school"
        else:
            raise ThemeStoreError("Theme not found.", code="THEME_NOT_FOUND", status=404)
        name = _clean_label(label or f"{source_label} Copy")
        new_id = new_theme_id(name)
        while new_id in custom:
            new_id = new_theme_id(name)
        record = _build_record(
            theme_id=new_id,
            label=name,
            base_theme_id=base_id,
            tokens=tokens,
            design=design,
            revision=1,
        )
        custom[new_id] = record
        save_store(store_path, custom)
    return record


def rename(*, store_path: Path, theme_id: Any, label: Any) -> dict[str, Any]:
    key = str(theme_id or "")
    if not _ID_RE.match(key):
        raise ThemeStoreError("Built-in themes cannot be renamed.", code="BUILTIN_THEME", status=409)
    with _LOCK:
        custom, _warning = load_store(store_path)
        current = custom.get(key)
        if not current:
            raise ThemeStoreError("Custom theme not found.", code="THEME_NOT_FOUND", status=404)
        current["label"] = _clean_label(label)
        current["revision"] = int(current.get("revision") or 0) + 1
        current["updatedAt"] = _now()
        custom[key] = current
        save_store(store_path, custom)
    return current


def delete(*, store_path: Path, registry: dict[str, Any], theme_id: Any) -> None:
    key = str(theme_id or "")
    if key in registry["themes"]:
        raise ThemeStoreError("Built-in themes are protected and cannot be deleted.", code="BUILTIN_THEME", status=409)
    with _LOCK:
        custom, _warning = load_store(store_path)
        if key not in custom:
            raise ThemeStoreError("Custom theme not found.", code="THEME_NOT_FOUND", status=404)
        del custom[key]
        save_store(store_path, custom)


def restore(*, registry: dict[str, Any], store_path: Path, theme_id: Any) -> dict[str, Any]:
    """Restore a custom theme's palette and design to its approved base theme."""
    key = str(theme_id or "")
    if not _ID_RE.match(key):
        raise ThemeStoreError("Built-in themes already use their approved defaults.", code="BUILTIN_THEME", status=409)
    with _LOCK:
        custom, _warning = load_store(store_path)
        current = custom.get(key)
        if not current:
            raise ThemeStoreError("Custom theme not found.", code="THEME_NOT_FOUND", status=404)
        base_id = current.get("baseThemeId") or "classic-school"
        base = _base_record(registry, base_id)
        record = _build_record(
            theme_id=key,
            label=current.get("label"),
            base_theme_id=base_id,
            tokens=base["tokens"],
            design=base.get("design") or {},
            revision=int(current.get("revision") or 0) + 1,
            created_at=current.get("createdAt"),
        )
        custom[key] = record
        save_store(store_path, custom)
    return record


def resolve_selection(
    *,
    registry: dict[str, Any],
    store_path: Path,
    theme_payload: Any,
) -> dict[str, Any]:
    """Turn a UI theme selection into a plan-safe theme record."""
    if not isinstance(theme_payload, dict):
        theme_payload = {}
    theme_id = str(theme_payload.get("id") or "classic-school")
    overrides = theme_payload.get("overrides")
    if overrides is not None and not isinstance(overrides, dict):
        raise ThemeStoreError("theme.overrides must be an object.", code="BAD_THEME")
    if theme_id in registry["themes"]:
        if overrides:
            try:
                theme_engine.resolve_theme(
                    registry, month=1, override_id=theme_id, overrides=validate_tokens(overrides)
                )
            except theme_engine.ThemeError as exc:
                raise ThemeStoreError(str(exc), code="BAD_THEME") from exc
        return {
            "id": theme_id,
            "mode": "weekly-override",
            "overrides": validate_tokens(overrides) if overrides else None,
        }
    if not _ID_RE.match(theme_id):
        raise ThemeStoreError(f"Unknown theme: {theme_id}", code="UNKNOWN_THEME", status=404)
    custom, _warning = load_store(store_path)
    record = custom.get(theme_id)
    if not record:
        raise ThemeStoreError("Custom theme not found.", code="THEME_NOT_FOUND", status=404)
    # A custom theme is rendered through the approved "custom" base plus its
    # complete token record. Weekly palette edits are merged on top so a custom
    # palette can be previewed or adjusted for one week without mutating the
    # saved theme.
    effective_tokens = copy.deepcopy(record.get("tokens"))
    if overrides:
        effective_tokens = _merge_tokens(effective_tokens, validate_tokens(overrides))
    return {
        "id": "custom",
        "mode": "weekly-custom",
        "customId": theme_id,
        "label": record.get("label"),
        "overrides": effective_tokens,
        "_design": copy.deepcopy(record.get("design") or {}),
    }
