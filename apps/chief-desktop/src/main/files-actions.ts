// Main-process side of the Files page. Anything that moves a file (approve) or takes a brake off
// (resume file jobs) is confirmed in a native dialog that lists what cosd says will happen, so the
// window cannot show one thing and have another approved. "Not now", pause and undo need no dialog:
// they decline, stop, or put back a move Owen already approved.
import { parseBatch, parseOverview, visibleText, type FileBatch, type FileEdit, type FilesError, type FilesOverview, type FilesResult } from "../shared/files.js";
import { parseStorage, type StorageView } from "../shared/storage.js";
import { parseGuardian, validatePatch, type GuardianView } from "../shared/guardian.js";
import type { ShowMessageBox } from "./site-approval.js";

export type FilesCall = (path: string, body?: unknown) => Promise<{ status: number; body: Record<string, unknown> }>;

const BATCH_ID = /^\d{14}-[0-9a-f]{8}$/;
const HASH = /^[0-9a-f]{64}$/;
const SHOWN = 8;
const MAX_FOLDER_PAIRS = 12; // more than this cannot be confirmed honestly in one dialog

const fail = (error: string, error_kind = "internal"): FilesError => ({ ok: false, error, error_kind });
const DECLINED: FilesError = { ok: false, declined: true, error: "Not confirmed on this Mac. Nothing was changed.", error_kind: "usage" };

function batchId(value: unknown): string {
  if (typeof value !== "string" || !BATCH_ID.test(value)) throw new Error("batchId invalid");
  return value;
}
function planHash(value: unknown): string {
  if (typeof value !== "string" || !HASH.test(value)) throw new Error("planHash invalid");
  return value;
}
export function validateEdits(value: unknown): FileEdit[] {
  if (!Array.isArray(value) || value.length < 1 || value.length > 200) throw new Error("items invalid");
  const path = (v: unknown): string => {
    if (typeof v !== "string" || !v.startsWith("/") || v.length > 1024) throw new Error("path invalid");
    return v;
  };
  return value.map((entry) => {
    const e = entry as { src?: unknown; dst?: unknown };
    return e.dst === undefined ? { src: path(e.src) } : { src: path(e.src), dst: path(e.dst) };
  });
}

/** One dialog line: no control or direction-changing characters; long paths keep both ends. */
export function dialogPath(path: string): string {
  const clean = visibleText(path);
  return clean.length <= 90 ? clean : `${clean.slice(0, 35)}…${clean.slice(-54)}`;
}

/** Every source folder → destination folder in the batch, with counts, so that no file can be headed
 *  somewhere the dialog does not name. */
export function folderPairs(batch: FileBatch): string[] {
  const folder = (p: string) => p.slice(0, p.lastIndexOf("/")) || "/";
  const counts = new Map<string, number>();
  for (const i of batch.items) {
    const pair = `${dialogPath(folder(i.src))}  →  ${dialogPath(folder(i.dst))}`;
    counts.set(pair, (counts.get(pair) ?? 0) + 1);
  }
  return [...counts].map(([pair, n]) => `${n} × ${pair}`);
}

export function dialogDetail(batch: FileBatch): string {
  // every new folder is named: there are at most 20 and there is nothing else to summarise
  if (batch.kind === "make_folder") {
    return `${batch.items.map((i) => `Create  ${dialogPath(i.dst)}`).join("\n")}\n\nPlan ${batch.plan_hash.slice(0, 12)}. Undo removes a folder only while it is empty.`;
  }
  const lines = batch.items.slice(0, SHOWN).map((i) => `From  ${dialogPath(i.src)}\nTo      ${dialogPath(i.dst)}`);
  if (batch.items.length > SHOWN) lines.push(`…and ${batch.items.length - SHOWN} more, listed in the window.`);
  return `Folders:\n${folderPairs(batch).join("\n")}\n\n${lines.join("\n\n")}\n\nPlan ${batch.plan_hash.slice(0, 12)}. You can undo this afterwards. Nothing is deleted.`;
}

async function confirm(show: ShowMessageBox, message: string, detail: string, allow: string): Promise<boolean> {
  try {
    const res = await show({ type: "question", title: "Master Chief files", message, detail, buttons: ["Not now", allow], defaultId: 0, cancelId: 0, noLink: true });
    return res.response === 1;
  } catch {
    return false;
  }
}

