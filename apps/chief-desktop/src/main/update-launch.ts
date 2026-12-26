// Starts the update script after the app quits. The one place the main process starts a program:
// scripts/static-checks.mjs allows one spawn call here and pins it to /bin/bash running the fixed script
// text from updater.ts, detached, with a clean environment (no API keys or tokens from the parent shell).
import fs from "node:fs";
import path from "node:path";
import { spawn } from "node:child_process";

import { cleanEnv } from "./updater.js";

export function realLaunch(scriptDir: string): (script: string, args: string[]) => Promise<void> {
  return (script, args) => {
    fs.mkdirSync(scriptDir, { recursive: true, mode: 0o700 });
    const file = path.join(scriptDir, "run-update.sh");
    // Never write through a symlink someone left at the script's path.
    try {
      fs.unlinkSync(file);
    } catch {
      // not there: fine
    }
    fs.writeFileSync(file, script, { mode: 0o700, flag: "wx" });
    return new Promise<void>((resolve, reject) => {
      const child = spawn("/bin/bash", [file, ...args], { detached: true, stdio: "ignore", env: cleanEnv() });
      child.once("error", reject);
      child.once("spawn", () => {
        child.unref();
        resolve();
      });
    });
  };
}
