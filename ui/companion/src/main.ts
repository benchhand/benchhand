// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Boot: read the record, draw the band, the model, the timeline and the record column, then follow the live
// stream. A released version moves the view when the owner is watching the newest model; otherwise the band
// offers it and the view stays where the owner put it.

import type { Version } from "./adapter/types";
import { initBand } from "./band";
import { copy } from "./copy";
import { announce, bindTermEscape, byId, errorState, fill, h } from "./dom";
import { connect, type LiveEvent, onConnection, onEvent, replayTarget } from "./events";
import { initLayout } from "./layout";
import { initPage } from "./page";
import { initPanel } from "./panel";
import { byLabel, loadRecord, previousModel, type RecordModel, versionOf, withModel } from "./record";
import { readCompare, set, state, subscribe } from "./state";
import { initTimeline, show } from "./timeline";
import { recordUrl } from "./url";
import { drawViewer, initViewer, onModelShown } from "./viewer";

let held: Version[] = [];
const DEBUG = new URLSearchParams(location.search).has("debug");

interface DebugWindow {
  __bhEvents?: unknown[][];
}

/** The released version whose model the page will announce once it shows (viewer.ts `onModelShown`). */
let announceWhenShown: string | null = null;

/** A release adds the version the replay held back. It is ready, offered or followed, only when it has a model the
 * page may load (url.ts); the page says the model shows it only once that model has loaded. */
function release(rec: RecordModel, label: string): void {
  const v = held.find((x) => x.label === label);
  if (v) {
    rec.versions.push(v);
    held = held.filter((x) => x !== v);
    rec.latest = label;
  }
  set({ pending: null, versions: true });
  if (!v) return;
  if (!recordUrl(v.glb)) {
    announce(copy.live.releasedNoModel(label));
    return;
  }
  if (state.follow) {
    announceWhenShown = label;
    show(label);
  } else set({ ready: label });
}

function onLive(rec: RecordModel, e: LiveEvent): void {
  if (DEBUG) {
    const w = window as DebugWindow;
    w.__bhEvents = w.__bhEvents ?? [];
    w.__bhEvents.push([Math.round(performance.now()), e.type, e.data.version ?? "", state.version]);
  }
  const d = e.data;
  const families: Record<string, string> = copy.checks.families;
  const outcomes: Record<string, string> = copy.checks.outcome;
  if (e.type === "build.started" && d.version) {
    set({ pending: { version: d.version, percent: 0 } });
    announce(copy.live.announceBuild(d.version));
  } else if (e.type === "build.progress" && state.pending) {
    set({ pending: { ...state.pending, percent: d.percent ?? 0, step: d.step } });
  } else if (e.type === "glb.released" && d.version) {
    release(rec, d.version);
  } else if (e.type === "job.finished" && d.kind === "check" && d.family && d.version) {
    // An event carries a result word, not the evidence behind it: a failure or an unverified check is said as it is,
    // and anything else only as finished, so no announcement claims a pass the Checks tab wouldn't (status.ts).
    const family = families[d.family] ?? d.family;
    const bad = d.result === "fail" || d.result === "unknown" ? outcomes[d.result] : null;
    announce(bad ? copy.live.checkDone(family, d.version, bad) : copy.live.checkFinished(family, d.version));
  }
}

/** The replay builds a version the record already holds: start from the record as it stood before it. */
async function holdReplayed(rec: RecordModel): Promise<void> {
  const target = await replayTarget();
  if (!target) return;
  const n = versionOf(rec, target).number;
  held = rec.versions.filter((v) => v.number >= n);
  rec.versions = rec.versions.filter((v) => v.number < n);
  rec.latest = rec.versions.at(-1)?.label ?? rec.latest;
}

async function boot(): Promise<void> {
  // `?theme=dark` or `?theme=light` opens the page in that theme, as the band's switch would.
  const theme = new URLSearchParams(location.search).get("theme");
  if (theme === "dark" || theme === "light") document.documentElement.dataset.theme = theme;
  bindTermEscape();
  const rec = await loadRecord();
  byId("skip").textContent = copy.skip;
  byId("panel").setAttribute("aria-label", copy.tabs.label);
  await holdReplayed(rec);
  const start = withModel(rec).at(-1) ?? rec.versions.at(-1);
  if (!start) throw new Error("the record holds no version");
  // `?compare=none` or `?compare=v33` from the URL; otherwise the closest earlier version with a model.
  const asked = readCompare();
  const askedVersion = asked.base ? byLabel(rec, asked.base) : undefined;
  const askedBase = askedVersion && askedVersion.number < start.number ? askedVersion.label : null;
  Object.assign(state, {
    version: start.label,
    noCompare: !!asked.noCompare,
    base: asked.noCompare ? null : (askedBase ?? previousModel(rec, start)?.label ?? null),
  });
  // The band's first frame already says what feeds it: a replay says so from the start.
  onConnection((c) => set({ connection: c }));
  initBand(rec);
  initViewer(rec);
  initTimeline(rec);
  initPanel(rec);
  initPage(rec);
  initLayout();
  await drawViewer(true);
  onModelShown((label) => {
    if (label === announceWhenShown) announce(copy.live.announceRelease(label));
    announceWhenShown = null;
  });
  onEvent((e) => onLive(rec, e));
  subscribe((_s, patch) => {
    if (patch.follow && state.ready) {
      const r = state.ready;
      set({ ready: null });
      show(r);
    }
  });
  await connect();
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
