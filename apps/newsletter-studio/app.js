/* Newsletter Studio 3.0 — NS3-B Advanced Theme & Design Studio.
   Local drafts, previews, and custom themes only. No Canvas calls, no raw HTML
   injection. Every preview is rendered by the canonical Homeroom engine. */
"use strict";

const TOKEN = (document.querySelector('meta[name="studio-token"]') || {}).content || "";
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const DESIGN_FIELDS = [
  "typography", "density", "background", "sectionAccent", "border",
  "divider", "ornament", "dateLayout", "quickLinks", "motto", "footer",
  "heroAlign", "radius", "headingTracking",
];

const FIELD_LABELS = {
  typography: {
    "editorial-serif": "Editorial Serif",
    "festive-display": "Festive Display",
    "warm-sans": "Warm Sans",
    "modern-sans": "Modern Sans",
    "classic-print": "Classic Print",
    "elegant-serif": "Elegant Serif",
  },
  density: { compact: "Compact", comfortable: "Comfortable", spacious: "Spacious" },
  background: { solid: "Solid", wash: "Soft wash", paper: "Paper", crisp: "Crisp white" },
  sectionAccent: { "left-rule": "Left rule", "top-rule": "Top rule", badge: "Accent bar", none: "None" },
  border: { hairline: "Hairline", soft: "Soft", defined: "Defined", none: "None" },
  divider: { gradient: "Gradient", hairline: "Hairline", double: "Double rule", none: "None" },
  ornament: { minimal: "Minimal", balanced: "Balanced", festive: "Festive" },
  dateLayout: { grid: "Grid", list: "List", magazine: "Magazine" },
  quickLinks: { "dark-panel": "Dark panel", "light-panel": "Light panel", outline: "Outline" },
  motto: { band: "Banner band", card: "Card", outline: "Outline" },
  footer: { centered: "Centered", rule: "Rule", split: "Split" },
  heroAlign: { center: "Centered", left: "Left aligned" },
  radius: { soft: "Soft", square: "Square", round: "Rounded" },
  headingTracking: { normal: "Normal", airy: "Airy" },
};

const PALETTE = [
  ["background", "Page background"],
  ["cardSurface", "Card surface"],
  ["heading", "Heading"],
  ["headingAccent", "Accent heading"],
  ["bannerSolid", "Banner solid"],
  ["link", "Link"],
  ["border", "Border"],
  ["primaryText", "Body text"],
  ["secondaryText", "Secondary text"],
];

const state = {
  week: "Q2W9",
  weekRecord: null,
  weeks: [],
  readOnly: false,
  draft: null,
  saved: "",
  summary: null,
  themes: [],
  customThemes: [],
  layouts: [],
  designOptions: null,
  themeStore: null,
  designQa: null,
  monthlyDefault: null,
  previewTimer: null,
  previewSeq: 0,
  device: "desktop",
  booted: false,
  designWorking: null,
  customWorking: { id: null, label: "", baseThemeId: "classic-school", tokens: null, design: {} },
  selectedCustomId: null,
  preparation: null,
  events: [],
  lastPreview: null,
  lastFetchMs: null,
  performance: [],
  publishing: null,
  readiness: null,
  lastPreflight: null,
};

/* ------------------------------------------------------------------ helpers */

function clone(value) {
  return JSON.parse(JSON.stringify(value === undefined ? null : value));
}

function hex6(value) {
  const text = String(value || "");
  if (/^#[0-9a-fA-F]{3}$/.test(text)) {
    return `#${text[1]}${text[1]}${text[2]}${text[2]}${text[3]}${text[3]}`.toUpperCase();
  }
  return /^#[0-9a-fA-F]{6}$/.test(text) ? text.toUpperCase() : "#000000";
}

function deepMerge(base, override) {
  const result = clone(base || {});
  Object.entries(override || {}).forEach(([key, value]) => {
    if (value && typeof value === "object" && !Array.isArray(value) && result[key] && typeof result[key] === "object") {
      result[key] = deepMerge(result[key], value);
    } else {
      result[key] = clone(value);
    }
  });
  return result;
}

function serialise(draft) {
  const copy = clone(draft || {});
  ["savedAt", "revision", "history", "schemaVersion", "status"].forEach((key) => delete copy[key]);
  return JSON.stringify(copy);
}

function themePayload(working) {
  const theme = working.theme || {};
  return {
    id: theme.customId || theme.id,
    overrides: theme.overrides && Object.keys(theme.overrides).length ? clone(theme.overrides) : null,
  };
}

function payloadFor(working) {
  const draft = state.draft;
  return {
    theme: themePayload(working),
    layout: working.layout,
    design: clone(working.design || {}),
    teacherGreeting: draft.teacherGreeting,
    importantDates: draft.importantDates,
    birthdays: { include: draft.birthdays.include !== false },
    teacherNote: draft.teacherNote,
    holidayTrackOut: draft.holidayTrackOut,
    sectionsToHighlight: draft.sectionsToHighlight || ["important-dates"],
  };
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", "X-Teacher-Workstation-Token": TOKEN },
    ...options,
  });
  let body = {};
  try { body = await response.json(); } catch (_) { /* empty */ }
  if (!response.ok) {
    const error = new Error(body.error || `Request failed (${response.status})`);
    error.code = body.code;
    error.status = response.status;
    throw error;
  }
  return body;
}

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => { node.hidden = true; }, 4600);
}

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  Object.entries(attrs).forEach(([key, value]) => {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "value") node.value = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, "");
    else if (value !== false && value !== null && value !== undefined) node.setAttribute(key, value);
  });
  (Array.isArray(children) ? children : [children]).forEach((child) => {
    if (child === null || child === undefined) return;
    node.append(typeof child === "string" ? document.createTextNode(child) : child);
  });
  return node;
}

/* ------------------------------------------------------------------ design state */

function themeRecord(id) {
  return state.themes.find((item) => item.id === id) || null;
}

function layoutRecord(id) {
  return state.layouts.find((item) => item.id === id) || state.layouts[0] || null;
}

function designFromDraft() {
  const draft = state.draft || {};
  const theme = draft.theme || {};
  const customId = theme.customId || null;
  const knownCustom = customId && state.customThemes.some((item) => item.id === customId);
  return {
    layout: draft.layout || (state.designOptions && state.designOptions.defaultLayoutId) || "classic-editorial",
    design: clone(draft.design || {}),
    theme: {
      id: knownCustom ? customId : (theme.id || "classic-school"),
      customId: knownCustom ? customId : null,
      label: theme.label || (themeRecord(knownCustom ? customId : theme.id) || {}).label || "",
      overrides: clone(theme.overrides || {}),
    },
  };
}

function syncDesignWorking() {
  state.designWorking = designFromDraft();
  state.selectedCustomId = state.designWorking.theme.customId;
}

function designDirty() {
  if (!state.designWorking || !state.draft) return false;
  return JSON.stringify(state.designWorking) !== JSON.stringify(designFromDraft());
}

function designValue(key) {
  const working = state.designWorking;
  if (!working) return "";
  if (working.design[key] !== undefined) return working.design[key];
  const record = themeRecord(working.theme.customId || working.theme.id);
  if (record && record.design && record.design[key] !== undefined) return record.design[key];
  const layout = layoutRecord(working.layout);
  if (layout && layout.design && layout.design[key] !== undefined) return layout.design[key];
  return "";
}

function effectiveTokens() {
  const working = state.designWorking || designFromDraft();
  const record = themeRecord(working.theme.customId || working.theme.id);
  return deepMerge((record && record.tokens) || {}, working.theme.overrides || {});
}

function setDesignField(key, value) {
  if (!state.designWorking) return;
  if (value === "" || value === null) delete state.designWorking.design[key];
  else state.designWorking.design[key] = value;
  updateDesignState();
  schedulePreview();
}

function setOverride(token, value) {
  if (!state.designWorking) return;
  state.designWorking.theme.overrides = state.designWorking.theme.overrides || {};
  state.designWorking.theme.overrides[token] = value;
  updateDesignState();
  schedulePreview();
}

function updateDesignState() {
  const dirty = designDirty();
  const chip = $("#design-preview-chip");
  if (chip) chip.hidden = !dirty;
  const label = $("#design-state");
  const apply = $("#design-apply");
  const discard = $("#design-discard");
  if (label) {
    label.classList.toggle("is-previewing", dirty);
    label.classList.toggle("is-saved", !dirty);
    label.textContent = dirty ? "Previewing unsaved design" : "Matches saved draft";
  }
  if (apply) apply.disabled = state.readOnly || !dirty;
  if (discard) discard.disabled = state.readOnly || !dirty;
  const hint = $("#design-hint");
  if (hint) {
    hint.textContent = dirty
      ? "These edits are temporary. Apply design to attach them to this week, then Save draft to persist them."
      : "Theme and layout selections apply immediately. Advanced edits preview safely until you apply them.";
  }
}

/* ------------------------------------------------------------------ preview */

function applyDevice() {
  const wrap = $("#preview-frame-wrap");
  const frame = $("#preview-frame");
  if (!wrap || !frame) return;
  const available = Math.max(280, wrap.clientWidth - 20);
  const width = state.device === "tablet" ? 760
    : state.device === "mobile" ? 380
      : state.device === "print" ? 816
        : available;
  const height = state.device === "print" ? 900 : 700;
  const scale = Math.min(1, available / width);
  frame.className = `preview-frame device-${state.device}`;
  frame.style.width = `${width}px`;
  frame.style.height = `${height}px`;
  frame.style.transformOrigin = "top center";
  frame.style.transform = scale < 1 ? `scale(${scale})` : "none";
  wrap.style.height = `${Math.round(height * scale + 20)}px`;
}

function schedulePreview() {
  markDirty();
  clearTimeout(state.previewTimer);
  state.previewTimer = setTimeout(refreshPreview, 320);
}

function scheduleDesignPreview() {
  clearTimeout(state.previewTimer);
  state.previewTimer = setTimeout(refreshPreview, 260);
}

function previewDesign() {
  updateDesignState();
  scheduleDesignPreview();
}

async function refreshPreview() {
  if (!state.draft) return;
  const sequence = ++state.previewSeq;
  const started = performance.now();
  try {
    const result = await api("/api/newsletter/preview", {
      method: "POST",
      body: JSON.stringify({ week: state.week, draft: payloadFor(state.designWorking || designFromDraft()) }),
    });
    if (sequence !== state.previewSeq) return; // a newer request already won
    state.lastFetchMs = Math.round((performance.now() - started) * 10) / 10;
    state.lastPreview = result;
    state.summary = result.summary;
    state.performance.push({
      at: new Date().toISOString(),
      device: state.device,
      fetchMs: state.lastFetchMs,
      totalMs: (result.timings && result.timings.totalMs) || null,
    });
    state.performance = state.performance.slice(-30);
    window.__studioPreviewDone = sequence;
    window.__studioLastTiming = {
      at: new Date().toISOString(),
      fetchMs: state.lastFetchMs,
      totalMs: (result.timings && result.timings.totalMs) || null,
      device: state.device,
    };
    window.__studioPerf = state.performance;
    renderReadiness(result.summary, result.generatedAt);
    if (!result.html) {
      $("#preview-frame").srcdoc = "";
      const box = $("#preview-error");
      box.hidden = false;
      box.textContent = `Preview needs input: ${result.summary.error || "add weekly content to render."}`;
      $("#preview-meta").textContent = "Nothing to render yet.";
      return;
    }
    $("#preview-error").hidden = true;
    renderPreview(result);
  } catch (error) {
    if (sequence !== state.previewSeq) return;
    state.lastPreview = null;
    $("#preview-frame").srcdoc = "";
    const box = $("#preview-error");
    box.hidden = false;
    box.textContent = `Preview unavailable: ${error.message}`;
    $("#preview-meta").textContent = "Rendering failed — fix the inputs below.";
  }
}

function renderPreview(result) {
  const printMode = state.device === "print";
  $("#preview-frame").srcdoc = (printMode ? result.printPreview : result.preview) || "";
  const layout = layoutRecord((result.design && result.design.layoutId) || (result.layout || ""));
  const label = layout ? layout.label : (result.layout || "Layout");
  const edition = printMode ? "Compact print edition · US Letter" : label;
  $("#preview-meta").textContent = `${result.week.title} · ${edition} · ${new Date(result.generatedAt).toLocaleTimeString()}`;
  const line = $("#preview-design-line");
  if (line && result.fingerprint) {
    line.textContent = `Content hash ${String(result.fingerprint.contentHash).slice(0, 12)} · ${result.fingerprint.sectionCount} sections · ${result.fingerprint.linkCount} links. Digital and print editions share this fingerprint.`;
  }
  const perf = $("#preview-performance-line");
  if (perf) {
    const timings = result.timings || {};
    perf.textContent = `Preview render ${timings.totalMs ?? "?"} ms · round trip ${state.lastFetchMs ?? "?"} ms · fetched ${new Date(result.generatedAt).toLocaleTimeString()}`;
  }
}

