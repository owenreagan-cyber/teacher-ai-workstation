// File batches waiting for Owen: exact source, exact destination, why, the guard's answer and the plan
// hash, with Approve, Not now and Edit. Approving opens a native confirmation before anything moves.
import { useCallback, useEffect, useState } from "react";

import { visibleText, type FileBatch, type FileEdit, type FilesError, type FilesOverview, type FilesResult } from "../shared/files";
import type { ChiefBridge } from "../shared/types";
import { StoragePage, type StorageBridge } from "./Storage";

type Bridge = Pick<ChiefBridge, "filesOverview" | "filesApprove" | "filesReject" | "filesEdit" | "filesUndo" | "filesPause" | "filesPropose">;

const STATUS: Record<string, string> = {
  PENDING: "Waiting for you",
  REJECTED: "Declined",
  EXPIRED: "Expired",
  applied: "Done",
  undone: "Undone",
  rolled_back: "Failed and put back",
  stuck: "Needs attention",
};
const BUTTON = "rounded-lg border border-line px-3 py-1 text-[13px] hover:bg-bg disabled:cursor-not-allowed disabled:opacity-50";

function Batch({ batch, busy, onAct, bridge }: { batch: FileBatch; busy: boolean; onAct: (run: () => Promise<FilesResult>) => void; bridge: Bridge }) {
  const [editing, setEditing] = useState(false);
  const [keep, setKeep] = useState<Record<string, boolean>>({});
  const [dst, setDst] = useState<Record<string, string>>({});
  const pending = batch.status === "PENDING";
  const folders = batch.kind === "make_folder";
  const fixedDestination = folders || batch.kind === "quarantine" || batch.kind === "restore";

  const save = () => {
    const items: FileEdit[] = batch.items
      .filter((i) => keep[i.src] !== false)
      .map((i) => (fixedDestination ? { src: i.src } : { src: i.src, dst: dst[i.src] ?? i.dst }));
    setEditing(false);
    onAct(() => bridge.filesEdit(batch.batch_id, batch.plan_hash, items));
  };
  const nothingKept = batch.items.every((i) => keep[i.src] === false);

  return (
    <article aria-label={`${batch.kind} batch ${batch.batch_id}`} className="space-y-3 rounded-xl border border-line bg-surface p-4">
      <header className="flex flex-wrap items-baseline gap-2">
        <h2 className="text-[14px] font-semibold capitalize">
          {folders ? "new folders" : batch.kind} · {batch.items.length} {folders ? "folder" : "file"}{batch.items.length === 1 ? "" : "s"}
        </h2>
        <span className="text-[12px] text-muted">{STATUS[batch.status] ?? batch.status}</span>
      </header>
      <ul className="max-h-[360px] divide-y divide-line overflow-auto">
        {batch.items.map((item) => (
          <li key={item.src} className="space-y-1 py-2 text-[12px]">
            {editing && (
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={keep[item.src] !== false} onChange={(e) => setKeep({ ...keep, [item.src]: e.target.checked })} />
                Keep in batch
              </label>
            )}
            <p className="break-all font-mono"><span className="text-muted">{folders ? "Create " : "From "}</span>{visibleText(item.src)}</p>
            {folders ? null : editing && !fixedDestination ? (
              <input
                aria-label={`Destination for ${item.src}`}
                className="w-full rounded border border-line bg-bg px-2 py-1 font-mono"
                value={dst[item.src] ?? item.dst}
                onChange={(e) => setDst({ ...dst, [item.src]: e.target.value })}
              />
            ) : (
              <p className="break-all font-mono"><span className="text-muted">To </span>{visibleText(item.dst)}</p>
            )}
            {item.reason && <p><span className="text-muted">Reason: </span>{visibleText(item.reason)}</p>}
            {item.evidence && <p><span className="text-muted">Evidence: </span>{visibleText(item.evidence)}</p>}
            <p className={item.verdict === "ALLOW" ? "text-good" : "text-bad"}>
              Guard: {item.verdict}
              {item.guard.length > 0 && ` — ${visibleText(item.guard.join("; "))}`}
            </p>
          </li>
        ))}
      </ul>
      <p className="break-all font-mono text-[12px] text-muted">Plan {batch.plan_hash}</p>
      <div className="flex flex-wrap gap-2">
        {pending && !editing && (
          <>
            <button type="button" className={BUTTON} disabled={busy || !batch.can_approve} onClick={() => onAct(() => bridge.filesApprove(batch.batch_id, batch.plan_hash))}>Approve</button>
            <button type="button" className={BUTTON} disabled={busy} onClick={() => onAct(() => bridge.filesReject(batch.batch_id, batch.plan_hash))}>Not now</button>
            <button type="button" className={BUTTON} disabled={busy} onClick={() => setEditing(true)}>Edit</button>
          </>
        )}
        {pending && editing && (
          <>
            <button type="button" className={BUTTON} disabled={busy || nothingKept} onClick={save}>Save changes</button>
            <button type="button" className={BUTTON} onClick={() => { setEditing(false); setKeep({}); setDst({}); }}>Cancel</button>
          </>
        )}
        {batch.status === "applied" && (
          <button type="button" className={BUTTON} disabled={busy} onClick={() => onAct(() => bridge.filesUndo(batch.batch_id))}>Undo</button>
        )}
      </div>
    </article>
  );
}

