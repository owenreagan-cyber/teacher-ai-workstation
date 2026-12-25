import path from "node:path";

import { app, BrowserWindow, screen, type WebContents } from "electron";

import { type CompanionState, clampToAreas, COMPANION_SIZES, placePill, type Rect, tabBounds, transition } from "../shared/companion.js";
import { loadCompanion, saveCompanion } from "./companion-store.js";
import { APP_URL } from "./security.js";

let pill: BrowserWindow | null = null;
let state: CompanionState = "pill";
let remembered: Rect | null = null; // where the window was before it was tucked to an edge
let saveTimer: NodeJS.Timeout | undefined;

// Remember where the pill sits (its top-right corner is the anchor). A position is a nicety; never fail on it.
function savePillSpot(r: Rect): void {
  try {
    saveCompanion(app.getPath.bind(app), { x: r.x + r.width - COMPANION_SIZES.pill.width, y: r.y });
  } catch {
    /* ignore */
  }
}

const areas = (): Rect[] => screen.getAllDisplays().map((d) => d.workArea);

// The floating companion. These window settings are the ones that passed the full-screen test on
// Owen's Mac (visible over a full-screen app, menu bar keeps the app being typed in, follows
// across Spaces, not in Cmd-Tab): panel type, "status" level, visible on full screen, and the
// app itself is menu-bar only (the dock is hidden in main.ts).
export function createCompanion(devUrl: string | null): BrowserWindow {
  clearTimeout(saveTimer);
  const pillBounds = placePill(loadCompanion(app.getPath.bind(app)), areas(), screen.getPrimaryDisplay().workArea);
  // A new window starts tucked: the slim tab at the screen edge, so it is never in the way. The pill's own
  // spot is remembered, so opening the tab puts the pill back exactly there.
  state = "tab";
  remembered = pillBounds;
  const bounds = tabBounds(pillBounds, areas());
  const win = new BrowserWindow({
    ...bounds,
    show: false,
    frame: false,
    closable: false, // nothing should be able to close the pill; use the tray to hide it
    acceptFirstMouse: true, // the pill is clicked while another app is active; the first click must count
    transparent: true,
    backgroundColor: "#00000000",
    hasShadow: true,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    type: "panel",
    alwaysOnTop: true,
    title: "Master Chief",
    webPreferences: {
      preload: path.join(__dirname, "..", "preload", "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      devTools: !app.isPackaged,
      webviewTag: false,
      spellcheck: false,
    },
  });
  win.setAlwaysOnTop(true, "status");
  win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
  win.setContentProtection(true);

  win.on("move", () => {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      if (win.isDestroyed() || state === "tab") return; // a tucked tab is not a place to remember
      savePillSpot(win.getBounds());
    }, 400);
  });
  win.webContents.on("page-title-updated", (event) => event.preventDefault());
  win.once("ready-to-show", () => win.showInactive()); // never steals focus from what Owen is typing in
  void (devUrl ? win.loadURL(`${devUrl.replace(/\/?$/, "/")}#companion`) : win.loadURL(`${APP_URL}#companion`));
  pill = win;
  return win;
}

export function setCompanionState(next: CompanionState): CompanionState {
  if (!pill || pill.isDestroyed()) throw new Error("no companion window");
  const t = transition(pill.getBounds(), state, next, remembered, areas());
  if (next === "tab" && state !== "tab") {
    // A drag that ended just before the tuck must not be lost: save the spot being remembered, now.
    clearTimeout(saveTimer);
    if (t.remembered) savePillSpot(t.remembered);
  }
  state = next;
  remembered = t.remembered;
  pill.setBounds(t.bounds, false);
  // A chat needs the keyboard; the pill and the peek never take focus.
  if (next === "chat") pill.focus();
  return state;
}

export function keepCompanionOnScreen(): void {
  if (!pill || pill.isDestroyed()) return;
  pill.setBounds(clampToAreas(pill.getBounds(), areas()), false);
}

// The companion's web contents, so main can tell its IPC calls apart from the main window's.
export function companionContents(): WebContents | null {
  return pill && !pill.isDestroyed() ? pill.webContents : null;
}

export function companionVisible(): boolean {
  return pill !== null && !pill.isDestroyed() && pill.isVisible();
}

// Tray item: hide or show the pill. It comes back on the next launch (always visible after login).
export function toggleCompanion(): void {
  if (!pill || pill.isDestroyed()) return;
  if (pill.isVisible()) pill.hide();
  else pill.showInactive();
}
