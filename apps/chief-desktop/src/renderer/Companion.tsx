import { useCallback, useEffect, useRef, useState } from "react";

import type { CompanionState } from "../shared/companion";
import { SHIELD, STAR } from "../shared/trayShape";
import type { NeedItem } from "../shared/home";
import type { ChiefBridge, ErrorKind, StatusResult, Turn } from "../shared/types";
import { errorMessage } from "./messages";
import { useTheme } from "./useTheme";

const QUICK_SESSION = "quick";
const POLL_MS = 30_000;
const THEME_POLL_MS = 8_000;

const BTN = "no-drag inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full border border-line px-3 text-ink hover:bg-accent-soft";
const PRIMARY = "no-drag inline-flex min-h-[44px] items-center justify-center rounded-full bg-accent px-4 font-medium text-on-accent";

function Icon({ d }: { d: string }) {
  return (
    <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  );
}
const ICON = {
  mic: "M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM19 11a7 7 0 0 1-14 0M12 18v3",
  down: "M6 9l6 6 6-6",
  up: "M6 15l6-6 6 6",
  chat: "M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z",
  open: "M14 4h6v6M10 14L20 4M20 14v6H4V4h6",
  tuck: "M10 6l6 6-6 6M20 5v14", // a chevron toward a bar: tuck to the screen edge
};

// The shield mark (same shape as the app and menu bar icon): outer shield, star cut out.
const ring = (pts: readonly (readonly [number, number])[]) => `M${pts.map(([x, y]) => `${x} ${y}`).join("L")}Z`;
const MARK = ring(SHIELD) + ring(STAR);

// The pill's list of needs from a home reply. null means "could not read it", never "nothing":
// only a current section may say the list is empty; a stale or unavailable one is "unknown"
// unless it still holds items to show.
export function needsFromHome(home: { ok: boolean; needs?: { status: string; data: { items: NeedItem[] } | null } } | null): NeedItem[] | null {
  if (!home || !home.ok || !home.needs || !home.needs.data) return null;
  const items = home.needs.data.items;
  if (!Array.isArray(items)) return null;
  if (home.needs.status === "current") return items;
  return items.length > 0 ? items : null;
}

// One quick-chat question. Never throws: a failure comes back as a message, and the caller puts the
// question back in the box.
export async function quickAsk(
  bridge: Pick<ChiefBridge, "ask" | "history">,
  q: string,
): Promise<{ ok: true; turns: Turn[] | null; turn: Turn } | { ok: false; error: string }> {
  try {
    const res = await bridge.ask(q, QUICK_SESSION);
    if (!res.ok) return { ok: false, error: errorMessage(res.error_kind as ErrorKind, res.error) };
    const h = await bridge.history(QUICK_SESSION).catch(() => null);
    return { ok: true, turns: h && h.ok ? h.turns : null, turn: { ...res, question: q } };
  } catch {
    return { ok: false, error: "Master Chief could not be reached. Your question is back in the box." };
  }
}

// What the pill says, in words (never color alone).
export function pillLabel(status: StatusResult | null, needs: number | null): string {
  if (status === null) return "Checking…";
  if (!status.ok) return "Master Chief offline";
  if (status.kill_switch) return "Stopped";
  if (needs === null) return "Can't check";
  if (needs > 0) return needs === 1 ? "1 needs you" : `${needs} need you`;
  return "All quiet";
}

export function dotClass(status: StatusResult | null, needs: number | null): string {
  if (status === null || !status.ok) return "bg-muted";
  if (status.kill_switch) return "bg-bad";
  if (needs === null) return "bg-muted";
  return needs > 0 ? "bg-warn" : "bg-good";
}

type ViewProps = {
  label: string;
  dot: string;
  needs: NeedItem[] | null; // null = could not read the list (never the same as "nothing")
  onState(next: CompanionState): void;
  onOpenMain(): void;
};

export function PillView({ label, dot, onState }: Pick<ViewProps, "label" | "dot" | "onState">) {
  return (
    <div className="drag flex h-full items-center gap-2 px-3">
      <span aria-hidden="true" className={`h-3 w-3 shrink-0 rounded-full ${dot}`} />
      <span role="status" className="min-w-0 flex-1 truncate font-medium text-ink">{label}</span>
      <button type="button" className={BTN} disabled aria-label="Voice, coming later" title="Voice comes later">
        <Icon d={ICON.mic} />
      </button>
      <button type="button" className={BTN} aria-label="Peek: what needs you" title="Peek: what needs you" aria-expanded="false" onClick={() => onState("peek")}>
        <Icon d={ICON.down} />
      </button>
      <button type="button" className={BTN} aria-label="Open quick chat" title="Quick chat" onClick={() => onState("chat")}>
        <Icon d={ICON.chat} />
      </button>
      <button type="button" className={BTN} aria-label="Tuck to the screen edge" title="Tuck to the screen edge" onClick={() => onState("tab")}>
        <Icon d={ICON.tuck} />
      </button>
    </div>
  );
}

