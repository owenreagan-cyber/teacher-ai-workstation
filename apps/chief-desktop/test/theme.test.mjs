// Glass theme: readability is enforced before a theme is shown, chat commands work without a
// model, and the saved file is private and cannot smuggle in anything but colors and sizes.
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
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
  assert.ok(luminance(theme.ink) < 0.2);
});
function luminance(hex) {
  return T.contrast(hex, "#000000") / 21;
}

test("sizes are clamped: text never below normal, corners within range", () => {
  const { theme } = T.sanitizeTheme({ textScale: 0.5, radius: 999, glowStrength: 9 });
  assert.equal(theme.textScale, 1);
  assert.equal(theme.radius, 28);
  assert.equal(theme.glowStrength, 1);
  assert.equal(T.sanitizeTheme({ textScale: 5 }).theme.textScale, 1.3);
});

test("unknown keys, bad colors and non-objects are dropped", () => {
  const { theme } = T.sanitizeTheme({ accent: "red", ink: "url(javascript:1)", script: "x", __proto__: { bg: "#000000" } });
  assert.equal(theme.accent, T.PRESETS.midnight.accent);
  assert.ok(/^#[0-9A-F]{6}$/.test(theme.ink));
  assert.equal(theme.script, undefined);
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
  assert.equal(T.parseThemeIntent("reset", T.PRESETS["warm-dusk"]).theme.name, "Midnight");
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
  const file = T.PRESETS && path.join(dir, "theme.json");
  assert.equal(fs.statSync(file).mode & 0o777, 0o600);
  assert.ok(!fs.existsSync(file + ".tmp"));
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
