import { useCallback, useEffect, useRef, useState } from "react";

import { type Theme, type ThemeMode, type ThemeState, DEFAULT_THEME_STATE, MAX_SAVED_THEMES, modeCounterpart, themeCssVars, validateTheme } from "../shared/theme";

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

export type ThemeBridge = {
  themeGet(): Promise<{ ok: true; state: ThemeState }>;
  themeSet(state: ThemeState): Promise<{ ok: true; state: ThemeState }>;
};

export type Preview = { theme: Theme; summary: string; fixes: string[] };

export function useTheme(bridge: ThemeBridge, root: StyleTarget = document.documentElement) {
  const [state, setState] = useState<ThemeState>(DEFAULT_THEME_STATE);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stateRef = useRef(state);
  stateRef.current = state;

  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };

  useEffect(() => {
    void bridge.themeGet().then((res) => {
      setState(res.state);
      applyThemeVars(root, res.state.active);
    });
    return clearTimer;
  }, [bridge, root]);

  const persist = useCallback(
    async (next: ThemeState) => {
      try {
        const res = await bridge.themeSet(next);
        setState(res.state);
        applyThemeVars(root, res.state.active);
        setError(null);
      } catch {
        setError("Could not save the theme. The look is back to what it was.");
        applyThemeVars(root, stateRef.current.active);
      }
    },
    [bridge, root],
  );

  const undo = useCallback(() => {
    clearTimer();
    setPreview(null);
    applyThemeVars(root, stateRef.current.active);
  }, [root]);

  // Show a theme right away; it undoes itself unless it is kept.
  const startPreview = useCallback(
    (theme: Theme, summary: string) => {
      clearTimer();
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
    const kept = preview.theme;
    setPreview(null);
    const rest = stateRef.current.saved.filter((s) => s.name !== kept.name);
    void persist({ active: kept, saved: [kept, ...rest].slice(0, MAX_SAVED_THEMES) });
  }, [preview, persist]);

  // The Light/Dark switch works without the AI and applies at once.
  const setMode = useCallback(
    (mode: ThemeMode) => {
      clearTimer();
      setPreview(null);
      void persist({ ...stateRef.current, active: validateTheme(modeCounterpart(stateRef.current.active, mode)).theme });
    },
    [persist],
  );

  const reset = useCallback(() => {
    clearTimer();
    setPreview(null);
    void persist({ ...stateRef.current, active: null });
  }, [persist]);

  return { state, preview, error, startPreview, keep, undo, setMode, reset };
}
