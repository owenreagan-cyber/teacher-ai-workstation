// Update checking and one-click install (main process only).
//
// Checking: once an hour (and on request) ask GitHub's public API how far this build's commit is behind
// main. Two fixed read-only https GETs, no login, nothing about Owen or this Mac is sent. A failed check
// is shown once and retried at the next hour; there is no retry loop.
//
// Installing: only on Owen's click, only when a check found a newer main, and only for a copy built
// inside his own project folder. The app writes a short script, quits, and the script (not the app)
// fast-forwards main, rebuilds with `npm run package`, and reopens the new app. If anything fails it
// logs why, tells him, and reopens the old app. Only commits he approved and merged to main can install.
import { execFile } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";

import { isSemver, isSha, type BuildInfo } from "../shared/buildinfo.js";
import {
  compareUrl,
  interpretCompare,
  LATEST_PACKAGE_URL,
  locateProject,
  UPDATE_REPO,
  type UpdateInstallResult,
  type UpdateStatus,
} from "../shared/update.js";

const execFileP = promisify(execFile);

/**
 * The only environment the update script and the git checks get: no API keys, tokens or GIT_* overrides
 * from whatever shell started the app. The script's login shell loads Owen's own PATH and signing setup.
 */
export function cleanEnv(source: NodeJS.ProcessEnv = process.env): Record<string, string> {
  const out: Record<string, string> = { PATH: "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin", GIT_TERMINAL_PROMPT: "0" };
  for (const key of ["HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "LANG", "LC_ALL"]) {
    const v = source[key];
    if (typeof v === "string" && v !== "") out[key] = v;
  }
  return out;
}

export const CHECK_EVERY_MS = 60 * 60 * 1000;
export const FIRST_CHECK_DELAY_MS = 30 * 1000;
export const MIN_MANUAL_GAP_MS = 30 * 1000;
export const FRESH_FOR_INSTALL_MS = 2 * 60 * 60 * 1000;
const REQUEST_TIMEOUT_MS = 10_000;
const MAX_BODY_CHARS = 2_000_000;

export type FetchResponse = { ok: boolean; status: number; text: () => Promise<string> };
export type Fetcher = (url: string, init: { signal: AbortSignal; headers: Record<string, string> }) => Promise<FetchResponse>;

const HEADERS = {
  Accept: "application/vnd.github+json",
  "User-Agent": "MasterChief-update-check",
  "X-GitHub-Api-Version": "2022-11-28",
};

/** The newest version number on main, from GitHub's "contents" answer for package.json. */
export function versionFromContents(json: unknown): string | null {
  if (typeof json !== "object" || json === null) return null;
  const data = json as Record<string, unknown>;
  if (data.encoding !== "base64" || typeof data.content !== "string" || data.content.length > 100_000) return null;
  try {
    const parsed = JSON.parse(Buffer.from(data.content.replace(/\s/g, ""), "base64").toString("utf8")) as unknown;
    const version = typeof parsed === "object" && parsed !== null ? (parsed as Record<string, unknown>).version : null;
    return isSemver(version) ? version : null;
  } catch {
    return null;
  }
}

async function getJson(fetcher: Fetcher, url: string): Promise<{ status: number; json: unknown }> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const res = await fetcher(url, { signal: controller.signal, headers: HEADERS });
    const text = await res.text();
    if (text.length > MAX_BODY_CHARS) throw new Error("answer too large");
    let json: unknown = null;
    try {
      json = JSON.parse(text);
    } catch {
      json = null;
    }
    return { status: res.status, json };
  } finally {
    clearTimeout(timer);
  }
}

export type CheckerDeps = {
  info: BuildInfo;
  fetcher: Fetcher;
  now?: () => number;
};

export class UpdateChecker {
  private current: UpdateStatus = { state: "idle" };
  private inflight: Promise<UpdateStatus> | null = null;
  private lastStarted = 0;
  private timers: NodeJS.Timeout[] = [];
  private readonly now: () => number;

  constructor(private readonly deps: CheckerDeps) {
    this.now = deps.now ?? Date.now;
  }

  status(): UpdateStatus {
    return this.current;
  }

  markInstalling(): void {
    this.current = { state: "installing" };
  }

  /** Check now. Concurrent calls share one request; manual checks are spaced at least 30 seconds apart. */
  check(manual = false): Promise<UpdateStatus> {
    if (this.current.state === "installing") return Promise.resolve(this.current);
    if (this.inflight) return this.inflight;
    if (manual && this.now() - this.lastStarted < MIN_MANUAL_GAP_MS && this.current.state !== "idle") {
      return Promise.resolve(this.current);
    }
    this.lastStarted = this.now();
    const previous = this.current;
    if (previous.state === "idle" || previous.state === "error") this.current = { state: "checking" };
    this.inflight = this.run(previous).finally(() => {
      this.inflight = null;
    });
    return this.inflight;
  }

