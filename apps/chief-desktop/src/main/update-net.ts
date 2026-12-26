// The only network call the main process makes besides the local cosd: the update check.
// It can reach exactly one GitHub project's public API, follows no redirects, and sends no
// credentials, cookies or data about Owen or this Mac. scripts/static-checks.mjs allows one fetch call here and
// nowhere else in the main process.
import type { FetchResponse, Fetcher } from "./updater.js";

export const PINNED_PREFIX = "https://api.github.com/repos/owenreagan-cyber/teacher-ai-workstation/";

export const pinnedFetcher: Fetcher = (url, init) => {
  if (!url.startsWith(PINNED_PREFIX)) return Promise.reject(new Error("blocked: not the update source"));
  return fetch(url, { method: "GET", signal: init.signal, headers: init.headers, redirect: "error", credentials: "omit" }) as Promise<FetchResponse>;
};
