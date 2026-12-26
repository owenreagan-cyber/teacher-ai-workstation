// ZIP places, weather details and the dev scan "start engine" path. Static renders and pure functions only.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const zipMain = require("../out/shared/zip.js");
const { US_ZIP_TABLE } = require("../out/main/zip-table.js");
const { placeFromZip } = require("../out/shared/settings.js");
const { toWeather } = require("../out/shared/home.js");
const { WeatherCard } = require("../out-test/renderer/Today.js");
const { PlaceEditor } = require("../out-test/renderer/Settings.js");
const { DevScanPanel, isEngineOff } = require("../out-test/renderer/DevScan.js");

const h = React.createElement;
const text = (html) => html.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");

test("the bundled table finds Owen's ZIPs, and ZIP+4 works", () => {
  const sims = zipMain.zipLookupResult(US_ZIP_TABLE, "27880");
  assert.equal(sims.ok, true);
  assert.ok(Math.abs(sims.latitude - 35.73) < 0.05 && Math.abs(sims.longitude + 78.08) < 0.05, JSON.stringify(sims));
  const clayton = zipMain.zipLookupResult(US_ZIP_TABLE, " 27520-1234 ");
  assert.equal(clayton.ok, true);
  assert.equal(clayton.zip, "27520");
  assert.ok(Math.abs(clayton.latitude - 35.61) < 0.05 && Math.abs(clayton.longitude + 78.48) < 0.05);
  assert.ok(US_ZIP_TABLE.length > 500_000, "the whole table is bundled");
  assert.ok(zipMain.parseZipTable(US_ZIP_TABLE).size > 33_000, "and nearly every entry parses");
});

test("bad ZIPs get plain-words errors and nothing is guessed", () => {
  for (const bad of ["", "1234", "123456", "abcde", "27880x", null, undefined, 27880, "27 880"]) {
    const r = zipMain.zipLookupResult(US_ZIP_TABLE, bad);
    assert.equal(r.ok, false, String(bad));
    assert.match(r.error, /5-digit US ZIP/);
  }
  const missing = zipMain.zipLookupResult(US_ZIP_TABLE, "00000");
  assert.equal(missing.ok, false);
  assert.match(missing.error, /not in the built-in list/);
});

test("damaged entries in a table are skipped, never turned into places", () => {
  const m = zipMain.parseZipTable("27880x;12345999,5;12345;54321,12;99999-91.0,10.0;11111-90.5,10;22222-45.5,-190;33333-45.5,-100.25;44444-90.0,180.0");
  assert.deepEqual([...m.keys()].sort(), ["33333", "44444"]);
  assert.deepEqual(m.get("33333"), { latitude: -45.5, longitude: -100.25 });
});

test("placeFromZip builds a place, names it from the ZIP when no name is typed, and explains failures", async () => {
  const lookup = async (z) => zipMain.zipLookupResult(US_ZIP_TABLE, z);
  const home = await placeFromZip("Home", "27880", lookup);
  assert.equal(home.name, "Home");
  assert.ok(Math.abs(home.latitude - 35.73) < 0.05);
  assert.equal((await placeFromZip("  ", "27520", lookup)).name, "ZIP 27520");
  assert.match(await placeFromZip("Home", "nope", lookup), /5-digit US ZIP/);
  assert.match(await placeFromZip("Home", "27880", undefined), /not available/);
  assert.match(await placeFromZip("Home", "27880", async () => { throw new Error("boom"); }), /lookup failed/);
  assert.match(await placeFromZip("x".repeat(61), "27880", lookup), /at most 60/);
  assert.match(await placeFromZip("Home", "27880", async () => undefined), /gave no answer/);
  assert.equal(await placeFromZip("Home", "27880", async () => ({ ok: false })), "That ZIP could not be found.");
  assert.equal(zipMain.zipLookupResult(US_ZIP_TABLE, "27880" + " ".repeat(100)).ok, false, "a long string is never a ZIP");
});

test("the add-a-place form asks for a ZIP first and keeps coordinates under Advanced", () => {
  const form = (advanced) => text(renderToStaticMarkup(h(PlaceEditor, { initial: { name: "", latitude: "", longitude: "" }, saving: false, saveLabel: "Add", advanced })));
  const zip = form(false);
  assert.ok(zip.includes("ZIP code") && zip.includes("Advanced: coordinates") && !zip.includes("Latitude"), zip);
  const adv = form(true);
  assert.ok(adv.includes("Latitude") && adv.includes("Longitude") && adv.includes("Use a ZIP code") && !adv.includes("ZIP code Advanced"), adv);
});