  /** Record a result, unless an install has started in the meantime: "installing" is never overwritten. */
  private settle(status: UpdateStatus): UpdateStatus {
    if (this.current.state !== "installing") this.current = status;
    return this.current;
  }

  private async run(previous: UpdateStatus): Promise<UpdateStatus> {
    const t = this.now();
    const url = compareUrl(this.deps.info.commit);
    if (url === null) {
      return this.settle({ state: "unknown", checkedAt: t, reason: "This copy does not record which commit it was built from, so I can't tell if it is behind." });
    }
    try {
      const compare = await getJson(this.deps.fetcher, url);
      if (compare.status === 404) {
        return this.settle({ state: "unknown", checkedAt: t, reason: "This build is from a commit that is not on GitHub, so I can't tell if it is behind." });
      }
      if (compare.status !== 200) {
        return this.settle(this.failed(previous, t, compare.status === 403 || compare.status === 429 ? "GitHub is limiting requests right now. I'll try again later." : "Could not check for updates."));
      }
      let latestVersion: string | null = null;
      const interim = interpretCompare(compare.json, t);
      if (interim.state === "available") {
        try {
          const pkg = await getJson(this.deps.fetcher, LATEST_PACKAGE_URL);
          if (pkg.status === 200) latestVersion = versionFromContents(pkg.json);
        } catch {
          latestVersion = null; // the version number is a nicety; the update itself does not depend on it
        }
        return this.settle(interpretCompare(compare.json, t, latestVersion));
      }
      return this.settle(interim);
    } catch {
      return this.settle(this.failed(previous, t, "Could not reach GitHub to check for updates."));
    }
  }

  /** A failed check never erases a good earlier answer: an "available" update stays visible. */
  private failed(previous: UpdateStatus, t: number, message: string): UpdateStatus {
    if (previous.state === "available") return previous;
    return { state: "error", checkedAt: t, message };
  }

  start(): void {
    this.stop();
    this.timers.push(setTimeout(() => void this.check(), FIRST_CHECK_DELAY_MS));
    this.timers.push(setInterval(() => void this.check(), CHECK_EVERY_MS));
  }

  stop(): void {
    for (const t of this.timers) clearTimeout(t);
    this.timers = [];
  }
}

// ----------------------------------------------------------------------------- install

/**
 * The script that does the rebuild. It is a fixed text: nothing from the network or the repo is ever
 * put into it. Arguments: 1 app pid, 2 project folder, 3 app bundle, 4 log file.
 * CHIEF_UPDATE_SHELL (default /bin/zsh) is a login shell, so the build sees Owen's PATH and signing setup.
 */
export const UPDATE_SCRIPT = `#!/bin/bash
# Master Chief self-update. Written by the app; runs after the app has quit.
set -u
PID="$1"; REPO="$2"; APP="$3"; LOG="$4"
mkdir -p "$(dirname "$LOG")" 2>/dev/null
if ! : >>"$LOG" 2>/dev/null; then LOG=/dev/null; fi
exec >>"$LOG" 2>&1
echo
echo "== Master Chief update $(date '+%Y-%m-%d %H:%M:%S')"
note() {
  osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title "Master Chief"' -e 'end run' "$1" >/dev/null 2>&1 || true
}
BACKUP="$APP.previous"
MOVED=0
restore() {
  if [ "$MOVED" = "1" ]; then
    rm -rf "$APP.failed"
    if [ -e "$APP" ]; then mv "$APP" "$APP.failed"; fi
    if mv "$BACKUP" "$APP"; then MOVED=0; fi
  fi
}
fail() {
  echo "FAILED: $1"
  restore
  note "Update did not finish: $1 See ~/Library/Logs/Master Chief/update.log"
  if [ -d "$APP" ]; then open "$APP" || true; fi
  exit 1
}
case "$APP" in
  */apps/chief-desktop/release/mac-arm64/Master\\ Chief.app) ;;
  *) fail "the app is not in the expected place." ;;
esac
i=0
while kill -0 "$PID" 2>/dev/null; do
  i=$((i + 1))
  if [ "$i" -gt "\${CHIEF_UPDATE_WAIT:-60}" ]; then fail "Master Chief did not quit."; fi
  sleep 0.5
done
cd "$REPO" || fail "the project folder was not found."
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [ "$BRANCH" != "main" ]; then fail "the project folder is not on main."; fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then fail "the project folder has unsaved changes."; fi
OLD="$(git rev-parse HEAD)"
git fetch origin main || fail "could not reach GitHub."
git merge --ff-only origin/main || fail "main could not be fast-forwarded."
NEW="$(git rev-parse HEAD)"
echo "from $OLD to $NEW"
APPDIR="$REPO/apps/chief-desktop"
export APPDIR
SH="\${CHIEF_UPDATE_SHELL:-/bin/zsh}"
if ! git diff --quiet "$OLD" "$NEW" -- apps/chief-desktop/package-lock.json; then
  echo "dependencies changed: npm ci"
  "$SH" -lic 'cd "$APPDIR" && npm ci' || fail "installing dependencies failed."
fi
rm -rf "$BACKUP" "$APP.failed"
if [ -d "$APP" ]; then
  if mv "$APP" "$BACKUP"; then MOVED=1; else fail "could not set the old app aside."; fi
fi
"$SH" -lic 'cd "$APPDIR" && npm run package' || fail "the build failed."
if [ ! -d "$APP" ]; then fail "the new app was not built."; fi
if [ "$MOVED" = "1" ]; then rm -rf "$BACKUP"; MOVED=0; fi
note "Updated. Reopening Master Chief."
open "$APP"
echo "done"
`;

