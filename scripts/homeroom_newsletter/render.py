"""Deterministic Canvas-safe renderer for the premium Homeroom newsletter.

Output is an HTML *fragment*: no ``<html>``, ``<head>``, ``<style>``,
``<script>``, external CSS, external fonts, or hosted images. Every visual
decision comes from the selected theme's semantic tokens plus the resolved
presentation design (layout preset + typography + density + accents).

The content model, renderer order, section ids, and text are independent of the
layout. A layout may change spacing, type, borders, and decoration only.
"""
from __future__ import annotations

import html as _html
from typing import Any

from .theme_engine import Theme

MAX_WIDTH = "920px"
# Print only: keep a card on one page where it fits. Inline because a
# Canvas fragment may not carry a <style> block.
_KEEP_TOGETHER = "break-inside:avoid;page-break-inside:avoid;"

FONT_STACKS: dict[str, dict[str, str]] = {
    "editorial-serif": {
        "heading": "Georgia, 'Times New Roman', serif",
        "body": "Arial, Helvetica, sans-serif",
    },
    "festive-display": {
        "heading": "Georgia, 'Times New Roman', serif",
        "body": "Verdana, Geneva, sans-serif",
    },
    "warm-sans": {
        "heading": "'Trebuchet MS', Verdana, Geneva, sans-serif",
        "body": "Verdana, Geneva, sans-serif",
    },
    "modern-sans": {
        "heading": "'Helvetica Neue', Helvetica, Arial, sans-serif",
        "body": "'Helvetica Neue', Helvetica, Arial, sans-serif",
    },
    "classic-print": {
        "heading": "Georgia, 'Times New Roman', serif",
        "body": "Georgia, 'Times New Roman', serif",
    },
    "elegant-serif": {
        "heading": "'Palatino Linotype', Palatino, 'Book Antiqua', Georgia, serif",
        "body": "Georgia, 'Times New Roman', serif",
    },
}

DENSITY = {
    "compact": {"gap": 14, "pad": 16, "inner": 10, "hero": 30, "lead": 15},
    "comfortable": {"gap": 22, "pad": 22, "inner": 14, "hero": 40, "lead": 16},
    "spacious": {"gap": 30, "pad": 28, "inner": 18, "hero": 48, "lead": 17},
}


def esc(value: Any) -> str:
    return _html.escape(str(value), quote=True)


def _style(**kwargs: Any) -> str:
    return ";".join(f"{key.replace('_', '-')}: {value}" for key, value in kwargs.items() if value)


def _flex() -> str:
    # The validator requires flex containers to wrap for narrow screens.
    return "display: flex;flex-wrap: wrap;"


def _fonts(model: dict[str, Any]) -> dict[str, str]:
    return FONT_STACKS.get(model["design"].get("typography"), FONT_STACKS["editorial-serif"])


def _density(model: dict[str, Any]) -> dict[str, int]:
    return DENSITY.get(model["design"].get("density"), DENSITY["comfortable"])


def _radius(model: dict[str, Any], base: int) -> int:
    style = model["design"].get("radius")
    if style == "square":
        return max(4, min(base, 8))
    if style == "round":
        return max(base, 18)
    border = model["design"].get("border")
    if border == "defined":
        return base + 2
    if border == "none":
        return 0
    return base


def _border(model: dict[str, Any]) -> tuple[int, str]:
    style = model["design"].get("border")
    if style == "none":
        return 0, "transparent"
    if style == "hairline":
        return 1, model["theme"].tokens["border"]
    if style == "defined":
        return 2, model["theme"].tokens["border"]
    return 1, model["theme"].tokens["cardBorder"]


def _accent_css(model: dict[str, Any], color: str) -> str:
    style = model["design"].get("sectionAccent")
    if style == "left-rule":
        return f"border-left:6px solid {color};"
    if style == "top-rule":
        return f"border-top:6px solid {color};"
    return ""


def _accent_marker(model: dict[str, Any], color: str) -> str:
    if model["design"].get("sectionAccent") != "badge":
        return ""
    return (
        f'<div aria-hidden="true" data-hn-decoration="section-accent" '
        f'style="width:34px;height:4px;border-radius:2px;background:{color};'
        f'margin:0 0 10px;"></div>'
    )


