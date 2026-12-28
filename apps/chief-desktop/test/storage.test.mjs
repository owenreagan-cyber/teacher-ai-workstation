import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

import { filesActions } from "../out/main/files-actions.js";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const { StoragePage } = require("../out-test/renderer/Storage.js");
const { parseStorage } = require("../out-test/shared/storage.js");

const body = (over = {}) => ({
  ok: true,
  trend: [{ at: "2027-01-02T10:00:00+00:00", level: "red", disk_free_gb: 40, disk_free_pct: 5, swap_used_gb: 1, vm_used_gb: 2, memory_free_pct: 60 }],
  growth: [{ folder: "/Users/t/Sorting/b\u202e", grew_bytes: 5000, size_bytes: 9000, since: "2027-01-01T10:00:00+00:00" }],
  quarantine: [{ batch_id: "x", held: "/h", origin: "/Users/t/old.txt", size: 3, days_left: 12 }, { batch_id: "y", problem: "cannot be read" }],
  pending: [{ batch_id: "20270110090000-0a1b2c3d", kind: "move", files: 3 }],
  control: { paused: false, stopped: false },
  config_problem: "",
  ...over,
});
const render = (view) => renderToStaticMarkup(React.createElement(StoragePage, { bridge: {}, initial: view }));

test("storage shows the level, growth, days left, waiting batches, pause and stop", () => {
  const html = render(parseStorage(body()));
  for (const text of ["40 GB", "5%, red", "12 days left", "move · 3 files", "Pause file jobs", "Stop everything", "1 record(s) cannot be read"]) {
    assert.ok(html.includes(text), text);
  }
  assert.ok(!html.includes("\u202e"), "direction-changing characters are neutralised");
});

test("a missing figure says so rather than showing zero, and a stop offers resume", () => {
  const html = render(parseStorage(body({ trend: [{ at: "2027-01-02T10:00:00+00:00" }], control: { paused: true, stopped: true } })));
  assert.ok(html.includes("could not verify free"));
  assert.ok(html.includes("Resume Master Chief") && html.includes("Resume file jobs"));
});

test("an odd answer is refused, and measure and propose post only fixed empty bodies", async () => {
  assert.equal(parseStorage({ ok: true }), null);
  assert.equal(parseStorage(body({ control: undefined })), null, "unknown brake state is not shown as running");
  assert.equal(parseStorage(body({ quarantine: undefined })), null, "a missing section is not an empty one");
  const flagged = parseStorage(body({ quarantine: [{ origin: "/o", size: 1, days_left: 2, problem: "x" }] }));
  assert.deepEqual([flagged.quarantine, flagged.quarantineUnreadable], [[], 1]);
  for (const broken of [{ pending: [{ batch_id: "b", files: null }] }, { growth: [{ folder: "/f" }] }]) {
    assert.equal(parseStorage(body(broken)), null, JSON.stringify(broken));
  }
  assert.equal(parseStorage(body({ pending: [{ batch_id: "b", kind: "move\u202e", files: 1 }] })).pending[0].kind.includes("\u202e"), false);
  const odd = parseStorage(body({ quarantine: [{ origin: "/o", size: 1 }] }));
  assert.deepEqual([odd.quarantine, odd.quarantineUnreadable], [[], 1], "missing days left is not zero days");
  const calls = [];
  const actions = filesActions(async (path, sent) => {
    calls.push([path, sent]);
    return { status: 200, body: body() };
  }, async () => assert.fail("no dialog for reading"));
  assert.equal((await actions.storage()).ok, true);
  await actions.measure();
  await actions.propose();
  assert.deepEqual(calls, [["/v1/files/storage", undefined], ["/v1/files/measure", {}], ["/v1/files/propose", {}]]);
});