/** Exactly this project on github.com, over https or ssh, with no embedded credentials. */
export function isOwnOrigin(origin: string): boolean {
  const repo = UPDATE_REPO.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`^(https://github\\.com/|git@github\\.com:|ssh://git@github\\.com/)${repo}(\\.git)?/?$`).test(origin);
}

export type InstallDeps = {
  info: BuildInfo;
  status: UpdateStatus;
  statusAgeMs: number;
  exePath: string;
  pid: number;
  scriptDir: string;
  logFile: string;
  /** Runs git (no shell) and returns trimmed stdout; throws on failure. */
  git: (repo: string, args: string[]) => Promise<string>;
  readText: (file: string) => string | null;
  /** Writes the script (mode 0700), starts it detached, resolves once it has really started (rejects if it could not). */
  launch: (script: string, args: string[]) => Promise<void>;
};

/** Everything that can be checked before the app quits is checked here, so errors show in the window. */
export async function startInstall(deps: InstallDeps): Promise<UpdateInstallResult> {
  if (deps.status.state !== "available") return { ok: false, error: "There is no update to install. Check for updates first." };
  if (deps.statusAgeMs > FRESH_FOR_INSTALL_MS) return { ok: false, error: "That check is out of date. Check for updates again." };
  if (!deps.info.packaged) return { ok: false, error: "This copy is running from source, so it can't update itself." };
  const where = locateProject(deps.exePath);
  if (where === null) {
    return { ok: false, error: "This copy was not built inside your project folder, so it can't update itself. Use the Terminal command instead." };
  }
  const pkgText = deps.readText(path.join(where.repoRoot, "apps", "chief-desktop", "package.json"));
  let pkgName: unknown = null;
  try {
    pkgName = pkgText === null ? null : (JSON.parse(pkgText) as { name?: unknown }).name;
  } catch {
    pkgName = null;
  }
  if (pkgName !== "chief-desktop") return { ok: false, error: "The project folder was not found where this app was built." };
  try {
    const origin = await deps.git(where.repoRoot, ["remote", "get-url", "origin"]);
    if (!isOwnOrigin(origin)) {
      return { ok: false, error: "The project folder points at a different GitHub project, so I won't update from it." };
    }
    const branch = await deps.git(where.repoRoot, ["rev-parse", "--abbrev-ref", "HEAD"]);
    if (branch !== "main") return { ok: false, error: `The project folder is on branch "${branch.slice(0, 60)}", not main. Switch it to main first.` };
    const dirty = await deps.git(where.repoRoot, ["status", "--porcelain", "--untracked-files=no"]);
    if (dirty !== "") return { ok: false, error: "The project folder has unsaved changes. Save or undo them first; I won't touch them." };
    const head = await deps.git(where.repoRoot, ["rev-parse", "HEAD"]);
    if (!isSha(head)) return { ok: false, error: "Could not read the project folder's version." };
  } catch {
    return { ok: false, error: "Could not read the project folder, so I did not start the update." };
  }
  try {
    await deps.launch(UPDATE_SCRIPT, [String(deps.pid), where.repoRoot, where.appBundle, deps.logFile]);
  } catch {
    return { ok: false, error: "Could not start the update." };
  }
  return { ok: true };
}

/** Real dependencies for the app. */
export const realGit = async (repo: string, args: string[]): Promise<string> => {
  const { stdout } = await execFileP("git", ["-C", repo, ...args], { timeout: 15_000, maxBuffer: 1_000_000, env: cleanEnv() });
  return stdout.trim();
};

export function realReadText(file: string): string | null {
  try {
    return fs.readFileSync(file, "utf8");
  } catch {
    return null;
  }
}
