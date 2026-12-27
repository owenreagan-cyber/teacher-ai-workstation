import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

import { dialogDetail, filesActions } from "../out/main/files-actions.js";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { FilesPage } = require("../out-test/renderer/Files.js");

const ID = "20270110090000-0a1b2c3d";
const HASH = "a".repeat(64);
const item = (over = {}) => ({ src: "/Users/t/Sorting/a.txt", dst: "/Users/t/Sorting/done/a.txt", size: 3, reason: "tidy", evidence: "title page", verdict: "ALLOW", guard: [], ...over });
const batch = (over = {}) => ({ batch_id: ID, kind: "move", status: "PENDING", plan_hash: HASH, can_approve: true, items: [item()], ...over });

/** A daemon that serves one batch and records every request, and a dialog that answers `choose`. */
function setup({ shown = batch(), choose = 1 } = {}) {
  const calls = [];
  const dialogs = [];
  const actions = filesActions(
    async (path, body) => {
      calls.push([path, body]);
      return { status: 200, body: body === undefined && path.includes("/batches/") ? { ok: true, batch: shown } : { ok: true, batches: [shown], control: {} } };
    },
    async (options) => {
      dialogs.push(options);
      return { response: choose };
    },
  );
  const posts = () => calls.filter(([, body]) => body !== undefined);
  return { actions, calls, dialogs, posts };
}

test("approve shows the real paths in a native dialog and only then posts the hash", async () => {
  const s = setup();
  assert.deepEqual(await s.actions.approve(ID, HASH), { ok: true });
  assert.equal(s.dialogs.length, 1);
  const [d] = s.dialogs;
  assert.deepEqual([d.buttons, d.defaultId, d.cancelId], [["Not now", "Approve"], 0, 0]);
  assert.match(d.detail, /From {2}\/Users\/t\/Sorting\/a\.txt\nTo {6}\/Users\/t\/Sorting\/done\/a\.txt/);
  assert.deepEqual(s.posts(), [[`/v1/files/batches/${ID}/approve`, { plan_hash: HASH }]]);
});

test("declining the dialog, or a dialog that fails, posts nothing", async () => {
  const s = setup({ choose: 0 });
  assert.equal((await s.actions.approve(ID, HASH)).declined, true);
  assert.deepEqual(s.posts(), []);
  const broken = filesActions(async (path, body) => {
    assert.equal(body, undefined, "nothing may be posted");
    return { status: 200, body: { ok: true, batch: batch() } };
  }, async () => { throw new Error("no window"); });
  assert.equal((await broken.approve(ID, HASH)).declined, true);
});

test("a batch that changed, is blocked, or is half readable is never offered for approval", async () => {
  for (const shown of [
    batch({ plan_hash: "b".repeat(64) }),
    batch({ batch_id: "20270110090000-ffffffff" }),
    batch({ can_approve: false }),
    batch({ items: [item({ verdict: "BLOCK" })] }),          // the daemon's flag is not trusted alone
    batch({ status: "REJECTED" }),
    batch({ items: [item(), { src: "/x" }] }),
  ]) {
    const s = setup({ shown });
    assert.equal((await s.actions.approve(ID, HASH)).ok, false);
    assert.equal(s.dialogs.length, 0, JSON.stringify(shown));
    assert.deepEqual(s.posts(), []);
  }
});

test("the dialog cannot be disguised by characters in a file name, and says how many are not listed", () => {
  const many = Array.from({ length: 11 }, (_, n) => item({ src: `/s/${n}\u202Egnp.exe\nTo      /safe`, dst: `/d/${"x".repeat(200)}/end${n}.txt` }));
  const detail = dialogDetail(batch({ items: many }));
  assert.ok(!/[\u202E]/.test(detail));
  assert.equal(detail.split("\n").filter((l) => l.startsWith("To      ")).length, 8);
  assert.match(detail, /…and 3 more/);
  assert.match(detail, /end0\.txt/, "the file name survives shortening");
});

