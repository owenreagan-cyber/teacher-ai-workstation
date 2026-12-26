// The only network call the main process makes besides the local cosd: the update check.
// It can reach exactly one GitHub project's public API, follows no redirects, and sends no
// credentials, cookies or data about Owen or this Mac. scripts/static-checks.mjs allows one fetch call here and
// nowhere else in the main process.
import type { FetchResponse, Fetcher } from "./updater.js";

export const PINNED_PREFIX = "https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/";

/** True only for an https api.github.com URL under the one project, after the URL has been parsed
 *  (so "..", encoded dots and userinfo tricks cannot reach another path or host). */
export function isPinnedUrl(url: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  const pinned = new URL(PINNED_PREFIX);
  return (
    parsed.protocol === "https:" &&
    parsed.host === pinned.host &&
    parsed.username === "" &&
    parsed.password === "" &&
    parsed.pathname.startsWith(pinned.pathname)
  );
}

export const pinnedFetcher: Fetcher = (url, init) => {
  if (!isPinnedUrl(url)) return Promise.reject(new Error("blocked: not the update source"));
  const safe: Record<string, string> = {};
  for (const key of ["Accept", "User-Agent", "X-GitHub-Api-Version"]) {
    const v = init.headers[key];
    if (typeof v === "string") safe[key] = v;
  }
  return fetch(url, { method: "GET", signal: init.signal, headers: safe, redirect: "error", credentials: "omit" }) as Promise<FetchResponse>;
};
