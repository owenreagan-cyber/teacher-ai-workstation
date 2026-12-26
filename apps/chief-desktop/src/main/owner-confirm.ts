// Owner confirmation for actions that GIVE access or switch protection off. The decision is made in a
// native dialog that only the main process can open, so a compromised or confused window cannot approve
// itself by sending `confirm: true`. The wording is fixed here (the window supplies none of it), the
// approving button is never the default, and Escape or closing the dialog declines.
//
// Actions that only take access away (disable, revoke, remove, reject, cancel, stop) keep the in-window
// confirmation: the worst a hostile window can do with those is make Master Chief more locked down.
import type { ShowMessageBox } from "./site-approval.js";

export type OwnerAction = "enrollment-approve" | "device-bootstrap" | "device-enable" | "credential-rotate" | "resume";

const PROMPTS: Record<OwnerAction, { title: string; message: string; detail: string; allow: string }> = {
  "enrollment-approve": {
    title: "Approve a new device",
    message: "Let this device connect to Master Chief?",
    detail: "It will be able to ask questions and use Master Chief as the profile you chose. Only approve a device you recognise.",
    allow: "Approve device",
  },
  "device-bootstrap": {
    title: "Create a device sign-in",
    message: "Create a new device and its sign-in code?",
    detail: "Anyone who has the code can connect as that device until you revoke it.",
    allow: "Create device",
  },
  "device-enable": {
    title: "Turn a device back on",
    message: "Let this device connect to Master Chief again?",
    detail: "It will be able to use Master Chief again with its existing permissions.",
    allow: "Turn on",
  },
  "credential-rotate": {
    title: "Replace a device sign-in",
    message: "Create a new sign-in for this device?",
    detail: "The old sign-in stops working. The new one is shown once.",
    allow: "Replace sign-in",
  },
  resume: {
    title: "Turn Master Chief back on",
    message: "Release the emergency stop?",
    detail: "Master Chief will start taking actions again.",
    allow: "Turn back on",
  },
};

export const NOT_NOW = 0;
export const ALLOW = 1;

/** True only when Owen chose the Allow button for this action. */
export async function confirmOwner(action: OwnerAction, show: ShowMessageBox): Promise<boolean> {
  const prompt = PROMPTS[action];
  if (!prompt) return false;
  try {
    const res = await show({
      type: "question",
      title: prompt.title,
      message: prompt.message,
      detail: prompt.detail,
      buttons: ["Not now", prompt.allow],
      defaultId: NOT_NOW,
      cancelId: NOT_NOW,
      noLink: true,
    });
    return res.response === ALLOW;
  } catch {
    return false;
  }
}

export const DECLINED = { ok: false, error: "Not confirmed on this Mac. Nothing was changed.", error_kind: "usage" } as const;

/** Run `act` only after Owen confirms natively; otherwise report that nothing changed. */
export async function whenOwnerConfirms<T>(action: OwnerAction, show: ShowMessageBox, act: () => T): Promise<T | typeof DECLINED> {
  return (await confirmOwner(action, show)) ? act() : DECLINED;
}
