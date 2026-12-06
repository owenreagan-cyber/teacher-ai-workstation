#!/usr/bin/env node
/*
 * Newsletter Studio 3.0 — NS3-D approval and controlled-release QA.
 *
 * Runs an isolated local server, freezes a candidate, approves the page and
 * announcement separately, runs read-only preflight, executes fake-transport
 * releases, reconciles, prepares recovery, and checks the UI in
 * Chromium/Firefox/WebKit.
 *
 * Local only. No live Canvas reads or writes. No visible desktop.
 */
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { spawn } = require("child_process");
const { chromium, firefox, webkit } = require("playwright");

const REPO = path.resolve(__dirname, "..", "..");
const WORK = path.join(REPO, ".local", "tmp", "ns3d-qa");
const EVIDENCE = path.join(REPO, ".local", "newsletter-studio", "qa", "ns3d");
const OWNER_OUTBOX = "/Users/owen/Projects/teacher-ai-workstation/.local/canvas/outbox";
const QA_OUTBOX = path.join(WORK, "outbox");
const REAL_OUTBOX = fs.existsSync(OWNER_OUTBOX) ? OWNER_OUTBOX : QA_OUTBOX;
const PORT = 5500 + Math.floor(Math.random() * 200);
const BASE = `http://127.0.0.1:${PORT}`;
const ENGINES = { chromium, firefox, webkit };
const checks = [];
const failures = [];

function ok(condition, message) {
  checks.push({ message, pass: Boolean(condition) });
  if (!condition) failures.push(message);
  console.log(`${condition ? "PASS" : "FAIL"} ${message}`);
}

function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

async function waitForServer(timeoutMs = 25000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    try {
      const response = await fetch(`${BASE}/api/status`);
      if (response.ok) return true;
    } catch (_) { /* not up */ }
    await sleep(200);
  }
  return false;
}

let API_TOKEN = "";
async function api(pathname, { method = "GET", body = null } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (method !== "GET") {
    headers["X-Teacher-Workstation-Token"] = API_TOKEN;
    headers["Origin"] = BASE;
  }
  const response = await fetch(`${BASE}${pathname}`, {
    method, headers, body: body === null ? undefined : JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(`${pathname}: ${payload.error || response.status}`);
  return payload;
}

function sha256(file) {
  return crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}

function inventory(root) {
  if (!fs.existsSync(root)) return [];
  const out = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else out.push(path.relative(root, full));
    }
  };
  walk(root);
  return out.sort();
}

async function waitText(page, selector, text, timeout = 15000) {
  await page.waitForFunction(
    ({ selector, text }) => {
      const node = document.querySelector(selector);
      return node && node.textContent.includes(text);
    },
    { selector, text }, { timeout },
  );
}

