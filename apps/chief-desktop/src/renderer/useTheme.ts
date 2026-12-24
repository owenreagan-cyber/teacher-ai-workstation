import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { type Theme, type ThemeMode, type ThemeState, defaultThemeState, MAX_SAVED_THEMES, modeCounterpart, sameTheme, themeCssVars, validateTheme } from "../shared/theme";
import { createThemeSaver, type ThemeBridge } from "./theme-saver";

export const PREVIEW_SECONDS = 10;

type StyleTarget = { style: { setProperty(name: string, value: string): void; removeProperty(name: string): unknown } };

// Put a theme's values on the page, or take them all off (null = follow macOS, the default look).
export function applyThemeVars(el: StyleTarget, theme: Theme | null): void {
  const names = Object.keys(themeCssVars(PROBE));
  if (theme === null) {
    for (const n of names) el.style.removeProperty(n);
    return;
  }
  for (const [n, v] of Object.entries(themeCssVars(theme))) el.style.setProperty(n, v);
}

const PROBE: Theme = validateTheme(modeCounterpart(null, "dark")).theme;

export type { ThemeBridge };

export type Preview = { theme: Theme; summary: string; fixes: string[] };

export function useTheme(bridge: ThemeBridge, root: StyleTarget = document.documentElement) {
  const [state, setState] = useState<ThemeState>(defaultThemeState);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [loaded, setLoaded] = useState(false); // the first read is done (no flash of the wrong theme)
  const live = useRef(false); // a preview is on screen
  const saver = useMemo(
    () =>
      createThemeSaver(bridge, {
        show: (next) => {
          setState(next);
          if (!live.current) applyThemeVars(root, next.active); // a late reply never repaints over a live preview
        },
        error: setError,
      }),
    [bridge, root],
  );

  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };

  useEffect(() => {
    void saver.load().finally(() => setLoaded(true));
    return clearTimer;
  }, [saver]);

  const undo = useCallback(() => {
    clearTimer();
    live.current = false;
    setPreview(null);
    applyThemeVars(root, saver.current().active);
  }, [root]);

  // Show a theme right away; it undoes itself unless it is kept.
  const startPreview = useCallback(
    (theme: Theme, summary: string) => {
      clearTimer();
      live.current = true;
      const checked = validateTheme(theme);
      applyThemeVars(root, checked.theme);
      setPreview({ theme: checked.theme, summary, fixes: checked.fixes });
      timer.current = setTimeout(undo, PREVIEW_SECONDS * 1000);
    },
    [root, undo],
  );

  const keep = useCallback(() => {
    if (!preview) return;
    clearTimer();
    live.current = false;
    const kept = preview.theme;
    setPreview(null);
    void saver.update((cur) => ({ active: kept, saved: [kept, ...cur.saved.filter((x) => !sameTheme(x, kept))].slice(0, MAX_SAVED_THEMES) }));
  }, [preview, saver]);

  // The Light/Dark switch works without the AI and applies at once.
  const setMode = useCallback(
    (mode: ThemeMode) => {
      clearTimer();
      live.current = false;
      setPreview(null);
      void saver.update((cur) => ({ ...cur, active: validateTheme(modeCounterpart(cur.active, mode)).theme }));
    },
    [saver],
  );

  const reset = useCallback(() => {
    clearTimer();
    live.current = false;
    setPreview(null);
    void saver.update((cur) => ({ ...cur, active: null }));
  }, [saver]);

  const reload = useCallback(() => (live.current ? Promise.resolve() : saver.load()), [saver]);

  return { state, preview, error, loaded, reload, startPreview, keep, undo, setMode, reset };
}
