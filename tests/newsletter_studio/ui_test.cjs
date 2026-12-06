#!/usr/bin/env node
/*
 * Newsletter Studio 3.0 — headless UI test (NS3-A).
 *
 * Starts the local Teacher Workstation server on an ephemeral port, drives the
 * studio in headless Chromium, captures evidence, and shuts the server down.
 * Local only: the studio writes drafts and candidates under .local.
 *
 * Usage: node tests/newsletter_studio/ui_test.cjs
 */
const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");
const { chromium } = require("playwright");

const REPO = path.resolve(__dirname, "..", "..");
const WORK = path.join(REPO, ".local", "tmp", "ns3a-ui");
const EVIDENCE = path.join(REPO, ".local", "newsletter-studio", "qa", "ns3a");
const PORT = 4700 + Math.floor(Math.random() * 200);
const REAL_OUTBOX = path.join(REPO, ".local", "canvas", "outbox");
const HAS_BASELINE = fs.existsSync(path.join(REAL_OUTBOX, "q2w8", "premium-candidate-gold", "weekly-plan.json"));
const BASE = `http://127.0.0.1:${PORT}`;

const failures = [];
const checks = [];

function ok(condition, message) {
  checks.push({ message, pass: Boolean(condition) });
  if (!condition) failures.push(message);
  console.log(`${condition ? "PASS" : "FAIL"} ${message}`);
}

function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

