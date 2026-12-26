import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { confirmOwner, whenOwnerConfirms, cleanSubject, ALLOW, NOT_NOW, DECLINED } = require("../out/main/owner-confirm.js");

const ACTIONS = ["enrollment-approve", "device-create", "device-profile-change", "device-bootstrap", "device-enable", "credential-rotate", "protection-off", "resume"];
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

test("names that exist on Object are not actions", async () => {
  for (const name of ["constructor", "toString", "__proto__", "hasOwnProperty"]) {
    let shown = false;
    assert.equal(await confirmOwner(name, async () => { shown = true; return { response: ALLOW }; }), false, name);
    assert.equal(shown, false, name);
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

test("the dialog names the device, from the subject main looked up, with control characters removed", async () => {
  let seen;
  await whenOwnerConfirms("device-enable", async (o) => { seen = o; return { response: NOT_NOW }; }, () => {}, () => "Room 12 iPad (school)\u0000\n\u202Ehacked");
  assert.match(seen.detail, /^Room 12 iPad \(school\) .*hacked\n\n/);
  assert.ok(!/[\u0000-\u001f]/.test(seen.detail.split("\n\n")[0]));
  assert.equal(cleanSubject("a".repeat(500)).length, 80);
  // Invisible direction changers and zero-width characters cannot reorder or hide the name.
  assert.equal(cleanSubject("Ro\u202Eom\u200B 1\u2066x\u2069"), "Ro om 1 x");
  assert.equal(cleanSubject(42), "");
});

test("a failing name lookup still shows the dialog, just without the name", async () => {
  let shown = 0;
  const result = await whenOwnerConfirms("resume", async () => { shown += 1; return { response: ALLOW }; }, () => "ran", () => { throw new Error("cosd down"); });
  assert.equal(shown, 1);
  assert.equal(result, "ran");
});

test("a renamed device is not re-confirmed but a profile change is", () => {
  const main = fs.readFileSync(new URL("../src/main/main.ts", import.meta.url), "utf8");
  const start = main.indexOf('handle("chief:device-update"');
  const block = main.slice(start, main.indexOf("\n  handle(", start + 10));
  assert.ok(/change\.device_profile === undefined\) return runtime\.updateDevice/.test(block));
  assert.ok(block.includes('whenOwnerConfirms("device-profile-change"'));
});

test("every call that grants access sits inside the native confirmation", () => {
  const main = fs.readFileSync(new URL("../src/main/main.ts", import.meta.url), "utf8");
  const code = main.split("\n").filter((line) => !line.trim().startsWith("//")).join("\n");
  for (const call of ["approveEnrollment", "createDevice", "deviceEnable", "bootstrapDevice", "rotateDeviceCredential", "resume"]) {
    const uses = code.split("\n").filter((line) => line.includes(`runtime.${call}(`) && !(line.includes("native-menu") && line.includes('action === "stop"')));
    assert.ok(uses.length >= 1, call);
    for (const line of uses) assert.ok(line.includes("whenOwnerConfirms("), `${call}: ${line.trim()}`);
  }
});
