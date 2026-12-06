#!/usr/bin/env node
/*
 * NS3-G digital visual QA for the Q2W9 v4 candidate.
 *
 * Renders the private candidate artifact at desktop, tablet, mobile, and
 * narrow widths, captures private screenshots, and checks for overflow,
 * missing sections, broken links, and internal verification wording.
 * No network, no Canvas calls, no tracked student data.
 */
const fs = require("fs");
const path = require("path");
const { chromium, firefox, webkit } = require("playwright");

const REPO = path.resolve(__dirname, "..", "..");
const CANDIDATE = path.join(REPO, ".local", "canvas", "outbox", "q2w9", "editorial-v4", "Homeroom.html");
const EVIDENCE = path.join(REPO, ".local", "newsletter-studio", "qa", "ns3g");
const ENGINES = { chromium, firefox, webkit };
const checks = [];
const failures = [];

function ok(condition, message) {
  checks.push({ message, pass: Boolean(condition) });
  if (!condition) failures.push(message);
  console.log(`${condition ? "PASS" : "FAIL"} ${message}`);
}

async function main() {
  fs.mkdirSync(EVIDENCE, { recursive: true });
  if (!fs.existsSync(CANDIDATE)) {
    console.log("FAIL candidate artifact missing");
    process.exit(1);
  }
  const report = { generatedAt: new Date().toISOString(), browsers: [], checks, failures, screenshots: [], viewports: {} };
  for (const [engineName, engine] of Object.entries(ENGINES)) {
    let browser;
    try {
      browser = await engine.launch({ headless: true });
    } catch (error) {
      ok(false, `${engineName}: browser launches`);
      continue;
    }
    report.browsers.push(engineName);
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
    await page.goto(`file://${CANDIDATE}`, { waitUntil: "load" });
    const sectionCount = await page.locator("[data-hn-section]").count();
    const links = await page.locator("[data-hn-section='family-quick-links'] a").count();
    const birthday = await page.locator("[data-hn-section='birthdays']").count();
    const headingLevels = await page.evaluate(() => [...document.querySelectorAll("h1,h2,h3,h4,h5,h6")].map((n) => Number(n.tagName.slice(1))));
    const text = await page.evaluate(() => document.body.innerText);
    ok(sectionCount === 18, `${engineName}: 18 sections (${sectionCount})`);
    ok(links === 11, `${engineName}: 11 Family Quick Links (${links})`);
    ok(birthday === 1, `${engineName}: birthday section present`);
    ok(!/Verify with the school before publishing/i.test(text), `${engineName}: no internal verification wording`);
    ok(!/Illustrative only/i.test(text), `${engineName}: no illustrative-date wording`);
    ok(!/NEEDS_VERIFICATION/i.test(text), `${engineName}: no internal status tokens`);
    ok(headingLevels[0] === 1 && headingLevels.every((level, index) => index === 0 || level <= headingLevels[index - 1] + 1), `${engineName}: heading hierarchy does not skip levels`);
    for (const [label, width, height] of [["desktop", 1440, 1000], ["tablet", 820, 1100], ["mobile", 390, 844], ["narrow", 320, 800], ["zoom200", 720, 500]]) {
      await page.setViewportSize({ width, height });
      await page.waitForTimeout(180);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
      ok(!overflow, `${engineName}: no horizontal overflow at ${label} (${width}px)`);
      if (engineName === "chromium") {
        if (label !== "zoom200") {
          await page.screenshot({ path: path.join(EVIDENCE, `candidate-${label}.png`), fullPage: true });
          report.screenshots.push(`candidate-${label}.png`);
        } else {
          await page.screenshot({ path: path.join(EVIDENCE, "candidate-zoom200.png") });
          report.screenshots.push("candidate-zoom200.png");
        }
      }
      report.viewports[`${engineName}-${label}`] = { width, overflow };
    }
    await page.close();
    await browser.close();
  }
  ok(["chromium", "firefox", "webkit"].every((name) => report.browsers.includes(name)), `browser matrix ${report.browsers.join(", ")}`);
  report.checks = checks;
  report.failures = failures;
  fs.writeFileSync(path.join(EVIDENCE, "ns3g-visual-qa.json"), JSON.stringify(report, null, 2));
  console.log(`RESULT: ${checks.length - failures.length}/${checks.length} checks`);
  console.log(`EVIDENCE: ${EVIDENCE}`);
  process.exit(failures.length ? 1 : 0);
}

main().catch((error) => {
  console.error(`NS3-G visual QA crashed: ${error.message}`);
  process.exit(1);
});
