// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Boot: read the record, draw the band, the model, the timeline and the record column, then follow the live
// stream. A version the server attaches a build to moves the view when the owner is watching the newest model;
// otherwise the band offers it and the view stays where the owner put it. The page only reads: it never writes,
// saves, builds or approves.

import type { ServeEvent } from "./adapter/contract";
import { initBand } from "./band";
import { copy } from "./copy";
import { announce, bindTermEscape, byId, errorState, fill, h } from "./dom";
import { connect, onConnection, onEvent } from "./events";
import { initLayout } from "./layout";
import { initPanel, redrawPanel } from "./panel";
import {
  byLabel,
  hasModel,
  latestOf,
  loadRecord,
  previousModel,
  type RecordModel,
  refreshRecord,
  withModel,
} from "./record";
import { readCompare, set, state, subscribe } from "./state";
import { initTimeline, show } from "./timeline";
import { drawViewer, initViewer, onModelShown } from "./viewer";

/** The version whose model the page will announce once it shows (viewer.ts `onModelShown`). */
let announceWhenShown: string | null = null;

/** Read the record again, one read at a time, then tell the views it gained or changed a version. */
let reading: Promise<boolean> = Promise.resolve(true);
/** Resolves true when the record is current. A read that fails (the server is down, or a body breaks its contract)
 * marks the page stale, with no tally shown as current and no Live, and never rejects: the next event reads again. */
function reread(rec: RecordModel): Promise<boolean> {
  reading = reading.then(async () => {
    try {
      await refreshRecord(rec);
    } catch (err) {
      set({ stale: err instanceof Error ? err.message : String(err) });
      return false;
    }
    // An offer the refreshed record disproves (its build is gone, or the version) is withdrawn with its button.
    const offered = state.ready ? byLabel(rec, state.ready) : null;
    if (state.ready && !(offered && hasModel(offered))) set({ ready: null });
    set({ stale: null, versions: true });
    return true;
  });
  return reading;
}

/** A version the server attached a build to: ready, offered or followed, only when it has a model to show. */
async function attached(rec: RecordModel, label: string): Promise<void> {
  if (!(await reread(rec))) return;
  set({ pending: state.pending?.version === label ? null : state.pending });
  const v = byLabel(rec, label);
  if (!v || !hasModel(v)) return;
  if (label === state.version) {
    // The shown version was rebuilt: draw its model, checks and parts again.
    await drawViewer(true);
    redrawPanel();
  } else if (state.follow) {
    announceWhenShown = label;
    show(label);
  } else set({ ready: label });
}

async function onLive(rec: RecordModel, e: ServeEvent): Promise<void> {
  const l = copy.live;
  switch (e.type) {
    case "build.queued":
    case "build.started":
      set({ pending: { version: e.version } });
      announce(l.announceBuild(e.version));
      break;
    case "build.failed":
      set({ pending: null });
      announce(l.failed(e.version, e.reason));
      break;
    case "build.attached":
      await attached(rec, e.version);
      break;
    case "version.saved":
      if (await reread(rec)) announce(l.saved(e.version));
      break;
    case "flow.stage_changed": {
      if (await reread(rec)) announce(l.stage(rec.flow.stages.find((s) => s.id === e.to)?.title ?? e.to));
      break;
    }
    case "release.composed":
      await reread(rec);
      break;
    case "resync":
      if (!(await reread(rec))) break;
      announce(l.resync);
      await drawViewer(true);
      redrawPanel();
      break;
    case "build.finished":
      break;
  }
}

async function boot(): Promise<void> {
  // `?theme=dark` or `?theme=light` opens the page in that theme, as the band's switch would.
  const theme = new URLSearchParams(location.search).get("theme");
  if (theme === "dark" || theme === "light") document.documentElement.dataset.theme = theme;
  bindTermEscape();
  const rec = await loadRecord();
  byId("skip").textContent = copy.skip;
  byId("panel").setAttribute("aria-label", copy.tabs.label);
  const asked = readCompare();
  const askedStart = asked.version ? byLabel(rec, asked.version) : undefined;
  const start = askedStart ?? withModel(rec).at(-1) ?? latestOf(rec);
  if (!start) throw new Error("the record holds no saved version");
  // `?compare=none` or `?compare=0.1.0` from the URL; otherwise the closest earlier version with a model.
  const askedVersion = asked.base ? byLabel(rec, asked.base) : undefined;
  const askedBase =
    askedVersion && rec.versions.indexOf(askedVersion) < rec.versions.indexOf(start) ? askedVersion.version : null;
  const base = asked.noCompare ? null : (askedBase ?? previousModel(rec, start)?.version ?? null);
  Object.assign(state, {
    version: start.version,
    noCompare: !!asked.noCompare,
    base,
    mode: base ? (asked.mode ?? "single") : "single",
    tab: asked.tab ?? "changes",
  });
  onConnection((c) => set({ connection: c }));
  initBand(rec);
  initViewer(rec);
  initTimeline(rec, () => void reread(rec));
  initPanel(rec);
  initLayout();
  await drawViewer(true);
  onModelShown((label) => {
    if (label === announceWhenShown) announce(copy.live.announceRelease(label));
    announceWhenShown = null;
  });
  onEvent((e) => void onLive(rec, e));
  subscribe((_s, patch) => {
    if (patch.follow && state.ready) {
      const r = state.ready;
      set({ ready: null });
      show(r);
    }
  });
  connect();
}

boot().catch((err: unknown) => {
  const message = err instanceof Error ? err.message : String(err);
  fill(
    byId("main"),
    h(
      "div.boot-error",
      {},
      errorState(copy.load.record, message, () => location.reload()),
    ),
  );
});
