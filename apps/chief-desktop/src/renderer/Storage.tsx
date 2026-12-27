// Storage: free space over time, the folders that grew, what is held in quarantine, batches waiting,
// a pause for file jobs and the hard Stop. Measuring reads sizes only; nothing here moves a file.
import { useCallback, useEffect, useState } from "react";

import { formatBytes } from "../shared/devscan";
import { GuardianSection, type GuardianBridge } from "./Guardian";
import { visibleText, type FilesError } from "../shared/files";
import type { StorageView } from "../shared/storage";
import type { ChiefBridge } from "../shared/types";

export type StorageBridge = Pick<ChiefBridge, "filesStorage" | "filesMeasure" | "filesPause" | "stop" | "resume"> & GuardianBridge;

const BUTTON = "rounded-lg border border-line px-3 py-1 text-[13px] hover:bg-bg disabled:cursor-not-allowed disabled:opacity-50";
const CARD = "space-y-2 rounded-xl border border-line bg-surface p-4";
const LEVEL: Record<string, string> = { ok: "text-good", amber: "text-warn", red: "text-bad", critical: "text-bad" };

const when = (iso: string) => iso.slice(0, 16).replace("T", " ");
const gb = (v: number | null) => (v === null ? "could not verify" : `${v} GB`);

export function StoragePage({ bridge, initial }: { bridge: StorageBridge; initial?: StorageView }) {
  const [data, setData] = useState<StorageView | null>(initial ?? null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const show = useCallback((res: StorageView | FilesError) => {
    if (res.ok) setData(res);
    else setError(res.error);
  }, []);
  const load = useCallback(async () => show(await bridge.filesStorage()), [bridge, show]);
  useEffect(() => { load().catch(() => setError("Could not load.")); }, [load]);

  const measure = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await bridge.filesMeasure();
      show(res);
      // Pause or Stop may have been pressed while measuring: show the brake as it is now.
      if (res.ok) {
        const fresh = await bridge.filesStorage();
        if (fresh.ok) setData({ ...fresh, problem: res.problem || fresh.problem });
        else setError("Measured, but the current pause and stop state could not be read.");
      }
    } catch {
      setError("Measuring did not work.");
    } finally {
      setBusy(false);
    }
  };
  // Pause and Stop never wait for a running job: that is when they are needed.
  const brake = async (run: () => Promise<{ ok: boolean; error?: string; message?: string }>) => {
    setError(null);
    try {
      const res = await run();
      if (!res.ok) setError(res.error ?? res.message ?? "That did not work.");
      await load();
    } catch {
      setError("That did not work. Check the Stop button in the sidebar.");
    }
  };

  const latest = data?.trend[data.trend.length - 1];
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={BUTTON} disabled={busy} onClick={() => void measure()}>{busy ? "Measuring…" : "Measure now"}</button>
        {data && (
          <>
            <button type="button" className={BUTTON} onClick={() => void brake(() => bridge.filesPause(!data.paused))}>{data.paused ? "Resume file jobs" : "Pause file jobs"}</button>
            <button type="button" className={`${BUTTON} font-semibold text-bad`} onClick={() => void brake(() => (data.stopped ? bridge.resume() : bridge.stop()))}>
              {data.stopped ? "Resume Master Chief" : "Stop everything"}
            </button>
          </>
        )}
      </div>
      {error && <p role="alert" className="text-[13px] text-bad">{error}</p>}
      {data?.stopped && <p className="text-[13px] text-bad">The emergency stop is on.</p>}
      {data?.paused && <p className="text-[13px] text-warn">File jobs are paused.</p>}
      {data?.problem && <p className="text-[13px] text-muted">{visibleText(data.problem)}.</p>}
      <GuardianSection bridge={bridge} />
      {data && (
        <>
          <section className={CARD} aria-label="Free space">
            <h2 className="text-[14px] font-semibold">Free space</h2>
            {latest ? (
              <p className={`text-[13px] ${LEVEL[latest.level] ?? "text-muted"}`}>
                {gb(latest.freeGb)} free{latest.freePct !== null && ` (${latest.freePct}%, ${latest.level})`} · swap {gb(latest.swapGb)} · VM volume {gb(latest.vmGb)}
                {latest.memoryFreePct !== null && ` · memory ${latest.memoryFreePct}% free`}
              </p>
            ) : (
              <p className="text-[13px] text-muted">Not measured yet.</p>
            )}
            <ul className="text-[12px] text-muted">
              {data.trend.slice(-10).reverse().map((s, i) => (
                <li key={`${s.at}-${i}`} className="flex gap-3"><span className="font-mono">{when(s.at)}</span><span>{gb(s.freeGb)} free</span></li>
              ))}
            </ul>
          </section>
          <section className={CARD} aria-label="Top growth">
            <h2 className="text-[14px] font-semibold">Top growth</h2>
            {data.growth.length === 0 && <p className="text-[13px] text-muted">Needs two complete measurements of the approved folders.</p>}
            <ul className="space-y-1 text-[12px]">
              {data.growth.map((g) => (
                <li key={g.folder} className="break-all font-mono">+{formatBytes(g.grewBytes)} · {visibleText(g.folder)} <span className="text-muted">({formatBytes(g.sizeBytes)} now, since {when(g.since)})</span></li>
              ))}
            </ul>
          </section>
          <section className={CARD} aria-label="Quarantine">
            <h2 className="text-[14px] font-semibold">Quarantine</h2>
            {data.quarantine.length === 0 && <p className="text-[13px] text-muted">Nothing is held.</p>}
            {data.quarantineUnreadable > 0 && <p className="text-[13px] text-bad">{data.quarantineUnreadable} record(s) cannot be read.</p>}
            <ul className="max-h-[240px] space-y-1 overflow-auto text-[12px]">
              {data.quarantine.map((h, i) => (
                <li key={`${h.origin}-${i}`} className="break-all font-mono">{h.daysLeft} days left · {formatBytes(h.size)} · from {visibleText(h.origin)}</li>
              ))}
            </ul>
          </section>
          <section className={CARD} aria-label="Waiting for you">
            <h2 className="text-[14px] font-semibold">Waiting for you</h2>
            {data.pending.length === 0 && <p className="text-[13px] text-muted">No batches are waiting.</p>}
            <ul className="text-[13px]">
              {data.pending.map((p) => <li key={p.batchId}>{p.kind} · {p.files} file{p.files === 1 ? "" : "s"} (decide on the Batches tab)</li>)}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
