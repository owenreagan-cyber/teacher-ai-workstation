// The version label, the "update available" banner, and the Updates section of Settings.
// The label is selectable text so "inspect MC v0.5.0" can be copied. The banner appears only when a
// check found a newer main, and installing is always a click: Master Chief never restarts by itself.
import { useCallback, useEffect, useState } from "react";

import { type BuildInfo, versionLabel } from "../shared/buildinfo";
import { updateSummary, type UpdateInstallResult, type UpdateStatus } from "../shared/update";

export type UpdatesBridge = {
  buildInfo: () => Promise<BuildInfo>;
  updateStatus: () => Promise<UpdateStatus>;
  updateCheck: () => Promise<UpdateStatus>;
  updateInstall: () => Promise<UpdateInstallResult>;
};

export const STATUS_REFRESH_MS = 60_000;

export type UpdatesState = {
  info: BuildInfo | null;
  status: UpdateStatus;
  installError: string | null;
  check: () => Promise<void>;
  install: () => Promise<void>;
};

export function useUpdates(bridge: UpdatesBridge | undefined): UpdatesState {
  const [info, setInfo] = useState<BuildInfo | null>(null);
  const [status, setStatus] = useState<UpdateStatus>({ state: "idle" });
  const [installError, setInstallError] = useState<string | null>(null);

  useEffect(() => {
    if (!bridge) return;
    let alive = true;
    const refresh = () => {
      bridge.updateStatus().then((s) => alive && setStatus(s)).catch(() => undefined);
    };
    bridge.buildInfo().then((i) => alive && setInfo(i)).catch(() => undefined);
    refresh();
    const timer = setInterval(refresh, STATUS_REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [bridge]);

  const check = useCallback(async () => {
    if (!bridge) return;
    setInstallError(null);
    setStatus({ state: "checking" });
    try {
      setStatus(await bridge.updateCheck());
    } catch {
      setStatus({ state: "error", checkedAt: null, message: "Could not check for updates." });
    }
  }, [bridge]);

  const install = useCallback(async () => {
    if (!bridge) return;
    setInstallError(null);
    try {
      const res = await bridge.updateInstall();
      if (res.ok) setStatus({ state: "installing" });
      else setInstallError(res.error);
    } catch {
      setInstallError("Could not start the update.");
    }
  }, [bridge]);

  return { info, status, installError, check, install };
}

/** "MC v0.5.0 beta · 060cd59" in the top bar. */
export function VersionChip({ info }: { info: BuildInfo | null }) {
  if (info === null) return null;
  return (
    <span
      className="no-drag mr-auto select-text rounded-full border border-line px-3 py-1 text-[12px] text-muted"
      title="Say this to Claude to name the exact build, for example: inspect MC v0.5.0"
    >
      {versionLabel(info)}
    </span>
  );
}

function ChangeList({ changes }: { changes: string[] }) {
  if (changes.length === 0) return null;
  return (
    <ul className="mt-1 list-disc space-y-0.5 pl-5 text-[12px] text-muted">
      {changes.map((c, i) => (
        <li key={`${i}-${c}`}>{c}</li>
      ))}
    </ul>
  );
}

export function UpdateBanner({ state, initialHidden = false }: { state: UpdatesState; initialHidden?: boolean }) {
  const [hiddenFor, setHiddenFor] = useState<number | null>(initialHidden ? -1 : null);
  const { status, installError } = state;
  if (status.state === "installing") {
    return (
      <div role="status" className="mx-4 mb-2 rounded-xl border border-line bg-surface px-4 py-3 text-[13px]">
        Updating: Master Chief closes now, rebuilds (about two minutes) and reopens by itself.
      </div>
    );
  }
  if (status.state !== "available") return null;
  if (hiddenFor === -1 || hiddenFor === status.checkedAt) return null;
  return (
    <div role="region" aria-label="Update available" className="mx-4 mb-2 rounded-xl border border-accent bg-accent-soft px-4 py-3 text-[13px]">
      <div className="flex flex-wrap items-center gap-3">
        <span className="min-w-0 flex-1 font-medium">{updateSummary(status)}</span>
        <button
          type="button"
          onClick={() => void state.install()}
          className="no-drag min-h-[36px] rounded-full bg-accent px-4 text-[13px] font-semibold text-white"
        >
          Update and restart
        </button>
        <button
          type="button"
          onClick={() => setHiddenFor(status.checkedAt)}
          className="no-drag min-h-[36px] rounded-full border border-line px-4 text-[13px] hover:bg-accent-soft"
        >
          Later
        </button>
      </div>
      <ChangeList changes={status.changes} />
      <p className="mt-1 text-[12px] text-muted">Master Chief closes, pulls the latest approved version, rebuilds and reopens. It does not restart unless you press the button.</p>
      {installError && <p role="alert" className="mt-2 text-[12px] text-bad">{installError}</p>}
    </div>
  );
}

/** The Settings section: what build this is, whether it is behind, and the same one-click install. */
export function UpdatesSection({ state }: { state: UpdatesState }) {
  const { info, status, installError } = state;
  const busy = status.state === "checking" || status.state === "installing";
  return (
    <div className="space-y-2">
      <p className="select-text text-[13px]">{info ? versionLabel(info) : "Reading the build…"}</p>
      <p role="status" className="text-[13px] text-muted">{updateSummary(status)}</p>
      {status.state === "available" && <ChangeList changes={status.changes} />}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={() => void state.check()}
          className="min-h-[36px] rounded-full border border-line px-4 text-[13px] hover:bg-accent-soft disabled:opacity-50"
        >
          Check for updates
        </button>
        {status.state === "available" && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void state.install()}
            className="min-h-[36px] rounded-full bg-accent px-4 text-[13px] font-semibold text-white disabled:opacity-50"
          >
            Update and restart
          </button>
        )}
      </div>
      {installError && <p role="alert" className="text-[12px] text-bad">{installError}</p>}
      <p className="text-[12px] text-muted">
        Checks GitHub once an hour (a public, read-only request that sends nothing about you). Updating rebuilds from your project folder; the log is at ~/Library/Logs/Master Chief/update.log.
      </p>
    </div>
  );
}