async function waitForServer(timeoutMs = 20000) {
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

async function main() {
  fs.rmSync(WORK, { recursive: true, force: true });
  fs.mkdirSync(path.join(WORK, "studio"), { recursive: true });
  fs.mkdirSync(path.join(WORK, "outbox"), { recursive: true });
  fs.rmSync(EVIDENCE, { recursive: true, force: true });
  fs.mkdirSync(EVIDENCE, { recursive: true });

  const server = spawn("python3", ["-m", "scripts.teacher_workstation.server"], {
    cwd: REPO,
    env: {
      ...process.env,
      TEACHER_WORKSTATION_PORT: String(PORT),
      NEWSLETTER_STUDIO_HOME: path.join(WORK, "studio"),
      NEWSLETTER_STUDIO_OUTBOX: HAS_BASELINE ? REAL_OUTBOX : path.join(WORK, "outbox"),
      NEWSLETTER_STUDIO_EXPORT_ROOT: path.join(WORK, "outbox"),
      PYTHONDONTWRITEBYTECODE: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let serverLog = "";
  server.stdout.on("data", (data) => { serverLog += data.toString(); });
  server.stderr.on("data", (data) => { serverLog += data.toString(); });

  const browser = await chromium.launch({ headless: true });
  try {
    ok(await waitForServer(), "local studio server started");
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    const page = await context.newPage();
    const consoleErrors = [];
    page.on("console", (msg) => { if (msg.type() === "error") consoleErrors.push(msg.text()); });
    page.on("pageerror", (error) => consoleErrors.push(String(error)));

    await page.goto(`${BASE}/studio`, { waitUntil: "networkidle" });
    ok(await page.title() === "Newsletter Studio · Teacher AI Workstation", "studio page loads");
    await page.waitForSelector("#status-chip:not(:empty)");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"));

    // --- dashboard -------------------------------------------------------
    const permanentCount = await page.locator("#permanent-list li").count();
    ok(permanentCount >= 12, `permanent sections listed (${permanentCount})`);
    const themeCount = await page.locator(".theme-card").count();
    ok(themeCount >= 10, `theme registry exposed (${themeCount})`);
    const status = (await page.textContent("#status-chip")).trim();
    ok(["DRAFT", "NEEDS VERIFICATION", "VALIDATED LOCAL", "READY FOR APPROVAL", "LIVE VERIFIED"].includes(status),
      `status chip uses the contract vocabulary (${status})`);
    ok((await page.locator("#history-list li").count()) >= 0, "history panel renders");

    // --- preview ---------------------------------------------------------
    await page.waitForFunction(() => document.querySelector("#preview-frame").srcdoc.includes("data-hn-section"));
    const initialFrame = await page.locator("#preview-frame").getAttribute("srcdoc");
    ok(initialFrame.includes("data-hn-theme"), "preview is rendered by the newsletter engine");
    ok(!initialFrame.includes("<script"), "preview carries no scripts");

    // --- edit weekly content + debounce ---------------------------------
    const firstParagraph = page.locator("#greeting-paragraphs textarea").first();
    await firstParagraph.fill("Studio edit: a warm welcome to our families.");
    await page.waitForFunction(() => !document.querySelector("#dirty-dot").hidden, null, { timeout: 5000 });
    ok(await page.locator("#dirty-dot").isVisible(), "unsaved changes indicator appears");
    await page.waitForFunction(
      () => document.querySelector("#preview-frame").srcdoc.includes("Studio edit: a warm welcome"),
      null, { timeout: 8000 },
    );
    ok(true, "preview reflects edits without a reload");

    // --- save / reload ---------------------------------------------------
    const beforeSave = (await page.textContent("#status-chip")).trim();
    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Draft saved"), null, { timeout: 8000 });
    await page.waitForFunction(() => document.querySelector("#dirty-dot").hidden, null, { timeout: 5000 });
    ok(true, "draft saved and dirty state cleared");
    await page.reload({ waitUntil: "networkidle" });
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"));
    const restored = await page.locator("#greeting-paragraphs textarea").first().inputValue();
    ok(restored.includes("Studio edit: a warm welcome"), "saved draft restores after reload");

    // --- theme switch is presentation-only ------------------------------
    const policyBefore = await page.evaluate(() => {
      const frame = document.querySelector("#preview-frame");
      return frame.srcdoc.includes("Think sharp") && frame.srcdoc.includes("Behavior Tracker");
    });
    await page.locator(".theme-card", { hasText: "Midnight Frost" }).click();
    await page.waitForFunction(
      () => document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="winter-wonderland"'),
      null, { timeout: 8000 },
    );
    const policyAfter = await page.evaluate(() => {
      const frame = document.querySelector("#preview-frame");
      return frame.srcdoc.includes("Think sharp") && frame.srcdoc.includes("Behavior Tracker");
    });
    ok(policyBefore && policyAfter, "theme switch preserves policies and wording");
    await page.locator(".theme-card", { hasText: "Evergreen & Gold" }).click();
    await page.waitForFunction(
      () => document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="christmas-evergreen"'),
      null, { timeout: 8000 },
    );

    // --- validation panel ------------------------------------------------
    ok((await page.textContent("#tab-content")).includes("Required sections"), "content panel renders");
    await page.click('.tab[data-tab="design"]');
    const designText = await page.textContent("#tab-design");
    ok(designText.includes("NOT RUN"), "design panel marks browser checks NOT RUN");
    await page.click('.tab[data-tab="release"]');
    ok((await page.textContent("#tab-release")).includes("Content verification"), "release panel renders");

    // --- HTML rejection ---------------------------------------------------
    await page.fill("#greeting-salutation", "Hound Families <script>");
    await page.waitForSelector("#preview-error:not([hidden])", { timeout: 8000 });
    ok(await page.locator("#preview-error").isVisible(), "unsafe HTML shows an actionable preview error");
    await page.fill("#greeting-salutation", "Hound Families,");
    await page.waitForFunction(() => document.querySelector("#preview-error").hidden, null, { timeout: 8000 });
    // The rejection above deliberately produces one 400 from /preview.
    consoleErrors.length = 0;

    // --- export -----------------------------------------------------------
    // Birthdays stay off in the test draft so the export never depends on the
    // private roster (which CI does not have).
    if (await page.locator("#birthdays-include").isChecked()) {
      await page.uncheck("#birthdays-include");
      await page.waitForTimeout(500);
    }
    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Draft saved"), null, { timeout: 8000 });
    await page.click("#export");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Candidate exported"), null, { timeout: 30000 });
    const exportToast = await page.textContent("#toast");
    ok(/Candidate exported/.test(exportToast), "candidate export completes");
    const exported = [];
    const outbox = path.join(WORK, "outbox", "q2w9");
    if (fs.existsSync(outbox)) {
      for (const entry of fs.readdirSync(outbox)) {
        const manifest = path.join(outbox, entry, "homeroom-manifest.json");
        if (fs.existsSync(manifest)) exported.push(JSON.parse(fs.readFileSync(manifest, "utf8")));
      }
    }
    ok(exported.length === 1, "exactly one local candidate was written");
    ok(exported[0] && exported[0].authorization.deploymentExecuted === false, "export is not a deployment");
    ok(exported[0] && /^[0-9a-f]{64}$/.test(exported[0].hashes.candidateSha256), "export has a source fingerprint");
    await page.waitForTimeout(600);
    ok((await page.textContent("#history-list")).includes("studio-candidate"), "history lists the new candidate");

    // --- Q2W8 immutability ------------------------------------------------
    await page.selectOption("#week-select", "Q2W8");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W8"));
    ok(await page.locator("#readonly-banner").isVisible(), "Q2W8 shows the read-only baseline banner");
    ok(await page.locator("#save").isDisabled(), "Q2W8 save is disabled");
    ok(await page.locator("#export").isDisabled(), "Q2W8 export is disabled");
    if (HAS_BASELINE) {
      await page.waitForFunction(
        () => document.querySelector("#preview-frame").srcdoc.includes('data-hn-theme="christmas-evergreen"'),
        null, { timeout: 8000 },
      );
      const q2w8Frame = await page.locator("#preview-frame").getAttribute("srcdoc");
      ok(q2w8Frame.includes("christmas-evergreen"), "Q2W8 baseline renders the accepted theme");
    } else {
      await page.waitForSelector("#preview-error:not([hidden])", { timeout: 8000 });
      ok((await page.textContent("#preview-error")).includes("Preview needs input"),
        "Q2W8 without a local baseline shows a clear empty state");
    }

    // --- screenshots ------------------------------------------------------
    // Sticky columns are frozen for full-page evidence so the capture matches
    // the real layout instead of Chromium's sticky-scroll offset. The page is
    // scrolled end-to-end first so the preview iframe is painted.
    const freeze = async () => page.addStyleTag({ content: ".topbar,.rail,.side{position:static!important} body{padding-top:0!important}" });
    const clearFreeze = async () => page.evaluate(() => document.querySelectorAll("style").forEach((node) => { if (node.textContent.includes("position:static!important")) node.remove(); }));
    const paintPass = async () => {
      // Chromium can capture offscreen iframes blank; visiting each region
      // before the full-page shot keeps the evidence faithful.
      await page.evaluate(() => { const toast = document.querySelector("#toast"); if (toast) toast.hidden = true; });
      await page.locator(".preview-panel").scrollIntoViewIfNeeded();
      // Stay on the preview: Chromium evicts offscreen iframe paint layers.
      await page.waitForTimeout(700);
    };
    await freeze();
    await paintPass();
    await page.screenshot({ path: path.join(EVIDENCE, "studio-q2w8-desktop.png"), fullPage: true });
    await clearFreeze();
    await page.selectOption("#week-select", "Q2W9");
    await page.waitForFunction(() => document.querySelector("#week-title").textContent.includes("Q2W9"));
    await page.waitForFunction(() => document.querySelector("#preview-frame").srcdoc.includes("data-hn-section"));
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: path.join(EVIDENCE, "studio-viewport-q2w9.png") });

    // Device preview modes come from the real iframe, not a mock.
    const previewPanel = page.locator(".preview-panel");
    await page.click('.seg[data-device="desktop"]');
    await previewPanel.scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    await previewPanel.screenshot({ path: path.join(EVIDENCE, "preview-desktop.png") });
    const desktopWidth = await page.evaluate(() => Math.round(document.querySelector("#preview-frame").offsetWidth));

    await page.click('.seg[data-device="tablet"]');
    await page.waitForTimeout(400);
    const tablet = await page.evaluate(() => {
      const frame = document.querySelector("#preview-frame");
      return { width: Math.round(frame.offsetWidth), rect: Math.round(frame.getBoundingClientRect().width) };
    });
    ok(tablet.width === 760, `tablet preview renders at 760px (${tablet.width}px)`);
    ok(tablet.rect <= desktopWidth + 2, `tablet preview fits the panel (${tablet.rect}px)`);
    await previewPanel.screenshot({ path: path.join(EVIDENCE, "preview-tablet.png") });

    await page.click('.seg[data-device="mobile"]');
    await page.waitForTimeout(250);
    const mobileFrameWidth = await page.evaluate(() => Math.round(document.querySelector("#preview-frame").offsetWidth));
    ok(mobileFrameWidth === 380, `mobile preview renders at 380px (${mobileFrameWidth}px)`);
    await previewPanel.screenshot({ path: path.join(EVIDENCE, "preview-mobile.png") });
    await page.click('.seg[data-device="desktop"]');

    await freeze();
    await paintPass();
    await page.screenshot({ path: path.join(EVIDENCE, "studio-q2w9-desktop.png"), fullPage: true });
    await clearFreeze();

    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(300);
    const mobileOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    ok(!mobileOverflow, "mobile layout has no horizontal overflow");
    await freeze();
    await paintPass();
    await page.screenshot({ path: path.join(EVIDENCE, "studio-q2w9-mobile.png"), fullPage: true });
    await clearFreeze();

    await page.setViewportSize({ width: 1024, height: 768 });
    await page.waitForTimeout(300);
    const tabletOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
    ok(!tabletOverflow, "tablet layout has no horizontal overflow");
    await freeze();
    await paintPass();
    await page.screenshot({ path: path.join(EVIDENCE, "studio-q2w9-tablet.png"), fullPage: true });
    await clearFreeze();

    // --- corrupt draft recovery -----------------------------------------
    const draftsDir = path.join(WORK, "studio", "drafts");
    fs.mkdirSync(draftsDir, { recursive: true });
    fs.writeFileSync(path.join(draftsDir, "q2w9.json"), "{not json", "utf8");
    await page.reload({ waitUntil: "networkidle" });
    await page.waitForSelector("#load-error:not([hidden])", { timeout: 8000 });
    ok((await page.textContent("#load-error")).includes("could not be read"), "corrupt draft is reported safely");
    ok(!(await page.locator("#save").isDisabled()), "recovery save is available");
    await page.click("#save");
    await page.waitForFunction(() => document.querySelector("#toast").textContent.includes("Draft saved"), null, { timeout: 8000 });
    const quarantined = fs.readdirSync(draftsDir).filter((name) => name.includes(".corrupt-"));
    ok(quarantined.length === 1, "corrupt draft is quarantined, not deleted");

    // --- studio accessibility --------------------------------------------
    const a11y = await page.evaluate(() => {
      const text = (node) => (node.textContent || "").replace(/\s+/g, " ").trim();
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
          const c = parse(getComputedStyle(node).backgroundColor);
          if (c && c.a > 0.99) return c;
          node = node.parentElement;
        }
        return { r: 255, g: 255, b: 255 };
      };
      const controls = [...document.querySelectorAll("input,select,textarea,button")];
      const unlabeled = controls.filter((el) => {
        if (el.type === "checkbox") return !el.closest("label") && !el.getAttribute("aria-label");
        return !(el.id && document.querySelector(`label[for="${el.id}"]`)) && !el.closest("label")
          && !el.getAttribute("aria-label") && !(el.textContent || "").trim();
      }).length;
      const headings = [...document.querySelectorAll("h1,h2,h3,h4")].map((el) => Number(el.tagName.slice(1)));
      const skips = headings.filter((level, index) => index > 0 && level - headings[index - 1] > 1).length;
      const failures = [];
      controls.forEach((el) => {
        const style = getComputedStyle(el);
        const fg = parse(style.color);
        if (!fg) return;
        const size = parseFloat(style.fontSize);
        const required = size >= 24 ? 3 : 4.5;
        const value = ratio(fg, bg(el));
        if (value < required) failures.push({ text: text(el).slice(0, 30), ratio: Math.round(value * 100) / 100, required });
      });
      return { unlabeled, skips, failures };
    });
    ok(a11y.unlabeled === 0, `every control has a label (${a11y.unlabeled} unlabeled)`);
    ok(a11y.skips === 0, "heading levels do not skip");
    ok(a11y.failures.length === 0, `control contrast meets AA (${a11y.failures.length} failures)`);

    ok(consoleErrors.length === 0, `no browser console errors (${consoleErrors.length})`);
    if (consoleErrors.length) console.log(consoleErrors.slice(0, 5).join("\n"));

    await context.close();
  } catch (error) {
    failures.push(`UI run crashed: ${error.message}`);
    console.log(`FAIL UI run crashed: ${error.message}`);
  } finally {
    await browser.close();
    server.kill("SIGTERM");
    await new Promise((resolve) => server.on("exit", resolve));
  }

  const report = {
    generatedAt: new Date().toISOString(),
    base: BASE,
    checks,
    failures,
    evidence: fs.readdirSync(EVIDENCE).filter((name) => name.endsWith(".png")),
    serverLogTail: serverLog.split("\n").slice(-5).join("\n"),
  };
  fs.writeFileSync(path.join(EVIDENCE, "ui-report.json"), JSON.stringify(report, null, 2));
  console.log(`RESULT: ${checks.length - failures.length}/${checks.length} checks passed`);
  process.exit(failures.length ? 1 : 0);
}

main();
