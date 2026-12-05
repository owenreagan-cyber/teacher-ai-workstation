"""Deterministic Canvas-safe renderer for the premium Homeroom newsletter.

Output is an HTML *fragment*: no ``<html>``, ``<head>``, ``<style>``,
``<script>``, external CSS, external fonts, or hosted images. Every visual
decision comes from the selected theme's semantic tokens.
"""
from __future__ import annotations

import html as _html
from typing import Any

from .theme_engine import Theme

MAX_WIDTH = "920px"
FONT_STACK = "Arial, Helvetica, sans-serif"
# Print only: keep a card on one page where it fits. Inline because a
# Canvas fragment may not carry a <style> block.
_KEEP_TOGETHER = "break-inside:avoid;page-break-inside:avoid;"

FONT_DISPLAY = "Georgia, 'Times New Roman', serif"


def esc(value: Any) -> str:
    return _html.escape(str(value), quote=True)


def _style(**kwargs: Any) -> str:
    return ";".join(f"{key.replace('_', '-')}: {value}" for key, value in kwargs.items() if value)


def _h2(
    text: str,
    theme: Theme,
    *,
    color: str | None = None,
    on_dark: bool = False,
    badge: str | None = None,
) -> str:
    tokens = theme.tokens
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
        f'<h2 style="margin:0 0 14px;color:{heading_color};font-size:22px;font-family:{FONT_DISPLAY};'
        f'line-height:1.25;">{esc(text)}{badge_html}</h2>'
    )


def _feature_badge(model: dict[str, Any], section_id: str) -> str | None:
    return "THIS WEEK" if section_id in model.get("highlightSections", []) else None


def _callout(
    model: dict[str, Any],
    section_id: str,
    inner: str,
    *,
    tone: str = "neutral",
    margin_bottom: str = "22px",
) -> str:
    tokens = model["theme"].tokens
    callout = tokens["callouts"][tone]
    return (
        f'<div data-hn-section="{section_id}" style="background:{callout["background"]};'
        f'{_KEEP_TOGETHER}border-left:6px solid {callout["border"]};border-radius:14px;padding:22px;'
        f'margin-bottom:{margin_bottom};">{inner}</div>'
    )


def _panel(
    model: dict[str, Any],
    section_id: str,
    inner: str,
    *,
    background: str | None = None,
    border: str | None = None,
    margin_bottom: str = "22px",
    padding: str = "22px",
) -> str:
    tokens = model["theme"].tokens
    return (
        f'<div data-hn-section="{section_id}" style="background:{background or tokens["cardSurface"]};'
        f'{_KEEP_TOGETHER}border:1px solid {border or tokens["cardBorder"]};border-radius:16px;'
        f'padding:{padding};margin-bottom:{margin_bottom};">{inner}</div>'
    )


def _hero_ornament(t: dict[str, Any]) -> str:
    """Hairline rule with a single theme glyph: refined, never clip art."""
    motif = t.get("motifGlyphs") or ["✦"]
    glyph = "✦" if "✦" in motif else motif[0]
    rule = (
        f'<span style="display:inline-block;width:54px;height:1px;'
        f'background:{t["eyebrow"]};opacity:0.75;vertical-align:middle;"></span>'
    )
    return (
        f'<div aria-hidden="true" style="margin-bottom:14px;line-height:1;">'
        f'{rule}<span style="display:inline-block;margin:0 14px;color:{t["eyebrow"]};'
        f'font-size:15px;vertical-align:middle;">{esc(glyph)}</span>{rule}</div>'
    )


def _note(
    model: dict[str, Any],
    section_id: str,
    inner: str,
    *,
    margin_bottom: str = "22px",
) -> str:
    """Second-level note: hairline rule and quiet title, no card chrome.

    Keeps the section id and print keep-together, so validation and pagination
    behave exactly like the card sections.
    """
    t = model["theme"].tokens
    return (
        f'<div data-hn-section="{section_id}" style="{_KEEP_TOGETHER}'
        f'border-top:1px solid {t["border"]};padding:20px 2px 6px;'
        f'margin-bottom:{margin_bottom};">{inner}</div>'
    )


def _note_h2(text: str, theme: Theme) -> str:
    t = theme.tokens
    return (
        f'<h2 style="margin:0 0 10px;color:{t["heading"]};font-size:18px;'
        f'font-family:{FONT_DISPLAY};line-height:1.3;">{esc(text)}</h2>'
    )