/* ------------------------------------------------------------------ load */

async function loadWeek(week) {
  $("#load-error").hidden = true;
  try {
    const data = await api(`/api/newsletter/state?week=${encodeURIComponent(week)}`);
    state.week = data.week.code;
    state.weekRecord = data.week;
    state.weeks = data.weeks;
    state.readOnly = data.readOnly;
    state.draft = data.draft;
    state.themes = data.themes || [];
    state.customThemes = data.customThemes || [];
    state.layouts = data.layouts || [];
    state.designOptions = data.designOptions;
    state.themeStore = data.themeStore;
    state.designQa = data.designQa;
    state.preparation = data.preparation;
    state.events = (data.preparation && data.preparation.events) || [];
    state.monthlyDefault = data.monthlyDefault;
    state.saved = serialise(data.draft);
    state.summary = data.summary;
    syncDesignWorking();
    populateWeeks();
    renderHeader(data);
    renderPermanent(data.registrySections);
    renderGreeting();
    renderDates();
    renderHoliday();
    renderClosing();
    renderThemes();
    renderLayouts();
    renderPalette();
    renderDesignControls();
    renderCustomThemes();
    renderDashboard();
    $("#birthdays-include").checked = data.draft.birthdays.include !== false;
    applyReadOnly();
    renderReadiness(data.summary, data.draft.savedAt);
    renderHistory(data.history);
    if (data.themeStore) {
      const box = $("#theme-store-warning");
      box.hidden = false;
      box.textContent = data.themeStore.message;
    } else {
      $("#theme-store-warning").hidden = true;
    }
    if (data.corruption) {
      const box = $("#load-error");
      box.hidden = false;
      box.textContent = `${data.corruption.message} Saving now replaces it.`;
      state.saved = "__corrupt__";
    }
    updateDesignState();
    markDirty();
    applyDevice();
    refreshPreview();
    if (!data.corruption) loadPreparation();
    loadPublishing();
    loadReadiness();
    state.booted = true;
  } catch (error) {
    const box = $("#load-error");
    box.hidden = false;
    box.textContent = `Could not load ${week}: ${error.message}`;
  }
}

function populateWeeks() {
  const select = $("#week-select");
  const current = state.weeks.find((item) => item.code === state.week);
  select.innerHTML = "";
  ["Q1", "Q2", "Q3", "Q4"].forEach((quarter) => {
    const items = state.weeks.filter((item) => `Q${item.quarter}` === quarter);
    if (!items.length) return;
    const group = el("optgroup", { label: `Quarter ${quarter.slice(1)}` });
    items.forEach((item) => {
      const start = new Date(`${item.start}T12:00:00`);
      const short = `${start.toLocaleString("en-US", { month: "short" })} ${start.getDate()}`;
      group.append(el("option", {
        value: item.code,
        text: `${item.code} · ${short}${item.readOnly ? " · baseline" : ""}${item.hasDraft ? " · draft" : ""}`,
      }));
    });
    select.append(group);
  });
  select.value = state.week;
  select.setAttribute("aria-label", current ? `${current.code} ${current.display}` : "Week");
}

function renderHeader(data) {
  $("#week-title").textContent = data.week.title;
  $("#week-dates").textContent = `${data.week.display} · Q${data.week.quarter} Week ${data.week.week}`;
  $("#readonly-banner").hidden = !data.readOnly;
  const chip = $("#status-chip");
  chip.textContent = data.summary.status;
  chip.className = `chip chip-${data.summary.status.toLowerCase().replace(/\s+/g, "-")}`;
}

function renderPermanent(sections) {
  const list = $("#permanent-list");
  list.innerHTML = "";
  const permanent = (sections || []).filter((item) => item.classification === "PERMANENT");
  permanent.forEach((section) => {
    list.append(el("li", { text: section.name, title: "Protected by the newsletter standard" }));
  });
}

function renderHistory(items) {
  const list = $("#history-list");
  list.innerHTML = "";
  if (!items.length) {
    list.append(el("li", {}, [el("span", { class: "muted", text: "No local drafts or candidates yet." })]));
    return;
  }
  items.forEach((item) => {
    const left = el("div", {}, [
      el("span", { text: item.label }),
      el("small", { text: `${item.kind.toUpperCase()} · ${item.at ? new Date(item.at).toLocaleString() : "unknown time"}` }),
      item.sha256 ? el("code", { text: item.sha256.slice(0, 12) }) : null,
    ]);
    list.append(el("li", {}, [
      left,
      el("span", {
        class: `state ${item.result === "PASS" ? "PASS" : "WARN"}`,
        text: item.result || "—",
      }),
    ]));
  });
}

/* ------------------------------------------------------------------ NS3-C preparation */

function statusChip(status) {
  const value = String(status || "NOT_RUN");
  const label = value.replace(/_/g, " ");
  return el("span", { class: `status-chip ${value}`, text: label });
}

function formatComparisonValue(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string") return value.length > 180 ? `${value.slice(0, 177)}…` : value;
  if (Array.isArray(value)) {
    const text = value.map((item) => {
      if (item && typeof item === "object" && item.event) return `${item.event} (${item.dateLabel || "date"})`;
      return String(item);
    }).join(" · ");
    return text.length > 220 ? `${text.slice(0, 217)}…` : `${value.length} item(s): ${text}`;
  }
  if (typeof value === "object") {
    if (value.id) return `${value.id}${value.customId ? ` (${value.customId})` : ""}`;
    if (Array.isArray(value.paragraphs)) {
      const first = value.paragraphs.find((item) => String(item).trim()) || "";
      return `${value.paragraphs.length} paragraph(s)${value.title ? ` · ${value.title}` : ""}${first ? ` · ${first}` : ""}`;
    }
    if (value.lead || value.items) {
      const items = Array.isArray(value.items) ? value.items : [];
      return `${items.length} item(s)${value.lead ? ` · ${value.lead}` : ""}${items.length ? ` · ${items[0]}` : ""}`;
    }
    return JSON.stringify(value).slice(0, 220);
  }
  return String(value);
}

function themeById(id) {
  return state.themes.find((theme) => theme.id === id) || null;
}

function renderDashboard() {
  const grid = $("#dashboard-grid");
  if (!grid) return;
  grid.innerHTML = "";
  const prep = state.preparation || {};
  const eventSummary = prep.eventSummary || {};
  const summary = state.summary || {};
  const sections = summary.sections || {};
  const week = state.weekRecord || {};
  const suggestion = prep.themeSuggestion || {};
  const theme = themeById(suggestion.customId || suggestion.id) || null;
  const layout = layoutRecord((state.draft || {}).layout);
  const cards = [
    ["Week", week.title || state.week, `${week.display || ""}${prep.calendar && prep.calendar.instructionalDays ? ` · ${prep.calendar.instructionalDays.length} instructional days` : ""}`],
    ["Content", `${sections.found || 0} sections`, `${sections.required || 0} required · ${(sections.missing || []).length} missing`],
    ["Events", `${eventSummary.verified || 0} verified`, `${eventSummary.needsVerification || 0} need review · ${eventSummary.conflicts || 0} conflict(s)`],
    ["Theme", theme ? theme.label : (suggestion.id || "—"), `${layout ? layout.label : "Classic Editorial"} · ${suggestion.source || "monthly-default"}`],
    ["Preview", "Digital + Print", "Compact US Letter edition uses the same fingerprint"],
    ["Readiness", summary.status || "DRAFT", `Events: ${eventSummary.readiness || "NOT RUN"}`],
  ];
  cards.forEach(([label, value, detail]) => {
    grid.append(el("div", { class: "dash-card" }, [
      el("h3", { text: label }),
      el("strong", { text: value }),
      el("small", { text: detail }),
    ]));
  });
  const unavailable = (prep.sources || []).filter((source) => source.status === "SOURCE_UNAVAILABLE");
  const hint = $("#dashboard-hint");
  if (hint) {
    const bits = [];
    if (prep.missing && prep.missing.length) bits.push(`Still missing: ${prep.missing.join(", ")}.`);
    if (unavailable.length) bits.push(`Source unavailable: ${unavailable.map((source) => source.label).join(", ")}.`);
    if (prep.replaceRequired) bits.push("Populated teacher fields differ from the imported proposal; review the comparison before replacing.");
    hint.textContent = bits.join(" ") || "Use Prepare draft to refresh importing, then review events before exporting.";
  }
  ["prepare-draft", "review-events", "edit-content", "jump-preview", "save-dashboard", "export-dashboard"].forEach((id) => {
    const button = $(`#${id}`);
    if (button) button.disabled = state.readOnly && id !== "review-events" && id !== "edit-content" && id !== "jump-preview";
  });
}

function renderPreparation() {
  const prep = state.preparation;
  const sourceList = $("#source-list");
  const days = $("#calendar-days");
  const suggestion = $("#theme-suggestion");
  const comparison = $("#prep-comparison");
  if (!prep) return;
  sourceList.innerHTML = "";
  (prep.sources || []).forEach((source) => {
    sourceList.append(el("div", { class: "source-card" }, [
      el("strong", { text: source.label || source.id }),
      statusChip(source.status),
      el("small", { text: source.detail || "" }),
      source.sourceTimestamp ? el("small", { text: `Observed ${new Date(source.sourceTimestamp).toLocaleString()}` }) : null,
      source.sourceFingerprint ? el("small", { text: `Fingerprint ${String(source.sourceFingerprint).slice(0, 16)}` }) : null,
    ]));
  });
  days.innerHTML = "";
  ((prep.calendar && prep.calendar.days) || []).forEach((day) => {
    days.append(el("div", { class: `calendar-day${day.instructional ? "" : " is-noninstructional"}` }, [
      el("strong", { text: `${day.weekday} ${day.date.slice(5)}` }),
      el("small", { text: day.status }),
    ]));
  });
  suggestion.innerHTML = "";
  const theme = themeById((prep.themeSuggestion || {}).customId || (prep.themeSuggestion || {}).id);
  if (theme) {
    suggestion.append(el("span", { class: "swatch", "aria-hidden": "true" }, [
      el("span", { style: `background:${theme.swatch.banner}` }),
      el("span", { style: `background:${theme.swatch.surface}` }),
      el("span", { style: `background:${theme.swatch.accent}` }),
    ]));
  }
  suggestion.append(
    el("div", {}, [
      el("strong", { text: theme ? theme.label : ((prep.themeSuggestion || {}).id || "—") }),
      el("small", {
        class: "muted",
        text: `${(prep.themeSuggestion || {}).source || "monthly-default"}${(prep.themeSuggestion || {}).fromWeek ? ` · from ${prep.themeSuggestion.fromWeek}` : ""}`,
      }),
    ]),
    el("button", {
      class: "btn secondary", type: "button", text: "Use suggested theme",
      disabled: state.readOnly || !theme,
      onclick: () => { if (theme) selectTheme(theme); },
    }),
  );
  comparison.innerHTML = "";
  (prep.comparison || []).forEach((item) => {
    comparison.append(el("div", { class: "comparison-item" }, [
      el("header", {}, [
        el("strong", { text: item.label }),
        item.wouldReplace ? statusChip("WARN") : statusChip("PASS"),
        el("span", { class: "muted", text: item.wouldReplace ? "Would replace populated work" : item.changed ? "Will import" : "No change" }),
      ]),
      el("div", { class: "comparison-values" }, [
        el("div", { class: "current" }, [
          el("div", { class: "label", text: "Current" }),
          el("div", { text: formatComparisonValue(item.current) }),
        ]),
        el("div", { class: "proposed" }, [
          el("div", { class: "label", text: "Proposed" }),
          el("div", { text: formatComparisonValue(item.proposed) }),
        ]),
      ]),
    ]));
  });
  const replaceWrap = $("#replace-confirm-wrap");
  if (replaceWrap) replaceWrap.hidden = !prep.replaceRequired;
  const merge = $("#prep-merge");
  const replace = $("#prep-replace");
  if (merge) merge.disabled = state.readOnly;
  if (replace) replace.disabled = state.readOnly || (prep.replaceRequired && !$("#replace-confirm").checked);
  const status = $("#prep-status");
  if (status) {
    status.textContent = `${prep.hasStoredDraft ? "Existing draft found." : "No saved draft yet."} Source plan: ${(prep.sourcePlan || {}).source || "none"}. Events: ${(prep.eventSummary || {}).readiness || "NOT RUN"}. ${prep.missing && prep.missing.length ? `Missing: ${prep.missing.join(", ")}.` : "Required draft fields are present."}`;
  }
}

