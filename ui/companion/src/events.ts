// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The live stream. The fixtures hold a recorded build that `?live=replay` plays (fixtures/api/events.json);
// `&at=<ms>` sets when it starts. Without it no stream is open and the band says so. A replay is no stream either:
// from the first frame to the last event the band says Replay, never Live.
//
// TODO(M6.2a, after bhn-dvcjf.10): open the record server's event stream (GET api/events, Server-Sent Events) once serve lands.

import { getEvents } from "./adapter/api";
import type { EventStep } from "./adapter/types";
import type { Connection } from "./state";

export interface LiveEvent {
  type: string;
  data: EventStep["data"];
}

const params = new URLSearchParams(location.search);
export const REPLAY = params.get("live") === "replay";

const listeners = new Set<(e: LiveEvent) => void>();
const connectionListeners = new Set<(c: Connection) => void>();
let connection: Connection = REPLAY ? "replay" : "connecting";

export function onEvent(fn: (e: LiveEvent) => void): () => boolean {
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
function dispatch(type: string, data: EventStep["data"]): void {
  for (const fn of listeners) fn({ type, data });
}

/** Start the recorded replay, or report that no stream is open. The replay's first event is the version it builds. */
export async function connect(): Promise<void> {
  if (!REPLAY) {
    setConnection("closed");
    return;
  }
  const delay = Number(params.get("at") ?? 1500);
  const script = (await getEvents()).build;
  setConnection("replay");
  setTimeout(() => {
    setConnection("replaying");
    for (const step of script) setTimeout(() => dispatch(step.type, step.data), step.at);
    setTimeout(() => setConnection("replay"), Math.max(0, ...script.map((s) => s.at)) + 50);
  }, delay);
}

/** The version the replay builds, so the page can start from the record as it stood before it. */
export async function replayTarget(): Promise<string | null> {
  if (!REPLAY) return null;
  const script = (await getEvents()).build;
  return script.find((s) => s.type === "glb.released")?.data.version ?? null;
}
