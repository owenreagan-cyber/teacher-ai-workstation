import assert from "node:assert/strict";
import { test } from "node:test";

import { DEFAULT_OPS_PREFS, mergeOpsPrefs } from "../out/shared/ops-prefs.js";
import { CosdEventStream } from "../out/main/cosd/event-stream.js";

test("mergeOpsPrefs keeps only known settings with true/false values", () => {
  const merged = mergeOpsPrefs({ ...DEFAULT_OPS_PREFS }, {
    notifyTaskFailed: false,
    streamingAsk: "yes",
    notifyRecovery: 1,
    evil: true,
    constructor: { prototype: { x: 1 } },
    ...JSON.parse('{"__proto__": {"polluted": true}}'),
  });
  assert.equal(merged.notifyTaskFailed, false);
  assert.equal(merged.streamingAsk, DEFAULT_OPS_PREFS.streamingAsk);
  assert.equal(merged.notifyRecovery, DEFAULT_OPS_PREFS.notifyRecovery);
  assert.deepEqual(Object.keys(merged).sort(), Object.keys(DEFAULT_OPS_PREFS).sort());
  assert.equal({}.polluted, undefined);
});

test("mergeOpsPrefs ignores things that are not plain objects and never mutates its input", () => {
  const base = { ...DEFAULT_OPS_PREFS };
  for (const bad of [null, undefined, 5, "x", [true, false]]) {
    assert.deepEqual(mergeOpsPrefs(base, bad), DEFAULT_OPS_PREFS);
  }
  mergeOpsPrefs(base, { notifyTaskFailed: false });
  assert.deepEqual(base, DEFAULT_OPS_PREFS);
});

test("a late error from a replaced request does not close the new stream", async () => {
  const stream = new CosdEventStream();
  const ep = { host: "127.0.0.1", port: 1 };
  stream.connect(ep, "t", () => {});
  const first = stream.req;
  stream.connect({ host: "127.0.0.1", port: 2 }, "t", () => {});
  first.emit("error", new Error("late"));
  assert.equal(stream.isConnectedTo({ host: "127.0.0.1", port: 2 }), true);
  stream.disconnect();
  await new Promise((r) => setTimeout(r, 50));
});

test("a stream that has gone silent is treated as stale so the next poll replaces it", () => {
  const stream = new CosdEventStream();
  const ep = { host: "127.0.0.1", port: 1 };
  stream.connect(ep, "t", () => {});
  assert.equal(stream.isConnectedTo(ep, Date.now() + 10_000), true);
  assert.equal(stream.isConnectedTo(ep, Date.now() + 60_000), false);
  stream.disconnect();
});

test("event stream knows when it is already connected to the same daemon", () => {
  const stream = new CosdEventStream();
  const ep = { host: "127.0.0.1", port: 1 };
  assert.equal(stream.isConnectedTo(ep), false);
  stream.connect(ep, "t", () => {});
  assert.equal(stream.isConnectedTo(ep), true);
  assert.equal(stream.isConnectedTo({ host: "127.0.0.1", port: 2 }), false);
  stream.disconnect();
  assert.equal(stream.isConnectedTo(ep), false);
});
