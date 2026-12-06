#!/usr/bin/env node
/*
 * Newsletter Studio 3.0 — NS3-B design QA runner.
 *
 * Starts an isolated local server on an ephemeral port, seeds Q2W9 from the
 * existing verified local plan, renders every layout preset through the real
 * newsletter engine, audits content integrity/accessibility/overflow in
 * Chromium, Firefox, and WebKit, captures screenshots, produces print PDFs,
 * and writes machine-readable evidence.
 *
 * Local only. No Canvas reads or writes, no network, no visible desktop.
 *
 * Usage:
 *   NODE_PATH="$(ls -d ~/.npm/_npx/<hash>/node_modules | head -1)" \
 *     node tests/newsletter_studio/design_qa.cjs
 */
const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");
const { chromium, firefox, webkit } = require("playwright");

const REPO = path.resolve(__dirname, "..", "..");
const WORK = path.join(REPO, ".local", "tmp", "ns3b-design-qa");
const EVIDENCE = path.join(REPO, ".local", "newsletter-studio", "qa", "ns3b");
const REAL_OUTBOX = path.join(REPO, ".local", "canvas", "outbox");
const PORT = 4900 + Math.floor(Math.random() * 200);
const BASE = `http://127.0.0.1:${PORT}`;
const LAYOUTS = ["classic-editorial", "festive-magazine", "modern-classroom", "elegant-minimal"];
const SEASONAL = [
  "christmas-evergreen", "winter-wonderland", "valentines", "spring",
  "autumn", "thanksgiving", "end-of-year", "halloween", "classic-school",
];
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
    } catch (_) { /* not up yet */ }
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
    method,
    headers,
    body: body === null ? undefined : JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(`${pathname}: ${payload.error || response.status}`);
  return payload;
}

function loadPlan() {
  const candidate = path.join(REAL_OUTBOX, "q2w9", "premium-candidate-gold", "weekly-plan.json");
  if (fs.existsSync(candidate)) return JSON.parse(fs.readFileSync(candidate, "utf8"));
  return {
    week: "Q2W9",
    theme: { id: "christmas-evergreen" },
    teacherGreeting: {
      salutation: "Hound Families,",
      paragraphs: ["A warm welcome back to a full week of learning."],
    },
    importantDates: [
      { dateLabel: "TUESDAY, DECEMBER 15", event: "Twinkle Tuesday", note: "Shiny accessories." },
      { dateLabel: "FRIDAY, DECEMBER 18", event: "Festive Friday", note: "Holiday shirt.", highlight: true },
    ],
    birthdays: { include: false },
    teacherNote: { title: "A Note from Mr. Reagan", paragraphs: ["With appreciation."] },
    holidayTrackOut: {
      lead: "Winter track-out is near.",
      items: ["Track Out runs December 21 through January 8."],
      closing: "",
    },
  };
}

function draftPayload(plan, overrides = {}) {
  return {
    theme: { id: (plan.theme && plan.theme.id) || "christmas-evergreen" },
    layout: "classic-editorial",
    design: {},
    teacherGreeting: plan.teacherGreeting,
    importantDates: plan.importantDates,
    birthdays: { include: false },
    teacherNote: plan.teacherNote,
    holidayTrackOut: plan.holidayTrackOut,
    ...overrides,
  };
}