function eventStatusClass(status) {
  if (status === "VERIFIED") return "is-verified";
  if (status === "CONFLICT") return "is-conflict";
  if (status === "SOURCE_UNAVAILABLE") return "is-unavailable";
  return "";
}

function renderEvents() {
  const summary = $("#event-summary");
  const list = $("#event-list");
  if (!summary || !list) return;
  const prep = state.preparation || {};
  const eventSummary = prep.eventSummary || {};
  summary.innerHTML = "";
  [
    ["Verified", eventSummary.verified || 0, "VERIFIED"],
    ["Needs review", eventSummary.needsVerification || 0, "NEEDS_VERIFICATION"],
    ["Conflicts", eventSummary.conflicts || 0, "CONFLICT"],
    ["Not applicable", eventSummary.notApplicable || 0, "NOT_APPLICABLE"],
    ["Sources unavailable", eventSummary.unavailableSources || 0, "SOURCE_UNAVAILABLE"],
  ].forEach(([label, count, status]) => {
    summary.append(el("span", { class: "event-summary-item", title: label }, [
      statusChip(status),
      el("strong", { text: String(count) }),
    ]));
  });
  list.innerHTML = "";
  if (!state.events.length) {
    list.append(el("p", { class: "hint", text: "No events were found in an authorized local source for this week. Calendar context may still be available above." }));
    return;
  }
  state.events.forEach((event) => {
    const approved = event.approval && event.approval.status === "APPROVED";
    const issues = [...(event.conflicts || []), ...(event.warnings || [])]
      .filter((issue) => !approved || issue.severity === "FAIL");
    const card = el("div", { class: `event-card ${eventStatusClass(event.verification)}` }, [
      el("header", {}, [
        el("strong", { text: event.title }),
        statusChip(event.verification),
        event.contextOnly ? el("span", { class: "muted", text: "Context only" }) : null,
      ]),
      el("div", { class: "event-meta" }, [
        el("span", { text: `${event.effectiveStart}${event.effectiveEnd !== event.effectiveStart ? ` – ${event.effectiveEnd}` : ""}` }),
        event.effectiveTime ? el("span", { text: event.effectiveTime }) : null,
        el("span", { text: event.source }),
        el("span", { text: event.timezone }),
      ]),
      el("div", { class: "event-evidence" }, [
        `Evidence: ${event.sourcePath || "local source"} · fingerprint ${String(event.sourceFingerprint || "").slice(0, 16)} · version ${String(event.versionHash || "").slice(0, 12)}`,
      ]),
      event.approval ? el("div", { class: "event-approval" }, [
        `Teacher decision: ${event.approval.status}${event.approval.stale ? " · STALE, re-review required" : ""}${event.approval.note ? ` · ${event.approval.note}` : ""}`,
      ]) : null,
      issues.length ? el("ul", { class: "event-issues" }, issues.map((issue) => {
        const resolved = approved && issue.severity === "FAIL";
        return el("li", {
          class: resolved ? "is-resolved" : "",
          text: `${resolved ? "RESOLVED" : (issue.severity || "WARN")}: ${issue.message || issue.code}`,
        });
      })) : null,
    ]);
    const actions = el("div", { class: "event-actions" });
    const addAction = (label, action, extra = {}) => {
      actions.append(el("button", {
        class: "btn ghost", type: "button", text: label,
        disabled: state.readOnly,
        onclick: () => reviewEvent(event.eventId, action, extra),
      }));
    };
    if (event.verification !== "NOT_APPLICABLE") addAction("Approve", "approve");
    addAction("Exclude", "exclude");
    addAction("Request correction", "request-correction");
    addAction("Reopen", "reopen");
    card.append(actions);
    if (event.verification === "CONFLICT") {
      const start = el("input", { type: "date", id: `resolve-start-${event.eventId}`, value: event.effectiveStart, "aria-label": `Resolved start date for ${event.title}` });
      const end = el("input", { type: "date", id: `resolve-end-${event.eventId}`, value: event.effectiveEnd, "aria-label": `Resolved end date for ${event.title}` });
      card.append(el("div", { class: "resolve-form" }, [
        el("label", {}, ["Resolved start", start]),
        el("label", {}, ["Resolved end", end]),
        el("button", {
          class: "btn secondary", type: "button", text: "Resolve dates",
          disabled: state.readOnly,
          onclick: () => reviewEvent(event.eventId, "resolve", {
            resolution: { start: start.value, end: end.value, time: event.effectiveTime || "", note: $("#event-note").value },
          }),
        }),
      ]));
    }
    list.append(card);
  });
}

async function loadPreparation() {
  try {
    const data = await api(`/api/newsletter/prepare?week=${encodeURIComponent(state.week)}`);
    state.preparation = data;
    state.events = data.events || [];
    $("#preparation-error").hidden = true;
    renderDashboard();
    renderPreparation();
    renderEvents();
    renderReadiness(state.summary, data.generatedAt);
  } catch (error) {
    const box = $("#preparation-error");
    box.hidden = false;
    box.textContent = `Preparation sources unavailable: ${error.message}`;
  }
}

function eventDateLabel(start, end) {
  const months = ["", "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"];
  const first = new Date(`${start}T12:00:00`);
  const last = new Date(`${end || start}T12:00:00`);
  const weekday = first.toLocaleDateString("en-US", { weekday: "long" }).toUpperCase();
  if (start === (end || start)) return `${weekday}, ${months[first.getMonth() + 1]} ${first.getDate()}`;
  if (first.getMonth() === last.getMonth()) return `${months[first.getMonth() + 1]} ${first.getDate()}–${last.getDate()}`;
  return `${months[first.getMonth() + 1]} ${first.getDate()} – ${months[last.getMonth() + 1]} ${last.getDate()}`;
}

function monthDay(iso) {
  const months = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const date = new Date(`${iso}T12:00:00`);
  return `${months[date.getMonth() + 1]} ${date.getDate()}`;
}

function applyTrackOutProse(text, event, resolution) {
  const value = String(text || "");
  if (!/track\s*out/i.test(value)) return value;
  const oldStart = monthDay(event.start);
  const oldEnd = monthDay(event.end);
  const newStart = monthDay(resolution.start);
  const newEnd = monthDay(resolution.end || resolution.start);
  return value.split(oldStart).join(newStart).split(oldEnd).join(newEnd);
}

function applyResolutionToDraft(event, resolution) {
  if (!event || !resolution || !resolution.start) return false;
  const label = eventDateLabel(resolution.start, resolution.end || resolution.start);
  const title = String(event.title || "").trim().toLowerCase();
  const group = state.events.filter((item) => String(item.title || "").trim().toLowerCase() === title);
  const oldEvents = group.length ? group : [event];
  let changed = false;
  (state.draft.importantDates || []).forEach((entry) => {
    if (String(entry.event || "").trim().toLowerCase() === title) {
      entry.dateLabel = label;
      entry.verificationRequired = false;
      oldEvents.forEach((source) => {
        if (entry.note) entry.note = applyTrackOutProse(entry.note, source, resolution);
      });
      changed = true;
    }
  });
  const holiday = state.draft.holidayTrackOut || {};
  ["lead", "closing"].forEach((key) => {
    if (holiday[key]) {
      let next = holiday[key];
      oldEvents.forEach((source) => { next = applyTrackOutProse(next, source, resolution); });
      if (next !== holiday[key]) { holiday[key] = next; changed = true; }
    }
  });
  if (Array.isArray(holiday.items)) {
    holiday.items = holiday.items.map((item) => {
      let next = item;
      oldEvents.forEach((source) => { next = applyTrackOutProse(next, source, resolution); });
      if (next !== item) changed = true;
      return next;
    });
  }
  if (changed) {
    renderDates();
    renderHoliday();
    markDirty();
    schedulePreview();
  }
  return changed;
}

async function reviewEvent(eventId, action, extra = {}) {
  try {
    const body = {
      week: state.week,
      eventId,
      action,
      note: $("#event-note").value || "",
      ...(extra.resolution ? { resolution: extra.resolution } : {}),
    };
    const data = await api("/api/newsletter/event", { method: "POST", body: JSON.stringify(body) });
    state.events = data.events || [];
    if (state.preparation) {
      state.preparation.events = data.events || [];
      state.preparation.eventSummary = data.summary || state.preparation.eventSummary;
      state.preparation.sources = data.sources || state.preparation.sources;
      state.preparation.calendar = data.calendar || state.preparation.calendar;
    }
    renderEvents();
    renderDashboard();
    $("#event-status").textContent = `Event review recorded: ${action.replace("-", " ")}.`;
    if (action === "resolve" && extra.resolution) {
      const event = state.events.find((item) => item.eventId === eventId);
      const changed = applyResolutionToDraft(event, extra.resolution);
      toast(changed ? "Resolution recorded. Save draft to update the newsletter." : "Resolution recorded.");
      return;
    }
    await loadPreparation();
    toast("Event review saved locally.");
  } catch (error) {
    $("#event-status").textContent = `Event review failed: ${error.message}`;
    toast(`Event review failed: ${error.message}`);
  }
}

async function applyPreparation(decision) {
  try {
    $("#preparation-error").hidden = true;
    const confirmReplace = $("#replace-confirm").checked;
    const result = await api("/api/newsletter/prepare", {
      method: "POST",
      body: JSON.stringify({ week: state.week, decision, confirmReplace }),
    });
    if (result.applied === false) {
      toast("Preparation proposal discarded.");
      return;
    }
    state.draft = { ...result.draft };
    state.saved = serialise(state.draft);
    syncDesignWorking();
    renderThemes();
    renderLayouts();
    renderPalette();
    renderDesignControls();
    renderGreeting();
    renderDates();
    renderHoliday();
    renderClosing();
    markDirty();
    renderReadiness(result.summary, result.savedAt);
    await loadPreparation();
    refreshPreview();
    toast(decision === "replace" ? "Draft replaced with imported content." : "Draft prepared with merge-only imports.");
  } catch (error) {
    const box = $("#preparation-error");
    box.hidden = false;
    box.textContent = error.message;
    toast(`Preparation failed: ${error.message}`);
  }
}

function scrollToPanel(id) {
  const node = document.getElementById(id);
  if (node) node.scrollIntoView({ behavior: "smooth", block: "start" });
}

/* ------------------------------------------------------------------ content editor */

function markDirty() {
  if (!state.draft) return;
  const dirty = serialise(state.draft) !== state.saved;
  $("#dirty-dot").hidden = !dirty;
  $("#save").disabled = state.readOnly || !dirty;
  $("#revert").disabled = state.readOnly || !dirty;
  updateDesignState();
}

function paragraphEditor(container, values, onChange) {
  container.innerHTML = "";
  values.forEach((value, index) => {
    const textarea = el("textarea", { rows: "3", maxlength: "1600", "aria-label": `Paragraph ${index + 1}` });
    textarea.value = value;
    textarea.addEventListener("input", () => {
      values[index] = textarea.value;
      onChange();
    });
    const remove = el("button", {
      class: "icon-btn", type: "button", title: "Remove paragraph", "aria-label": "Remove paragraph",
      text: "×",
      onclick: () => {
        values.splice(index, 1);
        paragraphEditor(container, values, onChange);
        onChange();
      },
    });
    container.append(el("div", { class: "para" }, [textarea, remove]));
  });
}

function renderGreeting() {
  const greeting = state.draft.teacherGreeting;
  $("#greeting-salutation").value = greeting.salutation || "";
  paragraphEditor($("#greeting-paragraphs"), greeting.paragraphs, () => {
    greeting.salutation = $("#greeting-salutation").value;
    schedulePreview();
  });
}

function renderClosing() {
  const note = state.draft.teacherNote;
  $("#closing-title").value = note.title || "";
  paragraphEditor($("#closing-paragraphs"), note.paragraphs, () => {
    note.title = $("#closing-title").value;
    schedulePreview();
  });
}

