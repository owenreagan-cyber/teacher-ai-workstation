// Floating companion: where it may sit, how it grows, what it says in words, and that every
// control is a real 44 px target. Electron itself is checked by static-checks and on the Mac.
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { after, test } from "node:test";

const require = createRequire(import.meta.url);
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const C = require("../out/shared/companion.js");
const { loadCompanion, saveCompanion } = require("../out/main/companion-store.js");
const V = require("../out-test/renderer/Companion.js");
const T = require("../out/shared/ipc-trust.js");

const h = React.createElement;
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "chief-companion-test-"));
after(() => fs.rmSync(dir, { recursive: true, force: true }));

const screen = { x: 0, y: 25, width: 1440, height: 875 };
const second = { x: 1440, y: 0, width: 1920, height: 1080 };

test("state names are checked", () => {
  for (const s of ["pill", "peek", "chat", "tab"]) assert.equal(C.isCompanionState(s), true);
  for (const bad of ["", "PILL", "full", null, 5, undefined, {}]) assert.equal(C.isCompanionState(bad), false);
});

test("first launch puts the pill at the top right, under the menu bar", () => {
  const b = C.defaultBounds(screen);
  assert.equal(b.x + b.width, screen.x + screen.width - C.COMPANION_MARGIN);
  assert.equal(b.y, screen.y + C.COMPANION_MARGIN);
  assert.deepEqual({ w: b.width, h: b.height }, { w: C.COMPANION_SIZES.pill.width, h: C.COMPANION_SIZES.pill.height });
});

test("growing keeps the top-right corner and stays on screen", () => {
  const pill = { x: 1000, y: 40, ...C.COMPANION_SIZES.pill };
  const chat = C.resizeAnchored(pill, "chat", [screen]);
  assert.equal(chat.x + chat.width, pill.x + pill.width, "right edge fixed");
  assert.equal(chat.y, pill.y);
  assert.deepEqual({ width: chat.width, height: chat.height }, C.COMPANION_SIZES.chat);
  const back = C.resizeAnchored(chat, "pill", [screen]);
  assert.deepEqual(back, pill, "collapsing returns to the same spot");
});

test("a pill near the bottom or left edge is pulled back on screen when it grows", () => {
  const low = { x: 10, y: 850, ...C.COMPANION_SIZES.pill };
  const chat = C.resizeAnchored(low, "chat", [screen]);
  assert.ok(chat.x >= screen.x && chat.y >= screen.y);
  assert.ok(chat.x + chat.width <= screen.x + screen.width);
  assert.ok(chat.y + chat.height <= screen.y + screen.height);
});

test("works across two screens: grows on the screen it is mostly on", () => {
  const pill = { x: 3000, y: 20, ...C.COMPANION_SIZES.pill };
  const chat = C.resizeAnchored(pill, "chat", [screen, second]);
  assert.ok(chat.x >= second.x && chat.x + chat.width <= second.x + second.width);
});

test("a saved position is used only while that screen is still connected", () => {
  assert.deepEqual(C.placePill({ x: 3000, y: 30 }, [screen, second], screen).x, 3000);
  const fallback = C.placePill({ x: 3000, y: 30 }, [screen], screen);
  assert.deepEqual(fallback, C.defaultBounds(screen), "second monitor unplugged: back to the default spot");
  assert.deepEqual(C.placePill(null, [screen], screen), C.defaultBounds(screen));
});

test("saved values are checked", () => {
  assert.deepEqual(C.sanitizeSaved({ x: 10.4, y: 20.6 }), { x: 10, y: 21 });
  for (const bad of [null, "x", 5, [], {}, { x: "1", y: 2 }, { x: NaN, y: 1 }, { x: 1e9, y: 1 }]) assert.equal(C.sanitizeSaved(bad), null);
});

test("the position file is private, atomic and forgiving", () => {
  const getPath = () => dir;
  assert.equal(loadCompanion(getPath), null);
  saveCompanion(getPath, { x: 5, y: 6 });
  assert.deepEqual(loadCompanion(getPath), { x: 5, y: 6 });
  assert.equal(fs.statSync(path.join(dir, "companion.json")).mode & 0o777, 0o600);
  assert.deepEqual(fs.readdirSync(dir).filter((f) => f.endsWith(".tmp")), []);
  fs.writeFileSync(path.join(dir, "companion.json"), "{nope");
  assert.equal(loadCompanion(getPath), null);
});

const ok = { ok: true, kill_switch: false, kill_switch_reason: null, model: "m", fallback_model: null, ollama_reachable: true, loaded_models: [] };

