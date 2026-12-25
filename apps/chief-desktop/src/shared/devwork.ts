// Dev work summary: a small, validated digest of the last Development scan the owner ran.
// Only repo names, branches and counts are kept (never paths or file contents). The Today card
// reads this digest; it never starts a scan or touches a repository.

import type { DevScanReport } from "./devscan.js";

export const MAX_DEV_WORK_REPOS = 5;

export type DevWorkRepo = {
  name: string;
  branch: string | null;
  modified: number;
  untracked: number;
  ahead: number;
};

export type DevWork = {
  finished_at: string;
  partial: boolean;
  repositories: number;
  unchecked: number; // repos whose Git state could not be read: never counted as clean
  needs_attention: number; // repos with uncommitted changes or commits not yet pushed
  repos: DevWorkRepo[];
};

// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u001f\u007f-\u009f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]/gu;

function text(v: unknown, max: number): string | null {
  return typeof v === "string" ? [...v.replace(CONTROL, " ").replace(/\s+/g, " ").trim()].slice(0, max).join("").trim() : null;
}
function count(v: unknown): number | null {
  return typeof v === "number" && Number.isInteger(v) && v >= 0 && v <= 1_000_000 ? v : null;
}
function isoTime(v: unknown): string | null {
  return typeof v === "string" && v.length <= 40 && Number.isFinite(Date.parse(v)) ? v : null;
}

/** Digest a scan report. Repos with uncommitted or unpushed work come first, most work first. */
export function summarizeScan(report: DevScanReport): DevWork | null {
  const finished = isoTime(report.finished_at);
  if (finished === null) return null;
  const unreadable = (r: DevScanReport["repositories"][number]) => r.errors.length > 0 || r.dirty === null;
  const busy = report.repositories
    .map((r) => ({
      name: text(r.name, 60) ?? "",
      branch: r.branch === null ? null : text(r.branch, 60),
      modified: count(r.modified_count) ?? 0,
      untracked: count(r.untracked_count) ?? 0,
      ahead: count(r.ahead) ?? 0,
    }))
    .filter((r) => r.name !== "" && (r.modified > 0 || r.untracked > 0 || r.ahead > 0))
    .sort((a, b) => b.modified + b.untracked + b.ahead - (a.modified + a.untracked + a.ahead) || a.name.localeCompare(b.name));
  return {
    finished_at: finished,
    partial: report.status !== "complete" || report.truncated === true,
    repositories: report.repositories.length,
    unchecked: report.repositories.filter(unreadable).length,
    needs_attention: busy.length,
    repos: busy.slice(0, MAX_DEV_WORK_REPOS),
  };
}

/** Validate a stored digest. Anything damaged is rejected as a whole, never half shown. */
export function toDevWork(v: unknown): DevWork | null {
  if (typeof v !== "object" || v === null || Array.isArray(v)) return null;
  const o = v as Record<string, unknown>;
  const finished = isoTime(o.finished_at);
  const repositories = count(o.repositories), needs = count(o.needs_attention), unchecked = count(o.unchecked);
  if (finished === null || repositories === null || needs === null || unchecked === null || unchecked > repositories || typeof o.partial !== "boolean") return null;
  if (!Array.isArray(o.repos) || o.repos.length > MAX_DEV_WORK_REPOS) return null;
  const repos: DevWorkRepo[] = [];
  for (const r of o.repos) {
    if (typeof r !== "object" || r === null) return null;
    const x = r as Record<string, unknown>;
    const name = text(x.name, 60), modified = count(x.modified), untracked = count(x.untracked), ahead = count(x.ahead);
    const branch = x.branch === null ? null : text(x.branch, 60);
    if (!("branch" in x) || !name || modified === null || untracked === null || ahead === null || (x.branch !== null && branch === null)) return null;
    if (modified + untracked + ahead === 0) return null; // a listed repo always has work to show
    repos.push({ name, branch, modified, untracked, ahead });
  }
  // The counts must agree with each other: the card never says "2 of 1" or lists more repos than it counts.
  if (needs > repositories || repos.length > needs) return null;
  return { finished_at: finished, partial: o.partial, repositories, unchecked, needs_attention: needs, repos };
}