export function FilesScreen({ bridge }: { bridge: Bridge & StorageBridge }) {
  const [tab, setTab] = useState<"batches" | "storage">("batches");
  const style = (on: boolean) => `${BUTTON}${on ? " bg-surface font-semibold" : ""}`;
  return (
    <div className="space-y-4">
      <nav aria-label="Files sections" className="flex gap-2">
        <button type="button" className={style(tab === "batches")} aria-pressed={tab === "batches"} onClick={() => setTab("batches")}>Batches</button>
        <button type="button" className={style(tab === "storage")} aria-pressed={tab === "storage"} onClick={() => setTab("storage")}>Storage</button>
      </nav>
      {tab === "batches" ? <FilesPage bridge={bridge} /> : <StoragePage bridge={bridge} />}
    </div>
  );
}

export function FilesPage({ bridge, initial, initialBusy = false }: { bridge: Bridge; initial?: FilesOverview; initialBusy?: boolean }) {
  const [data, setData] = useState<FilesOverview | null>(initial ?? null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(initialBusy);

  const load = useCallback(async () => {
    const res: FilesOverview | FilesError = await bridge.filesOverview();
    if (res.ok) setData(res);
    else setError(res.error);
  }, [bridge]);
  useEffect(() => { void load(); }, [load]);

  const act = async (run: () => Promise<FilesResult>) => {
    setBusy(true);
    setError(null);
    try {
      const res = await run();
      if (!res.ok) setError(res.error);
      await load();
    } catch {
      setError("That did not work. Use Refresh to see where things stand.");
    } finally {
      setBusy(false);
    }
  };

  // The brake and Refresh never wait for a running job: that is when they are needed.
  const pause = async (paused: boolean) => {
    try {
      const res = await bridge.filesPause(paused);
      if (!res.ok) setError(res.error);
      await load();
    } catch {
      setError("Pausing did not work.");
    }
  };
  const look = () => void act(() => bridge.filesPropose());
  const refresh = () => {
    setError(null);
    load().catch(() => setError("Could not reload."));
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h1 className="text-[16px] font-semibold">Files</h1>
          <p className="text-[12px] text-muted">Nothing moves until you approve the exact batch. Nothing is deleted.</p>
        </div>
        <div className="flex gap-2">
          <button type="button" className={BUTTON} disabled={busy} onClick={look}>Look for things to file</button>
          <button type="button" className={BUTTON} onClick={refresh}>Refresh</button>
          {data && (
            <button type="button" className={BUTTON} onClick={() => void pause(!data.paused)}>
              {data.paused ? "Resume file jobs" : "Pause file jobs"}
            </button>
          )}
        </div>
      </div>
      {error && <p role="alert" className="text-[13px] text-bad">{error}</p>}
      {data?.stopped && <p className="text-[13px] text-bad">The emergency stop is on. No files will move.</p>}
      {data?.paused && <p className="text-[13px] text-warn">File jobs are paused.</p>}
      {data?.problem && <p className="text-[13px] text-muted">No files can be moved: {data.problem}.</p>}
      {data && data.batches.length === 0 && <p className="text-[13px] text-muted">No file batches yet.</p>}
      {data?.batches.map((batch) => (
        <Batch key={batch.batch_id} batch={batch} busy={busy} bridge={bridge} onAct={(run) => void act(run)} />
      ))}
    </div>
  );
}
