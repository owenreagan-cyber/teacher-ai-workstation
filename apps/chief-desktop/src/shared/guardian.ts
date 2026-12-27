// The Storage Guardian's status as the window shows it. A section that did not arrive means no view at
// all: the screen never says "off", "nothing ran" or "nothing waiting" because of a missing answer.
export type GuardianSettings = { enabled: boolean; amber: number; red: number; critical: number; weekday: number; at: string; tools: string[] };
export type GuardianView = {
  ok: true;
  settings: GuardianSettings;
  tools: string[];
  volumes: { name: string; freeBytes: number; totalBytes: number; level: string }[];
  checkedAt: string;
  waiting: string;
  digest: { runs: { at: string; tool: string; ok: boolean; freed: number | null }[]; freedBytes: number; unverified: number; waitingBatches: number };
};

type Raw = Record<string, unknown>;
const rec = (v: unknown): Raw => (v && typeof v === "object" && !Array.isArray(v) ? (v as Raw) : {});
const str = (v: unknown): string => (typeof v === "string" ? v : "");
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

export function parseGuardian(body: Raw): GuardianView | null {
  const s = rec(body.settings);
  const d = rec(body.digest);
  const numbers = [s.amber, s.red, s.critical, s.weekday, d.freed_bytes, d.unverified_runs, d.waiting_batches].map(num);
  if (body.ok !== true || typeof s.enabled !== "boolean" || numbers.some((n) => n === null) || typeof s.at !== "string") return null;
  if (![s.tools, body.tools, body.volumes, d.runs].every(Array.isArray)) return null;
  const [amber, red, critical, weekday, freedBytes, unverified, waitingBatches] = numbers as number[];
  return {
    ok: true,
    settings: { enabled: s.enabled, amber, red, critical, weekday, at: s.at, tools: (s.tools as unknown[]).map(str).filter(Boolean) },
    tools: (body.tools as unknown[]).map(str).filter(Boolean),
    volumes: (body.volumes as unknown[]).map(rec).flatMap((v) => {
      const freeBytes = num(v.free_bytes);
      const totalBytes = num(v.total_bytes);
      return str(v.name) && freeBytes !== null && totalBytes !== null ? [{ name: str(v.name), freeBytes, totalBytes, level: str(v.level) }] : [];
    }),
    checkedAt: str(body.checked_at),
    waiting: str(body.waiting),
    digest: {
      runs: (d.runs as unknown[]).map(rec).map((r) => ({ at: str(r.at), tool: str(r.tool), ok: r.ok === true, freed: num(r.freed) })),
      freedBytes, unverified, waitingBatches,
    },
  };
}

/** What a settings change may hold, checked before it leaves the window's process. */
export function validatePatch(value: unknown): Partial<GuardianSettings> {
  const patch = rec(value);
  const out: Raw = {};
  for (const [key, v] of Object.entries(patch)) {
    if (key === "enabled" && typeof v === "boolean") out[key] = v;
    else if (["amber", "red", "critical", "weekday"].includes(key) && num(v) !== null) out[key] = v;
    else if (key === "at" && typeof v === "string" && /^\d\d:\d\d$/.test(v)) out[key] = v;
    else if (key === "tools" && Array.isArray(v) && v.length <= 10 && v.every((t) => typeof t === "string" && t.length <= 20)) out[key] = v;
    else throw new Error("settings invalid");
  }
  if (Object.keys(out).length === 0) throw new Error("settings invalid");
  return out as Partial<GuardianSettings>;
}
