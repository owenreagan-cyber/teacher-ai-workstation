import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const { parseBuildInfo, versionLabel, spokenVersion, shortCommit } = require("../out/shared/buildinfo.js");
const { compareUrl, interpretCompare, changeTitle, updateSummary, locateProject } = require("../out/shared/update.js");
const { UpdateChecker, startInstall, versionFromContents, UPDATE_SCRIPT, MIN_MANUAL_GAP_MS, FRESH_FOR_INSTALL_MS, isOwnOrigin, cleanEnv, CHECK_EVERY_MS } = require("../out/main/updater.js");

const SHA = "060cd59" + "a".repeat(33);
const manifest = { app: { version: "0.5.0" }, source: { commit: SHA, branch: "main", dirty: false }, built_at: "2026-12-25T20:00:00Z" };
const info = parseBuildInfo(manifest, "0.0.1", true);

// ------------------------------------------------------------------ version label
test("the label reads MC v<version> beta with the short build id", () => {
  assert.equal(versionLabel(info), "MC v0.5.0 beta · 060cd59");
  assert.equal(spokenVersion(info), "MC v0.5.0");
  assert.equal(shortCommit(SHA), "060cd59");
});

test("a build made from an edited folder says so; a source run says dev; a damaged manifest says unknown", () => {
  const dirty = parseBuildInfo({ ...manifest, source: { ...manifest.source, dirty: true } }, "0.5.0", true);
  assert.equal(versionLabel(dirty), "MC v0.5.0 beta · 060cd59 · local changes");
  assert.equal(versionLabel(parseBuildInfo(null, "0.5.0", false)), "MC v0.5.0 beta · dev");
  const bad = parseBuildInfo({ app: { version: "x; rm -rf" }, source: { commit: "../../etc" } }, "0.5.0", true);
  assert.equal(bad.version, "0.5.0");
  assert.equal(bad.commit, null);
  assert.equal(versionLabel(bad), "MC v0.5.0 beta · unknown build");
});

// ------------------------------------------------------------------ parsing GitHub's answers
test("compareUrl only accepts a full lowercase hex commit", () => {
  assert.equal(compareUrl(SHA), `https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/compare/${SHA}...main?per_page=100`);
  for (const bad of [null, "", "main", "060CD59" + "A".repeat(33), `${SHA}/../x`, SHA.slice(0, 39), `${SHA}?x=1`]) {
    assert.equal(compareUrl(bad), null, String(bad));
  }
});

test("changeTitle uses a merge commit's pull request title and strips control characters", () => {
  assert.equal(changeTitle("Merge pull request #541 from o/fix\n\nfix(desktop): stop flashing"), "fix(desktop): stop flashing");
  assert.equal(changeTitle("feat: plain subject\n\nbody"), "feat: plain subject");
  assert.equal(changeTitle("a\u0007b\u202ec"), "abc");
  assert.equal(changeTitle("x".repeat(500)).length, 100);
  assert.equal(changeTitle(null), "");
});

const merge = (n, title) => ({ commit: { message: `Merge pull request #${n} from o/b${n}\n\n${title}` } });
const plain = (t) => ({ commit: { message: t } });

test("ahead means an update: counts pull requests, lists the newest first, drops the branch commits", () => {
  const s = interpretCompare(
    { status: "ahead", ahead_by: 5, commits: [plain("wip 1"), merge(1, "first"), plain("wip 2"), merge(2, "second"), merge(3, "third")] },
    1000,
    "0.6.0",
  );
  assert.equal(s.state, "available");
  assert.equal(s.count, 3);
  assert.deepEqual(s.changes, ["third", "second", "first"]);
  assert.equal(s.latestVersion, "0.6.0");
  assert.equal(updateSummary(s), "Update available: MC v0.6.0 (3 changes).");
});

test("identical is current; behind, diverged and odd answers are unknown, never current", () => {
  assert.equal(interpretCompare({ status: "identical" }, 1).state, "current");
  const behind = interpretCompare({ status: "behind", behind_by: 2 }, 1);
  assert.equal(behind.state, "unknown", "a build newer than main is not 'up to date'");
  assert.match(behind.reason, /newer than main/);
  assert.equal(interpretCompare({ status: "diverged" }, 1).state, "unknown");
  for (const odd of [null, {}, { status: "ahead" }, { status: "ahead", ahead_by: -1 }, { status: "ahead", ahead_by: "9" }, { status: "wat" }, []]) {
    assert.equal(interpretCompare(odd, 1).state, "unknown", JSON.stringify(odd));
  }
});

