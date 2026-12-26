// Starts the update script after the app quits. scripts/static-checks.mjs
// allows one spawn call here and pins it to /bin/bash running the fixed script text from updater.ts, detached.
import fs from "node:fs";
import path from "node:path";
import { spawn } from "node:child_process";

export function realLaunch(scriptDir: string): (script: string, args: string[]) => void {
  return (script, args) => {
    fs.mkdirSync(scriptDir, { recursive: true, mode: 0o700 });
    const file = path.join(scriptDir, "run-update.sh");
    fs.writeFileSync(file, script, { mode: 0o700 });
    fs.chmodSync(file, 0o700);
    const child = spawn("/bin/bash", [file, ...args], { detached: true, stdio: "ignore", env: process.env });
    child.unref();
  };
}
