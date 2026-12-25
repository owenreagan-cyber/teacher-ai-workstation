// Saves and reads the Dev work digest (private file in the state directory, written atomically).
import fs from "node:fs";
import path from "node:path";
import { summarizeScan, toDevWork, type DevWork } from "../shared/devwork.js";
import type { DevScanReport } from "../shared/devscan.js";

export const DEV_WORK_FILENAME = "dev_work_last.json";
const MAX_BYTES = 16_384;
let counter = 0;

export function saveDevWork(stateDir: string, report: DevScanReport): void {
  const digest = summarizeScan(report);
  if (digest === null) return;
  const file = path.join(stateDir, DEV_WORK_FILENAME);
  const tmp = `${file}.${process.pid}.${++counter}.tmp`;
  try {
    fs.mkdirSync(stateDir, { recursive: true });
    fs.writeFileSync(tmp, JSON.stringify(digest), { mode: 0o600, flag: "wx" });
    fs.renameSync(tmp, file);
  } catch {
    fs.rmSync(tmp, { force: true }); // a failed save never affects the scan itself
  }
}

export function readDevWork(stateDir: string): DevWork | null {
  try {
    const file = path.join(stateDir, DEV_WORK_FILENAME);
    const st = fs.lstatSync(file);
    if (!st.isFile() || st.size > MAX_BYTES) return null;
    return toDevWork(JSON.parse(fs.readFileSync(file, "utf8")));
  } catch {
    return null;
  }
}
