import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { confirmOwner, whenOwnerConfirms, ALLOW, NOT_NOW, DECLINED } = require("../out/main/owner-confirm.js");

const ACTIONS = ["enrollment-approve", "device-bootstrap", "device-enable", "credential-rotate", "resume"];
const answer = (response) => async () => ({ response });

test("only the Allow button confirms; Not now, Escape and a failing dialog do not", async () => {
  for (const action of ACTIONS) {
    assert.equal(await confirmOwner(action, answer(ALLOW)), true, action);
    assert.equal(await confirmOwner(action, answer(NOT_NOW)), false, action);
    assert.equal(await confirmOwner(action, answer(-1)), false, action);
    assert.equal(await confirmOwner(action, async () => { throw new Error("boom"); }), false, action);
  }
});

test("the dialog never defaults to the approving button and Escape declines", async () => {
  for (const action of ACTIONS) {
    let seen;
    await confirmOwner(action, async (options) => { seen = options; return { response: NOT_NOW }; });
    assert.equal(seen.defaultId, NOT_NOW);
    assert.equal(seen.cancelId, NOT_NOW);
    assert.equal(seen.buttons[NOT_NOW], "Not now");
    assert.equal(seen.noLink, true);
  }
});

test("an unknown action is refused without showing anything", async () => {
  let shown = false;
  assert.equal(await confirmOwner("format-the-disk", async () => { shown = true; return { response: ALLOW }; }), false);
  assert.equal(shown, false);
});

test("whenOwnerConfirms runs the action only after a native yes", async () => {
  let ran = 0;
  const act = () => { ran += 1; return { ok: true }; };
  assert.deepEqual(await whenOwnerConfirms("resume", answer(NOT_NOW), act), DECLINED);
  assert.equal(ran, 0);
  assert.deepEqual(await whenOwnerConfirms("resume", answer(ALLOW), act), { ok: true });
  assert.equal(ran, 1);
  assert.equal(DECLINED.ok, false);
});

test("the access-granting handlers in main.ts all go through the native confirmation", () => {
  const main = fs.readFileSync(new URL("../src/main/main.ts", import.meta.url), "utf8");
  for (const [channel, action] of [
    ["chief:enrollment-approve", "enrollment-approve"],
    ["chief:devices-bootstrap", "device-bootstrap"],
    ["chief:device-enable", "device-enable"],
    ["chief:device-rotate-credential", "credential-rotate"],
    ["chief:resume", "resume"],
  ]) {
    const start = main.indexOf(`handle("${channel}"`);
    assert.ok(start > 0, channel);
    const block = main.slice(start, main.indexOf("\n  handle(", start + 10));
    assert.ok(block.includes(`whenOwnerConfirms("${action}"`), `${channel} must ask natively`);
  }
});