test("the pill says its state in words, and the dot color follows it", () => {
  assert.equal(V.pillLabel(null, null), "Checking…");
  assert.equal(V.pillLabel({ ok: false, error: "x", error_kind: "internal" }, null), "Master Chief offline");
  assert.equal(V.pillLabel({ ...ok, kill_switch: true }, 0), "Stopped");
  assert.equal(V.pillLabel(ok, 0), "All quiet");
  // The list could not be read: never report "all quiet", never a green dot.
  assert.equal(V.pillLabel(ok, null), "Can't check");
  assert.match(V.dotClass(ok, null), /muted/);
  assert.doesNotMatch(V.dotClass(ok, null), /good/);
  assert.equal(V.pillLabel(ok, 1), "1 needs you");
  assert.equal(V.pillLabel(ok, 3), "3 need you");
  assert.match(V.dotClass(ok, 0), /good/);
  assert.match(V.dotClass(ok, 2), /warn/);
  assert.match(V.dotClass({ ...ok, kill_switch: true }, 0), /bad/);
  assert.match(V.dotClass(null, null), /muted/);
});

const noop = () => {};
const need = (n) => ({ id: `n${n}`, kind: "decision", title: `Decision ${n}`, reason: `Because ${n}`, source: "x", created_at: "2026-12-24T00:00:00Z", action: null });
const chatProps = { turns: [{ ts: "t1", question: "Hi?", answer: "Hello.", tools_used: [], fast_path: false, model: null, notices: [], total_ms: 1, blocks: [] }], pending: null, error: null, input: "", asking: false, inputRef: { current: null }, onInput: noop, onSend: noop, onState: noop, onOpenMain: noop };
const views = () => ({
  pill: renderToStaticMarkup(h(V.PillView, { label: "2 need you", dot: "bg-warn", onState: noop })),
  peek: renderToStaticMarkup(h(V.PeekView, { label: "2 need you", dot: "bg-warn", needs: [need(1), need(2), need(3), need(4)], onState: noop, onOpenMain: noop })),
  chat: renderToStaticMarkup(h(V.QuickChatView, chatProps)),
  tab: renderToStaticMarkup(h(V.TabView, { label: "2 need you", dot: "bg-warn", count: 2, onState: noop })),
});

test("every button and field in all four views is at least 44 px", () => {
  for (const [name, html] of Object.entries(views())) {
    const controls = html.match(/<(button|input)\b[^>]*>/g) ?? [];
    assert.ok(controls.length >= (name === "tab" ? 1 : 2), name);
    for (const c of controls) assert.match(c, /min-h-\[44px\]/, `${name}: ${c}`);
  }
});

test("icon-only buttons have names, and the voice button says it is not ready", () => {
  const { pill, peek, chat, tab } = views();
  for (const html of [pill, peek, chat, tab]) {
    for (const b of html.match(/<button\b[^>]*>(?:(?!<\/button>).)*<\/button>/g) ?? []) {
      const text = b.replace(/<svg[\s\S]*?<\/svg>/g, "").replace(/<[^>]+>/g, "").trim();
      assert.ok(text.length > 0 || /aria-label="[^"]+"/.test(b), `unnamed button: ${b.slice(0, 80)}`);
    }
  }
  assert.match(pill, /<button[^>]*disabled[^>]*aria-label="Voice, coming later"|aria-label="Voice, coming later"[^>]*disabled/);
});