export function filesActions(call: FilesCall, show: ShowMessageBox) {
  async function send(path: string, body?: unknown): Promise<{ ok: true; body: Record<string, unknown> } | FilesError> {
    try {
      const res = await call(path, body);
      if (res.status === 200 && res.body.ok === true) return { ok: true, body: res.body };
      const blocked = Array.isArray(res.body.blocked) ? (res.body.blocked as { src?: string; why?: string[] }[]) : [];
      const why = blocked.slice(0, 3).map((b) => `${b.src ?? ""}: ${(b.why ?? []).join("; ")}`).join(" | ");
      const error = typeof res.body.error === "string" ? res.body.error : "the file request failed";
      return fail(why ? `${error} — ${why}` : error, String(res.body.error_kind ?? "internal"));
    } catch (e) {
      return fail(e instanceof Error ? e.message : "the file request failed", "unavailable");
    }
  }
  const act = async (path: string, body: unknown): Promise<FilesResult> => {
    const res = await send(path, body);
    return res.ok ? { ok: true } : res;
  };

  async function guardian(body?: unknown): Promise<GuardianView | FilesError> {
    const res = await send("/guardian", body);
    if (!res.ok) return res;
    return parseGuardian(res.body) ?? fail("the Storage Guardian's status could not be read");
  }

  return {
    guardian: () => guardian(),
    // Turning it on, or letting one more tool delete its cache, is Owen's to confirm. Less is not asked.
    guardianSettings: async (value: unknown): Promise<GuardianView | FilesError> => {
      const patch = validatePatch(value);
      const now = await guardian();
      if (!now.ok) return now;
      const added = (patch.tools ?? []).filter((t) => !now.settings.tools.includes(t));
      const on = patch.enabled === true && !now.settings.enabled;
      const tools = patch.tools ?? now.settings.tools;
      if (on || added.length > 0) {
        const detail = `It will clean these caches by itself: ${tools.join(", ") || "none"}. Cache cleanups cannot be undone.`
          + (tools.includes("homebrew") ? " Homebrew's cleanup also removes old versions of installed programs." : "")
          + " Everything else waits for your approval.";
        const message = on ? "Turn on the Storage Guardian?" : `Let it also clean: ${added.join(", ")}?`;
        if (!(await confirm(show, visibleText(message), detail, "Allow"))) return DECLINED;
      }
      return guardian(patch);
    },
    async overview(): Promise<FilesOverview | FilesError> {
      const res = await send("/v1/files");
      if (!res.ok) return res;
      return parseOverview(res.body) ?? fail("Master Chief returned an unexpected response.");
    },

    async storage(): Promise<StorageView | FilesError> {
      const res = await send("/v1/files/storage");
      if (!res.ok) return res;
      return parseStorage(res.body) ?? fail("Master Chief returned an unexpected response.");
    },
    /** Reads disk figures and folder sizes. Nothing is changed. */
    async measure(): Promise<StorageView | FilesError> {
      const res = await send("/v1/files/measure", {});
      if (!res.ok) return res;
      return parseStorage(res.body) ?? fail("Master Chief returned an unexpected response.");
    },
    /** Looks through the approved folders and at most adds a batch for Owen to decide on. */
    propose: () => act("/v1/files/propose", {}),

    async approve(rawId: unknown, rawHash: unknown): Promise<FilesResult> {
      const id = batchId(rawId);
      const hash = planHash(rawHash);
      const res = await send(`/v1/files/batches/${id}`);
      if (!res.ok) return res;
      const batch = parseBatch(res.body.batch);
      if (!batch || batch.batch_id !== id || batch.plan_hash !== hash) {
        return fail("This batch changed since it was shown. Nothing was moved.", "plan_changed");
      }
      if (!batch.can_approve) return fail("This batch cannot be approved as it stands.", "not_applicable");
      if (batch.kind === "make_folder" ? batch.items.length > 20 : folderPairs(batch).length > MAX_FOLDER_PAIRS) {
        return fail("This batch spans too many folders to confirm at once. Use Edit to keep fewer files.", "not_applicable");
      }
      const n = batch.items.length;
      const [verb, noun] = batch.kind === "make_folder" ? ["Create", "folder"] : [`${batch.kind[0].toUpperCase()}${batch.kind.slice(1)}`, "file"];
      if (!(await confirm(show, `${verb} ${n} ${noun}${n === 1 ? "" : "s"}?`, dialogDetail(batch), "Approve"))) return DECLINED;
      return act(`/v1/files/batches/${id}/approve`, { plan_hash: hash });
    },

    reject: (id: unknown, hash: unknown) => act(`/v1/files/batches/${batchId(id)}/reject`, { plan_hash: planHash(hash) }),
    edit: (id: unknown, hash: unknown, items: unknown) =>
      act(`/v1/files/batches/${batchId(id)}/edit`, { plan_hash: planHash(hash), items: validateEdits(items) }),
    undo: (id: unknown) => act(`/v1/files/batches/${batchId(id)}/undo`, {}),

    async pause(paused: unknown): Promise<FilesResult> {
      if (typeof paused !== "boolean") throw new Error("paused must be true or false");
      if (!paused && !(await confirm(show, "Resume file jobs?", "Approved batches will be able to move files again.", "Resume"))) return DECLINED;
      return act("/v1/files/pause", { paused });
    },
  };
}
