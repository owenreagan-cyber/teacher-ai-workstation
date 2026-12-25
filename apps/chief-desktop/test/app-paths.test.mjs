// The app keeps its saved settings in a folder called "Chief" even though the product is now "Master Chief".
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { userDataDir, pinUserData, USER_DATA_FOLDER } = require("../out/main/app-paths.js");

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

test("the saved-settings folder keeps the old name so nothing is lost by the rename", () => {
  assert.equal(USER_DATA_FOLDER, "Chief");
  assert.equal(userDataDir("/Users/o/Library/Application Support"), "/Users/o/Library/Application Support/Chief");
});

test("main sets that folder before the app is ready, and the product name really is Master Chief", () => {
  // Look only at real code: a comment that merely mentions the call must not satisfy this.
  const main = fs.readFileSync(path.join(ROOT, "src", "main", "main.ts"), "utf8").split("\n").filter((l) => !/^\s*\/\//.test(l)).join("\n");
  assert.match(main, /^pinUserData\(app\);$/m);
  const set = main.indexOf("pinUserData(app);");
  assert.ok(set > 0, "userData is pinned");
  assert.ok(set < main.indexOf("app.whenReady"), "pinned before ready");
  assert.equal(JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8")).productName, "Master Chief");
});

test("pinning creates the folder first, because Electron's setPath throws for a folder that does not exist", () => {
  // A stand-in for Electron: setPath throws unless the folder exists (nothing exists at first: a fresh install).
  const electron = (made) => ({
    getPath: () => "/Users/o/Library/Application Support",
    setPath(name, dir) { if (!made.has(dir)) throw new Error("folder does not exist: " + dir); this.set = [name, dir]; },
  });
  const made = new Set();
  const app = electron(made);
  const dir = pinUserData(app, (d) => made.add(d));
  assert.equal(dir, "/Users/o/Library/Application Support/Chief");
  assert.deepEqual(app.set, ["userData", dir]);
  assert.throws(() => pinUserData(electron(new Set()), () => {}), /does not exist/); // without creating it, a fresh install would crash
  // and with the real filesystem
  const tmp = fs.mkdtempSync(path.join(fs.realpathSync(process.env.TMPDIR || "/tmp"), "pin-"));
  try {
    const set = [];
    pinUserData({ getPath: () => tmp, setPath: (n, d) => set.push([n, d]) });
    assert.equal(fs.statSync(path.join(tmp, "Chief")).isDirectory(), true);
    assert.deepEqual(set, [["userData", path.join(tmp, "Chief")]]);
  } finally { fs.rmSync(tmp, { recursive: true, force: true }); }
});
