import http, { type ClientRequest } from "node:http";

import type { DaemonEndpoint } from "./client.js";
import { requestJson } from "./http.js";
import { readDaemonToken } from "./paths.js";

export type CosdStreamEvent = { id: number; type: string; ts: string; task_id?: string; title?: string };

const STALL_MS = 45_000;

export class CosdEventStream {
  private req: ClientRequest | null = null;
  private buffer = "";
  private onEvent: ((ev: CosdStreamEvent) => void) | null = null;
  private lastId = 0;
  private target: string | null = null;
  private lastActivity = 0;

  /**
   * True while a stream to this same daemon is open and has recently heard from it, so a routine poll does not
   * tear down a healthy stream. The daemon sends a keep-alive every 15 s; silence for STALL_MS means the stream
   * is stuck, and the next poll replaces it.
   */
  isConnectedTo(ep: DaemonEndpoint, now: number = Date.now()): boolean {
    return this.req !== null && this.target === `${ep.host}:${ep.port}` && now - this.lastActivity <= STALL_MS;
  }

  connect(ep: DaemonEndpoint, token: string, onEvent: (ev: CosdStreamEvent) => void, since = 0): void {
    this.disconnect();
    this.onEvent = onEvent;
    this.lastId = since;
    this.target = `${ep.host}:${ep.port}`;
    this.lastActivity = Date.now();
    const req = http.request(
      {
        host: ep.host,
        port: ep.port,
        path: `/v1/events?since=${since}`,
        method: "GET",
        headers: { Authorization: `Bearer ${token}` },
      },
      (res) => {
        res.setEncoding("utf8");
        res.on("data", (chunk: string) => {
          if (this.req !== req) return;
          this.lastActivity = Date.now();
          this.feed(chunk);
        });
        res.on("end", () => this.closeIfCurrent(req));
        res.on("error", () => this.closeIfCurrent(req));
      },
    );
    this.req = req;
    req.on("error", () => this.closeIfCurrent(req));
    req.end();
  }

  private feed(chunk: string) {
    this.buffer += chunk;
    let idx: number;
    while ((idx = this.buffer.indexOf("\n\n")) >= 0) {
      const block = this.buffer.slice(0, idx);
      this.buffer = this.buffer.slice(idx + 2);
      for (const line of block.split("\n")) {
        if (!line.startsWith("data: ")) continue;
        try {
          const ev = JSON.parse(line.slice(6)) as CosdStreamEvent;
          if (ev.id) this.lastId = Math.max(this.lastId, ev.id);
          this.onEvent?.(ev);
        } catch {
          // ignore malformed
        }
      }
    }
  }

  /** A late callback from a request that was already replaced must not close the new stream. */
  private closeIfCurrent(req: ClientRequest): void {
    if (this.req === req) this.disconnect();
  }

  disconnect(): void {
    this.req?.destroy();
    this.req = null;
    this.target = null;
    this.buffer = "";
  }

  get lastEventId(): number {
    return this.lastId;
  }
}

export function tokenForStream(): string | null {
  return readDaemonToken();
}

export async function fetchRuntime(ep: DaemonEndpoint, token: string) {
  return requestJson(ep.host, ep.port, "/v1/runtime", { token });
}
