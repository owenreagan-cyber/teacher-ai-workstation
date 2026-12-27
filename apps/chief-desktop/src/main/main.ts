// Chief desktop shell, main process. A client of cos: it displays what cos returns and asks cos to
// act. Policy, routing, the fast path, model calls, audit, the kill switch, and data handling all
// stay in the Python core.
import path from "node:path";

import {
  app,
  BrowserWindow,
  dialog,
  globalShortcut,
  shell,
  ipcMain,
  type IpcMainInvokeEvent,
  Menu,
  type MenuItemConstructorOptions,
  screen,
  Tray,
} from "electron";

import { addMacSample, type MacSample } from "../shared/home.js";
import type { HomeResult, ShellEvent, StatusResult, WindowState } from "../shared/types.js";
import {
  COS_STATE_DIR,
  loadDesktopConfig,
  loadPrefs,
  loadWindowState,
  MAX_SIZE,
  MIN_SIZE,
  type Prefs,
  type SavedWindow,
  savePrefs,
  saveWindowState,
} from "./config.js";
import { ChiefRuntime } from "./chief-runtime.js";
import { createDevScanHandlers } from "./dev-scan-ipc.js";
import { zipLookupResult } from "../shared/zip.js";
import { US_ZIP_TABLE } from "./zip-table.js";
import { CosRunner } from "./cos.js";
import { CosdConnectionManager } from "./cosd/connection.js";
import { CosdEventStream, tokenForStream } from "./cosd/event-stream.js";
import { cosdBinFromCos, cosdRestart, cosdStart, cosdStop } from "./cosd/lifecycle-control.js";
import { whenOwnerConfirms } from "./owner-confirm.js";
import { filesActions } from "./files-actions.js";
import { approveSite, type ShowMessageBox } from "./site-approval.js";
import { validateAskInput, validateCreateTask, validateOptionalState, validateTaskId } from "./ipc-cosd.js";
import {
  validateDeviceConfirm,
  validateDeviceCreateInput,
  validateDeviceFilter,
  validateDeviceId,
  validateDevicePatchInput,
  validateEnrollmentApproveInput,
  validateEnrollmentCreateInput,
  validateEnrollmentId,
} from "./ipc-cosd.js";
import { validateDisplayName } from "../shared/devices.js";
import { notifyDaemonConnection, notifyTaskEvent } from "./notifications.js";
import { loadOpsPrefs, mergeOpsPrefs, saveOpsPrefs, type OpsPrefs } from "./ops-prefs.js";
import { loadTheme, saveTheme } from "./theme-store.js";
import { companionContents, companionVisible, createCompanion, keepCompanionOnScreen, setCompanionState, toggleCompanion } from "./companion.js";
import { isCompanionState } from "../shared/companion.js";
import { senderAllowed } from "../shared/ipc-trust.js";
import { parseBuildInfo, versionLabel, type BuildInfo } from "../shared/buildinfo.js";
import type { UpdateInstallResult, UpdateStatus } from "../shared/update.js";
import { realLaunch } from "./update-launch.js";
import { pinnedFetcher } from "./update-net.js";
import { realGit, realReadText, startInstall, UpdateChecker } from "./updater.js";
import { openLink, ResourceTable } from "./resources.js";
import { APP_URL, devServerUrl, lockDownContents, lockDownSession, registerAppScheme, serveRenderer } from "./security.js";
import { pinUserData } from "./app-paths.js";
import { trayTemplateImage } from "./trayIcon.js";

const TITLE = "Master Chief";
const REWARM_AFTER_HIDDEN_MS = 90 * 60 * 1000; // re-warm the model when shown after this long hidden

let win: BrowserWindow | null = null;

/** The main window, or null once it is gone. macOS can fire "activate" or a second launch while the window
 *  is being torn down at quit, and touching a destroyed window throws "Object has been destroyed". */
function liveWindow(): BrowserWindow | null {
  return win && !win.isDestroyed() ? win : null;
}
let tray: Tray | null = null;
let quitting = false;
let hotkeyNotice: string | null = null;
let lastKillSwitch: boolean | null = null; // from the latest cos status, for the tray label only
let lastAutoSearch: boolean | null = null; // from the latest cos status, for the tray checkbox only
let saved: SavedWindow;
let windowState: WindowState = { pinned: false, protected: true, startAtLogin: null, hotkey: "" };
let hiddenSince: number | null = null;
let warming = false;
let prefs: Prefs = { startAtLogin: null };
let macHistory: MacSample[] = [];

