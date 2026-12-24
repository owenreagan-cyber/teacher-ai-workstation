import fs from "node:fs";
import path from "node:path";

import type { App } from "electron";

import { DEFAULT_THEME_STATE, sanitizeThemeState, type ThemeState } from "../shared/theme.js";

export function themePath(getPath: App["getPath"]): string {
  return path.join(getPath("userData"), "theme.json");
}

// Anything unreadable or odd falls back to the default look; stored values are re-checked on load.
export function loadTheme(getPath: App["getPath"]): ThemeState {
  try {
    return sanitizeThemeState(JSON.parse(fs.readFileSync(themePath(getPath), "utf-8")));
  } catch {
    return { ...DEFAULT_THEME_STATE };
  }
}

export function saveTheme(getPath: App["getPath"], state: ThemeState): ThemeState {
  const clean = sanitizeThemeState(state);
  const file = themePath(getPath);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(clean, null, 2), { mode: 0o600 });
  fs.renameSync(tmp, file);
  return clean;
}
