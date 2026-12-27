// Static security checks for the desktop shell (run by `npm test`). Exits 1 on any failure.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf-8");
const walk = (rel, exts) =>
  fs.readdirSync(path.join(root, rel), { withFileTypes: true }).flatMap((e) => {
    const child = path.join(rel, e.name);
    if (e.isDirectory()) return walk(child, exts);
    return exts.includes(path.extname(e.name)) ? [child] : [];
  });

const failures = [];
let passed = 0;
function check(name, ok, detail = "") {
  if (ok) passed++;
  else failures.push(`${name}${detail ? `: ${detail}` : ""}`);
}

// 1. Renderer: no network, no Node, no dynamic code.
const RENDERER_FORBIDDEN = [
  "fetch(", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "require(", "child_process",
  "eval(", "new Function", "import(", "<webview", "ipcRenderer",
];
for (const file of walk("src/renderer", [".ts", ".tsx", ".html", ".css"])) {
  const text = read(file);
  for (const token of RENDERER_FORBIDDEN) check(`renderer has no ${token}`, !text.includes(token), file);
}

// 2. Main: execFile only, no shell, no network modules.
const MAIN_FORBIDDEN = [
  [/\bexec\s*\(/, "exec("], [/\bexecSync\b/, "execSync"], [/\bspawn(Sync)?\s*\(/, "spawn("], [/\bfork\s*\(/, "fork("],
  [/\bshell\s*:/, "shell option"], [/["']node:(https?|net|tls|dgram|http2)["']/, "network module"],
  [/\bfetch\s*\(/, "fetch("], [/\bnet\.request\b/, "net.request"],
  [/webviewTag\s*:\s*true/, "webviewTag: true"], [/nodeIntegration\s*:\s*true/, "nodeIntegration: true"],
];
const cosdNetOk = (file) => /cosd[\\/](http|event-stream)\.ts$/.test(file);
// Two single-purpose files hold the update feature's only exceptions: one fetch call (pinned to one GitHub
// project) and one spawn call (the fixed update script). Nothing else in main/preload may use either.
const updateNet = (file) => /main[\\/]update-net\.ts$/.test(file);
const updateLaunch = (file) => /main[\\/]update-launch\.ts$/.test(file);
for (const file of [...walk("src/main", [".ts"]), ...walk("src/preload", [".ts"])]) {
  if (cosdNetOk(file)) continue;
  const text = read(file);
  for (const [re, label] of MAIN_FORBIDDEN) {
    if (label === "fetch(" && updateNet(file)) continue;
    if (label === "spawn(" && updateLaunch(file)) continue;
    check(`main/preload has no ${label}`, !re.test(text), file);
  }
}
{
  const net = read("src/main/update-net.ts");
  check("update-net is pinned to one GitHub project", net.includes('"https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/"') && /if \(!isPinnedUrl\(url\)\) return Promise\.reject/.test(net));
  check("update-net follows no redirects and sends no credentials", /redirect:\s*"error"/.test(net) && /credentials:\s*"omit"/.test(net) && /method:\s*"GET"/.test(net));
  check("update-net has exactly one fetch(", (net.match(/\bfetch\s*\(/g) ?? []).length === 1);
  const launch = read("src/main/update-launch.ts");
  check("update-launch runs only /bin/bash, detached, with no shell option", /spawn\("\/bin\/bash"/.test(launch) && /detached:\s*true/.test(launch) && !/shell\s*:/.test(launch));
  check("update-launch has exactly one spawn(", (launch.match(/\bspawn\s*\(/g) ?? []).length === 1);
  check("update-launch uses a clean environment and no other process API", /env:\s*cleanEnv\(\)/.test(launch) && !/spawnSync|execSync|execFile|\bexec\s*\(|\bfork\s*\(|process\.env/.test(launch));
  check("update-net parses the URL before allowing it", /isPinnedUrl/.test(net) && /new URL\(/.test(net));
}
for (const file of walk("src/main", [".ts"])) {
  if (cosdNetOk(file)) continue;
  const text = read(file);
  check("main (except cosd/http) has no node:http import", !/from "node:http"/.test(text), file);
}
check("cosd/http uses loopback node:http", /from "node:http"/.test(read("src/main/cosd/http.ts")));
const cosTs = read("src/main/cos.ts");
check("cos runner uses execFile", /\bexecFile\s*\(/.test(cosTs));
check("execFile gets the minimal env", /env:\s*minimalEnv\(\)/.test(cosTs));
check("execFile gets a timeout", /\btimeout\b/.test(cosTs));

// 3. BrowserWindow security flags.
const mainTs = read("src/main/main.ts");
for (const flag of ["contextIsolation: true", "nodeIntegration: false", "sandbox: true", "webSecurity: true"]) {
  check(`BrowserWindow has ${flag}`, mainTs.includes(flag));
}
check("devTools only when unpackaged", mainTs.includes("devTools: !app.isPackaged"));
check("content protection on at creation", mainTs.includes("win.setContentProtection(true)"));
check("window title is Master Chief", mainTs.includes('const TITLE = "Master Chief"') && mainTs.includes("page-title-updated"));

// 4. CSP: identical in index.html and the session header, with connect-src 'none'.
const html = read("src/renderer/index.html");
const securityTs = read("src/main/security.ts");
const metaCsp = html.match(/http-equiv="Content-Security-Policy"\s+content="([^"]+)"/)?.[1] ?? "";
const headerCsp = (securityTs.match(/export const CSP =([\s\S]*?);\n/)?.[1] ?? "")
  .split("\n").map((l) => l.trim().replace(/^\+?\s*"/, "").replace(/"\s*\+?$/, "")).join("");
check("index.html CSP has connect-src 'none'", metaCsp.includes("connect-src 'none'"));
check("header CSP has connect-src 'none'", headerCsp.includes("connect-src 'none'"));
check("index.html and header CSP are identical", metaCsp === headerCsp, `${metaCsp} !== ${headerCsp}`);
check("CSP header set on session responses", securityTs.includes("onHeadersReceived") && securityTs.includes('"Content-Security-Policy"'));

// 5. Navigation, windows, webviews, permissions, network.
check("will-navigate is blocked", /"will-navigate",\s*\(event\)\s*=>\s*event\.preventDefault\(\)/.test(securityTs));
check("will-attach-webview is blocked", /"will-attach-webview",\s*\(event\)\s*=>\s*event\.preventDefault\(\)/.test(securityTs));
check("new windows are denied", /setWindowOpenHandler\(\(\)\s*=>\s*\(\{\s*action:\s*"deny"\s*\}\)\)/.test(securityTs));
check("permission requests are denied", /setPermissionRequestHandler\([^)]*\)\s*=>\s*callback\(false\)\)/.test(securityTs));
check("permission checks are denied", securityTs.includes("setPermissionCheckHandler(() => false)"));
check("non-local requests are cancelled", securityTs.includes("onBeforeRequest"));
check("dev server only when unpackaged and on localhost", securityTs.includes("!app.isPackaged") && securityTs.includes("http:\\/\\/localhost:"));

// 6. Preload: exactly the allowed bridge, fixed channels only.
const preload = read("src/preload/preload.ts");
const ALLOWED = [
  "ask", "cancelAsk", "history", "openLink", "brief", "home", "configGet", "configSet", "sitesList", "sitesApprove", "sitesRevoke", "status",
  "cosdConnection", "cosdReconnect", "listTasks", "getTask", "createTask", "cancelTask", "retryTask",
  "taskHistory", "queueSnapshot", "buildInfo", "updateStatus", "updateCheck", "updateInstall", "zipLookup", "devScanLast", "devScanRoots", "devScanAddRoot", "devScanRemoveRoot", "devScanRun", "devScanExecute",
  "devScanReport", "filesStorage", "filesMeasure", "filesGuardian", "filesGuardianSettings", "filesPropose", "filesOverview", "filesApprove", "filesReject", "filesEdit", "filesUndo", "filesPause", "listDevices", "getDevice", "createDevice", "updateDevice",
  "disableDevice", "enableDevice", "revokeDevice", "removeDevice", "bootstrapDevice", "deviceCredentials",
  "rotateDeviceCredential", "revokeDeviceCredential", "createEnrollmentInvitation", "listPendingEnrollments",
  "getEnrollment", "approveEnrollment", "rejectEnrollment", "cancelEnrollment", "cosdStart", "cosdStop", "cosdRestart", "runtimeSnapshot", "opsPrefsGet", "opsPrefsSet", "themeGet", "themeSet", "companionSet", "companionOpenMain",
  "stop", "resume", "setPin", "setProtection", "hide", "onEvent",
];
const bridgeBody = preload.match(/const bridge: PreloadBridge = \{([\s\S]*?)\n\};/)?.[1] ?? "";
const keys = [...bridgeBody.matchAll(/^ {2}(\w+):/gm)].map((m) => m[1]);
check("preload exposes exactly the allowed functions", JSON.stringify(keys) === JSON.stringify(ALLOWED), keys.join(","));
check("preload exposes only window.chief", (preload.match(/exposeInMainWorld\(/g) ?? []).length === 1 && preload.includes('exposeInMainWorld("chief", bridge)'));
const invokes = [...preload.matchAll(/ipcRenderer\.invoke\(([^,)]+)/g)].map((m) => m[1]);
check("every invoke uses a literal chief: channel", invokes.length === ALLOWED.length - 1 && invokes.every((c) => /^"chief:[a-z0-9-]+"$/.test(c)), invokes.join(","));
check("preload never sends or exposes ipcRenderer", !/ipcRenderer\.(send|sendSync|postMessage)\b/.test(preload) && !/exposeInMainWorld\([^)]*ipcRenderer/.test(preload));

// 5a. Approving a website: Owen's click in a native dialog (main process only) comes before cos is asked.
// The renderer and the companion cannot confirm for him; a bad name never reaches the dialog or cos.
const siteApprovalTs = read("src/main/site-approval.ts");
check("site approval handler goes through approveSite with the native dialog",
  /handle\("chief:sites-approve", \(host\) => approveSite\(host, showBox, runtime\)\);/.test(mainTs) &&
  /const showBox: ShowMessageBox = \(options\) => \{\s*\n\s*const parent = liveWindow\(\);\s*\n\s*return parent \? dialog\.showMessageBox\(parent, options\) : dialog\.showMessageBox\(options\);\s*\n\};/.test(mainTs));
// 5b. Access-granting actions (approve a device, create or re-enable one, replace a sign-in, release the
// emergency stop) need the same native click; the window's own `confirm: true` is not enough.
const ownerConfirmTs = read("src/main/owner-confirm.ts");
// A destroyed window throws on any call ("Object has been destroyed"); macOS can activate the app mid-quit.
check("main.ts reaches its window only through liveWindow()",
  !/\bwin\?\./.test(mainTs) && !/if \(!win\)\s*return;\s*\n\s*if \(win\./.test(mainTs) && !/\bwin !== null\b/.test(mainTs) && !/\bwin \?/.test(mainTs) &&
  !/\bwin\.(show|hide|focus|restore|isVisible|isMinimized|isFocused|getBounds|setBounds)\(/.test(mainTs));
check("the main window reference is cleared when it closes, and only if it is still the same window", /created\.on\("closed", \(\) => \{\s*\n\s*if \(win === created\) win = null;/.test(mainTs));
check("liveWindow() refuses a destroyed window", /function liveWindow\(\)[^{]*\{\s*\n\s*return win && !win\.isDestroyed\(\) \? win : null;/.test(mainTs));
check("an activate during quit never touches the window", /function showWindow\(\): void \{\s*\n\s*const w = liveWindow\(\);\s*\n\s*if \(!w \|\| quitting\) return;/.test(mainTs));
check("only one native message box is wired in main.ts", (mainTs.match(/dialog\.showMessageBox\(/g) ?? []).length === 2);
check("owner confirmation: Allow is never the default and the wording is fixed in main",
  /defaultId: NOT_NOW/.test(ownerConfirmTs) && /cancelId: NOT_NOW/.test(ownerConfirmTs) && /export const ALLOW = 1/.test(ownerConfirmTs) &&
  !/PROMPTS\[[^\]]*\]\.(title|message|detail)\s*=/.test(ownerConfirmTs));
const mainCode = mainTs.split("\n").filter((line) => !line.trim().startsWith("//")).join("\n");
check("every access-granting handler asks natively",
  ["enrollment-approve", "device-create", "device-profile-change", "device-bootstrap", "device-enable", "credential-rotate", "protection-off", "resume"]
    .every((a) => mainCode.includes(`whenOwnerConfirms("${a}"`)));
// Not just that the dialog exists: every line that calls an access-granting runtime method must be inside it.
check("no access-granting runtime call outside the native confirmation",
  ["approveEnrollment", "createDevice", "deviceEnable", "bootstrapDevice", "rotateDeviceCredential", "resume"].every((call) =>
    mainCode.split("\n").filter((line) => line.includes(`runtime.${call}(`) && !(line.includes("native-menu") && line.includes('action === "stop"'))).every((line) => line.includes("whenOwnerConfirms("))));
check("nothing else calls runtime.sitesApprove", (mainTs.match(/sitesApprove/g) ?? []).length === 0 && /runtime\.sitesApprove\(host\)/.test(siteApprovalTs));
check("site approval confirmation: Allow is never the default", /defaultId: NOT_NOW/.test(siteApprovalTs) && /cancelId: NOT_NOW/.test(siteApprovalTs) && /export const ALLOW = 1/.test(siteApprovalTs));
check("site approval validates the name before any dialog", /if \(!isSiteHost\(host\)\) return false;/.test(siteApprovalTs));
check("preload site bridge passes a string name only",
  /sitesApprove: \(host\) => electron\.ipcRenderer\.invoke\("chief:sites-approve", String\(host\)\)/.test(preload) &&
  /sitesRevoke: \(host\) => electron\.ipcRenderer\.invoke\("chief:sites-revoke", String\(host\)\)/.test(preload));
check("the companion has no site channel", !/sites-/.test(read("src/shared/ipc-trust.ts")) && !/sites/i.test(read("src/renderer/Companion.tsx")));
check("the renderer never passes a confirm flag for sites", !/sitesApprove\([^)]*,/.test(read("src/renderer/Blocks.tsx")) && !/sitesRevoke\([^)]*,/.test(read("src/renderer/Websites.tsx")));

// 5b. The floating companion keeps the window settings that passed the full-screen test, and the
// same lockdown as the main window. Its two IPC channels take a validated state or nothing.
const companionTs = read("src/main/companion.ts");
for (const [what, re] of [
  ["panel window type", /type:\s*"panel"/],
  ["status window level", /setAlwaysOnTop\(true,\s*"status"\)/],
  ["visible over full-screen apps", /visibleOnFullScreen:\s*true/],
  ["no app transform on that call", /skipTransformProcessType:\s*true/],
  ["content protection", /setContentProtection\(true\)/],
  ["shows without taking focus", /showInactive\(\)/],
  ["first click on the pill counts", /acceptFirstMouse:\s*true/],
  ["nothing can close the pill", /closable:\s*false/],
  ["not in the task switcher", /skipTaskbar:\s*true/],
  ["sandbox", /sandbox:\s*true/],
  ["context isolation", /contextIsolation:\s*true/],
  ["no node integration", /nodeIntegration:\s*false/],
  ["devtools only when unpackaged", /devTools:\s*!app\.isPackaged/],
  ["no webview tag", /webviewTag:\s*false/],
]) check(`companion window has ${what}`, re.test(companionTs));
check("main hides the dock (menu-bar-only app)", /process\.platform === "darwin"\)\s*app\.dock\?\.hide\(\)/.test(mainTs));
check("companion state changes go through the tested transition rules", /transition\(pill\.getBounds\(\), state, next, remembered/.test(companionTs));
check("the tray menu opens at once and never waits on the engine", /const open = \(\) => \{\s*\n\s*tray\?\.popUpContextMenu\(trayMenu\(\)\);\s*\n\s*void refreshKillSwitch\(\);/.test(read("src/main/main.ts")) && !/const open = async/.test(read("src/main/main.ts")));
check("a late engine status can never overwrite a change made from the tray menu", /const gen = \+\+statusGen;[\s\S]*?if \(gen !== statusGen\) return;/.test(read("src/main/main.ts")) && (read("src/main/main.ts").match(/statusGen\+\+/g) ?? []).length >= 4);
check("only the newest engine refresh may mark the status unknown, and an unmounted pill never updates", /if \(gen === statusGen\) unknownStatus\(\)/.test(read("src/main/main.ts")) && /mine !== seq\.current \|\| !alive\.current/.test(read("src/renderer/Companion.tsx")));
check("a new pill state change clears an old failure message", /clearTimeout\(noticeTimer\.current\); \/\/ a new attempt[\s\S]*?setNotice\(null\);/.test(read("src/renderer/Companion.tsx")));
check("a failed pill state change tells Owen instead of doing nothing", /setNotice\("That didn't work\. Try again\."\)/.test(read("src/renderer/Companion.tsx")) && /const label = notice \?\? pillLabel/.test(read("src/renderer/Companion.tsx")));
check("a new companion window starts tucked, remembering where its pill sits", /state = "tab";\s*remembered = pillBounds;[\s\S]*?tabBounds\(pillBounds/.test(companionTs));
check("the companion page starts tucked and asks the window to match", /useState<CompanionState>\("tab"\)/.test(read("src/renderer/Companion.tsx")) && /companionSet\("tab"\)/.test(read("src/renderer/Companion.tsx")));
check("tucking saves the pill spot it remembers, then stops the pending save", /clearTimeout\(saveTimer\);\s*\n\s*if \(t\.remembered\) savePillSpot/.test(companionTs));
check("a tucked tab never overwrites the remembered pill position", /state === "tab"\) return/.test(companionTs));
check("companion state is validated before use", /isCompanionState\(next\)/.test(mainTs) && /invalid companion state/.test(mainTs));
check("companion bridge passes a string state only", /companionSet: \(state\) => electron\.ipcRenderer\.invoke\("chief:companion-set", String\(state\)\)/.test(preload));
check("companion page is chosen by the URL hash only", /window\.location\.hash === "#companion"/.test(read("src/renderer/main.tsx")));
// The companion window is a second sender. It may call exactly these channels and no others; every
// other channel stays main-window-only. Changing this list is a reviewed decision, so it is pinned.
const trustTs = read("src/shared/ipc-trust.ts");
const companionChannels = [...(/COMPANION_CHANNELS = \[([\s\S]*?)\] as const/.exec(trustTs)?.[1] ?? "").matchAll(/"(chief:[a-z-]+)"/g)].map((m) => m[1]);
check(
  "companion may call exactly 7 named channels",
  JSON.stringify(companionChannels) ===
    JSON.stringify(["chief:status", "chief:home", "chief:ask", "chief:history", "chief:theme-get", "chief:companion-set", "chief:companion-open-main"]),
  companionChannels.join(","),
);
check("companion list has no write, stop, device or credential channel", !companionChannels.some((c) => /config|ops|stop|resume|restart|device|credential|enroll|pair|theme-set|task|devscan|open-link|pin|protect/.test(c)));
check("every IPC call is checked with its channel name", /trusted\(event, channel\)/.test(mainTs) && /senderAllowed\(/.test(mainTs));
const mainOnlyFiles = walk("src/main", [".ts"]);
const rawHandles = mainOnlyFiles.reduce((n, f) => n + (read(f).match(/ipcMain\s*(?:\[\s*["']handle["']\s*\]|\.handle)\s*\(/g) ?? []).length, 0);
check("one raw ipcMain.handle only (inside handle()), so no channel skips the sender check", rawHandles === 1, `found ${rawHandles}`);

// 6a. Development scan (V0): the renderer can only send one boolean or a task id. The task kind and
// the approved roots are fixed in the main process; the native folder picker lives only there.
const devScanIpc = read("src/main/dev-scan-ipc.ts");
const devScanMain = read("src/main/dev-scan.ts");
const runtimeTs = read("src/main/chief-runtime.ts");
check("devscan preload bridge passes a boolean or a string id only",
  /devScanRun: \(includeProcesses\) => electron\.ipcRenderer\.invoke\("chief:devscan-run", includeProcesses === true\)/.test(preload) &&
  /devScanAddRoot: \(\) => electron\.ipcRenderer\.invoke\("chief:devscan-add-root"\)/.test(preload) &&
  /devScanExecute: \(taskId\) => electron\.ipcRenderer\.invoke\("chief:devscan-execute", String\(taskId\)\)/.test(preload));
check("main validates every devscan input before use",
  /validateDevScanRun\(includeProcesses\)/.test(devScanIpc) && /validateTaskId\(taskId\)/.test(devScanIpc) && /validateDevScanRootPath\(rootPath\)/.test(devScanIpc));
check("dev scan roots come from the approved-roots file, not the renderer",
  /readApprovedRoots\(deps\.stateDir/.test(devScanIpc) && /runDevScan\(roots, include\)/.test(devScanIpc));
check("dev scan task kind is a constant in the main process", /kind: DEV_SCAN_KIND,/.test(runtimeTs) && /task\.kind !== DEV_SCAN_KIND/.test(runtimeTs));
check("only the main process opens the native folder picker",
  /dialog\.showOpenDialog/.test(mainTs) && !rendererFiles0().some((f) => /showOpenDialog|<input[^>]*type="file"/.test(read(f))));
check("approved-roots file is written private (0600) via atomic rename",
  /0o600/.test(devScanMain) && /fs\.renameSync\(tmp, file\)/.test(devScanMain));
check("dev scan task payload comes only from buildScanPayload", /payload: buildScanPayload\(roots, includeProcesses\)/.test(runtimeTs));
function rendererFiles0() { return walk("src/renderer", [".ts", ".tsx", ".html"]); }

// 6b. cos warm: main process only, on launch and when shown after more than 90 minutes hidden.
check("buildArgs has warm", /case "warm":\s*return \["warm", "--json"\];/.test(read("src/main/args.ts")));
check("main warms the model on launch", /registerIpc\(\);\s*cosdConnection\.startPolling\([^)]*\);\s*warmModel\(\);/.test(mainTs));
check("main re-warms after more than 90 minutes hidden",
  mainTs.includes("REWARM_AFTER_HIDDEN_MS = 90 * 60 * 1000") && /Date\.now\(\) - hiddenSince > REWARM_AFTER_HIDDEN_MS\) warmModel\(\)/.test(mainTs));
check("warm runs through cos warm --json", /this\.json\("warm"\)/.test(cosTs));
check("warm has no preload bridge or IPC channel", !/warm/i.test(preload) && !/chief:warm/.test(mainTs));

// 6c. Home card: rendered only inside the content-protected window. Its content never reaches the
// tray, a window or document title, a notification, or the dock; the main process never reads it.
const rendererFiles = walk("src/renderer", [".ts", ".tsx", ".html"]);
const mainFiles = [...walk("src/main", [".ts"]), ...walk("src/preload", [".ts"])];
for (const file of mainFiles) {
  const text = read(file);
  check("main never sets a tray title or tooltip", !/\.(setTitle|setToolTip)\s*\(/.test(text), file);
  if (file.endsWith(`${path.sep}notifications.ts`)) {
    check("notifications stay in the main process module", /\bNotification\b/.test(text), file);
  } else {
    check("main shows no notifications", !/\bNotification\b/.test(text), file);
  }
  // The dock may only be hidden (menu-bar-only app, so the pill can float over full-screen apps).
  // Badges, menus, bouncing and icons stay forbidden: nothing from a conversation reaches the dock.
  const dockUses = (text.replace(/^\s*\/\/.*$/gm, "").match(/\bapp\s*(?:\.\s*dock|\[\s*["']dock["']\s*\])[^;\n]*/g) ?? []).map((u) => u.replace(/\s*\/\/.*$/, "").trim());
  // Hiding is allowed in main.ts only; no other main file may use the dock at all.
  const dockAllowed = file === path.join("src", "main", "main.ts") ? "app.dock?.hide()" : null;
  check("main touches the dock only to hide it (main.ts), never badge, menu or icon", !/setBadge/.test(text) && dockUses.every((u) => u === dockAllowed), `${file}: ${dockUses.join(" | ")}`);
  // cos.ts only validates the card and returns it to the renderer; the window and tray code never see it.
  if (file !== path.join("src", "main", "cos.ts")) {
    check("main never reads home card content", !/\bcard\b|homeCard|HomeCard/.test(text.replace(/^\s*\/\/.*$/gm, "")), file);
  }
}
for (const file of rendererFiles) {
  const text = read(file);
  check("renderer never sets document.title", !/document\.title/.test(text), file);
  check("renderer shows no notifications", !/\bNotification\b/.test(text), file);
}
check("index.html title is the fixed name", /<title>Master Chief<\/title>/.test(html));
const appTsx = read(path.join("src", "renderer", "App.tsx"));
check("the Files page can be opened", !/===\s*"files"\s*\)\s*\{?\s*return/.test(appTsx) && /page === "files"\) content = <FilesScreen/.test(appTsx));
check("Today page renders only from App", rendererFiles.filter((f) => /<TodayPage\b/.test(read(f))).join() === path.join("src", "renderer", "App.tsx"));
check("cos runner validates the card", /card: toHomeCard\(o\.card\)/.test(cosTs));

// 6d. Start at login: set only by the main process (never from preload, renderer, or an IPC call),
// only in the packaged app; a login launch starts hidden and still warms the model.
const loginSetters = [...mainFiles, ...rendererFiles].filter((f) => /setLoginItemSettings/.test(read(f)));
check("login item is set only in src/main/main.ts", loginSetters.join() === path.join("src", "main", "main.ts"), loginSetters.join());
check("login item calls are main-process only (no IPC channel)", !/chief:[a-z-]*login/i.test(mainTs) && !/login/i.test(preload));
check("login item is only set by the packaged app", /function setStartAtLogin[\s\S]*?if \(!app\.isPackaged\) return;[\s\S]*?setLoginItemSettings\(\{ openAtLogin: enabled \}\)/.test(mainTs));
check("first run turns start at login on", /if \(prefs\.startAtLogin === null\) setStartAtLogin\(true\)/.test(mainTs));
check("a login launch starts hidden", /createWindow\(!openedAtLogin\(\)\)/.test(mainTs) && /wasOpenedAtLogin/.test(mainTs));
check("tray has a Start at login toggle", /label: app\.isPackaged \? "Start at login"/.test(mainTs) && /click: \(\) => setStartAtLogin\(!startAtLoginChecked\(\)\)/.test(mainTs));
check("the model still warms on every launch", /registerIpc\(\);\s*cosdConnection\.startPolling\([^)]*\);\s*warmModel\(\);/.test(mainTs));

// 6e. Search answers carry "Search by Brave" in the window.
check("search answers show Brave attribution", /searchAttribution\(turn\)/.test(read("src/renderer/Chat.tsx")));

// 6e2. Auto web search: a tray checkbox in the main process that runs `cos auto-search on|off`.
// No preload bridge or IPC channel can change it; cos writes its own config.json.
check("buildArgs has auto-search", /case "auto-search":[\s\S]*?\["auto-search", params\.enabled === true \? "on" : "off", "--json"\]/.test(read("src/main/args.ts")));
check("tray has an Auto web search toggle", /label: "Auto web search",\s*type: "checkbox"/.test(mainTs) && /click: \(\) => void toggleAutoSearch\(\)/.test(mainTs));
check("auto search has no preload bridge or IPC channel", !/auto.?search/i.test(preload) && !/chief:[a-z-]*auto/i.test(mainTs));

// 6g. Links (P1a.5): URLs stay in the main process. The renderer gets link ids; the only call that
// opens anything is openLink(linkId), looked up in the main process's resource table, https only.
const opens = mainFiles.flatMap((f) => [...read(f).matchAll(/shell\.openExternal\(([^)]*)\)/g)].map((m) => `${f}:${m[1]}`));
check("shell.openExternal is called exactly once, with a URL from the resource table",
  opens.length === 1 && opens[0] === `${path.join("src", "main", "main.ts")}:url` &&
  /handle\("chief:open-link", \(linkId\) => openLink\(resources, linkId, \(url\) => shell\.openExternal\(url\)\)\)/.test(mainTs),
  opens.join(","));
const resourcesTs = read("src/main/resources.ts");
check("openLink looks the id up and re-checks https", /const url = table\.get\(linkId\)/.test(resourcesTs) && /return url === undefined \? null : httpsUrl\(url\)/.test(resourcesTs));
check("preload openLink passes only a string id", /openLink: \(linkId\) => electron\.ipcRenderer\.invoke\("chief:open-link", String\(linkId\)\)/.test(preload));
check("renderer-bound text has URLs removed", /answer: stripUrls\(answer\)/.test(cosTs) && /notices: notices\.map\(stripUrls\)/.test(cosTs) && /blocks: toBlocks\(o\.blocks\)/.test(cosTs));
check("resources go to the main process sink, not the renderer", /this\.onResources\(resourcesOf\(v\)\)/.test(cosTs) && !/resources/.test(read("src/shared/types.ts").replace(/^\s*\/\/.*$/gm, "")));
for (const file of rendererFiles) {
  check("renderer source holds no URL", !/https?:\/\//.test(read(file).replace(/xmlns="http:\/\/www\.w3\.org\/2000\/svg"/g, "")), file);
}
const blocksTsx = read("src/renderer/Blocks.tsx");
check("suggestion buttons send only their message text", /onClick=\{\(\) => \{ const m = suggestionMessage\(b, j\); if \(m !== null\) onSend\(m\); \}\}/.test(blocksTsx));
check("suggestions use the same ask path as typing", /onSend=\{\(m\) => void send\(m\)\}/.test(read("src/renderer/App.tsx")) &&
  /const question = \(message \?\? input\)\.trim\(\);/.test(read("src/renderer/App.tsx")));
check("rain animation is off for reduced motion", /prefers-reduced-motion: reduce[\s\S]*chief-rain[\s\S]*animation: none/.test(read("src/renderer/styles.css")));

// 6f. Packaging: every build checks that the startup modules are packaged (and inside app.asar
// after `npm run package`), so a missing file fails the build instead of the installed app.
const pkgJson = JSON.parse(read("package.json"));
check("build runs the packaging check", /&& node scripts\/check-package\.mjs$/.test(pkgJson.scripts.build));
check("package checks app.asar", /electron-builder [^&]*&& node scripts\/check-package\.mjs --asar$/.test(pkgJson.scripts.package));

// 6h. UI-1 window: bundled fonts, readable text, labelled icon-only buttons, cache-first Today.
const mainTsx = read("src/renderer/main.tsx");
const stylesCss = read("src/renderer/styles.css");
for (const font of ["ibm-plex-sans", "ibm-plex-mono"]) {
  check(`renderer imports the bundled ${font} font`, new RegExp(`import "@fontsource/${font}/latin-\\d00\\.css";`).test(mainTsx));
  check(`${font} is pinned to an exact version`, /^\d+\.\d+\.\d+$/.test(pkgJson.devDependencies?.[`@fontsource/${font}`] ?? ""));
}
check("styles use IBM Plex Sans and Mono", /--font-sans: "IBM Plex Sans"/.test(stylesCss) && /--font-mono: "IBM Plex Mono"/.test(stylesCss));
for (const file of walk("src/renderer", [".ts", ".tsx", ".html", ".css"])) {
  const t = read(file);
  check("renderer loads no remote font or stylesheet", !/fonts\.(googleapis|gstatic)|@import\s+url\(|url\(\s*["']?(https?:)?\/\//.test(t), file);
  const small = [...t.matchAll(/text-\[(\d+(?:\.\d+)?)px\]/g)].map((m) => Number(m[1])).filter((px) => px < 12);
  check("renderer text is at least 12px", small.length === 0, `${file}: ${small.join(",")}px`);
  check("renderer uses no text-[10px]-style or text-[0.x rem] sizes", !/text-\[\d*\.?\d+rem\]/.test(t), file);
}
check("light and dark tokens follow macOS", /@media \(prefers-color-scheme: dark\)/.test(stylesCss) && /--c-accent: #2459c3/.test(stylesCss) && /--c-accent: #3a73e0/.test(stylesCss));
check("keyboard focus is visible", /:focus-visible\s*\{\s*outline: 2px solid var\(--c-accent\)/.test(stylesCss));
const railTsx = read("src/renderer/Rail.tsx");
check("collapsed rail buttons keep their names in aria-label", /aria-label=\{props\.collapsed \? name : undefined\}/.test(railTsx) && /aria-label=\{stopped \? "Resume Master Chief" : "Stop Master Chief"\}/.test(railTsx));
check("Today paints from the cache first, then refreshes", /loadHome\(true\)\.then\(\(\) => loadHome\(false\)\)/.test(read("src/renderer/App.tsx")));
check("buildArgs has home (--cached only on request)", /case "home":[\s\S]*?params\.cached === true \? \["home", "--json", "--cached"\] : \["home", "--json"\]/.test(read("src/main/args.ts")));
check("config set accepts only the settable keys", /return \["config", "set", "--json", "--", checkConfigKey\(params\.key\), configValue\(params\.value\)\];/.test(read("src/main/args.ts")) &&
  /export const SETTABLE_KEYS = \["places", "auto_search", "mail_enabled", "model", "model_keep_alive", "commute_provider"\] as const;/.test(read("src/shared/settings.ts")));
check("preload configSet passes the key as a string", /configSet: \(key, value\) => electron\.ipcRenderer\.invoke\("chief:config-set", String\(key\), value\)/.test(preload));
check("start at login is display-only in Settings (no bridge)", !/startAtLogin|setLoginItem/.test(preload) && !/setLoginItemSettings/.test(read("src/renderer/Settings.tsx")));
check("a need's command action is only copied, never run", /else copyText\(action\.command\);/.test(read("src/renderer/App.tsx")));

// 6i. Device management: access changes confirm in the renderer, and the
// renderer never holds Keychain references or raw credential material.
const devicesTsx = read("src/renderer/Devices.tsx");
check("device page confirms profile and lifecycle changes", /window\.confirm\(confirmationMessage/.test(devicesTsx));
check("device page never mentions Keychain references", !/keychain/i.test(devicesTsx));
check("device page never renders api.token", !/api\.token/i.test(devicesTsx));
check("device page never reads a credential token field", !/credential\.token|\.token\b/.test(devicesTsx));
check("device page confirms enrollment approval with the profile restrictions", /enrollmentApprovalMessage/.test(devicesTsx));
check("device page renders the pairing QR", /QRCode\.toDataURL/.test(devicesTsx));
check("device page never handles the enrollment request token", !/request_token/.test(devicesTsx));

// 7. Dev script: no package-internal paths (TypeScript 7 stopped exporting typescript/bin/tsc,
// which broke `npm run dev` with ERR_PACKAGE_PATH_NOT_EXPORTED). Compile through build:main.
const devMjs = read("scripts/dev.mjs");
const devCode = devMjs.split("\n").filter((l) => !l.trimStart().startsWith("//")).join("\n");
const specifiers = [
  ...devCode.matchAll(/\b(?:require(?:\.resolve)?|import)\s*\(\s*["']([^"']+)["']/g),
  ...devCode.matchAll(/\bfrom\s+["']([^"']+)["']/g),
].map((m) => m[1]);
const internal = specifiers.filter((s) => {
  if (s.startsWith("node:") || s.startsWith(".") || s.startsWith("/")) return false;
  const parts = s.split("/");
  return parts.length > (s.startsWith("@") ? 2 : 1); // "pkg/sub" or "@scope/pkg/sub"
});
check("dev.mjs resolves no package-internal paths", internal.length === 0, internal.join(","));
check("dev.mjs never names typescript/bin", !/typescript\/bin/.test(devCode));
check("dev.mjs compiles main + preload via npm run build:main", /"run",\s*"build:main"/.test(devCode));

if (failures.length) {
  console.error(`static checks: ${failures.length} failed, ${passed} passed`);
  for (const f of failures) console.error(`  FAIL ${f}`);
  process.exit(1);
}
console.log(`static checks: ${passed} passed, 0 failed`);
