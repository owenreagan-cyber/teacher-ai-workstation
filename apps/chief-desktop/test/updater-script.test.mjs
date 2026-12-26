// Runs the real update script against a throwaway git project, with stub npm/open/osascript.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const { UPDATE_SCRIPT } = require("../out/main/updater.js");

const run = (cwd, ...args) => execFileSync("git", args, { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] }).trim();

function rig({ failBuild = false } = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "mc-update-"));
  const origin = path.join(root, "origin.git");
  const seed = path.join(root, "seed");
  const repo = path.join(root, "My Project");
  fs.mkdirSync(seed, { recursive: true });
  run(root, "init", "-q", "--bare", "-b", "main", origin);
  run(seed, "init", "-q", "-b", "main");
  run(seed, "config", "user.email", "t@t");
  run(seed, "config", "user.name", "t");
  fs.mkdirSync(path.join(seed, "apps/chief-desktop"), { recursive: true });
  fs.writeFileSync(path.join(seed, "apps/chief-desktop/package.json"), '{"name":"chief-desktop"}\n');
  fs.writeFileSync(path.join(seed, "apps/chief-desktop/package-lock.json"), "{}\n");
  run(seed, "add", "-A");
  run(seed, "commit", "-q", "-m", "one");
  run(seed, "remote", "add", "origin", origin);
  run(seed, "push", "-q", "origin", "main");
  run(root, "clone", "-q", origin, repo);
  run(repo, "config", "user.email", "t@t");
  run(repo, "config", "user.name", "t");
  // A newer commit lands on origin/main.
  const advance = (file = "apps/chief-desktop/new.txt") => {
    fs.writeFileSync(path.join(seed, file), String(Math.random()));
    run(seed, "add", "-A");
    run(seed, "commit", "-q", "-m", "two");
    run(seed, "push", "-q", "origin", "main");
  };
  const bin = path.join(root, "bin");
  fs.mkdirSync(bin);
  const log = path.join(root, "calls.log");
  for (const name of ["open", "osascript"]) {
    fs.writeFileSync(path.join(bin, name), `#!/bin/bash\necho "${name} $*" >> "${log}"\n`, { mode: 0o755 });
  }
  fs.writeFileSync(path.join(bin, "npm"), `#!/bin/bash\necho "npm $*" >> "${log}"\n${failBuild ? "exit 1" : "exit 0"}\n`, { mode: 0o755 });
  // Stand-in for the login shell: runs the -c text with the stub PATH.
  const sh = path.join(bin, "fakeshell");
  fs.writeFileSync(sh, `#!/bin/bash\n[ "$1" = "-lic" ] || exit 9\nexec bash -c "$2"\n`, { mode: 0o755 });
  const app = path.join(root, "Master Chief.app");
  fs.mkdirSync(app);
  const script = path.join(root, "run-update.sh");
  fs.writeFileSync(script, UPDATE_SCRIPT, { mode: 0o755 });
  const out = path.join(root, "update.log");
  const exec = () =>
    new Promise((resolve) => {
      const quitter = spawn("sleep", ["0.2"]);
      const child = spawn("/bin/bash", [script, String(quitter.pid), repo, app, out], {
        env: { ...process.env, PATH: `${bin}:${process.env.PATH}`, CHIEF_UPDATE_SHELL: sh },
        stdio: "ignore",
      });
      child.on("exit", (code) => resolve(code));
    });
  const calls = () => (fs.existsSync(log) ? fs.readFileSync(log, "utf8") : "");
  const text = () => (fs.existsSync(out) ? fs.readFileSync(out, "utf8") : "");
  return { root, origin, repo, app, advance, exec, calls, text, cleanup: () => fs.rmSync(root, { recursive: true, force: true }) };
}

test("update: fast-forwards main, builds, and reopens the new app", async () => {
  const r = rig();
  try {
    r.advance();
    const before = run(r.repo, "rev-parse", "HEAD");
    assert.equal(await r.exec(), 0, r.text());
    const after = run(r.repo, "rev-parse", "HEAD");
    assert.notEqual(before, after);
    assert.equal(after, run(r.origin, "rev-parse", "main"));
    assert.match(r.calls(), /npm run package/);
    assert.doesNotMatch(r.calls(), /npm ci/);
    assert.match(r.calls(), /open .*Master Chief\.app/);
    assert.match(r.text(), /done/);
  } finally { r.cleanup(); }
});

test("update: installs dependencies first only when the lock file changed", async () => {
  const r = rig();
  try {
    r.advance("apps/chief-desktop/package-lock.json");
    assert.equal(await r.exec(), 0, r.text());
    assert.match(r.calls(), /npm ci[\s\S]*npm run package/);
  } finally { r.cleanup(); }
});

test("update: a project folder with unsaved changes is left alone and the old app reopens", async () => {
  const r = rig();
  try {
    r.advance();
    fs.writeFileSync(path.join(r.repo, "apps/chief-desktop/package.json"), '{"name":"chief-desktop","x":1}\n');
    const before = run(r.repo, "rev-parse", "HEAD");
    assert.equal(await r.exec(), 1);
    assert.equal(run(r.repo, "rev-parse", "HEAD"), before, "nothing was pulled");
    assert.match(fs.readFileSync(path.join(r.repo, "apps/chief-desktop/package.json"), "utf8"), /"x":1/, "the edit is untouched");
    assert.doesNotMatch(r.calls(), /npm/);
    assert.match(r.calls(), /open .*Master Chief\.app/);
    assert.match(r.text(), /unsaved changes/);
  } finally { r.cleanup(); }
});

test("update: a project folder on another branch is left alone", async () => {
  const r = rig();
  try {
    r.advance();
    run(r.repo, "checkout", "-q", "-b", "feat/x");
    assert.equal(await r.exec(), 1);
    assert.equal(run(r.repo, "rev-parse", "--abbrev-ref", "HEAD"), "feat/x");
    assert.doesNotMatch(r.calls(), /npm/);
    assert.match(r.text(), /not main/);
  } finally { r.cleanup(); }
});

test("update: a failed build is reported, logged, and the app still reopens", async () => {
  const r = rig({ failBuild: true });
  try {
    r.advance();
    assert.equal(await r.exec(), 1);
    assert.match(r.text(), /the build failed/);
    assert.match(r.calls(), /osascript .*did not finish/);
    assert.match(r.calls(), /open .*Master Chief\.app/);
  } finally { r.cleanup(); }
});

test("update: if the app never quits, nothing is touched", async () => {
  const r = rig();
  try {
    r.advance();
    const stuck = spawn("sleep", ["60"]);
    const before = run(r.repo, "rev-parse", "HEAD");
    const code = await new Promise((resolve) => {
      const child = spawn("/bin/bash", [path.join(r.root, "run-update.sh"), String(stuck.pid), r.repo, r.app, path.join(r.root, "stuck.log")], {
        env: { ...process.env, PATH: `${path.join(r.root, "bin")}:${process.env.PATH}`, CHIEF_UPDATE_WAIT: "2" },
        stdio: "ignore",
      });
      child.on("exit", resolve);
    });
    stuck.kill("SIGKILL");
    assert.equal(code, 1);
    assert.equal(run(r.repo, "rev-parse", "HEAD"), before);
    assert.doesNotMatch(r.calls(), /npm/);
  } finally { r.cleanup(); }
});