test("the newest version number is read from package.json's base64 contents", () => {
  const enc = (o) => ({ encoding: "base64", content: Buffer.from(JSON.stringify(o)).toString("base64") });
  assert.equal(versionFromContents(enc({ version: "0.6.1" })), "0.6.1");
  assert.equal(versionFromContents(enc({ version: "latest" })), null);
  assert.equal(versionFromContents({ encoding: "utf-8", content: "x" }), null);
  assert.equal(versionFromContents(null), null);
});

// ------------------------------------------------------------------ the checker
function fakeFetch(routes, calls = []) {
  return async (url) => {
    calls.push(url);
    const hit = Object.entries(routes).find(([k]) => url.includes(k));
    if (!hit) throw new Error("no route");
    const [status, body] = hit[1];
    return { ok: status === 200, status, text: async () => (typeof body === "string" ? body : JSON.stringify(body)) };
  };
}
const pkgAnswer = { encoding: "base64", content: Buffer.from(JSON.stringify({ version: "0.6.0" })).toString("base64") };

test("a check finds an update, reads the new version, and sends only two fixed GETs", async () => {
  const calls = [];
  const c = new UpdateChecker({
    info,
    now: () => 5000,
    fetcher: fakeFetch({ "/compare/": [200, { status: "ahead", ahead_by: 1, commits: [merge(9, "nine")] }], "/contents/": [200, pkgAnswer] }, calls),
  });
  const s = await c.check();
  assert.equal(s.state, "available");
  assert.equal(s.latestVersion, "0.6.0");
  assert.equal(calls.length, 2);
  assert.ok(calls.every((u) => u.startsWith("https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/")));
});

test("a failed version lookup does not hide the update", async () => {
  const calls = [];
  const c = new UpdateChecker({
    info,
    fetcher: fakeFetch({ "/compare/": [200, { status: "ahead", ahead_by: 1, commits: [merge(9, "nine")] }], "/contents/": [500, "boom"] }, calls),
  });
  const s = await c.check();
  assert.equal(s.state, "available");
  assert.equal(s.latestVersion, null);
  assert.equal(calls.length, 2);
  assert.ok(calls.some((u) => u.includes("/contents/")), "the version lookup was attempted");
});

test("a build with no recorded commit is unknown and makes no request", async () => {
  const calls = [];
  const c = new UpdateChecker({ info: parseBuildInfo(null, "0.5.0", true), fetcher: fakeFetch({}, calls) });
  assert.equal((await c.check()).state, "unknown");
  assert.equal(calls.length, 0);
});

test("404 means the commit is not on GitHub: unknown. Rate limiting and network failures are errors", async () => {
  assert.equal((await new UpdateChecker({ info, fetcher: fakeFetch({ "/compare/": [404, {}] }) }).check()).state, "unknown");
  const limited = await new UpdateChecker({ info, fetcher: fakeFetch({ "/compare/": [403, {}] }) }).check();
  assert.equal(limited.state, "error");
  const down = await new UpdateChecker({ info, fetcher: fakeFetch({}) }).check();
  assert.equal(down.state, "error");
});

test("a failed re-check keeps a known available update visible", async () => {
  let fail = false;
  let attempts = 0;
  let t = 0;
  const c = new UpdateChecker({
    info,
    now: () => t,
    fetcher: async (url) => {
      attempts += 1;
      if (fail) throw new Error("offline");
      return fakeFetch({ "/compare/": [200, { status: "ahead", ahead_by: 1, commits: [merge(1, "one")] }], "/contents/": [200, pkgAnswer] })(url);
    },
  });
  assert.equal((await c.check()).state, "available");
  fail = true;
  const before = attempts;
  t += CHECK_EVERY_MS;
  const kept = await c.check();
  assert.equal(kept.state, "available");
  assert.ok(attempts > before, "the second check really went to the network and failed");
  assert.equal(kept.latestVersion, "0.6.0");
  assert.equal(kept.count, 1);
  assert.deepEqual(kept.changes, ["one"]);
});

test("concurrent checks share one request, and manual checks are spaced out", async () => {
  const calls = [];
  let t = 1000;
  const c = new UpdateChecker({ info, now: () => t, fetcher: fakeFetch({ "/compare/": [200, { status: "identical" }] }, calls) });
  await Promise.all([c.check(), c.check(), c.check(true)]);
  assert.equal(calls.length, 1);
  t += MIN_MANUAL_GAP_MS - 1;
  await c.check(true);
  assert.equal(calls.length, 1, "too soon: answered from the last check");
  t += 2;
  await c.check(true);
  assert.equal(calls.length, 2);
});

