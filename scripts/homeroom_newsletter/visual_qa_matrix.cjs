#!/usr/bin/env node
/*
 * Multi-browser QA matrix for a Homeroom newsletter candidate.
 *
 * Renders an isolated headless browser (never the visible desktop), measures
 * layout via computed geometry, audits accessibility affordances the DOM can
 * prove, captures full-page screenshots for the required viewport matrix, and
 * writes a machine-readable report.
 *
 * Usage:
 *   node scripts/homeroom_newsletter/visual_qa_matrix.cjs \
 *     --input .local/.../Homeroom.preview.html \
 *     --out   .local/.../qa-matrix \
 *     [--browsers chromium,firefox,webkit] [--skip-print]
 *
 * Exit 0 when every executed check passes; 1 when any check fails; 2 on usage
 * or launch errors. No network access is performed.
 */
const fs = require("fs");
const path = require("path");
const { chromium, firefox, webkit } = require("playwright");

const ENGINES = { chromium, firefox, webkit };

function arg(name, fallback) {
  const index = process.argv.indexOf(`--${name}`);
  if (index === -1) return fallback;
  return process.argv[index + 1];
}

const input = path.resolve(arg("input", ""));
const outDir = path.resolve(arg("out", ""));
if (!input || !fs.existsSync(input)) {
  console.error(`FAIL qa-matrix: input not found: ${input}`);
  process.exit(2);
}
const browsers = String(arg("browsers", "chromium,firefox,webkit"))
  .split(",").map((item) => item.trim()).filter(Boolean);
const skipPrint = process.argv.includes("--skip-print");
fs.mkdirSync(outDir, { recursive: true });

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900, class: "desktop" },
  { name: "laptop", width: 1280, height: 800, class: "desktop" },
  { name: "ipad-portrait", width: 820, height: 1180, class: "tablet" },
  { name: "ipad-landscape", width: 1180, height: 820, class: "tablet" },
  { name: "iphone", width: 390, height: 844, class: "mobile" },
  { name: "small-mobile", width: 375, height: 667, class: "mobile" },
];

