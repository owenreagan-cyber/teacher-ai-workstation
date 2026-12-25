// Where the app keeps its own small files (window position, theme, prefs, companion position). Pure (no Electron).
// The product name became "Master Chief", which would make Electron pick a new folder and silently drop Owen's saved
// settings, so the folder stays "Chief". It is a folder name, not something Owen reads.
import fs from "node:fs";
import path from "node:path";

export const USER_DATA_FOLDER = "Chief";

export function userDataDir(appData: string): string {
  return path.join(appData, USER_DATA_FOLDER);
}

type Pinnable = { getPath(name: "appData"): string; setPath(name: "userData", value: string): void };

/** Point Electron's userData at the "Chief" folder. Electron's setPath throws when the folder does not exist
 *  (a fresh install), so it is created first. Returns the folder. Call before the app is ready. */
export function pinUserData(app: Pinnable, mkdir: (dir: string, options: { recursive: true }) => unknown = fs.mkdirSync): string {
  const dir = userDataDir(app.getPath("appData"));
  mkdir(dir, { recursive: true });
  app.setPath("userData", dir);
  return dir;
}