test("while installing, checks do nothing", async () => {
  const calls = [];
  const c = new UpdateChecker({ info, fetcher: fakeFetch({ "/compare/": [200, { status: "identical" }] }, calls) });
  c.markInstalling();
  assert.equal((await c.check()).state, "installing");
  assert.equal(calls.length, 0);
});

// ------------------------------------------------------------------ where the project is
test("the project folder is found only from the exact packaged location", () => {
  const exe = "/Users/owen/Projects/taw/apps/chief-desktop/release/mac-arm64/Master Chief.app/Contents/MacOS/Master Chief";
  const where = locateProject(exe);
  assert.equal(where.repoRoot, "/Users/owen/Projects/taw");
  assert.equal(where.appBundle, "/Users/owen/Projects/taw/apps/chief-desktop/release/mac-arm64/Master Chief.app");
  for (const bad of [
    "/Applications/Master Chief.app/Contents/MacOS/Master Chief",
    "/x/../etc/apps/chief-desktop/release/mac-arm64/Master Chief.app/Contents/MacOS/Master Chief",
    exe + "\n/evil",
    exe + "/more",
    "relative/apps/chief-desktop/release/mac-arm64/Master Chief.app/Contents/MacOS/x",
    "",
    null,
  ]) {
    assert.equal(locateProject(bad), null, String(bad));
  }
});

// ------------------------------------------------------------------ install preflight
const EXE = "/Users/owen/P/taw/apps/chief-desktop/release/mac-arm64/Master Chief.app/Contents/MacOS/Master Chief";
const avail = { state: "available", checkedAt: 1, count: 1, latestVersion: "0.6.0", changes: [] };
function deps(over = {}) {
  const launched = [];
  const gitRepos = new Set();
  const readPaths = [];
  const answers = {
    "remote get-url origin": "https://github.com/owenreagan-cyber/teacher-ai-workstation.git",
    "rev-parse --abbrev-ref HEAD": "main",
    "status --porcelain --untracked-files=no": "",
    "rev-parse HEAD": SHA,
    ...(over.answers ?? {}),
  };
  delete over.answers;
  return {
    launched,
    gitRepos,
    readPaths,
    d: {
      info,
      status: avail,
      statusAgeMs: 1000,
      exePath: EXE,
      pid: 4242,
      scriptDir: "/tmp/x",
      logFile: "/tmp/x/log",
      git: async (repo, args) => {
        gitRepos.add(repo);
        const key = args.join(" ");
        if (!(key in answers)) throw new Error("unexpected git " + key);
        return answers[key];
      },
      readText: (file) => {
        readPaths.push(file);
        return JSON.stringify({ name: "chief-desktop" });
      },
      launch: async (script, args) => {
        launched.push({ script, args });
      },
      ...over,
    },
  };
}

test("install starts the fixed script with the pid, project, app and log", async () => {
  const { d, launched, gitRepos, readPaths } = deps();
  assert.deepEqual(await startInstall(d), { ok: true });
  assert.deepEqual([...gitRepos], ["/Users/owen/P/taw"], "every git check ran in the project folder");
  assert.deepEqual(readPaths, ["/Users/owen/P/taw/apps/chief-desktop/package.json"]);
  assert.equal(launched.length, 1);
  assert.equal(launched[0].script, UPDATE_SCRIPT);
  assert.deepEqual(launched[0].args, ["4242", "/Users/owen/P/taw", "/Users/owen/P/taw/apps/chief-desktop/release/mac-arm64/Master Chief.app", "/tmp/x/log"]);
});

for (const [name, over, fragment] of [
  ["no update known", { status: { state: "current", checkedAt: 1 } }, "no update"],
  ["a stale check", { statusAgeMs: FRESH_FOR_INSTALL_MS + 1 }, "out of date"],
  ["a source run", { info: { ...info, packaged: false } }, "from source"],
  ["a copy built elsewhere", { exePath: "/Applications/Master Chief.app/Contents/MacOS/Master Chief" }, "not built inside"],
  ["a different project folder", { readText: () => JSON.stringify({ name: "other" }) }, "not found"],
  ["an unreadable project folder", { git: async () => { throw new Error("x"); } }, "Could not read"],
  ["a missing package.json", { readText: () => null }, "not found"],
  ["a damaged package.json", { readText: () => "{not json" }, "not found"],
  ["a start that fails", { launch: async () => { throw new Error("spawn failed"); } }, "Could not start"],
]) {
  test(`install is refused for ${name}, and nothing is launched`, async () => {
    const { d, launched } = deps(over);
    const res = await startInstall(d);
    assert.equal(res.ok, false);
    assert.ok(res.error.includes(fragment), res.error);
    assert.equal(launched.length, 0);
  });
}

