import { visibleText } from "./files.js";

// The Storage screen's data, as cosd reports it. Anything missing or odd is left out, never guessed.
export type StorageSample = { at: string; level: string; freeGb: number | null; freePct: number | null; swapGb: number | null; vmGb: number | null; memoryFreePct: number | null };
export type StorageGrowth = { folder: string; grewBytes: number; sizeBytes: number; since: string };
export type Held = { origin: string; size: number; daysLeft: number };
export type PendingBatch = { batchId: string; kind: string; files: number };
export type StorageView = {
  ok: true;
  trend: StorageSample[];
  growth: StorageGrowth[];
  quarantine: Held[];
  quarantineUnreadable: number;
  pending: PendingBatch[];
  paused: boolean;
  stopped: boolean;
  problem: string;
};

// everything from the daemon is shown as text: no direction or control characters, and not endless
const str = (v: unknown): string => (typeof v === "string" ? visibleText(v).slice(0, 1024) : "");
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const rec = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const list = (v: unknown): Record<string, unknown>[] => (Array.isArray(v) ? v.map(rec) : []);

export function parseStorage(body: Record<string, unknown>): StorageView | null {
  // every section the screen shows as complete must have arrived, or "nothing held" would be a guess
  if (body.ok !== true || ![body.trend, body.growth, body.quarantine, body.pending].every(Array.isArray)) return null;
  // Without the brake's state the screen cannot say whether files may move, so it shows nothing.
  const control = rec(body.control);
  if (typeof control.paused !== "boolean" || typeof control.stopped !== "boolean") return null;
  const held = list(body.quarantine);
  // a waiting batch or a growth line that cannot be read must not turn into "nothing is waiting"
  if (list(body.pending).some((p) => !str(p.batch_id) || num(p.files) === null)) return null;
  if (list(body.growth).some((g) => !str(g.folder) || num(g.grew_bytes) === null || num(g.size_bytes) === null)) return null;
  return {
    ok: true,
    trend: list(body.trend).filter((s) => str(s.at)).map((s) => ({
      at: str(s.at), level: str(s.level) || "unknown", freeGb: num(s.disk_free_gb), freePct: num(s.disk_free_pct),
      swapGb: num(s.swap_used_gb), vmGb: num(s.vm_used_gb), memoryFreePct: num(s.memory_free_pct),
    })),
    growth: list(body.growth).flatMap((g) => {
      const grewBytes = num(g.grew_bytes);
      const sizeBytes = num(g.size_bytes);
      return str(g.folder) && grewBytes !== null && sizeBytes !== null ? [{ folder: str(g.folder), grewBytes, sizeBytes, since: str(g.since) }] : [];
    }),
    quarantine: held.flatMap((h) => {
      const size = num(h.size);
      const daysLeft = num(h.days_left);
      return !str(h.problem) && str(h.origin) && size !== null && daysLeft !== null ? [{ origin: str(h.origin), size, daysLeft }] : [];
    }),
    // a record with a problem, or without its figures, is counted as unreadable, never shown as zero
    quarantineUnreadable: held.filter((h) => !!str(h.problem) || !str(h.origin) || num(h.size) === null || num(h.days_left) === null).length,
    pending: list(body.pending).flatMap((p) => {
      const files = num(p.files);
      return str(p.batch_id) && files !== null ? [{ batchId: str(p.batch_id), kind: str(p.kind), files }] : [];
    }),
    paused: control.paused,
    stopped: control.stopped,
    problem: str(body.problem) || str(body.config_problem),
  };
}