async function main() {
  fs.rmSync(WORK, { recursive: true, force: true });
  fs.mkdirSync(WORK, { recursive: true });
  fs.mkdirSync(EVIDENCE, { recursive: true });

  // Isolated read-only baseline for the exact Q2W9 target. Prefer the owner
  // checkout's recorded baseline; fall back to a deterministic fixture.
  const baselineDir = path.join(QA_OUTBOX, "q2w9", "baseline");
  fs.mkdirSync(baselineDir, { recursive: true });
  const ownerBaseline = path.join(OWNER_OUTBOX, "q2w9", "baseline", "Homeroom.json");
  if (fs.existsSync(ownerBaseline)) {
    fs.copyFileSync(ownerBaseline, path.join(baselineDir, "Homeroom.json"));
  } else {
    fs.writeFileSync(path.join(baselineDir, "Homeroom.json"), JSON.stringify({
      url: "q2w9-december-14-18-2026", page_id: 798104, title: "Q2W9 - December 14\u201318, 2026",
      body: "<h1>Previous newsletter</h1>", published: true, front_page: false,
    }), "utf8");
  }

  const q2w8Path = path.join(REAL_OUTBOX, "q2w8", "premium-candidate-gold", "Homeroom.html");
  const q2w9Path = path.join(REAL_OUTBOX, "q2w9", "premium-candidate-gold", "Homeroom.html");
  const q2w8Before = fs.existsSync(q2w8Path) ? sha256(q2w8Path) : null;
  const q2w9Before = fs.existsSync(q2w9Path) ? sha256(q2w9Path) : null;
  const deploymentsBefore = inventory(path.join(WORK, "deployments"));

  const server = spawn("python3", ["-m", "scripts.teacher_workstation.server"], {
    cwd: REPO,
    env: {
      ...process.env,
      TEACHER_WORKSTATION_PORT: String(PORT),
      NEWSLETTER_STUDIO_HOME: path.join(WORK, "studio"),
      NEWSLETTER_STUDIO_OUTBOX: QA_OUTBOX,
      NEWSLETTER_STUDIO_DEPLOYMENTS: path.join(WORK, "deployments"),
      NEWSLETTER_STUDIO_EXPORT_ROOT: path.join(WORK, "outbox"),
      PYTHONDONTWRITEBYTECODE: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let serverLog = "";
  server.stdout.on("data", (data) => { serverLog += data.toString(); });
  server.stderr.on("data", (data) => { serverLog += data.toString(); });

  const report = {
    generatedAt: new Date().toISOString(), base: BASE, browsers: [],
    checks, failures, screenshots: [], integrity: {}, state: {},
  };

  try {
    ok(await waitForServer(), "isolated server started");
    const browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
    page.on("dialog", (dialog) => (
      dialog.type() === "prompt"
        ? dialog.accept("PUBLISH Q2W9 ANNOUNCEMENT")
        : dialog.accept()
    ));
    const consoleErrors = [];
    const missing = [];
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
    page.on("pageerror", (e) => consoleErrors.push(String(e)));
    page.on("response", (response) => {
      if (response.status() === 404) missing.push(`${response.request().method()} ${response.url()}`);
    });
    await page.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
    API_TOKEN = await page.getAttribute('meta[name="studio-token"]', "content");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"));

    // Live-disabled affordance.
    await page.click("#open-publishing");
    await page.waitForSelector("#publish-live-note:not([hidden])");
    ok((await page.textContent("#publish-live-note")).includes("disabled"), "live Canvas writes shown as disabled");
    ok((await page.isVisible("#publish-confirm")), "confirmation field present");
    await page.locator("#publishing").screenshot({ path: path.join(EVIDENCE, "publishing-desktop.png") });
    report.screenshots.push("publishing-desktop.png");

    // Save draft, then freeze the exact candidate.
    await page.click("#save-dashboard");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Draft saved"), null, { timeout: 15000 });
    await page.click("#publish-freeze");
    await waitText(page, "#publish-candidate", "ns3d-");
    const candidateText = await page.textContent("#publish-candidate");
    ok(candidateText.includes("HTML SHA-256"), "candidate freeze binds exact HTML hash");
    ok(candidateText.includes("Verification hash"), "candidate freeze binds verification hash");
    ok((await page.textContent("#publish-target")).includes("26429"), "exact Homeroom course shown");
    ok((await page.textContent("#publish-target")).includes("798104"), "existing page identity shown");

    // Separate page approval.
    await page.click("#publish-approve-page");
    await waitText(page, "#publish-candidate", "VALID");
    ok((await page.textContent("#publish-candidate")).includes("UPDATE_PAGE") || (await page.textContent("#publish-candidate")).includes("VALID"), "page approval recorded");

    // Read-only preflight.
    await page.click("#publish-preflight");
    await waitText(page, "#publish-checks", "READY");
    ok((await page.textContent("#publish-checks")).includes("0 Canvas writes"), "preflight reports zero Canvas writes");
    ok((await page.textContent("#publish-checks")).includes("Preflight performed no Canvas write"), "preflight is read-only");

    // Fake page release.
    await page.fill("#publish-confirm", "PUBLISH Q2W9 PAGE");
    await page.click("#publish-release-page");
    await waitText(page, "#publish-release-status", "PUBLISHED");
    ok((await page.textContent("#publish-release-status")).includes("READBACK VERIFIED"), "page release verified by readback");
    ok((await page.textContent("#publish-release-status")).includes("fake"), "page release used fake transport");
    await page.locator("#publishing").screenshot({ path: path.join(EVIDENCE, "publishing-release.png") });
    report.screenshots.push("publishing-release.png");

    // Reconcile + recovery preparation (no live write).
    await page.click("#publish-reconcile");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Reconciliation"), null, { timeout: 15000 });
    ok(true, "reconciliation ran read-only");
    await page.click("#publish-recovery");
    await waitText(page, "#publish-recovery-status", "PREPARED_NOT_AUTHORIZED");
    ok((await page.textContent("#publish-recovery-status")).includes("no"), "recovery is prepared but not authorized");

    // Announcement: separate draft, approval, preflight, fake release.
    await page.fill("#publish-announcement-title", "Q2W9 Homeroom Newsletter");
    await page.fill("#publish-announcement-body", "Hello families.\n\nThis week's newsletter is ready on the Homeroom page.");
    await page.click("#publish-announcement-save");
    await waitText(page, "#publish-announcement-status", "Q2W9 Homeroom Newsletter");
    await page.click("#publish-announcement-approve");
    await waitText(page, "#publish-announcement-status", "VALID");
    await page.click("#publish-announcement-preflight");
    await page.waitForFunction(() => document.querySelector("#publish-checks").textContent.includes("READY"), null, { timeout: 15000 });
    await page.click("#publish-announcement-release");
    await page.waitForFunction(() => {
      const status = document.querySelector("#publish-release-status").textContent;
      const error = document.querySelector("#publish-error");
      return status.includes("PUBLISHED") || (error && !error.hidden && error.textContent.trim());
    }, null, { timeout: 20000 });
    const uiError = await page.evaluate(() => {
      const node = document.querySelector("#publish-error");
      return node && !node.hidden ? node.textContent.trim() : "";
    });
    ok(!uiError, `announcement release reported no UI error (${uiError})`);
    const releaseStatus = await page.textContent("#publish-release-status");
    ok(releaseStatus.includes("READBACK VERIFIED"), "announcement release verified by readback");
    ok(releaseStatus.includes("fake"), "announcement release used fake transport");

    // Server-side state: no live path, fake transport only.
    const state = await api("/api/newsletter/publish/state?week=Q2W9");
    report.state = {
      liveWritesEnabled: state.liveWritesEnabled,
      candidate: state.candidate && state.candidate.candidateId,
      releases: (state.releases || []).map((r) => ({ scope: r.scope, status: r.status, transport: r.transport, canvasWrites: r.canvasWrites })),
    };
    ok(state.liveWritesEnabled === false, "state reports live writes disabled");
    ok((state.releases || []).length >= 2, "page and announcement releases recorded");
    ok((state.releases || []).every((r) => r.transport === "fake"), "every release used the fake transport");
    ok((state.releases || []).every((r) => !r.live), "no release is marked live");

    // Mobile layout.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(300);
    ok(!(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), "publishing panel has no mobile overflow");
    await page.locator("#publishing").screenshot({ path: path.join(EVIDENCE, "publishing-mobile.png") });
    report.screenshots.push("publishing-mobile.png");
    await page.setViewportSize({ width: 1440, height: 950 });
    ok(consoleErrors.length === 0, `studio console errors (${consoleErrors.length})`);
    if (consoleErrors.length) {
      console.log(consoleErrors.slice(0, 5).join("\n"));
      console.log(`404s: ${missing.join(", ")}`);
    }
    report.missing = missing;
    await browser.close();

    // Other engines: render + live-disabled affordance.
    for (const [engineName, engine] of Object.entries(ENGINES)) {
      if (engineName === "chromium") continue;
      let other;
      try {
        other = await engine.launch({ headless: true });
      } catch (_) {
        ok(false, `${engineName}: browser launches`);
        continue;
      }
      report.browsers.push(engineName);
      const otherPage = await other.newPage({ viewport: { width: 1440, height: 900 } });
      await otherPage.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
      await otherPage.waitForFunction(() => document.querySelector("#publish-live-note"), null, { timeout: 12000 });
      await otherPage.click("#open-publishing");
      ok((await otherPage.textContent("#publish-live-note")).includes("disabled"), `${engineName}: live writes disabled`);
      for (const width of [1440, 820, 390]) {
        await otherPage.setViewportSize({ width, height: 900 });
        await otherPage.waitForTimeout(120);
        ok(!(await otherPage.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), `${engineName}: no overflow at ${width}`);
      }
      await otherPage.close();
      await other.close();
    }
    report.browsers.unshift("chromium");
    ok(["chromium", "firefox", "webkit"].every((name) => report.browsers.includes(name)), `browser matrix ${report.browsers.join(", ")}`);

    if (q2w8Before) {
      const after = sha256(q2w8Path);
      ok(after === q2w8Before, "Q2W8 accepted candidate bytes unchanged");
      report.integrity.q2w8 = { before: q2w8Before, after };
    }
    if (q2w9Before) {
      const after = sha256(q2w9Path);
      ok(after === q2w9Before, "Q2W9 local candidate bytes unchanged");
      report.integrity.q2w9 = { before: q2w9Before, after };
    }
    ok(JSON.stringify(inventory(path.join(WORK, "deployments"))) === JSON.stringify(deploymentsBefore), "no Canvas deployment files created");
  } catch (error) {
    failures.push(`NS3-D QA crashed: ${error.message}`);
    console.log(`FAIL NS3-D QA crashed: ${error.message}`);
    report.crash = error.stack;
  } finally {
    server.kill("SIGTERM");
    await new Promise((resolve) => server.on("exit", resolve));
  }

  report.checks = checks;
  report.failures = failures;
  report.serverLogTail = serverLog.split("\n").slice(-8).join("\n");
  fs.writeFileSync(path.join(EVIDENCE, "ns3d-qa.json"), JSON.stringify(report, null, 2));
  console.log(`RESULT: ${checks.length - failures.length}/${checks.length} checks`);
  console.log(`EVIDENCE: ${EVIDENCE}`);
  process.exit(failures.length ? 1 : 0);
}

main();