function renderDates() {
  const container = $("#date-rows");
  container.innerHTML = "";
  state.draft.importantDates.forEach((item, index) => {
    const row = el("div", { class: "date-row" });
    const field = (label, key, placeholder, wide) => {
      const input = el("input", { type: "text", value: item[key] || "", placeholder, maxlength: key === "note" ? "240" : "120" });
      input.addEventListener("input", () => { item[key] = input.value; schedulePreview(); });
      return el("label", { class: wide ? "wide" : "" }, [label, input]);
    };
    row.append(field("Date label", "dateLabel", "TUESDAY, DECEMBER 15"));
    row.append(field("Event", "event", "Twinkle Tuesday"));
    row.append(field("Time", "time", "6:00–7:00 PM"));
    row.append(field("Note", "note", "Optional detail", true));
    const flags = el("div", { class: "flags wide" }, [
      flag("Highlight", item.highlight, (checked) => { item.highlight = checked; schedulePreview(); }),
      flag("Verify with school", item.verificationRequired, (checked) => { item.verificationRequired = checked; schedulePreview(); }),
    ]);
    row.append(flags);
    const remove = el("button", {
      class: "icon-btn", type: "button", "aria-label": "Remove date", text: "×",
      onclick: () => { state.draft.importantDates.splice(index, 1); renderDates(); schedulePreview(); },
    });
    row.append(el("div", { class: "row-actions wide" }, [remove]));
    container.append(row);
  });
}

function flag(label, checked, onChange) {
  const input = el("input", { type: "checkbox" });
  input.checked = Boolean(checked);
  input.addEventListener("change", () => onChange(input.checked));
  return el("label", {}, [input, label]);
}

function renderHoliday() {
  const holiday = state.draft.holidayTrackOut || (state.draft.holidayTrackOut = { lead: "", items: [], closing: "" });
  $("#holiday-lead").value = holiday.lead || "";
  $("#holiday-closing").value = holiday.closing || "";
  const container = $("#holiday-items");
  container.innerHTML = "";
  (holiday.items || []).forEach((value, index) => {
    const input = el("input", { type: "text", value, maxlength: "240", "aria-label": `Holiday item ${index + 1}` });
    input.addEventListener("input", () => { holiday.items[index] = input.value; schedulePreview(); });
    const remove = el("button", {
      class: "icon-btn", type: "button", "aria-label": "Remove item", text: "×",
      onclick: () => { holiday.items.splice(index, 1); renderHoliday(); schedulePreview(); },
    });
    container.append(el("div", { class: "para" }, [input, remove]));
  });
}

/* ------------------------------------------------------------------ themes & layouts */

function renderThemes() {
  const grid = $("#theme-grid");
  grid.innerHTML = "";
  const selectedCustom = state.draft.theme.customId;
  state.themes.forEach((theme) => {
    const selected = selectedCustom ? theme.id === selectedCustom : state.draft.theme.id === theme.id;
    const card = el("button", {
      type: "button", class: `theme-card${selected ? " is-selected" : ""}`,
      role: "radio", "aria-checked": selected ? "true" : "false",
      onclick: () => selectTheme(theme),
    }, [
      el("span", { class: "theme-swatch", "aria-hidden": "true" }, [
        el("span", { style: `background:${theme.swatch.banner}` }),
        el("span", { style: `background:${theme.swatch.surface}` }),
        el("span", { style: `background:${theme.swatch.accent}` }),
      ]),
      el("strong", { text: theme.label }),
      el("small", {
        text: theme.builtin
          ? (theme.id === state.monthlyDefault ? "Month default" : theme.status === "READY" ? "Ready" : "Seasonal")
          : "Teacher custom",
      }),
    ]);
    const wrap = el("div", { class: "theme-card-wrap" }, [card]);
    if (!theme.builtin) {
      wrap.append(el("button", {
        class: "theme-edit", type: "button", text: "Edit",
        "aria-label": `Edit custom theme ${theme.label}`,
        onclick: (event) => {
          event.stopPropagation();
          editCustomTheme(theme);
        },
      }));
    }
    grid.append(wrap);
  });
  $("#theme-hint").textContent = state.monthlyDefault
    ? `This month defaults to ${state.monthlyDefault}. A week-specific choice overrides it; content is unchanged.`
    : "A week-specific choice overrides the monthly default; content is unchanged.";
}

function selectTheme(theme) {
  if (state.readOnly) return;
  if (theme.builtin) {
    const overrides = theme.id === "custom" ? clone(theme.tokens) : null;
    state.draft.theme = { id: theme.id, mode: "weekly-override", overrides };
    state.designWorking.theme = {
      id: theme.id, customId: null, label: theme.label, overrides: clone(overrides || {}),
    };
    state.selectedCustomId = null;
  } else {
    state.draft.theme = {
      id: "custom", customId: theme.id, label: theme.label,
      mode: "weekly-custom", overrides: clone(theme.tokens),
    };
    state.designWorking.theme = {
      id: theme.id, customId: theme.id, label: theme.label, overrides: clone(theme.tokens),
    };
    state.selectedCustomId = theme.id;
  }
  renderThemes();
  renderPalette();
  renderDesignControls();
  updateDesignState();
  schedulePreview();
  toast(`Theme applied to this week: ${theme.label}`);
}

function renderLayouts() {
  const grid = $("#layout-grid");
  grid.innerHTML = "";
  state.layouts.forEach((layout) => {
    const selected = state.draft.layout === layout.id;
    grid.append(el("button", {
      type: "button", class: `layout-card${selected ? " is-selected" : ""}`,
      role: "radio", "aria-checked": selected ? "true" : "false",
      onclick: () => {
        if (state.readOnly) return;
        state.draft.layout = layout.id;
        state.designWorking.layout = layout.id;
        renderLayouts();
        renderDesignControls();
        updateDesignState();
        schedulePreview();
      },
    }, [
      el("span", { class: "layout-preview", "aria-hidden": "true" }, [
        el("span"), el("span"), el("span"), el("span"),
      ]),
      el("strong", { text: layout.label }),
      el("small", { text: layout.description }),
    ]));
  });
}

/* ------------------------------------------------------------------ design controls */

function renderPalette() {
  const grid = $("#palette-grid");
  grid.innerHTML = "";
  const tokens = effectiveTokens();
  PALETTE.forEach(([token, label]) => {
    const value = String(tokens[token] || "#000000");
    const color = el("input", {
      type: "color", value: hex6(value),
      "aria-label": `${label} colour picker`,
    });
    const text = el("input", {
      type: "text", value, maxlength: "7",
      "aria-label": `${label} hex value`, spellcheck: "false", autocomplete: "off",
    });
    color.addEventListener("input", () => {
      text.value = color.value.toUpperCase();
      setOverride(token, color.value.toUpperCase());
    });
    text.addEventListener("change", () => {
      const next = text.value.trim();
      if (/^#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?$/.test(next)) {
        color.value = next.length === 4
          ? `#${next[1]}${next[1]}${next[2]}${next[2]}${next[3]}${next[3]}`
          : next;
        setOverride(token, next.toUpperCase());
      } else {
        text.value = String(effectiveTokens()[token] || value).toUpperCase();
        toast("Enter a hex colour such as #174936.");
      }
    });
    grid.append(el("label", { class: "color-field" }, [
      label,
      el("span", { class: "color-row" }, [color, text]),
    ]));
  });
}

function optionLabel(key, value) {
  return (FIELD_LABELS[key] && FIELD_LABELS[key][value]) || String(value);
}

function fillSelect(select, key, values) {
  select.innerHTML = "";
  values.forEach((value) => {
    select.append(el("option", { value, text: optionLabel(key, value) }));
  });
  select.value = designValue(key);
  select.onchange = () => setDesignField(key, select.value);
}

function renderDesignControls() {
  const options = state.designOptions || { enums: {} };
  DESIGN_FIELDS.forEach((key) => {
    const id = `design-${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`;
    const select = $(`#${id}`);
    if (!select) return;
    fillSelect(select, key, options.enums[key] || []);
  });
  const scale = $("#design-heading-scale");
  if (scale) {
    const values = [];
    for (let value = 0.85; value <= 1.2501; value += 0.05) values.push(value.toFixed(2));
    scale.innerHTML = "";
    values.forEach((value) => {
      const label = `${Number(value).toFixed(2)}× ${Number(value) < 0.97 ? "Compact" : Number(value) > 1.05 ? "Expressive" : "Balanced"}`;
      scale.append(el("option", { value, text: label }));
    });
    scale.value = Number(designValue("headingScale") || 1).toFixed(2);
    scale.onchange = () => setDesignField("headingScale", Number(scale.value));
  }
}

/* ------------------------------------------------------------------ custom themes */

function currentThemeLabel() {
  const working = state.designWorking || designFromDraft();
  const record = themeRecord(working.theme.customId || working.theme.id);
  return (record && record.label) || working.theme.label || "Current theme";
}

function renderCustomThemes() {
  const list = $("#custom-theme-list");
  list.innerHTML = "";
  if (!state.customThemes.length) {
    list.append(el("p", { class: "empty", text: "No custom themes yet. Create one from the current design or duplicate a built-in theme." }));
  } else {
    state.customThemes.forEach((theme) => {
      list.append(el("div", { class: "custom-item" }, [
        el("span", { class: "swatch", "aria-hidden": "true" }, [
          el("span", { style: `background:${theme.swatch.banner}` }),
          el("span", { style: `background:${theme.swatch.surface}` }),
          el("span", { style: `background:${theme.swatch.accent}` }),
        ]),
        el("span", { class: "grow" }, [
          el("strong", { text: theme.label }),
          el("small", { text: `Based on ${theme.baseThemeId} · revision ${theme.revision || 1}` }),
        ]),
        el("button", {
          class: "btn ghost", type: "button", text: "Edit",
          "aria-label": `Edit ${theme.label}`,
          onclick: () => editCustomTheme(theme),
        }),
        el("button", {
          class: "btn secondary", type: "button", text: "Use",
          "aria-label": `Apply ${theme.label} to this week`,
          onclick: () => { selectTheme(theme); },
        }),
      ]));
    });
  }
  const base = $("#custom-base");
  base.innerHTML = "";
  state.themes.filter((theme) => theme.builtin).forEach((theme) => {
    base.append(el("option", { value: theme.id, text: theme.label }));
  });
  base.value = state.customWorking.baseThemeId || "classic-school";
  $("#custom-name").value = state.customWorking.label || "";
  const status = $("#custom-status");
  status.textContent = state.customWorking.id
    ? `Editing ${state.customWorking.label} · saved custom theme`
    : "New custom theme (not saved yet). Preview is safe; Save theme persists it locally.";
}

function loadCustomWorking(theme) {
  state.customWorking = {
    id: theme.id,
    label: theme.label,
    baseThemeId: theme.baseThemeId || "classic-school",
    tokens: clone(theme.tokens),
    design: clone(theme.design || {}),
  };
  state.selectedCustomId = theme.id;
  renderCustomThemes();
  renderCustomBase();
}

function renderCustomBase() {
  $("#custom-name").value = state.customWorking.label || "";
  $("#custom-base").value = state.customWorking.baseThemeId || "classic-school";
  $("#custom-status").textContent = state.customWorking.id
    ? `Editing ${state.customWorking.label} · saved custom theme`
    : "New custom theme (not saved yet). Preview is safe; Save theme persists it locally.";
}

function editCustomTheme(theme) {
  loadCustomWorking(theme);
  state.designWorking.theme = {
    id: theme.id, customId: theme.id, label: theme.label, overrides: clone(theme.tokens),
  };
  state.designWorking.design = clone(theme.design || {});
  renderPalette();
  renderDesignControls();
  previewDesign();
  toast(`Loaded ${theme.label} into the design studio.`);
}

async function newCustomWorking() {
  const tokens = effectiveTokens();
  const records = state.themes.filter((theme) => theme.builtin);
  const selected = themeRecord(state.designWorking.theme.customId || state.designWorking.theme.id);
  const baseThemeId = selected && !selected.builtin
    ? (selected.baseThemeId || "classic-school")
    : (state.designWorking.theme.id || "classic-school");
  state.customWorking = {
    id: null,
    label: `${currentThemeLabel()} Custom`,
    baseThemeId,
    tokens,
    design: clone(state.designWorking.design || {}),
  };
  if (!records.some((theme) => theme.id === state.customWorking.baseThemeId)) {
    state.customWorking.baseThemeId = "classic-school";
  }
  renderCustomThemes();
  renderCustomBase();
  toast("New custom theme started. Preview it, then Save theme.");
}

