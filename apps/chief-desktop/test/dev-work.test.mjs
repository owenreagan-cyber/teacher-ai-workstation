// Dev work digest: what the Today card keeps from the last Development scan. Temp folders only.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { after, test } from "node:test";

const require = createRequire(import.meta.url);
const { summarizeScan, toDevWork } = require("../out/shared/devwork.js");
const { saveDevWork, readDevWork, DEV_WORK_FILENAME } = require("../out/main/dev-work.js");
const { createDevScanHandlers } = require("../out/main/dev-scan-ipc.js");

const ID = "a".repeat(32);
const tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "chief-devwork-")));
after(() => fs.rmSync(tmp, { recursive: true, force: true }));
let n = 0;
const dir = () => fs.mkdirSync(path.join(tmp, `c${n++}`), { recursive: true }) && path.join(tmp, `c${n - 1}`);

const repo = (name, o = {}) => ({ path: `/secret/${name}`, name, branch: "main", detached: false, head: "abc", dirty: false,
  modified_count: 0, untracked_count: 0, has_upstream: true, ahead: 0, behind: 0, worktree_count: 1,
  linked_worktree_or_submodule: false, errors: [], ...o });
const report = (repos, o = {}) => ({ status: "complete", truncated: false, started_at: "2026-12-25T10:00:00Z", finished_at: "2026-12-25T10:01:00Z",
  roots: ["/secret"], repositories: repos, ...o });

test("only repos with unsaved or unpushed work are kept, busiest first, capped at five", () => {
  const repos = [repo("clean"), repo("small", { modified_count: 1 }), repo("big", { modified_count: 9, ahead: 2 }),
    ...["a", "b", "c", "d", "e"].map((x) => repo(`r-${x}`, { untracked_count: 1 }))];
  const d = summarizeScan(report(repos));
  assert.equal(d.repositories, 8 + 0);
  assert.equal(d.needs_attention, 7);
  assert.equal(d.repos.length, 5);
  assert.equal(d.repos[0].name, "big");
  assert.ok(!d.repos.some((r) => r.name === "clean"));
});

test("paths never reach the digest, and names are scrubbed", () => {
  const d = summarizeScan(report([repo("evil\u202e\u001b[2Jname", { modified_count: 1, branch: "x\u2060y" })]));
  assert.ok(!JSON.stringify(d).includes("/secret"));
  assert.equal(d.repos[0].name, "evil [2Jname");
  assert.equal(d.repos[0].branch, "x y");
});

test("a partial scan is flagged, and a report without a finish time gives no digest", () => {
  assert.equal(summarizeScan(report([], { status: "partial" })).partial, true);
  assert.equal(summarizeScan(report([], { finished_at: "yesterday" })), null);
});

test("damaged stored digests are rejected whole", () => {
  const good = summarizeScan(report([repo("a", { modified_count: 2 })]));
  assert.deepEqual(toDevWork(good), good);
  for (const bad of [null, [], "x", { ...good, repositories: -1 }, { ...good, partial: "no" }, { ...good, finished_at: "x" },
    { ...good, repos: [{ ...good.repos[0], modified: "2" }] }, { ...good, repos: Array(6).fill(good.repos[0]) }, { ...good, repos: [null] }]) {
    assert.equal(toDevWork(bad), null, JSON.stringify(bad)?.slice(0, 60));
  }
  assert.equal(toDevWork({ ...good, needs_attention: 99 }).needs_attention, good.repositories, "count cannot exceed repos");
});

test("save then read round-trips, in a private file, and a bad file reads as nothing", () => {
  const d = dir();
  assert.equal(readDevWork(d), null);
  saveDevWork(d, report([repo("a", { ahead: 3 })]));
  assert.equal(readDevWork(d).repos[0].ahead, 3);
  assert.equal(fs.statSync(path.join(d, DEV_WORK_FILENAME)).mode & 0o777, 0o600);
  fs.writeFileSync(path.join(d, DEV_WORK_FILENAME), "{not json");
  assert.equal(readDevWork(d), null);
  fs.writeFileSync(path.join(d, DEV_WORK_FILENAME), " ".repeat(20_000));
  assert.equal(readDevWork(d), null);
  fs.rmSync(path.join(d, DEV_WORK_FILENAME));
  fs.symlinkSync(path.join(tmp, "elsewhere"), path.join(d, DEV_WORK_FILENAME));
  assert.equal(readDevWork(d), null, "a link is never followed");
});

test("a report the owner sees is remembered; a failure or a report not ready yet is not", async () => {
  const d = dir();
  let next;
  const handlers = createDevScanHandlers({ stateDir: d, pickFolder: async () => null,
    runtime: { runDevScan: async () => next, executeDevScan: async () => next, devScanReport: async () => next } });
  next = { ok: false, error: "nope", error_kind: "usage" };
  await handlers.report(ID);
  assert.equal(handlers.last(), null);
  next = { ok: true, task_id: ID, state: "awaiting_approval", report: null, error: null };
  await handlers.report(ID);
  assert.equal(handlers.last(), null);
  next = { ok: true, task_id: ID, state: "succeeded", report: null, error: null };
  await handlers.execute(ID);
  assert.equal(handlers.last(), null);
  next = { ok: true, task_id: ID, state: "succeeded", report: report([repo("seen", { modified_count: 4 })]), error: null };
  const res = await handlers.report(ID);
  assert.equal(res.ok, true, "the owner still gets the full report");
  assert.equal(handlers.last().repos[0].name, "seen");
  next = { ok: true, task_id: ID, state: "succeeded", report: report([repo("other", { ahead: 1 })]), error: null };
  await handlers.execute(ID);
  assert.equal(handlers.last().repos[0].name, "other", "a newer scan replaces the old digest");
});
