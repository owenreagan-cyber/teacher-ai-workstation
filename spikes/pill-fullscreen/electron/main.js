// THROWAWAY SPIKE. Not part of Chief. Same question as the Swift pill, answered with Electron:
// can a frameless Electron panel stay visible over full-screen apps and on every Space,
// without stealing focus? Uses the same Electron version as apps/chief-desktop.
//
// Run it with ../run-electron.sh (see ../README.md). It quits by itself after 15 minutes,
// or press Control-C in the Terminal window that started it.

const { app, BrowserWindow, screen } = require("electron");

const levelArg = process.argv.find((a) => a.startsWith("--level="));
// Electron level names: floating, status, pop-up-menu, screen-saver. Same four as the Swift pill.
const requested = levelArg ? levelArg.slice("--level=".length) : "status";
const levels = new Map([
  ["floating", "floating"],
  ["status", "status"],
  ["popup", "pop-up-menu"],
  ["saver", "screen-saver"],
]);
// An unknown word falls back to "status", and the pill's label shows the level actually used.
const levelName = levels.has(requested) ? requested : "status";
if (levelName !== requested) console.error(`Unknown level '${requested}'; using 'status'.`);
const level = levels.get(levelName);

app.whenReady().then(() => {
  // Hide the Dock icon first so the process is already an accessory-style app.
  app.dock.hide(); // this spike is macOS only

  const { workArea } = screen.getPrimaryDisplay();
  const width = 260;
  const height = 76;

  const win = new BrowserWindow({
    width,
    height,
    x: workArea.x + workArea.width - width - 24,
    y: workArea.y + 24,
    frame: false,
    transparent: true,
    resizable: false,
    hasShadow: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    show: false,
    // On macOS this makes a real NSPanel, which is what lets a window sit beside a full-screen app.
    type: "panel",
    webPreferences: {
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
    },
  });

  win.setAlwaysOnTop(true, level);
  win.setVisibleOnAllWorkspaces(true, {
    visibleOnFullScreen: true,
    skipTransformProcessType: true,
  });

  win.webContents.on("did-fail-load", (_e, code, desc) => {
    console.error(`pill.html failed to load: ${code} ${desc}`);
    app.quit();
  });
  win.webContents.on("render-process-gone", (_e, details) => {
    console.error(`renderer gone: ${details.reason}`);
    app.quit();
  });
  win.loadFile("pill.html", { query: { level: levelName } });
  win.once("ready-to-show", () => win.showInactive());

  setTimeout(() => app.quit(), 15 * 60 * 1000);
});

app.on("window-all-closed", () => app.quit());