// The tucked state: a slim tab against the screen edge. One click brings the pill back where it was. It says
// its state in words for screen readers and shows the count as a number, never by color alone.
export function TabView({ label, dot, count, onState }: { label: string; dot: string; count: number | null; onState(next: CompanionState): void }) {
  return (
    <button
      type="button"
      className="no-drag flex h-full min-h-[44px] w-full min-w-[44px] flex-col items-center justify-center gap-1 text-ink hover:bg-accent-soft"
      aria-label={`Master Chief, ${label}. Open the pill`}
      title={`Master Chief: ${label}. Click to open.`}
      onClick={() => onState("pill")}
    >
      <svg aria-hidden="true" width="18" height="18" viewBox="0 0 18 18" fill="currentColor" fillRule="evenodd">
        <path d={MARK} />
      </svg>
      <span className="flex items-center gap-1">
        <span aria-hidden="true" className={`h-2.5 w-2.5 rounded-full ${dot}`} />
        {count !== null && count > 0 && <span className="text-[12px] font-semibold leading-none">{count}</span>}
      </span>
    </button>
  );
}

export function PeekView({ label, dot, needs, onState, onOpenMain }: ViewProps) {
  return (
    <div className="flex h-full flex-col">
      <div className="drag flex items-center gap-2 px-3 pt-2">
        <span aria-hidden="true" className={`h-3 w-3 shrink-0 rounded-full ${dot}`} />
        <span role="status" className="min-w-0 flex-1 truncate font-medium text-ink">{label}</span>
        <button type="button" className={BTN} aria-label="Collapse to the pill" title="Back to the pill" aria-expanded="true" onClick={() => onState("pill")}>
          <Icon d={ICON.up} />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-2">
        {needs === null ? (
          <p className="text-muted">Master Chief could not read your list just now. Open Master Chief to check.</p>
        ) : needs.length === 0 ? (
          <p className="text-muted">Nothing needs you right now.</p>
        ) : (
          <ul className="space-y-2">
            {needs.slice(0, 3).map((n) => (
              <li key={n.id}>
                <div className="font-medium text-ink">{n.title}</div>
                <div className="truncate text-muted">{n.reason}</div>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="flex gap-2 px-3 pb-3">
        <button type="button" className={PRIMARY} onClick={onOpenMain}>Open Master Chief</button>
        <button type="button" className={BTN} onClick={() => onState("chat")}>Quick chat</button>
      </div>
    </div>
  );
}

export type ChatViewProps = {
  turns: Turn[];
  pending: string | null;
  error: string | null;
  input: string;
  asking: boolean;
  inputRef: React.RefObject<HTMLInputElement | null>;
  onInput(v: string): void;
  onSend(): void;
  onState(next: CompanionState): void;
  onOpenMain(): void;
};

export function QuickChatView(p: ChatViewProps) {
  return (
    <div className="flex h-full flex-col">
      <div className="drag flex items-center gap-2 border-b border-line px-3 py-1">
        <span className="min-w-0 flex-1 truncate font-medium text-ink">Quick chat</span>
        <button type="button" className={BTN} aria-label="Open the full Master Chief window" title="Open Master Chief" onClick={p.onOpenMain}>
          <Icon d={ICON.open} />
        </button>
        <button type="button" className={BTN} aria-label="Collapse to the pill" title="Back to the pill" onClick={() => p.onState("pill")}>
          <Icon d={ICON.up} />
        </button>
      </div>
      <div className="selectable min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3" aria-live="polite">
        {p.turns.length === 0 && p.pending === null && <p className="text-muted">Ask Master Chief anything. Conversations stay on this Mac.</p>}
        {p.turns.slice(-8).map((t) => (
          <div key={t.ts} className="space-y-1">
            <div className="text-muted">You: {t.question}</div>
            <div className="whitespace-pre-wrap text-ink">{t.answer}</div>
          </div>
        ))}
        {p.pending !== null && (
          <div className="space-y-1">
            <div className="text-muted">You: {p.pending}</div>
            <div role="status" className="text-muted">Master Chief is thinking…</div>
          </div>
        )}
        {p.error && <p role="alert" className="text-bad">{p.error}</p>}
      </div>
      <form
        className="flex gap-2 border-t border-line p-3"
        onSubmit={(e) => {
          e.preventDefault();
          p.onSend();
        }}
      >
        <input
          ref={p.inputRef}
          aria-label="Message Master Chief"
          maxLength={2000}
          className="no-drag min-h-[44px] min-w-0 flex-1 rounded-full border border-line bg-bg px-4 text-ink placeholder:text-muted"
          placeholder="Ask Master Chief…"
          value={p.input}
          onChange={(e) => p.onInput(e.target.value)}
          disabled={p.asking}
        />
        <button type="submit" className={PRIMARY} disabled={p.asking || !p.input.trim()}>Send</button>
      </form>
    </div>
  );
}

export function CompanionApp({ bridge = window.chief }: { bridge?: ChiefBridge }) {
  const [view, setView] = useState<CompanionState>("tab");
  const [status, setStatus] = useState<StatusResult | null>(null);
  const [needs, setNeeds] = useState<NeedItem[] | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [asking, setAsking] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const theme = useTheme(bridge);

  // The pill has a see-through window; the page behind it must be see-through too.
  useEffect(() => {
    document.documentElement.classList.add("companion");
    return () => document.documentElement.classList.remove("companion");
  }, []);

  const refresh = useCallback(async () => {
    const [st, home] = await Promise.allSettled([bridge.status(), bridge.home(true)]);
    // Set both together so the pill never shows a half-known state.
    const unreachable: StatusResult = { ok: false, error: "Could not reach Master Chief.", error_kind: "internal" };
    setStatus(st.status === "fulfilled" ? st.value : unreachable);
    setNeeds(needsFromHome(home.status === "fulfilled" ? (home.value as Parameters<typeof needsFromHome>[0]) : null));
  }, [bridge]);

  // A new window starts tucked to the screen edge; make sure the window and the page agree (also after a reload).
  useEffect(() => {
    bridge.companionSet("tab").catch(() => undefined);
  }, [bridge]);

  useEffect(() => {
    void refresh();
    const t = setInterval(() => {
      if (!document.hidden) void refresh(); // nothing to update while the pill is hidden from the tray
    }, POLL_MS);
    return () => clearInterval(t);
  }, [refresh]);

  // A theme kept in the main window shows up here within a few seconds.
  const { reload } = theme;
  useEffect(() => {
    const t = setInterval(() => {
      if (!document.hidden) void Promise.resolve(reload()).catch(() => undefined);
    }, THEME_POLL_MS);
    return () => clearInterval(t);
  }, [reload]);

  // A state change that failed must say so, not silently do nothing. The notice replaces the status words for a few seconds.
  const [notice, setNotice] = useState<string | null>(null);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      clearTimeout(noticeTimer.current);
    };
  }, []);
  const viewRef = useRef<CompanionState>("tab");
  const seq = useRef(0);
  const go = useCallback(
    (next: CompanionState) => {
      const before = viewRef.current;
      const mine = ++seq.current;
      clearTimeout(noticeTimer.current); // a new attempt drops an old failure message
      setNotice(null);
      viewRef.current = next;
      setView(next);
      bridge
        .companionSet(next)
        .then(() => {
          if (next === "chat") setTimeout(() => inputRef.current?.focus(), 0);
        })
        .catch(() => {
          // The window did not change size, so the page must not pretend it did. Only the newest
          // request may undo itself; an older failure must not override a later click.
          if (mine !== seq.current || !alive.current) return;
          viewRef.current = before;
          setView(before);
          setNotice("That didn't work. Try again.");
          clearTimeout(noticeTimer.current);
          noticeTimer.current = setTimeout(() => setNotice(null), 5000);
        });
    },
    [bridge],
  );

  useEffect(() => {
    if (view !== "chat") return;
    bridge.history(QUICK_SESSION).then((res) => res.ok && setTurns(res.turns)).catch(() => undefined);
  }, [view, bridge]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && (view === "peek" || view === "chat")) go("pill");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [view, go]);

  const send = async () => {
    const q = input.trim();
    if (!q || asking) return;
    setAsking(true);
    setPending(q);
    setInput("");
    setError(null);
    try {
      const r = await quickAsk(bridge, q);
      if (r.ok) setTurns((prev) => r.turns ?? [...prev, r.turn]);
      else {
        setError(r.error);
        setInput(q);
      }
    } finally {
      setPending(null);
      setAsking(false);
      inputRef.current?.focus();
    }
  };

  const count = needs === null ? null : needs.length;
  const label = notice ?? pillLabel(status, count);
  const dot = dotClass(status, count);
  const common = { label, dot, needs, onState: go, onOpenMain: () => void bridge.companionOpenMain().catch(() => undefined) };
  return (
    <div className={`companion-shell h-screen w-screen overflow-hidden ${theme.loaded ? "" : "invisible"}`}>
      {view === "pill" && <PillView label={label} dot={dot} onState={go} />}
      {view === "tab" && <TabView label={label} dot={dot} count={count} onState={go} />}
      {view === "peek" && <PeekView {...common} />}
      {view === "chat" && (
        <QuickChatView turns={turns} pending={pending} error={error} input={input} asking={asking} inputRef={inputRef} onInput={setInput} onSend={() => void send()} onState={go} onOpenMain={common.onOpenMain} />
      )}
    </div>
  );
}
