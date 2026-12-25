// Settings: the websites Chief may read pages on (cos sites list). Removing one takes effect at once.
// Adding happens from the approval card in the chat, which asks for a native confirmation.
import { useCallback, useEffect, useState } from "react";

import type { SiteRow } from "../shared/sites";

const BUTTON = "min-h-[32px] rounded-md border border-line px-2.5 py-1 text-[12px] font-medium text-accent hover:bg-accent-soft disabled:opacity-50";

export function WebsitesSection() {
  const [sites, setSites] = useState<SiteRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await window.chief.sitesList();
      if (r.ok) {
        setSites(r.sites);
        setError(null);
      } else {
        setError(r.error);
      }
    } catch {
      setError("Couldn't read the website list. Try again.");
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  async function remove(host: string) {
    setBusy(host);
    try {
      const r = await window.chief.sitesRevoke(host);
      if (r.ok) {
        await load(); // the list inside a result can be empty when only its re-read failed
      } else {
        setError(r.error);
      }
    } catch {
      setError("That didn't work. Try again.");
    }
    setBusy(null);
  }

  return (
    <section aria-labelledby="settings-websites" className="rounded-xl border border-line bg-surface p-4">
      <h2 id="settings-websites" className="mb-3 text-[13px] font-semibold">Websites Master Chief can read</h2>
      <div className="space-y-3 text-[13px]">
        {error && <div role="alert" className="text-bad">{error}</div>}
        {sites === null && !error && <div className="text-muted">Loading…</div>}
        {sites !== null && sites.length === 0 && (
          <div className="text-muted">None yet. When you type “read” and a web address, Master Chief asks first.</div>
        )}
        {sites?.map((s) => (
          <div key={s.host} className="flex items-center gap-3">
            <span className="selectable min-w-0 flex-1 truncate font-medium">{s.host}</span>
            <span className="text-[12px] text-muted">{s.approved_at.slice(0, 10)}</span>
            <button type="button" className={BUTTON} disabled={busy === s.host} aria-label={`Remove ${s.host}`}
              onClick={() => void remove(s.host)}>Remove</button>
          </div>
        ))}
        <p className="text-[12px] text-muted">
          Only the exact name you approved. Master Chief sends no login or cookies, follows no links, and reads text only.
        </p>
      </div>
    </section>
  );
}
