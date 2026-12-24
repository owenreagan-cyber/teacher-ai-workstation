import fs from "node:fs";
import path from "node:path";

import type { App } from "electron";

import { defaultThemeState, sanitizeThemeState, type ThemeState } from "../shared/theme.js";

let counter = 0;

export function themePath(getPath: App["getPath"]): string {
  return path.join(getPath("userData"), "theme.json");
}

// No file yet or a damaged file means the default look (it is only a preference). A file that
// cannot be read at all (permissions, a folder in its place) is an error the app tells you about.
export function loadTheme(getPath: App["getPath"]): ThemeState {
  let text: string;
  try {
    text = fs.readFileSync(themePath(getPath), "utf-8");
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return defaultThemeState();
    throw err;
  }
  try {
    return sanitizeThemeState(JSON.parse(text));
  } catch {
    return defaultThemeState();
  }
}

export function saveTheme(getPath: App["getPath"], state: unknown): ThemeState {
  const clean = sanitizeThemeState(state);
  const file = themePath(getPath);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.${process.pid}.${++counter}.tmp`; // unique per save, so racing saves cannot clobber each other
  try {
    const fd = fs.openSync(tmp, "wx", 0o600);
    try {
      fs.writeSync(fd, JSON.stringify(clean, null, 2));
      fs.fsyncSync(fd);
    } finally {
      fs.closeSync(fd);
    }
    fs.renameSync(tmp, file);
  } catch (err) {
    fs.rmSync(tmp, { force: true });
    throw err;
  }
  return clean;
}
