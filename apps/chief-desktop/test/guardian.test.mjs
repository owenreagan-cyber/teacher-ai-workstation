import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

import { filesActions } from "../out/main/files-actions.js";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { GuardianSection } = require("../out-test/renderer/Guardian.js");
const { parseGuardian, validatePatch } = require("../out-test/shared/guardian.js");

const body = (over = {}, settings = {}) => ({
  ok: true,
  settings: { enabled: false, amber: 15, red: 8, critical: 2, weekday: 5, at: "17:00", tools: ["uv"], ...settings },
  tools: ["uv", "homebrew"],
  volumes: [{ name: "Macintosh HD", free_bytes: 1, total_bytes: 100, level: "critical" }],
  checked_at: "", waiting: "",
  digest: { runs: [{ at: "2027-01-09T18:00:00", tool: "uv", ok: true, freed: null }], freed_bytes: 0, unverified_runs: 1, waiting_batches: 2 },
  ...over,
});

function harness(settings, answer) {
  const calls = [], dialogs = [];
  const call = async (path, sent) => { calls.push([path, sent]); return { status: 200, body: body({}, settings) }; };
  const show = async (o) => { dialogs.push(o); return { response: answer }; };
  return { calls, dialogs, actions: filesActions(call, show), writes: () => calls.filter(([, b]) => b !== undefined) };
}

test("a missing section gives no view, never an empty or off one", () => {
  assert.ok(parseGuardian(body()));
  for (const gone of [{ settings: undefined }, { digest: undefined }, { volumes: undefined }, { tools: undefined }, { ok: false }]) {
    assert.equal(parseGuardian(body(gone)), null, JSON.stringify(gone));
  }
  assert.equal(parseGuardian(body({ digest: { runs: [] } })), null);
});

test("turning it on or adding a tool asks Owen first", async () => {
  for (const patch of [{ enabled: true }, { tools: ["uv", "homebrew"] }]) {
    const no = harness({}, 0);
    assert.equal((await no.actions.guardianSettings(patch)).declined, true);
    assert.deepEqual(no.writes(), []);
    const yes = harness({}, 1);
    await yes.actions.guardianSettings(patch);
    assert.equal(yes.writes().length, 1);
  }
  const asked = harness({}, 0);
  await asked.actions.guardianSettings({ tools: ["homebrew"] });
  assert.match(asked.dialogs[0].detail, /old versions/);
});

test("turning it off or removing a tool needs no dialog", async () => {
  const h = harness({ enabled: true }, 0);
  await h.actions.guardianSettings({ enabled: false });
  await h.actions.guardianSettings({ tools: [] });
  assert.deepEqual([h.dialogs.length, h.writes().length], [0, 2]);
});

test("only known settings leave the window", () => {
  for (const bad of [{}, { extra: 1 }, { enabled: "yes" }, { at: "5pm" }, { tools: [1] }, null]) {
    assert.throws(() => validatePatch(bad), JSON.stringify(bad));
  }
});

test("the screen shows the low volume and what was not measured", () => {
  const html = renderToStaticMarkup(React.createElement(GuardianSection, { bridge: {}, initial: parseGuardian(body()) }));
  for (const text of ["Urgent: ", "Macintosh HD", "2 batches waiting", "not measured", "also removes old versions"]) {
    assert.ok(html.includes(text), text);
  }
});
