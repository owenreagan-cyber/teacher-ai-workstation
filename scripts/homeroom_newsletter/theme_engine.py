"""Homeroom newsletter theme engine (deterministic; no network).

Themes are semantic design-token records. Content never depends on a theme:
the same section data renders under any theme. Selection precedence is:

1. weekly override (``plan["theme"]["id"]`` or ``plan["theme"]["overrides"]``),
2. monthly default (``monthlyDefault`` in the registry),
3. ``classic-school`` fallback.

All colours are validated for WCAG contrast before a candidate can certify.
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = (
    REPO_ROOT / "config" / "curriculum" / "canvas" / "themes"
    / "homeroom-theme-registry-2026-2027.json"
)
LAYOUT_REGISTRY_PATH = (
    REPO_ROOT / "config" / "curriculum" / "canvas" / "themes"
    / "homeroom-layout-presets-2026-2027.json"
)
FALLBACK_THEME_ID = "classic-school"
DEFAULT_LAYOUT_ID = "classic-editorial"

# Design fields are presentation-only. Every enum is closed so a plan, a custom
# theme, or a URL payload can never invent a style the renderer does not know.
DESIGN_ENUMS: dict[str, tuple[str, ...]] = {
    "typography": (
        "editorial-serif", "festive-display", "warm-sans", "modern-sans",
        "classic-print", "elegant-serif",
    ),
    "density": ("compact", "comfortable", "spacious"),
    "background": ("solid", "wash", "paper", "crisp"),
    "sectionAccent": ("left-rule", "top-rule", "badge", "none"),
    "border": ("hairline", "soft", "defined", "none"),
    "divider": ("gradient", "hairline", "double", "none"),
    "ornament": ("minimal", "balanced", "festive"),
    "dateLayout": ("grid", "list", "magazine"),
    "quickLinks": ("dark-panel", "light-panel", "outline"),
    "motto": ("band", "card", "outline"),
    "footer": ("centered", "rule", "split"),
    "heroAlign": ("center", "left"),
    "radius": ("soft", "square", "round"),
    "headingTracking": ("normal", "airy"),
}
DESIGN_NUMBERS = {"headingScale": (0.85, 1.25)}
DEFAULT_DESIGN: dict[str, Any] = {
    "typography": "editorial-serif",
    "headingScale": 1.0,
    "density": "comfortable",
    "background": "paper",
    "sectionAccent": "left-rule",
    "border": "soft",
    "divider": "gradient",
    "ornament": "balanced",
    "dateLayout": "grid",
    "quickLinks": "dark-panel",
    "motto": "band",
    "footer": "centered",
    "heroAlign": "center",
    "radius": "soft",
    "headingTracking": "normal",
}

_HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


class ThemeError(RuntimeError):
    """Raised when a theme record is missing or malformed."""


@dataclass(frozen=True)
class Theme:
    theme_id: str
    label: str
    tokens: dict[str, Any]
    meta: dict[str, Any]
    month: int | None = None
    mode: str = "monthly-default"
    overrides_applied: dict[str, Any] = field(default_factory=dict)
    design: dict[str, Any] = field(default_factory=dict)

    def token(self, *path: str) -> Any:
        value: Any = self.tokens
        for key in path:
            if not isinstance(value, dict) or key not in value:
                raise ThemeError(f"missing theme token: {'.'.join(path)}")
            value = value[key]
        return value


def load_registry(path: Path | None = None) -> dict[str, Any]:
    p = Path(path) if path is not None else REGISTRY_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ThemeError(f"theme registry unavailable: {p}") from exc
    except json.JSONDecodeError as exc:
        raise ThemeError(f"theme registry is not valid JSON: {p}") from exc
    if not isinstance(data.get("themes"), dict) or not data["themes"]:
        raise ThemeError("theme registry has no themes")
    return data


def theme_ids(registry: dict[str, Any]) -> list[str]:
    return sorted(registry["themes"])


def load_layout_registry(path: Path | None = None) -> dict[str, Any]:
    p = Path(path) if path is not None else LAYOUT_REGISTRY_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ThemeError(f"layout registry unavailable: {p}") from exc
    except json.JSONDecodeError as exc:
        raise ThemeError(f"layout registry is not valid JSON: {p}") from exc
    layouts = data.get("layouts")
    if not isinstance(layouts, dict) or not layouts:
        raise ThemeError("layout registry has no layouts")
    return data


def layout_ids(registry: dict[str, Any]) -> list[str]:
    return list(registry["layouts"])


def design_options(layout_registry: dict[str, Any]) -> dict[str, Any]:
    """Closed option lists for the visual editor, derived from the schema."""
    return {
        "enums": {key: list(values) for key, values in DESIGN_ENUMS.items()},
        "numbers": {
            key: {"min": bounds[0], "max": bounds[1], "step": 0.05}
            for key, bounds in DESIGN_NUMBERS.items()
        },
        "defaultLayoutId": layout_registry.get("defaultLayoutId") or DEFAULT_LAYOUT_ID,
    }


def validate_design_shape(design: dict[str, Any]) -> dict[str, Any]:
    """Validate only explicitly supplied fields; unknown fields are refused."""
    if not isinstance(design, dict):
        raise ThemeError("design must be an object")
    cleaned: dict[str, Any] = {}
    for key, value in design.items():
        if key in DESIGN_ENUMS:
            if value not in DESIGN_ENUMS[key]:
                raise ThemeError(
                    f"design.{key} must be one of {', '.join(DESIGN_ENUMS[key])}"
                )
            cleaned[key] = value
        elif key in DESIGN_NUMBERS:
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ThemeError(f"design.{key} must be a number") from exc
            low, high = DESIGN_NUMBERS[key]
            if number < low or number > high:
                raise ThemeError(f"design.{key} must be between {low} and {high}")
            cleaned[key] = round(number, 2)
        else:
            raise ThemeError(f"unknown design field: {key}")
    return cleaned


def resolve_design(
    layout_registry: dict[str, Any],
    *,
    layout_id: str | None = None,
    theme_design: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve presentation: defaults <- layout preset <- theme <- weekly override."""
    chosen = layout_id or layout_registry.get("defaultLayoutId") or DEFAULT_LAYOUT_ID
    layouts = layout_registry["layouts"]
    if chosen not in layouts:
        raise ThemeError(f"unknown layout: {chosen!r}")
    design = copy.deepcopy(DEFAULT_DESIGN)
    design.update(copy.deepcopy(layouts[chosen].get("design") or {}))
    if theme_design:
        design.update(validate_design_shape(theme_design))
    if overrides:
        design.update(validate_design_shape(overrides))
    design["layoutId"] = chosen
    return design


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def resolve_theme(
    registry: dict[str, Any],
    *,
    month: int,
    override_id: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> Theme:
    """Resolve the theme for a month with an optional weekly override."""
    themes = registry["themes"]
    monthly = registry.get("monthlyDefault") or {}

    if override_id:
        if override_id not in themes:
            raise ThemeError(f"unknown theme id: {override_id!r}")
        base_id = override_id
        mode = "weekly-override"
        expected_month = month
    else:
        base_id = monthly.get(str(month)) or monthly.get(month) or FALLBACK_THEME_ID
        if base_id not in themes:
            base_id = FALLBACK_THEME_ID
        mode = "monthly-default" if base_id != FALLBACK_THEME_ID else "fallback"
        expected_month = month

    if base_id not in themes:
        raise ThemeError(f"registry has no fallback theme {FALLBACK_THEME_ID!r}")

    record = copy.deepcopy(themes[base_id])
    tokens = copy.deepcopy(record.get("tokens") or {})
    applied: dict[str, Any] = {}

    if overrides:
        if not isinstance(overrides, dict):
            raise ThemeError("theme overrides must be an object")
        applied = copy.deepcopy(overrides)
        tokens = _deep_merge(tokens, applied)

    validate_token_shape(tokens, theme_id=base_id)

    return Theme(
        theme_id=base_id,
        label=str(record.get("label") or base_id),
        tokens=tokens,
        meta=record,
        month=expected_month,
        mode=mode,
        overrides_applied=applied,
        design=copy.deepcopy(record.get("design") or {}),
    )


_REQUIRED_TOKEN_PATHS = (
    ("background",),
    ("cardSurface",),
    ("cardBorder",),
    ("primaryText",),
    ("secondaryText",),
    ("heading",),
    ("headingAccent",),
    ("bannerSolid",),
    ("bannerGradient",),
    ("bannerText",),
    ("bannerMuted",),
    ("eyebrow",),
    ("badgeBackground",),
    ("badgeText",),
    ("badgeStrongBackground",),
    ("badgeStrongText",),
    ("link",),
    ("linkOnDark",),
    ("border",),
    ("mutedSurface",),
    ("dividerGradient",),
    ("footerAccent",),
    ("heroEmoji",),
    ("motifGlyphs",),
    ("decorationLine",),
    ("quickLinks", "background"),
    ("quickLinks", "heading"),
    ("quickLinks", "tileBackground"),
    ("quickLinks", "tileText"),
    ("tiles", "background"),
    ("tiles", "border"),
    ("tiles", "dateLabel"),
    ("tiles", "title"),
    ("tiles", "subtitle"),
    ("birthday", "background"),
    ("birthday", "border"),
    ("birthday", "name"),
    ("birthday", "date"),
    ("footer", "background"),
    ("footer", "text"),
)

_CALLOUT_KEYS = ("evergreen", "berry", "gold", "neutral", "ice")


def validate_token_shape(tokens: dict[str, Any], *, theme_id: str) -> None:
    missing: list[str] = []
    for path in _REQUIRED_TOKEN_PATHS:
        value: Any = tokens
        for key in path:
            if not isinstance(value, dict) or key not in value:
                missing.append(".".join(path))
                break
            value = value[key]
    for key in _CALLOUT_KEYS:
        callout = (tokens.get("callouts") or {}).get(key)
        if not isinstance(callout, dict) or not all(
            callout.get(field_name) for field_name in ("background", "border", "heading")
        ):
            missing.append(f"callouts.{key}")
    if missing:
        raise ThemeError(f"theme {theme_id!r} is missing tokens: {', '.join(sorted(set(missing)))}")


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    if not _HEX_RE.match(value):
        raise ThemeError(f"contrast check requires a hex colour, got {value!r}")
    digits = value[1:]
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return tuple(int(digits[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _channel(value: int) -> float:
    srgb = value / 255.0
    return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4


def relative_luminance(value: str) -> float:
    r, g, b = (_channel(c) for c in _hex_to_rgb(value))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(foreground: str, background: str) -> float:
    lighter = max(relative_luminance(foreground), relative_luminance(background))
    darker = min(relative_luminance(foreground), relative_luminance(background))
    return round((lighter + 0.05) / (darker + 0.05), 2)


def required_contrast_pairs(tokens: dict[str, Any]) -> list[dict[str, Any]]:
    """Key text/background pairs with the WCAG threshold each must meet."""
    pairs: list[tuple[str, str, str, float]] = [
        ("primary text on card surface", tokens["primaryText"], tokens["cardSurface"], 4.5),
        ("primary text on page background", tokens["primaryText"], tokens["background"], 4.5),
        ("secondary text on card surface", tokens["secondaryText"], tokens["cardSurface"], 4.5),
        ("secondary text on page background", tokens["secondaryText"], tokens["background"], 4.5),
        ("heading on card surface", tokens["heading"], tokens["cardSurface"], 3.0),
        ("accent heading on card surface", tokens["headingAccent"], tokens["cardSurface"], 4.5),
        ("banner text on banner solid", tokens["bannerText"], tokens["bannerSolid"], 4.5),
        ("banner muted text on banner solid", tokens["bannerMuted"], tokens["bannerSolid"], 4.5),
        ("eyebrow on banner solid", tokens["eyebrow"], tokens["bannerSolid"], 3.0),
        ("strong badge text on badge", tokens["badgeStrongText"], tokens["badgeStrongBackground"], 4.5),
        ("link on card surface", tokens["link"], tokens["cardSurface"], 4.5),
        ("link on page background", tokens["link"], tokens["background"], 4.5),
        ("quick-link tile text on tile", tokens["quickLinks"]["tileText"], tokens["quickLinks"]["tileBackground"], 4.5),
        ("quick-link heading on panel", tokens["quickLinks"]["heading"], tokens["quickLinks"]["background"], 4.5),
        ("link-on-dark on quick-link panel", tokens["linkOnDark"], tokens["quickLinks"]["background"], 4.5),
        ("date tile title on tile", tokens["tiles"]["title"], tokens["tiles"]["background"], 4.5),
        ("date tile label on tile", tokens["tiles"]["dateLabel"], tokens["tiles"]["background"], 4.5),
        ("date tile subtitle on tile", tokens["tiles"]["subtitle"], tokens["tiles"]["background"], 4.5),
        ("birthday name on birthday card", tokens["birthday"]["name"], tokens["birthday"]["background"], 4.5),
        ("birthday date on birthday card", tokens["birthday"]["date"], tokens["birthday"]["background"], 4.5),
        ("footer accent on footer", tokens["footerAccent"], tokens["footer"]["background"], 4.5),
        ("footer text on footer", tokens["footer"]["text"], tokens["footer"]["background"], 4.5),
    ]
    for key in _CALLOUT_KEYS:
        callout = tokens["callouts"][key]
        pairs.append((f"{key} callout heading", callout["heading"], callout["background"], 4.5))
        pairs.append((f"{key} callout body", tokens["primaryText"], callout["background"], 4.5))
    return [
        {
            "label": label,
            "foreground": fg,
            "background": bg,
            "minRatio": minimum,
            "ratio": contrast_ratio(fg, bg),
            "passes": contrast_ratio(fg, bg) >= minimum,
        }
        for label, fg, bg, minimum in pairs
    ]


def contrast_report(tokens: dict[str, Any]) -> list[dict[str, Any]]:
    return required_contrast_pairs(tokens)


def theme_manifest(theme: Theme, *, week: str, design: dict[str, Any] | None = None) -> dict[str, Any]:
    pairs = required_contrast_pairs(theme.tokens)
    return {
        "week": week,
        "themeId": theme.theme_id,
        "label": theme.label,
        "selectionMode": theme.mode,
        "month": theme.month,
        "overridesApplied": theme.overrides_applied,
        "seasonal": theme.meta.get("seasonal"),
        "description": theme.meta.get("description"),
        "decoration": theme.meta.get("decoration"),
        "design": design or {},
        "layoutId": (design or {}).get("layoutId"),
        "tokens": theme.tokens,
        "contrast": {
            "pairs": pairs,
            "failures": [p for p in pairs if not p["passes"]],
            "wcag": "AA (4.5:1 body, 3:1 large heading)",
        },
        "canvasCompatibility": {
            "inlineStylesOnly": True,
            "noExternalCss": True,
            "noJavaScript": True,
            "noBackgroundImages": True,
            "noExternalFonts": True,
            "gradientFallback": theme.tokens["bannerSolid"],
            "responsiveViaFlexWrap": True,
        },
    }


def command_self_test() -> int:
    registry = load_registry()
    assert "christmas-evergreen" in theme_ids(registry)
    assert "winter-wonderland" in theme_ids(registry)
    for required in (
        "autumn", "halloween", "thanksgiving", "valentines", "spring",
        "end-of-year", "classic-school", "custom",
    ):
        assert required in theme_ids(registry), required

    dec = resolve_theme(registry, month=12)
    assert dec.theme_id == "christmas-evergreen", dec.theme_id
    assert dec.mode == "monthly-default"

    override = resolve_theme(registry, month=12, override_id="winter-wonderland")
    assert override.theme_id == "winter-wonderland"
    assert override.mode == "weekly-override"

    custom = resolve_theme(
        registry, month=12, override_id="custom",
        overrides={"bannerSolid": "#123456", "callouts": {"gold": {"heading": "#4A3A08"}}},
    )
    assert custom.tokens["bannerSolid"] == "#123456"
    assert custom.tokens["callouts"]["gold"]["heading"] == "#4A3A08"
    # Deep merge leaves untouched sibling tokens intact.
    assert custom.tokens["callouts"]["gold"]["background"] == "#FBF5E2"

    assert contrast_ratio("#FFFFFF", "#000000") == 21.0
    assert contrast_ratio("#777777", "#777777") == 1.0

    for theme_id in theme_ids(registry):
        theme = resolve_theme(registry, month=1, override_id=theme_id)
        failures = [p for p in required_contrast_pairs(theme.tokens) if not p["passes"]]
        assert not failures, (theme_id, failures)
        assert set(theme.design) <= set(DESIGN_ENUMS) | set(DESIGN_NUMBERS), (theme_id, theme.design)
        if theme.design:
            validate_design_shape(theme.design)

    try:
        resolve_theme(registry, month=12, override_id="not-a-theme")
        raise AssertionError("expected ThemeError")
    except ThemeError:
        pass

    layouts = load_layout_registry()
    assert set(layout_ids(layouts)) == {
        "classic-editorial", "festive-magazine", "modern-classroom", "elegant-minimal",
    }, layout_ids(layouts)
    resolved = resolve_design(layouts, layout_id="modern-classroom")
    assert resolved["typography"] == "modern-sans"
    assert resolved["layoutId"] == "modern-classroom"
    overridden = resolve_design(
        layouts, layout_id="classic-editorial",
        theme_design={"ornament": "minimal"},
        overrides={"density": "spacious", "headingScale": 1.1},
    )
    assert overridden["ornament"] == "minimal"
    assert overridden["density"] == "spacious"
    assert overridden["headingScale"] == 1.1
    try:
        resolve_design(layouts, layout_id="not-a-layout")
        raise AssertionError("expected ThemeError")
    except ThemeError:
        pass
    try:
        resolve_design(layouts, overrides={"density": "enormous"})
        raise AssertionError("expected ThemeError")
    except ThemeError:
        pass
    try:
        resolve_design(layouts, overrides={"unknown": "value"})
        raise AssertionError("expected ThemeError")
    except ThemeError:
        pass

    print("PASS homeroom theme engine self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