const config = loadDesktopConfig();
const resources = new ResourceTable(); // link id -> URL; never sent to the renderer
const cosRunner = new CosRunner(config.cosPath, config.error, (list) => resources.add(list));
const cosdPath = cosdBinFromCos(config.cosPath);
let opsPrefs: OpsPrefs = { notifyTaskCompleted: true, notifyTaskFailed: true, notifyTaskBlocked: true, notifyRecovery: true, notifyDaemonConnection: true, streamingAsk: true, progressViaEvents: true };
const eventStream = new CosdEventStream();
let lastConn: string | null = null;
const runtimeRef: { current: ChiefRuntime | null } = { current: null };
const cosdConnection = new CosdConnectionManager((snapshot) => {
  sendEvent({ kind: "cosd-connection", snapshot });
  if (snapshot.state !== lastConn) {
    if (snapshot.state === "DISCONNECTED") notifyDaemonConnection(opsPrefs, "cosd disconnected");
    if (snapshot.state === "CONNECTED" && lastConn && lastConn !== "CONNECTED") {
      notifyDaemonConnection(opsPrefs, "cosd connected");
    }
    lastConn = snapshot.state;
  }
  if (snapshot.state === "CONNECTED" && opsPrefs.progressViaEvents) {
    const ep = runtimeRef.current?.connection.getEndpoint();
    const tok = tokenForStream();
    if (ep && tok && !eventStream.isConnectedTo(ep)) {
      eventStream.connect(ep, tok, (ev) => {
        notifyTaskEvent(opsPrefs, ev.type, { title: ev.title, taskId: ev.task_id });
        sendEvent({ kind: "cosd-task-event", event: ev });
      }, eventStream.lastEventId);
    }
  } else {
    eventStream.disconnect();
  }
});
const runtime = new ChiefRuntime(cosRunner, cosdConnection, (list) => resources.add(list));
runtimeRef.current = runtime;
// Development scan: approved roots change only through this native folder picker (owner action).
const devScan = createDevScanHandlers({
  stateDir: COS_STATE_DIR,
  runtime,
  pickFolder: async () => {
    const options = {
      title: "Approve a development folder for Master Chief to scan",
      message: "Master Chief will read folder names, sizes, and Git status here. It never opens file contents or changes anything.",
      buttonLabel: "Approve folder",
      properties: ["openDirectory" as const],
    };
    const parent = liveWindow();
    const res = parent ? await dialog.showOpenDialog(parent, options) : await dialog.showOpenDialog(options);
    return res.canceled || res.filePaths.length !== 1 ? null : res.filePaths[0];
  },
});
const devUrl = devServerUrl();
// Keep the saved-settings folder named "Chief" even though the product is now "Master Chief" (see app-paths.ts).
// Must run before anything reads app.getPath("userData").
pinUserData(app);

const stateFile = () => path.join(app.getPath("userData"), "window-state.json");
const prefsFile = () => path.join(app.getPath("userData"), "prefs.json");

registerAppScheme();
app.on("web-contents-created", (_event, contents) => lockDownContents(contents));

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => showWindow());
  app.whenReady().then(start);
}

// ----------------------------------------------------------------------------- version and updates

let buildInfo: BuildInfo = parseBuildInfo(null, "0.0.0", false);
let updater: UpdateChecker | null = null;
let installing = false;

function loadBuildInfo(): BuildInfo {
  if (!app.isPackaged) return parseBuildInfo(null, app.getVersion(), false);
  const text = realReadText(path.join(process.resourcesPath, "runtime", "manifest.json"));
  let manifest: unknown = null;
  try {
    manifest = text === null ? null : JSON.parse(text);
  } catch {
    manifest = null;
  }
  return parseBuildInfo(manifest, app.getVersion(), true);
}

