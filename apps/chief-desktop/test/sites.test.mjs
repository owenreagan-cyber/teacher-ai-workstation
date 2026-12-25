// Approved websites in the desktop shell: the card, the native confirmation, argv, the runner, and
// who may call it. Fake cos executables plus the real cos against a temp state folder (synthetic data).
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { after, test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { cosEnv } from "./cos-env.mjs";

const require = createRequire(import.meta.url);
const { buildArgs, ArgsError } = require("../out/main/args.js");
const { CosRunner } = require("../out/main/cos.js");
const { isSiteHost, toSitesReport, approvalPrompt } = require("../out/shared/sites.js");
const { toBlock, toBlocks } = require("../out/shared/blocks.js");
const { confirmSite, approveSite, ALLOW, NOT_NOW } = require("../out/main/site-approval.js");
const T = require("../out/shared/ipc-trust.js");
const { BlockList } = require("../out-test/renderer/Blocks.js");
const { WebsitesSection } = require("../out-test/renderer/Websites.js");

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "chief-sites-test-"));
after(() => fs.rmSync(dir, { recursive: true, force: true }));

// The same cases cos/approved_sites.py is tested with (tests/cos/test_web_fetch.py HostNameTests).
const GOOD = ["espn.com", "www.nba.com", "xn--bcher-kva.example", "a-b.co", "x.y.z.example"];
const BAD = ["", "espn", "https://espn.com", "espn.com/scores", "espn.com:8080", "user@espn.com", "127.0.0.1",
  "10.0.0.5", "0x7f.0.0.1", "0x7f.0x0.0x0.0x1", "2130706433", "localhost", "a.localhost", "printer.local", "router.lan",
  "x.internal", "1.arpa", "bad name.com", "-a.com", "a-.com", "a..com", "espn.com?x=1", "[::1]", "e%73pn.com",
  "a".repeat(64) + ".com", "espn.123", "ESPN.com", "espn.com.", "--help", "-x.com", "espn.com extra", "é.com", null, 5, undefined, {}];

test("site names are validated exactly like cos validates them", () => {
  for (const h of GOOD) assert.equal(isSiteHost(h), true, h);
  for (const h of BAD) assert.equal(isSiteHost(h), false, String(h));
});

test("the sites list is rebuilt field by field; one bad row rejects it", () => {
  const ok = { ok: true, sites: [{ host: "espn.com", approved_at: "2026-12-24T17:00:00-05:00", note: "sports", extra: "x" }] };
  assert.deepEqual(toSitesReport(ok), { sites: [{ host: "espn.com", approved_at: "2026-12-24T17:00:00-05:00", note: "sports" }] });
  assert.deepEqual(toSitesReport({ sites: [] }), { sites: [] });
  for (const bad of [null, [], { sites: "x" },
    { sites: Array.from({ length: 61 }, () => ({ host: "espn.com", approved_at: "", note: "" })) }]) {
    assert.equal(toSitesReport(bad), null);
  }
  // One odd row is left out; it never hides the rest and never reaches the screen or an argv.
  const mixed = toSitesReport({ sites: [{ host: "127.0.0.1", approved_at: "", note: "" }, { host: "espn.com", approved_at: "2026-12-24", note: "" },
    { host: "nba.com", approved_at: 5, note: "" }, { host: "cnn.com", approved_at: "", note: "x".repeat(81) }] });
  assert.deepEqual(mixed, { sites: [{ host: "espn.com", approved_at: "2026-12-24", note: "" }] });
});

test("argv for the three site actions, and only a validated name ever reaches it", () => {
  assert.deepEqual(buildArgs("sites-list"), ["sites", "list", "--json"]);
  assert.deepEqual(buildArgs("sites-approve", { host: "espn.com" }), ["sites", "approve", "--json", "--", "espn.com"]);
  assert.deepEqual(buildArgs("sites-revoke", { host: "espn.com" }), ["sites", "revoke", "--json", "--", "espn.com"]);
  for (const action of ["sites-approve", "sites-revoke"]) {
    for (const host of BAD) assert.throws(() => buildArgs(action, { host }), ArgsError, `${action} ${String(host)}`);
    assert.throws(() => buildArgs(action, {}), ArgsError);
  }
});

test("a site_approval block keeps a valid name and drops anything else", () => {
  assert.deepEqual(toBlock({ type: "site_approval", host: "espn.com" }), { type: "site_approval", host: "espn.com" });
  assert.deepEqual(toBlock({ type: "site_approval", host: "espn.com", href: "https://evil.example" }), { type: "site_approval", host: "espn.com" });
  for (const host of BAD) assert.equal(toBlock({ type: "site_approval", host }), null, String(host));
  const kept = toBlocks([{ type: "text", text: "hi" }, { type: "site_approval", host: "127.0.0.1" }, { type: "site_approval", host: "nba.com" }]);
  assert.deepEqual(kept.map((b) => b.type), ["text", "site_approval"]);
});