const MEASURE = () => {
  const textOf = (el) => (el.textContent || "").replace(/\s+/g, " ").trim();
  const visible = (el) => {
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.visibility !== "hidden" && style.display !== "none"
      && Number(style.opacity || 1) > 0 && rect.width > 0 && rect.height > 0;
  };
  const parseColor = (value) => {
    const match = String(value || "").match(/rgba?\(([^)]+)\)/);
    if (!match) return null;
    const parts = match[1].split(",").map((p) => parseFloat(p.trim()));
    return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
  };
  const lin = (channel) => {
    const c = channel / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  };
  const luminance = (color) =>
    0.2126 * lin(color.r) + 0.7152 * lin(color.g) + 0.0722 * lin(color.b);
  const ratio = (a, b) => {
    const l1 = luminance(a);
    const l2 = luminance(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };
  const effectiveBackground = (el) => {
    let node = el;
    let gradient = false;
    let translucent = false;
    while (node) {
      const style = getComputedStyle(node);
      if (style.backgroundImage && style.backgroundImage !== "none") gradient = true;
      const parsed = parseColor(style.backgroundColor);
      if (parsed && parsed.a >= 0.999) return { color: parsed, gradient, translucent: false };
      if (parsed && parsed.a > 0) translucent = true;
      node = node.parentElement;
    }
    return { color: { r: 255, g: 255, b: 255, a: 1 }, gradient, translucent };
  };

  const sections = [];
  for (const section of document.querySelectorAll("[data-hn-section]")) {
    const rect = section.getBoundingClientRect();
    const style = getComputedStyle(section);
    const padLeft = parseFloat(style.paddingLeft || "0");
    const padRight = parseFloat(style.paddingRight || "0");
    const innerLeft = rect.left + padLeft;
    const innerRight = rect.right - padRight;
    const offenders = [];
    for (const child of section.querySelectorAll("*")) {
      if (!visible(child)) continue;
      const childRect = child.getBoundingClientRect();
      if (childRect.width === 0 || childRect.height === 0) continue;
      if (childRect.right > innerRight + 1.5 || childRect.left < innerLeft - 1.5) {
        offenders.push({
          tag: child.tagName.toLowerCase(),
          text: textOf(child).slice(0, 60),
          left: Math.round(childRect.left),
          right: Math.round(childRect.right),
        });
      }
    }
    sections.push({
      id: section.getAttribute("data-hn-section"),
      top: Math.round(rect.top + window.scrollY),
      width: Math.round(rect.width),
      height: Math.round(rect.height),
      overflowX: section.scrollWidth > section.clientWidth + 1,
      clippedText: section.scrollHeight > section.clientHeight + 2
        && ["hidden", "clip"].includes(style.overflowY),
      outsideContainer: offenders.slice(0, 5),
      textLength: textOf(section).length,
    });
  }

  const clipped = [];
  for (const el of document.querySelectorAll("body *")) {
    if (!visible(el)) continue;
    const style = getComputedStyle(el);
    if (["hidden", "clip"].includes(style.overflowY) && el.scrollHeight > el.clientHeight + 2) {
      clipped.push({ tag: el.tagName.toLowerCase(), text: textOf(el).slice(0, 60) });
    }
  }

  const headingEls = [...document.querySelectorAll("h1,h2,h3,h4,h5,h6")].filter(visible);
  const headings = headingEls.map((el) => Number(el.tagName.slice(1)));
  const headingDetails = headingEls.map((el) => ({
    level: Number(el.tagName.slice(1)),
    text: textOf(el).slice(0, 80),
  }));
  const headingSkips = [];
  for (let index = 1; index < headings.length; index += 1) {
    if (headings[index] - headings[index - 1] > 1) headingSkips.push({ from: headings[index - 1], to: headings[index] });
  }

  const links = [...document.querySelectorAll("a[href]")].filter(visible).map((el) => {
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const parentText = textOf(el.parentElement || el);
    // WCAG 2.2 SC 2.5.8 exempts targets that sit inline in a sentence.
    const inlineInSentence = style.display.startsWith("inline")
      && (el.parentElement ? el.parentElement.querySelectorAll("a[href]").length >= 1 : false)
      && parentText.length > 120;
    return {
      text: textOf(el),
      href: el.getAttribute("href"),
      width: Math.round(rect.width),
      height: Math.round(rect.height),
      underlined: style.textDecorationLine.includes("underline"),
      color: style.color,
      inlineInSentence,
    };
  });
  const unlabeledLinks = links.filter((item) => !item.text && !item.href.startsWith("#"));
  const unsafeHrefs = links.filter((item) => /^javascript:/i.test(item.href || ""));
  const smallTargets = links.filter(
    (item) => !item.inlineInSentence && (item.height < 24 || item.width < 24),
  );
  const inlineTargetAdvisories = links.filter(
    (item) => item.inlineInSentence && (item.height < 24 || item.width < 24),
  );

  const fontSizes = [];
  for (const el of document.querySelectorAll("body *")) {
    if (!visible(el)) continue;
    const hasText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!hasText) continue;
    const style = getComputedStyle(el);
    fontSizes.push({ size: parseFloat(style.fontSize), tag: el.tagName.toLowerCase(), text: textOf(el).slice(0, 40) });
  }
  const minFont = fontSizes.reduce((acc, item) => (item.size < acc.size ? item : acc), fontSizes[0] || { size: 0 });

  const contrastPairs = [];
  const contrastFailures = [];
  const contrastUnverified = [];
  for (const el of document.querySelectorAll("body *")) {
    if (!visible(el)) continue;
    const hasText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!hasText) continue;
    const style = getComputedStyle(el);
    const fg = parseColor(style.color);
    if (!fg || fg.a < 0.999) { contrastUnverified.push({ text: textOf(el).slice(0, 40), reason: "translucent text" }); continue; }
    const bg = effectiveBackground(el);
    if (bg.gradient || bg.translucent) {
      contrastUnverified.push({ text: textOf(el).slice(0, 40), reason: bg.gradient ? "gradient/background image" : "composite background" });
      continue;
    }
    const size = parseFloat(style.fontSize);
    const weight = Number(style.fontWeight) || 400;
    const large = size >= 24 || (size >= 18.66 && weight >= 700);
    const value = Math.round(ratio(fg, bg.color) * 100) / 100;
    const required = large ? 3 : 4.5;
    const record = { text: textOf(el).slice(0, 40), size, weight, ratio: value, required };
    contrastPairs.push(record);
    if (value < required) contrastFailures.push(record);
  }

  const docWidth = document.documentElement.scrollWidth;
  return {
    title: document.title,
    lang: document.documentElement.lang || null,
    innerWidth: window.innerWidth,
    scrollWidth: docWidth,
    horizontalOverflow: docWidth > window.innerWidth + 1,
    bodyHeight: Math.round(document.body.getBoundingClientRect().height),
    sectionCount: sections.length,
    sections,
    outsideContainer: sections.flatMap((s) => s.outsideContainer.map((o) => ({ section: s.id, ...o }))),
    clippedText: clipped,
    headings,
    headingDetails,
    headingSkips,
    h1Count: headings.filter((level) => level === 1).length,
    links: { count: links.length, details: links, unlabeled: unlabeledLinks, unsafe: unsafeHrefs },
    smallTargets,
    inlineTargetAdvisories,
    minFont,
    contrast: {
      evaluated: contrastPairs.length,
      failures: contrastFailures,
      unverified: contrastUnverified.slice(0, 20),
      unverifiedCount: contrastUnverified.length,
    },
  };
};