async function installUpdate(): Promise<UpdateInstallResult> {
  if (updater === null) return { ok: false, error: "Updates are not ready yet. Try again in a moment." };
  if (installing) return { ok: false, error: "An update is already starting." };
  installing = true;
  try {
    const status = updater.status();
    const res = await startInstall({
      info: buildInfo,
      status,
      statusAgeMs: status.state === "available" ? Date.now() - status.checkedAt : Number.MAX_SAFE_INTEGER,
      exePath: app.getPath("exe"),
      pid: process.pid,
      scriptDir: path.join(app.getPath("userData"), "update"),
      logFile: path.join(app.getPath("home"), "Library", "Logs", "Master Chief", "update.log"),
      git: realGit,
      readText: realReadText,
      launch: realLaunch(path.join(app.getPath("userData"), "update")),
    });
    if (!res.ok) {
      installing = false;
      return res;
    }
    updater.markInstalling();
    setTimeout(() => app.quit(), 400); // let the answer reach the window first
    setTimeout(() => app.exit(0), 8000); // an update must never leave the old app hanging
    return res;
  } catch {
    installing = false;
    return { ok: false, error: "Could not start the update." };
  }
}

function start(): void {
  buildInfo = loadBuildInfo();
  updater = new UpdateChecker({ info: buildInfo, fetcher: pinnedFetcher });
  if (app.isPackaged) updater.start(); // a copy run from source has nothing to update
  opsPrefs = loadOpsPrefs(app.getPath.bind(app));
  lockDownSession(devUrl);
  serveRenderer(path.join(__dirname, "..", "..", "dist", "renderer"));
  Menu.setApplicationMenu(appMenu());
  saved = loadWindowState(stateFile());
  prefs = loadPrefs(prefsFile());
  if (prefs.startAtLogin === null) setStartAtLogin(true); // first run: on by default
  // Menu-bar-only app: this is what lets the pill float over full-screen apps (tested on the Mac).
  if (process.platform === "darwin") app.dock?.hide();
  createWindow(!openedAtLogin());
  createTray();
  createCompanion(devUrl);
  screen.on("display-metrics-changed", keepCompanionOnScreen);
  screen.on("display-removed", keepCompanionOnScreen);
  registerHotkey();
  registerIpc();
  cosdConnection.startPolling(opsPrefs.progressViaEvents ? 60_000 : 15_000);
  warmModel(); // in the background: the first question should not wait for a cold model load
}

// Main process only (no preload bridge): `cos warm --json` loads the model with its keep_alive.
// Fire and forget; at most one at a time. cos refuses it while the kill switch is set.
function warmModel(): void {
  if (warming) return;
  warming = true;
  void runtime.warm().finally(() => {
    warming = false;
  });
}

// ----------------------------------------------------------------------------- login item

// Main process only: no preload bridge or IPC channel can change it. Only the packaged app registers
// itself, so `npm run dev` never adds the bare Electron binary as a login item.
// Electron 44 dropped `openAsHidden` (macOS 13+ ignores it under SMAppService), so a login launch
// is detected with wasOpenedAtLogin and the window simply stays hidden; the model still warms.
function setStartAtLogin(enabled: boolean): void {
  if (!app.isPackaged) return;
  app.setLoginItemSettings({ openAtLogin: enabled });
  prefs = { ...prefs, startAtLogin: enabled };
  savePrefs(prefsFile(), prefs);
  windowState = { ...windowState, startAtLogin: enabled };
  sendEvent({ kind: "window-state", state: windowState });
}

function startAtLoginChecked(): boolean {
  // macOS is the truth (Owen may remove it in System Settings); the remembered choice otherwise.
  return app.isPackaged ? app.getLoginItemSettings().openAtLogin : prefs.startAtLogin === true;
}

function openedAtLogin(): boolean {
  return app.isPackaged && app.getLoginItemSettings().wasOpenedAtLogin;
}

// ----------------------------------------------------------------------------- window

function onScreen(x: number | undefined, y: number | undefined, width: number): boolean {
  if (x === undefined || y === undefined) return false;
  return screen.getAllDisplays().some(({ workArea: a }) =>
    x >= a.x - width / 2 && y >= a.y && x + width / 2 <= a.x + a.width && y + 40 <= a.y + a.height);
}