const AUDIT = () => {
  const parseColor = (value) => {
    const match = String(value || "").match(/rgba?\(([^)]+)\)/);
    if (!match) return null;
    const parts = match[1].split(",").map((part) => parseFloat(part.trim()));
    return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
  };
  const linear = (channel) => {
    const value = channel / 255;
    return value <= 0.03928 ? value / 12.92 : Math.pow((value + 0.055) / 1.055, 2.4);
  };
  const luminance = (color) => 0.2126 * linear(color.r) + 0.7152 * linear(color.g) + 0.0722 * linear(color.b);
  const contrast = (a, b) => {
    const x = luminance(a);
    const y = luminance(b);
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  };
  const background = (element) => {
    let node = element;
    while (node) {
      const color = parseColor(getComputedStyle(node).backgroundColor);
      if (color && color.a >= 0.99) return color;
      node = node.parentElement;
    }
    return { r: 255, g: 255, b: 255, a: 1 };
  };
  const hidden = (element) => {
    if (element.closest('[aria-hidden="true"]')) return true;
    const style = getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display === "none" || style.visibility === "hidden"
      || Number(style.opacity || 1) === 0 || rect.width <= 0 || rect.height <= 0;
  };
  const sections = [...document.querySelectorAll("[data-hn-section]")].map((section) => {
    const rect = section.getBoundingClientRect();
    return {
      id: section.getAttribute("data-hn-section"),
      left: Math.round(rect.left),
      right: Math.round(rect.right),
      width: Math.round(rect.width),
      text: (section.textContent || "").replace(/\s+/g, " ").trim().slice(0, 80),
    };
  });
  const overflowSections = sections.filter((section) => section.left < -1 || section.right > window.innerWidth + 1);
  const headings = [...document.querySelectorAll("h1,h2,h3,h4,h5,h6")].map((node) => ({
    level: Number(node.tagName.slice(1)),
    text: (node.textContent || "").replace(/\s+/g, " ").trim(),
  }));
  const skipped = headings.filter((heading, index) => index > 0 && heading.level - headings[index - 1].level > 1);
  const contrastFailures = [];
  const nodes = [...document.querySelectorAll("p,span,strong,em,li,div,a,h1,h2,h3,h4,td,th")];
  nodes.forEach((node) => {
    if (hidden(node)) return;
    const direct = [...node.childNodes]
      .filter((child) => child.nodeType === Node.TEXT_NODE)
      .map((child) => child.textContent.trim())
      .join(" ")
      .trim();
    if (!direct) return;
    const style = getComputedStyle(node);
    const foreground = parseColor(style.color);
    if (!foreground) return;
    const size = parseFloat(style.fontSize || "16");
    const bold = Number(style.fontWeight || 400) >= 700;
    const required = size >= 24 || (size >= 18.66 && bold) ? 3 : 4.5;
    const ratio = contrast(foreground, background(node));
    if (ratio + 0.01 < required) {
      contrastFailures.push({ text: direct.slice(0, 40), ratio: Math.round(ratio * 100) / 100, required });
    }
  });
  const links = [...document.querySelectorAll("a")].map((anchor) => ({
    text: (anchor.textContent || "").replace(/\s+/g, " ").trim(),
    href: anchor.getAttribute("href") || "",
  }));
  const quickLinks = [...document.querySelectorAll('[data-hn-section="family-quick-links"] a')]
    .map((anchor) => (anchor.textContent || "").replace(/\s+/g, " ").trim())
    .filter((text) => [
      "Academic Calendar", "Canvas", "My Hot Lunchbox", "School Spirit Store",
      "Lands' End Uniform Store", "After-School Care", "After-School Clubs",
      "Carpool Map", "4th Grade Supply List", "Student Handbook", "Attendance Policy",
    ].includes(text));
  const badLinks = links.filter((link) => !/^(https?:|mailto:|tel:)/.test(link.href) || !link.text);
  return {
    viewport: { width: window.innerWidth, height: window.innerHeight },
    documentOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
    overflowSections,
    sectionCount: sections.length,
    sections,
    h1Count: headings.filter((heading) => heading.level === 1).length,
    skippedHeadings: skipped,
    contrastFailures: contrastFailures.slice(0, 12),
    links: links.length,
    quickLinks: quickLinks.length,
    badLinks,
    unsafe: {
      scripts: document.querySelectorAll("script").length,
      styles: document.querySelectorAll("style,link").length,
      iframes: document.querySelectorAll("iframe").length,
      forms: document.querySelectorAll("form,input,button,select,textarea").length,
      classes: document.querySelectorAll("[class]").length,
    },
    bodyText: document.body.textContent.replace(/\s+/g, " ").trim(),
  };
};

