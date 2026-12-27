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

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const rec = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const list = (v: unknown): Record<string, unknown>[] => (Array.isArray(v) ? v.map(rec) : []);

export function parseStorage(body: Record<string, unknown>): StorageView | null {
  if (body.ok !== true || !Array.isArray(body.trend) || !Array.isArray(body.pending)) return null;
  const control = rec(body.control);
  const held = list(body.quarantine);
  return {
    ok: true,
    trend: list(body.trend).filter((s) => str(s.at)).map((s) => ({
      at: str(s.at), level: str(s.level) || "unknown", freeGb: num(s.disk_free_gb), freePct: num(s.disk_free_pct),
      swapGb: num(s.swap_used_gb), vmGb: num(s.vm_used_gb), memoryFreePct: num(s.memory_free_pct),
    })),
    growth: list(body.growth).filter((g) => str(g.folder)).map((g) => ({ folder: str(g.folder), grewBytes: num(g.grew_bytes) ?? 0, sizeBytes: num(g.size_bytes) ?? 0, since: str(g.since) })),
    quarantine: held.filter((h) => str(h.origin)).map((h) => ({ origin: str(h.origin), size: num(h.size) ?? 0, daysLeft: num(h.days_left) ?? 0 })),
    quarantineUnreadable: held.filter((h) => str(h.problem)).length,
    pending: list(body.pending).filter((p) => str(p.batch_id)).map((p) => ({ batchId: str(p.batch_id), kind: str(p.kind), files: num(p.files) ?? 0 })),
    paused: control.paused === true,
    stopped: control.stopped === true,
    problem: str(body.problem) || str(body.config_problem),
  };
}