function createWindow(showWhenReady: boolean): void {
  const placed = onScreen(saved.x, saved.y, saved.width);
  win = new BrowserWindow({
    title: TITLE,
    width: saved.width,
    height: saved.height,
    ...(placed ? { x: saved.x, y: saved.y } : {}),
    minWidth: MIN_SIZE.width,
    minHeight: MIN_SIZE.height,
    maxWidth: MAX_SIZE.width,
    maxHeight: MAX_SIZE.height,
    titleBarStyle: "hiddenInset",
    show: false,
    fullscreenable: false,
    backgroundColor: "#00000000",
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

  // Every launch starts protected, whatever was remembered.
  windowState = { pinned: saved.pinned, protected: true, startAtLogin: startAtLoginChecked(), hotkey: config.hotkey };
  win.setContentProtection(true);
  if (windowState.pinned) win.setAlwaysOnTop(true, "floating");

  win.on("page-title-updated", (event) => event.preventDefault());
  win.on("close", (event) => {
    if (!quitting) {
      event.preventDefault(); // the red button hides; quit is ⌘Q or the menu bar icon
      liveWindow()?.hide();
    }
  });
  let saveTimer: NodeJS.Timeout | undefined;
  const scheduleSave = () => {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(rememberWindow, 500);
  };
  win.on("hide", () => {
    hiddenSince = Date.now();
  });
  win.on("show", () => {
    if (hiddenSince !== null && Date.now() - hiddenSince > REWARM_AFTER_HIDDEN_MS) warmModel();
    hiddenSince = null;
    // Owen may change the login item in System Settings; Settings shows what macOS says now.
    windowState = { ...windowState, startAtLogin: startAtLoginChecked() };
    sendEvent({ kind: "window-state", state: windowState });
  });
  win.on("resize", scheduleSave);
  win.on("move", scheduleSave);
  win.webContents.on("did-finish-load", () => sendEvent({ kind: "window-state", state: windowState }));
  // Started at login: stay hidden in the menu bar until the hotkey or the tray opens the window.
  win.once("ready-to-show", () => {
    if (showWhenReady) liveWindow()?.show();
  });
  const created = win;
  created.on("closed", () => {
    if (win === created) win = null;
  });

  void (devUrl ? win.loadURL(devUrl) : win.loadURL(APP_URL));
}

function rememberWindow(): void {
  const w = liveWindow();
  if (!w) return;
  const b = w.getBounds();
  saved = { x: b.x, y: b.y, width: b.width, height: b.height, pinned: windowState.pinned, protected: windowState.protected };
  saveWindowState(stateFile(), saved);
}

function showWindow(): void {
  const w = liveWindow();
  if (!w || quitting) return;
  if (w.isMinimized()) w.restore();
  w.show();
  app.focus({ steal: true }); // a menu-bar-only app must ask to come forward
  w.focus();
}

function toggleWindow(): void {
  const w = liveWindow();
  if (!w) return;
  if (w.isVisible() && !w.isMinimized() && w.isFocused()) w.hide();
  else showWindow();
}

function setPin(pinned: boolean): WindowState {
  windowState = { ...windowState, pinned };
  liveWindow()?.setAlwaysOnTop(pinned, "floating");
  rememberWindow();
  sendEvent({ kind: "window-state", state: windowState });
  return windowState;
}

function setProtection(enabled: boolean): WindowState {
  windowState = { ...windowState, protected: enabled };
  liveWindow()?.setContentProtection(enabled);
  rememberWindow();
  sendEvent({ kind: "window-state", state: windowState });
  return windowState;
}

// The Today snapshot. Each fresh Mac reading becomes a sample for the trend lines: the last 30
// minutes, kept in this process's memory only (never written to disk).
async function home(cached: boolean): Promise<HomeResult> {
  const res = await runtime.home(cached);
  if (!res.ok) return res;
  const at = res.mac.generated_at ? Date.parse(res.mac.generated_at) : NaN;
  if (res.mac.data && Number.isFinite(at)) {
    macHistory = addMacSample(macHistory, { t: at, memory_free_pct: res.mac.data.memory_free_pct, cpu_load_pct: res.mac.data.cpu_load_pct });
  }
  return { ...res, mac_history: macHistory };
}

function sendEvent(event: ShellEvent): void {
  liveWindow()?.webContents.send("chief:event", event);
}

// ----------------------------------------------------------------------------- tray and hotkey

function createTray(): void {
  tray = new Tray(trayTemplateImage()); // no title, no tooltip: nothing from conversations
  // The menu opens at once from what is already known. It never waits on the engine: with the engine
  // offline or slow, waiting here meant a click on the shield did nothing at all. The status is
  // refreshed in the background (with its own timeout) so the next click shows it fresh.
  const open = () => {
    tray?.popUpContextMenu(trayMenu());
    void refreshKillSwitch();
  };
  tray.on("click", open);
  tray.on("right-click", open);
  void refreshKillSwitch(); // so the first menu already knows
}

function unknownStatus(): void {
  lastKillSwitch = null; // the menu then shows Stop disabled and Auto web search disabled, never a guess
  lastAutoSearch = null;
}

// A refresh that started before a change Owen just made from the menu, or before a newer refresh, must not
// land afterwards and put the old value back. Each refresh and each local change takes a new number; a
// refresh that is no longer the newest is dropped.
let statusGen = 0;
async function refreshKillSwitch(): Promise<void> {
  const gen = ++statusGen;
  let status: Awaited<ReturnType<typeof runtime.status>>;
  try {
    status = await runtime.status();
  } catch {
    if (gen === statusGen) unknownStatus(); // only the newest refresh may say "unknown"
    return;
  }
  if (gen !== statusGen) return;
  lastKillSwitch = status.ok ? status.kill_switch : null;
  lastAutoSearch = status.ok ? status.auto_search : null;
}

// Main process only (no preload bridge): cos writes auto_search in its own config.json.
async function toggleAutoSearch(): Promise<void> {
  if (lastAutoSearch === null) return;
  statusGen++; // any refresh already on its way is older than this change
  const res = await runtime.setAutoSearch(!lastAutoSearch);
  statusGen++;
  if (res.ok) lastAutoSearch = res.auto_search;
}

function trayMenu(): Menu {
  const items: MenuItemConstructorOptions[] = [{ label: versionLabel(buildInfo), enabled: false }];
  const upd: UpdateStatus = updater?.status() ?? { state: "idle" };
  if (upd.state === "available") items.push({ label: "Update available: open Master Chief to install", click: () => showWindow() });
  items.push({ type: "separator" });
  if (hotkeyNotice) items.push({ label: hotkeyNotice, enabled: false }, { type: "separator" });
  items.push(
    { label: liveWindow()?.isVisible() ? "Hide Master Chief" : "Show Master Chief", click: () => toggleWindow() },
    { label: companionVisible() ? "Hide pill" : "Show pill", click: () => toggleCompanion() },
    {
      label: "Daily Brief",
      click: () => {
        showWindow();
        sendEvent({ kind: "brief-requested" });
      },
    },
    { type: "separator" },
    lastKillSwitch
      ? { label: "Resume Master Chief", click: () => void control("resume") }
      : { label: "Stop Master Chief", enabled: lastKillSwitch !== null, click: () => void control("stop") },
    {
      label: "Auto web search",
      type: "checkbox",
      checked: lastAutoSearch === true,
      enabled: lastAutoSearch !== null,
      click: () => void toggleAutoSearch(),
    },
    {
      label: `Screen protection: ${windowState.protected ? "on" : "off"}`,
      type: "checkbox",
      checked: windowState.protected,
      click: () => setProtection(!windowState.protected),
    },
    {
      label: app.isPackaged ? "Start at login" : "Start at login (packaged app only)",
      type: "checkbox",
      checked: startAtLoginChecked(),
      enabled: app.isPackaged,
      click: () => setStartAtLogin(!startAtLoginChecked()),
    },
    { type: "separator" },
    { label: "Quit Master Chief", click: () => app.quit() },
  );
  return Menu.buildFromTemplate(items);
}

async function control(action: "stop" | "resume"): Promise<void> {
  statusGen++;
  const res = await (action === "stop" ? runtime.stop() : runtime.resume()); // native-menu: a click in the menu bar, which the window cannot forge
  statusGen++;
  if (res.ok) lastKillSwitch = action === "stop"; // what Owen just asked for, until the next refresh says otherwise
  sendEvent({ kind: "status-changed" });
}

function registerHotkey(): void {
  let ok = false;
  try {
    ok = globalShortcut.register(config.hotkey, toggleWindow);
  } catch {
    ok = false; // malformed accelerator
  }
  hotkeyNotice = ok ? null : `Hotkey ${config.hotkey} could not be registered`;
}

function appMenu(): Menu {
  return Menu.buildFromTemplate([
    { role: "appMenu" },
    { role: "editMenu" }, // copy / paste / select all in the input
    { role: "windowMenu" },
  ]);
}

app.on("activate", () => showWindow());
app.on("before-quit", () => {
  quitting = true;
  rememberWindow();
});
app.on("will-quit", () => {
  eventStream.disconnect();
  cosdConnection.stopPolling();
  globalShortcut.unregisterAll();
});
app.on("window-all-closed", () => {
  // Closing hides the window; the app keeps running in the menu bar until Quit.
});

// ----------------------------------------------------------------------------- IPC

function trusted(event: IpcMainInvokeEvent, channel: string): boolean {
  const url = event.senderFrame?.url ?? "";
  const main = liveWindow();
  const urlOk = url.startsWith(APP_URL.replace("index.html", "")) || (devUrl !== null && url.startsWith(new URL(devUrl).origin + "/"));
  return senderAllowed({
    channel,
    fromMain: main !== null && event.sender === main.webContents,
    fromCompanion: companionContents() !== null && event.sender === companionContents(),
    urlOk,
  });
}

function handle(channel: string, fn: (...args: unknown[]) => unknown): void {
  ipcMain.handle(channel, (event, ...args) => {
    if (!trusted(event, channel)) throw new Error("untrusted sender");
    return fn(...args);
  });
}

/** The native message box, parented to the window when there is one. Only this process can open it. */
const showBox: ShowMessageBox = (options) => {
  const parent = liveWindow();
  return parent ? dialog.showMessageBox(parent, options) : dialog.showMessageBox(options);
};

/** A device's name and profile for a dialog, as cosd records them. Never text from the window. */
async function deviceSubject(deviceId: string): Promise<string> {
  const res = await runtime.getDevice(deviceId);
  return res.ok ? `${res.device.display_name} (${res.device.device_profile})` : `Device ${deviceId.slice(0, 8)}`;
}

function registerIpc(): void {
  handle("chief:ask", (question, sessionId) => {
    const v = validateAskInput(question, sessionId);
    const onChunk = opsPrefs.streamingAsk
      ? (text: string) => sendEvent({ kind: "ask-chunk", text })
      : undefined;
    return runtime.ask(v.question, v.sessionId, onChunk);
  });
  handle("chief:cancel-ask", () => {
    runtime.cancelAsk();
  });
  handle("chief:history", (sessionId) => runtime.history(sessionId));
  // The only way a link opens: by id, looked up in the main process's table, https only.
  handle("chief:open-link", (linkId) => openLink(resources, linkId, (url) => shell.openExternal(url)));
  handle("chief:brief", () => runtime.brief());
  handle("chief:home", (cached) => home(cached === true));
  // Settings: cos validates every write (config schema, settable keys); buildArgs re-checks the key.
  handle("chief:sites-list", () => runtime.sitesList());
  // Approving a site needs Owen's click in a native dialog that only this process can open.
  handle("chief:sites-approve", (host) => approveSite(host, showBox, runtime));
  handle("chief:sites-revoke", (host) => runtime.sitesRevoke(host));
  handle("chief:build-info", () => buildInfo);
  handle("chief:update-status", () => updater?.status() ?? { state: "idle" });
  handle("chief:update-check", () => (updater ? updater.check(true) : { state: "idle" }));
  handle("chief:update-install", () => installUpdate());
  handle("chief:config-get", () => runtime.configGet());
  handle("chief:config-set", (key, value) => runtime.configSet(key, value));
  handle("chief:status", async () => {
    const status: StatusResult = await runtime.status();
    lastKillSwitch = status.ok ? status.kill_switch : null;
    lastAutoSearch = status.ok ? status.auto_search : null;
    return status;
  });
  handle("chief:cosd-connection", () => ({ ok: true, snapshot: runtime.connectionSnapshot() }));
  handle("chief:cosd-reconnect", async () => {
    const snapshot = await cosdConnection.refresh();
    return { ok: true, snapshot };
  });
  handle("chief:tasks-list", (state) => runtime.listTasks(validateOptionalState(state)));
  handle("chief:task-get", (taskId) => runtime.getTask(validateTaskId(taskId)));
  handle("chief:task-create", (title, kind, idempotencyKey) => {
    const v = validateCreateTask(title, kind, idempotencyKey);
    return runtime.createTask(v.title, v.kind, v.idempotencyKey);
  });
  handle("chief:task-cancel", (taskId) => runtime.cancelTask(validateTaskId(taskId)));
  handle("chief:task-retry", (taskId) => runtime.retryTask(validateTaskId(taskId)));
  handle("chief:task-history", (taskId) => runtime.taskHistory(validateTaskId(taskId)));
  handle("chief:queue", () => runtime.queueSnapshot());
  // Development scan (V0). Input is one boolean or a task id; the main process owns roots and kind.
  // ZIP lookup: the argument is checked in zipLookupResult (a short string of five digits, or ZIP+4).
  handle("chief:zip-lookup", (zip) => zipLookupResult(US_ZIP_TABLE, zip));
  handle("chief:devscan-last", () => devScan.last());
  handle("chief:devscan-roots", () => devScan.roots());
  handle("chief:devscan-add-root", () => devScan.addRoot());
  handle("chief:devscan-remove-root", (rootPath) => devScan.removeRoot(rootPath));
  handle("chief:devscan-run", (includeProcesses) => devScan.run(includeProcesses));
  handle("chief:devscan-execute", (taskId) => devScan.execute(taskId));
  handle("chief:devscan-report", (taskId) => devScan.report(taskId));
  const files = filesActions((path, body) => runtime.filesCall(path, body), showBox);
  handle("chief:files-storage", () => files.storage());
  handle("chief:files-measure", () => files.measure());
  handle("chief:files-guardian", () => files.guardian());
  handle("chief:files-guardian-settings", (patch) => files.guardianSettings(patch));
  handle("chief:files-propose", () => files.propose());
  handle("chief:files-overview", () => files.overview());
  handle("chief:files-approve", (id, hash) => files.approve(id, hash));
  handle("chief:files-reject", (id, hash) => files.reject(id, hash));
  handle("chief:files-edit", (id, hash, items) => files.edit(id, hash, items));
  handle("chief:files-undo", (id) => files.undo(id));
  handle("chief:files-pause", (paused) => files.pause(paused));
  handle("chief:devices-list", (filter) => runtime.listDevices(validateDeviceFilter(filter)));
  handle("chief:device-get", (deviceId) => runtime.getDevice(validateDeviceId(deviceId)));
  handle("chief:device-create", (input) => {
    const create = validateDeviceCreateInput(input);
    return whenOwnerConfirms("device-create", showBox, () => runtime.createDevice(create),
      () => `${create.display_name} will be added as: ${create.device_profile}`);
  });
  handle("chief:device-update", (deviceId, patch) => {
    const id = validateDeviceId(deviceId);
    const change = validateDevicePatchInput(patch);
    // Renaming or editing notes changes nothing a device can do. A new profile does.
    if (change.device_profile === undefined) return runtime.updateDevice(id, change);
    return whenOwnerConfirms("device-profile-change", showBox, () => runtime.updateDevice(id, change),
      async () => `${await deviceSubject(id)}\nNew profile: ${change.device_profile}`);
  });
  handle("chief:device-disable", (deviceId, confirm) => {
    validateDeviceConfirm(confirm);
    return runtime.deviceDisable(validateDeviceId(deviceId));
  });
  handle("chief:device-enable", (deviceId, confirm) => {
    validateDeviceConfirm(confirm);
    const id = validateDeviceId(deviceId);
    return whenOwnerConfirms("device-enable", showBox, () => runtime.deviceEnable(id), () => deviceSubject(id));
  });
  handle("chief:device-revoke", (deviceId, confirm) => {
    validateDeviceConfirm(confirm);
    return runtime.deviceRevoke(validateDeviceId(deviceId));
  });
  handle("chief:device-remove", (deviceId, confirm) => {
    validateDeviceConfirm(confirm);
    return runtime.deviceRemove(validateDeviceId(deviceId));
  });
  handle("chief:devices-bootstrap", (displayName, confirm) => {
    validateDeviceConfirm(confirm);
    const name = validateDisplayName(displayName);
    return whenOwnerConfirms("device-bootstrap", showBox, () => runtime.bootstrapDevice(name), () => `Device name: ${name}`);
  });
  handle("chief:device-credentials", (deviceId) => runtime.deviceCredentials(validateDeviceId(deviceId)));
  handle("chief:device-rotate-credential", (deviceId, confirm) => {
    validateDeviceConfirm(confirm);
    const id = validateDeviceId(deviceId);
    return whenOwnerConfirms("credential-rotate", showBox, () => runtime.rotateDeviceCredential(id), () => deviceSubject(id));
  });
  handle("chief:device-revoke-credential", (deviceId, confirm) => {
    validateDeviceConfirm(confirm);
    return runtime.revokeDeviceCredential(validateDeviceId(deviceId));
  });
  handle("chief:enrollments-create", (input) =>
    runtime.createEnrollmentInvitation(validateEnrollmentCreateInput(input)));
  handle("chief:enrollments-pending", () => runtime.listPendingEnrollments());
  handle("chief:enrollment-get", (enrollmentId) =>
    runtime.getEnrollment(validateEnrollmentId(enrollmentId)));
  handle("chief:enrollment-approve", (enrollmentId, input, confirm) => {
    validateDeviceConfirm(confirm);
    const id = validateEnrollmentId(enrollmentId);
    const approval = validateEnrollmentApproveInput(input);
    return whenOwnerConfirms("enrollment-approve", showBox, () => runtime.approveEnrollment(id, approval), async () => {
      const res = await runtime.getEnrollment(id);
      const name = res.ok ? res.enrollment.display_name : `request ${id.slice(0, 8)}`;
      return `${name} will be approved as: ${String((approval as { device_profile?: string }).device_profile ?? "the requested profile")}`;
    });
  });
  handle("chief:enrollment-reject", (enrollmentId, confirm) => {
    validateDeviceConfirm(confirm);
    return runtime.rejectEnrollment(validateEnrollmentId(enrollmentId));
  });
  handle("chief:enrollment-cancel", (enrollmentId, confirm) => {
    validateDeviceConfirm(confirm);
    return runtime.cancelEnrollment(validateEnrollmentId(enrollmentId));
  });
  handle("chief:cosd-start", () => cosdStart(cosdPath));
  handle("chief:cosd-stop", (confirm) => (confirm === true ? cosdStop(cosdPath) : { ok: false, error: "confirmation required" }));
  handle("chief:cosd-restart", (confirm) => (confirm === true ? cosdRestart(cosdPath) : { ok: false, error: "confirmation required" }));
  handle("chief:runtime-snapshot", async () => {
    const res = await runtime.runtimeSnapshot();
    return res.ok ? { ok: true, body: res.body } : { ok: false, error: res.error };
  });
  handle("chief:ops-prefs-get", () => ({ ok: true, prefs: opsPrefs }));
  handle("chief:ops-prefs-set", (prefs) => {
    if (typeof prefs !== "object" || prefs === null || Array.isArray(prefs)) throw new Error("invalid prefs");
    opsPrefs = mergeOpsPrefs(opsPrefs, prefs);
    saveOpsPrefs(app.getPath.bind(app), opsPrefs);
    cosdConnection.stopPolling();
    cosdConnection.startPolling(opsPrefs.progressViaEvents ? 60_000 : 15_000);
    return { ok: true };
  });
  handle("chief:companion-set", (next) => {
    if (!isCompanionState(next)) throw new Error("invalid companion state");
    return { ok: true, state: setCompanionState(next) };
  });
  handle("chief:companion-open-main", () => {
    showWindow();
    return { ok: true };
  });
  handle("chief:theme-get", () => ({ ok: true, state: loadTheme(app.getPath.bind(app)) }));
  handle("chief:theme-set", (state) => {
    if (typeof state !== "object" || state === null) throw new Error("invalid theme");
    return { ok: true, state: saveTheme(app.getPath.bind(app), state) };
  });
  handle("chief:stop", () => runtime.stop());
  handle("chief:resume", () => whenOwnerConfirms("resume", showBox, () => runtime.resume()));
  handle("chief:set-pin", (pinned) => setPin(pinned === true));
  handle("chief:set-protection", (enabled) =>
    enabled === true ? setProtection(true) : whenOwnerConfirms("protection-off", showBox, () => setProtection(false)));
  handle("chief:hide", () => liveWindow()?.hide());
}
