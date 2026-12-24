// Who may call which IPC channel. The main window may call every channel. The floating companion is
// a second window that shows what needs Owen and a quick chat, so it may call only the few channels
// below. Everything else (settings, stop/restart, devices, credentials, enrollment, theme writes)
// stays main-window-only. Adding a channel here is a visible change that static-checks pins.
export const COMPANION_CHANNELS = [
  "chief:status",
  "chief:home",
  "chief:ask",
  "chief:history",
  "chief:cancel-ask",
  "chief:theme-get",
  "chief:companion-set",
  "chief:companion-open-main",
] as const;

const COMPANION_SET: ReadonlySet<string> = new Set(COMPANION_CHANNELS);

export type SenderFacts = {
  channel: string;
  fromMain: boolean; // the sender is the main window's web contents
  fromCompanion: boolean; // the sender is the companion window's web contents
  urlOk: boolean; // the calling frame is our own page (packaged file or the dev server)
};

export function senderAllowed(f: SenderFacts): boolean {
  if (!f.urlOk) return false;
  if (f.fromMain) return true;
  return f.fromCompanion && COMPANION_SET.has(f.channel);
}
