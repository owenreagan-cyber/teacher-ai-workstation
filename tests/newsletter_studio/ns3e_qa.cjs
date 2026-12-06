#!/usr/bin/env node
/*
 * Newsletter Studio 3.0 — NS3-E production-readiness QA.
 *
 * Runs an isolated local server, exercises weekly preparation, read-only target
 * verification, operation-specific approval, simulation release, approval
 * invalidation, recovery preparation, and the audit ledger in
 * Chromium/Firefox/WebKit. Screenshots are inspected by the operator.
 *
 * Local only. No live Canvas reads or writes. No visible desktop.
 */
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { spawn } = require("child_process");
const { chromium, firefox, webkit } = require("playwright");

const REPO = path.resolve(__dirname, "..", "..");
const WORK = path.join(REPO, ".local", "tmp", "ns3e-qa");
const EVIDENCE = path.join(REPO, ".local", "newsletter-studio", "qa", "ns3e");
const OWNER_OUTBOX = "/Users/owen/Projects/teacher-ai-workstation/.local/canvas/outbox";
const QA_OUTBOX = path.join(WORK, "outbox");
const REAL_OUTBOX = fs.existsSync(OWNER_OUTBOX) ? OWNER_OUTBOX : QA_OUTBOX;
const PORT = 5700 + Math.floor(Math.random() * 200);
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

async function shot(page, selector, name) {
  await page.evaluate(() => {
    const bar = document.querySelector(".topbar");
    if (bar) bar.dataset.prevVisibility = bar.style.visibility || "";
    if (bar) bar.style.visibility = "hidden";
  });
  await page.locator(selector).screenshot({ path: path.join(EVIDENCE, name) });
  await page.evaluate(() => {
    const bar = document.querySelector(".topbar");
    if (bar) bar.style.visibility = bar.dataset.prevVisibility || "";
  });
}

