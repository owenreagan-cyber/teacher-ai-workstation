// The app keeps its saved settings in a folder called "Chief" even though the product is now "Master Chief".
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { userDataDir, USER_DATA_FOLDER } = require("../out/main/app-paths.js");

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

test("the saved-settings folder keeps the old name so nothing is lost by the rename", () => {
  assert.equal(USER_DATA_FOLDER, "Chief");
  assert.equal(userDataDir("/Users/o/Library/Application Support"), "/Users/o/Library/Application Support/Chief");
});

test("main sets that folder before the app is ready, and the product name really is Master Chief", () => {
  // Look only at real code: a comment that merely mentions the call must not satisfy this.
  const main = fs.readFileSync(path.join(ROOT, "src", "main", "main.ts"), "utf8").split("\n").filter((l) => !/^\s*\/\//.test(l)).join("\n");
  assert.match(main, /^app\.setPath\("userData", userDataDir\(app\.getPath\("appData"\)\)\);$/m);
  const set = main.indexOf('app.setPath("userData", userDataDir(app.getPath("appData")))');
  assert.ok(set > 0, "userData is pinned");
  assert.ok(set < main.indexOf("app.whenReady"), "pinned before ready");
  assert.equal(JSON.parse(fs.readFileSync(path.join(ROOT, "package.json"), "utf8")).productName, "Master Chief");
});
