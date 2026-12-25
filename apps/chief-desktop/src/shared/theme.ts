// Theme tokens for the Glass look. A theme is plain data (colors, a few sizes), never code.
// Anything that changes a theme (the Light/Dark switch, a preset, a chat command, a model's
// proposal) goes through validateTheme, which fixes unreadable colors before they are shown.

export type ThemeMode = "dark" | "light";

export type Theme = {
  name: string;
  mode: ThemeMode;
  bg: string;
  surface: string;
  ink: string;
  muted: string;
  line: string;
  accent: string;
  accentSoft: string;
  onAccent: string;
  good: string;
  bad: string;
  warn: string;
  warnSoft: string;
  glow: string; // background glow color
  glowStrength: number; // 0 to 1
  radius: number; // px, corner roundness of cards
  textScale: number; // 1 is normal
  density: "comfortable" | "compact"; // spacing only; touch targets never shrink
};

export const MIN_TEXT_CONTRAST = 4.5;
export const MIN_CONTROL_CONTRAST = 3;
export const MAX_SAVED_THEMES = 8;

const HEX = /^#[0-9a-fA-F]{6}$/;

export const PRESETS: Record<string, Theme> = {
  midnight: {
    name: "Midnight",
    mode: "dark",
    bg: "#14102B",
    surface: "#211A45",
    ink: "#F1F3FA",
    muted: "#D3D8E8",
    line: "#8E86C2",
    accent: "#8FD3FF",
    accentSoft: "#2B2A5C",
    onAccent: "#0B1020",
    good: "#6EE7B7",
    bad: "#FF9C93",
    warn: "#FFC46B",
    warnSoft: "#3A2A18",
    glow: "#1F8F9B",
    glowStrength: 0.35,
    radius: 18,
    textScale: 1,
    density: "comfortable",
  },
  "warm-dusk": {
    name: "Warm dusk",
    mode: "dark",
    bg: "#1A0F14",
    surface: "#2A1A1D",
    ink: "#FFF3E6",
    muted: "#EBD9C6",
    line: "#B98C73",
    accent: "#FFB86B",
    accentSoft: "#4A2A1C",
    onAccent: "#1A0F14",
    good: "#8EE0A8",
    bad: "#FF9A8A",
    warn: "#FFD27A",
    warnSoft: "#4A3318",
    glow: "#6B3322",
    glowStrength: 0.5,
    radius: 18,
    textScale: 1,
    density: "comfortable",
  },
  "school-light": {
    name: "School light",
    mode: "light",
    bg: "#F4F6FB",
    surface: "#FFFFFF",
    ink: "#161A26",
    muted: "#4A5163",
    line: "#6B7390",
    accent: "#2459C3",
    accentSoft: "#E6EDFB",
    onAccent: "#FFFFFF",
    good: "#1A6B42",
    bad: "#9B2C1F",
    warn: "#8A4205",
    warnSoft: "#FFF1DE",
    glow: "#BBD3FF",
    glowStrength: 0.35,
    radius: 18,
    textScale: 1,
    density: "comfortable",
  },
  "warm-light": {
    name: "Warm light",
    mode: "light",
    bg: "#FBF1E6",
    surface: "#FFFFFF",
    ink: "#2A1C12",
    muted: "#5E4A3A",
    line: "#8A6A52",
    accent: "#B4540A",
    accentSoft: "#FFE8D2",
    onAccent: "#FFFFFF",
    good: "#1A6B42",
    bad: "#9B2C1F",
    warn: "#8A4205",
    warnSoft: "#FFF1DE",
    glow: "#FFD3A8",
    glowStrength: 0.35,
    radius: 18,
    textScale: 1,
    density: "comfortable",
  },
  "high-contrast": {
    name: "High contrast",
    mode: "dark",
    bg: "#000000",
    surface: "#0D0D0D",
    ink: "#FFFFFF",
    muted: "#F0F0F0",
    line: "#FFFFFF",
    accent: "#7DF9FF",
    accentSoft: "#102020",
    onAccent: "#000000",
    good: "#7CFFB2",
    bad: "#FF8A80",
    warn: "#FFE066",
    warnSoft: "#2A2400",
    glow: "#000000",
    glowStrength: 0,
    radius: 10,
    textScale: 1.1,
    density: "comfortable",
  },
};

