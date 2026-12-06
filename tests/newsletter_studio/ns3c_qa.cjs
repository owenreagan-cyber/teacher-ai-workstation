#!/usr/bin/env node
/*
 * Newsletter Studio 3.0 — NS3-C weekly workflow and print QA.
 *
 * Runs an isolated local server, exercises the preparation dashboard and
 * verification center, captures screenshots, certifies actual PDFs for
 * typical and stress fixtures, measures preview latency, and checks
 * Chromium/Firefox/WebKit and accessibility affordances.
 *
 * Local only. No Canvas reads or writes. No visible desktop.
 */
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { spawn, spawnSync } = require("child_process");
const { chromium, firefox, webkit } = require("playwright");

const REPO = path.resolve(__dirname, "..", "..");
const WORK = path.join(REPO, ".local", "tmp", "ns3c-qa");
const EVIDENCE = path.join(REPO, ".local", "newsletter-studio", "qa", "ns3c");
const REAL_OUTBOX = path.join(REPO, ".local", "canvas", "outbox");
const PORT = 5300 + Math.floor(Math.random() * 200);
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

async function freezeChrome(page) {
  await page.addStyleTag({ content: ".topbar,.rail,.side{position:static!important}" });
}

async function unfreezeChrome(page) {
  await page.evaluate(() => {
    document.querySelectorAll("style").forEach((node) => {
      if (node.textContent.includes("position:static!important")) node.remove();
    });
  });
}

function sha256(pathname) {
  return crypto.createHash("sha256").update(fs.readFileSync(pathname)).digest("hex");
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

function payloadFromState(state) {
  const d = state.draft;
  return {
    theme: { id: d.theme.customId || d.theme.id, overrides: d.theme.overrides || null },
    layout: d.layout || "classic-editorial",
    design: d.design || {},
    teacherGreeting: d.teacherGreeting,
    importantDates: d.importantDates,
    birthdays: { include: d.birthdays.include !== false },
    teacherNote: d.teacherNote,
    holidayTrackOut: d.holidayTrackOut,
  };
}

async function waitPreview(page, previousDone, timeout = 12000) {
  await page.waitForFunction((prev) => (window.__studioPreviewDone || 0) > prev, previousDone, { timeout });
  return page.evaluate(() => window.__studioLastTiming);
}

const RENDER_AUDIT = () => {
  const parse = (value) => {
    const match = String(value || "").match(/rgba?\(([^)]+)\)/);
    if (!match) return null;
    const parts = match[1].split(",").map(Number);
    return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
  };
  const lum = (c) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const bg = (el) => {
    let node = el;
    while (node) {
      const color = parse(getComputedStyle(node).backgroundColor);
      if (color && color.a >= 0.99) return color;
      node = node.parentElement;
    }
    return { r: 255, g: 255, b: 255 };
  };
  const hidden = (el) => el.closest('[aria-hidden="true"]') || getComputedStyle(el).display === "none" || getComputedStyle(el).visibility === "hidden";
  const sections = [...document.querySelectorAll("[data-hn-section]")].map((section) => {
    const rect = section.getBoundingClientRect();
    return { id: section.getAttribute("data-hn-section"), left: Math.round(rect.left), right: Math.round(rect.right) };
  });
  const overflow = sections.filter((s) => s.left < -1 || s.right > window.innerWidth + 1);
  const headings = [...document.querySelectorAll("h1,h2,h3,h4,h5,h6")].map((h) => Number(h.tagName.slice(1)));
  const skipped = headings.filter((level, index) => index > 0 && level - headings[index - 1] > 1);
  const contrast = [];
  [...document.querySelectorAll("p,span,strong,em,li,div,a,h1,h2,h3,h4")].forEach((node) => {
    if (hidden(node)) return;
    const direct = [...node.childNodes].filter((n) => n.nodeType === Node.TEXT_NODE).map((n) => n.textContent.trim()).join(" ").trim();
    if (!direct) return;
    const style = getComputedStyle(node);
    const fg = parse(style.color);
    if (!fg) return;
    const size = parseFloat(style.fontSize || "16");
    const bold = Number(style.fontWeight || 400) >= 700;
    const required = size >= 24 || (size >= 18.66 && bold) ? 3 : 4.5;
    const value = ratio(fg, bg(node));
    if (value + 0.01 < required) contrast.push({ text: direct.slice(0, 40), ratio: Math.round(value * 100) / 100 });
  });
  return {
    documentOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
    overflow,
    sectionCount: sections.length,
    h1: headings.filter((level) => level === 1).length,
    skipped,
    contrast: contrast.slice(0, 12),
    quickLinks: document.querySelectorAll('[data-hn-section="family-quick-links"] a').length,
    text: document.body.textContent.replace(/\s+/g, " ").trim(),
  };
};

