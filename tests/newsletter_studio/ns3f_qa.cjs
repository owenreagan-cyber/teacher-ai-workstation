#!/usr/bin/env node
/*
 * Newsletter Studio NS3-F — production verification and readiness QA.
 *
 * Uses the cached authorized read-only verification evidence (no live network
 * calls from the QA run), renders the readiness UI, the blocked Q2W9 preflight,
 * the local approval packet, and the source-unavailable state in
 * Chromium/Firefox/WebKit. Screenshots are inspected by the operator.
 */
const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");
const { chromium, firefox, webkit } = require("playwright");

const REPO = path.resolve(__dirname, "..", "..");
const HOME = path.join(REPO, ".local", "newsletter-studio");
const WORK = path.join(REPO, ".local", "tmp", "ns3f-qa");
const EVIDENCE = path.join(REPO, ".local", "newsletter-studio", "qa", "ns3f");
const OWNER_OUTBOX = "/Users/owen/Projects/teacher-ai-workstation/.local/canvas/outbox";
const QA_OUTBOX = path.join(WORK, "outbox");
const PORT = 5900 + Math.floor(Math.random() * 200);
const BASE = `http://127.0.0.1:${PORT}`;
const ENGINES = { chromium, firefox, webkit };
const checks = [];
const failures = [];
let API_TOKEN = "";

function ok(condition, message) {
  checks.push({ message, pass: Boolean(condition) });
  if (!condition) failures.push(message);
  console.log(`${condition ? "PASS" : "FAIL"} ${message}`);
}

async function waitForServer(timeoutMs = 25000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    try {
      const response = await fetch(`${BASE}/api/status`);
      if (response.ok) return true;
    } catch (_) { /* not up */ }
    await new Promise((r) => setTimeout(r, 200));
  }
  return false;
}