async function auditRendered(page, label, report) {
  const viewports = [
    { name: "desktop", width: 1440, height: 900 },
    { name: "tablet", width: 820, height: 1180 },
    { name: "mobile", width: 390, height: 844 },
    { name: "zoom-200", width: 640, height: 900 },
  ];
  for (const viewport of viewports) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.waitForTimeout(80);
    const audit = await page.evaluate(AUDIT);
    report.audits[viewport.name] = audit;
    ok(!audit.documentOverflow, `${label} ${viewport.name}: no horizontal page overflow`);
    ok(audit.overflowSections.length === 0, `${label} ${viewport.name}: no clipped sections (${audit.overflowSections.length})`);
    ok(audit.contrastFailures.length === 0, `${label} ${viewport.name}: rendered text contrast passes AA (${audit.contrastFailures.length})`);
  }
  const desktop = report.audits.desktop;
  ok(desktop.h1Count === 1, `${label}: exactly one h1`);
  ok(desktop.skippedHeadings.length === 0, `${label}: heading levels do not skip`);
  ok(desktop.quickLinks === 11, `${label}: all 11 family quick links render (${desktop.quickLinks})`);
  ok(desktop.badLinks.length === 0, `${label}: every link has a safe scheme and accessible name`);
  ok(desktop.unsafe.scripts === 0 && desktop.unsafe.styles === 0 && desktop.unsafe.iframes === 0,
    `${label}: Canvas-safe HTML has no script/style/iframe`);
  ok(desktop.unsafe.forms === 0, `${label}: no form controls in the newsletter`);
  ok(desktop.unsafe.classes === 0, `${label}: inline-only styling (no class attributes)`);
  ok(desktop.bodyText.includes("Behavior Tracker"), `${label}: Behavior Tracker text preserved`);
  ok(desktop.bodyText.includes("Water Bottles"), `${label}: Water Bottles policy preserved`);
  ok(desktop.bodyText.includes("Carpool Reminders"), `${label}: carpool policy preserved`);
  ok(desktop.bodyText.includes("Attendance Matters"), `${label}: attendance policy preserved`);
  ok(desktop.bodyText.includes("Important Dates"), `${label}: Important Dates section preserved`);
  ok(desktop.bodyText.includes("Twinkle Tuesday"), `${label}: verified weekly dates preserved`);
  ok(desktop.bodyText.includes("4th Grade Happenings"), `${label}: class identity preserved`);
  ok(desktop.bodyText.includes("Class 4A: Level Up Together."), `${label}: class tagline preserved`);
  ok(desktop.bodyText.includes("Think sharp"), `${label}: class motto preserved`);
  return desktop;
}