def render_hero(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    hero = model["hero"]
    return (
        f'<div data-hn-section="hero-banner" data-contrast-bg="{t["bannerSolid"]}" '
        f'style="background:{t["bannerSolid"]};'
        f'background:{t["bannerGradient"]};{_KEEP_TOGETHER}padding:40px 26px 32px;border-radius:22px;'
        f'color:{t["bannerText"]};text-align:center;margin-bottom:8px;">'
        f'{_hero_ornament(t)}'
        f'<div style="font-size:13px;letter-spacing:2.4px;font-weight:bold;color:{t["eyebrow"]};'
        f'margin-bottom:10px;">{esc(hero["eyebrow"])}</div>'
        f'<h1 style="margin:0;font-size:34px;line-height:1.12;color:{t["bannerText"]};font-family:{FONT_DISPLAY};">'
        f'{esc(hero["title"])}</h1>'
        f'<p style="margin:10px 0 0;font-size:18px;color:{t["bannerMuted"]};">'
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
        f'<div style="height:6px;border-radius:3px;margin:0 0 24px;'
        f'background:{t["dividerGradient"]};background-color:{t["bannerSolid"]};"></div>'
    )


def render_greeting(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    greeting = model["greeting"]
    paragraphs = "".join(
        f'<p style="font-size:16px;margin:10px 0 0;">{esc(p)}</p>'
        for p in greeting["paragraphs"]
    )
    return (
        f'<div data-hn-section="teacher-greeting" style="background:{t["cardSurface"]};'
        f'{_KEEP_TOGETHER}border:1px solid {t["cardBorder"]};border-left:6px solid {t["headingAccent"]};'
        f'border-radius:14px;padding:22px;margin-bottom:22px;">'
        f'<p style="font-size:16px;margin:0;"><strong>{esc(greeting["salutation"])}</strong></p>'
        f'{paragraphs}</div>'
    )


def _date_tile(item: dict[str, Any], model: dict[str, Any]) -> str:
    t = model["theme"].tokens["tiles"]
    heading = model["theme"].tokens["headingAccent"]
    highlight = bool(item.get("highlight"))
    tile_border = f"2px solid {heading}" if highlight else f'1px solid {t["border"]}'
    label = esc(item["dateLabel"])
    time_html = (
        f'<div style="font-size:13px;color:{t["subtitle"]};margin-top:4px;">{esc(item["time"])}</div>'
        if item.get("time") else ""
    )
    note_html = (
        f'<div style="font-size:12px;color:{t["subtitle"]};margin-top:4px;">{esc(item["note"])}</div>'
        if item.get("note") else ""
    )
    return (
        f'<div style="flex:1 1 {("260px" if item.get("wide") else "180px")};background:{t["background"]};border:{tile_border};'
        f'border-radius:12px;padding:14px;box-sizing:border-box;">'
        f'<div style="font-size:12px;letter-spacing:0.35px;font-weight:bold;color:{t["dateLabel"]};">'
        f'{label}</div>'
        f'<div style="font-size:16px;color:{t["title"]};margin-top:5px;line-height:1.35;">'
        f'{esc(item["event"])}</div>{time_html}{note_html}</div>'
    )


def render_important_dates(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    tiles = "".join(_date_tile(item, model) for item in model["importantDates"])
    inner = (
        f'{_h2("Important Dates", model["theme"], badge=_feature_badge(model, "important-dates"))}'
        f'<div style="display:flex;flex-wrap:wrap;gap:10px;">{tiles}</div>'
    )
    return _panel(
        model, "important-dates", inner,
        background=t["callouts"]["gold"]["background"],
        border=t["callouts"]["gold"]["border"],
    )


def render_motto(model: dict[str, Any]) -> str:
    t = model["theme"].tokens
    motto = model["motto"]
    return (
        f'<div data-hn-section="class-motto" data-contrast-bg="{t["bannerSolid"]}" '
        f'style="background:{t["bannerSolid"]};'
        f'{_KEEP_TOGETHER}color:{t["bannerText"]};border-radius:16px;padding:26px 22px;text-align:center;'
        f'margin-bottom:24px;">'
        f'<div style="font-size:12px;letter-spacing:3px;font-weight:bold;color:{t["eyebrow"]};'
        f'margin-bottom:8px;">CLASS 4A · LEVEL UP TOGETHER</div>'
        f'<h2 style="margin:0 0 8px;color:{t["bannerText"]};font-size:22px;line-height:1.35;font-family:{FONT_DISPLAY};">'
        f'{esc(motto["title"])}</h2>'
        f'<p style="font-size:17px;line-height:1.5;color:{t["bannerMuted"]};margin:0;">'
        f'<em>{esc(motto["motto"])}</em></p>'
        f'<p style="font-size:14px;line-height:1.6;color:{t["bannerMuted"]};margin:10px auto 0;'
        f'max-width:680px;">{esc(motto["description"])}</p></div>'
    )


def render_birthdays(model: dict[str, Any]) -> str:
    birthdays = model["birthdays"]
    if not birthdays.get("entries"):
        return ""
    t = model["theme"].tokens
    month_label = birthdays.get("monthLabel") or "Student"
    shoutout_html = ""
    if birthdays.get("shoutout"):
        shoutout_html = (
            f'<p style="margin:0 0 14px;font-size:15px;color:{t["birthday"]["date"]};">'
            f'<span aria-hidden="true">🎂</span> {esc(birthdays["shoutout"])}</p>'
        )
    cards = []
    for entry in birthdays["entries"]:
        when = entry["dateLabel"]
        if entry.get("isWeekend") and entry.get("weekdayLabel"):
            when = f'{entry["weekdayLabel"]}, {when}'
        cards.append(
            f'<div style="flex:1 1 100%;background:{t["birthday"]["background"]};'
            f'border:1px solid {t["birthday"]["border"]};border-radius:18px;padding:20px 24px;'
            f'box-sizing:border-box;display:flex;flex-wrap:wrap;align-items:center;'
            f'justify-content:space-between;gap:8px 18px;">'
            f'<div style="display:flex;flex-wrap:wrap;align-items:center;gap:14px;min-width:0;">'
            f'<span aria-hidden="true" style="font-size:26px;">🎉</span>'
            f'<span style="font-size:24px;color:{t["birthday"]["name"]};'
            f'font-family:{FONT_DISPLAY};">{esc(entry["name"])}</span></div>'
            f'<div style="font-size:15px;color:{t["birthday"]["date"]};letter-spacing:0.4px;">'
            f'{esc(when)}</div></div>'
        )
    inner = (
        f'{_h2(month_label + " Birthdays", model["theme"], color=t["birthday"]["name"], badge=_feature_badge(model, "birthdays"))}'
        f'{shoutout_html}<div style="display:flex;flex-wrap:wrap;gap:12px;">{"".join(cards)}</div>'
    )
    return _panel(model, "birthdays", inner, border=t["birthday"]["border"])


def render_expectations(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    data = model["expectations"]
    items = data["expectations"]
    midpoint = (len(items) + 1) // 2
    columns = []
    for chunk in (items[:midpoint], items[midpoint:]):
        bullets = "".join(
            f'<p style="margin:0 0 9px;font-size:15px;line-height:1.5;">'
            f'<strong style="color:{tokens["heading"]};">{esc(item["label"])}:</strong> '
            f'<span style="color:{tokens["primaryText"]};">{esc(item["text"])}</span></p>'
            for item in chunk
        )
        columns.append(f'<div style="flex:1 1 280px;min-width:240px;">{bullets}</div>')
    inner = (
        f'{_h2(data["title"], model["theme"], badge=_feature_badge(model, "building-strong-habits"))}'
        f'<p style="margin:0 0 14px;font-size:16px;">{esc(data["intro"])}</p>'
        f'<div style="display:flex;flex-wrap:wrap;gap:18px;">{"".join(columns)}</div>'
        f'<p style="margin:14px 0 0;font-size:15px;">{esc(data["closing"])}</p>'
    )
    return _callout(model, "building-strong-habits", inner, tone="neutral")


def render_behavior_tracker(model: dict[str, Any]) -> str:
    data = model["behaviorTracker"]
    rules = "".join(
        f'<li style="margin:7px 0;font-size:15px;line-height:1.5;">{esc(rule)}</li>'
        for rule in data["rules"]
    )
    inner = (
        f'{_h2(data["title"], model["theme"], badge=_feature_badge(model, "behavior-tracker"))}'
        f'<p style="margin:0 0 10px;font-size:15px;">{esc(data["body"])}</p>'
        f'<p style="margin:0 0 10px;font-size:15px;">{esc(data["leadIn"])}</p>'
        f'<ul style="margin:0 0 12px;padding-left:22px;">{rules}</ul>'
        f'<p style="margin:0;font-size:15px;"><strong>{esc(data["note"])}</strong></p>'
    )
    return _callout(model, "behavior-tracker", inner, tone="evergreen")


def _routine_row(emoji: str, title: str, body_html: str, model: dict[str, Any], *, last: bool = False) -> str:
    tokens = model["theme"].tokens
    border = "" if last else f"border-bottom:1px solid {tokens['cardBorder']};"
    return (
        f'<div style="padding:0 0 11px;margin:0 0 11px;{border}">'
        f'<p style="margin:0;font-size:15px;line-height:1.55;">'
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
        f'{_h2(routines["title"], model["theme"], badge=_feature_badge(model, "classroom-routines"))}'
        f'<div style="display:flex;flex-wrap:wrap;gap:18px;">'
        f'<div style="flex:1 1 280px;min-width:240px;">{"".join(left_rows)}</div>'
        f'<div style="flex:1 1 280px;min-width:240px;">{"".join(right_rows)}</div>'
        f'</div>'
    )
    return _panel(model, "classroom-routines", inner)


def render_water_bottles(model: dict[str, Any]) -> str:
    data = model["waterBottles"]
    body = "".join(f'<p style="margin:0 0 9px;font-size:15px;">{esc(p)}</p>' for p in data["body"])
    inner = f'{_h2(data["title"], model["theme"], badge=_feature_badge(model, "water-bottles-drinks"))}{body}'
    return _callout(model, "water-bottles-drinks", inner, tone="ice")


def render_carpool(model: dict[str, Any]) -> str:
    data = model["carpool"]
    tokens = model["theme"].tokens
    rules = "".join(
        f'<li style="margin:6px 0;font-size:14px;line-height:1.5;">{esc(rule)}</li>'
        for rule in data["rules"]
    )
    inner = (
        f'{_h2(data["title"], model["theme"], badge=_feature_badge(model, "carpool"))}'
        f'<div style="display:flex;flex-wrap:wrap;gap:12px;margin-bottom:12px;">'
        f'<div style="flex:1 1 220px;background:{tokens["cardSurface"]};border:1px solid '
        f'{tokens["cardBorder"]};border-radius:12px;padding:14px;">'
        f'<div style="font-size:12px;letter-spacing:1px;font-weight:bold;color:{tokens["headingAccent"]};">'
        f'MORNING K–5</div><div style="font-size:18px;color:{tokens["heading"]};margin-top:4px;">'
        f'{esc(data["morningTime"])}</div></div>'
        f'<div style="flex:1 1 220px;background:{tokens["cardSurface"]};border:1px solid '
        f'{tokens["cardBorder"]};border-radius:12px;padding:14px;">'
        f'<div style="font-size:12px;letter-spacing:1px;font-weight:bold;color:{tokens["headingAccent"]};">'
        f'AFTERNOON K–5</div><div style="font-size:18px;color:{tokens["heading"]};margin-top:4px;">'
        f'{esc(data["afternoonTime"])}</div></div></div>'
        f'<ul style="margin:0;padding-left:20px;">{rules}</ul>'
    )
    return _callout(model, "carpool", inner, tone="berry")


def render_attendance(model: dict[str, Any]) -> str:
    data = model["attendance"]
    inner = (
        f'{_h2(data["title"], model["theme"], badge=_feature_badge(model, "attendance"))}'
        f'<p style="margin:0;font-size:15px;">{esc(data["body"])}</p>'
    )
    return _callout(model, "attendance", inner, tone="neutral")


def render_holiday(model: dict[str, Any]) -> str:
    data = model["holidayTrackOut"]
    tokens = model["theme"].tokens
    items = "".join(
        f'<li style="margin:7px 0;font-size:15px;line-height:1.5;">{esc(item)}</li>'
        for item in data["items"]
    )
    inner = (
        f'{_h2(data["title"], model["theme"], badge=_feature_badge(model, "holiday-track-out"))}'
        f'<p style="margin:0 0 10px;font-size:15px;">{esc(data["lead"])}</p>'
        f'<ul style="margin:0 0 12px;padding-left:22px;">{items}</ul>'
        f'<p style="margin:0;font-size:15px;color:{tokens["heading"]};"><strong>{esc(data["closing"])}</strong></p>'
    )
    return _callout(model, "holiday-track-out", inner, tone="gold")


def render_science_notes(model: dict[str, Any]) -> str:
    data = model["scienceHistoryNotes"]
    body = "".join(f'<p style="margin:0 0 9px;font-size:15px;">{esc(p)}</p>' for p in data["body"])
    inner = f'{_note_h2(data["title"], model["theme"])}{body}'
    return _note(model, "science-history-notes", inner)


def render_emergency(model: dict[str, Any]) -> str:
    data = model["emergency"]
    body = "".join(f'<p style="margin:0 0 8px;font-size:15px;">{esc(p)}</p>' for p in data["paragraphs"])
    inner = f'{_note_h2(data["title"], model["theme"])}{body}'
    return _note(model, "emergency-alerts", inner)


def render_canvas(model: dict[str, Any]) -> str:
    data = model["canvas"]
    tokens = model["theme"].tokens
    checklist = "".join(
        f'<li style="margin:0 0 6px;font-size:15px;">'
        f'<span aria-hidden="true" style="display:inline-block;width:18px;'
        f'color:{tokens["headingAccent"]};font-weight:bold;">✓</span>{esc(item)}</li>'
        for item in data["capabilities"]
    )
    inner = (
        f'{_h2(data["title"], model["theme"], badge=_feature_badge(model, "canvas-communication"))}'
        f'<p style="margin:0 0 12px;font-size:15px;">{esc(data["intro"])}</p>'
        f'<div style="background:{tokens["cardSurface"]};border:1px solid {tokens["cardBorder"]};'
        f'border-radius:10px;padding:14px 18px;">'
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
    links = []
    for link in data["links"]:
        links.append(
            f'<a href="{esc(link["url"])}" target="_blank" rel="noopener" '
            f'style="display:inline-block;background:{ql["tileBackground"]};color:{ql["tileText"]};'
            f'border:1px solid {ql["tileBorder"]};padding:8px 12px;border-radius:8px;'
            f'text-decoration:none;font-size:13.5px;min-height:44px;box-sizing:border-box;'
            f'line-height:1.4;">{esc(link["label"])}</a>'
        )
    inner = (
        f'<h2 style="margin:0 0 16px;color:{ql["heading"]};font-size:22px;font-family:{FONT_DISPLAY};">'
        f'<span aria-hidden="true">🔗</span> {esc(data["title"])}</h2>'
        f'<div style="display:flex;flex-wrap:wrap;gap:9px;">{"".join(links)}</div>'
    )
    return (
        f'<div data-hn-section="family-quick-links" style="background:{ql["background"]};'
        f'{_KEEP_TOGETHER}border-radius:16px;padding:24px;margin-bottom:22px;">{inner}</div>'
    )


def render_contact(model: dict[str, Any]) -> str:
    data = model["contact"]
    body = "".join(f'<p style="margin:0 0 9px;font-size:15px;">{esc(p)}</p>' for p in data["body"])
    inner = f'{_h2(data["title"], model["theme"], badge=_feature_badge(model, "contact-guidance"))}{body}'
    return _callout(model, "contact-guidance", inner, tone="neutral")


def render_teacher_note(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    note = model["teacherNote"]
    paragraphs = "".join(
        f'<p style="margin:10px 0 0;font-size:16px;">{esc(p)}</p>' for p in note["paragraphs"]
    )
    inner = (
        f'<h2 style="margin:0 0 10px;color:{tokens["callouts"]["gold"]["heading"]};font-size:22px;font-family:{FONT_DISPLAY};">'
        f'⭐ {esc(note["title"])}</h2>'
        f'<p style="margin:0;font-size:16px;"><strong>{esc(note.get("salutation", "Hound Families,"))}</strong></p>'
        f'{paragraphs}'
    )
    return _panel(
        model, "teacher-note", inner,
        background=tokens["callouts"]["gold"]["background"],
        border=tokens["callouts"]["gold"]["border"],
    )


def render_footer(model: dict[str, Any]) -> str:
    tokens = model["theme"].tokens
    footer = model["footer"]
    return (
        f'<div style="text-align:center;padding:22px 12px 6px;">'
        f'<div style="font-size:26px;">{esc(footer["emoji"])}</div>'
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
    parts = [
        f'<div data-hn-theme="{model["theme"].theme_id}" data-hn-week="{model["meta"]["week"]}" '
        f'style="max-width:{MAX_WIDTH};margin:0 auto;padding:0 6px;'
        f'font-family:{FONT_STACK};color:{tokens["primaryText"]};line-height:1.55;'
        f'background:{tokens["background"]};-webkit-text-size-adjust:100%;">'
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
    from datetime import date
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
    assert "<h1" in out and out.count("<h1") == 1
    assert 'data-hn-section="family-quick-links"' in out
    assert out.count('data-hn-section=') == 18
    assert "Synthetic Student" in out
    assert "<script" not in out.lower() and "<style" not in out.lower()
    assert "{{" not in out
    # Determinism.
    assert out == render_html(build_model(plan, roster=[Birthday("Synthetic Student", 12, 12)]))
    print("PASS homeroom render self-test")
    return 0


if __name__ == "__main__":
    raise SystemExit(command_self_test())
