// Glass theme: readability is enforced before a theme is shown, chat commands work without a
// model, and the saved file is private and cannot smuggle in anything but colors and sizes.
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { after, test } from "node:test";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const T = require("../out/shared/theme.js");
const { loadTheme, saveTheme } = require("../out/main/theme-store.js");
const { applyThemeVars } = require("../out-test/renderer/useTheme.js");
const { ThemePanel, ModeSwitch } = require("../out-test/renderer/ThemePanel.js");

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "chief-theme-test-"));
after(() => fs.rmSync(dir, { recursive: true, force: true }));
const h = React.createElement;
const getPath = () => dir;

test("every preset already passes its own readability checks", () => {
  for (const [id, preset] of Object.entries(T.PRESETS)) {
    const { fixes } = T.validateTheme(preset);
    assert.deepEqual(fixes, [], `${id} needed fixes`);
    for (const c of T.checkTheme(preset)) assert.ok(c.ok, `${id}: ${c.label}`);
  }
});

test("a model proposing unreadable colors gets them fixed and told about it", () => {
  const { theme, fixes } = T.sanitizeTheme({ name: "Bad", mode: "dark", bg: "#202020", surface: "#252525", ink: "#303030", muted: "#2A2A2A", line: "#262626" });
  assert.ok(T.contrast(theme.ink, theme.surface) >= 4.5);
  assert.ok(T.contrast(theme.muted, theme.bg) >= 4.5);
  assert.ok(T.contrast(theme.line, theme.bg) >= 3);
  assert.ok(fixes.length >= 3);
});

test("light themes are fixed toward dark text, not white", () => {
  const { theme } = T.sanitizeTheme({ mode: "light", bg: "#FFFFFF", surface: "#FFFFFF", ink: "#EEEEEE", muted: "#DDDDDD" });
  assert.ok(T.contrast(theme.ink, "#FFFFFF") >= 4.5);
  assert.ok(T.contrast(theme.ink, "#000000") < 4.5, "dark text, not white");
});

test("sizes are clamped: text never below normal, corners within range", () => {
  const { theme, fixes } = T.sanitizeTheme({ textScale: 0.5, radius: 999, glowStrength: -3 });
  assert.equal(theme.textScale, 1);
  assert.equal(theme.radius, 28);
  assert.equal(theme.glowStrength, 0);
  assert.ok(fixes.some((f) => /Glow/.test(f)));
  // a glow too bright to read on never survives: the standard colors replace the theme
  const bright = T.sanitizeTheme({ glowStrength: 9, glow: "#FFFFFF" });
  for (const c of T.checkTheme(bright.theme)) assert.ok(c.ok, c.label);
  assert.equal(T.sanitizeTheme({ textScale: 5 }).theme.textScale, 1.3);
});

