import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const { CosdConnectionManager } = require("../out/main/cosd/connection.js");
const { CosdClient } = require("../out/main/cosd/client.js");

const ep = { host: "127.0.0.1", port: 1, version: "1.0.0" };

function rig({ endpoint = ep, authed = true } = {}) {
  const proto = CosdClient.prototype;
  const saved = {
    discover: proto.discover,
    probeAuth: proto.probeAuth,
    connectionStateFromDiscover: proto.connectionStateFromDiscover,
  };
  let nextEndpoint = endpoint;
  proto.discover = async () => nextEndpoint;
  proto.probeAuth = async () => authed;
  proto.connectionStateFromDiscover = (e, a) => (!e ? "DISCONNECTED" : a ? "CONNECTED" : "AUTH_ERROR");
  return {
    setEndpoint: (e) => { nextEndpoint = e; },
    restore: () => Object.assign(proto, saved),
  };
}

test("a routine poll while connected never shows Connecting or Recovering", async () => {
  const r = rig();
  try {
    const seen = [];
    const m = new CosdConnectionManager((snap) => seen.push(snap.state));
    await m.refresh();
    assert.equal(m.snapshot().state, "CONNECTED");
    seen.length = 0;
    await m.refresh();
    await m.refresh();
    assert.ok(seen.length > 0, "state still reported");
    assert.ok(seen.every((s) => s === "CONNECTED"), `saw ${seen.join(",")}`);
  } finally { r.restore(); }
});

test("a first connect still shows Connecting, then Connected", async () => {
  const r = rig();
  try {
    const seen = [];
    const m = new CosdConnectionManager((snap) => seen.push(snap.state));
    await m.refresh();
    assert.deepEqual(seen, ["CONNECTING", "CONNECTED"]);
  } finally { r.restore(); }
});

test("when the engine really goes away the state drops to Disconnected", async () => {
  const r = rig();
  try {
    const m = new CosdConnectionManager();
    await m.refresh();
    r.setEndpoint(null);
    await m.refresh();
    assert.equal(m.snapshot().state, "DISCONNECTED");
  } finally { r.restore(); }
});
