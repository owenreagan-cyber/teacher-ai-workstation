// What build this is: shown at the top of the window so Owen can say "inspect MC v0.5.0".
// The facts come from the packaged runtime manifest (written when the app was built); a copy that
// is run from source falls back to the package version and says "dev".

export const RELEASE_STAGE = "beta";

export type BuildInfo = {
  version: string;
  /** Full 40-character commit the app was built from, or null when unknown. */
  commit: string | null;
  branch: string | null;
  /** True when the project folder had uncommitted changes at build time. */
  dirty: boolean;
  builtAt: string | null;
  packaged: boolean;
};

const SHA_RE = /^[0-9a-f]{40}$/;
const SEMVER_RE = /^\d{1,4}\.\d{1,4}\.\d{1,4}$/;

export function isSha(value: unknown): value is string {
  return typeof value === "string" && SHA_RE.test(value);
}

export function isSemver(value: unknown): value is string {
  return typeof value === "string" && SEMVER_RE.test(value);
}

function obj(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function shortText(value: unknown, max: number): string | null {
  if (typeof value !== "string") return null;
  // eslint-disable-next-line no-control-regex
  const clean = value.replace(/[\u0000-\u001f\u007f]/g, "").trim();
  return clean === "" ? null : clean.slice(0, max);
}

/** Read the runtime manifest defensively: anything odd becomes "unknown", never a crash. */
export function parseBuildInfo(manifest: unknown, fallbackVersion: string, packaged: boolean): BuildInfo {
  const m = obj(manifest);
  const app = obj(m.app);
  const source = obj(m.source);
  const version = isSemver(app.version) ? app.version : isSemver(fallbackVersion) ? fallbackVersion : "0.0.0";
  return {
    version,
    commit: isSha(source.commit) ? source.commit : null,
    branch: shortText(source.branch, 80),
    dirty: source.dirty === true,
    builtAt: shortText(m.built_at, 40),
    packaged,
  };
}

export function shortCommit(commit: string | null): string | null {
  return isSha(commit) ? commit.slice(0, 7) : null;
}

/** "MC v0.5.0 beta · 060cd59", with "· local changes" for a build made from an edited folder. */
export function versionLabel(info: BuildInfo): string {
  const parts = [`MC v${info.version} ${RELEASE_STAGE}`];
  const sha = shortCommit(info.commit);
  parts.push(sha ?? (info.packaged ? "unknown build" : "dev"));
  if (info.dirty) parts.push("local changes");
  return parts.join(" · ");
}

/** The short name Owen can say out loud: "MC v0.5.0". */
export function spokenVersion(info: BuildInfo): string {
  return `MC v${info.version}`;
}