test("the native confirmation: Allow is never the default, and anything but Allow declines", async () => {
  const seen = [];
  const answer = (response) => async (options) => { seen.push(options); return { response }; };
  assert.equal(await confirmSite("espn.com", answer(ALLOW)), true);
  const o = seen[0];
  assert.deepEqual(o.buttons, ["Not now", "Allow"]);
  assert.equal(o.defaultId, NOT_NOW);
  assert.equal(o.cancelId, NOT_NOW);
  assert.ok(o.message.includes("espn.com") && o.detail.includes("espn.com"));
  assert.match(o.detail, /no login or cookies/);
  assert.equal(await confirmSite("espn.com", answer(NOT_NOW)), false);
  assert.equal(await confirmSite("espn.com", answer(-1)), false);
  assert.equal(await confirmSite("espn.com", answer(2)), false);
  assert.equal(await confirmSite("espn.com", async () => { throw new Error("closed"); }), false);
  const never = async () => { throw new Error("must not open a dialog for a bad name"); };
  for (const host of BAD) assert.equal(await confirmSite(host, never), false, String(host));
  assert.match(approvalPrompt("espn.com").message, /^Let Master Chief read pages on espn\.com\?$/);
});

test("the approve flow asks cos only after Allow; declining or a bad name never reaches cos", async () => {
  const calls = [];
  const runtime = {
    sitesList: async () => { calls.push("list"); return { ok: true, declined: false, sites: [] }; },
    sitesApprove: async (h) => { calls.push(`approve ${h}`); return { ok: true, declined: false, sites: [{ host: h, approved_at: "", note: "" }] }; },
  };
  const say = (response) => async () => ({ response });
  assert.deepEqual((await approveSite("espn.com", say(ALLOW), runtime)).sites.map((s) => s.host), ["espn.com"]);
  assert.deepEqual(calls, ["approve espn.com"]);
  calls.length = 0;
  const no = await approveSite("espn.com", say(NOT_NOW), runtime);
  assert.equal(no.declined, true);
  assert.deepEqual(calls, ["list"]);
  calls.length = 0;
  for (const host of ["127.0.0.1", "--help", undefined]) {
    const bad = await approveSite(host, say(ALLOW), runtime);
    assert.equal(bad.declined, true);
  }
  assert.equal(calls.some((c) => c.startsWith("approve")), false);
  const failing = { ...runtime, sitesList: async () => ({ ok: false, error: "x", error_kind: "internal" }) };
  assert.equal((await approveSite("espn.com", say(NOT_NOW), failing)).ok, false);
});

function fakeCos(name, body) {
  const file = path.join(dir, name);
  fs.writeFileSync(file, `#!${process.execPath}\n${body}\n`, { mode: 0o700 });
  return file;
}

test("approve runs cos once, then reads the list back; a bad name never starts cos", async () => {
  const log = path.join(dir, "calls.log");
  const cos = fakeCos("sites-cos", `const fs = require("fs"); const a = process.argv.slice(2);
    fs.appendFileSync(${JSON.stringify(log)}, JSON.stringify(a) + "\\n");
    if (a[1] === "list") console.log(JSON.stringify({ ok: true, sites: [{ host: "espn.com", approved_at: "2026-12-24", note: "" }] }));
    else console.log(JSON.stringify({ ok: true, action: a[1], host: a[4], changed: true }));`);
  const runner = new CosRunner(cos);
  const res = await runner.sitesApprove("espn.com");
  assert.deepEqual(res, { ok: true, declined: false, sites: [{ host: "espn.com", approved_at: "2026-12-24", note: "" }] });
  assert.deepEqual(fs.readFileSync(log, "utf8").trim().split("\n").map((l) => JSON.parse(l)),
    [["sites", "approve", "--json", "--", "espn.com"], ["sites", "list", "--json"]]);
  fs.rmSync(log);
  for (const host of ["--help", "127.0.0.1", "https://espn.com", "espn.com; touch x"]) {
    const bad = await runner.sitesApprove(host);
    assert.equal(bad.ok, false);
    assert.equal(bad.error_kind, "usage");
  }
  assert.equal(fs.existsSync(log), false, "cos was never started for a bad name");
});

test("cos refusing a change comes back as a failure, and an odd list is not trusted", async () => {
  const refuses = fakeCos("refuse-cos", `console.log(JSON.stringify({ ok: false, error: "60 sites are already approved", error_kind: "usage" })); process.exit(2);`);
  const r = await new CosRunner(refuses).sitesApprove("espn.com");
  assert.deepEqual(r, { ok: false, error: "60 sites are already approved", error_kind: "usage" });
  const odd = fakeCos("odd-cos", `console.log(JSON.stringify({ ok: true, sites: [{ host: "127.0.0.1", approved_at: "", note: "" }] }));`);
  // The odd row is left out, never shown or used; the list itself is still returned.
  assert.deepEqual(await new CosRunner(odd).sitesList(), { ok: true, declined: false, sites: [] });
  const notAList = fakeCos("notlist-cos", `console.log(JSON.stringify({ ok: true, sites: "x" }));`);
  assert.equal((await new CosRunner(notAList).sitesList()).ok, false);
});