test("the dialog names every destination folder, and a batch with too many is not offered", async () => {
  const hidden = Array.from({ length: 12 }, (_, n) => item({ src: `/s/${n}.txt`, dst: n === 11 ? "/elsewhere/11.txt" : `/s/done/${n}.txt` }));
  assert.match(dialogDetail(batch({ items: hidden })), /1 × \/s {2}→ {2}\/elsewhere/);
  const scattered = Array.from({ length: 13 }, (_, n) => item({ src: `/s/${n}.txt`, dst: `/d${n}/${n}.txt` }));
  const s = setup({ shown: batch({ items: scattered }) });
  assert.equal((await s.actions.approve(ID, HASH)).ok, false);
  assert.deepEqual([s.dialogs.length, s.posts().length], [0, 0]);
});

test("while a job is running, pause and refresh stay usable and the card shows disguised names plainly", () => {
  const html = render({ batches: [batch({ items: [item({ src: "/s/a\u202Egnp.exe" })] })] }, { initialBusy: true });
  assert.match(html, /disabled=""[^>]*>Approve/);
  assert.doesNotMatch(html, /disabled=""[^>]*>(Pause file jobs|Refresh)/);
  assert.ok(!html.includes("\u202E") && html.includes("/s/a\uFFFDgnp.exe"));
});

test("resuming asks first; pausing, declining and undoing do not", async () => {
  const no = setup({ choose: 0 });
  assert.equal((await no.actions.pause(false)).declined, true);
  assert.deepEqual(no.posts(), []);
  const s = setup({ choose: 0 });
  await s.actions.pause(true);
  await s.actions.reject(ID, HASH);
  await s.actions.undo(ID);
  assert.equal(s.dialogs.length, 0);
  assert.equal(s.posts().length, 3);
});

test("ids, hashes and paths from the window are checked before anything is requested", async () => {
  const s = setup();
  for (const run of [
    () => s.actions.approve("../../v1/stop", HASH),
    () => s.actions.approve(ID, "short"),
    () => s.actions.undo(`${ID}/approve`),
    () => s.actions.edit(ID, HASH, [{ src: "relative" }]),
    () => s.actions.edit(ID, HASH, []),
    () => s.actions.pause("yes"),
  ]) await assert.rejects(async () => run());
  assert.deepEqual(s.calls, []);
});

const bridge = {};
const render = (data, props = {}) => renderToStaticMarkup(React.createElement(FilesPage, { bridge, initial: { ok: true, batches: [], paused: false, stopped: false, problem: "", ...data }, ...props }));
const text = (html) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&gt;/g, ">").replace(/\s+/g, " ");

test("the card shows source, destination, reason, evidence, plan hash and the guard result", () => {
  const html = render({ batches: [batch()] });
  for (const want of ["/Users/t/Sorting/a.txt", "/Users/t/Sorting/done/a.txt", "tidy", "title page", HASH, "Guard: ALLOW", "Approve", "Not now", "Edit"]) {
    assert.ok(text(html).includes(want), want);
  }
  assert.doesNotMatch(html, /disabled=""[^>]*>Approve/);
});

test("a blocked batch cannot be approved from the card, and says why", () => {
  const html = render({ batches: [batch({ can_approve: false, items: [item({ verdict: "BLOCK", guard: ["a backup lists this file"] })] })], problem: "no folders are approved yet" });
  assert.match(html, /disabled=""[^>]*>Approve/);
  assert.ok(text(html).includes("Guard: BLOCK — a backup lists this file"));
  assert.ok(text(html).includes("No files can be moved: no folders are approved yet."));
});

test("an applied batch offers undo, not approval", () => {
  const t = text(render({ batches: [batch({ status: "applied", can_approve: false })] }));
  assert.ok(t.includes("Undo") && !t.includes("Approve") && t.includes("Done"));
});