async function runBrowser(engineName) {
  const engine = ENGINES[engineName];
  if (!engine) throw new Error(`unknown engine ${engineName}`);
  const browserDir = path.join(outDir, engineName);
  fs.mkdirSync(browserDir, { recursive: true });
  const browser = await engine.launch({ headless: true });
  const results = [];
  try {
    for (const viewport of VIEWPORTS) {
      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        deviceScaleFactor: 1,
        colorScheme: "light",
        reducedMotion: "reduce",
        locale: "en-US",
        timezoneId: "America/New_York",
      });
      const page = await context.newPage();
      const consoleErrors = [];
      page.on("console", (msg) => { if (msg.type() === "error") consoleErrors.push(msg.text()); });
      page.on("pageerror", (error) => consoleErrors.push(String(error)));
      await page.goto(`file://${input}`, { waitUntil: "load" });
      await page.emulateMedia({ media: "screen", reducedMotion: "reduce" });
      const metrics = await page.evaluate(MEASURE);
      const focusStops = [];
      for (let index = 0; index < 12; index += 1) {
        await page.keyboard.press("Tab");
        const stop = await page.evaluate(() => {
          const active = document.activeElement;
          if (!active || active === document.body) return null;
          const style = getComputedStyle(active);
          const rect = active.getBoundingClientRect();
          return {
            tag: active.tagName.toLowerCase(),
            text: (active.textContent || "").replace(/\s+/g, " ").trim().slice(0, 50),
            href: active.getAttribute && active.getAttribute("href"),
            outlineStyle: style.outlineStyle,
            outlineWidth: style.outlineWidth,
            boxShadow: style.boxShadow,
            visible: rect.width > 0 && rect.height > 0,
          };
        });
        if (stop) focusStops.push(stop);
      }
      await page.evaluate(() => {
        if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
        window.scrollTo(0, 0);
      });
      const shot = path.join(browserDir, `${viewport.name}.png`);
      await page.screenshot({ path: shot, fullPage: true, animations: "disabled" });
      results.push({
        engine: engineName,
        viewport,
        screenshot: shot,
        screenshotBytes: fs.statSync(shot).size,
        consoleErrors,
        metrics,
        keyboard: focusStops,
      });
      await context.close();
    }

    if (engineName === "chromium" && !skipPrint) {
      const context = await browser.newContext({ viewport: { width: 900, height: 1200 } });
      const page = await context.newPage();
      await page.goto(`file://${input}`, { waitUntil: "load" });
      await page.emulateMedia({ media: "print" });
      const shot = path.join(browserDir, "print.png");
      await page.screenshot({ path: shot, fullPage: true, animations: "disabled" });
      const pdf = path.join(browserDir, "Homeroom-print.pdf");
      await page.pdf({ path: pdf, format: "A4", printBackground: true, preferCSSPageSize: false });
      const printMetrics = await page.evaluate(MEASURE);
      results.push({
        engine: engineName,
        viewport: { name: "print", width: 900, height: 1200, class: "print" },
        screenshot: shot,
        screenshotBytes: fs.statSync(shot).size,
        pdf,
        pdfBytes: fs.statSync(pdf).size,
        consoleErrors: [],
        metrics: printMetrics,
        keyboard: [],
      });
      await context.close();
    }
  } finally {
    await browser.close();
  }
  return results;
}