test("unknown keys, bad colors and non-objects are dropped", () => {
  const { theme } = T.sanitizeTheme({ accent: "red", ink: "url(javascript:1)", script: "x", __proto__: { bg: "#000000" } });
  assert.equal(theme.accent, T.PRESETS.midnight.accent);
  assert.ok(/^#[0-9A-F]{6}$/.test(theme.ink));
  assert.equal(theme.script, undefined);
  assert.equal(theme.bg, T.PRESETS.midnight.bg); // an inherited property is not read
  for (const bad of [null, undefined, 5, "x", []]) assert.ok(T.sanitizeTheme(bad).theme.bg);
  for (const v of Object.values(T.themeCssVars(theme))) assert.ok(!/[;{}<>]|url\(/i.test(v), v);
});

test("chat commands work with no model, and unknown requests return null", () => {
  const dark = T.PRESETS.midnight;
  assert.equal(T.parseThemeIntent("make it warmer", dark).theme.name, "Warm dusk");
  assert.equal(T.parseThemeIntent("switch to light mode", dark).theme.mode, "light");
  assert.equal(T.parseThemeIntent("make the text bigger", dark).theme.textScale, 1.1);
  assert.equal(T.parseThemeIntent("high contrast please", dark).theme.name, "High contrast");
  assert.ok(T.parseThemeIntent("calmer, less glow", dark).theme.glowStrength < dark.glowStrength);
  assert.equal(T.parseThemeIntent("reset", T.PRESETS["warm-dusk"]).reset, true);
  assert.equal(T.parseThemeIntent("what is the weather", dark), null);
  const smaller = T.parseThemeIntent("smaller text", dark);
  assert.equal(smaller.theme.textScale, 1);
});

test("Light/Dark switch keeps text size and gives the other mode", () => {
  const big = { ...T.PRESETS.midnight, textScale: 1.2 };
  const light = T.modeCounterpart(big, "light");
  assert.equal(light.mode, "light");
  assert.equal(light.textScale, 1.2);
  assert.equal(T.modeCounterpart(null, "dark").mode, "dark");
});

test("saved file is private, atomic, and re-checked on load", () => {
  assert.deepEqual(loadTheme(getPath), { active: null, saved: [] });
  const saved = saveTheme(getPath, { active: T.PRESETS["warm-dusk"], saved: [T.PRESETS["warm-dusk"]] });
  assert.equal(saved.active.name, "Warm dusk");
  const file = path.join(dir, "theme.json");
  assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  assert.deepEqual(fs.readdirSync(dir).filter((f) => f.endsWith(".tmp")), []);
  fs.writeFileSync(file, JSON.stringify({ active: { ink: "#111111", bg: "#101010", surface: "#101010", mode: "dark" }, saved: new Array(20).fill({}) }));
  const loaded = loadTheme(getPath);
  assert.ok(T.contrast(loaded.active.ink, loaded.active.surface) >= 4.5);
  assert.equal(loaded.saved.length, T.MAX_SAVED_THEMES);
  fs.writeFileSync(file, "{not json");
  assert.deepEqual(loadTheme(getPath), { active: null, saved: [] });
});

test("applying and removing theme variables leaves no stale values", () => {
  const set = new Map();
  const el = { style: { setProperty: (k, v) => set.set(k, v), removeProperty: (k) => set.delete(k) } };
  applyThemeVars(el, T.PRESETS["warm-dusk"]);
  assert.equal(set.get("--c-accent"), "#FFB86B");
  assert.ok(set.has("--text-scale"));
  applyThemeVars(el, null);
  assert.equal(set.size, 0);
});

test("panel shows Undo and Keep during a preview, with the checks and fixes in words", () => {
  const noop = () => {};
  const preview = { theme: T.PRESETS["warm-dusk"], summary: "Made it warmer.", fixes: ["Main text made lighter or darker so it reads clearly."] };
  const html = renderToStaticMarkup(h(ThemePanel, { active: null, saved: [], preview, error: null, onPreview: noop, onKeep: noop, onUndo: noop, onReset: noop, onClose: noop }));
  assert.match(html, /Previewing “Warm dusk”\. Undoes itself in 10 seconds/);
  assert.match(html, />Undo</);
  assert.match(html, />Keep this theme</);
  assert.match(html, /Checked before you saw it/);
  assert.match(html, /Pass: Main text \d+\.\d:1 or better/);
  assert.match(html, /Fixed: Main text/);
  assert.match(html, /Reset to default/);
  const none = renderToStaticMarkup(h(ThemePanel, { active: null, saved: [], preview: null, error: null, onPreview: noop, onKeep: noop, onUndo: noop, onReset: noop, onClose: noop }));
  assert.doesNotMatch(none, /Keep this theme/);
});

test("every control in the panel and switch is at least 44 px tall", () => {
  const noop = () => {};
  const html =
    renderToStaticMarkup(h(ThemePanel, { active: null, saved: [], preview: { theme: T.PRESETS.midnight, summary: "x", fixes: [] }, error: "boom", onPreview: noop, onKeep: noop, onUndo: noop, onReset: noop, onClose: noop })) +
    renderToStaticMarkup(h(ModeSwitch, { mode: "dark", onMode: noop }));
  const controls = html.match(/<(button|input)\b[^>]*>/g);
  assert.ok(controls.length >= 12);
  for (const c of controls) assert.match(c, /min-h-\[44px\]/, c);
  assert.match(html, /aria-pressed="true"/);
});

test("A-1: colors that cannot be made readable fall back to the standard ones, and say so", () => {
  const white = T.sanitizeTheme({ mode: "dark", bg: "#FFFFFF", surface: "#FFFFFF", ink: "#000000" });
  assert.ok(T.contrast(white.theme.ink, white.theme.surface) >= 4.5, "white-on-white must not survive");
  const glow = T.sanitizeTheme({ mode: "dark", glow: "#FFFFFF", glowStrength: 1 });
  for (const t of [white.theme, glow.theme]) for (const c of T.checkTheme(t)) assert.ok(c.ok, c.label);
  const gray = T.sanitizeTheme({ mode: "dark", bg: "#808080", surface: "#808080", ink: "#808080", muted: "#808080" });
  assert.ok(T.contrast(gray.theme.ink, "#808080") >= 4.5, "mid gray is fixable by flipping the text color");
  const mid = T.sanitizeTheme({ mode: "dark", bg: "#FFFFFF", surface: "#000000", ink: "#808080", muted: "#808080" });
  assert.ok(mid.fixes.some((f) => /cannot be made readable/.test(f)));
  assert.equal(mid.theme.bg, T.PRESETS.midnight.bg);
});

test("A-2: validateTheme itself rejects wrong types and non-color strings", () => {
  const { theme } = T.validateTheme({ name: 5, mode: "neon", bg: "url(https://x)", ink: "rgb(1,2,3)", radius: "9", textScale: NaN, accent: null });
  assert.equal(theme.mode, "dark");
  for (const v of Object.values(T.themeCssVars(theme))) assert.ok(!/[;{}<>]|url\(|NaN/i.test(v), v);
  assert.equal(typeof theme.name, "string");
});

test("A-6: a corrupt active value keeps the default look instead of switching to Midnight", () => {
  for (const bad of ["x", 5, {}, [], { mode: "neon" }]) assert.equal(T.sanitizeThemeState({ active: bad, saved: [] }).active, null);
  assert.equal(T.sanitizeThemeState({ active: { mode: "light" }, saved: [] }).active.mode, "light");
});

test("A-7/A-14: glow clamp is reported, names lose control characters", () => {
  assert.ok(T.validateTheme({ ...T.PRESETS.midnight, glowStrength: 4 }).fixes.some((f) => /Glow/.test(f)));
  assert.equal(T.validateTheme({ ...T.PRESETS.midnight, name: "A\u202Eb\nc" }).theme.name, "Abc");
});

test("A-7: with no theme chosen, the panel does not claim checks for a theme that is not applied", () => {
  const noop = () => {};
  const html = renderToStaticMarkup(h(ThemePanel, { active: null, saved: [], preview: null, error: null, onPreview: noop, onKeep: noop, onUndo: noop, onReset: noop, onClose: noop }));
  assert.match(html, /Following your Mac/);
  assert.doesNotMatch(html, /Pass:/);
});

test("A-4: the panel opts out of the header's drag region", () => {
  const noop = () => {};
  const html = renderToStaticMarkup(h(ThemePanel, { active: null, saved: [], preview: null, error: null, onPreview: noop, onKeep: noop, onUndo: noop, onReset: noop, onClose: noop }));
  assert.match(html, /<section[^>]*class="no-drag /);
});

test("A-9: saves leave no temp file, and a link in the way is replaced, not written through", () => {
  const file = path.join(dir, "theme.json");
  const decoy = path.join(dir, "decoy.txt");
  fs.writeFileSync(decoy, "keep me");
  fs.rmSync(file, { force: true });
  fs.symlinkSync(decoy, file);
  saveTheme(getPath, { active: T.PRESETS.midnight, saved: [] });
  assert.equal(fs.readFileSync(decoy, "utf-8"), "keep me");
  assert.equal(fs.lstatSync(file).isSymbolicLink(), false);
  assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  assert.deepEqual(fs.readdirSync(dir).filter((f) => f.endsWith(".tmp")), []);
});

test("A-3/A-5: quick clicks and a slow first read can never leave screen and file disagreeing", async () => {
  const { createThemeSaver } = require("../out-test/renderer/theme-saver.js");
  const light = { active: T.modeCounterpart(null, "light"), saved: [] };
  const warm = { active: T.PRESETS["warm-dusk"], saved: [T.PRESETS["warm-dusk"]] };
  const file = { state: { active: null, saved: [] } };
  const gates = [];
  const bridge = {
    themeGet: () => new Promise((res) => gates.push(() => res({ ok: true, state: file.state }))),
    themeSet: async (s) => {
      await new Promise((r) => setTimeout(r, file.state === null ? 0 : Math.random() * 5));
      file.state = s;
      return { ok: true, state: s };
    },
  };
  const shown = [];
  const saver = createThemeSaver(bridge, { show: (s) => shown.push(s), error: () => {} });
  const loading = saver.load();
  const p1 = saver.update(() => light); // Light pressed before the first read answers
  const p2 = saver.update(() => warm); // then a theme kept right after
  gates[0]();
  await Promise.all([loading, p1, p2]);
  assert.equal(file.state.active.name, "Warm dusk", "the last action wins in the file");
  assert.equal(shown.at(-1).active.name, "Warm dusk", "and on screen");
  assert.ok(!shown.some((s, i) => i > 1 && s.active === null), "the late first read did not put the old state back");
});

test("A-5: a failed read or save is reported and the screen goes back to the last good state", async () => {
  const { createThemeSaver } = require("../out-test/renderer/theme-saver.js");
  const errors = [];
  const shown = [];
  const bridge = { themeGet: async () => { throw new Error("x"); }, themeSet: async () => { throw new Error("x"); } };
  const saver = createThemeSaver(bridge, { show: (s) => shown.push(s), error: (e) => errors.push(e) });
  await saver.load();
  assert.match(errors.at(-1), /Could not read/);
  await saver.update(() => ({ active: T.PRESETS.midnight, saved: [] }));
  assert.match(errors.at(-1), /Could not save/);
  assert.equal(shown.at(-1).active, null);
});

test("round 2 A-1: text must read on the real center of the glow, not a proxy", () => {
  const { theme } = T.sanitizeTheme({ mode: "dark", bg: "#101010", surface: "#202020", ink: "#E8E8E8", glow: "#C0C0C0", glowStrength: 0.6 });
  const center = (a, b, k) => "#" + [1, 3, 5].map((i) => Math.round(parseInt(a.slice(i, i + 2), 16) * (1 - k) + parseInt(b.slice(i, i + 2), 16) * k).toString(16).padStart(2, "0")).join("");
  const real = center(theme.bg, theme.glow, theme.glowStrength);
  assert.ok(T.contrast(theme.ink, real) >= 4.5, `ink on ${real}`);
  assert.ok(T.contrast(theme.muted, real) >= 4.5);
  for (const c of T.checkTheme(theme)) assert.ok(c.ok, c.label);
});

test("round 2 A-3: text must read on the soft banner and hover colors", () => {
  const { theme, fixes } = T.sanitizeTheme({ mode: "dark", warnSoft: "#F1F3FA", accentSoft: "#E0E4F0" });
  for (const soft of [theme.warnSoft, theme.accentSoft]) {
    assert.ok(T.contrast(theme.ink, soft) >= 4.5);
    assert.ok(T.contrast(theme.muted, soft) >= 4.5);
  }
  assert.ok(fixes.some((f) => /background changed/.test(f)));
});

test("round 2 A-5/A-7: long input is cut, and 'bigger text' on a light Mac stays light", () => {
  const long = "x".repeat(2_000_000) + " warmer";
  const t0 = Date.now();
  assert.equal(T.parseThemeIntent(long, null), null);
  assert.ok(Date.now() - t0 < 500);
  const bigger = T.parseThemeIntent("bigger text", null, "light");
  assert.equal(bigger.theme.mode, "light");
  assert.equal(T.parseThemeIntent("calmer", null, "light").theme.mode, "light");
});

test("round 2 A-4: density commands are gone until spacing is wired; text size now scales rem too", () => {
  assert.equal(T.parseThemeIntent("make it compact", T.PRESETS.midnight), null);
  assert.ok(!("--gap" in T.themeCssVars(T.PRESETS.midnight)));
  const css = fs.readFileSync(new URL("../src/renderer/styles.css", import.meta.url), "utf-8");
  assert.match(css, /html\s*\{\s*font-size:\s*calc\(100% \* var\(--text-scale, 1\)\)/);
});

test("round 2 A-8: a kept custom theme named like a preset still shows", () => {
  const noop = () => {};
  const mine = { ...T.PRESETS.midnight, accent: "#FF00AA" };
  const html = renderToStaticMarkup(h(ThemePanel, { active: mine, saved: [mine], preview: null, error: null, onPreview: noop, onKeep: noop, onUndo: noop, onReset: noop, onClose: noop }));
  assert.equal((html.match(/Midnight<\/button>/g) ?? []).length, 2, "the preset and the custom one both show");
  assert.match(html, /#FF00AA/, "the custom theme's own swatch is drawn");
});

test("round 2 A-6/A-10: closing with a live preview says it undoes; a throwing hook does not block saves", async () => {
  const noop = () => {};
  const html = renderToStaticMarkup(h(ThemePanel, { active: null, saved: [], preview: { theme: T.PRESETS.midnight, summary: "x", fixes: [] }, error: null, onPreview: noop, onKeep: noop, onUndo: noop, onReset: noop, onClose: noop }));
  assert.match(html, />Undo and close</);
  const { createThemeSaver } = require("../out-test/renderer/theme-saver.js");
  let boom = true;
  const file = { s: null };
  const saver = createThemeSaver({ themeGet: async () => ({ ok: true, state: { active: null, saved: [] } }), themeSet: async (s) => { file.s = s; return { ok: true, state: s }; } }, {
    show: () => { if (boom) { boom = false; throw new Error("hook"); } },
    error: () => {},
  });
  await saver.update(() => ({ active: T.PRESETS.midnight, saved: [] }));
  await saver.update(() => ({ active: T.PRESETS["warm-dusk"], saved: [] }));
  assert.equal(file.s.active.name, "Warm dusk");
});

test("round 3 A-3: size and glow words win over mode words; darker/lighter are mode words", () => {
  const dark = T.PRESETS.midnight;
  assert.equal(T.parseThemeIntent("light bigger text", dark).theme.textScale, 1.1);
  assert.equal(T.parseThemeIntent("light bigger text", dark).theme.mode, "dark");
  assert.equal(T.parseThemeIntent("make it darker", T.PRESETS["school-light"]).theme.mode, "dark");
  assert.equal(T.parseThemeIntent("make it lighter", dark).theme.mode, "light");
});

test("round 3 A-5: a rejected theme named like a preset does not pose as that preset", () => {
  const { theme, fixes } = T.sanitizeTheme({ name: "Midnight", mode: "dark", bg: "#FFFFFF", surface: "#000000", ink: "#808080", muted: "#808080" });
  assert.match(theme.name, /standard colors/);
  assert.notEqual(theme.name, "Midnight");
  assert.ok(fixes.length > 0);
});

test("round 4 A-1: the glow is painted on the app root, which has the opaque background", () => {
  const css = fs.readFileSync(new URL("../src/renderer/styles.css", import.meta.url), "utf-8");
  const app = fs.readFileSync(new URL("../src/renderer/App.tsx", import.meta.url), "utf-8");
  assert.match(css, /\.chief-glow\s*\{[^}]*radial-gradient/);
  assert.match(app, /className=\{`chief-glow flex h-full bg-bg/);
  const body = css.match(/body\s*\{[^}]*\}/)[0];
  assert.doesNotMatch(body, /radial-gradient/, "a gradient on body is hidden behind the root background");
});

test("round 4 A-2: a click before the first read finishes cannot erase saved themes", async () => {
  const { createThemeSaver } = require("../out-test/renderer/theme-saver.js");
  const onDisk = { active: T.PRESETS["warm-dusk"], saved: [T.PRESETS["warm-dusk"], T.PRESETS.midnight] };
  const file = { s: onDisk };
  let release;
  const bridge = {
    themeGet: () => new Promise((res) => { release = () => res({ ok: true, state: file.s }); }),
    themeSet: async (s) => { file.s = s; return { ok: true, state: s }; },
  };
  const saver = createThemeSaver(bridge, { show: () => {}, error: () => {} });
  const loading = saver.load();
  const saving = saver.update((cur) => ({ ...cur, active: T.modeCounterpart(cur.active, "light") })); // Light pressed at once
  release();
  await Promise.all([loading, saving]);
  assert.equal(file.s.saved.length, 2, "kept themes survive");
  assert.equal(file.s.active.mode, "light");
});

test("round 4 A-3: text must read at every point along the glow, not just its center", () => {
  // Every color is #767676, which reads on pure black (4.6:1) and on pure white (4.5:1) but not on the
  // gray in between. Checking only the two ends would accept this; checking along the glow must not.
  const g = "#767676";
  const { theme, fixes } = T.sanitizeTheme({ mode: "dark", bg: "#000000", surface: "#000000", ink: g, muted: g, line: g, accent: g, good: g, bad: g, warn: g, accentSoft: "#000000", warnSoft: "#000000", glow: "#FFFFFF", glowStrength: 1 });
  assert.ok(fixes.some((f) => /cannot be made readable/.test(f)), "rejected, not accepted as is");
  for (const k of [0, 0.25, 0.5, 0.75, 1]) {
    const m = (a, b) => "#" + [1, 3, 5].map((i) => Math.round(parseInt(a.slice(i, i + 2), 16) * (1 - k * theme.glowStrength) + parseInt(b.slice(i, i + 2), 16) * k * theme.glowStrength).toString(16).padStart(2, "0")).join("");
    const at = m(theme.bg, theme.glow);
    assert.ok(T.contrast(theme.ink, at) >= 4.4, `ink on ${at} (${k})`);
  }
});

test("round 4 A-4: both ways of closing the panel undo a live preview", () => {
  const app = fs.readFileSync(new URL("../src/renderer/App.tsx", import.meta.url), "utf-8");
  assert.match(app, /const closeTheme = \(\) => \{\s*theme\.undo\(\);\s*setThemeOpen\(false\);/);
  assert.match(app, /themeOpen \? closeTheme\(\) : setThemeOpen\(true\)/);
  assert.match(app, /onClose=\{closeTheme\}/);
});

test("round 4 A-5: an unreadable theme file is reported, a missing or damaged one is not", () => {
  const sub = fs.mkdtempSync(path.join(dir, "u-"));
  assert.deepEqual(loadTheme(() => sub), { active: null, saved: [] });
  fs.mkdirSync(path.join(sub, "theme.json")); // a folder where the file should be
  assert.throws(() => loadTheme(() => sub));
});

test("round 4 A-6/A-9: a failed save leaves no temp file; invisible characters are stripped", () => {
  const sub = fs.mkdtempSync(path.join(dir, "f-"));
  fs.mkdirSync(path.join(sub, "theme.json")); // the final rename cannot replace a folder with a file
  assert.throws(() => saveTheme(() => sub, { active: T.PRESETS.midnight, saved: [] }));
  assert.deepEqual(fs.readdirSync(sub).filter((f) => f.endsWith(".tmp")), []);
  assert.equal(T.validateTheme({ ...T.PRESETS.midnight, name: "A\uFEFF\u00ADb\u2060c\u{E0041}d" }).theme.name, "Abcd");
});

test("round 4 A-8: two different themes with the same name can both be kept; presets compare by value", () => {
  assert.equal(T.sameTheme(T.PRESETS.midnight, { ...T.PRESETS.midnight }), true);
  assert.equal(T.sameTheme(T.PRESETS.midnight, { ...T.PRESETS.midnight, accent: "#FF00AA" }), false);
  const cool1 = T.parseThemeIntent("cooler", T.PRESETS.midnight).theme;
  const cool2 = T.parseThemeIntent("cooler", T.PRESETS["warm-dusk"]).theme;
  assert.equal(cool1.name, cool2.name);
  assert.equal(T.sameTheme(cool1, cool2), false);
});

// ---- Glass cards are slightly see-through, so text is checked on the blended color ----

const hexToRgb = (x) => [1, 3, 5].map((i) => parseInt(x.slice(i, i + 2), 16));
const blend = (front, back, a) => "#" + hexToRgb(front).map((v, i) => Math.round(v * a + hexToRgb(back)[i] * (1 - a)).toString(16).padStart(2, "0")).join("").toUpperCase();
const mixHex = (a, b, t) => "#" + hexToRgb(a).map((v, i) => Math.round(v + (hexToRgb(b)[i] - v) * t).toString(16).padStart(2, "0")).join("").toUpperCase();

test("the card opacity in the stylesheet is the one the theme checks use", () => {
  const css = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "src", "renderer", "styles.css"), "utf-8");
  const m = /\.glass-card \{[^}]*color-mix\(in srgb, var\(--c-surface\) (\d+)%, transparent\)/.exec(css);
  assert.ok(m, "the glass card rule exists");
  assert.equal(Number(m[1]) / 100, T.GLASS_OPACITY);
  assert.ok(T.GLASS_OPACITY >= 0.84, "cards stay mostly opaque so text keeps its contrast");
  // Tailwind utilities live in a cascade layer; an unlayered .glass-card border would silently beat
  // border-l-4 / border-l-warn / border-bad. Keep it in the components layer, and keep saturate() out.
  assert.match(css, /@layer components \{\s*\.glass-card \{/);
  const rule = /\.glass-card \{[^}]*\}/.exec(css)[0];
  assert.doesNotMatch(rule, /saturate/);
});

test("text reads on every card color a glow can produce, in every preset and after validation", () => {
  const themes = [...Object.values(T.PRESETS), T.validateTheme({ ...T.PRESETS.midnight, glow: "#FFFFFF", glowStrength: 1, accent: "#FFFFFF" }).theme];
  for (const t of themes) {
    for (let i = 0; i <= 10; i++) {
      for (const behind of [mixHex(t.bg, t.glow, (t.glowStrength * i) / 10), mixHex(t.bg, t.accent, (t.glowStrength * 0.45 * i) / 10)]) {
        const card = blend(t.surface, behind, T.GLASS_OPACITY);
        assert.ok(T.contrast(t.ink, card) >= 4.5, `${t.name} ink on card at glow ${i}`);
        assert.ok(T.contrast(t.muted, card) >= 4.5, `${t.name} muted on card at glow ${i}`);
        for (const k of ["good", "bad", "warn"]) assert.ok(T.contrast(t[k], card) >= 4.5, `${t.name} ${k} on card at glow ${i}`);
      }
    }
  }
});
