// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The live stream: `GET api/events`, Server-Sent Events of contracts/serve/events (the server polls the record once
// a second and sends what changed). The band says Live only while the stream is open, and Not connected when the
// browser gives up on it (the server holds at most eight streams and answers a ninth 503). A message the page can't
// read as one of the contract's events is not dropped silently: it counts as a `resync`, so the page reads the record
// again. The browser reconnects by itself with `Last-Event-ID`, and the server sends `resync` when it can't resume.

import { EVENTS_URL } from "./adapter/api";
import type { ServeEvent } from "./adapter/contract";
import { eventBody } from "./adapter/parse";
import type { Connection } from "./state";
import { recordUrl } from "./url";

/** The event types of the contract, which the server names each message with. */
const TYPES: readonly ServeEvent["type"][] = [
  "version.saved",
  "build.queued",
  "build.started",
  "build.finished",
  "build.attached",
  "build.failed",
  "build.cancelled",
  "release.composed",
  "flow.stage_changed",
  "resync",
  "feed.degraded",
];

const listeners = new Set<(e: ServeEvent) => void>();
const connectionListeners = new Set<(c: Connection) => void>();
let connection: Connection = "connecting";

export function onEvent(fn: (e: ServeEvent) => void): () => boolean {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
export function onConnection(fn: (c: Connection) => void): () => boolean {
  connectionListeners.add(fn);
  fn(connection);
  return () => connectionListeners.delete(fn);
}
function setConnection(next: Connection): void {
  connection = next;
  for (const fn of connectionListeners) fn(next);
}
function dispatch(e: ServeEvent): void {
  for (const fn of listeners) fn(e);
}

/** One message's data as an event of the contract, or a `resync` when it is not one. */
function read(data: string): ServeEvent {
  try {
    return eventBody(JSON.parse(data), "api/events");
  } catch {
    return { type: "resync" };
  }
}

/** Open the stream on the page's own origin. A page with no usable URL says Not connected. */
export function connect(): void {
  const url = recordUrl(EVENTS_URL);
  if (!url || typeof EventSource === "undefined") {
    setConnection("closed");
    return;
  }
  const source = new EventSource(url, { withCredentials: false });
  source.addEventListener("open", () => setConnection("open"));
  source.addEventListener("error", () =>
    // The browser retries while it is connecting; it has given up once the stream is closed.
    setConnection(source.readyState === EventSource.CLOSED ? "closed" : "connecting"),
  );
  for (const type of TYPES) {
    source.addEventListener(type, (m) => dispatch(read((m as MessageEvent<string>).data)));
  }
}