// The Light/Dark switch: the matching preset for the other mode, keeping the person's text size.
export function modeCounterpart(current: Theme | null, mode: ThemeMode): Theme {
  const base = PRESETS[mode === "dark" ? "midnight" : "school-light"];
  return { ...base, textScale: current?.textScale ?? 1, density: current?.density ?? "comfortable" };
}

// ---- color math -------------------------------------------------------------------------------

function rgb(hex: string): [number, number, number] {
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as [number, number, number];
}

function toHex(c: [number, number, number]): string {
  return "#" + c.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("").toUpperCase();
}

function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  const [hi, lo] = la >= lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

function mix(a: string, b: string, t: number): string {
  const ca = rgb(a);
  const cb = rgb(b);
  return toHex([ca[0] + (cb[0] - ca[0]) * t, ca[1] + (cb[1] - ca[1]) * t, ca[2] + (cb[2] - ca[2]) * t]);
}

// Move `fg` toward white or black until it reads on every backdrop. Tries the mode's own direction
// first, then the other one; returns null when no color can read on all of them.
function readableOn(fg: string, backdrops: string[], mode: ThemeMode, min: number): string | null {
  const first = mode === "dark" ? "#FFFFFF" : "#000000";
  const second = mode === "dark" ? "#000000" : "#FFFFFF";
  for (const towards of [first, second]) {
    for (let i = 0; i <= 20; i++) {
      const out = i === 0 ? fg : mix(fg, towards, i / 20);
      if (backdrops.every((bd) => contrast(out, bd) >= min)) return out;
    }
  }
  return null;
}

// ---- validation ---------------------------------------------------------------------------------

export type ValidatedTheme = { theme: Theme; fixes: string[] };

const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));

// The page glow is painted over the background at full strength at its center (see styles.css), so
// that mix is the worst backdrop text on the page can sit on.
// Every point along the glow, from the plain background to its full-strength center.
function glowSamples(t: Theme): string[] {
  const out: string[] = [];
  for (let i = 0; i <= 10; i++) out.push(mix(t.bg, t.glow, (t.glowStrength * i) / 10));
  return out;
}

// Glass cards are the surface at 86% over whatever is behind them (the two page glows, see
// .glass-card in styles.css), so that blend, not the plain surface, is what card text sits on.
export const GLASS_OPACITY = 0.86;
function glassSamples(t: Theme): string[] {
  const out: string[] = [];
  for (let i = 0; i <= 10; i++) {
    const behind = [mix(t.bg, t.glow, (t.glowStrength * i) / 10), mix(t.bg, t.accent, (t.glowStrength * 0.45 * i) / 10)];
    for (const b of behind) out.push(mix(b, t.surface, GLASS_OPACITY));
  }
  return out;
}

function cleanName(v: unknown, fallback: string): string {
  if (typeof v !== "string") return fallback;
  // Printable characters only: no control or bidi-override characters in a name shown in the UI.
  const name = v.replace(/[\u0000-\u001F\u007F-\u009F\u00AD\u200B-\u200F\u202A-\u202E\u2060-\u2064\u2066-\u2069\uFEFF\u{E0000}-\u{E007F}]/gu, "").trim().slice(0, 32);
  return name || fallback;
}

// Make any input a complete, well-typed theme: wrong types and non-hex colors fall back to the preset.
function coerce(input: unknown): Theme {
  const r = (typeof input === "object" && input !== null ? input : {}) as Record<string, unknown>;
  const mode: ThemeMode = r.mode === "light" ? "light" : "dark";
  const base = PRESETS[mode === "dark" ? "midnight" : "school-light"];
  const t: Theme = { ...base };
  t.name = cleanName(r.name, base.name);
  t.mode = mode;
  for (const k of COLOR_KEYS) t[k] = typeof r[k] === "string" && HEX.test(r[k] as string) ? (r[k] as string).toUpperCase() : base[k];
  const num = (v: unknown, d: number) => (typeof v === "number" && Number.isFinite(v) ? v : d);
  t.glowStrength = num(r.glowStrength, base.glowStrength);
  t.radius = num(r.radius, base.radius);
  t.textScale = num(r.textScale, base.textScale);
  t.density = r.density === "compact" ? "compact" : "comfortable";
  return t;
}

