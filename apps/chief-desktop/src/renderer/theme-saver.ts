import { defaultThemeState, type ThemeState } from "../shared/theme";

export type ThemeBridge = {
  themeGet(): Promise<{ ok: true; state: ThemeState }>;
  themeSet(state: ThemeState): Promise<{ ok: true; state: ThemeState }>;
};

type Hooks = { show(state: ThemeState): void; error(message: string | null): void };

// Keeps the wanted theme state and saves changes one at a time, in order. A change is described as
// a function of the current state and runs only after the first read from disk has finished, so a
// click that lands early can never overwrite the saved themes it has not seen yet.
export function createThemeSaver(bridge: ThemeBridge, hooks: Hooks) {
  let wanted: ThemeState = defaultThemeState();
  let confirmed: ThemeState = wanted;
  let seq = 0;
  let ready: Promise<void> = Promise.resolve();
  let queue: Promise<void> = Promise.resolve();

  const show = (state: ThemeState) => {
    try {
      hooks.show(state);
    } catch {
      /* a failing display hook must not stop a save */
    }
  };

  return {
    current: () => wanted,
    load(): Promise<void> {
      ready = (async () => {
        try {
          const res = await bridge.themeGet();
          wanted = confirmed = res.state;
          show(wanted);
        } catch {
          hooks.error("Could not read your saved theme. Using the default look.");
        }
      })();
      return ready;
    },
    update(change: (current: ThemeState) => ThemeState): Promise<void> {
      const mine = ++seq;
      queue = queue
        .then(async () => {
          await ready;
          const next = change(wanted);
          wanted = next;
          show(next);
          try {
            const res = await bridge.themeSet(next);
            confirmed = res.state;
            if (mine === seq) {
              wanted = res.state;
              show(res.state);
              hooks.error(null);
            }
          } catch {
            if (mine === seq) {
              wanted = confirmed;
              show(confirmed);
              hooks.error("Could not save the theme. The look is back to what it was.");
            }
          }
        })
        .catch(() => {}); // a throwing hook must never block later saves
      return queue;
    },
  };
}
