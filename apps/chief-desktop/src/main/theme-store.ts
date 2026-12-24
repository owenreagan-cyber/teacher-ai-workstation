import fs from "node:fs";
import path from "node:path";

import type { App } from "electron";

import { defaultThemeState, sanitizeThemeState, type ThemeState } from "../shared/theme.js";

let counter = 0;

export function themePath(getPath: App["getPath"]): string {
  return path.join(getPath("userData"), "theme.json");
}

// Anything unreadable or odd falls back to the default look; stored values are re-checked on load.
export function loadTheme(getPath: App["getPath"]): ThemeState {
  try {
    return sanitizeThemeState(JSON.parse(fs.readFileSync(themePath(getPath), "utf-8")));
  } catch {
    return defaultThemeState();
  }
}

export function saveTheme(getPath: App["getPath"], state: unknown): ThemeState {
  const clean = sanitizeThemeState(state);
  const file = themePath(getPath);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.${process.pid}.${++counter}.tmp`; // unique per save, so racing saves cannot clobber each other
  fs.rmSync(tmp, { force: true }); // never write through a leftover file or link
  fs.writeFileSync(tmp, JSON.stringify(clean, null, 2), { mode: 0o600, flag: "wx" });
  fs.renameSync(tmp, file);
  return clean;
}