export function validateTheme(input: Theme): ValidatedTheme {
  const fixes: string[] = [];
  const t = coerce(input);

  const nr = clamp(Math.round(t.radius), 0, 28);
  if (nr !== t.radius) fixes.push("Corner roundness kept within a usable range.");
  t.radius = nr;
  const ns = clamp(Math.round(t.textScale * 100) / 100, 1, 1.3);
  if (ns !== t.textScale) fixes.push("Text size kept at normal or larger.");
  t.textScale = ns;
  const ng = clamp(t.glowStrength, 0, 1);
  if (ng !== t.glowStrength) fixes.push("Glow kept within range.");
  t.glowStrength = ng;

  // If no text color can read on this background, the theme cannot be shown as asked: use the
  // matching preset's colors and say so, keeping the person's size and spacing choices.
  const fallback = (why: string): ValidatedTheme => {
    const base = PRESETS[t.mode === "dark" ? "midnight" : "school-light"];
    return { theme: { ...base, name: `${t.name.slice(0, 18)} (standard colors)`, radius: t.radius, textScale: t.textScale, density: t.density }, fixes: [...fixes, why] };
  };

  const backdrops = [t.surface, ...glowSamples(t), ...glassSamples(t)];
  const ink = readableOn(t.ink, backdrops, t.mode, MIN_TEXT_CONTRAST);
  const muted = readableOn(t.muted, backdrops, t.mode, MIN_TEXT_CONTRAST);
  if (ink === null || muted === null) return fallback("Those colors cannot be made readable together, so the standard colors are used.");
  if (ink !== t.ink) fixes.push("Main text made lighter or darker so it reads clearly.");
  t.ink = ink;
  if (muted !== t.muted) fixes.push("Secondary text made easier to read.");
  t.muted = muted;
  // Banners and hover states put normal text on these soft colors. If it cannot read there, derive
  // the soft color from the surface instead of trusting the proposal.
  for (const [soft, from, label] of [["accentSoft", t.accent, "highlight"], ["warnSoft", t.warn, "needs-you banner"]] as const) {
    if (contrast(t.ink, t[soft]) < MIN_TEXT_CONTRAST || contrast(t.muted, t[soft]) < MIN_TEXT_CONTRAST) {
      t[soft] = mix(t.surface, from, 0.18);
      fixes.push(`The ${label} background changed so text reads on it.`);
      if (contrast(t.ink, t[soft]) < MIN_TEXT_CONTRAST || contrast(t.muted, t[soft]) < MIN_TEXT_CONTRAST) {
        return fallback("Those colors cannot be made readable together, so the standard colors are used.");
      }
    }
  }
  const line = readableOn(t.line, [t.bg, t.surface], t.mode, MIN_CONTROL_CONTRAST);
  if (line === null) return fallback("Outlines cannot be made visible on those colors, so the standard colors are used.");
  if (line !== t.line) fixes.push("Outlines made clearer so buttons stand out.");
  t.line = line;
  for (const key of ["good", "bad", "warn"] as const) {
    const fixed = readableOn(t[key], backdrops, t.mode, MIN_TEXT_CONTRAST);
    if (fixed === null) return fallback("Status colors cannot be made readable on those colors, so the standard colors are used.");
    if (fixed !== t[key]) fixes.push(`The ${key === "good" ? "OK" : key === "bad" ? "problem" : "needs-you"} color made easier to read.`);
    t[key] = fixed;
  }
  const accent = readableOn(t.accent, [t.bg, t.surface], t.mode, MIN_CONTROL_CONTRAST);
  if (accent === null) return fallback("The accent color cannot stand out on those colors, so the standard colors are used.");
  if (accent !== t.accent) fixes.push("Accent color made brighter so it stands out.");
  t.accent = accent;
  // Text on an accent button flips to black or white when the chosen color cannot read.
  if (contrast(t.onAccent, t.accent) < MIN_TEXT_CONTRAST) {
    t.onAccent = contrast("#000000", t.accent) >= contrast("#FFFFFF", t.accent) ? "#000000" : "#FFFFFF";
    fixes.push("Text on buttons switched so it reads on the accent color.");
  }
  return { theme: t, fixes };
}

