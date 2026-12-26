export type OpsPrefs = {
  notifyTaskCompleted: boolean;
  notifyTaskFailed: boolean;
  notifyTaskBlocked: boolean;
  notifyRecovery: boolean;
  notifyDaemonConnection: boolean;
  streamingAsk: boolean;
  progressViaEvents: boolean;
};

export const DEFAULT_OPS_PREFS: OpsPrefs = {
  notifyTaskCompleted: true,
  notifyTaskFailed: true,
  notifyTaskBlocked: true,
  notifyRecovery: true,
  notifyDaemonConnection: true,
  streamingAsk: true,
  progressViaEvents: true,
};

/**
 * Merge an update into the preferences, keeping only the known settings and only true or false values.
 * The window (the renderer) is untrusted: unknown keys, other types and anything else it sends are dropped,
 * so nothing it invents is ever saved to disk.
 */
export function mergeOpsPrefs(current: OpsPrefs, incoming: unknown): OpsPrefs {
  const next: OpsPrefs = { ...current };
  if (typeof incoming !== "object" || incoming === null || Array.isArray(incoming)) return next;
  const source = incoming as Record<string, unknown>;
  for (const key of Object.keys(DEFAULT_OPS_PREFS) as (keyof OpsPrefs)[]) {
    if (Object.prototype.hasOwnProperty.call(source, key) && typeof source[key] === "boolean") next[key] = source[key] as boolean;
  }
  return next;
}