test("the pill is a drag handle, but its buttons are not", () => {
  const { pill } = views();
  assert.match(pill, /class="drag /);
  for (const b of pill.match(/<button\b[^>]*>/g)) assert.match(b, /no-drag/);
});

test("the peek lists at most three needs and the chat shows the conversation", () => {
  const { peek, chat } = views();
  assert.match(peek, /Decision 1/);
  assert.match(peek, /Decision 3/);
  assert.doesNotMatch(peek, /Decision 4/);
  assert.match(peek, />Open Master Chief</);
  assert.match(chat, /You: Hi\?/);
  assert.match(chat, /Hello\./);
  const empty = renderToStaticMarkup(h(V.PeekView, { label: "All quiet", dot: "bg-good", needs: [], onState: noop, onOpenMain: noop }));
  assert.match(empty, /Nothing needs you right now/);
  // An unreadable list is NOT "nothing": the body must say so too, not only the header.
  const unknown = renderToStaticMarkup(h(V.PeekView, { label: "Can't check", dot: "bg-muted", needs: null, onState: noop, onOpenMain: noop }));
  assert.match(unknown, /could not read your list/);
  assert.doesNotMatch(unknown, /Nothing needs you/);
});

test("the quick chat shows a thinking line and errors in words", () => {
  const busy = renderToStaticMarkup(h(V.QuickChatView, { ...chatProps, pending: "What now?", asking: true }));
  assert.match(busy, /Master Chief is thinking/);
  assert.match(busy, /disabled/);
  const err = renderToStaticMarkup(h(V.QuickChatView, { ...chatProps, error: "Something went wrong." }));
  assert.match(err, /role="alert"/);
});

test("a window bigger than the screen keeps its top-left (header and collapse button) visible", () => {
  const small = { x: 0, y: 25, width: 1024, height: 400 };
  const chat = C.resizeAnchored({ x: 600, y: 60, ...C.COMPANION_SIZES.pill }, "chat", [small]);
  assert.equal(chat.y, small.y, "top edge is on screen even though 540 px does not fit in 400 px");
  assert.ok(chat.x >= small.x);
});

test("who may call what: the companion gets only its named channels", () => {
  const base = { urlOk: true, fromMain: false, fromCompanion: false };
  // main window: everything
  for (const ch of ["chief:status", "chief:config-set", "chief:theme-set", "chief:cosd-stop"]) assert.equal(T.senderAllowed({ ...base, fromMain: true, channel: ch }), true, ch);
  // companion: its seven, nothing else
  assert.equal(T.COMPANION_CHANNELS.length, 7);
  assert.equal(T.COMPANION_CHANNELS.includes("chief:cancel-ask"), false, "no control uses it, so no permission");
  for (const ch of T.COMPANION_CHANNELS) assert.equal(T.senderAllowed({ ...base, fromCompanion: true, channel: ch }), true, ch);
  for (const ch of ["chief:config-set", "chief:theme-set", "chief:stop", "chief:resume", "chief:cosd-stop", "chief:cosd-reconnect", "chief:ops-prefs-set", "chief:devscan-execute", "chief:open-link", "chief:set-pin", "chief:set-protection", ""]) {
    assert.equal(T.senderAllowed({ ...base, fromCompanion: true, channel: ch }), false, ch);
  }
  // an unknown window, or a page that is not ours, gets nothing
  assert.equal(T.senderAllowed({ ...base, channel: "chief:status" }), false);
  assert.equal(T.senderAllowed({ ...base, fromMain: true, urlOk: false, channel: "chief:status" }), false);
  assert.equal(T.senderAllowed({ ...base, fromCompanion: true, urlOk: false, channel: "chief:status" }), false);
});

const item = (n) => need(n);
test("an unreadable needs list is unknown, never empty", () => {
  assert.equal(V.needsFromHome(null), null, "the call threw");
  assert.equal(V.needsFromHome({ ok: false }), null, "the daemon said no");
  assert.equal(V.needsFromHome({ ok: true, needs: { status: "unavailable", data: null } }), null);
  assert.equal(V.needsFromHome({ ok: true, needs: { status: "unavailable", data: { items: [] } } }), null);
  assert.equal(V.needsFromHome({ ok: true, needs: { status: "stale", data: { items: [] } } }), null, "stale and empty is not all quiet");
  assert.equal(V.needsFromHome({ ok: true, needs: { status: "updating", data: { items: [] } } }), null);
  assert.deepEqual(V.needsFromHome({ ok: true, needs: { status: "current", data: { items: [] } } }), [], "only a current empty list is all quiet");
  assert.equal(V.needsFromHome({ ok: true, needs: { status: "stale", data: { items: [item(1)] } } }).length, 1, "stale items are still shown");
  assert.equal(V.pillLabel(ok, V.needsFromHome(null)?.length ?? null), "Can't check");
});

test("a reply of the wrong shape is unknown, not a crash", () => {
  for (const bad of [{ ok: true, needs: { status: "current", data: { items: "x" } } }, { ok: true, needs: { status: "current", data: { items: null } } }, { ok: true, needs: { status: "stale", data: {} } }, { ok: true, needs: { status: "current", data: 5 } }]) {
    assert.equal(V.needsFromHome(bad), null);
  }
});

const turn = (q) => ({ ts: "t", question: q, answer: "a", tools_used: [], fast_path: false, model: null, notices: [], total_ms: 1, blocks: [] });
test("a quick-chat send never throws and never loses the question", async () => {
  const good = await V.quickAsk({ ask: async () => ({ ok: true, ...turn("") }), history: async () => ({ ok: true, turns: [turn("x")] }) }, "x");
  assert.equal(good.ok, true);
  assert.equal(good.turns.length, 1);
  const noHistory = await V.quickAsk({ ask: async () => ({ ok: true, ...turn("") }), history: async () => { throw new Error("down"); } }, "x");
  assert.equal(noHistory.ok, true);
  assert.equal(noHistory.turns, null, "history failed: the caller appends this turn instead");
  assert.equal(noHistory.turn.question, "x");
  const refused = await V.quickAsk({ ask: async () => ({ ok: false, error: "no", error_kind: "usage" }), history: async () => ({ ok: true, turns: [] }) }, "x");
  assert.equal(refused.ok, false);
  assert.ok(refused.error.length > 0);
  const threw = await V.quickAsk({ ask: async () => { throw new Error("untrusted sender"); }, history: async () => ({ ok: true, turns: [] }) }, "x");
  assert.equal(threw.ok, false);
  assert.match(threw.error, /back in the box/);
});

// ---- Tucking to the screen edge ----
const tabSize = C.COMPANION_SIZES.tab;

test("tucking snaps to the nearer side of the screen it is on, at the same height", () => {
  const right = C.tabBounds({ x: 1000, y: 120, ...C.COMPANION_SIZES.pill }, [screen]);
  assert.equal(right.x + right.width, screen.x + screen.width, "flush right");
  assert.equal(right.y, 120);
  assert.deepEqual({ w: right.width, h: right.height }, { w: tabSize.width, h: tabSize.height });
  const left = C.tabBounds({ x: 40, y: 300, ...C.COMPANION_SIZES.pill }, [screen]);
  assert.equal(left.x, screen.x, "flush left");
  assert.equal(left.y, 300);
});

test("tucking works on a second screen and never leaves the screen", () => {
  const onSecond = C.tabBounds({ x: 3000, y: 50, ...C.COMPANION_SIZES.pill }, [screen, second]);
  assert.equal(onSecond.x + onSecond.width, second.x + second.width);
  const low = C.tabBounds({ x: 1000, y: 2000, ...C.COMPANION_SIZES.pill }, [screen]);
  assert.ok(low.y + low.height <= screen.y + screen.height);
});

test("coming back from a tuck returns to the remembered spot (kept on screen)", () => {
  const pill = { x: 900, y: 140, ...C.COMPANION_SIZES.pill };
  const tucked = C.transition(pill, "pill", "tab", null, [screen]);
  assert.equal(tucked.bounds.x + tucked.bounds.width, screen.x + screen.width);
  assert.deepEqual(tucked.remembered, pill);
  const back = C.transition(tucked.bounds, "tab", "pill", tucked.remembered, [screen]);
  assert.deepEqual(back.bounds, pill);
  assert.equal(back.remembered, null);
  // tucking again from the tab does not forget the first spot
  assert.deepEqual(C.transition(tucked.bounds, "tab", "tab", tucked.remembered, [screen]).remembered, pill);
});

test("opening from a tab with nothing remembered still lands on screen, growing from the edge", () => {
  const tab = { x: 0, y: 200, ...tabSize };
  const pill = C.transition(tab, "tab", "pill", null, [screen]);
  assert.ok(pill.bounds.x >= screen.x && pill.bounds.x + pill.bounds.width <= screen.x + screen.width);
  assert.deepEqual({ w: pill.bounds.width, h: pill.bounds.height }, { w: C.COMPANION_SIZES.pill.width, h: C.COMPANION_SIZES.pill.height });
});

test("the other state changes behave as before (top-right corner stays put)", () => {
  const pill = { x: 1000, y: 40, ...C.COMPANION_SIZES.pill };
  const chat = C.transition(pill, "pill", "chat", null, [screen]);
  assert.equal(chat.bounds.x + chat.bounds.width, pill.x + pill.width);
  assert.equal(chat.remembered, null);
});

test("the pill offers a tuck button and the tab says its state in words", () => {
  const { pill, tab } = views();
  assert.match(pill, /aria-label="Tuck to the screen edge"/);
  assert.match(tab, /Master Chief, 2 need you\. Open the pill/);
  assert.match(tab, />2</, "the count is a number, not only a color");
  assert.doesNotMatch(tab, /class="drag /, "the tab is a click target, not a drag handle");
  assert.doesNotMatch(renderToStaticMarkup(h(V.TabView, { label: "All quiet", dot: "bg-good", count: 0, onState: noop })), />0</);
});

test("the pill is wide enough for its status line and four 44 px buttons", () => {
  // 24 px dot area + 4 buttons of 44 + 4 gaps of 8 + padding 16 + at least ~100 px of status text.
  // The old 316 px pill (three buttons) must fail this, so widening it cannot be quietly reverted.
  const needed = 24 + 4 * 44 + 4 * 8 + 16 + 100;
  assert.equal(needed, 348);
  assert.ok(C.COMPANION_SIZES.pill.width >= needed);
  assert.ok(316 < needed);
});