async function studioChecks(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const consoleErrors = [];
  page.on("console", (message) => { if (message.type() === "error") consoleErrors.push(message.text()); });
  page.on("pageerror", (error) => consoleErrors.push(String(error)));
  await page.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
  await page.waitForFunction(() => document.querySelector("#status-chip") && document.querySelector("#status-chip").textContent.trim() !== "");
  const permanent = await page.locator("#permanent-list li").count();
  ok(permanent >= 12, `studio: ${permanent} permanent sections visible`);
  ok(await page.locator(".layout-card").count() === 4, "studio: four layout preset controls");
  ok(await page.locator(".theme-card").count() >= 10, "studio: seasonal theme library exposed");
  ok(await page.locator("#palette-grid .color-field").count() === 9, "studio: nine semantic palette controls");

  // Keyboard entry: the first Tab reaches the skip link, and focus is visible.
  await page.evaluate(() => document.body.focus());
  await page.keyboard.press("Tab");
  const firstFocus = await page.evaluate(() => ({
    tag: document.activeElement.tagName,
    text: (document.activeElement.textContent || "").trim(),
    outline: getComputedStyle(document.activeElement).outlineStyle,
  }));
  ok(firstFocus.tag === "A" && firstFocus.text.includes("Skip"), "studio: first Tab reaches the skip link");
  ok(firstFocus.outline !== "none", "studio: keyboard focus is visible");
  const focusTrail = [];
  for (let index = 0; index < 18; index += 1) {
    await page.keyboard.press("Tab");
    focusTrail.push(await page.evaluate(() => ({
      tag: document.activeElement.tagName,
      id: document.activeElement.id || "",
      text: (document.activeElement.textContent || "").trim().slice(0, 40),
    })));
  }
  ok(new Set(focusTrail.map((item) => `${item.tag}:${item.id}:${item.text}`)).size >= 12,
    "studio: keyboard focus moves through distinct controls");

  // Keyboard activation of a layout card.
  const target = page.locator(".layout-card", { hasText: "Modern Classroom" });
  await target.focus();
  await page.keyboard.press("Enter");
  await page.waitForFunction(
    () => document.querySelector("#preview-frame").srcdoc.includes('data-hn-layout="modern-classroom"'),
    null, { timeout: 10000 },
  );
  ok(true, "studio: layout preset activates from the keyboard");
  await page.locator(".layout-card", { hasText: "Classic Editorial" }).click();
  await page.waitForFunction(
    () => document.querySelector("#preview-frame").srcdoc.includes('data-hn-layout="classic-editorial"'),
    null, { timeout: 10000 },
  );

  // The neutral custom base still needs its token record; Restore defaults must
  // keep a valid override in place rather than breaking the preview.
  await page.locator(".theme-card", { hasText: "Custom (Weekly Override)" }).click();
  await page.waitForFunction(
    () => document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="custom"'),
    null, { timeout: 10000 },
  );
  await page.click("#design-reset");
  await page.waitForTimeout(600);
  const customReset = await page.evaluate(() => ({
    theme: document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="custom"'),
    error: !document.querySelector("#preview-error").hidden,
  }));
  ok(customReset.theme && !customReset.error, "studio: restoring the neutral custom theme keeps a valid palette");
  await page.click("#custom-restore");
  await page.waitForTimeout(700);
  const customRestore = await page.evaluate(() => ({
    theme: document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="custom"'),
    error: !document.querySelector("#preview-error").hidden,
  }));
  ok(customRestore.theme && !customRestore.error, "studio: custom-theme restore keeps the neutral custom base valid");

  // A three-digit hex entry normalizes the colour swatch instead of turning it black.
  await page.evaluate(() => {
    const text = document.querySelector('#palette-grid input[type="text"]');
    text.value = "#123";
    text.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await page.waitForTimeout(300);
  const swatch = await page.locator('#palette-grid input[type="color"]').first().inputValue();
  ok(swatch.toLowerCase() === "#112233", `studio: three-digit hex normalizes the colour swatch (${swatch})`);
  await page.click("#design-discard");
  await page.locator(".theme-card", { hasText: "Evergreen & Gold" }).click();
  await page.waitForFunction(
    () => document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="christmas-evergreen"'),
    null, { timeout: 10000 },
  );

  // Print view is available and uses the real renderer.
  await page.click('.seg[data-device="print"]');
  await page.waitForTimeout(300);
  const printWidth = await page.evaluate(() => Math.round(document.querySelector("#preview-frame").offsetWidth));
  ok(printWidth === 816, `studio: print preview renders at 816px (${printWidth})`);
  await page.click('.seg[data-device="desktop"]');

  // Custom theme management through the real UI.
  await page.locator("#custom-themes").scrollIntoViewIfNeeded();
  await page.click("#custom-new");
  await page.fill("#custom-name", "QA Studio Custom");
  await page.click("#custom-save");
  await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Theme saved"), null, { timeout: 10000 });
  ok((await page.textContent("#custom-theme-list")).includes("QA Studio Custom"), "studio: custom theme saves from the UI");
  ok(await page.locator(".theme-card", { hasText: "QA Studio Custom" }).count() === 1, "studio: saved custom theme joins the theme library");

  await page.click("#custom-duplicate");
  await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Theme duplicated"), null, { timeout: 10000 });
  ok((await page.textContent("#custom-theme-list")).includes("QA Studio Custom Copy"), "studio: custom theme duplicates");
  await page.fill("#custom-name", "QA Studio Renamed");
  await page.click("#custom-rename");
  await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Theme renamed"), null, { timeout: 10000 });
  ok((await page.textContent("#custom-theme-list")).includes("QA Studio Renamed"), "studio: custom theme renames");

  await page.click("#custom-preview");
  await page.waitForFunction(
    () => document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="custom"'),
    null, { timeout: 10000 },
  );
  ok(true, "studio: custom theme previews before applying");
  await page.click("#custom-restore");
  await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("restored"), null, { timeout: 10000 });
  ok(true, "studio: custom theme restores to its base defaults");

  page.on("dialog", (dialog) => dialog.accept());
  await page.click("#custom-delete");
  await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("deleted"), null, { timeout: 10000 });
  ok((await page.textContent("#custom-theme-list")).includes("QA Studio Custom"), "studio: deleting the copy leaves the source theme");
  await page.locator("#custom-theme-list .custom-item button", { hasText: "Edit" }).first().click();
  await page.click("#custom-delete");
  await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("deleted"), null, { timeout: 10000 });
  ok((await page.textContent("#custom-theme-list")).includes("No custom themes yet"), "studio: custom theme delete returns to defaults");

  await page.reload({ waitUntil: "networkidle" });
  await page.waitForFunction(() => document.querySelector("#preview-frame").srcdoc.includes("data-hn-section"));

  // Accessibility affordances on the studio itself.
  const a11y = await page.evaluate(() => {
    const parse = (value) => {
      const match = String(value || "").match(/rgba?\(([^)]+)\)/);
      if (!match) return null;
      const parts = match[1].split(",").map(Number);
      return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
    };
    const lum = (color) => {
      const f = (value) => { const v = value / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
      return 0.2126 * f(color.r) + 0.7152 * f(color.g) + 0.0722 * f(color.b);
    };
    const ratio = (a, b) => {
      const x = lum(a);
      const y = lum(b);
      return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
    };
    const bg = (node) => {
      let current = node;
      while (current) {
        const color = parse(getComputedStyle(current).backgroundColor);
        if (color && color.a >= 0.99) return color;
        current = current.parentElement;
      }
      return { r: 255, g: 255, b: 255 };
    };
    const controls = [...document.querySelectorAll("input,select,textarea,button")];
    const unlabeled = controls.filter((control) => {
      if (control.type === "checkbox" || control.type === "color") return !control.closest("label") && !control.getAttribute("aria-label");
      return !(control.id && document.querySelector(`label[for="${control.id}"]`)) && !control.closest("label")
        && !control.getAttribute("aria-label") && !(control.textContent || "").trim();
    }).length;
    const failures = [];
    controls.forEach((control) => {
      const style = getComputedStyle(control);
      const foreground = parse(style.color);
      if (!foreground) return;
      const size = parseFloat(style.fontSize || "16");
      const required = size >= 24 ? 3 : 4.5;
      const value = ratio(foreground, bg(control));
      if (value + 0.01 < required) failures.push({ text: (control.textContent || control.id || "").slice(0, 30), ratio: Math.round(value * 100) / 100 });
    });
    const headings = [...document.querySelectorAll("h1,h2,h3,h4")].map((node) => Number(node.tagName.slice(1)));
    const skips = headings.filter((level, index) => index > 0 && level - headings[index - 1] > 1).length;
    return { unlabeled, failures, skips };
  });
  ok(a11y.unlabeled === 0, `studio: every control has a label (${a11y.unlabeled})`);
  ok(a11y.failures.length === 0, `studio: control contrast passes AA (${a11y.failures.length})`);
  ok(a11y.skips === 0, "studio: heading levels do not skip");
  ok(consoleErrors.length === 0, `studio: no console errors (${consoleErrors.length})`);
  await context.close();
  return { focusTrail, a11y, consoleErrors };
}