const weather = (extra = {}) => ({
  place: "Sims, NC", temp_f: 68, feels_like_f: 67, conditions: "partly cloudy", is_day: true, high_f: 74, low_f: 55,
  rain_chance_pct: 20, wind_mph: 7, days: [{ date: "2026-10-01", label: "today", high_f: 74, low_f: 55, rain_chance_pct: 20, conditions: "overcast" }],
  sunrise: "7:13 AM", sunset: "6:58 PM",
  hourly: [{ time: "2 PM", temp_f: 68, rain_chance_pct: 5, conditions: "clear", is_day: true }, { time: "3 PM", temp_f: 69, rain_chance_pct: 10, conditions: "clear", is_day: false }],
  ...extra,
});

test("weather details are optional extras: present, absent or damaged never hides the card", () => {
  const ok = toWeather(weather());
  assert.equal(ok.hourly.length, 2);
  assert.equal(ok.sunrise, "7:13 AM");
  assert.deepEqual(ok.hourly.map((x) => x.is_day), [true, false]);
  assert.equal(toWeather(weather({ hourly: [{ time: "2 PM", temp_f: 68, rain_chance_pct: 5, conditions: "clear" }] })).hourly[0].is_day, null, "an older cos without is_day");
  assert.deepEqual(toWeather(weather({ hourly: [{ time: "2 PM", temp_f: 68, rain_chance_pct: 5, conditions: "clear", is_day: "yes" }] })).hourly, [], "a damaged flag drops the extras only");
  const older = toWeather(weather({ hourly: undefined, sunrise: undefined, sunset: undefined }));
  assert.deepEqual([older.hourly, older.sunrise, older.sunset], [[], null, null]);
  const damaged = toWeather(weather({ hourly: [{ time: "2 PM", temp_f: "hot", conditions: "x" }] }));
  assert.ok(damaged, "the card itself still shows");
  assert.deepEqual(damaged.hourly, []);
  assert.equal(toWeather(weather({ temp_f: "hot" })), null, "the core facts are still checked");
  assert.equal(toWeather(weather({ hourly: Array(13).fill({ time: "2 PM", temp_f: 1, rain_chance_pct: 1, conditions: "x" }) })).hourly.length, 0);
});

const section = (data) => ({ status: "current", generated_at: "2026-10-01T14:30:00-04:00", interval_s: 900, reason: null, data });
const now = new Date("2026-10-01T18:31:00Z");

test("clicking the weather card opens the hourly view, sun times, wind and daily rain", () => {
  const closed = text(renderToStaticMarkup(h(WeatherCard, { section: section(toWeather(weather())), now })));
  assert.ok(closed.includes("Details") && !closed.includes("Sunrise") && !closed.includes("Hourly"), closed);
  const open = renderToStaticMarkup(h(WeatherCard, { section: section(toWeather(weather())), now, initialOpen: true }));
  const t = text(open);
  for (const want of ["Feels like", "67°", "Wind", "7 mph", "Sunrise", "7:13 AM", "Sunset", "6:58 PM", "Next 2 hours", "Now", "3 PM", "69°", "20% rain", "Hide details"]) {
    assert.ok(t.includes(want), want);
  }
  assert.match(open, /aria-expanded="true"/);
  assert.match(open, /aria-label="Hourly forecast"/);
  assert.ok(!/aria-label="Weather details/.test(open), "the visible text names the button");
  const noHourly = { ...toWeather(weather()), hourly: undefined, sunrise: undefined, sunset: undefined };
  assert.doesNotThrow(() => renderToStaticMarkup(h(WeatherCard, { section: section(noHourly), now, initialOpen: true })), "data not made by toWeather still renders");
});

test("an older Master Chief with no details says so instead of showing an empty panel", () => {
  const t = text(renderToStaticMarkup(h(WeatherCard, { section: section(toWeather(weather({ hourly: undefined, sunrise: undefined, sunset: undefined }))), now, initialOpen: true })));
  assert.ok(t.includes("More detail appears after the next refresh"), t);
});

test("a scan that cannot start because the engine is off offers one button to start it", () => {
  assert.equal(isEngineOff("Development scan requires a running cosd"), true);
  assert.equal(isEngineOff("Tasks require a running cosd"), false);
  assert.equal(isEngineOff("Approve at least one development folder before scanning."), false);
  const bridge = { devScanRoots: async () => ({ ok: true, roots: ["/p"] }), devScanAddRoot: async () => ({ ok: true, roots: [] }),
    devScanRemoveRoot: async () => ({ ok: true, roots: [] }), devScanRun: async () => ({ ok: false, error: "x", error_kind: "usage" }) };
  const on = text(renderToStaticMarkup(h(DevScanPanel, { bridge, initialRoots: ["/p"], initialEngineOff: true })));
  assert.ok(on.includes("background engine isn't running") && on.includes("Start engine and scan"), on);
  const off = text(renderToStaticMarkup(h(DevScanPanel, { bridge, initialRoots: ["/p"] })));
  assert.ok(!off.includes("Start engine and scan"));
});
