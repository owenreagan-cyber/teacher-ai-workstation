#!/usr/bin/env node
/*
 * Isolated headless visual QA for a Homeroom newsletter candidate.
 *
 * Runs Chromium headless (never the visible desktop), captures desktop /
 * tablet / mobile / print screenshots, and reports layout overflow, clipped
 * text, small tap targets, tall sections, and sampled WCAG contrast.
 *
 * Usage:
 *   node scripts/homeroom_newsletter/visual_qa.cjs \
 *     --input .local/.../Homeroom.preview.html \
 *     --out   .local/.../visual-qa
 */
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

function arg(name, fallback) {
  const index = process.argv.indexOf(`--${name}`);
  if (index === -1) return fallback;
  return process.argv[index + 1];
}

const input = path.resolve(arg("input", ""));
const outDir = path.resolve(arg("out", ""));
if (!input || !fs.existsSync(input)) {
  console.error(`FAIL visual-qa: input not found: ${input}`);
  process.exit(2);
}
fs.mkdirSync(outDir, { recursive: true });

const viewports = [
  { name: "desktop", width: 1280, height: 900 },
  { name: "laptop", width: 1024, height: 768 },
  { name: "tablet", width: 834, height: 1112 },
  { name: "mobile", width: 390, height: 844 },
];