// The checks the Theme panel shows ("Checked before you saw it").
export function checkTheme(t: Theme): { label: string; ok: boolean }[] {
  const back = [t.surface, ...glowSamples(t), ...glassSamples(t)];
  const textBack = [...back, t.accentSoft, t.warnSoft];
  const minInk = Math.min(...textBack.map((b) => contrast(t.ink, b)));
  const minMuted = Math.min(...textBack.map((b) => contrast(t.muted, b)));
  const minLine = Math.min(contrast(t.line, t.bg), contrast(t.line, t.surface));
  const minStatus = Math.min(...(["good", "bad", "warn"] as const).flatMap((k) => back.map((b) => contrast(t[k], b))));
  return [
    { label: `Main text ${minInk.toFixed(1)}:1 or better`, ok: minInk >= MIN_TEXT_CONTRAST },
    { label: `Secondary text ${minMuted.toFixed(1)}:1 or better`, ok: minMuted >= MIN_TEXT_CONTRAST },
    { label: `Outlines ${minLine.toFixed(1)}:1 or better`, ok: minLine >= MIN_CONTROL_CONTRAST },
    { label: `Status colors ${minStatus.toFixed(1)}:1 or better`, ok: minStatus >= MIN_TEXT_CONTRAST },
  ];
}

// ---- reading a theme from storage or a model ---------------------------------------------------

const COLOR_KEYS = ["bg", "surface", "ink", "muted", "line", "accent", "accentSoft", "onAccent", "good", "bad", "warn", "warnSoft", "glow"] as const;

// Accept a partial object (from disk or from a model). Unknown keys are dropped, bad values are
// ignored, and the result is always a complete theme that has been through validateTheme.
export function sanitizeTheme(raw: unknown, base: Theme = PRESETS.midnight): ValidatedTheme {
  const out: Record<string, unknown> = { ...base };
  if (typeof raw === "object" && raw !== null) {
    const keys = ["name", "mode", ...COLOR_KEYS, "glowStrength", "radius", "textScale", "density"];
    for (const k of keys) if (Object.hasOwn(raw, k)) out[k] = (raw as Record<string, unknown>)[k];
  }
  return validateTheme(out as Theme);
}

// ---- chat commands, understood on this Mac with no model ---------------------------------------

export type ThemeIntent = { theme: Theme; summary: string; reset?: true };

function shift(hex: string, towards: string, t: number): string {
  return mix(hex, towards, t);
}