async function saveCustomTheme() {
  const label = $("#custom-name").value.trim();
  if (!label) { toast("Give the custom theme a name first."); return; }
  const tokens = effectiveTokens();
  const design = clone(state.designWorking.design || {});
  try {
    const result = await api("/api/newsletter/theme", {
      method: "POST",
      body: JSON.stringify({
        action: state.customWorking.id ? "update" : "create",
        id: state.customWorking.id || undefined,
        label,
        baseThemeId: state.customWorking.baseThemeId,
        tokens,
        design,
      }),
    });
    applyThemeCatalog(result);
    const record = result.theme;
    if (record) loadCustomWorking(record);
    renderThemes();
    renderCustomThemes();
    toast(`Theme saved: ${record ? record.label : label}`);
  } catch (error) {
    toast(`Theme save failed: ${error.message}`);
  }
}

async function renameCustomTheme() {
  if (!state.customWorking.id) { toast("Save the custom theme before renaming it."); return; }
  const label = $("#custom-name").value.trim();
  if (!label) { toast("Enter a new theme name."); return; }
  try {
    const result = await api("/api/newsletter/theme", {
      method: "POST",
      body: JSON.stringify({ action: "rename", id: state.customWorking.id, label }),
    });
    applyThemeCatalog(result);
    loadCustomWorking(result.theme);
    renderThemes();
    toast("Theme renamed.");
  } catch (error) {
    toast(`Rename failed: ${error.message}`);
  }
}

async function duplicateCustomTheme() {
  const source = state.customWorking.id || state.designWorking.theme.customId || state.selectedCustomId;
  if (!source) { toast("Select a theme to duplicate first."); return; }
  const sourceLabel = state.customWorking.id ? state.customWorking.label : currentThemeLabel();
  try {
    const result = await api("/api/newsletter/theme", {
      method: "POST",
      body: JSON.stringify({ action: "duplicate", id: source, label: `${sourceLabel} Copy` }),
    });
    applyThemeCatalog(result);
    loadCustomWorking(result.theme);
    renderThemes();
    toast("Theme duplicated.");
  } catch (error) {
    toast(`Duplicate failed: ${error.message}`);
  }
}

async function deleteCustomTheme() {
  if (!state.customWorking.id) { toast("Only saved custom themes can be deleted."); return; }
  const deletedId = state.customWorking.id;
  if (!confirm(`Delete the custom theme "${state.customWorking.label}"? Built-in themes are never affected.`)) return;
  try {
    const result = await api("/api/newsletter/theme", {
      method: "POST",
      body: JSON.stringify({ action: "delete", id: deletedId }),
    });
    applyThemeCatalog(result);
    state.customWorking = { id: null, label: "", baseThemeId: "classic-school", tokens: null, design: {} };
    const wasApplied = state.draft.theme.customId === deletedId;
    if (wasApplied) {
      state.draft.theme = { id: "classic-school", mode: "weekly-override", overrides: null };
      state.designWorking.theme = { id: "classic-school", customId: null, label: "Classic School", overrides: {} };
      markDirty();
      schedulePreview();
    }
    renderThemes();
    renderCustomThemes();
    toast(wasApplied ? "Custom theme deleted. This week returned to Classic School." : "Custom theme deleted.");
  } catch (error) {
    toast(`Delete failed: ${error.message}`);
  }
}

async function restoreCustomTheme() {
  if (!state.customWorking.id) {
    const record = themeRecord(state.designWorking.theme.customId || state.designWorking.theme.id);
    const needsOverrides = record && (!record.builtin || record.id === "custom");
    state.designWorking.design = {};
    state.designWorking.theme.overrides = needsOverrides ? clone(record.tokens) : {};
    renderPalette();
    renderDesignControls();
    previewDesign();
    toast("Design preview restored to the selected theme defaults.");
    return;
  }
  try {
    const result = await api("/api/newsletter/theme", {
      method: "POST",
      body: JSON.stringify({ action: "restore", id: state.customWorking.id }),
    });
    applyThemeCatalog(result);
    loadCustomWorking(result.theme);
    renderThemes();
    toast("Custom theme restored to its approved base theme.");
  } catch (error) {
    toast(`Restore failed: ${error.message}`);
  }
}

function previewCustomTheme() {
  const tokens = state.customWorking.tokens || effectiveTokens();
  state.designWorking.theme = {
    id: "custom", customId: null,
    label: state.customWorking.label || "Custom preview",
    overrides: clone(tokens),
  };
  state.designWorking.design = clone(state.customWorking.design || {});
  renderPalette();
  renderDesignControls();
  previewDesign();
  toast("Previewing custom theme (not saved, not applied).");
}

function applyCustomTheme() {
  if (state.readOnly) return;
  if (state.customWorking.id) {
    const record = themeRecord(state.customWorking.id);
    if (record) { selectTheme(record); return; }
  }
  const tokens = state.customWorking.tokens || effectiveTokens();
  state.draft.theme = {
    id: "custom", mode: "weekly-custom",
    label: state.customWorking.label || "Custom theme",
    overrides: clone(tokens),
  };
  state.draft.design = clone(state.customWorking.design || {});
  state.designWorking.theme = {
    id: "custom", customId: null,
    label: state.customWorking.label || "Custom theme",
    overrides: clone(tokens),
  };
  state.designWorking.design = clone(state.customWorking.design || {});
  state.selectedCustomId = null;
  renderThemes();
  renderPalette();
  updateDesignState();
  schedulePreview();
  toast("Custom theme applied to this week. Save draft to persist it.");
}

function applyThemeCatalog(result) {
  if (result.themes) state.themes = result.themes;
  if (result.customThemes) state.customThemes = result.customThemes;
  if (result.layouts) state.layouts = result.layouts;
  if (result.designOptions) state.designOptions = result.designOptions;
}

/* ------------------------------------------------------------------ readiness */

function stateSpan(value) {
  const label = value === "NOT_RUN" ? "NOT RUN" : value;
  return el("span", { class: `state ${value === "NOT_RUN" ? "NOTRUN" : value}`, text: label });
}

function row(label, value, detail) {
  const right = el("span", {}, [stateSpan(value)]);
  if (detail) right.append(el("span", { class: "muted", text: ` ${detail}` }));
  return el("div", { class: "check-row" }, [el("span", { text: label }), right]);
}

function renderReadiness(summary, generatedAt) {
  if (!summary) return;
  $("#readiness-line").textContent = `${summary.status} · ${summary.validationResult} · ${generatedAt ? new Date(generatedAt).toLocaleTimeString() : ""}`;
  const chip = $("#status-chip");
  chip.textContent = summary.status;
  chip.className = `chip chip-${summary.status.toLowerCase().replace(/\s+/g, "-")}`;

  const content = $("#tab-content");
  content.innerHTML = "";
  content.append(
    row("Required sections", summary.sections.missing.length ? "FAIL" : "PASS", `${summary.sections.found}/${summary.sections.required}`),
    row("Policy integrity", summary.integrity.result, `${summary.integrity.phrases} phrases`),
    row("Subject exclusion", summary.integrity.leaks.length ? "FAIL" : "PASS", `${summary.integrity.leaks.length} leaks`),
    row("Family quick links", summary.quickLinks === 11 ? "PASS" : "FAIL", `${summary.quickLinks}/11`),
    row("HTML safety", summary.counts.errors ? "FAIL" : "PASS", `${summary.counts.checks} checks`),
    row("Content hash", summary.contentHash ? "PASS" : "WARN", String(summary.contentHash || "").slice(0, 12)),
  );
  if (summary.sections.missing.length) {
    content.append(el("p", { class: "section-note", text: `Missing: ${summary.sections.missing.join(", ")}` }));
  }
  if (summary.integrity.missing.length) {
    const list = el("ul", { class: "list-plain" });
    summary.integrity.missing.forEach((item) => {
      list.append(el("li", { text: `${item.section}: ${item.missing.join(", ")}` }));
    });
    content.append(list);
  }
  if (summary.error) content.append(el("p", { class: "alert error", text: summary.error }));

  const design = $("#tab-design");
  design.innerHTML = "";
  design.append(
    row("Static contrast (AA)", summary.contrastFailures ? "FAIL" : "PASS", `${summary.contrastFailures} failures`),
    row("Canvas HTML safety", summary.counts.errors ? "FAIL" : "PASS", "inline styles, no scripts"),
    row("Section identity", summary.sectionCount ? "PASS" : "WARN", `${summary.sectionCount} sections`),
    row("Structure hash", summary.structureHash ? "PASS" : "WARN", String(summary.structureHash || "").slice(0, 12)),
    row("Print edition fingerprint", summary.contentHash ? "PASS" : "WARN", "digital + compact print share one hash"),
    row("Layout preset", summary.layout ? "PASS" : "NOT_RUN", summary.layout || "not selected"),
    row("Typography", summary.typography ? "PASS" : "NOT_RUN", summary.typography || "not selected"),
    row("In-app browser telemetry", "NOT_RUN", "isolated runner required"),
    row("Overflow / clipping", "NOT_RUN", "browser runner required"),
  );
  if (state.designQa && state.designQa.available) {
    design.append(
      row("External design QA", state.designQa.result, `${state.designQa.checks} checks · ${(state.designQa.browsers || []).join(", ")}`),
      row("Print QA", (state.designQa.print && state.designQa.print.result) || "NOT_RUN", `${(state.designQa.print && state.designQa.print.pages) || 0} pages`),
    );
  } else {
    design.append(row("External design QA", "NOT_RUN", "run tests/newsletter_studio/design_qa.cjs"));
  }
  design.append(el("p", {
    class: "section-note",
    text: "Desktop, tablet, mobile, and print previews use the real renderer. In-app browser checks stay NOT RUN; the external isolated runner writes evidence under .local/newsletter-studio/qa/ns3b/.",
  }));

  const release = $("#tab-release");
  release.innerHTML = "";
  release.append(
    row("Content verification", summary.verification.length ? "WARN" : "PASS", `${summary.verification.length} open items`),
    row("Local candidate", summary.validationResult === "PASS" ? "PASS" : "WARN", summary.validationResult === "PASS" ? "exportable" : "fix issues first"),
  );
  if (summary.live) {
    release.append(row("Live Canvas evidence", "PASS", `${summary.live.page.page_id} · ${new Date(summary.live.releasedAt).toLocaleDateString()}`));
  } else {
    release.append(row("Live Canvas evidence", "NOT_RUN", "no authorized readback for this week"));
  }
  if (summary.verification.length) {
    const list = el("ul", { class: "list-plain" });
    summary.verification.forEach((item) => {
      list.append(el("li", { text: `${item.label}: ${item.detail}` }));
    });
    release.append(el("p", { class: "section-note", text: "Open verification items" }), list);
  }
}

/* ------------------------------------------------------------------ actions */

async function saveDraft() {
  try {
    const result = await api("/api/newsletter/draft", {
      method: "POST",
      body: JSON.stringify({ week: state.week, draft: payloadFor(state.designWorking || designFromDraft()) }),
    });
    state.draft = { ...result.draft };
    state.saved = serialise(state.draft);
    syncDesignWorking();
    renderThemes();
    renderLayouts();
    renderPalette();
    renderDesignControls();
    renderCustomThemes();
    markDirty();
    renderReadiness(result.summary, result.savedAt);
    toast(`Draft saved · revision ${result.revision}`);
    loadHistory();
    loadPreparation();
  } catch (error) {
    toast(`Save failed: ${error.message}`);
  }
}

function revertDraft() {
  if (!confirm("Discard unsaved changes and reload the saved draft?")) return;
  loadWeek(state.week);
}

async function exportCandidate() {
  if (state.readOnly) return;
  if (serialise(state.draft) !== state.saved) {
    toast("Save the draft before exporting.");
    return;
  }
  try {
    $("#export").disabled = true;
    const result = await api("/api/newsletter/export", {
      method: "POST",
      body: JSON.stringify({ week: state.week }),
    });
    toast(`Candidate exported: ${result.manifest.candidateSha256.slice(0, 12)}`);
    state.summary = { ...state.summary, validationResult: result.manifest.validation };
    loadHistory();
  } catch (error) {
    toast(`Export failed: ${error.message}`);
  } finally {
    $("#export").disabled = state.readOnly;
  }
}

async function loadHistory() {
  try {
    const data = await api(`/api/newsletter/history?week=${encodeURIComponent(state.week)}`);
    renderHistory(data.history);
  } catch (_) { /* history is non-critical */ }
}

/* ------------------------------------------------------------------ NS3-D approval & release */

async function publishApi(action, payload = {}) {
  return api(`/api/newsletter/publish/${action}`, {
    method: "POST",
    body: JSON.stringify({ week: state.week, ...payload }),
  });
}