async function auditRendered(page, label) {
  const result = {};
  for (const viewport of [
    { name: "desktop", width: 1440, height: 900 },
    { name: "tablet", width: 820, height: 1180 },
    { name: "mobile", width: 390, height: 844 },
    { name: "zoom-200", width: 640, height: 900 },
  ]) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.waitForTimeout(60);
    const audit = await page.evaluate(RENDER_AUDIT);
    result[viewport.name] = audit;
    ok(!audit.documentOverflow, `${label} ${viewport.name}: no overflow`);
    ok(audit.overflow.length === 0, `${label} ${viewport.name}: no clipped sections`);
    ok(audit.contrast.length === 0, `${label} ${viewport.name}: AA contrast`);
  }
  const desktop = result.desktop;
  ok(desktop.h1 === 1, `${label}: one h1`);
  ok(desktop.skipped.length === 0, `${label}: heading order`);
  ok(desktop.quickLinks === 11, `${label}: 11 family links`);
  for (const phrase of ["Behavior Tracker", "Water Bottles", "Carpool Reminders", "Important Dates", "4th Grade Happenings", "Think sharp"]) {
    ok(desktop.text.includes(phrase), `${label}: preserves ${phrase}`);
  }
  return result;
}

async function studioAccessibility(page) {
  await page.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
  await page.waitForFunction(() => document.querySelector("#dashboard-grid") && document.querySelector("#dashboard-grid").textContent.includes("Q2W9"));
  await page.emulateMedia({ reducedMotion: "reduce" });
  const reduced = await page.evaluate(() => {
    const node = document.querySelector(".btn");
    return getComputedStyle(node).transitionDuration;
  });
  ok(parseFloat(reduced) <= 0.0011, `studio: reduced motion honored (${reduced})`);
  await page.evaluate(() => {
    window.scrollTo(0, 0);
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  });
  await page.keyboard.press("Tab");
  const first = await page.evaluate(() => ({ tag: document.activeElement.tagName, text: (document.activeElement.textContent || "").trim(), outline: getComputedStyle(document.activeElement).outlineStyle }));
  ok(first.tag === "A" && first.text.includes("Skip"), "studio: first Tab reaches skip link");
  ok(first.outline !== "none", "studio: visible keyboard focus");
  const a11y = await page.evaluate(() => {
    const parse = (value) => { const m = String(value || "").match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(",").map(Number); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
    const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
    const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
    const bg = (el) => { let n = el; while (n) { const c = parse(getComputedStyle(n).backgroundColor); if (c && c.a >= 0.99) return c; n = n.parentElement; } return { r: 255, g: 255, b: 255 }; };
    const controls = [...document.querySelectorAll("input,select,textarea,button")];
    const unlabeled = controls.filter((c) => {
      if (c.type === "checkbox" || c.type === "color" || c.type === "date") return !c.closest("label") && !c.getAttribute("aria-label");
      return !(c.id && document.querySelector(`label[for="${c.id}"]`)) && !c.closest("label") && !c.getAttribute("aria-label") && !(c.textContent || "").trim();
    }).length;
    const contrast = [];
    controls.forEach((c) => {
      const fg = parse(getComputedStyle(c).color); if (!fg) return;
      const size = parseFloat(getComputedStyle(c).fontSize || "16");
      const required = size >= 24 ? 3 : 4.5;
      const value = ratio(fg, bg(c));
      if (value + 0.01 < required) contrast.push({ text: (c.textContent || c.id || "").slice(0, 30), ratio: Math.round(value * 100) / 100 });
    });
    const headings = [...document.querySelectorAll("h1,h2,h3,h4")].map((h) => Number(h.tagName.slice(1)));
    return {
      unlabeled,
      contrast,
      headingSkips: headings.filter((level, index) => index > 0 && level - headings[index - 1] > 1).length,
      alerts: document.querySelectorAll('[role="alert"]').length,
      statuses: document.querySelectorAll('[role="status"]').length,
      landmarks: { main: document.querySelectorAll("main").length, nav: document.querySelectorAll("nav").length, aside: document.querySelectorAll("aside").length },
    };
  });
  ok(a11y.unlabeled === 0, `studio: all controls labelled (${a11y.unlabeled})`);
  ok(a11y.contrast.length === 0, `studio: control contrast (${a11y.contrast.length})`);
  ok(a11y.headingSkips === 0, "studio: heading order");
  ok(a11y.alerts >= 1 && a11y.statuses >= 2, "studio: errors and statuses are announced");
  ok(a11y.landmarks.main === 1 && a11y.landmarks.nav >= 1 && a11y.landmarks.aside === 1, "studio: landmark semantics");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  return a11y;
}

async function pdfFor(chromiumBrowser, htmlPath, pdfPath) {
  const page = await chromiumBrowser.newPage({ viewport: { width: 1280, height: 900 } });
  await page.goto(`file://${htmlPath}`, { waitUntil: "load" });
  await page.emulateMedia({ media: "print" });
  await page.pdf({ path: pdfPath, format: "Letter", printBackground: true, margin: { top: "0.40in", bottom: "0.42in", left: "0.42in", right: "0.42in" } });
  await page.close();
}

function runPython(module, args) {
  return spawnSync("python3.12", ["-m", module, ...args], { cwd: REPO, encoding: "utf8" });
}

async function main() {
  fs.rmSync(WORK, { recursive: true, force: true });
  fs.mkdirSync(path.join(WORK, "studio"), { recursive: true });
  fs.mkdirSync(path.join(WORK, "outbox"), { recursive: true });
  fs.rmSync(EVIDENCE, { recursive: true, force: true });
  fs.mkdirSync(EVIDENCE, { recursive: true });

  const baselineHash = fs.existsSync(path.join(REAL_OUTBOX, "q2w8", "premium-candidate-gold", "Homeroom.html"))
    ? sha256(path.join(REAL_OUTBOX, "q2w8", "premium-candidate-gold", "Homeroom.html"))
    : null;
  const q2w9Before = inventory(path.join(REAL_OUTBOX, "q2w9"));
  const q2w9HashBefore = fs.existsSync(path.join(REAL_OUTBOX, "q2w9", "premium-candidate-gold", "Homeroom.html"))
    ? sha256(path.join(REAL_OUTBOX, "q2w9", "premium-candidate-gold", "Homeroom.html"))
    : null;
  const deploymentsBefore = inventory(path.join(REPO, ".local", "canvas", "deployments"));

  const server = spawn("python3", ["-m", "scripts.teacher_workstation.server"], {
    cwd: REPO,
    env: {
      ...process.env,
      TEACHER_WORKSTATION_PORT: String(PORT),
      NEWSLETTER_STUDIO_HOME: path.join(WORK, "studio"),
      NEWSLETTER_STUDIO_OUTBOX: REAL_OUTBOX,
      NEWSLETTER_STUDIO_EXPORT_ROOT: path.join(WORK, "outbox"),
      PYTHONDONTWRITEBYTECODE: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let serverLog = "";
  server.stdout.on("data", (data) => { serverLog += data.toString(); });
  server.stderr.on("data", (data) => { serverLog += data.toString(); });

  const report = {
    generatedAt: new Date().toISOString(),
    base: BASE,
    browsers: [],
    checks,
    failures,
    screenshots: [],
    metrics: {},
    print: {},
    integrity: {},
    accessibility: {},
  };

  try {
    ok(await waitForServer(), "isolated server started");
    const browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
    page.on("dialog", (dialog) => dialog.accept());
    const consoleErrors = [];
    page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
    page.on("pageerror", (e) => consoleErrors.push(String(e)));
    await page.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
    API_TOKEN = await page.getAttribute('meta[name="studio-token"]', "content");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"));
    await page.waitForFunction(() => (window.__studioPreviewDone || 0) > 0);
    const baselineTiming = await page.evaluate(() => window.__studioLastTiming);
    report.metrics.baseline = baselineTiming;

    // Dashboard + preparation.
    ok((await page.textContent("#dashboard-grid")).includes("Q2W9"), "dashboard shows current week");
    ok((await page.textContent("#event-summary")).includes("CONFLICT"), "event summary exposed");
    await freezeChrome(page);
    await page.locator("#dashboard").screenshot({ path: path.join(EVIDENCE, "dashboard-desktop.png") });
    report.screenshots.push("dashboard-desktop.png");
    await page.locator("#preparation").screenshot({ path: path.join(EVIDENCE, "preparation-desktop.png") });
    report.screenshots.push("preparation-desktop.png");
    await unfreezeChrome(page);

    // Teacher-authored draft so the comparison has populated content to protect.
    await page.fill("#greeting-paragraphs textarea", "Teacher-authored NS3-C draft kept during merge.");
    const editStart = Date.now();
    let previous = await page.evaluate(() => window.__studioPreviewDone || 0);
    await waitPreview(page, previous);
    const editTiming = Date.now() - editStart;
    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Draft saved"), null, { timeout: 12000 });

    await page.click("#prepare-draft");
    await page.waitForFunction(() => document.querySelector("#prep-comparison").textContent.includes("Teacher introduction"), null, { timeout: 12000 });
    ok((await page.textContent("#prep-comparison")).includes("Would replace populated work"), "comparison warns before replacing populated fields");
    ok(await page.locator("#prep-replace").isDisabled(), "replace is disabled until confirmed");
    await freezeChrome(page);
    await page.locator("#preparation").screenshot({ path: path.join(EVIDENCE, "preparation-comparison.png") });
    report.screenshots.push("preparation-comparison.png");

    // Event conflict state.
    const trackOutConflict = page.locator(".event-card").filter({ hasText: "Track Out" }).filter({ hasText: "CONFLICT" }).first();
    ok(await trackOutConflict.count() === 1, "Track Out conflict visible in verification center");
    await page.locator("#events").screenshot({ path: path.join(EVIDENCE, "events-conflict.png") });
    report.screenshots.push("events-conflict.png");
    await unfreezeChrome(page);
    const dates = trackOutConflict.locator('input[type="date"]');
    await dates.nth(0).fill("2026-12-19");
    await dates.nth(1).fill("2027-01-10");
    await trackOutConflict.locator("button", { hasText: "Resolve dates" }).click();
    await page.waitForFunction(() => document.querySelector("#event-status").textContent.includes("resolve"), null, { timeout: 12000 });
    await page.waitForTimeout(700);
    await freezeChrome(page);
    await page.locator("#events").screenshot({ path: path.join(EVIDENCE, "events-resolved.png") });
    report.screenshots.push("events-resolved.png");
    await unfreezeChrome(page);
    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Draft saved"), null, { timeout: 12000 });
    await page.waitForTimeout(500);

    // Approve remaining local events.
    for (let index = 0; index < 6; index += 1) {
      const needs = page.locator(".event-card").filter({ hasText: "NEEDS VERIFICATION" });
      if (await needs.count() === 0) break;
      await needs.first().locator("button", { hasText: "Approve" }).click();
      await page.waitForTimeout(500);
    }
    const eventText = await page.textContent("#event-summary");
    ok(eventText.includes("VERIFIED"), "events verified after review");
    await freezeChrome(page);
    await page.locator("#events").screenshot({ path: path.join(EVIDENCE, "events-verified.png") });
    report.screenshots.push("events-verified.png");
    await unfreezeChrome(page);

    // Merge keeps teacher wording.
    await page.click("#prep-merge");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("prepared"), null, { timeout: 12000 });
    await page.waitForTimeout(500);
    ok((await page.locator("#greeting-paragraphs textarea").first().inputValue()).includes("Teacher-authored"), "merge keeps teacher-authored wording");

    // Performance actions.
    const metrics = { baseline: baselineTiming, editMs: editTiming, actions: [] };
    previous = await page.evaluate(() => window.__studioPreviewDone || 0);
    let started = Date.now();
    await page.locator(".theme-card", { hasText: "Midnight Frost" }).click();
    await page.waitForFunction(() => document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="winter-wonderland"'), null, { timeout: 12000 });
    metrics.actions.push({ name: "theme switch", ms: Date.now() - started });
    previous = await page.evaluate(() => window.__studioPreviewDone || 0);
    started = Date.now();
    await page.locator(".layout-card", { hasText: "Modern Classroom" }).click();
    await page.waitForFunction(() => document.querySelector("#preview-frame").srcdoc.includes('data-hn-layout="modern-classroom"'), null, { timeout: 12000 });
    metrics.actions.push({ name: "layout switch", ms: Date.now() - started });
    previous = await page.evaluate(() => window.__studioPreviewDone || 0);
    started = Date.now();
    await page.evaluate(() => {
      const input = document.querySelector('#palette-grid input[type="color"]');
      ["#F5F7FA", "#F3F7FB", "#FBF7EF", "#FFFDF8", "#F0F4FA"].forEach((value) => {
        input.value = value;
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    });
    await waitPreview(page, previous);
    metrics.actions.push({ name: "rapid colour changes", ms: Date.now() - started });
    previous = await page.evaluate(() => window.__studioPreviewDone || 0);
    started = Date.now();
    await page.selectOption("#week-select", "Q3W1");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q3W1"), null, { timeout: 12000 });
    await waitPreview(page, previous);
    metrics.actions.push({ name: "week change", ms: Date.now() - started });
    previous = await page.evaluate(() => window.__studioPreviewDone || 0);
    await page.selectOption("#week-select", "Q2W9");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"), null, { timeout: 12000 });
    await waitPreview(page, previous);
    await page.click('.seg[data-device="print"]');
    started = Date.now();
    await page.waitForFunction(() => document.querySelector("#preview-meta").textContent.includes("Compact print edition"), null, { timeout: 12000 });
    metrics.actions.push({ name: "print toggle", ms: Date.now() - started });
    await page.waitForTimeout(300);
    await page.locator(".preview-panel").screenshot({ path: path.join(EVIDENCE, "print-preview-panel.png") });
    report.screenshots.push("print-preview-panel.png");
    await page.click('.seg[data-device="desktop"]');
    const values = metrics.actions.map((item) => item.ms).sort((a, b) => a - b);
    metrics.p50 = values[Math.floor(values.length / 2)] || 0;
    metrics.p95 = values[Math.max(0, Math.ceil(values.length * 0.95) - 1)] || 0;
    report.metrics = metrics;

    // Current state for digital/print screenshots.
    const stateData = await api("/api/newsletter/state?week=Q2W9");
    const preview = await api("/api/newsletter/preview", { method: "POST", body: { week: "Q2W9", draft: payloadFromState(stateData) } });
    ok(preview.fingerprint.contentHash === preview.printFingerprint.sourceFingerprint, "digital and print fingerprints match");
    ok(preview.printPreview.includes(preview.html), "print edition embeds canonical fragment");
    ok(preview.html.includes("DECEMBER 19") && !preview.html.includes("December 21 through January 8"), "resolved Track Out date reaches the newsletter prose");
    report.integrity = { contentHash: preview.fingerprint.contentHash, structureHash: preview.fingerprint.structureHash, sections: preview.fingerprint.sectionCount, links: preview.fingerprint.linkCount, digitalPrintEqual: true };
    const digitalPath = path.join(EVIDENCE, "digital.html");
    const printPath = path.join(EVIDENCE, "print.html");
    fs.writeFileSync(digitalPath, preview.preview);
    fs.writeFileSync(printPath, preview.printPreview);
    const digitalPage = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    await digitalPage.goto(`file://${digitalPath}`, { waitUntil: "load" });
    await auditRendered(digitalPage, "digital newsletter");
    await digitalPage.screenshot({ path: path.join(EVIDENCE, "digital-desktop.png"), fullPage: true });
    await digitalPage.close();
    report.screenshots.push("digital-desktop.png");
    const printPage = await browser.newPage({ viewport: { width: 816, height: 1056 } });
    await printPage.goto(`file://${printPath}`, { waitUntil: "load" });
    await auditRendered(printPage, "print edition");
    await printPage.screenshot({ path: path.join(EVIDENCE, "print-desktop.png"), fullPage: true });
    await printPage.close();
    report.screenshots.push("print-desktop.png");

    // Actual PDF + page-image certification.
    const actualPdf = path.join(EVIDENCE, "print-actual.pdf");
    await pdfFor(browser, printPath, actualPdf);
    const actualJson = path.join(EVIDENCE, "print-actual-cert.json");
    const actualRun = runPython("scripts.newsletter_studio.print_certify", ["--pdf", actualPdf, "--out", path.join(EVIDENCE, "print-actual-pages"), "--json", actualJson]);
    const actualReport = fs.existsSync(actualJson) ? JSON.parse(fs.readFileSync(actualJson, "utf8")) : null;
    ok(actualReport && actualReport.status === "PASS", `actual print PDF certified (${actualReport ? actualReport.pages : "?"} pages)`);
    report.print.actual = actualReport;

    const fixtureDir = path.join(WORK, "fixtures");
    fs.mkdirSync(fixtureDir, { recursive: true });
    const fixtureGen = spawnSync("python3", ["tests/newsletter_studio/make_print_fixtures.py", fixtureDir], { cwd: REPO, encoding: "utf8" });
    ok(fixtureGen.status === 0, "print stress fixtures generated");
    const manifest = JSON.parse(fs.readFileSync(path.join(fixtureDir, "manifest.json"), "utf8"));
    for (const [name, fixture] of Object.entries(manifest)) {
      const pdfPath = path.join(EVIDENCE, `print-${name}.pdf`);
      await pdfFor(browser, path.resolve(fixture.path), pdfPath);
      const certJson = path.join(EVIDENCE, `print-${name}-cert.json`);
      const cert = runPython("scripts.newsletter_studio.print_certify", ["--pdf", pdfPath, "--out", path.join(EVIDENCE, `print-${name}-pages`), "--json", certJson]);
      const certReport = fs.existsSync(certJson) ? JSON.parse(fs.readFileSync(certJson, "utf8")) : null;
      const qaJson = path.join(EVIDENCE, `print-${name}-qa.json`);
      const qa = runPython("scripts.homeroom_newsletter.print_qa", ["--pdf", pdfPath, "--html", path.resolve(fixture.path), "--json", qaJson]);
      const qaReport = fs.existsSync(qaJson) ? JSON.parse(fs.readFileSync(qaJson, "utf8")) : null;
      ok(certReport && certReport.status === "PASS", `print fixture ${name}: page certification (${certReport ? certReport.pages : "?"} pages)`);
      ok(qaReport && qaReport.status === "PASS", `print fixture ${name}: content/pagination QA`);
      report.print[name] = { cert: certReport, qa: qaReport };
    }

    // Studio accessibility + mobile screenshots.
    report.accessibility = await studioAccessibility(page);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(300);
    ok(!(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)), "studio mobile has no horizontal overflow");
    await freezeChrome(page);
    await page.locator("#dashboard").screenshot({ path: path.join(EVIDENCE, "dashboard-mobile.png") });
    report.screenshots.push("dashboard-mobile.png");
    await unfreezeChrome(page);
    await page.setViewportSize({ width: 1440, height: 950 });
    ok(consoleErrors.length === 0, `studio console errors (${consoleErrors.length})`);
    if (consoleErrors.length) console.log(consoleErrors.slice(0, 5).join("\n"));
    await browser.close();

    // Other engines: workflow + print preview + responsive/a11y smoke.
    for (const [engineName, engine] of Object.entries(ENGINES)) {
      if (engineName === "chromium") continue;
      let other;
      try {
        other = await engine.launch({ headless: true });
      } catch (error) {
        ok(false, `${engineName}: browser launches`);
        continue;
      }
      report.browsers.push(engineName);
      const otherPage = await other.newPage({ viewport: { width: 1440, height: 900 } });
      await otherPage.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
      await otherPage.waitForFunction(() => document.querySelector("#dashboard-grid") && document.querySelector("#dashboard-grid").textContent.includes("Q2W9"), null, { timeout: 12000 });
      await otherPage.click('.seg[data-device="print"]');
      await otherPage.waitForFunction(() => document.querySelector("#preview-meta").textContent.includes("Compact print edition"), null, { timeout: 12000 });
      ok((await otherPage.locator("#preview-frame").getAttribute("srcdoc")).includes("<style>"), `${engineName}: print preview uses print document`);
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

    if (baselineHash) {
      const now = sha256(path.join(REAL_OUTBOX, "q2w8", "premium-candidate-gold", "Homeroom.html"));
      ok(now === baselineHash, "Q2W8 accepted candidate bytes unchanged");
      report.integrity.q2w8Before = baselineHash;
      report.integrity.q2w8After = now;
    }
    ok(JSON.stringify(inventory(path.join(REAL_OUTBOX, "q2w9"))) === JSON.stringify(q2w9Before), "Q2W9 local candidate inventory unchanged (unpublished)");
    if (q2w9HashBefore) {
      const now = sha256(path.join(REAL_OUTBOX, "q2w9", "premium-candidate-gold", "Homeroom.html"));
      ok(now === q2w9HashBefore, "Q2W9 local candidate bytes unchanged");
      report.integrity.q2w9Before = q2w9HashBefore;
      report.integrity.q2w9After = now;
    }
    ok(JSON.stringify(inventory(path.join(REPO, ".local", "canvas", "deployments"))) === JSON.stringify(deploymentsBefore), "no Canvas deployment files created");
  } catch (error) {
    failures.push(`NS3-C QA crashed: ${error.message}`);
    console.log(`FAIL NS3-C QA crashed: ${error.message}`);
    report.crash = error.stack;
  } finally {
    server.kill("SIGTERM");
    await new Promise((resolve) => server.on("exit", resolve));
  }

  report.failures = failures;
  report.checks = checks;
  report.serverLogTail = serverLog.split("\n").slice(-8).join("\n");
  fs.writeFileSync(path.join(EVIDENCE, "ns3c-qa.json"), JSON.stringify(report, null, 2));
  console.log(`RESULT: ${checks.length - failures.length}/${checks.length} checks`);
  console.log(`EVIDENCE: ${EVIDENCE}`);
  process.exit(failures.length ? 1 : 0);
}

main();
