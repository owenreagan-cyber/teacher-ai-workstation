import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { VersionChip, UpdateBanner, UpdatesSection } = require("../out-test/renderer/Updates.js");
const { SettingsPage } = require("../out-test/renderer/Settings.js");

const info = { version: "0.5.0", commit: "060cd59" + "a".repeat(33), branch: "main", dirty: false, builtAt: null, packaged: true };
const h = React.createElement;
const noop = async () => undefined;
const state = (status, over = {}) => ({ info, status, installError: null, check: noop, install: noop, ...over });
const avail = { state: "available", checkedAt: 1, count: 2, latestVersion: "0.6.0", changes: ["second change", "first change"] };

test("the top bar shows the version Owen can say out loud", () => {
  const html = renderToStaticMarkup(h(VersionChip, { info }));
  assert.match(html, /MC v0\.5\.0 beta · 060cd59/);
  assert.equal(renderToStaticMarkup(h(VersionChip, { info: null })), "");
});

test("the banner appears only for an available update, with the changes and an Update and restart button", () => {
  const html = renderToStaticMarkup(h(UpdateBanner, { state: state(avail) }));
  assert.match(html, /Update available: MC v0\.6\.0 \(2 changes\)\./);
  assert.match(html, /second change/);
  assert.match(html, /Update and restart/);
  assert.match(html, /does not restart unless you press the button/);
  assert.match(renderToStaticMarkup(h(UpdateBanner, { state: state(avail) })), />Later</);
  for (const s of [{ state: "idle" }, { state: "checking" }, { state: "current", checkedAt: 1 }, { state: "unknown", checkedAt: 1, reason: "x" }, { state: "error", checkedAt: 1, message: "x" }]) {
    assert.equal(renderToStaticMarkup(h(UpdateBanner, { state: state(s) })), "", s.state);
  }
});

test("Later hides the banner, an install error shows on it, and installing says what is happening", () => {
  assert.equal(renderToStaticMarkup(h(UpdateBanner, { state: state(avail), initialHidden: true })), "");
  assert.match(renderToStaticMarkup(h(UpdateBanner, { state: state(avail, { installError: "The project folder has unsaved changes." }) })), /unsaved changes/);
  assert.match(renderToStaticMarkup(h(UpdateBanner, { state: state({ state: "installing" }) })), /rebuilds \(about two minutes\) and reopens/);
});

test("Settings shows the build, the check result, and Check for updates", () => {
  const html = renderToStaticMarkup(h(UpdatesSection, { state: state({ state: "current", checkedAt: 1 }) }));
  assert.match(html, /MC v0\.5\.0 beta · 060cd59/);
  assert.match(html, /Master Chief is up to date\./);
  assert.match(html, /Check for updates/);
  assert.doesNotMatch(html, /Update and restart/);
  const avHtml = renderToStaticMarkup(h(UpdatesSection, { state: state(avail) }));
  assert.match(avHtml, /Update and restart/);
});

test("the Settings page leaves the Updates section out when the bridge has no update functions", () => {
  const bridge = { configGet: noop, configSet: noop, setProtection: noop };
  const html = renderToStaticMarkup(h(SettingsPage, { windowState: null, onWindowState: () => undefined, bridge }));
  assert.doesNotMatch(html, /settings-updates/);
});

test("the Settings page shows the Updates section, with the build, when the bridge has the update functions", () => {
  const bridge = { configGet: noop, configSet: noop, setProtection: noop, buildInfo: async () => info, updateStatus: async () => ({ state: "idle" }), updateCheck: async () => ({ state: "idle" }), updateInstall: async () => ({ ok: true }) };
  const html = renderToStaticMarkup(h(SettingsPage, { windowState: null, onWindowState: () => undefined, bridge }));
  assert.match(html, /id="settings-updates"/);
  assert.match(html, />Updates</);
  assert.match(html, /Check for updates/);
});
