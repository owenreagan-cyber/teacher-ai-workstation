/* Newsletter Studio 3.0 — NS3-A UI.
   Local drafts and previews only. No Canvas calls, no raw HTML injection. */
"use strict";

const TOKEN = (document.querySelector('meta[name="studio-token"]') || {}).content || "";
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const state = {
  week: "Q2W9",
  weeks: [],
  readOnly: false,
  draft: null,
  saved: "",
  summary: null,
  themes: [],
  previewTimer: null,
  device: "desktop",
  booted: false,
};

function serialise(draft) {
  const copy = JSON.parse(JSON.stringify(draft || {}));
  ["savedAt", "revision", "history", "schemaVersion", "status"].forEach((key) => delete copy[key]);
  return JSON.stringify(copy);
}

function payload() {
  const draft = state.draft;
  return {
    theme: { id: draft.theme.id },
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
  state.toastTimer = setTimeout(() => { node.hidden = true; }, 4200);
}

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  Object.entries(attrs).forEach(([key, value]) => {
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value;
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

/* ------------------------------------------------------------------ state */

function markDirty() {
  const dirty = serialise(state.draft) !== state.saved;
  $("#dirty-dot").hidden = !dirty;
  $("#save").disabled = state.readOnly || !dirty;
  $("#revert").disabled = state.readOnly || !dirty;
}

function applyDevice() {
  // Render at true device width, then scale down to fit the panel so the
  // preview stays honest about layout without horizontal scrolling.
  const wrap = $("#preview-frame-wrap");
  const frame = $("#preview-frame");
  if (!wrap || !frame) return;
  const available = Math.max(280, wrap.clientWidth - 20);
  const width = state.device === "tablet" ? 760 : state.device === "mobile" ? 380 : available;
  const scale = Math.min(1, available / width);
  frame.className = `preview-frame device-${state.device}`;
  frame.style.width = `${width}px`;
  frame.style.height = "640px";
  frame.style.transformOrigin = "top center";
  frame.style.transform = scale < 1 ? `scale(${scale})` : "none";
  wrap.style.height = `${Math.round(640 * scale + 20)}px`;
}

function schedulePreview() {
  markDirty();
  clearTimeout(state.previewTimer);
  state.previewTimer = setTimeout(refreshPreview, 380);
}

async function refreshPreview() {
  if (!state.draft) return;
  try {
    const result = await api("/api/newsletter/preview", {
      method: "POST",
      body: JSON.stringify({ week: state.week, draft: payload() }),
    });
    state.summary = result.summary;
    renderReadiness(result.summary, result.generatedAt);
    if (!result.html) {
      // Never keep a stale preview that looks successful.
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
    $("#preview-frame").srcdoc = "";
    const box = $("#preview-error");
    box.hidden = false;
    box.textContent = `Preview unavailable: ${error.message}`;
    $("#preview-meta").textContent = "Rendering failed — fix the inputs below.";
  }
}

function renderPreview(result) {
  $("#preview-frame").srcdoc = result.preview || "";
  $("#preview-meta").textContent = `${result.week.title} · rendered ${new Date(result.generatedAt).toLocaleTimeString()}`;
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
    state.themes = data.themes;
    state.saved = serialise(data.draft);
    state.summary = data.summary;
    populateWeeks();
    renderHeader(data);
    renderPermanent(data.registrySections);
    renderGreeting();
    renderDates();
    renderHoliday();
    renderClosing();
    renderThemes(data.monthlyDefault);
    $("#birthdays-include").checked = data.draft.birthdays.include !== false;
    applyReadOnly();
    renderReadiness(data.summary, data.draft.savedAt);
    renderHistory(data.history);
    if (data.corruption) {
      const box = $("#load-error");
      box.hidden = false;
      box.textContent = `${data.corruption.message} Saving now replaces it.`;
      // Force the save path so the teacher can recover without losing access.
      state.saved = "__corrupt__";
    }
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
    list.append(el("li", { html: "<span class='muted'>No local drafts or candidates yet.</span>" }));
    return;
  }
  items.forEach((item) => {
    const left = el("div", {}, [
      el("span", { text: item.label }),
      el("small", { text: `${item.kind.toUpperCase()} · ${item.at ? new Date(item.at).toLocaleString() : "unknown time"}` }),
      item.sha256 ? el("code", { text: item.sha256.slice(0, 12) }) : null,
    ]);
    const right = el("span", {
      class: `state ${item.result === "PASS" ? "PASS" : item.kind === "draft" ? "WARN" : "WARN"}`,
      text: item.result || "—",
    });
    list.append(el("li", {}, [left, right]));
  });
}

/* ------------------------------------------------------------------ editor */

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

function renderThemes(monthlyDefault) {
  const grid = $("#theme-grid");
  grid.innerHTML = "";
  state.themes.forEach((theme) => {
    const selected = state.draft.theme.id === theme.id;
    const card = el("button", {
      type: "button", class: `theme-card${selected ? " is-selected" : ""}`,
      role: "radio", "aria-checked": selected ? "true" : "false",
      onclick: () => {
        state.draft.theme.id = theme.id;
        renderThemes(monthlyDefault);
        schedulePreview();
      },
    }, [
      el("span", { class: "theme-swatch", "aria-hidden": "true" }, [
        el("span", { style: `background:${theme.swatch.banner}` }),
        el("span", { style: `background:${theme.swatch.surface}` }),
        el("span", { style: `background:${theme.swatch.accent}` }),
      ]),
      el("strong", { text: theme.label }),
      el("small", { text: theme.id === monthlyDefault ? "Month default" : theme.status === "READY" ? "Ready" : "Token ready" }),
    ]);
    grid.append(card);
  });
  $("#theme-hint").textContent = monthlyDefault
    ? `This month defaults to ${monthlyDefault}. A week-specific choice overrides it; content is unchanged.`
    : "A week-specific choice overrides the monthly default; content is unchanged.";
}

function applyReadOnly() {
  const controls = $$("#editor input, #editor textarea, #editor select, #editor button, #theme-grid button");
  controls.forEach((control) => { control.disabled = state.readOnly; });
  $("#save").disabled = state.readOnly;
  $("#revert").disabled = state.readOnly;
  $("#export").disabled = state.readOnly;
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
    row("Browser visual QA", "NOT_RUN", "headless runner not part of NS3-A"),
    row("Overflow / clipping", "NOT_RUN", "browser runner required"),
  );
  design.append(el("p", { class: "section-note", text: "Desktop, tablet, and mobile previews are live below. Automated browser checks are not run in this phase and are not reported as passed." }));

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
      body: JSON.stringify({ week: state.week, draft: payload() }),
    });
    state.draft = { ...state.draft, savedAt: result.savedAt, revision: result.revision, history: result.draft.history };
    state.saved = serialise(state.draft);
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
      $$(".tab").forEach((item) => item.classList.remove("is-active"));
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
