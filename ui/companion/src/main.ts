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
import { initPages } from "./pages";
import { initPanel, redrawPanel } from "./panel";
import {
  adoptRecord,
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

/** How many `feed.degraded` or `resync` events have arrived. A read of the record started before the newest of them
 * answers an older state of the feed, so its result is not applied (`reread`). */
let generation = 0;

/** The builds the feed told running or queued, by job, oldest first: a build is over when its own job is. */
const building = new Map<string, string>();
function showBuilding(): void {
  const newest = [...building.values()].at(-1);
  set({ pending: newest ? { version: newest } : null });
}

/** Read the record again, one read at a time, then tell the views it gained or changed a version. The read's result is
 * applied only while no newer `feed.degraded` or `resync` has arrived since it started: a newer read follows it and
 * decides. Resolves true when the record is current. A read that fails (the server is down, or a body breaks its
 * contract) marks the page stale, with no tally shown as current and no Live, and never rejects: the next event reads
 * again. */
let reading: Promise<void> = Promise.resolve();
function reread(rec: RecordModel): Promise<boolean> {
  const read = reading.then(async () => {
    const started = generation;
    let next: RecordModel;
    try {
      next = await refreshRecord();
    } catch (err) {
      if (started === generation) set({ stale: err instanceof Error ? err.message : String(err) });
      return false;
    }
    if (started !== generation) return false;
    const was = byLabel(rec, state.version)?.build?.build_commit ?? null;
    adoptRecord(rec, next);
    // An offer the refreshed record disproves (its build is gone, or the version) is withdrawn with its button.
    const offered = state.ready ? byLabel(rec, state.ready) : null;
    if (state.ready && !(offered && hasModel(offered))) set({ ready: null });
    set({ stale: null, versions: true });
    // The shown version was rebuilt under its own label (a build event, or a retry that read it): its model and its
    // checks are another build's now, so the model loads again and the lists that show status follow it.
    if ((byLabel(rec, state.version)?.build?.build_commit ?? null) !== was) {
      void drawViewer(true);
      redrawPanel();
    }
    return true;
  });
  reading = read.then(() => undefined);
  return read;
}

/** A version the server attached a build to: ready, offered or followed, only when it has a model to show. */
async function attached(rec: RecordModel, label: string): Promise<void> {
  if (!(await reread(rec))) return;
  const v = byLabel(rec, label);
  if (!v || !hasModel(v)) return;
  // The shown version was rebuilt: `reread` drew its model, checks and parts again when its kept build changed.
  if (label === state.version) return;
  if (state.follow) {
    announceWhenShown = label;
    show(label);
  } else set({ ready: label });
}

async function onLive(rec: RecordModel, e: ServeEvent): Promise<void> {
  const l = copy.live;
  if (e.type === "feed.degraded" || e.type === "resync") generation += 1;
  switch (e.type) {
    case "build.queued":
    case "build.started":
      // While the server can't read the project's refs it can't tell the end of a build either: show none running.
      if (state.degraded) break;
      building.delete(e.job);
      building.set(e.job, e.version);
      showBuilding();
      announce(l.announceBuild(e.version));
      break;
    case "build.finished":
      // This job is over; another of the same version may not be. Its attached build follows, or is read from the record.
      building.delete(e.job);
      showBuilding();
      break;
    case "feed.degraded":
      building.clear();
      set({ degraded: true, pending: null });
      if (await reread(rec)) announce(l.announceDegraded);
      break;
    case "build.failed":
      building.delete(e.job);
      showBuilding();
      announce(l.failed(e.version, e.reason));
      break;
    case "build.cancelled":
      // A cancelled job, stopped by jobs.cancel or superseded by a newer version's build, is over: it never attaches.
      building.delete(e.job);
      showBuilding();
      announce(l.cancelled(e.version));
      break;
    case "build.attached":
      await attached(rec, e.version);
      break;
    case "version.saved":
      if (await reread(rec)) announce(l.saved(e.version));
      break;
    case "flow.stage_changed": {
      if (await reread(rec))
        announce(l.stage((rec.flow.ok ? rec.flow.value.stages.find((s) => s.id === e.to)?.title : undefined) ?? e.to));
      break;
    }
    case "release.composed":
      await reread(rec);
      break;
    case "resync":
      if (!(await reread(rec))) break;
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
    page: asked.page ?? null,
  });
  onConnection((c) => set({ connection: c }));
  initBand(rec, () => void reread(rec));
  initViewer(rec);
  initTimeline(rec, () => void reread(rec));
  initPanel(rec);
  initPages(rec, () => void reread(rec));
  initLayout();
  // Listen before the first draw: a direct link to the Parts tab learns which part has no geometry from its first model.
  onModelShown((label) => {
    if (label === announceWhenShown) announce(copy.live.announceRelease(label));
    announceWhenShown = null;
    // The Parts tab says which part has no geometry in the model, or a stand-in, and the Checks and Parts lists group
    // by the marks the model paints: they know once the model shows.
    if (state.tab === "parts" || state.tab === "checks") redrawPanel();
  });
  await drawViewer(true);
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