const contrastScript = () => {
  const parse = (value) => {
    if (!value) return null;
    if (/^#[0-9a-f]{6}$/i.test(value)) {
      return {
        r: parseInt(value.slice(1, 3), 16),
        g: parseInt(value.slice(3, 5), 16),
        b: parseInt(value.slice(5, 7), 16),
        a: 1,
      };
    }
    const match = value.match(/rgba?\(([^)]+)\)/);
    if (!match) return null;
    const parts = match[1].split(",").map((part) => parseFloat(part.trim()));
    return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 };
  };
  const channel = (v) => {
    const s = v / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  const lum = (rgb) => 0.2126 * channel(rgb.r) + 0.7152 * channel(rgb.g) + 0.0722 * channel(rgb.b);
  const blend = (top, bottom) => ({
    r: top.r * top.a + bottom.r * (1 - top.a),
    g: top.g * top.a + bottom.g * (1 - top.a),
    b: top.b * top.a + bottom.b * (1 - top.a),
    a: 1,
  });
  const effectiveBackground = (element) => {
    let current = element;
    let background = { r: 255, g: 255, b: 255, a: 1 };
    const stack = [];
    while (current) {
      const explicit = current.dataset ? current.dataset.contrastBg : null;
      if (explicit) {
        const base = parse(explicit);
        if (base) stack.push(base);
        break;
      }
      const color = parse(getComputedStyle(current).backgroundColor);
      if (color && color.a > 0) stack.push(color);
      current = current.parentElement;
    }
    for (let i = stack.length - 1; i >= 0; i -= 1) background = blend(stack[i], background);
    return background;
  };
  const ratio = (a, b) => {
    const l1 = lum(a);
    const l2 = lum(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };

  const selectors = "h1,h2,h3,p,li,a,span";
  const nodes = Array.from(document.querySelectorAll(selectors));
  const failures = [];
  let sampled = 0;
  for (const node of nodes) {
    const text = (node.textContent || "").trim();
    if (!text) continue;
    const style = getComputedStyle(node);
    if (style.display === "none" || style.visibility === "hidden") continue;
    const color = parse(style.color);
    if (!color) continue;
    const background = effectiveBackground(node);
    const foreground = color.a < 1 ? blend(color, background) : color;
    const value = ratio(foreground, background);
    sampled += 1;
    const size = parseFloat(style.fontSize);
    const bold = parseInt(style.fontWeight, 10) >= 700;
    const large = size >= 24 || (bold && size >= 18.66);
    const minimum = large ? 3.0 : 4.5;
    if (value + 0.01 < minimum) {
      failures.push({
        tag: node.tagName.toLowerCase(),
        text: text.slice(0, 60),
        ratio: Number(value.toFixed(2)),
        minimum,
        fontSize: size,
        color: style.color,
      });
    }
  }
  return { sampled, failures };
};

(async () => {
  const browser = await chromium.launch({ headless: true });
  const report = {
    input,
    generatedAt: new Date().toISOString(),
    engine: "chromium-headless",
    viewports: {},
    print: {},
    result: "PASS",
  };

  try {
    for (const viewport of viewports) {
      const context = await browser.newContext({
        viewport: { width: viewport.width, height: viewport.height },
        deviceScaleFactor: 1,
      });
      const page = await context.newPage();
      await page.goto(`file://${input}`, { waitUntil: "load" });
      await page.waitForTimeout(150);

      const metrics = await page.evaluate(() => {
        const doc = document.documentElement;
        const sections = Array.from(document.querySelectorAll("[data-hn-section]")).map((node) => ({
          id: node.getAttribute("data-hn-section"),
          width: Math.round(node.getBoundingClientRect().width),
          height: Math.round(node.getBoundingClientRect().height),
          scrollWidth: node.scrollWidth,
          clientWidth: node.clientWidth,
          text: (node.textContent || "").trim().slice(0, 40),
        }));
        const links = Array.from(document.querySelectorAll("a")).map((node) => {
          const rect = node.getBoundingClientRect();
          return {
            text: (node.textContent || "").trim().slice(0, 50),
            width: Math.round(rect.width),
            height: Math.round(rect.height),
            display: getComputedStyle(node).display,
          };
        });
        const clipped = Array.from(document.querySelectorAll("*")).filter((node) => {
          const style = getComputedStyle(node);
          if (style.overflow !== "hidden" && style.overflowY !== "hidden") return false;
          if (node.children.length > 0) return false;
          return node.scrollHeight > node.clientHeight + 2 || node.scrollWidth > node.clientWidth + 2;
        }).map((node) => ({
          tag: node.tagName.toLowerCase(),
          text: (node.textContent || "").trim().slice(0, 50),
        }));
        return {
          innerWidth: window.innerWidth,
          scrollWidth: doc.scrollWidth,
          horizontalOverflow: doc.scrollWidth > window.innerWidth + 1,
          headingCount: document.querySelectorAll("h1,h2,h3").length,
          linkCount: document.querySelectorAll("a").length,
          sections,
          links,
          clipped,
        };
      });

      const contrast = await page.evaluate(contrastScript);
      const shot = path.join(outDir, `${viewport.name}.png`);
      await page.screenshot({ path: shot, fullPage: true });

      const wideSections = metrics.sections.filter((s) => s.scrollWidth > s.clientWidth + 1);
      const smallTargets = metrics.links.filter(
        (l) => l.display === "inline-block" && (l.height < 44 || l.width < 44)
      );
      const tallSections = metrics.sections.filter((s) => s.height > 1200);
      const viewportReport = {
        viewport,
        screenshot: shot,
        metrics,
        contrast,
        wideSections,
        smallTargets,
        tallSections,
        result:
          metrics.horizontalOverflow || wideSections.length || contrast.failures.length
            ? "FAIL"
            : (smallTargets.length || tallSections.length || metrics.clipped.length ? "WARN" : "PASS"),
      };
      report.viewports[viewport.name] = viewportReport;
      if (viewportReport.result === "FAIL") report.result = "FAIL";
      else if (viewportReport.result === "WARN" && report.result !== "FAIL") report.result = "WARN";
      await context.close();
    }

    // Print view + PDF.
    const printContext = await browser.newContext({ viewport: { width: 900, height: 1200 } });
    const printPage = await printContext.newPage();
    await printPage.goto(`file://${input}`, { waitUntil: "load" });
    await printPage.emulateMedia({ media: "print" });
    await printPage.waitForTimeout(150);
    const printShot = path.join(outDir, "print.png");
    await printPage.screenshot({ path: printShot, fullPage: true });
    const pdfPath = path.join(outDir, "Homeroom-print.pdf");
    await printPage.pdf({ path: pdfPath, format: "A4", printBackground: true });
    const printMetrics = await printPage.evaluate(() => ({
      innerWidth: window.innerWidth,
      scrollWidth: document.documentElement.scrollWidth,
      horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
    }));
    report.print = {
      screenshot: printShot,
      pdf: pdfPath,
      metrics: printMetrics,
      result: printMetrics.horizontalOverflow ? "FAIL" : "PASS",
    };
    if (printMetrics.horizontalOverflow) report.result = "FAIL";
    await printContext.close();
  } finally {
    await browser.close();
  }

  const reportPath = path.join(outDir, "visual-qa.json");
  fs.writeFileSync(reportPath, JSON.stringify(report, null, 2));
  console.log(`${report.result} visual-qa`);
  console.log(reportPath);
  for (const [name, data] of Object.entries(report.viewports)) {
    console.log(
      `${name}: ${data.result} overflow=${data.metrics.horizontalOverflow} ` +
      `wideSections=${data.wideSections.length} smallTargets=${data.smallTargets.length} ` +
      `tallSections=${data.tallSections.length} contrastFailures=${data.contrast.failures.length} ` +
      `clipped=${data.metrics.clipped.length}`
    );
  }
  console.log(`print: ${report.print.result} overflow=${report.print.metrics.horizontalOverflow}`);
  process.exit(report.result === "FAIL" ? 2 : 0);
})().catch((error) => {
  console.error(`FAIL visual-qa: ${error.stack || error}`);
  process.exit(2);
});
