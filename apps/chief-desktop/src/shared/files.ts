// What the Files page shows: file batches waiting for Owen, and what happened to them. Everything here
// comes from cosd; the window never invents a path, a verdict or a hash.

export type FileItem = {
  src: string;
  dst: string;
  size: number;
  reason: string;
  evidence: string;
  verdict: string; // ALLOW, REVIEW or BLOCK
  guard: string[];
};
export type FileBatch = {
  batch_id: string;
  kind: string;
  status: string;
  plan_hash: string;
  can_approve: boolean;
  items: FileItem[];
};
export type FilesOverview = {
  ok: true;
  batches: FileBatch[];
  paused: boolean;
  stopped: boolean;
  problem: string;
};
export type FilesError = { ok: false; error: string; error_kind: string; declined?: boolean };
export type FilesResult = { ok: true } | FilesError;
export type FileEdit = { src: string; dst?: string };

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const rec = (v: unknown): Record<string, unknown> | null =>
  typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Record<string, unknown>) : null;

/** A file name as it can safely be shown: no control or direction-changing characters. */
export function visibleText(text: string): string {
  return text.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, "\uFFFD");
}

/** Null for anything that is not a whole batch: a half-read batch must never look approvable. */
export function parseBatch(raw: unknown): FileBatch | null {
  const o = rec(raw);
  if (!o || !str(o.batch_id) || !str(o.plan_hash) || !str(o.kind) || !Array.isArray(o.items)) return null;
  const items: FileItem[] = [];
  for (const entry of o.items) {
    const i = rec(entry);
    if (!i || !str(i.src) || !str(i.dst) || !str(i.verdict)) return null;
    items.push({
      src: str(i.src),
      dst: str(i.dst),
      size: typeof i.size === "number" ? i.size : 0,
      reason: str(i.reason),
      evidence: str(i.evidence),
      verdict: str(i.verdict),
      guard: Array.isArray(i.guard) ? i.guard.filter((g): g is string => typeof g === "string") : [],
    });
  }
  const status = str(o.status);
  return {
    batch_id: str(o.batch_id),
    kind: str(o.kind),
    status,
    plan_hash: str(o.plan_hash),
    can_approve: o.can_approve === true && status === "PENDING" && items.every((i) => i.verdict === "ALLOW"),
    items,
  };
}

export function parseOverview(body: Record<string, unknown>): FilesOverview | null {
  if (body.ok !== true || !Array.isArray(body.batches)) return null;
  const control = rec(body.control) ?? {};
  return {
    ok: true,
    batches: body.batches.map(parseBatch).filter((b): b is FileBatch => b !== null),
    paused: control.paused === true,
    stopped: control.stopped === true,
    problem: str(body.config_problem),
  };
}