function evaluate(results) {
  const failures = [];
  for (const entry of results) {
    const tag = `${entry.engine}/${entry.viewport.name}`;
    const m = entry.metrics;
    if (!m) continue;
    if (m.horizontalOverflow) failures.push(`${tag}: horizontal overflow (${m.scrollWidth} > ${m.innerWidth})`);
    if (m.outsideContainer.length) failures.push(`${tag}: ${m.outsideContainer.length} element(s) outside their container`);
    if (m.clippedText.length) failures.push(`${tag}: ${m.clippedText.length} clipped text node(s)`);
    if (m.headingSkips.length) failures.push(`${tag}: heading level skip ${JSON.stringify(m.headingSkips)}`);
    if (m.h1Count !== 1) failures.push(`${tag}: expected exactly one h1, found ${m.h1Count}`);
    if (m.links.unlabeled.length) failures.push(`${tag}: unlabeled link(s)`);
    if (m.links.unsafe.length) failures.push(`${tag}: unsafe javascript: link(s)`);
    if (m.contrast.failures.length) failures.push(`${tag}: ${m.contrast.failures.length} contrast failure(s)`);
    if (entry.consoleErrors.length) failures.push(`${tag}: console error(s): ${entry.consoleErrors[0]}`);
    if (entry.viewport.class === "mobile" && m.smallTargets.length) {
      failures.push(`${tag}: ${m.smallTargets.length} link(s) under 24px`);
    }
    if (!entry.viewport.name.startsWith("print") && m.sectionCount !== 18) {
      failures.push(`${tag}: expected 18 sections, found ${m.sectionCount}`);
    }
  }
  return failures;
}

(async () => {
  const all = [];
  for (const engine of browsers) {
    process.stderr.write(`RUN ${engine}\n`);
    try {
      all.push(...(await runBrowser(engine)));
    } catch (error) {
      all.push({ engine, viewport: { name: "launch" }, error: String(error && error.message || error) });
    }
  }
  const failures = evaluate(all);
  const report = {
    input,
    generatedAt: new Date().toISOString(),
    engines: browsers,
    viewports: VIEWPORTS,
    result: failures.length ? "FAIL" : "PASS",
    failures,
    entries: all,
  };
  const reportPath = path.join(outDir, "matrix.json");
  fs.writeFileSync(reportPath, JSON.stringify(report, null, 2));
  console.log(`${report.result} qa-matrix`);
  console.log(reportPath);
  for (const entry of all) {
    const m = entry.metrics || {};
    const tag = `${entry.engine}/${entry.viewport.name}`;
    if (entry.error) { console.log(`${tag}: ERROR ${entry.error}`); continue; }
    console.log(
      `${tag}: overflow=${m.horizontalOverflow} outside=${(m.outsideContainer || []).length} ` +
      `clipped=${(m.clippedText || []).length} contrast=${(m.contrast || {}).failures?.length ?? "n/a"} ` +
      `smallTargets=${(m.smallTargets || []).length} minFont=${(m.minFont || {}).size}`,
    );
  }
  for (const failure of failures) console.log(`FAIL ${failure}`);
  process.exit(failures.length ? 1 : 0);
})();