def _page_background(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    treatment = model["design"].get("background")
    if treatment == "crisp":
        return "#FFFFFF"
    if treatment == "wash":
        return f"linear-gradient(180deg, {tokens['background']} 0%, {tokens['mutedSurface']} 100%)"
    return tokens["background"]


def _page_background_color(model: dict[str, Any]) -> str:
    if model["design"].get("background") == "crisp":
        return "#FFFFFF"
    return model["theme"].tokens["background"]


def _heading_tracking(model: dict[str, Any]) -> str:
    return "0.6px" if model["design"].get("headingTracking") == "airy" else "0"


def _h1_size(model: dict[str, Any]) -> int:
    scale = float(model["design"].get("headingScale") or 1)
    base = 38 if model["design"].get("typography") == "festive-display" else 34
    return max(28, round(base * scale))


def _h2_size(model: dict[str, Any], base: int = 22) -> int:
    scale = float(model["design"].get("headingScale") or 1)
    return max(16, round(base * scale))


def _h2(
    text: str,
    model: dict[str, Any],
    *,
    color: str | None = None,
    on_dark: bool = False,
    badge: str | None = None,
    base_size: int = 22,
) -> str:
    tokens = model["theme"].tokens
    heading_color = color or (tokens["bannerText"] if on_dark else tokens["heading"])
    badge_html = ""
    if badge:
        badge_html = (
            f'<span style="display:inline-block;margin-left:10px;padding:3px 9px;'
            f'border-radius:999px;background:{tokens["badgeStrongBackground"]};'
            f'color:{tokens["badgeStrongText"]};font-size:12px;letter-spacing:1px;'
            f'vertical-align:middle;font-weight:bold;">{esc(badge)}</span>'
        )
    return (
        _accent_marker(model, tokens["headingAccent"])
        + f'<h2 style="margin:0 0 14px;color:{heading_color};'
        f'font-size:{_h2_size(model, base_size)}px;font-family:{_fonts(model)["heading"]};'
        f'letter-spacing:{_heading_tracking(model)};line-height:1.25;">{esc(text)}{badge_html}</h2>'
    )


def _feature_badge(model: dict[str, Any], section_id: str) -> str | None:
    return "THIS WEEK" if section_id in model.get("highlightSections", []) else None


def _callout(
    model: dict[str, Any],
    section_id: str,
    inner: str,
    *,
    tone: str = "neutral",
    margin_bottom: str | None = None,
) -> str:
    tokens = model["theme"].tokens
    d = _density(model)
    callout = tokens["callouts"][tone]
    _width, border_color = _border(model)
    return (
        f'<div data-hn-section="{section_id}" style="background:{callout["background"]};'
        f'{_KEEP_TOGETHER}border:{_width}px solid {border_color};'
        f'border-left:6px solid {callout["border"]};border-radius:{_radius(model, 14)}px;'
        f'padding:{d["pad"]}px;margin-bottom:{margin_bottom or str(d["gap"]) + "px"};">{inner}</div>'
    )


def _panel(
    model: dict[str, Any],
    section_id: str,
    inner: str,
    *,
    background: str | None = None,
    border: str | None = None,
    margin_bottom: str | None = None,
    padding: str | None = None,
    accent: str | None = None,
) -> str:
    tokens = model["theme"].tokens
    d = _density(model)
    width, border_color = _border(model)
    return (
        f'<div data-hn-section="{section_id}" style="background:{background or tokens["cardSurface"]};'
        f'{_KEEP_TOGETHER}border:{width}px solid {border or border_color};'
        f'{_accent_css(model, accent or tokens["headingAccent"])}'
        f'border-radius:{_radius(model, 16)}px;'
        f'padding:{padding or str(d["pad"]) + "px"};'
        f'margin-bottom:{margin_bottom or str(d["gap"]) + "px"};">{inner}</div>'
    )


def _hero_ornament(model: dict[str, Any]) -> str:
    """One restrained ornament. Text glyph only; never clip art."""
    t = model["theme"].tokens
    level = model["design"].get("ornament")
    motif = t.get("motifGlyphs") or ["✦"]
    glyph = "✦" if "✦" in motif else motif[0]
    if level == "minimal":
        return (
            f'<div aria-hidden="true" data-hn-decoration="ornament" style="margin-bottom:14px;line-height:1;">'
            f'<span style="display:inline-block;width:42px;height:1px;background:{t["eyebrow"]};'
            f'opacity:0.75;vertical-align:middle;"></span></div>'
        )
    width = "72px" if level == "festive" else "54px"
    glyph_size = "18px" if level == "festive" else "15px"
    rule = (
        f'<span style="display:inline-block;width:{width};height:1px;'
        f'background:{t["eyebrow"]};opacity:0.75;vertical-align:middle;"></span>'
    )
    return (
        f'<div aria-hidden="true" data-hn-decoration="ornament" style="margin-bottom:14px;line-height:1;">'
        f'{rule}<span style="display:inline-block;margin:0 14px;color:{t["eyebrow"]};'
        f'font-size:{glyph_size};vertical-align:middle;">{esc(glyph)}</span>{rule}</div>'
    )


def _note(
    model: dict[str, Any],
    section_id: str,
    inner: str,
    *,
    margin_bottom: str | None = None,
) -> str:
    """Second-level note: hairline rule and quiet title, no card chrome."""
    t = model["theme"].tokens
    d = _density(model)
    return (
        f'<div data-hn-section="{section_id}" style="{_KEEP_TOGETHER}'
        f'border-top:1px solid {t["border"]};padding:{d["inner"]}px 2px 6px;'
        f'margin-bottom:{margin_bottom or str(d["gap"]) + "px"};">{inner}</div>'
    )


def _note_h2(text: str, model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    return (
        f'<h2 style="margin:0 0 10px;color:{t["heading"]};font-size:{_h2_size(model, 18)}px;'
        f'font-family:{_fonts(model)["heading"]};line-height:1.3;">{esc(text)}</h2>'
    )


def _divider(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    style = model["design"].get("divider")
    if style == "none":
        return ""
    if style == "hairline":
        return (
            f'<div aria-hidden="true" data-hn-decoration="divider" '
            f'style="height:1px;background:{t["border"]};margin:0 0 24px;"></div>'
        )
    if style == "double":
        return (
            f'<div aria-hidden="true" data-hn-decoration="divider" '
            f'style="height:4px;border-top:2px solid {t["eyebrow"]};'
            f'border-bottom:1px solid {t["dividerGradient"].split(",")[-1].strip().split(" ")[0]};'
            f'margin:0 0 24px;"></div>'
        )
    return (
        f'<div aria-hidden="true" data-hn-decoration="divider" '
        f'style="height:6px;border-radius:3px;margin:0 0 24px;'
        f'background:{t["dividerGradient"]};background-color:{t["bannerSolid"]};"></div>'
    )


def render_hero(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    hero = model["hero"]
    d = _density(model)
    align = model["design"].get("heroAlign") or "center"
    text_align = "left" if align == "left" else "center"
    return (
        f'<div data-hn-section="hero-banner" data-contrast-bg="{t["bannerSolid"]}" '
        f'style="background:{t["bannerSolid"]};'
        f'background:{t["bannerGradient"]};background-color:{t["bannerSolid"]};'
        f'{_KEEP_TOGETHER}padding:{d["hero"]}px 26px '
        f'{max(24, d["hero"] - 8)}px;border-radius:{_radius(model, 22)}px;'
        f'color:{t["bannerText"]};text-align:{text_align};margin-bottom:8px;">'
        f'{_hero_ornament(model)}'
        f'<div style="font-size:13px;letter-spacing:2.4px;font-weight:bold;color:{t["eyebrow"]};'
        f'margin-bottom:10px;">{esc(hero["eyebrow"])}</div>'
        f'<h1 style="margin:0;font-size:{_h1_size(model)}px;line-height:1.12;'
        f'color:{t["bannerText"]};font-family:{_fonts(model)["heading"]};'
        f'letter-spacing:{_heading_tracking(model)};">{esc(hero["title"])}</h1>'
        f'<p style="margin:10px 0 0;font-size:{d["lead"] + 2}px;color:{t["bannerMuted"]};">'
        f'{esc(hero["tagline"])}</p>'
        f'<div style="margin-top:18px;font-size:12px;letter-spacing:1.4px;'
        f'color:{t["bannerMuted"]};">'
        f'<span>{esc(hero["yearBadge"])}</span>'
        f'<span aria-hidden="true" style="display:inline-block;margin:0 9px;color:{t["eyebrow"]};">·</span>'
        f'<span>{esc(hero["weekBadge"])}</span></div>'
        f'<div style="margin-top:16px;">'
        f'<span style="display:inline-block;background:{t["badgeStrongBackground"]};'
        f'color:{t["badgeStrongText"]};padding:8px 18px;border-radius:999px;font-size:12px;'
        f'letter-spacing:1.2px;font-weight:bold;">{esc(hero["badge"])}</span></div></div>'
        f'{_divider(model)}'
    )


def render_greeting(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    d = _density(model)
    greeting = model["greeting"]
    paragraphs = "".join(
        f'<p style="font-size:{d["lead"]}px;margin:10px 0 0;">{esc(p)}</p>'
        for p in greeting["paragraphs"]
    )
    width, border_color = _border(model)
    return (
        f'<div data-hn-section="teacher-greeting" style="background:{t["cardSurface"]};'
        f'{_KEEP_TOGETHER}border:{width}px solid {border_color};'
        f'{_accent_css(model, t["headingAccent"])}border-radius:{_radius(model, 14)}px;'
        f'padding:{d["pad"]}px;margin-bottom:{d["gap"]}px;">'
        f'<p style="font-size:{d["lead"]}px;margin:0;"><strong>{esc(greeting["salutation"])}</strong></p>'
        f'{paragraphs}</div>'
    )


def _date_tile(item: dict[str, Any], model: dict[str, Any]) -> str:
    t = model["theme"].tokens["tiles"]
    heading = model["theme"].tokens["headingAccent"]
    d = _density(model)
    layout = model["design"].get("dateLayout")
    highlight = bool(item.get("highlight"))
    tile_border = f"2px solid {heading}" if highlight else f'{_border(model)[0]}px solid {t["border"]}'
    label = esc(item["dateLabel"])
    time_html = (
        f'<div style="font-size:13px;color:{t["subtitle"]};margin-top:4px;">{esc(item["time"])}</div>'
        if item.get("time") else ""
    )
    note_html = (
        f'<div style="font-size:12px;color:{t["subtitle"]};margin-top:4px;">{esc(item["note"])}</div>'
        if item.get("note") else ""
    )
    if layout == "list":
        return (
            f'<div style="flex:1 1 100%;background:{t["background"]};border:{tile_border};'
            f'border-radius:{_radius(model, 10)}px;padding:{d["inner"]}px;box-sizing:border-box;'
            f'{_flex()}align-items:baseline;gap:4px 18px;">'
            f'<div style="flex:0 0 210px;font-size:12px;letter-spacing:0.35px;font-weight:bold;'
            f'color:{t["dateLabel"]};">{label}</div>'
            f'<div style="flex:1 1 240px;font-size:16px;color:{t["title"]};line-height:1.35;">'
            f'{esc(item["event"])}{time_html}{note_html}</div></div>'
        )
    if layout == "magazine":
        return (
            f'<div style="flex:1 1 {("300px" if item.get("wide") else "210px")};background:{t["background"]};'
            f'border:{tile_border};border-top:5px solid {t["dateLabel"]};'
            f'border-radius:{_radius(model, 12)}px;padding:{d["inner"] + 2}px;box-sizing:border-box;">'
            f'<div style="font-size:12px;letter-spacing:0.6px;font-weight:bold;color:{t["dateLabel"]};'
            f'text-transform:uppercase;">{label}</div>'
            f'<div style="font-size:18px;color:{t["title"]};margin-top:5px;line-height:1.25;'
            f'font-family:{_fonts(model)["heading"]};">{esc(item["event"])}</div>{time_html}{note_html}</div>'
        )
    return (
        f'<div style="flex:1 1 {("260px" if item.get("wide") else "180px")};background:{t["background"]};'
        f'border:{tile_border};border-radius:{_radius(model, 12)}px;padding:{d["inner"]}px;'
        f'box-sizing:border-box;">'
        f'<div style="font-size:12px;letter-spacing:0.35px;font-weight:bold;color:{t["dateLabel"]};">'
        f'{label}</div>'
        f'<div style="font-size:16px;color:{t["title"]};margin-top:5px;line-height:1.35;">'
        f'{esc(item["event"])}</div>{time_html}{note_html}</div>'
    )


def render_important_dates(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    tiles = "".join(_date_tile(item, model) for item in model["importantDates"])
    inner = (
        f'{_h2("Important Dates", model, badge=_feature_badge(model, "important-dates"))}'
        f'<div style="{_flex()}gap:10px;">{tiles}</div>'
    )
    return _panel(
        model, "important-dates", inner,
        background=t["callouts"]["gold"]["background"],
        border=t["callouts"]["gold"]["border"],
        accent=t["callouts"]["gold"]["border"],
    )


def render_motto(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    motto = model["motto"]
    style = model["design"].get("motto")
    d = _density(model)
    if style == "card":
        background = t["cardSurface"]
        border = f'1px solid {t["border"]}'
        title_color = t["heading"]
        body_color = t["primaryText"]
        kicker = t["headingAccent"]
    elif style == "outline":
        background = "transparent"
        border = f'2px solid {t["headingAccent"]}'
        title_color = t["heading"]
        body_color = t["primaryText"]
        kicker = t["headingAccent"]
    else:
        background = t["bannerSolid"]
        border = "0 solid transparent"
        title_color = t["bannerText"]
        body_color = t["bannerMuted"]
        kicker = t["eyebrow"]
    return (
        f'<div data-hn-section="class-motto" data-contrast-bg="{t["bannerSolid"]}" '
        f'style="background:{background};{_KEEP_TOGETHER}color:{body_color};'
        f'border:{border};border-radius:{_radius(model, 16)}px;'
        f'padding:{d["pad"] + 4}px {d["pad"]}px;text-align:center;'
        f'margin-bottom:{d["gap"] + 2}px;">'
        f'<div style="font-size:12px;letter-spacing:3px;font-weight:bold;color:{kicker};'
        f'margin-bottom:8px;">CLASS 4A · LEVEL UP TOGETHER</div>'
        f'<h2 style="margin:0 0 8px;color:{title_color};font-size:{_h2_size(model)}px;'
        f'line-height:1.35;font-family:{_fonts(model)["heading"]};">'
        f'{esc(motto["title"])}</h2>'
        f'<p style="font-size:17px;line-height:1.5;color:{body_color};margin:0;">'
        f'<em>{esc(motto["motto"])}</em></p>'
        f'<p style="font-size:14px;line-height:1.6;color:{body_color};margin:10px auto 0;'
        f'max-width:680px;">{esc(motto["description"])}</p></div>'
    )


def render_birthdays(model: dict[str, Any]) -> str:
    birthdays = model["birthdays"]
    if not birthdays.get("entries"):
        return ""
    t = model["theme"].tokens
    d = _density(model)
    month_label = birthdays.get("monthLabel") or "Student"
    shoutout_html = ""
    if birthdays.get("shoutout"):
        shoutout_html = (
            f'<p style="margin:0 0 14px;font-size:15px;color:{t["birthday"]["date"]};">'
            f'<span aria-hidden="true" data-hn-decoration="birthday">🎂</span> {esc(birthdays["shoutout"])}</p>'
        )
    cards = []
    for entry in birthdays["entries"]:
        when = entry["dateLabel"]
        if entry.get("isWeekend") and entry.get("weekdayLabel"):
            when = f'{entry["weekdayLabel"]}, {when}'
        cards.append(
            f'<div style="flex:1 1 100%;background:{t["birthday"]["background"]};'
            f'border:1px solid {t["birthday"]["border"]};border-radius:{_radius(model, 18)}px;'
            f'padding:{d["inner"] + 6}px {d["inner"] + 10}px;'
            f'box-sizing:border-box;{_flex()}align-items:center;'
            f'justify-content:space-between;gap:8px 18px;">'
            f'<div style="{_flex()}align-items:center;gap:14px;min-width:0;">'
            f'<span aria-hidden="true" data-hn-decoration="birthday" style="font-size:26px;">🎉</span>'
            f'<span style="font-size:24px;color:{t["birthday"]["name"]};'
            f'font-family:{_fonts(model)["heading"]};">{esc(entry["name"])}</span></div>'
            f'<div style="font-size:15px;color:{t["birthday"]["date"]};letter-spacing:0.4px;">'
            f'{esc(when)}</div></div>'
        )
    inner = (
        f'{_h2(month_label + " Birthdays", model, color=t["birthday"]["name"], badge=_feature_badge(model, "birthdays"))}'
        f'{shoutout_html}<div style="{_flex()}gap:12px;">{"".join(cards)}</div>'
    )
    return _panel(model, "birthdays", inner, border=t["birthday"]["border"], accent=t["birthday"]["name"])


def render_expectations(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    d = _density(model)
    data = model["expectations"]
    items = data["expectations"]
    midpoint = (len(items) + 1) // 2
    columns = []
    for chunk in (items[:midpoint], items[midpoint:]):
        bullets = "".join(
            f'<p style="margin:0 0 9px;font-size:{d["lead"]}px;line-height:1.5;">'
            f'<strong style="color:{tokens["heading"]};">{esc(item["label"])}:</strong> '
            f'<span style="color:{tokens["primaryText"]};">{esc(item["text"])}</span></p>'
            for item in chunk
        )
        columns.append(f'<div style="flex:1 1 280px;min-width:240px;">{bullets}</div>')
    inner = (
        f'{_h2(data["title"], model, badge=_feature_badge(model, "building-strong-habits"))}'
        f'<p style="margin:0 0 14px;font-size:{d["lead"]}px;">{esc(data["intro"])}</p>'
        f'<div style="{_flex()}gap:18px;">{"".join(columns)}</div>'
        f'<p style="margin:14px 0 0;font-size:{d["lead"]}px;">{esc(data["closing"])}</p>'
    )
    return _callout(model, "building-strong-habits", inner, tone="neutral")


def render_behavior_tracker(model: dict[str, Any]) -> str:
    data = model["behaviorTracker"]
    d = _density(model)
    rules = "".join(
        f'<li style="margin:7px 0;font-size:{d["lead"]}px;line-height:1.5;">{esc(rule)}</li>'
        for rule in data["rules"]
    )
    inner = (
        f'{_h2(data["title"], model, badge=_feature_badge(model, "behavior-tracker"))}'
        f'<p style="margin:0 0 10px;font-size:{d["lead"]}px;">{esc(data["body"])}</p>'
        f'<p style="margin:0 0 10px;font-size:{d["lead"]}px;">{esc(data["leadIn"])}</p>'
        f'<ul style="margin:0 0 12px;padding-left:22px;">{rules}</ul>'
        f'<p style="margin:0;font-size:{d["lead"]}px;"><strong>{esc(data["note"])}</strong></p>'
    )
    return _callout(model, "behavior-tracker", inner, tone="evergreen")


def _routine_row(emoji: str, title: str, body_html: str, model: dict[str, Any], *, last: bool = False) -> str:
    tokens = model["theme"].tokens
    d = _density(model)
    border = "" if last else f"border-bottom:1px solid {tokens['cardBorder']};"
    return (
        f'<div style="padding:0 0 11px;margin:0 0 11px;{border}">'
        f'<p style="margin:0;font-size:{d["lead"]}px;line-height:1.55;">'
        f'<strong style="color:{tokens["heading"]};">{esc(emoji)} {esc(title)}.</strong> '
        f'<span style="color:{tokens["primaryText"]};">{body_html}</span></p></div>'
    )


def render_routines(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    routines = model["routines"]
    snack = model["snacksAndLunch"]
    lunch = snack["lunchbox"]
    snack_body = (
        f'{esc(snack["paragraphs"][0])} Families may order school lunches through '
        f'<a href="{esc(lunch["linkUrl"])}" target="_blank" rel="noopener" '
        f'style="color:{tokens["link"]};text-decoration:underline;">{esc(lunch["linkLabel"])}</a>. '
        f'For questions, contact My Hot Lunchbox at <strong>{esc(lunch["phone"])}</strong> or '
        f'<a href="mailto:{esc(lunch["email"])}" style="color:{tokens["link"]};text-decoration:underline;">'
        f'{esc(lunch["email"])}</a>.'
    )

    left_rows = [
        _routine_row(item["emoji"], item["title"], esc(item["body"]), model)
        for item in routines["items"]
    ]
    right_rows = [
        _routine_row("🥪", snack["title"], snack_body, model),
        _routine_row(
            model["morningReadiness"]["emoji"],
            model["morningReadiness"]["title"],
            esc(model["morningReadiness"]["body"]),
            model,
        ),
        _routine_row(
            model["readingAtHome"]["emoji"],
            model["readingAtHome"]["title"],
            esc(model["readingAtHome"]["body"]),
            model,
            last=True,
        ),
    ]
    # Drop the trailing divider on the last row of the first column.
    left_rows[-1] = left_rows[-1].replace(
        f"border-bottom:1px solid {tokens['cardBorder']};", ""
    )
    inner = (
        f'{_h2(routines["title"], model, badge=_feature_badge(model, "classroom-routines"))}'
        f'<div style="{_flex()}gap:18px;">'
        f'<div style="flex:1 1 280px;min-width:240px;">{"".join(left_rows)}</div>'
        f'<div style="flex:1 1 280px;min-width:240px;">{"".join(right_rows)}</div>'
        f'</div>'
    )
    return _panel(model, "classroom-routines", inner)


def render_water_bottles(model: dict[str, Any]) -> str:
    data = model["waterBottles"]
    d = _density(model)
    body = "".join(f'<p style="margin:0 0 9px;font-size:{d["lead"]}px;">{esc(p)}</p>' for p in data["body"])
    inner = f'{_h2(data["title"], model, badge=_feature_badge(model, "water-bottles-drinks"))}{body}'
    return _callout(model, "water-bottles-drinks", inner, tone="ice")


def render_carpool(model: dict[str, Any]) -> str:
    data = model["carpool"]
    tokens = model["theme"].tokens
    d = _density(model)
    rules = "".join(
        f'<li style="margin:6px 0;font-size:14px;line-height:1.5;">{esc(rule)}</li>'
        for rule in data["rules"]
    )
    inner = (
        f'{_h2(data["title"], model, badge=_feature_badge(model, "carpool"))}'
        f'<div style="{_flex()}gap:12px;margin-bottom:12px;">'
        f'<div style="flex:1 1 220px;background:{tokens["cardSurface"]};border:1px solid '
        f'{tokens["cardBorder"]};border-radius:{_radius(model, 12)}px;padding:{d["inner"]}px;">'
        f'<div style="font-size:12px;letter-spacing:1px;font-weight:bold;color:{tokens["headingAccent"]};">'
        f'MORNING K–5</div><div style="font-size:18px;color:{tokens["heading"]};margin-top:4px;">'
        f'{esc(data["morningTime"])}</div></div>'
        f'<div style="flex:1 1 220px;background:{tokens["cardSurface"]};border:1px solid '
        f'{tokens["cardBorder"]};border-radius:{_radius(model, 12)}px;padding:{d["inner"]}px;">'
        f'<div style="font-size:12px;letter-spacing:1px;font-weight:bold;color:{tokens["headingAccent"]};">'
        f'AFTERNOON K–5</div><div style="font-size:18px;color:{tokens["heading"]};margin-top:4px;">'
        f'{esc(data["afternoonTime"])}</div></div></div>'
        f'<ul style="margin:0;padding-left:20px;">{rules}</ul>'
    )
    return _callout(model, "carpool", inner, tone="berry")


def render_attendance(model: dict[str, Any]) -> str:
    data = model["attendance"]
    d = _density(model)
    inner = (
        f'{_h2(data["title"], model, badge=_feature_badge(model, "attendance"))}'
        f'<p style="margin:0;font-size:{d["lead"]}px;">{esc(data["body"])}</p>'
    )
    return _callout(model, "attendance", inner, tone="neutral")


def render_holiday(model: dict[str, Any]) -> str:
    data = model["holidayTrackOut"]
    tokens = model["theme"].tokens
    d = _density(model)
    items = "".join(
        f'<li style="margin:7px 0;font-size:{d["lead"]}px;line-height:1.5;">{esc(item)}</li>'
        for item in data["items"]
    )
    inner = (
        f'{_h2(data["title"], model, badge=_feature_badge(model, "holiday-track-out"))}'
        f'<p style="margin:0 0 10px;font-size:{d["lead"]}px;">{esc(data["lead"])}</p>'
        f'<ul style="margin:0 0 12px;padding-left:22px;">{items}</ul>'
        f'<p style="margin:0;font-size:{d["lead"]}px;color:{tokens["heading"]};">'
        f'<strong>{esc(data["closing"])}</strong></p>'
    )
    return _callout(model, "holiday-track-out", inner, tone="gold")


def render_science_notes(model: dict[str, Any]) -> str:
    data = model["scienceHistoryNotes"]
    d = _density(model)
    body = "".join(f'<p style="margin:0 0 9px;font-size:{d["lead"]}px;">{esc(p)}</p>' for p in data["body"])
    inner = f'{_note_h2(data["title"], model)}{body}'
    return _note(model, "science-history-notes", inner)


def render_emergency(model: dict[str, Any]) -> str:
    data = model["emergency"]
    d = _density(model)
    body = "".join(f'<p style="margin:0 0 8px;font-size:{d["lead"]}px;">{esc(p)}</p>' for p in data["paragraphs"])
    inner = f'{_note_h2(data["title"], model)}{body}'
    return _note(model, "emergency-alerts", inner)


def render_canvas(model: dict[str, Any]) -> str:
    data = model["canvas"]
    tokens = model["theme"].tokens
    d = _density(model)
    checklist = "".join(
        f'<li style="margin:0 0 6px;font-size:{d["lead"]}px;">'
        f'<span aria-hidden="true" data-hn-decoration="check" style="display:inline-block;width:18px;'
        f'color:{tokens["headingAccent"]};font-weight:bold;">✓</span>{esc(item)}</li>'
        for item in data["capabilities"]
    )
    inner = (
        f'{_h2(data["title"], model, badge=_feature_badge(model, "canvas-communication"))}'
        f'<p style="margin:0 0 12px;font-size:{d["lead"]}px;">{esc(data["intro"])}</p>'
        f'<div style="background:{tokens["cardSurface"]};border:1px solid {tokens["cardBorder"]};'
        f'border-radius:{_radius(model, 10)}px;padding:{d["inner"]}px {d["inner"] + 4}px;">'
        f'<ul style="margin:0;padding:0;list-style:none;">{checklist}</ul></div>'
        f'<p style="margin:14px 0 0;">'
        f'<a href="{esc(data["buttonUrl"])}" target="_blank" rel="noopener" '
        f'style="display:inline-block;background:{tokens["quickLinks"]["background"]};'
        f'color:{tokens["quickLinks"]["heading"]};padding:11px 20px;border-radius:8px;'
        f'text-decoration:none;font-weight:bold;font-size:15px;min-height:44px;box-sizing:border-box;">'
        f'{esc(data["buttonLabel"])}</a></p>'
    )
    return _callout(model, "canvas-communication", inner, tone="ice")


def render_quick_links(model: dict[str, Any]) -> str:
    data = model["quickLinks"]
    tokens = model["theme"].tokens
    ql = tokens["quickLinks"]
    d = _density(model)
    style = model["design"].get("quickLinks")
    if style == "light-panel":
        background = tokens["mutedSurface"]
        heading = tokens["heading"]
        border = f'1px solid {tokens["border"]}'
    elif style == "outline":
        background = tokens["cardSurface"]
        heading = tokens["heading"]
        border = f'2px solid {tokens["headingAccent"]}'
    else:
        background = ql["background"]
        heading = ql["heading"]
        border = "0 solid transparent"
    links = []
    for link in data["links"]:
        links.append(
            f'<a href="{esc(link["url"])}" target="_blank" rel="noopener" '
            f'style="display:inline-block;background:{ql["tileBackground"]};color:{ql["tileText"]};'
            f'border:1px solid {ql["tileBorder"]};padding:8px 12px;border-radius:{_radius(model, 8)}px;'
            f'text-decoration:none;font-size:13.5px;min-height:44px;box-sizing:border-box;'
            f'line-height:1.4;">{esc(link["label"])}</a>'
        )
    inner = (
        f'<h2 style="margin:0 0 16px;color:{heading};font-size:{_h2_size(model)}px;'
        f'font-family:{_fonts(model)["heading"]};">'
        f'<span aria-hidden="true" data-hn-decoration="link-icon">🔗</span> {esc(data["title"])}</h2>'
        f'<div style="{_flex()}gap:9px;">{"".join(links)}</div>'
    )
    return (
        f'<div data-hn-section="family-quick-links" style="background:{background};'
        f'{_KEEP_TOGETHER}border:{border};border-radius:{_radius(model, 16)}px;'
        f'padding:{d["pad"]}px;margin-bottom:{d["gap"]}px;">{inner}</div>'
    )


def render_contact(model: dict[str, Any]) -> str:
    data = model["contact"]
    d = _density(model)
    body = "".join(f'<p style="margin:0 0 9px;font-size:{d["lead"]}px;">{esc(p)}</p>' for p in data["body"])
    inner = f'{_h2(data["title"], model, badge=_feature_badge(model, "contact-guidance"))}{body}'
    return _callout(model, "contact-guidance", inner, tone="neutral")


def render_teacher_note(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    d = _density(model)
    note = model["teacherNote"]
    paragraphs = "".join(
        f'<p style="margin:10px 0 0;font-size:{d["lead"]}px;">{esc(p)}</p>' for p in note["paragraphs"]
    )
    inner = (
        f'<h2 style="margin:0 0 10px;color:{tokens["callouts"]["gold"]["heading"]};'
        f'font-size:{_h2_size(model)}px;font-family:{_fonts(model)["heading"]};">'
        f'<span aria-hidden="true" data-hn-decoration="note-icon">⭐</span> {esc(note["title"])}</h2>'
        f'<p style="margin:0;font-size:{d["lead"]}px;"><strong>{esc(note.get("salutation", "Hound Families,"))}</strong></p>'
        f'{paragraphs}'
    )
    return _panel(
        model, "teacher-note", inner,
        background=tokens["callouts"]["gold"]["background"],
        border=tokens["callouts"]["gold"]["border"],
        accent=tokens["callouts"]["gold"]["border"],
    )


def render_footer(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    footer = model["footer"]
    style = model["design"].get("footer")
    rule = (
        f'border-top:1px solid {tokens["border"]};'
        if style in ("rule", "split") else ""
    )
    if style == "split":
        return (
            f'<div data-hn-print-footer="true" style="{rule}text-align:left;padding:22px 12px 6px;{_flex()}'
            f'align-items:center;justify-content:space-between;gap:12px 24px;">'
            f'<div><p style="font-size:16px;margin:8px 0;color:{tokens["footer"]["text"]};">'
            f'{esc(footer["thankYou"])}</p>'
            f'<p style="font-size:12px;margin:2px 0 0;color:{tokens["footer"]["text"]};">'
            f'Class 4A · {esc(footer["schoolYear"])}</p></div>'
            f'<div style="text-align:right;"><span aria-hidden="true" data-hn-decoration="footer" style="font-size:26px;">'
            f'{esc(footer["emoji"])}</span>'
            f'<p style="font-size:16px;margin:2px 0 0;color:{tokens["footerAccent"]};">'
            f'<strong>Kindly,<br>{esc(footer["signature"])}</strong></p></div></div>'
        )
    return (
        f'<div data-hn-print-footer="true" style="{rule}text-align:center;padding:22px 12px 6px;">'
        f'<div aria-hidden="true" data-hn-decoration="footer" style="font-size:26px;">{esc(footer["emoji"])}</div>'
        f'<div style="width:64px;height:1px;background:{tokens["eyebrow"]};'
        f'opacity:0.8;margin:2px auto 14px;"></div>'
        f'<p style="font-size:16px;margin:8px 0;color:{tokens["footer"]["text"]};">'
        f'{esc(footer["thankYou"])}</p>'
        f'<p style="font-size:16px;margin:0;color:{tokens["footerAccent"]};">'
        f'<strong>Kindly,<br>{esc(footer["signature"])}</strong></p>'
        f'<p style="font-size:12px;margin:10px 0 0;color:{tokens["footer"]["text"]};">'
        f'Class 4A · {esc(footer["schoolYear"])}</p></div>'
    )


RENDERERS = (
    render_hero,
    render_greeting,
    render_important_dates,
    render_motto,
    render_birthdays,
    render_expectations,
    render_behavior_tracker,
    render_routines,
    render_water_bottles,
    render_carpool,
    render_attendance,
    render_holiday,
    render_science_notes,
    render_emergency,
    render_canvas,
    render_quick_links,
    render_contact,
    render_teacher_note,
    render_footer,
)


def render_html(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    fonts = _fonts(model)
    design = model.get("design") or {}
    parts = [
        f'<div data-hn-theme="{model["theme"].theme_id}" data-hn-layout="{model["layout"]}" '
        f'data-hn-week="{model["meta"]["week"]}" '
        f'style="max-width:{MAX_WIDTH};margin:0 auto;padding:0 6px;'
        f'font-family:{fonts["body"]};color:{tokens["primaryText"]};line-height:1.55;'
        f'background:{_page_background(model)};background-color:{_page_background_color(model)};'
        f'-webkit-text-size-adjust:100%;">'
    ]
    parts.extend(render(model) for render in RENDERERS)
    parts.append("</div>")
    return "".join(parts)


def render_preview_document(fragment: str, *, title: str) -> str:
    """Local-only document wrapper for browser/print QA. Never sent to Canvas."""
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{esc(title)}</title></head>"
        "<body style=\"margin:0;padding:18px;background:#ffffff;\">"
        f"{fragment}</body></html>"
    )


def command_self_test() -> int:
    """Synthetic render smoke test; no real student data."""
    from scripts.canvas_llm_rollover.birthdays import Birthday
    from .content import build_model

    plan = {
        "week": "Q2W8",
        "quarter": "Q2",
        "weekNumber": 8,
        "title": "Q2W8 - December 7–11, 2026",
        "slug": "q2w8-december-7-11-2026",
        "dates": {"start": "2026-12-07", "end": "2026-12-11", "display": "December 7–11, 2026"},
        "theme": {"id": "christmas-evergreen"},
        "teacherGreeting": {"salutation": "Hound Families,", "paragraphs": ["A warm welcome."]},
        "importantDates": [{"dateLabel": "DECEMBER 10", "event": "Winter Performance", "time": "6:00–7:00 PM"}],
        "birthdays": {"source": "private-roster"},
        "teacherNote": {"title": "A Note from Mr. Reagan", "paragraphs": ["With appreciation."]},
    }
    model = build_model(plan, roster=[Birthday("Synthetic Student", 12, 12)])
    out = render_html(model)
    assert out.startswith("<div data-hn-theme=")
    assert 'data-hn-layout="classic-editorial"' in out
    assert "<h1" in out and out.count("<h1") == 1
    assert 'data-hn-section="family-quick-links"' in out
    assert out.count('data-hn-section=') == 18
    assert "Synthetic Student" in out
    assert "<script" not in out.lower() and "<style" not in out.lower()
    assert "{{" not in out
    # Determinism.
    assert out == render_html(build_model(plan, roster=[Birthday("Synthetic Student", 12, 12)]))
    # Every layout changes presentation while keeping the same section set.
    sections = sorted(__import__("re").findall(r'data-hn-section="([^"]+)"', out))
    for layout in ("classic-editorial", "festive-magazine", "modern-classroom", "elegant-minimal"):
        variant = build_model({**plan, "layout": layout}, roster=[Birthday("Synthetic Student", 12, 12)])
        variant_html = render_html(variant)
        assert f'data-hn-layout="{layout}"' in variant_html
        assert sorted(__import__("re").findall(r'data-hn-section="([^"]+)"', variant_html)) == sections
        assert "Synthetic Student" in variant_html
    print("PASS homeroom render self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
