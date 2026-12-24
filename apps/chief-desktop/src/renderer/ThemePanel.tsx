import { useState } from "react";

import { checkTheme, parseThemeIntent, PRESETS, type Theme, type ThemeMode } from "../shared/theme";
import { PREVIEW_SECONDS, type Preview } from "./useTheme";

const CHIPS = ["Make it warmer", "Calmer, less glow", "Bigger text", "High contrast"];
const BTN = "min-h-[44px] rounded-full border border-line px-4 text-ink hover:bg-accent-soft";

type Props = {
  active: Theme | null;
  saved: Theme[];
  preview: Preview | null;
  error: string | null;
  onPreview(theme: Theme, summary: string): void;
  onKeep(): void;
  onUndo(): void;
  onReset(): void;
  onClose(): void;
};

export function ThemePanel({ active, saved, preview, error, onPreview, onKeep, onUndo, onReset, onClose }: Props) {
  const [text, setText] = useState("");
  const [reply, setReply] = useState<string | null>(null);

  const ask = (message: string) => {
    const system: ThemeMode = typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
    const intent = parseThemeIntent(message, preview?.theme ?? active, system);
    if (!intent) {
      setReply("I can do: warmer, cooler, light, dark, bigger text, calmer, rounder, sharper, high contrast, or reset.");
      return;
    }
    setReply(intent.summary);
    if (intent.reset) onReset();
    else onPreview(intent.theme, intent.summary);
  };

  const shown = preview?.theme ?? active;
  const presetList = [PRESETS.midnight, PRESETS["warm-dusk"], PRESETS["school-light"], PRESETS["warm-light"], PRESETS["high-contrast"], ...saved.filter((s) => !Object.values(PRESETS).some((p) => JSON.stringify(p) === JSON.stringify(s)))];

  return (
    <section aria-label="Theme" className="no-drag absolute right-4 top-[48px] z-20 max-h-[calc(100vh-64px)] w-[360px] overflow-y-auto rounded-[var(--radius-card,18px)] border border-line bg-surface p-4 shadow-xl">
      <div className="flex items-center justify-between">
        <h2 className="text-[1.15em] font-semibold text-ink">Theme</h2>
        <button type="button" className={BTN} onClick={onClose} aria-label={preview ? "Undo the preview and close" : "Close theme panel"}>{preview ? "Undo and close" : "Close"}</button>
      </div>

      {preview && (
        <div role="status" className="mt-3 rounded-[var(--radius-card,14px)] border border-warn bg-warn-soft p-3 text-ink">
          <p>
            Previewing “{preview.theme.name}”. Undoes itself in {PREVIEW_SECONDS} seconds.
          </p>
          <div className="mt-2 flex gap-2">
            <button type="button" className={BTN} onClick={onUndo}>Undo</button>
            <button type="button" className="min-h-[44px] rounded-full bg-accent px-4 font-medium text-on-accent" onClick={onKeep}>Keep this theme</button>
          </div>
        </div>
      )}
      {error && <p role="alert" className="mt-3 text-bad">{error}</p>}

      <form
        className="mt-3 flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) ask(text);
          setText("");
        }}
      >
        <input
          maxLength={200}
          aria-label="Describe the look you want"
          className="min-h-[44px] min-w-0 flex-1 rounded-full border border-line bg-bg px-4 text-ink placeholder:text-muted"
          placeholder="Try: make it warmer"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" className="min-h-[44px] rounded-full bg-accent px-4 font-medium text-on-accent">Apply</button>
      </form>
      {reply && <p className="mt-2 text-muted">{reply}</p>}
      <div className="mt-2 flex flex-wrap gap-2">
        {CHIPS.map((c) => (
          <button key={c} type="button" className={BTN + " whitespace-nowrap"} onClick={() => ask(c)}>{c}</button>
        ))}
      </div>

      <h3 className="mt-4 font-medium text-ink">Checked before you saw it</h3>
      <ul className="mt-1 space-y-1 text-muted">
        {shown === null && <li>Following your Mac's light or dark setting. Pick a theme to see its checks.</li>}
        {shown !== null && checkTheme(shown).map((c) => (
          <li key={c.label}>{c.ok ? "Pass" : "Fail"}: {c.label}</li>
        ))}
        {preview?.fixes.map((f) => (
          <li key={f}>Fixed: {f}</li>
        ))}
      </ul>

      <h3 className="mt-4 font-medium text-ink">Saved themes</h3>
      <div className="mt-2 flex flex-wrap gap-2">
        {presetList.map((t, i) => (
          <button key={`${i}-${t.name}`} type="button" className={BTN + " whitespace-nowrap"} onClick={() => onPreview(t, `Using ${t.name}.`)}>
            <span aria-hidden="true" className="mr-2 inline-block h-[14px] w-[14px] rounded-full align-middle" style={{ background: t.accent }} />
            {t.name}
          </button>
        ))}
      </div>
      <button type="button" className={BTN + " mt-4"} onClick={onReset}>Reset to default</button>
    </section>
  );
}

// The Light/Dark switch lives in the header and never needs the AI.
export function ModeSwitch({ mode, onMode }: { mode: ThemeMode | null; onMode(m: ThemeMode): void }) {
  const cell = (m: ThemeMode, label: string) => (
    <button
      type="button"
      aria-pressed={mode === m}
      onClick={() => onMode(m)}
      className={`min-h-[44px] px-4 ${mode === m ? "bg-accent font-medium text-on-accent" : "text-ink hover:bg-accent-soft"}`}
    >
      {label}
    </button>
  );
  return (
    <div role="group" aria-label="Light or dark" className="no-drag flex overflow-hidden rounded-full border border-line">
      {cell("light", "Light")}
      {cell("dark", "Dark")}
    </div>
  );
}
