#!/usr/bin/env node
/*
 * NS3-E print certification against synthetic fixtures.
 *
 * Generates deterministic local print fixtures (no owner roster, no student
 * data), renders each to US Letter PDF with isolated headless Chromium, and
 * runs the existing NS3-C page-image certifier.
 *
 * Local only. Writes under .local (untracked).
 */
const fs = require("fs");
const path = require("path");
const { spawnSync } = require("child_process");
const { chromium } = require("playwright");

const REPO = path.resolve(__dirname, "..", "..");
const WORK = path.join(REPO, ".local", "tmp", "ns3e-print");
const FIXTURES = path.join(WORK, "fixtures");
const EVIDENCE = path.join(REPO, ".local", "newsletter-studio", "qa", "ns3e-print");
const checks = [];
const failures = [];

function ok(condition, message) {
  checks.push({ message, pass: Boolean(condition) });
  if (!condition) failures.push(message);
  console.log(`${condition ? "PASS" : "FAIL"} ${message}`);
}

async function main() {
  fs.rmSync(WORK, { recursive: true, force: true });
  fs.mkdirSync(FIXTURES, { recursive: true });
  fs.mkdirSync(EVIDENCE, { recursive: true });

  const generated = spawnSync("python3", ["tests/newsletter_studio/make_print_fixtures.py", FIXTURES], { cwd: REPO, encoding: "utf8" });
  ok(generated.status === 0, `synthetic print fixtures generated (${generated.stderr.trim().slice(0, 120)})`);
  if (generated.status !== 0) return finish({});

  const manifestPath = path.join(FIXTURES, "manifest.json");
  const manifest = fs.existsSync(manifestPath) ? JSON.parse(fs.readFileSync(manifestPath, "utf8")) : {};
  const fixtures = manifest.fixtures || manifest;
  const names = Object.keys(fixtures);
  ok(names.length >= 4, `fixture set present (${names.join(", ")})`);

  const browser = await chromium.launch({ headless: true });
  const report = { generatedAt: new Date().toISOString(), fixtures: {}, checks, failures };

  for (const name of names) {
    const record = fixtures[name];
    const htmlPath = record.path;
    if (!fs.existsSync(htmlPath)) { ok(false, `${name}: fixture HTML exists`); continue; }
    const pdfPath = path.join(EVIDENCE, `print-${name}.pdf`);
    const jsonPath = path.join(EVIDENCE, `print-${name}.json`);
    const page = await browser.newPage();
    await page.goto(`file://${htmlPath}`, { waitUntil: "load" });
    const sectionCount = await page.locator("[data-hn-section]").count();
    ok(sectionCount > 0, `${name}: print document contains canonical sections (${sectionCount})`);
    await page.pdf({
      path: pdfPath, format: "Letter", printBackground: true,
      margin: { top: "0.40in", bottom: "0.42in", left: "0.42in", right: "0.42in" },
    });
    await page.close();

    const certified = spawnSync("python3.12", [
      "-m", "scripts.newsletter_studio.print_certify",
      "--pdf", pdfPath, "--out", path.join(EVIDENCE, `print-${name}-pages`), "--json", jsonPath,
    ], { cwd: REPO, encoding: "utf8" });
    let data = {};
    if (fs.existsSync(jsonPath)) data = JSON.parse(fs.readFileSync(jsonPath, "utf8"));
    const size = data.pageSize || {};
    const letter = Math.abs((size.width || 0) - 612) <= 1 && Math.abs((size.height || 0) - 792) <= 1;
    ok(certified.status === 0 && data.status === "PASS", `${name}: page certification PASS (${(data.pageDetail || []).length} pages)`);
    ok(letter, `${name}: US Letter (${size.width}x${size.height}pt)`);
    ok((data.findings || []).length === 0, `${name}: no clipping, blank pages, or tiny text (${(data.findings || []).join("; ")})`);
    report.fixtures[name] = {
      description: record.description,
      sections: sectionCount,
      pages: (data.pageDetail || []).length,
      pageSize: size,
      pageSize: data.pageSize,
      status: data.status,
      findings: data.findings || [],
      pdf: path.relative(REPO, pdfPath),
    };
  }
  await browser.close();
  finish(report);
}

function finish(report) {
  report.checks = checks;
  report.failures = failures;
  fs.writeFileSync(path.join(EVIDENCE, "certification.json"), JSON.stringify(report, null, 2));
  console.log(`RESULT: ${checks.length - failures.length}/${checks.length} checks`);
  console.log(`EVIDENCE: ${EVIDENCE}`);
  process.exit(failures.length ? 1 : 0);
}

main().catch((error) => {
  console.error(`NS3-E print certification crashed: ${error.message}`);
  failures.push(`crash: ${error.message}`);
  finish({});
});
