// Saves and reads the Dev work digest (private file in the state directory, written atomically).
import fs from "node:fs";
import path from "node:path";
import { summarizeScan, toDevWork, type DevWork } from "../shared/devwork.js";
import type { DevScanReport } from "../shared/devscan.js";

export const DEV_WORK_FILENAME = "dev_work_last.json";
const MAX_BYTES = 16_384;
let counter = 0;

/** Never throws: a failed or odd report must not affect the scan the owner is looking at. */
export function saveDevWork(stateDir: string, report: DevScanReport): void {
  const file = path.join(stateDir, DEV_WORK_FILENAME);
  const tmp = `${file}.${process.pid}.${++counter}.tmp`;
  try {
    const digest = summarizeScan(report);
    if (digest === null) return;
    // An older report fetched later never replaces a newer scan's digest.
    const current = readDevWork(stateDir);
    if (current !== null && Date.parse(current.finished_at) > Date.parse(digest.finished_at)) return;
    fs.mkdirSync(stateDir, { recursive: true });
    fs.writeFileSync(tmp, JSON.stringify(digest), { mode: 0o600, flag: "wx" });
    fs.renameSync(tmp, file);
  } catch {
    try {
      fs.rmSync(tmp, { force: true }); // a failed save never affects the scan itself
    } catch {
      // nothing more to do
    }
  }
}

export function readDevWork(stateDir: string): DevWork | null {
  try {
    const file = path.join(stateDir, DEV_WORK_FILENAME);
    // Open once without following a link, then check the same open file.
    const fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
    try {
      const st = fs.fstatSync(fd);
      if (!st.isFile() || st.size > MAX_BYTES) return null;
      return toDevWork(JSON.parse(fs.readFileSync(fd, "utf8")));
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return null;
  }
}