function publishRow(label, value, extra) {
  const valueNode = el("span", { class: "publish-value", text: value === null || value === undefined || value === "" ? "—" : String(value) });
  if (typeof extra === "string") valueNode.classList.add(`tone-${extra}`);
  const node = el("div", { class: "publish-row" }, [
    el("span", { class: "publish-label", text: label }),
    valueNode,
  ]);
  if (extra && typeof extra !== "string") node.append(extra);
  return node;
}

function readinessTone(value) {
  const text = String(value || "");
  if (/VERIFIED|PASS|VALID|READY|MATCHED|FROZEN|AVAILABLE/i.test(text)) return "pass";
  if (/FAIL|BLOCK|INVALID|DISABLED|PARTIAL|UNKNOWN|TAMPER|UNAVAILABLE/i.test(text)) return "fail";
  return "warn";
}

function publishChip(status) {
  const value = String(status || "UNKNOWN");
  const tone = /VERIFIED|PASS|APPROVED|NO WRITE|FROZEN/i.test(value) ? "pass"
    : /FAIL|BLOCK|REVOK|DISABLED|PARTIAL|UNKNOWN/i.test(value) ? "fail" : "warn";
  return el("span", { class: `publish-chip ${tone}`, text: value.replace(/_/g, " ") });
}

function publishError(message) {
  const box = $("#publish-error");
  if (!message) { box.hidden = true; box.textContent = ""; return; }
  box.hidden = false;
  box.textContent = message;
}

function renderPublishSummary(data) {
  const grid = $("#publish-summary");
  grid.innerHTML = "";
  const candidate = data.candidate;
  const target = data.target || {};
  const release = data.release;
  grid.append(
    publishRow("Live Canvas writes", data.liveWritesEnabled ? "ENABLED" : "DISABLED — DRY RUN ONLY"),
    publishRow("Candidate", candidate ? `${candidate.candidateId} · rev ${candidate.revision}` : "Not frozen"),
    publishRow("Candidate status", candidate ? candidate.status : "—"),
    publishRow("Page approval", data.pageApprovalState && data.pageApprovalState.valid ? "VALID" : (data.pageApproval ? "INVALID / REVIEW" : "Not approved")),
    publishRow("Announcement approval", data.announcementApprovalState && data.announcementApprovalState.valid ? "VALID" : (data.announcementApproval ? "INVALID / REVIEW" : "Not approved")),
    publishRow("Target", target.pageId ? `Course ${target.courseId} · page ${target.pageId}` : "Unresolved"),
    publishRow("Last release", release ? `${release.scope} · ${release.displayStatus || release.status}` : "None"),
  );
}

function renderPublishCandidate(data) {
  const box = $("#publish-candidate");
  box.innerHTML = "";
  const candidate = data.candidate;
  if (!candidate) {
    box.append(el("p", { class: "muted", text: "Freeze a publication candidate to begin. Freezing binds this exact HTML, content, verification, and target." }));
    return;
  }
  box.append(
    publishRow("Candidate id", candidate.candidateId),
    publishRow("Week", candidate.week),
    publishRow("Revision", candidate.revision),
    publishRow("Content hash", String(candidate.contentHash || "").slice(0, 16)),
    publishRow("HTML SHA-256", String(candidate.htmlSha256 || "").slice(0, 16)),
    publishRow("Verification hash", String(candidate.verificationHash || "").slice(0, 16)),
    publishRow("Manifest hash", String(candidate.manifestHash || "").slice(0, 16)),
    publishRow("Family Quick Links", `${candidate.quickLinks ?? 0}/11`),
    publishRow("Required sections", candidate.requiredSections && candidate.requiredSections.missing && candidate.requiredSections.missing.length ? `${candidate.requiredSections.missing.length} missing` : "Complete"),
    publishRow("Content validation", candidate.validationResult || "—"),
  );
  const approval = data.pageApproval;
  if (approval) {
    box.append(
      publishRow("Page approval by", `${approval.approvedBy} · ${new Date(approval.approvedAt).toLocaleString()}`),
      publishRow("Page approval expires", new Date(approval.expiresAt).toLocaleString()),
      publishRow("Page approval state", data.pageApprovalState && data.pageApprovalState.valid ? "VALID" : "INVALID"),
    );
    if (data.pageApprovalState && data.pageApprovalState.reasons && data.pageApprovalState.reasons.length) {
      box.append(el("p", { class: "publish-reasons", text: data.pageApprovalState.reasons.join("; ") }));
    }
  }
}

function renderPublishTarget(data) {
  const box = $("#publish-target");
  box.innerHTML = "";
  const target = data.target || {};
  box.append(
    publishRow("Course", target.course ? `${target.course.courseName} (${target.courseId})` : target.courseId),
    publishRow("Page id", target.pageId),
    publishRow("Page slug", target.pageSlug),
    publishRow("Page title", target.pageTitle),
    publishRow("Target state", target.status),
    publishRow("Live verified", target.liveVerified ? "yes (read-only GET)" : "no — local baseline only"),
    publishRow("Front page", target.frontPage ? "yes (separate approval required)" : "no"),
    publishRow("Baseline body hash", String(target.baselineBodySha256 || "").slice(0, 16)),
    publishRow("Evidence", target.evidenceSource),
  );
  if (target.detail) box.append(el("p", { class: "muted", text: target.detail }));
}

function renderPublishDesign(data) {
  const box = $("#publish-design");
  box.innerHTML = "";
  const candidate = data.candidate || {};
  const qa = data.designQa || {};
  const print = candidate.printCertification || {};
  box.append(
    publishRow("Content validation", candidate.validationResult || "—"),
    publishRow("Quick Links", `${candidate.quickLinks ?? "—"}/11`),
    publishRow("Sections", candidate.sectionCount ?? "—"),
    publishRow("Links", candidate.linkCount ?? "—"),
    publishRow("Contrast failures", candidate.contrastFailures ?? "—"),
    publishRow("Design QA", qa.status || qa.result || "—"),
    publishRow("Print document", print.document || "—"),
    publishRow("Print PDF certification", print.status || "NOT_RUN"),
  );
  if (print.detail) box.append(el("p", { class: "muted", text: print.detail }));
}

function renderPublishChecks(data) {
  const box = $("#publish-checks");
  box.innerHTML = "";
  const preflight = data.preflight;
  if (!preflight) {
    box.append(el("p", { class: "muted", text: "No preflight has run for this candidate yet." }));
    return;
  }
  const head = el("div", { class: "publish-preflight-head" }, [
    publishChip(preflight.ready ? "READY" : "BLOCKED"),
    el("span", { class: "muted", text: `preflight ${preflight.preflightId} · ${preflight.canvasWrites} Canvas writes` }),
  ]);
  box.append(head);
  (preflight.checks || []).forEach((check) => {
    box.append(el("div", { class: "publish-check" }, [
      el("span", { class: `publish-check-status ${check.status}`, text: check.status }),
      el("span", { class: "publish-check-label", text: check.label }),
      el("span", { class: "publish-check-detail", text: check.detail || "" }),
    ]));
  });
}

function renderPublishHistory(data) {
  const box = $("#publish-history");
  box.innerHTML = "";
  const releases = data.releases || [];
  if (!releases.length) {
    box.append(el("p", { class: "muted", text: "No release attempts for this candidate." }));
    return;
  }
  releases.forEach((release) => {
    box.append(el("div", { class: "publish-release" }, [
      el("div", {}, [
        el("span", { text: `${release.scope} · ${release.operation}` }),
        el("small", { text: `${release.releaseId} · ${release.startedAt ? new Date(release.startedAt).toLocaleString() : ""}` }),
      ]),
      publishChip(release.displayStatus || release.status),
    ]));
  });
}

function renderPublishAnnouncement(data) {
  const box = $("#publish-announcement-status");
  box.innerHTML = "";
  const draft = data.announcement;
  if (!draft) {
    box.append(el("p", { class: "muted", text: "No announcement draft. Page approval never authorizes an announcement." }));
    return;
  }
  box.append(
    publishRow("Title", draft.title),
    publishRow("Body", draft.body),
    publishRow("Schedule (ET)", draft.scheduledLocal || "immediate"),
    publishRow("Schedule (UTC)", draft.scheduledUtc || "—"),
    publishRow("Duplicate policy", draft.policy),
    publishRow("Approval", data.announcementApprovalState && data.announcementApprovalState.valid ? "VALID" : (data.announcementApproval ? "INVALID / REVIEW" : "Not approved")),
  );
  if (data.announcementApprovalState && data.announcementApprovalState.reasons && data.announcementApprovalState.reasons.length) {
    box.append(el("p", { class: "publish-reasons", text: data.announcementApprovalState.reasons.join("; ") }));
  }
  if (!$("#publish-announcement-title").value) $("#publish-announcement-title").value = draft.title || "";
  if (!$("#publish-announcement-body").value) $("#publish-announcement-body").value = draft.body || "";
}

function renderPublishRelease(data) {
  const box = $("#publish-release-status");
  box.innerHTML = "";
  const release = data.release;
  if (!release) {
    box.append(el("p", { class: "muted", text: "No release executed yet." }));
    return;
  }
  box.append(
    el("div", { class: "publish-release-head" }, [publishChip(release.displayStatus || release.status)]),
    publishRow("Release id", release.releaseId),
    publishRow("Scope", release.scope),
    publishRow("Transport", release.transport || "fake"),
    publishRow("Canvas writes", release.canvasWrites ?? 0),
    publishRow("Backup hash", release.backup ? String(release.backup.bodySha256 || "").slice(0, 16) : "—"),
    publishRow("Readback verified", release.readback ? "yes" : "no"),
  );
  if (release.errors && release.errors.length) {
    box.append(el("p", { class: "publish-reasons", text: release.errors.join("; ") }));
  }
}

function renderPublishing(data) {
  state.publishing = data;
  renderPublishSummary(data);
  renderPublishCandidate(data);
  renderPublishTarget(data);
  renderPublishDesign(data);
  renderPublishChecks(data);
  renderPublishHistory(data);
  renderPublishAnnouncement(data);
  renderPublishRelease(data);
}

async function loadPublishing() {
  try {
    const data = await publishApi("state");
    renderPublishing(data);
  } catch (error) {
    publishError(error.message);
  }
}

async function publishAction(action, payload, successMessage) {
  publishError("");
  try {
    const data = await publishApi(action, payload);
    if (data.state) renderPublishing(data.state);
    if (successMessage) toast(typeof successMessage === "function" ? successMessage(data) : successMessage);
    return data;
  } catch (error) {
    publishError(error.message);
    toast(`Action blocked: ${error.message}`);
    return null;
  }
}

async function freezePublication() {
  if (serialise(state.draft) !== state.saved) {
    toast("Save the draft before freezing a publication candidate.");
    return;
  }
  await publishAction("candidate", {}, (data) => `Candidate frozen: ${data.candidate.candidateId}`);
}

async function approvePublication(scope) {
  await publishAction("approval", { scope }, `${scope} approval recorded.`);
}

async function revokePublication(scope) {
  await publishAction("approval", { scope, action: "revoke" }, `${scope} approval revoked.`);
}

async function saveAnnouncement() {
  await publishAction("announcement", {
    title: $("#publish-announcement-title").value,
    body: $("#publish-announcement-body").value,
    scheduledLocal: $("#publish-announcement-schedule").value || null,
    policy: $("#publish-announcement-policy").value,
  }, "Announcement draft saved.");
}

async function runPreflight(scope) {
  await publishAction("preflight", { scope }, (data) => data.preflight.ready ? `${scope} preflight ready.` : `${scope} preflight blocked.`);
}

async function executeRelease(scope) {
  const preflight = (state.publishing && state.publishing.preflight) || null;
  if (!preflight) { toast("Run preflight first."); return; }
  const confirmation = scope === "page"
    ? `PUBLISH ${state.week} PAGE`
    : `PUBLISH ${state.week} ANNOUNCEMENT`;
  const typed = scope === "page" ? $("#publish-confirm").value : window.prompt(`Type exactly: ${confirmation}`, confirmation);
  if ((typed || "").trim().toUpperCase() !== confirmation) {
    toast(`Confirmation phrase must be exactly: ${confirmation}`);
    return;
  }
  await publishAction("release", { scope, preflightId: preflight.preflightId, confirmation: typed }, (data) => data.release.displayStatus);
}

async function reconcileRelease() {
  const release = state.publishing && state.publishing.release;
  if (!release) { toast("No release to reconcile."); return; }
  await publishAction("reconcile", { releaseId: release.releaseId }, "Reconciliation complete (read-only).");
}

