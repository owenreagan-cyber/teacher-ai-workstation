import fs from "node:fs";
import path from "node:path";

import type { App } from "electron";

import { type CompanionSaved, sanitizeSaved } from "../shared/companion.js";

let counter = 0;

export function companionPath(getPath: App["getPath"]): string {
  return path.join(getPath("userData"), "companion.json");
}

// Only the pill's position is remembered. Missing or damaged means the default spot.
export function loadCompanion(getPath: App["getPath"]): CompanionSaved | null {
  try {
    return sanitizeSaved(JSON.parse(fs.readFileSync(companionPath(getPath), "utf-8")));
  } catch {
    return null;
  }
}

export function saveCompanion(getPath: App["getPath"], saved: CompanionSaved): void {
  const file = companionPath(getPath);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.${process.pid}.${++counter}.tmp`;
  try {
    fs.writeFileSync(tmp, JSON.stringify(saved), { mode: 0o600, flag: "wx" });
    fs.renameSync(tmp, file);
  } catch (err) {
    fs.rmSync(tmp, { force: true });
    throw err;
  }
}
