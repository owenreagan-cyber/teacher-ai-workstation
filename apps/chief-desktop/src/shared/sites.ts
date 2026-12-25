// Approved websites (web.fetch): the shapes the window and the main process share. Pure (no
// Electron, no DOM, no I/O). cos decides what is allowed; this file only checks that a site name
// has the exact form cos stores (cos/approved_sites.py normalize_host) before it is used anywhere,
// so a bad name never reaches an argv, a dialog, or the screen.

export type SiteRow = { host: string; approved_at: string; note: string };
export type SitesReport = { sites: SiteRow[] };

const LABEL_RE = /^(?!-)[a-z0-9-]{1,63}(?<!-)$/;
const PRIVATE_ENDINGS = [".localhost", ".local", ".internal", ".lan", ".home", ".arpa"];
const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

/** True only for a lower-case ASCII website name in the form cos stores. */
export function isSiteHost(v: unknown): v is string {
  if (typeof v !== "string" || v.length < 3 || v.length > 253) return false;
  const labels = v.split(".");
  if (labels.length < 2 || !labels.every((l) => LABEL_RE.test(l))) return false;
  if (PRIVATE_ENDINGS.some((e) => v.endsWith(e))) return false;
  if (labels.every((l) => /^\d+$/.test(l) || /^0x[0-9a-f]+$/.test(l))) return false; // an address of numbers
  if (/^\d+$/.test(labels[labels.length - 1])) return false;
  return true;
}

function row(v: unknown): SiteRow | null {
  if (!isObj(v) || !isSiteHost(v.host)) return null;
  if (typeof v.approved_at !== "string" || v.approved_at.length > 40) return null;
  if (typeof v.note !== "string" || v.note.length > 80) return null;
  return { host: v.host, approved_at: v.approved_at, note: v.note };
}

/** The list from `cos sites list --json`, rebuilt field by field. A row that is not in the form cos stores
 *  is left out (never shown, never used); the list itself must still be a list. */
export function toSitesReport(v: unknown): SitesReport | null {
  if (!isObj(v) || !Array.isArray(v.sites) || v.sites.length > 60) return null;
  const sites: SiteRow[] = [];
  for (const r of v.sites) {
    const one = row(r);
    if (one !== null) sites.push(one);
  }
  return { sites };
}

/** The words of the native confirmation (main process). Plain text: the host is already validated. */
export function approvalPrompt(host: string): { message: string; detail: string } {
  return {
    message: `Let Master Chief read pages on ${host}?`,
    detail:
      `Master Chief will read only the pages you ask for by typing "read" and an address on ${host}. ` +
      "It sends no login or cookies, follows no links, and reads text only. " +
      "You can remove the site any time in Settings.",
  };
}
