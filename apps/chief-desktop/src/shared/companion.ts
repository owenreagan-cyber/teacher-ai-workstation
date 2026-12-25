// The floating companion: pill, peek and quick chat. Pure rules (sizes, where the window may sit,
// how it grows) so tests run them without Electron.

// "tab" is the tucked state: a slim tab flush against the left or right screen edge.
export type CompanionState = "pill" | "peek" | "chat" | "tab";
export const COMPANION_STATES: CompanionState[] = ["pill", "peek", "chat", "tab"];

export const COMPANION_SIZES: Record<CompanionState, { width: number; height: number }> = {
  pill: { width: 352, height: 64 }, // wide enough for the status line and four 44 px buttons
  tab: { width: 48, height: 64 },
  peek: { width: 360, height: 252 },
  chat: { width: 380, height: 540 },
};

export const COMPANION_MARGIN = 16;
const MIN_VISIBLE = 48; // a saved position counts only if this much of the pill is on a screen

export type Rect = { x: number; y: number; width: number; height: number };
export type CompanionSaved = { x: number; y: number };

export function isCompanionState(v: unknown): v is CompanionState {
  return typeof v === "string" && (COMPANION_STATES as string[]).includes(v);
}

const overlap = (a: Rect, b: Rect): number => Math.max(0, Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y));

// Keep a window fully inside one work area (the one it overlaps most).
export function clampToAreas(r: Rect, areas: Rect[]): Rect {
  if (areas.length === 0) return r;
  const area = areas.reduce((best, a) => (overlap(r, a) > overlap(r, best) ? a : best), areas[0]);
  // Max last: if the window is bigger than the screen, its top-left (drag header, collapse button) stays visible.
  const x = Math.max(Math.min(r.x, area.x + area.width - r.width), area.x);
  const y = Math.max(Math.min(r.y, area.y + area.height - r.height), area.y);
  return { ...r, x: Math.round(x), y: Math.round(y) };
}

// First launch: top right of the main screen, under the menu bar.
export function defaultBounds(area: Rect, state: CompanionState = "pill"): Rect {
  const s = COMPANION_SIZES[state];
  return { x: area.x + area.width - s.width - COMPANION_MARGIN, y: area.y + COMPANION_MARGIN, ...s };
}

// A remembered position is used only if the pill would still be visible on a connected screen
// (a second monitor may have been unplugged since).
export function placePill(saved: CompanionSaved | null, areas: Rect[], main: Rect): Rect {
  const s = COMPANION_SIZES.pill;
  if (saved) {
    const r = { x: saved.x, y: saved.y, ...s };
    if (areas.some((a) => overlap(r, a) >= MIN_VISIBLE * MIN_VISIBLE)) return clampToAreas(r, areas);
  }
  return defaultBounds(main);
}

// Growing or shrinking keeps the top-right corner where it is, so the pill expands left and down
// and never jumps. The result is kept on screen.
export function resizeAnchored(cur: Rect, state: CompanionState, areas: Rect[]): Rect {
  const s = COMPANION_SIZES[state];
  return clampToAreas({ x: cur.x + cur.width - s.width, y: cur.y, ...s }, areas);
}

const mostOverlapped = (r: Rect, areas: Rect[]): Rect => areas.reduce((best, a) => (overlap(r, a) > overlap(r, best) ? a : best), areas[0]!);

// The tucked tab: flush against the left or right edge of the screen the window is mostly on, whichever
// side its center is nearer, at the same height. Kept on screen.
export function tabBounds(cur: Rect, areas: Rect[]): Rect {
  const s = COMPANION_SIZES.tab;
  if (areas.length === 0) return { x: cur.x + cur.width - s.width, y: cur.y, ...s };
  const area = mostOverlapped(cur, areas);
  const left = cur.x + cur.width / 2 < area.x + area.width / 2;
  return clampToAreas({ x: left ? area.x : area.x + area.width - s.width, y: cur.y, ...s }, areas);
}

// One change of state: where the window goes and what to remember. Tucking remembers where the window was,
// so coming back puts it exactly there (not stuck at the edge). Anything else grows or shrinks anchored at
// the top-right corner, as before.
export function transition(cur: Rect, from: CompanionState, to: CompanionState, remembered: Rect | null, areas: Rect[]): { bounds: Rect; remembered: Rect | null } {
  if (to === "tab") return { bounds: tabBounds(cur, areas), remembered: from === "tab" ? remembered : cur };
  if (from === "tab" && remembered) return { bounds: resizeAnchored(remembered, to, areas), remembered: null };
  return { bounds: resizeAnchored(cur, to, areas), remembered: null };
}

export function sanitizeSaved(raw: unknown): CompanionSaved | null {
  if (typeof raw !== "object" || raw === null) return null;
  const r = raw as Record<string, unknown>;
  const ok = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && Math.abs(n) < 100_000;
  return ok(r.x) && ok(r.y) ? { x: Math.round(r.x), y: Math.round(r.y) } : null;
}