test("a change that worked is reported as done even when only the follow-up list fails", async () => {
  const cos = fakeCos("listfail-cos", `const a = process.argv.slice(2);
    if (a[1] === "list") { console.log(JSON.stringify({ ok: false, error: "boom", error_kind: "internal" })); process.exit(1); }
    console.log(JSON.stringify({ ok: true, action: a[1], host: a[4], changed: true }));`);
  const runner = new CosRunner(cos);
  assert.deepEqual(await runner.sitesApprove("espn.com"), { ok: true, declined: false, sites: [] });
  assert.deepEqual(await runner.sitesRevoke("espn.com"), { ok: true, declined: false, sites: [] });
  // but when the change itself fails, that is still a failure
  const failsFirst = fakeCos("changefail-cos", `console.log(JSON.stringify({ ok: false, error: "no", error_kind: "usage" })); process.exit(2);`);
  assert.equal((await new CosRunner(failsFirst).sitesApprove("espn.com")).ok, false);
});

function realCos(state) {
  return fakeCos(`real-cos-${path.basename(state)}`, `
    const { spawnSync } = require("node:child_process");
    const r = spawnSync(${JSON.stringify(path.join(REPO, "bin", "cos"))}, process.argv.slice(2), {
      env: ${JSON.stringify(cosEnv(state))}, encoding: "utf8" });
    process.stdout.write(r.stdout); process.stderr.write(r.stderr); process.exit(r.status ?? 1);`);
}

test("the real cos: approve, list and revoke round-trip in a temp state folder", async () => {
  const state = fs.mkdtempSync(path.join(dir, "state-"));
  const runner = new CosRunner(realCos(state));
  assert.deepEqual(await runner.sitesList(), { ok: true, declined: false, sites: [] });
  const added = await runner.sitesApprove("espn.com");
  assert.equal(added.ok, true);
  assert.deepEqual(added.sites.map((s) => s.host), ["espn.com"]);
  const gone = await runner.sitesRevoke("espn.com");
  assert.deepEqual(gone.sites, []);
});

test("the real cos answers an unapproved read with a card both validators accept; an approved site gets none", async () => {
  const state = fs.mkdtempSync(path.join(dir, "state-"));
  const cos = realCos(state);
  const res = await new CosRunner(cos).ask("read https://example.org/news", "sites");
  assert.equal(res.ok, true);
  assert.deepEqual(res.blocks.filter((b) => b.type === "site_approval"), [{ type: "site_approval", host: "example.org" }]);
  const raw = JSON.parse(require("node:child_process").execFileSync(cos, ["ask", "--json", "--", "read https://example.org/news"], { encoding: "utf8" }));
  assert.deepEqual(res.blocks, raw.blocks, "nothing dropped: Python and TypeScript agree");
  await new CosRunner(cos).sitesApprove("example.org");
  const again = await new CosRunner(cos).ask("read https://example.org/news", "sites");
  assert.equal(again.ok, true);
  assert.equal(again.blocks.some((b) => b.type === "site_approval"), false);
});

test("the companion can never call the site channels; the main window can", () => {
  const base = { urlOk: true, fromMain: false, fromCompanion: false };
  for (const ch of ["chief:sites-list", "chief:sites-approve", "chief:sites-revoke"]) {
    assert.equal(T.COMPANION_CHANNELS.includes(ch), false, ch);
    assert.equal(T.senderAllowed({ ...base, fromCompanion: true, channel: ch }), false, ch);
    assert.equal(T.senderAllowed({ ...base, fromMain: true, channel: ch }), true, ch);
    assert.equal(T.senderAllowed({ ...base, channel: ch }), false, ch);
  }
});

test("the approval card shows the site, a 44 px Approve button, and what it covers", () => {
  const html = renderToStaticMarkup(React.createElement(BlockList, {
    blocks: [{ type: "text", text: "espn.com isn't approved yet." }, { type: "site_approval", host: "espn.com" }], busy: false, onSend() {} }));
  assert.ok(html.includes("Let me read pages on espn.com?"));
  assert.ok(html.includes("Approve"));
  assert.ok(html.includes("min-h-[44px]"));
  assert.ok(html.includes("No login, no links followed"));
  assert.equal(/https?:\/\//.test(html), false, "no URL in the card");
});

test("Settings has a Websites section with the exact-name note", () => {
  const html = renderToStaticMarkup(React.createElement(WebsitesSection));
  assert.ok(html.includes("Websites Master Chief can read"));
  assert.ok(html.includes("Only the exact name you approved"));
});
