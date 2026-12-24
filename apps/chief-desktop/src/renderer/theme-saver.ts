import { defaultThemeState, type ThemeState } from "../shared/theme";

export type ThemeBridge = {
  themeGet(): Promise<{ ok: true; state: ThemeState }>;
  themeSet(state: ThemeState): Promise<{ ok: true; state: ThemeState }>;
};

type Hooks = { show(state: ThemeState): void; error(message: string | null): void };

// Keeps the wanted theme state, saves it one request at a time in order, and ignores a slow reply
// to an older action, so quick clicks can never leave the screen and the saved file disagreeing.
export function createThemeSaver(bridge: ThemeBridge, hooks: Hooks) {
  let wanted: ThemeState = defaultThemeState();
  let confirmed: ThemeState = wanted;
  let seq = 0;
  let queue: Promise<void> = Promise.resolve();

  return {
    current: () => wanted,
    async load(): Promise<void> {
      const startedAt = seq;
      try {
        const res = await bridge.themeGet();
        if (seq !== startedAt) return; // the person already changed something
        wanted = confirmed = res.state;
        hooks.show(wanted);
      } catch {
        if (seq === startedAt) hooks.error("Could not read your saved theme. Using the default look.");
      }
    },
    save(next: ThemeState): Promise<void> {
      const mine = ++seq;
      wanted = next;
      try {
        hooks.show(next);
      } catch {
        /* a failing display hook must not stop the save */
      }
      queue = queue.then(async () => {
        try {
          const res = await bridge.themeSet(next);
          confirmed = res.state;
          if (mine === seq) {
            wanted = res.state;
            hooks.show(res.state);
            hooks.error(null);
          }
        } catch {
          if (mine === seq) {
            wanted = confirmed;
            hooks.show(confirmed);
            hooks.error("Could not save the theme. The look is back to what it was.");
          }
        }
      });
      queue = queue.catch(() => {}); // a throwing hook must never block later saves
      return queue;
    },
  };
}
