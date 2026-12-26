// Owner confirmation for actions that GIVE access or switch protection off. The decision is made in a
// native dialog that only the main process can open, so a compromised or confused window cannot approve
// itself by sending `confirm: true`. The wording is fixed here (the window supplies none of it), the
// approving button is never the default, and Escape or closing the dialog declines.
//
// The line naming the device comes from cosd for an existing device, and is the validated name for a new one.
// Actions that only take access away (disable, revoke, remove, reject, cancel, stop) keep the in-window
// confirmation: the worst a hostile window can do with those is make Master Chief more locked down.
import type { ShowMessageBox } from "./site-approval.js";

export type OwnerAction =
  | "enrollment-approve"
  | "device-create"
  | "device-profile-change"
  | "device-bootstrap"
  | "device-enable"
  | "credential-rotate"
  | "protection-off"
  | "resume";

const PROMPTS: Record<OwnerAction, { title: string; message: string; detail: string; allow: string }> = {
  "enrollment-approve": {
    title: "Approve a new device",
    message: "Let this device connect to Master Chief?",
    detail: "It will be able to ask questions and use Master Chief as the profile you chose. Only approve a device you recognise.",
    allow: "Approve device",
  },
  "device-create": {
    title: "Add a device",
    message: "Add this device and give it a sign-in?",
    detail: "It will be able to connect as the profile shown. Anyone with its sign-in can connect as that device until you revoke it.",
    allow: "Add device",
  },
  "device-profile-change": {
    title: "Change what a device can do",
    message: "Change this device's profile?",
    detail: "The device will have the permissions of the new profile shown.",
    allow: "Change profile",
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
  "protection-off": {
    title: "Turn off window protection",
    message: "Allow Master Chief's window to be captured or shared?",
    detail: "Screenshots and screen sharing will be able to show what is in the window.",
    allow: "Turn off",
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

/** One short, plain line naming what the action is about. For an existing device it is what cosd records; for a
 *  new device it is the name Owen typed (already validated), shown under a fixed label. Either way it is stripped
 *  of control, line-break and invisible direction-changing characters and cut short. */
export function cleanSubject(value: unknown): string {
  if (typeof value !== "string") return "";
  return value.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, " ").replace(/\s+/g, " ").trim().slice(0, 80);
}

/** True only when Owen chose the Allow button for this action. `subject` names the device or request. */
export async function confirmOwner(action: OwnerAction, show: ShowMessageBox, subject = ""): Promise<boolean> {
  const prompt = Object.prototype.hasOwnProperty.call(PROMPTS, action) ? PROMPTS[action] : undefined;
  if (!prompt) return false;
  const who = cleanSubject(subject);
  try {
    const res = await show({
      type: "question",
      title: prompt.title,
      message: prompt.message,
      detail: who ? `${who}\n\n${prompt.detail}` : prompt.detail,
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

export const DECLINED = { ok: false, declined: true, error: "Not confirmed on this Mac. Nothing was changed.", error_kind: "usage" } as const;

/** Run `act` only after Owen confirms natively; otherwise report that nothing changed. `subject` is looked up
 *  only for the dialog; if the lookup fails the dialog still appears, just without the name. */
export async function whenOwnerConfirms<T>(
  action: OwnerAction,
  show: ShowMessageBox,
  act: () => T,
  subject?: () => Promise<string> | string,
): Promise<T | typeof DECLINED> {
  let who = "";
  try {
    who = subject ? await subject() : "";
  } catch {
    who = "";
  }
  return (await confirmOwner(action, show, who)) ? act() : DECLINED;
}