export function parseThemeIntent(text: string, current: Theme | null, systemMode: ThemeMode = "dark"): ThemeIntent | null {
  const q = text.slice(0, 200).toLowerCase(); // a pasted wall of text is cut short before matching
  // With no theme chosen the app follows the Mac, so build on that mode, not always on Midnight.
  const base = current ?? modeCounterpart(null, systemMode);
  const say = (theme: Theme, summary: string): ThemeIntent => ({ theme, summary });
  if (/\b(reset|default|original)\b/.test(q)) return { theme: PRESETS.midnight, summary: "Back to the default look, which follows your Mac.", reset: true };
  if (/high.?contrast/.test(q)) return say(PRESETS["high-contrast"], "Using High contrast: white on black, strong outlines.");
  if (/\bwarm(er)?\b|\bdusk\b|\bcozy\b/.test(q)) {
    if (base.mode === "light") return say({ ...PRESETS["warm-light"], textScale: base.textScale, density: base.density }, "Made it warmer: soft cream with burnt-orange accents.");
    return say({ ...PRESETS["warm-dusk"], textScale: base.textScale, density: base.density }, "Made it warmer: amber accents on a dark brown background.");
  }
  if (/\bcool(er)?\b|\bblue\b/.test(q)) {
    return say({ ...base, name: "Cool", bg: shift(base.bg, "#0A1A33", 0.4), glow: "#1F6FD1", accent: "#8FD3FF" }, "Made it cooler.");
  }
  if (/(bigger|larger|increase).*(text|font|type)|(text|font|type).*(bigger|larger)/.test(q)) {
    return say({ ...base, textScale: Math.min(1.3, +(base.textScale + 0.1).toFixed(2)) }, "Bigger text.");
  }
  if (/(smaller|reduce).*(text|font|type)|(text|font|type).*smaller/.test(q)) {
    return say({ ...base, textScale: Math.max(1, +(base.textScale - 0.1).toFixed(2)) }, base.textScale <= 1 ? "Text is already at its smallest readable size." : "Smaller text.");
  }
  if (/(less|reduce|no|calmer|calm).*(glow|shine|blur)|calm(er)?\b/.test(q)) {
    return say({ ...base, glowStrength: Math.max(0, +(base.glowStrength - 0.3).toFixed(2)) }, "Calmer: less glow.");
  }
  if (/(more|stronger).*(glow|shine)/.test(q)) return say({ ...base, glowStrength: Math.min(1, +(base.glowStrength + 0.25).toFixed(2)) }, "More glow.");
  if (/\bround(er)?\b/.test(q)) return say({ ...base, radius: Math.min(28, base.radius + 6) }, "Rounder corners.");
  if (/\bsharp(er)?\b|\bsquare(r)?\b/.test(q)) return say({ ...base, radius: Math.max(0, base.radius - 6) }, "Sharper corners.");
  if (/\b(light(er)?)( mode| theme)?\b|\bbright(er)?\b|\bdaylight\b/.test(q)) return say(modeCounterpart(base, "light"), "Switched to the light look.");
  if (/\b(dark(er)?)( mode| theme)?\b|\bnight\b/.test(q)) return say(modeCounterpart(base, "dark"), "Switched to the dark look.");
  return null;
}

// ---- applying a theme ----------------------------------------------------------------------------

export function themeCssVars(t: Theme): Record<string, string> {
  return {
    "--c-bg": t.bg,
    "--c-surface": t.surface,
    "--c-ink": t.ink,
    "--c-muted": t.muted,
    "--c-line": t.line,
    "--c-accent": t.accent,
    "--c-accent-soft": t.accentSoft,
    "--c-on-accent": t.onAccent,
    "--c-good": t.good,
    "--c-bad": t.bad,
    "--c-warn": t.warn,
    "--c-warn-soft": t.warnSoft,
    "--c-glow": t.glow,
    "--glow-strength": String(t.glowStrength),
    "--radius-card": `${t.radius}px`,
    "--text-scale": String(t.textScale),
  };
}

export type ThemeState = { active: Theme | null; saved: Theme[] };
export const defaultThemeState = (): ThemeState => ({ active: null, saved: [] });

export function sanitizeThemeState(raw: unknown): ThemeState {
  if (typeof raw !== "object" || raw === null) return defaultThemeState();
  const r = raw as { active?: unknown; saved?: unknown };
  // Only a real theme object (with a known mode) switches the app off the default look.
  const a = r.active as { mode?: unknown } | null | undefined;
  const active = typeof a === "object" && a !== null && !Array.isArray(a) && (a.mode === "dark" || a.mode === "light") ? sanitizeTheme(a).theme : null;
  const saved = Array.isArray(r.saved) ? r.saved.slice(0, MAX_SAVED_THEMES).map((x) => sanitizeTheme(x).theme) : [];
  return { active, saved };
}

// Same theme means same values, not just the same name or key order.
export function sameTheme(a: Theme, b: Theme): boolean {
  return a.name === b.name && a.mode === b.mode && COLOR_KEYS.every((k) => a[k] === b[k]) && a.glowStrength === b.glowStrength && a.radius === b.radius && a.textScale === b.textScale && a.density === b.density;
}
