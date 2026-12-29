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
let reading: Promise<void> = Promise.resolve();
function reread(rec: RecordModel): Promise<void> {
  reading = reading.then(async () => {
    await refreshRecord(rec);
    // An offer the refreshed record disproves (its build is gone, or the version) is withdrawn with its button.
    const offered = state.ready ? byLabel(rec, state.ready) : null;
    if (state.ready && !(offered && hasModel(offered))) set({ ready: null });
    set({ versions: true });
  });
  return reading;
}

/** A version the server attached a build to: ready, offered or followed, only when it has a model to show. */
async function attached(rec: RecordModel, label: string): Promise<void> {
  await reread(rec);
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
      // While the server can't read the project's refs it can't tell the end of a build either: show none running.
      if (state.degraded) break;
      set({ pending: { version: e.version } });
      announce(l.announceBuild(e.version));
      break;
    case "build.finished":
      // The build is over; its attached build, if it is kept, follows, or is read from the record.
      set({ pending: state.pending?.version === e.version ? null : state.pending });
      break;
    case "feed.degraded":
      set({ degraded: true, pending: null });
      await reread(rec);
      announce(l.announceDegraded);
      break;
    case "build.failed":
      set({ pending: null });
      announce(l.failed(e.version, e.reason));
      break;
    case "build.attached":
      await attached(rec, e.version);
      break;
    case "version.saved":
      await reread(rec);
      announce(l.saved(e.version));
      break;
    case "flow.stage_changed": {
      await reread(rec);
      announce(l.stage(rec.flow.stages.find((s) => s.id === e.to)?.title ?? e.to));
      break;
    }
    case "release.composed":
      await reread(rec);
      break;
    case "resync":
      await reread(rec);
      set({ degraded: false });
      announce(l.resync);
      await drawViewer(true);
      redrawPanel();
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
  const start = withModel(rec).at(-1) ?? latestOf(rec);
  if (!start) throw new Error("the record holds no saved version");
  // `?compare=none` or `?compare=0.2.0` from the URL; otherwise the closest earlier version with a model.
  const asked = readCompare();
  const askedVersion = asked.base ? byLabel(rec, asked.base) : undefined;
  const askedBase =
    askedVersion && rec.versions.indexOf(askedVersion) < rec.versions.indexOf(start) ? askedVersion.version : null;
  Object.assign(state, {
    version: start.version,
    noCompare: !!asked.noCompare,
    base: asked.noCompare ? null : (askedBase ?? previousModel(rec, start)?.version ?? null),
  });
  onConnection((c) => set({ connection: c }));
  initBand(rec);
  initViewer(rec);
  initTimeline(rec);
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
