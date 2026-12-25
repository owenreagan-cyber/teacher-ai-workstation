// Owner confirmation for approving a website (web.fetch). The decision is made in a native dialog
// that only the main process can open: a page, the renderer, or the companion cannot click it. The
// button that approves is never the default, and Escape or closing the dialog declines.
import type { SitesResult } from "../shared/types.js";
import { approvalPrompt, isSiteHost } from "../shared/sites.js";

export type MessageBoxOptions = {
  type: "question";
  title: string;
  message: string;
  detail: string;
  buttons: string[];
  defaultId: number;
  cancelId: number;
  noLink: boolean;
};
export type ShowMessageBox = (options: MessageBoxOptions) => Promise<{ response: number }>;

export const NOT_NOW = 0;
export const ALLOW = 1;

/** True only when Owen chose the Allow button for this exact, validated site name. */
export async function confirmSite(host: unknown, show: ShowMessageBox): Promise<boolean> {
  if (!isSiteHost(host)) return false;
  const { message, detail } = approvalPrompt(host);
  try {
    const res = await show({
      type: "question",
      title: "Allow a website",
      message,
      detail,
      buttons: ["Not now", "Allow"],
      defaultId: NOT_NOW,
      cancelId: NOT_NOW,
      noLink: true,
    });
    return res.response === ALLOW;
  } catch {
    return false;
  }
}

export type SitesRuntime = {
  sitesList: () => Promise<SitesResult>;
  sitesApprove: (host: string) => Promise<SitesResult>;
};

/** The whole approve flow: cos is asked to approve only after Owen chose Allow in the native dialog.
 *  If he declines (or the name is bad) the list comes back unchanged with declined set. */
export async function approveSite(host: unknown, show: ShowMessageBox, runtime: SitesRuntime): Promise<SitesResult> {
  if (isSiteHost(host) && (await confirmSite(host, show))) return runtime.sitesApprove(host);
  const current = await runtime.sitesList();
  return current.ok ? { ...current, declined: true } : current;
}