async function prepareRecovery() {
  const release = state.publishing && state.publishing.release;
  if (!release) { toast("No release to recover."); return; }
  const data = await publishAction("recovery", { releaseId: release.releaseId }, "Recovery plan prepared (not authorized).");
  if (data && data.recovery) {
    const box = $("#publish-recovery-status");
    box.innerHTML = "";
    box.append(
      publishRow("Recovery id", data.recovery.recoveryId),
      publishRow("Operation", data.recovery.operation),
      publishRow("Live write authorized", data.recovery.liveWriteAuthorized ? "yes" : "no"),
      publishRow("Status", data.recovery.status),
    );
  }
}

function applyReadOnly() {
  const controls = $$("#editor input, #editor textarea, #editor select, #editor button, #theme-grid button");
  controls.forEach((control) => { control.disabled = state.readOnly; });
  $("#save").disabled = state.readOnly;
  $("#revert").disabled = state.readOnly;
  $("#export").disabled = state.readOnly;
  if (state.readOnly) {
    $("#design-apply").disabled = true;
    $("#design-discard").disabled = true;
  }
}

/* ------------------------------------------------------------------ NS3-E readiness */

const SCOPE_CONFIRMATIONS = {
  PAGE_BODY_UPDATE: (week) => `PUBLISH ${week} PAGE`,
  FRONT_PAGE_SELECTION: (week) => `SET ${week} FRONT PAGE`,
  ANNOUNCEMENT_CREATE: (week) => `PUBLISH ${week} ANNOUNCEMENT`,
  ANNOUNCEMENT_UPDATE: (week) => `UPDATE ${week} ANNOUNCEMENT`,
  ANNOUNCEMENT_SCHEDULE: (week) => `RESCHEDULE ${week} ANNOUNCEMENT`,
  ROLLBACK_EXECUTE: (week) => `ROLLBACK ${week} PAGE`,
};

async function readinessApi(action, payload = {}) {
  return api(`/api/newsletter/publish/${action}`, {
    method: "POST",
    body: JSON.stringify({ week: state.week, ...payload }),
  });
}

function readinessError(message) {
  const box = $("#readiness-error");
  if (!message) { box.hidden = true; box.textContent = ""; return; }
  box.hidden = false;
  box.textContent = message;
}

function readinessChip(status) {
  const value = String(status || "UNKNOWN");
  const tone = /VERIFIED|PASS|VALID|READY|MATCHED|ADOPTED/i.test(value) ? "pass"
    : /FAIL|BLOCK|INVALID|DISABLED|PARTIAL|UNKNOWN|TAMPER/i.test(value) ? "fail" : "warn";
  return el("span", { class: `publish-chip ${tone}`, text: value.replace(/_/g, " ") });
}

function renderReadinessPreparation(data) {
  const box = $("#readiness-prep");
  box.innerHTML = "";
  const prep = data.weeklyPreparation || {};
  box.append(
    publishRow("Readiness", String(prep.readiness || "NOT RUN").replace(/_/g, " "), readinessTone(prep.readiness || "NOT RUN")),
    publishRow("Next teacher action", prep.nextTeacherAction || "Run weekly preparation."),
    publishRow("Instructional days", (prep.instructionalDays || []).length),
    publishRow("Draft", (prep.checks || []).find((item) => item.id === "draft-state")?.detail || "—"),
    publishRow("Required sections", (prep.checks || []).find((item) => item.id === "required-sections")?.detail || "—"),
    publishRow("Editorial verification", (prep.checks || []).find((item) => item.id === "editorial-verification")?.detail || "—"),
    publishRow("Theme", (prep.checks || []).find((item) => item.id === "theme")?.detail || "—"),
  );
  (prep.warnings || []).forEach((item) => box.append(publishRow(`Warning · ${item.label}`, item.detail || "review", "warn")));
}

function renderReadinessDesign(data) {
  const box = $("#readiness-design");
  box.innerHTML = "";
  const design = data.designCertification || {};
  const content = design.content || {};
  const print = design.printCertification || {};
  box.append(
    publishRow("Content validation", content.validationResult || "—"),
    publishRow("Family Quick Links", `${content.quickLinks ?? "—"}/11`),
    publishRow("Sections / links", `${content.sectionCount ?? "—"} / ${content.linkCount ?? "—"}`),
    publishRow("Contrast failures", content.contrastFailures ?? "—"),
    publishRow("Design QA", (design.designQa || {}).status || "—"),
    publishRow("Print PDF certification", print.status || "NOT_RUN"),
  );
}

function renderReadinessTarget(data) {
  const box = $("#readiness-target");
  box.innerHTML = "";
  const target = (data.canvasTarget || {}).target || {};
  const verify = (data.canvasTarget || {}).verification || {};
  box.append(
    publishRow("Verification", verify.targetStatus || "SOURCE UNAVAILABLE", readinessTone(verify.targetStatus || "SOURCE UNAVAILABLE")),
    publishRow("Evidence", `${verify.evidence || "none"} · live verified ${verify.liveVerified ? "yes" : "no"}`),
    publishRow("Course", target.course ? `${target.course.courseName} (${target.courseId})` : (target.courseId || "—")),
    publishRow("Page id / slug", `${target.pageId || "—"} · ${target.pageSlug || "—"}`),
    publishRow("Front page", (verify.frontPage || {}).currentFrontPageSlug
      ? `${verify.frontPage.currentFrontPageSlug} (${verify.frontPage.currentFrontPageId})`
      : ((verify.frontPage || {}).currentFrontPageId || "none recorded")),
    publishRow("Canvas writes", verify.canvasWrites ?? 0),
  );
  if (verify.detail) box.append(el("p", { class: "muted", text: verify.detail }));
}

function renderReadinessApproval(data) {
  const box = $("#readiness-approval");
  box.innerHTML = "";
  const approval = data.approval || {};
  const states = approval.states || {};
  const candidate = approval.candidate;
  box.append(
    publishRow("Candidate", candidate ? `${candidate.candidateId} · rev ${candidate.revision}` : "Not frozen"),
  );
  const scopes = approval.scopes || [];
  scopes.forEach((scope) => {
    const state = states[scope.scope];
    const label = scope.scope.replace(/_/g, " ");
    if (!state) { box.append(publishRow(label, "Not approved")); return; }
    box.append(publishRow(label, state.valid ? "VALID" : "INVALID / REVIEW", state.valid ? "pass" : "fail"));
    if (!state.valid && state.reasons && state.reasons.length) {
      box.append(el("p", { class: "publish-reasons", text: `${label}: ${state.reasons.join("; ")}` }));
    }
  });
}

function renderReadinessRelease(data) {
  const box = $("#readiness-release");
  box.innerHTML = "";
  const release = data.release || {};
  const latest = release.latest;
  box.append(
    publishRow("Mode", data.mode || "SIMULATION / LIVE DISABLED", "fail"),
    publishRow("Latest release", latest ? `${latest.scope} · ${latest.displayStatus || latest.status}` : "None"),
    publishRow("Transport", latest ? (latest.transport || "fake") : "—"),
    publishRow("Canvas writes", latest ? (latest.canvasWrites ?? 0) : 0),
    publishRow("Recovery state", (release.recovery || {}).status || "—"),
  );
}

function renderReadinessAudit(data) {
  const box = $("#readiness-audit");
  box.innerHTML = "";
  const health = (data.audit || {}).health || {};
  box.append(
    publishRow("Ledger", health.status || "UNKNOWN", readinessTone(health.status || "UNKNOWN")),
    publishRow("Events verified", health.events ?? 0),
    publishRow("Head hash", String(health.headHash || "").slice(0, 16)),
    publishRow("Detail", health.detail || "—"),
  );
}

function renderAuditStatus(data) {
  const box = $("#audit-status");
  if (!box) return;
  box.innerHTML = "";
  const health = (data && data.health) || {};
  box.append(
    publishRow("Ledger status", health.status || "UNKNOWN", readinessTone(health.status || "UNKNOWN")),
    publishRow("Assurance", health.assurance || "LOCAL TAMPER EVIDENT"),
    publishRow("Events verified", health.events ?? 0),
    publishRow("Last sequence", health.lastSequence ?? 0),
    publishRow("Head hash", String(health.headHash || "").slice(0, 24)),
    publishRow("Detail", health.detail || "—"),
  );
  if (data && data.caveat) box.append(el("p", { class: "muted", text: data.caveat }));
}

function renderScopeStatus(data) {
  const box = $("#scope-status");
  box.innerHTML = "";
  const approval = (data && data.approval) || {};
  const states = approval.states || {};
  const entries = Object.keys(states);
  if (!entries.length) {
    box.append(el("p", { class: "muted", text: "No operation-specific approvals yet for this candidate." }));
    return;
  }
  entries.forEach((scope) => {
    const state = states[scope];
    box.append(publishRow(scope.replace(/_/g, " "), state.valid ? "VALID" : "INVALID / REVIEW", state.valid ? "pass" : "fail"));
    if (!state.valid && state.reasons && state.reasons.length) {
      box.append(el("p", { class: "publish-reasons", text: state.reasons.join("; ") }));
    }
  });
}

function renderAuditEvents(data) {
  const box = $("#audit-events");
  box.innerHTML = "";
  const events = data.events || [];
  if (!events.length) {
    box.append(el("p", { class: "muted", text: "No audit events recorded yet." }));
    return;
  }
  events.slice(0, 12).forEach((event) => {
    box.append(el("div", { class: "audit-event" }, [
      el("span", { class: "audit-seq", text: `#${event.sequence}` }),
      el("span", { class: "audit-type", text: String(event.type || "").replace(/_/g, " ") }),
      el("span", { class: "audit-detail", text: event.detail || "" }),
      el("span", { class: "audit-time", text: event.at ? new Date(event.at).toLocaleString() : "" }),
    ]));
  });
}

function renderReadinessDashboard(data) {
  state.readiness = data;
  renderReadinessPreparation(data);
  renderReadinessDesign(data);
  renderReadinessTarget(data);
  renderReadinessApproval(data);
  renderReadinessRelease(data);
  renderReadinessAudit(data);
  renderAuditStatus(data.audit);
  renderScopeStatus(data);
  if (data.audit) renderAuditEvents({ events: data.audit.recent || data.audit.events || [] });
}

async function loadReadiness() {
  try {
    const data = await readinessApi("readiness");
    renderReadinessDashboard(data);
  } catch (error) {
    readinessError(error.message);
  }
}

async function readinessAction(action, payload, successMessage) {
  readinessError("");
  try {
    const data = await readinessApi(action, payload);
    if (data.state) renderReadinessDashboard(data.state);
    if (data.preflight) renderScopeChecks(data.preflight);
    if (data.release) renderScopeRelease(data.release);
    if (data.rollback) renderRecovery(data.rollback, data.state);
    if (data.recovery) renderRecovery(data.recovery, data.state);
    if (data.evaluation) renderRecoveryState(data.evaluation, data.backup);
    if (data.verification) renderVerification(data.verification);
    if (data.health) { renderAuditEvents(data); renderReadinessAudit({ audit: data }); renderAuditStatus(data); }
    if (successMessage) toast(typeof successMessage === "function" ? successMessage(data) : successMessage);
    return data;
  } catch (error) {
    readinessError(error.message);
    toast(`Action blocked: ${error.message}`);
    return null;
  }
}

function renderScopeChecks(preflight) {
  const box = $("#scope-checks");
  box.innerHTML = "";
  if (!preflight) return;
  box.append(el("div", { class: "publish-preflight-head" }, [
    readinessChip(preflight.ready ? "READY" : "BLOCKED"),
    el("span", { class: "muted", text: `${preflight.scope || ""} · ${preflight.canvasWrites ?? 0} Canvas writes` }),
  ]));
  (preflight.checks || []).forEach((check) => {
    box.append(el("div", { class: "publish-check" }, [
      el("span", { class: `publish-check-status ${check.status}`, text: check.status }),
      el("span", { class: "publish-check-label", text: check.label }),
      el("span", { class: "publish-check-detail", text: check.detail || "" }),
    ]));
  });
  state.lastPreflight = preflight;
}

function renderScopeRelease(release) {
  const box = $("#scope-release-status");
  box.innerHTML = "";
  if (!release) return;
  box.append(
    el("div", { class: "publish-release-head" }, [readinessChip(release.displayStatus || release.status)]),
    publishRow("Operation", `${release.scope} · ${release.operation}`),
    publishRow("Transport", release.transport || "fake"),
    publishRow("Canvas writes", release.canvasWrites ?? 0),
    publishRow("Readback", release.readback ? "recorded" : "none"),
  );
  (release.errors || []).forEach((error) => box.append(el("p", { class: "publish-reasons", text: error })));
}

