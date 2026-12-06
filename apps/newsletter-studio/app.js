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
  try {
    const result = await api("/api/newsletter/preview", {
      method: "POST",
      body: JSON.stringify({ week: state.week, draft: payloadFor(state.designWorking || designFromDraft()) }),
    });
    if (sequence !== state.previewSeq) return; // a newer request already won
    state.summary = result.summary;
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
    $("#preview-frame").srcdoc = "";
    const box = $("#preview-error");
    box.hidden = false;
    box.textContent = `Preview unavailable: ${error.message}`;
    $("#preview-meta").textContent = "Rendering failed — fix the inputs below.";
  }
}

function renderPreview(result) {
  $("#preview-frame").srcdoc = result.preview || "";
  const layout = layoutRecord((result.design && result.design.layoutId) || (result.layout || ""));
  const label = layout ? layout.label : (result.layout || "Layout");
  $("#preview-meta").textContent = `${result.week.title} · ${label} · rendered ${new Date(result.generatedAt).toLocaleTimeString()}`;
  const line = $("#preview-design-line");
  if (line && result.fingerprint) {
    line.textContent = `Content hash ${String(result.fingerprint.contentHash).slice(0, 12)} · ${result.fingerprint.sectionCount} sections · ${result.fingerprint.linkCount} links. Theme changes cannot alter this hash.`;
  }
}

/* ------------------------------------------------------------------ load */

async function loadWeek(week) {
  $("#load-error").hidden = true;
  try {
    const data = await api(`/api/newsletter/state?week=${encodeURIComponent(week)}`);
    state.week = data.week.code;
    state.weeks = data.weeks;
    state.readOnly = data.readOnly;
    state.draft = data.draft;
    state.themes = data.themes || [];
    state.customThemes = data.customThemes || [];
    state.layouts = data.layouts || [];
    state.designOptions = data.designOptions;
    state.themeStore = data.themeStore;
    state.designQa = data.designQa;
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
