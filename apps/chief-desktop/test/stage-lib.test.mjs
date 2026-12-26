import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";

import { copyTree, oddEntries, treeHash } from "../scripts/stage-lib.mjs";

function repoLike() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stage-"));
  const cos = path.join(root, "cos");
  const helper = path.join(cos, "helpers", "eventkit-reader");
  fs.mkdirSync(path.join(helper, ".build", "arm64-apple-macosx", "release"), { recursive: true });
  fs.mkdirSync(path.join(helper, "build", "App.app", "Contents", "MacOS"), { recursive: true });
  fs.mkdirSync(path.join(helper, "Sources"), { recursive: true });
  fs.mkdirSync(path.join(cos, "__pycache__"));
  fs.writeFileSync(path.join(cos, "cli.py"), "print('hi')\n");
  fs.writeFileSync(path.join(cos, "__pycache__", "cli.cpython-312.pyc"), "x");
  fs.writeFileSync(path.join(helper, "Package.swift"), "// swift\n");
  fs.writeFileSync(path.join(helper, "Sources", "main.swift"), "// main\n");
  fs.writeFileSync(path.join(helper, ".build", "arm64-apple-macosx", "release", "eventkit-reader"), "binary");
  fs.writeFileSync(path.join(helper, "build", "App.app", "Contents", "MacOS", "eventkit-reader"), "binary");
  // What `swift build` leaves behind: a link to a directory. This is what broke the package step.
  fs.symlinkSync(path.join(helper, ".build", "arm64-apple-macosx", "release"), path.join(helper, ".build", "release"));
  return { root, cos };
}

test("a Mac where the Calendar helper was built still stages cleanly, with plain source only", () => {
  const { root, cos } = repoLike();
  const out = path.join(root, "staged", "cos");
  copyTree(cos, out);
  assert.deepEqual(oddEntries(out), []);
  const hash = treeHash(out);
  assert.equal(hash.files, 3); // cli.py, Package.swift, Sources/main.swift
  assert.ok(!fs.existsSync(path.join(out, "helpers", "eventkit-reader", ".build")));
  assert.ok(!fs.existsSync(path.join(out, "helpers", "eventkit-reader", "build")));
  assert.ok(!fs.existsSync(path.join(out, "__pycache__")));
});

test("the hash is the same whether or not build output exists", () => {
  const { root, cos } = repoLike();
  const withBuild = path.join(root, "a");
  copyTree(cos, withBuild);
  fs.rmSync(path.join(cos, "helpers", "eventkit-reader", ".build"), { recursive: true });
  fs.rmSync(path.join(cos, "helpers", "eventkit-reader", "build"), { recursive: true });
  const without = path.join(root, "b");
  copyTree(cos, without);
  assert.equal(treeHash(withBuild).digest, treeHash(without).digest);
});

test("a stray link in the copied tree is refused with its name, not a read error", () => {
  const { root, cos } = repoLike();
  fs.symlinkSync(path.join(cos, "helpers"), path.join(cos, "shortcut"));
  const out = path.join(root, "x");
  copyTree(cos, out); // links are not copied at all
  assert.deepEqual(oddEntries(out), []);
  fs.symlinkSync(out, path.join(out, "sneaky"));
  assert.throws(() => treeHash(out), /not plain files: sneaky/);
});