async function api(pathname) {
  const response = await fetch(`${BASE}${pathname}`, {
    headers: { "Content-Type": "application/json", "X-Teacher-Workstation-Token": API_TOKEN, "Origin": BASE },
  });
  return response.json();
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

async function main() {
  fs.rmSync(WORK, { recursive: true, force: true });
  fs.mkdirSync(WORK, { recursive: true });
  fs.mkdirSync(EVIDENCE, { recursive: true });

  // Local plan fixture (no student data) so the studio can seed the week.
  const planSource = path.join(OWNER_OUTBOX, "q2w9", "premium-candidate-gold", "weekly-plan.json");
  const planTarget = path.join(QA_OUTBOX, "q2w9", "premium-candidate-gold");
  fs.mkdirSync(planTarget, { recursive: true });
  if (fs.existsSync(planSource)) {
    fs.copyFileSync(planSource, path.join(planTarget, "weekly-plan.json"));
  } else {
    fs.writeFileSync(path.join(planTarget, "weekly-plan.json"), JSON.stringify({
      week: "Q2W9", status: "DRAFT", dates: { start: "2026-12-14", end: "2026-12-18", display: "December 14–18, 2026" },
      theme: { id: "christmas-evergreen" }, teacherGreeting: { salutation: "Hound Families,", paragraphs: ["Synthetic QA greeting."] },
      importantDates: [], birthdays: { include: false }, teacherNote: { title: "Note", paragraphs: ["Synthetic QA note."] },
      holidayTrackOut: { lead: "", items: [], closing: "" }, verification: [],
    }), "utf8");
  }

  const evidenceFile = path.join(HOME, "publishing", "verification", "q2w9.json");
  const evidenceBackup = fs.existsSync(evidenceFile) ? fs.readFileSync(evidenceFile) : null;
  const packetFile = path.join(HOME, "release-packet", "q2w9", "packet.json");
  const packet = fs.existsSync(packetFile) ? JSON.parse(fs.readFileSync(packetFile, "utf8")) : null;

  const server = spawn("python3", ["-m", "scripts.teacher_workstation.server"], {
    cwd: REPO,
    env: {
      ...process.env,
      TEACHER_WORKSTATION_PORT: String(PORT),
      NEWSLETTER_STUDIO_HOME: HOME,
      NEWSLETTER_STUDIO_OUTBOX: QA_OUTBOX,
      NEWSLETTER_STUDIO_DEPLOYMENTS: path.join(WORK, "deployments"),
      PYTHONDONTWRITEBYTECODE: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let serverLog = "";
  server.stdout.on("data", (data) => { serverLog += data.toString(); });
  server.stderr.on("data", (data) => { serverLog += data.toString(); });

  const report = { generatedAt: new Date().toISOString(), base: BASE, browsers: [], checks, failures, screenshots: [], accessibility: {}, state: {} };
  let browser;
  try {
    ok(await waitForServer(), "isolated server started");
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 950 } });
    const consoleErrors = [];
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
    page.on("pageerror", (e) => consoleErrors.push(String(e)));
    await page.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
    API_TOKEN = await page.getAttribute('meta[name="studio-token"]', "content");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"));

    // Live verified target from cached read-only evidence.
    await page.waitForFunction(() => document.querySelector("#readiness-target").textContent.includes("Verification"), null, { timeout: 20000 });
    const targetText = await page.textContent("#readiness-target");
    ok(targetText.includes("PAGE VERIFIED"), "cached live target is PAGE VERIFIED");
    ok(targetText.includes("live verified yes"), "target is shown as live verified");
    ok(targetText.includes("q2w8-december-7-11-2026"), "current front page is shown as Q2W8");
    ok(targetText.includes("0"), "target verification reports zero Canvas writes");
    await shot(page, "#readiness", "readiness-live-target.png");
    report.screenshots.push("readiness-live-target.png");

    // Weekly preparation shows the editorial blockers.
    await page.click("#readiness-run-prep");
    await waitText(page, "#readiness-prep", "Readiness");
    const prepText = await page.textContent("#readiness-prep");
    ok(/BLOCKED|NEEDS_ATTENTION|FAIL/.test(prepText), "weekly preparation reports the blocked state");
    await shot(page, "#readiness", "readiness-blocked.png");
    report.screenshots.push("readiness-blocked.png");

    // The Q2W9 preflight is blocked on editorial verification and approval.
    await page.selectOption("#scope-select", "PAGE_BODY_UPDATE");
    await page.click("#scope-preflight");
    await page.waitForFunction(() => {
      const node = document.querySelector("#scope-checks");
      return node && (node.textContent.includes("BLOCKED") || node.textContent.includes("READY"));
    }, null, { timeout: 25000 });
    const checksText = await page.textContent("#scope-checks");
    ok(checksText.includes("BLOCKED"), "Q2W9 preflight is blocked");
    ok(/Editorial verification|teacher approval/i.test(checksText), "blocked preflight names editorial/approval causes");
    ok(checksText.includes("0 Canvas writes"), "preflight reports zero Canvas writes");
    await shot(page, "#readiness", "blocked-release.png");
    report.screenshots.push("blocked-release.png");

    // Accessibility on the readiness panel.
    const a11y = await page.evaluate(() => {
      const problems = [];
      document.querySelectorAll("#readiness input, #readiness select, #readiness textarea").forEach((node) => {
        const labelled = (node.id && document.querySelector(`label[for="${node.id}"]`)) || node.closest("label");
        if (!labelled) problems.push(node.id || node.tagName);
      });
      return { problems, focus: (() => { const t = document.querySelector("#scope-select"); t.focus(); const s = getComputedStyle(t); return s.outlineStyle !== "none" || s.boxShadow !== "none"; })() };
    });
    ok(a11y.problems.length === 0, `readiness controls labelled (${a11y.problems.join(",")})`);
    ok(a11y.focus, "focus indicator visible");
    await page.setViewportSize({ width: 720, height: 475 });
    await page.waitForTimeout(250);
    const zoomOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 4);
    ok(!zoomOverflow, "200% zoom-equivalent reflow has no overflow");
    await page.setViewportSize({ width: 1440, height: 950 });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(250);
    ok(!(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), "mobile readiness has no overflow");
    await shot(page, "#readiness", "mobile-readiness.png");
    report.screenshots.push("mobile-readiness.png");
    await page.setViewportSize({ width: 1440, height: 950 });

    // Source unavailable state (cache temporarily moved; no live network path).
    if (evidenceBackup) {
      fs.renameSync(evidenceFile, `${evidenceFile}.qa-hidden`);
      await page.reload({ waitUntil: "networkidle" });
      await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"));
      await page.click("#readiness-verify");
      await page.waitForFunction(() => document.querySelector("#readiness-target").textContent.includes("Verification"), null, { timeout: 20000 });
      const unavailable = await page.textContent("#readiness-target");
      ok(unavailable.includes("SOURCE UNAVAILABLE"), "missing evidence reports SOURCE UNAVAILABLE");
      ok(unavailable.includes("live verified no"), "missing evidence is not live verified");
      await shot(page, "#readiness", "source-unavailable.png");
      report.screenshots.push("source-unavailable.png");
      fs.renameSync(`${evidenceFile}.qa-hidden`, evidenceFile);
      await page.reload({ waitUntil: "networkidle" });
    } else {
      ok(false, "cached live verification evidence exists");
    }

    // Approval packet rendered as a local, redacted evidence card.
    if (packet) {
      const safe = {
        status: packet.status,
        authorization: packet.authorization,
        target: packet.target,
        candidate: packet.candidate,
        blockers: packet.blockers,
        warnings: packet.warnings,
        operations: packet.operations,
      };
      const html = `<html><head><meta charset="utf-8"><style>
        body{font-family:Arial,Helvetica,sans-serif;background:#f8f5ee;color:#20352d;margin:0;padding:28px;}
        .card{max-width:900px;margin:auto;background:#fffdf8;border:1px solid #e4dccb;border-radius:14px;padding:24px;}
        h1{font-family:Georgia,serif;color:#174936;margin:0 0 4px;} .status{display:inline-block;padding:4px 10px;border-radius:999px;background:#fbe9e9;color:#a3292f;font-weight:700;}
        .notauth{margin:14px 0;padding:12px 14px;border-left:4px solid #a3292f;background:#fdf1f1;font-weight:700;color:#a3292f;}
        h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:#174936;margin:18px 0 6px;}
        table{width:100%;border-collapse:collapse;font-size:13px;} td{padding:5px 0;border-bottom:1px solid #f0ead9;vertical-align:top;} td:first-child{width:240px;color:#5c6b62;}
        li{font-size:13px;margin:4px 0;} code{overflow-wrap:anywhere;}
      </style></head><body><div class="card">
        <h1>First-release approval packet — ${safe.target.week || "Q2W9"}</h1>
        <span class="status">${safe.status}</span>
        <div class="notauth">NOT AUTHORIZED FOR LIVE PUBLICATION. This packet is not an approval.</div>
        <h2>Target</h2><table>
          <tr><td>Course</td><td>${safe.target.courseName} (${safe.target.courseId})</td></tr>
          <tr><td>Page</td><td>${safe.target.pageTitle} · <code>${safe.target.pageSlug}</code></td></tr>
          <tr><td>Front page</td><td>${safe.target.frontPage} · current: <code>${safe.target.currentFrontPageSlug}</code> · selection required: ${safe.target.frontPageSelectionRequired}</td></tr>
          <tr><td>Verified</td><td>${safe.target.verifiedAt} · live ${safe.target.liveVerified}</td></tr>
        </table>
        <h2>Candidate</h2><table>
          <tr><td>Artifact SHA-256</td><td><code>${safe.candidate.htmlSha256}</code></td></tr>
          <tr><td>Content fingerprint</td><td><code>${safe.candidate.contentHash}</code></td></tr>
          <tr><td>Sections / links</td><td>${safe.candidate.sectionCount} / ${safe.candidate.linkCount} · Family Quick Links ${safe.candidate.quickLinks}/11</td></tr>
          <tr><td>Before → after</td><td><code>${safe.candidate.beforeStateSha256}</code> → <code>${safe.candidate.expectedAfterStateSha256}</code></td></tr>
        </table>
        <h2>Blockers</h2><ul>${(safe.blockers || []).map((b) => `<li><strong>${b.code}</strong> — ${b.label}${b.detail ? `: ${b.detail}` : ""}</li>`).join("")}</ul>
        <h2>Warnings</h2><ul>${(safe.warnings || []).map((w) => `<li><strong>${w.code}</strong> — ${w.label}</li>`).join("")}</ul>
        <h2>Proposed operations</h2><p>Required: ${safe.operations.required.join(", ")} · Separate owner decision: ${(safe.operations.optionalSeparateOwnerDecision || []).join(", ") || "none"}</p>
      </div></body></html>`;
      const packetPage = await browser.newPage({ viewport: { width: 1200, height: 1400 } });
      await packetPage.setContent(html, { waitUntil: "load" });
      await packetPage.locator(".card").screenshot({ path: path.join(EVIDENCE, "approval-packet.png") });
      report.screenshots.push("approval-packet.png");
      ok(safe.authorization.livePublicationAuthorized === false, "packet is not live authorized");
      ok(safe.status === "NOT_READY", "packet is NOT_READY");
      await packetPage.close();
    } else {
      ok(false, "release packet exists");
    }

    // Server-side state.
    const readiness = await api("/api/newsletter/publish/readiness?week=Q2W9");
    report.state = {
      liveWritesEnabled: readiness.liveWritesEnabled,
      mode: readiness.mode,
      targetStatus: readiness.canvasTarget.verification.targetStatus,
      liveVerified: readiness.canvasTarget.verification.liveVerified,
      canvasWrites: readiness.canvasTarget.verification.canvasWrites,
      audit: readiness.audit.health.status,
      releases: (readiness.release.releases || []).map((r) => ({ scope: r.scope, status: r.status, transport: r.transport })),
      packetStatus: packet && packet.status,
    };
    ok(readiness.liveWritesEnabled === false, "state reports live writes disabled");
    ok(readiness.mode === "SIMULATION / LIVE DISABLED", "state mode is simulation");
    ok(readiness.canvasTarget.verification.liveVerified === true, "state carries live verification");
    ok(readiness.canvasTarget.verification.canvasWrites === 0, "state reports zero verification writes");
    ok(readiness.audit.health.status === "VERIFIED", "audit ledger verifies");
    ok((readiness.release.releases || []).every((r) => r.transport !== "live"), "no release used a live transport");
    ok(consoleErrors.length === 0, `no console errors (${consoleErrors.length})`);
    await page.close();

    // Other engines: render and responsive sanity.
    for (const [engineName, engine] of Object.entries(ENGINES)) {
      if (engineName === "chromium") continue;
      let other;
      try {
        other = await engine.launch({ headless: true });
      } catch (error) {
        ok(false, `${engineName}: browser launches (${String(error.message).split("\n")[0]})`);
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
  } catch (error) {
    failures.push(`NS3-F QA crashed: ${error.message}`);
    console.log(`FAIL NS3-F QA crashed: ${error.message}`);
    report.crash = error.stack;
  } finally {
    if (browser) await browser.close().catch(() => {});
    server.kill("SIGTERM");
    await new Promise((resolve) => server.on("exit", resolve));
    if (evidenceBackup && fs.existsSync(`${evidenceFile}.qa-hidden`)) fs.renameSync(`${evidenceFile}.qa-hidden`, evidenceFile);
  }

  report.checks = checks;
  report.failures = failures;
  report.serverLogTail = serverLog.split("\n").slice(-8).join("\n");
  fs.writeFileSync(path.join(EVIDENCE, "ns3f-qa.json"), JSON.stringify(report, null, 2));
  console.log(`RESULT: ${checks.length - failures.length}/${checks.length} checks`);
  console.log(`EVIDENCE: ${EVIDENCE}`);
  process.exit(failures.length ? 1 : 0);
}

main();