function renderVerification(verification) {
  const box = $("#readiness-target");
  const data = (state.readiness || {});
  data.canvasTarget = data.canvasTarget || {};
  data.canvasTarget.verification = verification;
  renderReadinessTarget(data);
}

function renderRecoveryState(evaluation, backup) {
  const box = $("#recovery-status");
  box.innerHTML = "";
  box.append(
    publishRow("Release state", evaluation.status || "UNKNOWN", readinessChip(evaluation.status || "UNKNOWN")),
    publishRow("Detail", evaluation.detail || "—"),
    publishRow("Backup", backup ? `${backup.sha256 ? String(backup.sha256).slice(0, 16) : "—"} · ${backup.exists ? "present" : "missing"}` : "—"),
  );
}

function renderRecovery(recovery, data) {
  const box = $("#recovery-status");
  box.innerHTML = "";
  const record = recovery.releaseId ? recovery : (recovery.recovery || recovery);
  box.append(
    publishRow("Plan / rollback", record.rollbackId || record.recoveryId || "—"),
    publishRow("Status", String(record.status || "—").replace(/_/g, " "), readinessTone(record.status || "UNKNOWN")),
    publishRow("Live write authorized", record.liveWriteAuthorized ? "yes" : "no"),
    publishRow("Readback", (record.readback || {}).matchesBackup === undefined ? (record.readback ? "recorded" : "—") : ((record.readback || {}).matchesBackup ? "matches backup" : "mismatch")),
  );
  (record.errors || []).forEach((error) => box.append(el("p", { class: "publish-reasons", text: error })));
  if (data) renderReadinessDashboard(data);
}

async function runWeeklyPreparation() {
  await readinessAction("automation", {}, (data) => `Weekly preparation ${data.preparation.readiness}.`);
}

async function verifyCanvasTarget() {
  await readinessAction("verify", {}, (data) => `Target: ${data.verification.targetStatus} (${data.verification.evidence}).`);
}

async function approveScope() {
  const scope = $("#scope-select").value;
  await readinessAction("scope-approval", { scope }, `${scope.replace(/_/g, " ")} approval recorded.`);
}

async function revokeScope() {
  const scope = $("#scope-select").value;
  await readinessAction("scope-approval", { scope, mode: "revoke" }, `${scope.replace(/_/g, " ")} approval revoked.`);
}

async function preflightScope() {
  const scope = $("#scope-select").value;
  await readinessAction("scope-preflight", { scope }, (data) => data.preflight.ready ? `${scope} preflight ready.` : `${scope} preflight blocked.`);
}

async function releaseScope() {
  const scope = $("#scope-select").value;
  const preflight = state.lastPreflight;
  if (!preflight || preflight.scope !== scope) { toast("Run the preflight for this operation first."); return; }
  const phrase = SCOPE_CONFIRMATIONS[scope](state.week);
  const typed = $("#scope-confirm").value;
  if ((typed || "").trim().toUpperCase() !== phrase) { toast(`Confirmation phrase must be exactly: ${phrase}`); return; }
  await readinessAction("scope-release", { scope, preflightId: preflight.preflightId, confirmation: typed }, (data) => data.release.displayStatus);
}

async function evaluateRecovery() {
  const latest = ((state.readiness || {}).release || {}).latest;
  if (!latest) { toast("No release to evaluate."); return; }
  await readinessAction("recovery-state", { releaseId: latest.releaseId }, "Release state checked (read-only).");
}

async function prepareRollback() {
  const latest = ((state.readiness || {}).release || {}).latest;
  if (!latest) { toast("No release to recover."); return; }
  await readinessAction("rollback-prepare", { releaseId: latest.releaseId }, "Rollback approval and plan prepared (not executed).");
}

async function executeRollback() {
  const latest = ((state.readiness || {}).release || {}).latest;
  if (!latest) { toast("No release to recover."); return; }
  await readinessAction("rollback", { releaseId: latest.releaseId, confirmation: $("#recovery-confirm").value }, "Simulated rollback complete.");
}

async function refreshAudit() {
  await readinessAction("audit", {}, (data) => `Audit ledger ${data.health.status}.`);
}

/* ------------------------------------------------------------------ wiring */

function bind() {
  $("#week-select").addEventListener("change", (event) => {
    if (serialise(state.draft) !== state.saved && !confirm("Switch weeks and discard unsaved changes?")) {
      event.target.value = state.week;
      return;
    }
    loadWeek(event.target.value);
  });
  $("#greeting-salutation").addEventListener("input", (event) => {
    state.draft.teacherGreeting.salutation = event.target.value;
    schedulePreview();
  });
  $("#closing-title").addEventListener("input", (event) => {
    state.draft.teacherNote.title = event.target.value;
    schedulePreview();
  });
  $("#holiday-lead").addEventListener("input", (event) => {
    state.draft.holidayTrackOut.lead = event.target.value;
    schedulePreview();
  });
  $("#holiday-closing").addEventListener("input", (event) => {
    state.draft.holidayTrackOut.closing = event.target.value;
    schedulePreview();
  });
  $("#birthdays-include").addEventListener("change", (event) => {
    state.draft.birthdays.include = event.target.checked;
    schedulePreview();
  });
  $("#add-date").addEventListener("click", () => {
    state.draft.importantDates.push({
      dateLabel: "", event: "", time: "", note: "",
      highlight: false, wide: false, verificationRequired: true,
    });
    renderDates();
    schedulePreview();
  });
  $$("[data-add]").forEach((button) => {
    button.addEventListener("click", () => {
      const kind = button.dataset.add;
      if (kind === "greeting") {
        state.draft.teacherGreeting.paragraphs.push("");
        renderGreeting();
      } else if (kind === "closing") {
        state.draft.teacherNote.paragraphs.push("");
        renderClosing();
      } else if (kind === "holiday") {
        (state.draft.holidayTrackOut.items = state.draft.holidayTrackOut.items || []).push("");
        renderHoliday();
      }
      schedulePreview();
    });
  });
  $("#save").addEventListener("click", saveDraft);
  $("#revert").addEventListener("click", revertDraft);
  $("#export").addEventListener("click", exportCandidate);
  $("#save-dashboard").addEventListener("click", saveDraft);
  $("#export-dashboard").addEventListener("click", exportCandidate);
  $("#open-publishing").addEventListener("click", () => {
    scrollToPanel("publishing");
    loadPublishing();
  });
  $("#publish-freeze").addEventListener("click", freezePublication);
  $("#publish-approve-page").addEventListener("click", () => approvePublication("page"));
  $("#publish-revoke-page").addEventListener("click", () => revokePublication("page"));
  $("#publish-preflight").addEventListener("click", () => runPreflight("page"));
  $("#publish-release-page").addEventListener("click", () => executeRelease("page"));
  $("#publish-reconcile").addEventListener("click", reconcileRelease);
  $("#publish-recovery").addEventListener("click", prepareRecovery);
  $("#publish-announcement-save").addEventListener("click", saveAnnouncement);
  $("#publish-announcement-approve").addEventListener("click", () => approvePublication("announcement"));
  $("#publish-announcement-preflight").addEventListener("click", () => runPreflight("announcement"));
  $("#publish-announcement-release").addEventListener("click", () => executeRelease("announcement"));
  $("#readiness-run-prep").addEventListener("click", runWeeklyPreparation);
  $("#readiness-verify").addEventListener("click", verifyCanvasTarget);
  $("#scope-approve").addEventListener("click", approveScope);
  $("#scope-revoke").addEventListener("click", revokeScope);
  $("#scope-preflight").addEventListener("click", preflightScope);
  $("#scope-release").addEventListener("click", releaseScope);
  $("#scope-select").addEventListener("change", () => {
    state.lastPreflight = null;
    $("#scope-checks").innerHTML = "";
    $("#scope-release-status").innerHTML = "";
    $("#scope-confirm").placeholder = SCOPE_CONFIRMATIONS[$("#scope-select").value](state.week);
  });
  $("#recovery-evaluate").addEventListener("click", evaluateRecovery);
  $("#recovery-prepare").addEventListener("click", prepareRollback);
  $("#recovery-rollback").addEventListener("click", executeRollback);
  $("#audit-refresh").addEventListener("click", refreshAudit);
  $("#prepare-draft").addEventListener("click", async () => {
    scrollToPanel("preparation");
    await loadPreparation();
  });
  $("#review-events").addEventListener("click", () => scrollToPanel("events"));
  $("#edit-content").addEventListener("click", () => scrollToPanel("greeting"));
  $("#jump-preview").addEventListener("click", () => scrollToPanel("preview-frame-wrap"));
  $("#prep-refresh").addEventListener("click", async () => {
    await loadPreparation();
    toast("Preparation sources refreshed.");
  });
  $("#prep-merge").addEventListener("click", () => applyPreparation("merge"));
  $("#prep-replace").addEventListener("click", () => applyPreparation("replace"));
  $("#prep-discard").addEventListener("click", async () => {
    await loadPreparation();
    toast("Proposal refreshed from the saved draft.");
  });
  $("#replace-confirm").addEventListener("change", renderPreparation);

  $("#design-apply").addEventListener("click", () => {
    if (!state.designWorking || state.readOnly) return;
    const working = state.designWorking;
    state.draft.layout = working.layout;
    state.draft.design = clone(working.design || {});
    const custom = working.theme.customId ? themeRecord(working.theme.customId) : null;
    if (custom) {
      state.draft.theme = {
        id: "custom", customId: custom.id, label: custom.label,
        mode: "weekly-custom", overrides: clone(working.theme.overrides || custom.tokens),
      };
    } else {
      state.draft.theme = {
        id: working.theme.id, mode: "weekly-override",
        overrides: working.theme.overrides && Object.keys(working.theme.overrides).length
          ? clone(working.theme.overrides) : null,
      };
    }
    markDirty();
    renderThemes();
    renderLayouts();
    updateDesignState();
    schedulePreview();
    toast("Design applied to this week. Save draft to persist it.");
  });
  $("#design-discard").addEventListener("click", () => {
    syncDesignWorking();
    renderPalette();
    renderDesignControls();
    renderThemes();
    renderLayouts();
    updateDesignState();
    refreshPreview();
    toast("Design preview discarded.");
  });
  $("#design-reset").addEventListener("click", () => {
    const record = themeRecord(state.designWorking.theme.customId || state.designWorking.theme.id);
    const needsOverrides = record && (!record.builtin || record.id === "custom");
    state.designWorking.design = {};
    state.designWorking.theme.overrides = needsOverrides ? clone(record.tokens) : {};
    renderPalette();
    renderDesignControls();
    previewDesign();
    toast("Design restored to the selected theme defaults.");
  });

  $("#custom-new").addEventListener("click", newCustomWorking);
  $("#custom-duplicate").addEventListener("click", duplicateCustomTheme);
  $("#custom-save").addEventListener("click", saveCustomTheme);
  $("#custom-rename").addEventListener("click", renameCustomTheme);
  $("#custom-delete").addEventListener("click", deleteCustomTheme);
  $("#custom-restore").addEventListener("click", restoreCustomTheme);
  $("#custom-preview").addEventListener("click", previewCustomTheme);
  $("#custom-apply").addEventListener("click", applyCustomTheme);
  $("#custom-name").addEventListener("input", (event) => { state.customWorking.label = event.target.value; });
  $("#custom-base").addEventListener("change", (event) => { state.customWorking.baseThemeId = event.target.value; });

  $$(".seg").forEach((button) => {
    button.addEventListener("click", () => {
      $$(".seg").forEach((item) => item.classList.remove("is-active"));
      button.classList.add("is-active");
      state.device = button.dataset.device;
      applyDevice();
      if (state.lastPreview) renderPreview(state.lastPreview);
    });
  });
  window.addEventListener("resize", applyDevice);
  $$(".tab").forEach((button) => {
    button.addEventListener("click", () => {
      $$(".tab").forEach((item) => {
        item.classList.remove("is-active");
        item.setAttribute("aria-selected", item === button ? "true" : "false");
      });
      button.classList.add("is-active");
      ["content", "design", "release"].forEach((name) => {
        $(`#tab-${name}`).hidden = name !== button.dataset.tab;
      });
    });
  });
  window.addEventListener("beforeunload", (event) => {
    if (state.booted && serialise(state.draft) !== state.saved) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
}

bind();
loadWeek(state.week);
