// Update checking, as pure functions. The app compares the commit it was built from with the
// newest main on GitHub (one public read-only request) and tells Owen what changed. Nothing here
// touches the network or the disk; src/main/updater.ts does that.
import { isSha } from "./buildinfo.js";

export const UPDATE_REPO = "owenreagan-cyber/teacher-ai-workstation";
export const LATEST_PACKAGE_URL = `https://api.github.com/repos/${UPDATE_REPO}/contents/apps/chief-desktop/package.json?ref=main`;
export const MAX_CHANGES_SHOWN = 5;

export type UpdateStatus =
  | { state: "idle" }
  | { state: "checking" }
  | { state: "current"; checkedAt: number }
  | {
      state: "available";
      checkedAt: number;
      /** Merged changes since this build (pull requests when they can be told apart). */
      count: number;
      latestVersion: string | null;
      changes: string[];
    }
  | { state: "unknown"; checkedAt: number; reason: string }
  | { state: "error"; checkedAt: number | null; message: string }
  | { state: "installing" };

export type UpdateInstallResult = { ok: true } | { ok: false; error: string };

/** The compare URL for this build, or null when the commit is not a full lowercase hex id. */
export function compareUrl(installed: unknown): string | null {
  if (!isSha(installed)) return null;
  return `https://api.github.com/repos/${UPDATE_REPO}/compare/${installed}...main?per_page=100`;
}

function obj(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

/** One readable line for a change: a merge commit's pull request title, else the commit subject. */
export function changeTitle(message: unknown): string {
  if (typeof message !== "string") return "";
  const lines = message.split("\n").map((l) => l.trim()).filter((l) => l !== "");
  if (lines.length === 0) return "";
  const first = lines[0] ?? "";
  const title = /^Merge pull request #\d+/.test(first) ? (lines[1] ?? first) : first;
  // eslint-disable-next-line no-control-regex
  return title.replace(/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/g, "").slice(0, 100);
}

function isMerge(message: unknown): boolean {
  return typeof message === "string" && /^Merge pull request #\d+/.test(message);
}

/** Turn GitHub's compare answer into a status. Anything unexpected is "unknown", never "current". */
export function interpretCompare(json: unknown, now: number, latestVersion: string | null = null): UpdateStatus {
  const data = obj(json);
  const status = data.status;
  if (status === "identical") return { state: "current", checkedAt: now };
  if (status === "behind") {
    return { state: "unknown", checkedAt: now, reason: "This build is newer than main (it was built from a change that is not merged), so there is nothing to install." };
  }
  if (status === "diverged") {
    return { state: "unknown", checkedAt: now, reason: "This build has changes that are not on main, so I can't tell if it is behind." };
  }
  if (status !== "ahead") return { state: "unknown", checkedAt: now, reason: "GitHub's answer was not in the expected form." };
  const ahead = data.ahead_by;
  if (typeof ahead !== "number" || !Number.isInteger(ahead) || ahead < 1 || ahead > 100_000) {
    return { state: "unknown", checkedAt: now, reason: "GitHub's answer was not in the expected form." };
  }
  const commits = Array.isArray(data.commits) ? data.commits.slice(0, 250) : [];
  const messages = commits.map((c) => obj(obj(c).commit).message);
  const merges = messages.filter(isMerge);
  const source = merges.length > 0 ? merges : messages;
  const titles = source.map(changeTitle).filter((t) => t !== "");
  // Newest first, a handful only.
  const changes = titles.slice(-MAX_CHANGES_SHOWN).reverse();
  const count = merges.length > 0 && ahead <= commits.length ? merges.length : ahead;
  return { state: "available", checkedAt: now, count, latestVersion, changes };
}

/** One line for a status, shared by the banner, Settings and tests. */
export function updateSummary(status: UpdateStatus): string {
  switch (status.state) {
    case "idle": return "Not checked yet.";
    case "checking": return "Checking for updates…";
    case "current": return "Master Chief is up to date.";
    case "available": {
      const what = status.count === 1 ? "1 change" : `${status.count} changes`;
      return status.latestVersion ? `Update available: MC v${status.latestVersion} (${what}).` : `Update available (${what}).`;
    }
    case "unknown": return status.reason;
    case "error": return status.message;
    case "installing": return "Updating: Master Chief closes now, rebuilds and reopens.";
  }
}

const APP_SUFFIX = "/apps/chief-desktop/release/mac-arm64/Master Chief.app";

/**
 * Where the project folder is, when this copy was built inside it (the normal case here):
 * "<project>/apps/chief-desktop/release/mac-arm64/Master Chief.app/Contents/MacOS/<exe>".
 */
export function locateProject(exePath: unknown): { repoRoot: string; appBundle: string } | null {
  if (typeof exePath !== "string" || exePath.length > 1024) return null;
  // eslint-disable-next-line no-control-regex
  if (/[\u0000-\u001f\u007f]/.test(exePath) || exePath.split("/").includes("..")) return null;
  const marker = `${APP_SUFFIX}/Contents/MacOS/`;
  const at = exePath.indexOf(marker);
  if (at <= 0 || !exePath.startsWith("/")) return null;
  const exe = exePath.slice(at + marker.length);
  if (exe === "" || exe.includes("/")) return null;
  const repoRoot = exePath.slice(0, at);
  return { repoRoot, appBundle: `${repoRoot}${APP_SUFFIX}` };
}
