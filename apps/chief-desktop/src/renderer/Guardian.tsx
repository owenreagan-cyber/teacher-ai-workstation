// The Storage Guardian: its switch and limits (Storage tab) and the week's digest (Storage tab and Today).
import { useCallback, useEffect, useState } from "react";

import { formatBytes } from "../shared/devscan";
import { visibleText, type FilesError } from "../shared/files";
import type { GuardianSettings, GuardianView } from "../shared/guardian";
import type { ChiefBridge } from "../shared/types";

export type GuardianBridge = Pick<ChiefBridge, "filesGuardian" | "filesGuardianSettings">;

const CARD = "space-y-2 rounded-xl border border-line bg-surface p-4";
const FIELD = "w-20 rounded-lg border border-line bg-surface px-2 py-1";
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const when = (iso: string) => iso.slice(0, 16).replace("T", " ");

export function GuardianDigest({ view }: { view: GuardianView }) {
  const d = view.digest;
  return (
    <section className={CARD} aria-label="Storage this week">
      <h2 className="text-[14px] font-semibold">Storage this week</h2>
      {view.volumes.filter((v) => v.level !== "ok").map((v) => (
        <p key={v.name} className={`text-[13px] ${v.level === "amber" ? "text-warn" : "text-bad"}`}>
          {v.level === "critical" ? "Urgent: " : ""}{visibleText(v.name)} is low: {formatBytes(v.freeBytes)} free of {formatBytes(v.totalBytes)}.
        </p>
      ))}
      <p className="text-[13px]">
        {formatBytes(d.freedBytes)} measured as freed · {d.waitingBatches} batch{d.waitingBatches === 1 ? "" : "es"} waiting for you
        {d.unverified > 0 && ` · ${d.unverified} run(s) could not be measured`}
      </p>
      <ul className="text-[12px] text-muted">
        {d.runs.slice(-8).reverse().map((r, i) => (
          <li key={`${r.at}-${i}`}>{when(r.at)} · {visibleText(r.tool)} {r.ok ? "cleaned" : "did not finish"} · {r.freed === null ? "not measured" : `${formatBytes(Math.max(0, r.freed))} freed`}</li>
        ))}
      </ul>
    </section>
  );
}

export function GuardianSection({ bridge, initial }: { bridge: GuardianBridge; initial?: GuardianView }) {
  const [view, setView] = useState<GuardianView | null>(initial ?? null);
  const [error, setError] = useState<string | null>(null);
  const show = useCallback((res: GuardianView | FilesError) => {
    if (res.ok) { setView(res); setError(null); }
    else setError(res.error);
  }, []);
  useEffect(() => { bridge.filesGuardian().then(show, () => setError("Could not load the Storage Guardian.")); }, [bridge, show]);
  const change = (patch: Partial<GuardianSettings>) => {
    bridge.filesGuardianSettings(patch).then(show, () => setError("That setting was not accepted."));
  };

  if (!view) return <p role="status" className="text-[13px] text-muted">{error ?? "Loading the Storage Guardian…"}</p>;
  const s = view.settings;
  const limit = (key: "amber" | "red" | "critical", label: string) => (
    <label className="flex items-center gap-2">
      {label}
      {/* keyed by the stored value, so a refused change shows what is really set */}
      <input key={s[key]} type="number" min={1} max={50} defaultValue={s[key]} className={FIELD}
        onBlur={(e) => { const v = Number(e.target.value); if (e.target.value && v !== s[key]) change({ [key]: v }); }} />
      % free
    </label>
  );
  return (
    <div className="space-y-4">
      <section className={CARD} aria-label="Storage Guardian">
        <h2 className="text-[14px] font-semibold">Storage Guardian</h2>
        <label className="flex items-center gap-2 text-[13px]">
          <input type="checkbox" checked={s.enabled} onChange={(e) => change({ enabled: e.target.checked })} />
          On. It cleans the caches below by itself and asks before anything else.
        </label>
        {error && <p role="alert" className="text-[13px] text-bad">{error}</p>}
        <fieldset className="flex flex-wrap gap-3 text-[13px]">
          <legend className="text-muted">Caches it may clean</legend>
          {view.tools.map((t) => (
            <label key={t} className="flex items-center gap-1">
              <input type="checkbox" checked={s.tools.includes(t)} onChange={(e) => change({ tools: e.target.checked ? [...s.tools, t] : s.tools.filter((x) => x !== t) })} />
              {t}{t === "homebrew" && " (also removes old versions)"}
            </label>
          ))}
        </fieldset>
        <div className="flex flex-wrap gap-3 text-[13px]">{limit("amber", "Propose below")}{limit("red", "Warn below")}{limit("critical", "Urgent below")}</div>
        <div className="flex flex-wrap items-center gap-2 text-[13px]">
          <label className="flex items-center gap-2">Weekly sweep on
            <select className="rounded-lg border border-line bg-surface px-2 py-1" value={s.weekday} onChange={(e) => change({ weekday: Number(e.target.value) })}>
              {DAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-2">at
            <input key={s.at} type="time" defaultValue={s.at} className="rounded-lg border border-line bg-surface px-2 py-1" onBlur={(e) => { if (e.target.value && e.target.value !== s.at) change({ at: e.target.value }); }} />
          </label>
        </div>
        <p className="text-[12px] text-muted">
          It runs only while the background service runs. Last checked: {view.checkedAt ? when(view.checkedAt) : "never"}
          {view.waiting && ` · waiting: ${visibleText(view.waiting)}`}. Stop everything, above, stops it too.
        </p>
        <ul className="text-[12px] text-muted">
          {view.volumes.map((v) => <li key={v.name}>{visibleText(v.name)}: {formatBytes(v.freeBytes)} free of {formatBytes(v.totalBytes)} ({v.level})</li>)}
        </ul>
      </section>
      <GuardianDigest view={view} />
    </div>
  );
}