async function printLayout(browser, layout, htmlPath) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
  await page.goto(`file://${htmlPath}`, { waitUntil: "load" });
  await page.emulateMedia({ media: "print" });
  const pdfPath = path.join(EVIDENCE, `print-${layout}.pdf`);
  await page.pdf({ path: pdfPath, format: "Letter", printBackground: true, margin: { top: "0.35in", bottom: "0.35in", left: "0.35in", right: "0.35in" } });
  await page.emulateMedia({ media: "screen" });
  await page.close();
  const jsonPath = path.join(EVIDENCE, `print-qa-${layout}.json`);
  const result = spawnSync("python3.12", [
    "-m", "scripts.homeroom_newsletter.print_qa",
    "--pdf", pdfPath,
    "--html", htmlPath,
    "--json", jsonPath,
  ], { cwd: REPO, encoding: "utf8" });
  const report = fs.existsSync(jsonPath) ? JSON.parse(fs.readFileSync(jsonPath, "utf8")) : null;
  ok(report && report.status === "PASS", `print ${layout}: ${report ? report.status : "missing"} (${report ? report.pages : "?"} pages)`);
  if (report && report.findings.length) console.log(`  print ${layout} findings: ${report.findings.join(" | ")}`);
  return { pdf: pdfPath, report, stderr: result.stderr };
}

