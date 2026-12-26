// Copying and hashing the Python runtime that goes inside the signed app bundle.
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

// Local build output that is never part of the runtime (it is gitignored and can be large or contain links).
// The Calendar helper's Swift build lands in cos/helpers/eventkit-reader/.build and /build on a Mac where
// scripts/cos-build-eventkit-helper.sh has been run.
const SKIP_ANYWHERE = new Set(["__pycache__", ".DS_Store"]);
// Only directly inside a helper's folder (helpers/<name>/...), so a real file or folder called "build"
// elsewhere in the runtime is kept.
const HELPER_BUILD_OUTPUT = /\/helpers\/[^/]+\/(\.build|build|\.swiftpm)(\/|$)/;

/** `root` is the folder being copied; matching is done on the path below it, never on where the checkout lives. */
export function shouldCopy(src, root = path.parse(src).root, skippedLinks = null) {
  const name = path.basename(src);
  if (SKIP_ANYWHERE.has(name) || name.endsWith(".pyc")) return false;
  const below = "/" + path.relative(path.dirname(root), src).split(path.sep).join("/");
  if (HELPER_BUILD_OUTPUT.test(below)) return false;
  // The runtime is plain files only; no tracked link exists today, so a link here is local clutter.
  if (fs.lstatSync(src).isSymbolicLink()) {
    skippedLinks?.push(src);
    return false;
  }
  return true;
}

/** Copies a source tree into the runtime. Returns the links that were left out so the caller can say so. */
export function copyTree(from, to) {
  const skippedLinks = [];
  fs.cpSync(from, to, { recursive: true, filter: (src) => shouldCopy(src, from, skippedLinks) });
  return skippedLinks;
}

/** Every entry under root that is not a plain file or directory (a link, socket, and so on). */
export function oddEntries(root) {
  const found = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const kind = fs.lstatSync(full); // not the directory entry's type, which some mounts leave unknown
      if (kind.isDirectory()) walk(full);
      else if (!kind.isFile()) found.push(full);
    }
  };
  walk(root);
  return found.sort();
}

export function treeHash(root) {
  const odd = oddEntries(root);
  if (odd.length > 0) {
    throw new Error(`the runtime copy holds entries that are not plain files: ${odd.map((p) => path.relative(root, p)).join(", ")}`);
  }
  const files = [];
  const walk = (dir) => {
    // Plain code-unit order, so the digest does not depend on the machine's language settings.
    for (const entry of fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))) {
      const full = path.join(dir, entry.name);
      if (fs.lstatSync(full).isDirectory()) walk(full);
      else files.push(full);
    }
  };
  walk(root);
  const hash = createHash("sha256");
  for (const file of files) {
    hash.update(path.relative(root, file).split(path.sep).join("/"));
    hash.update("\0");
    hash.update(fs.readFileSync(file));
    hash.update("\0");
  }
  if (files.length === 0) throw new Error(`nothing was staged under ${root}`);
  return { digest: hash.digest("hex"), files: files.length };
}