test("install is refused when the folder points at another GitHub project, is on another branch, or has changes", async () => {
  const base = {
    "remote get-url origin": "https://github.com/owenreagan-cyber/teacher-ai-workstation.git",
    "rev-parse --abbrev-ref HEAD": "main",
    "status --porcelain --untracked-files=no": "",
    "rev-parse HEAD": SHA,
  };
  for (const [patch, fragment] of [
    [{ "remote get-url origin": "https://github.com/evil/teacher-ai-workstation-fork.git" }, "different GitHub"],
    [{ "remote get-url origin": "https://github.com/evil/owenreagan-cyber/teacher-ai-workstation-x" }, "different GitHub"],
    [{ "rev-parse --abbrev-ref HEAD": "feat/x" }, "not main"],
    [{ "status --porcelain --untracked-files=no": " M file.ts" }, "unsaved changes"],
  ]) {
    const answers = { ...base, ...patch };
    const { d, launched } = deps({ git: async (_r, a) => answers[a.join(" ")] });
    const res = await startInstall(d);
    assert.equal(res.ok, false, JSON.stringify(patch));
    assert.ok(res.error.includes(fragment), res.error);
    assert.equal(launched.length, 0);
  }
});

test("the update script is fixed text with no interpolated values", () => {
  assert.ok(UPDATE_SCRIPT.startsWith("#!/bin/bash"));
  assert.ok(UPDATE_SCRIPT.includes("--ff-only"));
  assert.ok(!/reset --hard|clean -|push|curl|wget|sudo|eval /.test(UPDATE_SCRIPT));
});

// ------------------------------------------------------------------ the network is pinned
test("the update fetcher refuses every URL except the one GitHub project's API, without touching the network", async () => {
  const { pinnedFetcher, PINNED_PREFIX, isPinnedUrl } = require("../out/main/update-net.js");
  assert.equal(PINNED_PREFIX, "https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/");
  const signal = new AbortController().signal;
  const realFetch = globalThis.fetch;
  let touched = 0;
  globalThis.fetch = async () => { touched += 1; return { ok: true, status: 200, text: async () => "{}" }; };
  try {
    for (const bad of [
      "https://example.com/",
      "http://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/compare/x",
      "https://api.github.com/repos/evil/teacher-ai-workstation/compare/x",
      "https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation-evil/x",
      "https://api.github.com.evil.com/repos/owenreagan-cyber/teacher-ai-workstation/x",
      "https://api.github.com/user",
      "https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/../../../evil/x",
      "https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/%2e%2e/%2e%2e/evil/x",
      "https://user:pw@api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/x",
      "file:///etc/passwd",
      "not a url",
    ]) {
      assert.equal(isPinnedUrl(bad), false, bad);
      await assert.rejects(() => pinnedFetcher(bad, { signal, headers: {} }), /blocked/, bad);
    }
    assert.equal(touched, 0, "nothing was fetched for any refused URL");

    let seen = null;
    globalThis.fetch = async (url, init) => { seen = { url, init }; return { ok: true, status: 200, text: async () => "{}" }; };
    const good = PINNED_PREFIX + "compare/" + SHA + "...main";
    await pinnedFetcher(good, { signal, headers: { Accept: "a", "User-Agent": "u", "X-GitHub-Api-Version": "v", Authorization: "Bearer secret", Cookie: "c" } });
    assert.equal(seen.url, good);
    assert.equal(seen.init.method, "GET");
    assert.equal(seen.init.redirect, "error");
    assert.equal(seen.init.credentials, "omit");
    assert.equal(seen.init.signal, signal, "the abort signal reaches fetch, so the timeout works");
    assert.deepEqual(Object.keys(seen.init.headers).sort(), ["Accept", "User-Agent", "X-GitHub-Api-Version"], "no Authorization or Cookie is ever forwarded");
  } finally {
    globalThis.fetch = realFetch;
  }
});