function spawnSync(command, args, options) {
  const { spawnSync: sync } = require("child_process");
  return sync(command, args, options);
}

async function main() {
  fs.rmSync(WORK, { recursive: true, force: true });
  fs.mkdirSync(path.join(WORK, "studio"), { recursive: true });
  fs.mkdirSync(path.join(WORK, "outbox"), { recursive: true });
  fs.rmSync(EVIDENCE, { recursive: true, force: true });
  fs.mkdirSync(EVIDENCE, { recursive: true });

  const plan = loadPlan();
  const draft = draftPayload(plan);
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
    plan: { week: plan.week, source: fs.existsSync(path.join(REAL_OUTBOX, "q2w9", "premium-candidate-gold", "weekly-plan.json")) ? "verified-local-candidate" : "synthetic-fallback" },
    browsers: [],
    layouts: [],
    themes: [],
    customTheme: null,
    contentIntegrity: {},
    print: {},
    studio: {},
    checks,
    failures,
  };

  try {
    ok(await waitForServer(), "isolated studio server started");

    const seedBrowser = await chromium.launch({ headless: true });
    const seedPage = await seedBrowser.newPage({ viewport: { width: 1440, height: 950 } });
    await seedPage.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
    API_TOKEN = await seedPage.getAttribute('meta[name="studio-token"]', "content");
    await api("/api/newsletter/draft", { method: "POST", body: { week: "Q2W9", draft } });
    await seedPage.reload({ waitUntil: "networkidle" });
    await seedPage.waitForFunction(() => document.querySelector("#preview-frame").srcdoc.includes("data-hn-section"));

    // Studio interaction and keyboard checks.
    report.studio = await studioChecks(seedBrowser);

    // Content integrity across every layout and seasonal theme.
    const hashes = new Set();
    const structures = new Set();
    let expectedSections = null;
    let expectedLinks = null;
    for (const layout of LAYOUTS) {
      const preview = await api("/api/newsletter/preview", {
        method: "POST",
        body: { week: "Q2W9", draft: { ...draft, layout } },
      });
      hashes.add(preview.fingerprint.contentHash);
      structures.add(preview.fingerprint.structureHash);
      expectedSections = expectedSections || preview.fingerprint.sectionCount;
      expectedLinks = expectedLinks || preview.fingerprint.linkCount;
      ok(preview.fingerprint.sectionCount === expectedSections, `integrity ${layout}: section count stable`);
      ok(preview.fingerprint.linkCount === expectedLinks, `integrity ${layout}: link count stable`);
      ok(preview.summary.validationResult === "PASS" || preview.summary.validationResult === "WARN",
        `integrity ${layout}: candidate validates (${preview.summary.validationResult})`);
    }
    for (const theme of SEASONAL) {
      const preview = await api("/api/newsletter/preview", {
        method: "POST",
        body: { week: "Q2W9", draft: { ...draft, layout: "classic-editorial", theme: { id: theme } } },
      });
      hashes.add(preview.fingerprint.contentHash);
      structures.add(preview.fingerprint.structureHash);
      report.themes.push({ id: theme, contentHash: preview.fingerprint.contentHash, result: preview.summary.validationResult });
      ok(preview.fingerprint.contentHash === [...hashes][0], `integrity ${theme}: content hash matches every layout`);
    }
    ok(hashes.size === 1, `content integrity: one normalized hash across every layout and theme (${hashes.size})`);
    ok(structures.size === 1, `content integrity: one structure hash across every layout and theme (${structures.size})`);
    report.contentIntegrity = {
      contentHash: [...hashes][0],
      structureHash: [...structures][0],
      sections: expectedSections,
      links: expectedLinks,
      layouts: LAYOUTS,
      themes: SEASONAL,
    };

    // Save a custom theme through the real API and use it for a demonstration.
    const catalog = await api("/api/newsletter/themes");
    const baseTheme = catalog.themes.find((theme) => theme.id === "winter-wonderland");
    const customTokens = {
      ...baseTheme.tokens,
      headingAccent: "#8C2F39",
      link: "#8C2F39",
      footerAccent: "#8C2F39",
    };
    const custom = await api("/api/newsletter/theme", {
      method: "POST",
      body: {
        action: "create",
        label: "Room 4A Winter",
        baseThemeId: "winter-wonderland",
        tokens: customTokens,
        design: { ornament: "festive", divider: "double" },
      },
    });
    const customRecord = custom.theme;
    report.customTheme = { id: customRecord.id, label: customRecord.label, revision: customRecord.revision };
    ok(customRecord.id.startsWith("custom-"), "custom theme: saved with a stable id");
    const customPreview = await api("/api/newsletter/preview", {
      method: "POST",
      body: { week: "Q2W9", draft: { ...draft, theme: { id: customRecord.id } } },
    });
    ok(customPreview.fingerprint.contentHash === [...hashes][0], "custom theme: content hash unchanged");
    fs.writeFileSync(path.join(EVIDENCE, "custom-theme-store.json"),
      JSON.stringify({ theme: customRecord }, null, 2));

    // Render each layout in every available engine and capture evidence.
    for (const [engineName, engine] of Object.entries(ENGINES)) {
      let browser;
      try {
        browser = await engine.launch({ headless: true });
      } catch (error) {
        ok(false, `${engineName}: browser launches (${error.message.split("\n")[0]})`);
        continue;
      }
      report.browsers.push(engineName);
      try {
        for (const layout of LAYOUTS) {
          const preview = await api("/api/newsletter/preview", {
            method: "POST",
            body: { week: "Q2W9", draft: { ...draft, layout } },
          });
          const htmlPath = path.join(EVIDENCE, `render-${layout}.html`);
          fs.writeFileSync(htmlPath, preview.preview);
          const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
          await page.goto(`file://${htmlPath}`, { waitUntil: "load" });
          const layoutReport = {
            id: layout,
            engine: engineName,
            screenshots: [],
            audits: {},
            validation: preview.summary.validationResult,
            contentHash: preview.fingerprint.contentHash,
          };
          await auditRendered(page, `${engineName} ${layout}`, layoutReport);
          if (engineName === "chromium") {
            await page.setViewportSize({ width: 1280, height: 900 });
            const desktopShot = path.join(EVIDENCE, `layout-${layout}-desktop.png`);
            await page.screenshot({ path: desktopShot, fullPage: true });
            await page.setViewportSize({ width: 390, height: 844 });
            const mobileShot = path.join(EVIDENCE, `layout-${layout}-mobile.png`);
            await page.screenshot({ path: mobileShot, fullPage: true });
            layoutReport.screenshots = [desktopShot, mobileShot];
          }
          await page.close();
          report.layouts.push(layoutReport);
        }

        if (engineName === "chromium") {
          // Seasonal theme evidence.
          for (const theme of SEASONAL) {
            const preview = await api("/api/newsletter/preview", {
              method: "POST",
              body: { week: "Q2W9", draft: { ...draft, layout: "classic-editorial", theme: { id: theme } } },
            });
            const themePath = path.join(EVIDENCE, `theme-${theme}.html`);
            fs.writeFileSync(themePath, preview.preview);
            const page = await browser.newPage({ viewport: { width: 1180, height: 900 } });
            await page.goto(`file://${themePath}`, { waitUntil: "load" });
            await page.screenshot({ path: path.join(EVIDENCE, `theme-${theme}-desktop.png`), fullPage: true });
            await page.close();
          }
          // Custom theme screenshot.
          const customPath = path.join(EVIDENCE, "theme-custom-room4a.html");
          fs.writeFileSync(customPath, customPreview.preview);
          const customPage = await browser.newPage({ viewport: { width: 1180, height: 900 } });
          await customPage.goto(`file://${customPath}`, { waitUntil: "load" });
          await customPage.screenshot({ path: path.join(EVIDENCE, "theme-custom-room4a-desktop.png"), fullPage: true });
          await customPage.close();

          // Print each layout.
          for (const layout of LAYOUTS) {
            const htmlPath = path.join(EVIDENCE, `render-${layout}.html`);
            report.print[layout] = await printLayout(browser, layout, htmlPath);
          }
          const printReports = Object.values(report.print).map((item) => item.report).filter(Boolean);
          report.print.summary = {
            result: printReports.every((item) => item.status === "PASS") ? "PASS" : "WARN",
            pages: printReports.reduce((total, item) => total + (item.pages || 0), 0),
          };

          // Studio screenshot with the default layout.
          await seedPage.click('.seg[data-device="desktop"]');
          await seedPage.evaluate(() => window.scrollTo(0, 0));
          await seedPage.screenshot({ path: path.join(EVIDENCE, "studio-ns3b-desktop.png"), fullPage: true });
          await seedPage.setViewportSize({ width: 390, height: 844 });
          await seedPage.screenshot({ path: path.join(EVIDENCE, "studio-ns3b-mobile.png"), fullPage: true });
        }
      } finally {
        await browser.close();
      }
    }

    ok(Object.keys(report.print).length > 0 || !report.browsers.includes("chromium"), "print QA executed for every layout");
    ok(report.browsers.includes("chromium") && report.browsers.includes("firefox") && report.browsers.includes("webkit"),
      `browser matrix executed: ${report.browsers.join(", ")}`);
    await seedBrowser.close();
  } catch (error) {
    failures.push(`design QA crashed: ${error.message}`);
    console.log(`FAIL design QA crashed: ${error.message}`);
    report.crash = error.stack;
  } finally {
    server.kill("SIGTERM");
    await new Promise((resolve) => server.on("exit", resolve));
  }

  report.failures = failures;
  report.checks = checks;
  report.serverLogTail = serverLog.split("\n").slice(-8).join("\n");
  fs.writeFileSync(path.join(EVIDENCE, "design-qa.json"), JSON.stringify(report, null, 2));
  fs.rmSync(WORK, { recursive: true, force: true });
  console.log(`RESULT: ${checks.length - failures.length}/${checks.length} checks passed`);
  console.log(`EVIDENCE: ${EVIDENCE}`);
  process.exit(failures.length ? 1 : 0);
}

main();