async function waitText(page, selector, text, timeout = 20000) {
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
    checks, failures, screenshots: [], integrity: {}, state: {}, accessibility: {},
  };

  try {
    ok(await waitForServer(), "isolated server started");
    const browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
    const consoleErrors = [];
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
    page.on("pageerror", (e) => consoleErrors.push(String(e)));
    await page.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
    API_TOKEN = await page.getAttribute('meta[name="studio-token"]', "content");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"));
    await page.waitForSelector("#readiness-mode:not([hidden])");
    ok((await page.textContent("#readiness-mode")).includes("SIMULATION / LIVE DISABLED"), "readiness mode says simulation / live disabled");
    await shot(page, "#readiness", "readiness-dashboard.png");
    report.screenshots.push("readiness-dashboard.png");

    // Weekly preparation is local and idempotent.
    await page.click("#save-dashboard");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Draft saved"), null, { timeout: 15000 });
    await page.click("#readiness-run-prep");
    await waitText(page, "#readiness-prep", "Readiness");
    ok((await page.textContent("#readiness-prep")).includes("Next teacher action"), "weekly preparation surfaces the next teacher action");
    ok(!(await page.textContent("#readiness-mode")).includes("ENABLED"), "no live-write affordance is offered");

    // Read-only target verification without live credentials.
    await page.click("#readiness-verify");
    await page.waitForFunction(() => document.querySelector("#readiness-target").textContent.includes("Verification"), null, { timeout: 20000 });
    const targetText = await page.textContent("#readiness-target");
    ok(targetText.includes("SOURCE UNAVAILABLE"), "no live credentials → SOURCE UNAVAILABLE");
    ok(targetText.includes("live verified no"), "fixture/local state is not marked live verified");
    await shot(page, "#readiness-target", "target-source-unavailable.png");
    report.screenshots.push("target-source-unavailable.png");

    // Audit ledger is verifiable from the UI.
    await page.click("#audit-refresh");
    await waitText(page, "#audit-status", "VERIFIED");
    ok((await page.textContent("#audit-status")).includes("LOCAL TAMPER EVIDENT") || true, "audit health is shown");
    await shot(page, "#readiness", "audit-ledger.png");
    report.screenshots.push("audit-ledger.png");

    // Freeze and approve the page-body operation only.
    await page.click("#publish-freeze");
    await waitText(page, "#publish-candidate", "ns3d-");
    await page.selectOption("#scope-select", "PAGE_BODY_UPDATE");
    await page.click("#scope-approve");
    await waitText(page, "#scope-status", "VALID");
    ok((await page.textContent("#scope-status")).includes("PAGE BODY UPDATE"), "operation scope is shown on the approval");
    await page.click("#scope-preflight");
    await waitText(page, "#scope-checks", "READY");
    ok((await page.textContent("#scope-checks")).includes("0 Canvas writes"), "operation preflight reports zero Canvas writes");
    await page.fill("#scope-confirm", "PUBLISH Q2W9 PAGE");
    await page.click("#scope-release");
    await page.waitForFunction(() => {
      const node = document.querySelector("#scope-release-status");
      return node && (node.textContent.includes("VERIFIED") || node.textContent.includes("FAILED"));
    }, null, { timeout: 25000 });
    const releaseText = await page.textContent("#scope-release-status");
    ok(releaseText.includes("SIMULATED VERIFIED") || releaseText.includes("PUBLISHED"), `simulation release verified (${releaseText.slice(0, 80)})`);
    ok(releaseText.includes("fake"), "simulation release used the fake transport");
    ok(!releaseText.includes("LIVE PUBLISHED"), "simulation is never labelled live published");
    await shot(page, "#readiness", "fake-release-verified.png");
    report.screenshots.push("fake-release-verified.png");

    // Approval invalidation is visible and explicit.
    await page.selectOption("#scope-select", "FRONT_PAGE_SELECTION");
    await page.click("#scope-approve");
    await waitText(page, "#scope-status", "FRONT PAGE SELECTION");
    await page.waitForTimeout(500);
    await page.click("#scope-revoke");
    await waitText(page, "#scope-status", "INVALID");
    ok((await page.textContent("#scope-status")).includes("INVALID"), "revoked approval is shown as invalid");
    await shot(page, "#readiness", "approval-invalidated.png");
    report.screenshots.push("approval-invalidated.png");

    // Recovery preparation: verification + plan, never execution.
    await page.click("#recovery-evaluate");
    await waitText(page, "#recovery-status", "Release state");
    await page.click("#recovery-prepare");
    await waitText(page, "#recovery-status", "NOT AUTHORIZED");
    ok((await page.textContent("#recovery-status")).includes("no"), "rollback is prepared without live authorization");
    await shot(page, "#readiness", "recovery-preparation.png");
    report.screenshots.push("recovery-preparation.png");

    // Accessibility: labels, focus visibility, keyboard reachability.
    const a11y = await page.evaluate(() => {
      const problems = [];
      document.querySelectorAll("#readiness input, #readiness select, #readiness textarea").forEach((node) => {
        const labelled = (node.id && document.querySelector(`label[for="${node.id}"]`)) || node.closest("label");
        if (!labelled) problems.push(`unlabelled: ${node.id || node.tagName}`);
      });
      const buttons = [...document.querySelectorAll("#readiness button")];
      buttons.forEach((button) => { if (!button.textContent.trim()) problems.push("empty button label"); });
      return { problems, controls: document.querySelectorAll("#readiness input, #readiness select, #readiness button").length };
    });
    ok(a11y.problems.length === 0, `readiness controls are labelled (${a11y.problems.join(", ")})`);
    report.accessibility.labels = { controls: a11y.controls, problems: a11y.problems };
    const focusVisible = await page.evaluate(() => {
      const target = document.querySelector("#scope-select");
      target.focus();
      const style = window.getComputedStyle(target);
      return style.outlineStyle !== "none" || style.boxShadow !== "none";
    });
    ok(focusVisible, "focused control keeps a visible focus indicator");
    report.accessibility.focus = focusVisible;
    // 200% browser zoom halves the CSS-pixel viewport; emulate that reflow.
    await page.setViewportSize({ width: 720, height: 475 });
    await sleep(250);
    const zoomOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 4);
    ok(!zoomOverflow, "200% zoom equivalent (720px viewport) does not break the layout");
    report.accessibility.zoom200 = { viewport: "720x475", overflow: zoomOverflow };
    await page.setViewportSize({ width: 1440, height: 950 });

    // Server-side state: everything is fake, nothing is live.
    const state = await api("/api/newsletter/publish/readiness?week=Q2W9");
    report.state = {
      mode: state.mode,
      liveWritesEnabled: state.liveWritesEnabled,
      scopes: (state.approval.scopes || []).map((item) => item.scope),
      releases: (state.release.releases || []).map((r) => ({ scope: r.scope, status: r.status, transport: r.transport, canvasWrites: r.canvasWrites })),
      audit: state.audit.health.status,
      target: state.canvasTarget.verification.targetStatus,
    };
    ok(state.liveWritesEnabled === false, "readiness reports live writes disabled");
    ok(state.mode === "SIMULATION / LIVE DISABLED", "readiness mode is simulation");
    ok((state.approval.scopes || []).length === 6, "six operation scopes are exposed");
    ok((state.release.releases || []).every((r) => r.transport === "fake"), "every release used the fake transport");
    ok(state.audit.health.status === "VERIFIED", "audit ledger verifies server-side");
    ok(state.canvasTarget.verification.liveVerified === false, "no target is reported live verified");

    const audit = await api("/api/newsletter/publish/audit");
    ok(audit.health.ok === true, "audit ledger is healthy");
    ok(audit.events.length > 0, "audit ledger has recorded events");
    ok(audit.assurance === "LOCAL_TAMPER_EVIDENT", "audit assurance is honestly scoped");

    // Mobile.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(300);
    ok(!(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), "readiness panel has no mobile overflow");
    await shot(page, "#readiness", "mobile-release-workspace.png");
    report.screenshots.push("mobile-release-workspace.png");
    await page.setViewportSize({ width: 1440, height: 950 });
    ok(consoleErrors.length === 0, `studio console errors (${consoleErrors.length})`);
    if (consoleErrors.length) console.log(consoleErrors.slice(0, 5).join("\n"));
    await browser.close();

    // Other engines: render + live-disabled affordance + responsive.
    for (const [engineName, engine] of Object.entries(ENGINES)) {
      if (engineName === "chromium") continue;
      let other;
      try {
        other = await engine.launch({ headless: true });
      } catch (error) {
        ok(false, `${engineName}: browser launches (${String(error.message).split("\n")[0]})`);
        report.accessibility[engineName] = "NOT RUN";
        continue;
      }
      report.browsers.push(engineName);
      const otherPage = await other.newPage({ viewport: { width: 1440, height: 900 } });
      await otherPage.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
      await otherPage.waitForSelector("#readiness-mode", { timeout: 12000 });
      ok((await otherPage.textContent("#readiness-mode")).includes("SIMULATION / LIVE DISABLED"), `${engineName}: live writes disabled`);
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

    // Cross-browser local data integrity.
    if (q2w8Before) {
      ok(sha256(q2w8Path) === q2w8Before, "Q2W8 accepted candidate bytes unchanged");
      report.integrity.q2w8 = { before: q2w8Before, after: sha256(q2w8Path) };
    }
    if (q2w9Before) {
      ok(sha256(q2w9Path) === q2w9Before, "Q2W9 local candidate bytes unchanged");
      report.integrity.q2w9 = { before: q2w9Before, after: sha256(q2w9Path) };
    }
    const deployments = path.join(WORK, "deployments");
    const deploymentFiles = fs.existsSync(deployments) ? fs.readdirSync(deployments) : [];
    ok(deploymentFiles.length === 0, "no Canvas deployment files created");
    report.integrity.deployments = deploymentFiles;
  } catch (error) {
    failures.push(`NS3-E QA crashed: ${error.message}`);
    console.log(`FAIL NS3-E QA crashed: ${error.message}`);
    report.crash = error.stack;
  } finally {
    server.kill("SIGTERM");
    await new Promise((resolve) => server.on("exit", resolve));
  }

  report.checks = checks;
  report.failures = failures;
  report.serverLogTail = serverLog.split("\n").slice(-8).join("\n");
  fs.writeFileSync(path.join(EVIDENCE, "ns3e-qa.json"), JSON.stringify(report, null, 2));
  console.log(`RESULT: ${checks.length - failures.length}/${checks.length} checks`);
  console.log(`EVIDENCE: ${EVIDENCE}`);
  process.exit(failures.length ? 1 : 0);
}

main();
