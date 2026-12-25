// Where the app keeps its own small files (window position, theme, prefs, companion position). Pure (no Electron).
// The product name became "Master Chief", which would make Electron pick a new folder and silently drop Owen's saved
// settings, so the folder stays "Chief". It is a folder name, not something Owen reads.
import path from "node:path";

export const USER_DATA_FOLDER = "Chief";

export function userDataDir(appData: string): string {
  return path.join(appData, USER_DATA_FOLDER);
}
