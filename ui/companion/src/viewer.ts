// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The model: the shown version's GLB, drawn by the Stage (stage.ts), with the change from the compared version
// painted on it. Overlay adds the compared version's removed parts; side by side draws both on one camera. No
// comparison shows the version alone, untinted. The open tab decides the paint: Checks paints each part by the worst
// status of its checks, in that status's own colour, and otherwise the compare paints every part by its change:
// added, removed, changed, unchanged or not compared, each in its own colour with a legend that names only the kinds
// on screen. A stand-in (a bought, existing or environment part's geometry) is drawn translucent in every mode.
// Selected parts take the selection colour on every tab unless that is turned off. X-ray draws every part see-through
// (a selected one less so), keeping each part's colour and outline, so inner parts and the fit between parts show. Hidden parts are left out of
// every pane and its labels. Part labels (labels.ts) name the compare's changed parts, and with no compare, or on
// Checks, every part shown; a click on one selects and frames its part.

import * as THREE from "three";
import { getParts, modelUrl } from "./adapter/api";
import type { CheckResult, ServePartRow, ServeVersion } from "./adapter/contract";
import { copy } from "./copy";
import { byId, emptyState, errorState, fill, h, icon, iconButton, keepFocus } from "./dom";
import { cameraMoving, clearLabels, type LabelPart, placeLabels, setLabels } from "./labels";
import { drawPartsFold, initPartsFold, partsFoldToggle } from "./partsfold";
import { bindPicking } from "./pick";
import {
  byLabel,
  changesBetween,
  type CompareKind,
  hasModel,
  keptChecks,
  numberOf,
  nearestModel,
  type PartChange,
  type RecordModel,
  type ResultMark,
  type ResultMarks,
  resultMarks,
  versionOf,
} from "./record";
import { isHidden, isSelected, picked, set, state, subscribe } from "./state";
import { show } from "./timeline";
import { type Look, loadScene, type PaintSpec, partOf, STAND_IN_ROLES, Stage, type View } from "./stage";

let stage: Stage | null = null;
let rec: RecordModel | null = null;
let changes = new Map<string, PartChange>(); // PN -> the change
let same = new Set<string>(); // PNs the compare judged unchanged
let checksNow: readonly CheckResult[] = []; // the shown version's check results
/** The check results and part titles of the build the compare pane shows side by side, or null when none was read:
 * that pane is then painted by no check. */
type BaseChecks = { results: readonly CheckResult[]; titles: Map<string, string> } | null;
let checksBase: BaseChecks = null;
/** Each pane's marks at the last paint, each from the build that pane shows. */
let viewMarks: ResultMarks[] = [];
/** The legend kinds the last paint drew, over every pane. */
let drawnKinds = new Set<string>();
/** Parts the framing leaves out. The record names none yet: the roles of a GLB's parts (M6.3a) will. */
const reference: Set<string> = new Set();
let titles = new Map<string, string>(); // PN -> title, from the shown version's parts, in the record's order
let loadedKey = "";
/** The newest draw. A draw that resumes after a newer one started leaves the viewer to it. */
let drawn = 0;
let lastSide = false;
let labelled = false;
/** The version whose model has loaded and shows, or null while none does: a part's geometry is known only then. */
let shownModel: string | null = null;
/** The kept build whose model shows, read off the record when its load began: a rebuild under the same label is
 * another model. */
let shownBuild: string | null = null;
let prevSelected: string[] = [];
let fromViewer = false;
const model = (): RecordModel => {
  if (!rec) throw new Error("the viewer is not initialised");
  return rec;
};
const host = () => byId("viewer");

const shownListeners = new Set<(label: string) => void>();
/** Call `fn` with a version's label each time its model has loaded and shows. A load that fails, or that a newer draw
 * supersedes, calls nothing. */
export function onModelShown(fn: (label: string) => void): () => boolean {
  shownListeners.add(fn);
  return () => shownListeners.delete(fn);
}

const cssVar = (name: string): string => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const paintColours = () => ({
  changed: cssVar("--color-changed"),
  added: cssVar("--color-added"),
  removed: cssVar("--color-removed"),
  same: cssVar("--color-same"),
  uncompared: cssVar("--color-ghost"),
  ghost: cssVar("--color-ghost"),
  select: cssVar("--color-select"),
  standIn: cssVar("--color-stand-in"),
  fail: cssVar("--color-fail"),
  unknown: cssVar("--color-unverified"),
  warn: cssVar("--color-warn"),
  pass: cssVar("--color-pass"),
});
type Colours = ReturnType<typeof paintColours>;

/** What the compare says of a part: its change, `same` when the compare judged it unchanged, `uncompared` when it
 * could not judge it. Null with no compare. */
function compareKind(pn: string): CompareKind | null {
  if (!state.base) return null;
  // Only a part the compare judged unchanged reads as the same: one it gave no answer for, or no row, is not compared.
  return changes.get(pn)?.change ?? (same.has(pn) ? "same" : "uncompared");
}

/** The opacity every part is drawn at in x-ray: low enough to see the parts behind it, high enough to keep its own
 * colour and outline. A selected part keeps more of it, so it stands out from the rest. */
const XRAY_OPACITY = 0.22;
const XRAY_SELECTED_OPACITY = 0.7;
/** A paint in x-ray: the part's own paint, at most as opaque as x-ray allows. */
const seeThrough = (spec: PaintSpec | null | undefined): PaintSpec => ({
  ...spec,
  opacity: Math.min(spec?.opacity ?? 1, XRAY_OPACITY),
});

/** The opacity a stand-in is drawn at: see-through, so it reads as a shape standing in for a part, never as one. */
const STAND_IN_OPACITY = 0.55;
/** Whether a part's geometry in a view (by default the shown version's) is a stand-in, by that view's own roles. */
const isStandIn = (pn: string, view: View | undefined = stage?.views.at(-1)): boolean =>
  STAND_IN_ROLES.has(view?.roles.get(pn) ?? "");

const NO_MARKS: ResultMarks = { marks: new Map(), unplaced: 0 };
/** A pane's check marks, from the build it shows: the compare pane of side by side takes the compared build's own
 * results, or none. While the record can't be read again no pane takes any, as the Checks tab shows no tally. */
function marksOf(v: View, index: number, side: boolean): ResultMarks {
  if (state.stale) return NO_MARKS;
  if (side && index === 0)
    return checksBase ? resultMarks(checksBase.results, new Set(checksBase.titles.keys()), v.occurrences) : NO_MARKS;
  return resultMarks(checksNow, new Set(titles.keys()), v.occurrences);
}

/** What a part is painted as, for `data-paint` and the legend: its check mark on Checks, else its compare kind, else
 * `standIn` or nothing. */
function paintKind(pn: string, v: View, marks: Map<string, ResultMark>): ResultMark | CompareKind | "standIn" | null {
  if (state.tab === "checks") return marks.get(pn) ?? null;
  return compareKind(pn) ?? (isStandIn(pn, v) ? "standIn" : null);
}

/** A part's paint from the open tab and the compare alone, whatever the selection. */
function ownPaint(viewIndex: number, side: boolean, c: Colours, v: View, marks: Map<string, ResultMark>): Look {
  return (pn) => {
    if (reference.has(pn)) return { color: c.ghost, opacity: 0.25 };
    const see = isStandIn(pn, v) ? STAND_IN_OPACITY : 1;
    if (state.tab === "checks") {
      const mark = marks.get(pn);
      return mark ? { color: c[mark], opacity: see } : { dim: c.ghost, opacity: see };
    }
    const kind = compareKind(pn);
    if (!kind) return see < 1 ? { color: c.standIn, opacity: see } : null;
    if (side && viewIndex === 0 && kind === "added") return { color: c.ghost, opacity: 0.2 };
    if (kind === "uncompared") return { color: c.uncompared, opacity: 0.45 * see };
    return { color: c[kind], opacity: (kind === "removed" ? 0.5 : 1) * see };
  };
}

/** The paint for one part, in one view (0 is the compared version in side by side). A selected stand-in keeps its
 * see-through look. */
function look(viewIndex: number, side: boolean, v: View, marks: Map<string, ResultMark>): Look {
  const c = paintColours();
  const own = ownPaint(viewIndex, side, c, v, marks);
  const marking = state.selectColour && state.selected.length > 0;
  return (pn): PaintSpec | null | undefined => {
    if (isHidden(pn)) return { visible: false };
    if (marking && isSelected(pn))
      return {
        color: c.select,
        emissive: c.select,
        glow: 0.3,
        ...(state.xray ? { opacity: XRAY_SELECTED_OPACITY } : isStandIn(pn, v) ? { opacity: STAND_IN_OPACITY } : {}),
      };
    const paint = own(pn);
    const spec = marking && !paint ? { color: c.ghost, opacity: 0.35 } : paint;
    return state.xray ? seeThrough(spec) : spec;
  };
}

/** The parts that get a label: with a compare and off Checks, the parts it changed; otherwise every part, by title. */
function labelParts(views: View[]): LabelPart[] {
  const note = (pn: string) => (isStandIn(pn) ? { note: copy.fold.standIn } : {});
  if (state.base && state.tab !== "checks") return [...changes.values()].map((p) => ({ ...p, ...note(p.pn) }));
  const pns = new Set(views.flatMap((v) => [...v.parts.keys()]));
  return [...pns]
    .filter((pn) => !reference.has(pn))
    .map((pn) => ({
      pn,
      change: "same",
      title: titles.get(pn) ?? "",
      ...note(pn),
    }));
}

/** Select a part from its label and frame it: the label says which part, the camera goes to it. A plain click
 * always leaves that part selected, however often it is clicked; Shift, Cmd or Ctrl adds it or takes it out. */
function pickFromLabel(pn: string, add: boolean): void {
  if (!add || !isSelected(pn)) stage?.frame(pn);
  fromViewer = true;
  set({ selected: add ? picked(pn, true) : [pn] });
  fromViewer = false;
}

/** Build or drop the part labels. */
function refreshLabels(): void {
  const views = stage?.views ?? [];
  const ready = views.length > 0 && views.every((v) => v.root);
  const parts = ready && state.labels ? labelParts(views) : [];
  labelled = parts.length > 0;
  if (labelled) setLabels(views, parts, state.mode === "side" && views.length > 1, pickFromLabel);
  else clearLabels();
}

/** The lights for the theme: on the dark viewer the model gets a brighter key and fill and a rim light from
 * behind, so its mid-tone holds at least 3:1 against the background. */
const LIGHTS = { light: { hemi: 2.2, key: 1.6, rim: 0 }, dark: { hemi: 3.6, key: 3.0, rim: 1.4 } };
function applyLights(view: { scene: THREE.Scene }): void {
  const theme = document.documentElement.dataset.theme;
  const dark = theme === "dark" || (theme !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
  const lights = LIGHTS[dark ? "dark" : "light"];
  let rim = view.scene.getObjectByName("rim") as THREE.DirectionalLight | undefined;
  if (!rim) {
    rim = new THREE.DirectionalLight(0xffffff, 0);
    rim.name = "rim";
    rim.position.set(-1.2, 0.8, -1.6);
    view.scene.add(rim);
  }
  for (const o of view.scene.children) {
    if (o instanceof THREE.HemisphereLight) o.intensity = lights.hemi;
    else if (o instanceof THREE.DirectionalLight && o !== rim) o.intensity = lights.key;
  }
  rim.intensity = lights.rim;
}

/** The legend kind whose colour a part is drawn in: `selected` for the selection colour, `own` for the GLB's own
 * paint, and `other` for a colour no legend entry names, which would be a bug. */
function paintedAs(kind: keyof Colours | null, spec: PaintSpec | null | undefined, c: Colours): string {
  if (!spec?.color) return "own";
  if (spec.color === c.select) return "selected";
  return kind && spec.color === c[kind] ? kind : "other";
}

/** Paint one view, and say in its canvas's `data-tinted` which parts the compare tints there, as `PN:change`, so the
 * paint can be read without reading pixels. A part the selection or a hidden flag overrides is not listed. */
function paintView(v: View, index: number, side: boolean): void {
  const c = paintColours();
  const marks = marksOf(v, index, side);
  viewMarks[index] = marks;
  const paint = look(index, side, v, marks.marks);
  const tinted: string[] = [];
  const painted: string[] = [];
  const opacity: string[] = [];
  v.paint((pn) => {
    const spec = paint(pn);
    const kind = changes.get(pn)?.change;
    if (kind && state.base && state.tab !== "checks" && spec?.color === c[kind]) tinted.push(`${pn}:${kind}`);
    if (spec?.visible !== false) {
      opacity.push(`${pn}:${spec?.opacity ?? 1}`);
      const as = paintedAs(paintKind(pn, v, marks.marks), spec, c);
      painted.push(`${pn}:${as}`);
      drawnKinds.add(as);
    }
    return spec;
  });
  v.renderer.domElement.dataset.tinted = tinted.sort().join(" ");
  // Every shown part with the colour it is drawn in, named by the legend's kind, so the paint and the legend can be
  // compared without reading pixels.
  v.renderer.domElement.dataset.paint = painted.sort().join(" ");
  // Every shown part with the opacity it is drawn at, and whether x-ray is on, so the see-through can be read without
  // reading pixels.
  v.renderer.domElement.dataset.opacity = opacity.sort().join(" ");
  v.renderer.domElement.dataset.xray = state.xray ? "on" : "off";
}

function repaint(): void {
  const views = stage?.views ?? [];
  const side = state.mode === "side" && views.length > 1;
  for (const v of views) applyLights(v);
  drawnKinds = new Set();
  viewMarks = [];
  for (const [i, v] of views.entries()) paintView(v, i, side);
  drawLegend();
  refreshLabels();
  drawViewControls();
  drawPartsFold();
}

function drawLegend(): void {
  const el = document.getElementById("legend");
  if (!el) return;
  const swatch = (kind: string, words: string) =>
    h(`span.swatch.swatch-${kind}`, {}, h("span.chip", { "aria-hidden": "true" }), words);
  const p = copy.viewer.paint;
  // The legend names the colours the last paint drew on the shown parts, in every pane, and no other.
  const kinds = drawnKinds;
  const order = ["fail", "unknown", "warn", "pass", "changed", "added", "removed", "same", "uncompared"] as const;
  const items: HTMLElement[] = order.filter((k) => kinds.has(k)).map((k) => swatch(k, p[k]));
  // A stand-in takes its own colour only where nothing else paints it; elsewhere its label and the parts list say so.
  if (kinds.has("standIn")) items.push(swatch("stand-in", p.standIn));
  if (kinds.has("selected")) items.unshift(swatch("select", p.select));
  fill(el, [...items, ...checksNotes()]);
}

/** On Checks, why a part the colours leave out has none: the record couldn't be read again, a result names no part, or
 * the compared build's checks weren't read. */
function checksNotes(): HTMLElement[] {
  if (state.tab !== "checks") return [];
  const p = copy.viewer.paint;
  const note = (words: string) => h("span.legend-note", {}, words);
  if (state.stale) return [note(p.withheld)];
  const out: HTMLElement[] = [];
  const unplaced = Math.max(0, ...viewMarks.map((m) => m.unplaced));
  if (unplaced) out.push(note(p.unplaced(unplaced)));
  if (state.mode === "side" && viewMarks.length > 1 && !checksBase) out.push(note(p.noBaseChecks));
  return out;
}

function cameraPad() {
  const cam = (name: string, label: string, fn: (s: Stage) => void) =>
    iconButton(name, label, {
      "data-key": `cam:${name}`,
      onClick: () => {
        if (stage) fn(stage);
      },
    });
  const v = copy.viewer;
  return h(
    "details.camera",
    {},
    h("summary.btn.btn-icon", { "aria-label": v.camera, title: v.camera }, icon("move-3d")),
    h(
      "div.camera-pad",
      { role: "group", "aria-label": v.camera },
      h("span.pad-label", { "aria-hidden": "true" }, v.padRows.turn),
      cam("chevron-left", v.orbit.left, (s) => s.orbit(-1, 0)),
      cam("chevron-right", v.orbit.right, (s) => s.orbit(1, 0)),
      cam("chevron-up", v.orbit.up, (s) => s.orbit(0, 1)),
      cam("chevron-down", v.orbit.down, (s) => s.orbit(0, -1)),
      h("span.pad-label", { "aria-hidden": "true" }, v.padRows.pan),
      cam("move-left", v.pan.left, (s) => s.pan(-1, 0)),
      cam("move-right", v.pan.right, (s) => s.pan(1, 0)),
      cam("move-up", v.pan.up, (s) => s.pan(0, 1)),
      cam("move-down", v.pan.down, (s) => s.pan(0, -1)),
      h("span.pad-label", { "aria-hidden": "true" }, v.padRows.zoom),
      cam("zoom-in", v.zoomIn, (s) => s.zoom(1)),
      cam("zoom-out", v.zoomOut, (s) => s.zoom(-1)),
    ),
  );
}

function modeControl(hasBase: boolean) {
  const m = copy.viewer.modes;
  const opt = (value: "single" | "overlay" | "side", name: string) =>
    h(
      "button.seg",
      {
        type: "button",
        "data-key": `mode:${value}`,
        "aria-pressed": String(state.mode === value || (!hasBase && value === "single")),
        disabled: !hasBase && value !== "single",
        onClick: () => set({ mode: value }),
      },
      icon(name),
      h("span", {}, m[value]),
    );
  return h(
    "div.segmented",
    { role: "group", "aria-label": m.label },
    opt("single", "box"),
    opt("overlay", "layers-2"),
    opt("side", "columns-2"),
  );
}

/** Part labels on or off: a labelled, pressed toggle with the L shortcut, remembered in localStorage. */
function labelsToggle() {
  return h(
    "button.btn.view-toggle",
    {
      type: "button",
      id: "labels-toggle",
      "data-key": "labels",
      "aria-pressed": String(state.labels),
      "aria-keyshortcuts": "L",
      title: copy.viewer.labelsTip,
      onClick: () => set({ labels: !state.labels }),
    },
    icon("tag"),
    h("span", {}, copy.viewer.labelsShort),
  );
}
/** X-ray on or off, remembered in localStorage: every part see-through, so inner parts and fits show. */
function xrayToggle() {
  return h(
    "button.btn.view-toggle",
    {
      type: "button",
      id: "xray-toggle",
      "data-key": "xray",
      "aria-pressed": String(state.xray),
      title: copy.viewer.xrayTip,
      onClick: () => set({ xray: !state.xray }),
    },
    icon("scan"),
    h("span", {}, copy.viewer.xray),
  );
}
/** The selection colour on or off, remembered in localStorage. Off, a selection shows in the panel only. */
function selectToggle() {
  return h(
    "button.btn.view-toggle",
    {
      type: "button",
      id: "select-toggle",
      "data-key": "select-colour",
      "aria-pressed": String(state.selectColour),
      title: copy.viewer.selectColourTip,
      onClick: () => set({ selectColour: !state.selectColour }),
    },
    icon("highlighter"),
    h("span", {}, copy.viewer.selectShort),
  );
}
/** The viewer full screen, with the F shortcut; Escape leaves it. Labels and view controls come along. */
function fullToggle() {
  const on = !!document.fullscreenElement;
  const words = on ? copy.viewer.fullOff : copy.viewer.fullOn;
  return h(
    "button.btn.btn-icon",
    {
      type: "button",
      id: "full-toggle",
      "data-key": "full",
      "aria-pressed": String(on),
      "aria-keyshortcuts": "F",
      "aria-label": copy.viewer.full,
      title: words,
      onClick: toggleFull,
    },
    icon(on ? "minimize" : "maximize"),
  );
}
function toggleFull(): void {
  const col = document.querySelector<HTMLElement>(".viewer-col");
  if (document.fullscreenElement) void document.exitFullscreen();
  else col?.requestFullscreen?.().catch(() => {});
}
function syncFull(): void {
  const b = document.getElementById("full-toggle");
  if (!b) return;
  const on = !!document.fullscreenElement;
  b.setAttribute("aria-pressed", String(on));
  b.title = on ? copy.viewer.fullOff : copy.viewer.fullOn;
  fill(b, icon(on ? "minimize" : "maximize"));
  for (const v of stage?.views ?? []) v.resize();
}
/** "N hidden" with Show all, while any part is hidden. */
function hiddenNote(): HTMLElement[] {
  if (!state.hidden.length) return [];
  return [
    h("span.hidden-count", {}, icon("eye-off"), copy.viewer.hiddenCount(state.hidden.length)),
    h(
      "button.btn",
      { type: "button", "data-key": "show-all", title: copy.viewer.showAllTip, onClick: () => set({ hidden: [] }) },
      copy.viewer.showAll,
    ),
  ];
}
function drawViewControls(): void {
  const labels = document.getElementById("labels-toggle") as HTMLButtonElement | null;
  if (labels) {
    labels.setAttribute("aria-pressed", String(state.labels));
  }
  document.getElementById("select-toggle")?.setAttribute("aria-pressed", String(state.selectColour));
  document.getElementById("xray-toggle")?.setAttribute("aria-pressed", String(state.xray));
  const note = document.getElementById("hidden-note");
  if (note) keepFocus(note, () => fill(note, hiddenNote()));
}

function baseSelect(cur: ServeVersion) {
  const options = model()
    .versions.filter((v) => numberOf(model(), v) < numberOf(model(), cur))
    .reverse();
  if (!options.length) return null;
  return h(
    "label.field",
    {},
    h("span.field-label", {}, copy.viewer.base),
    h(
      "select.select",
      {
        id: "base-select",
        onChange: (e) => {
          const value = (e.target as HTMLSelectElement).value;
          if (value === "none") set({ base: null, noCompare: true, mode: "single" });
          else set({ base: value, noCompare: false });
        },
      },
      h("option", { value: "none", selected: state.base ? null : true }, copy.viewer.noCompare),
      options.map((v) =>
        h("option", { value: v.version, selected: v.version === state.base ? true : null }, v.version),
      ),
    ),
  );
}

/** The compared version, and the version whose model stands in for it when it has none. */
function compareTarget(): { want: ServeVersion | null; model: ServeVersion | null } {
  const want = state.base ? (byLabel(model(), state.base) ?? null) : null;
  if (!want) return { want: null, model: null };
  return { want, model: hasModel(want) ? want : nearestModel(model(), want) };
}

function viewerTitle(cur: ServeVersion, want: ServeVersion | null, withModel: ServeVersion | null) {
  let note: string | null = null;
  if (want) {
    note = copy.viewer.comparedWith(want.version);
    if (withModel && withModel !== want) note += ` (${copy.viewer.nearestModel(withModel.version)})`;
  }
  return h(
    "h2.viewer-title",
    { id: "viewer-title" },
    h("span.v", {}, copy.viewer.title(cur.version)),
    note ? h("span.muted", {}, ` ${note}`) : null,
  );
}

function noModel(cur: ServeVersion) {
  const nearest = nearestModel(model(), cur);
  if (!nearest) return h("div.views.no-model", {}, emptyState(copy.viewer.noModel(cur.version)));
  return h(
    "div.views.no-model",
    {},
    emptyState(
      copy.viewer.noModel(cur.version),
      copy.viewer.noModelHint(nearest.version),
      h(
        "button.btn",
        { type: "button", onClick: () => show(nearest.version) },
        copy.viewer.noModelNext(nearest.version),
      ),
    ),
  );
}

function stageBody(cur: ServeVersion) {
  const built = hasModel(cur);
  const views = built
    ? h("div.views", { id: "views", "aria-busy": "true" }, h("p.loading", {}, copy.viewer.loading(cur.version)))
    : noModel(cur);
  const tools = built
    ? h(
        "div.viewer-tools",
        {},
        partsFoldToggle(),
        iconButton("scan-search", copy.viewer.fit, { "data-key": "fit", onClick: () => stage?.fit(true, reference) }),
        cameraPad(),
        fullToggle(),
      )
    : null;
  return h(
    "div.stage",
    {},
    views,
    h("div.callouts", { id: "callouts", role: "group", "aria-label": copy.viewer.labels }),
    built ? h("div.parts-fold-host", { id: "parts-fold-host" }) : null,
    tools,
    h("div.legend", { id: "legend", "aria-label": copy.viewer.legend }),
  );
}

function dropViews(): void {
  if (!stage) return;
  for (const v of stage.views) v.dispose();
  stage.views = [];
}

/** What the shown model holds of a part: whether it draws any geometry of it, and whether that is a stand-in. Null
 * while the shown version's model hasn't loaded, so nothing says a part has no geometry before the model is read. */
export function modelGeometry(pn: string): { drawn: boolean; standIn: boolean } | null {
  if (!shownModel || shownModel !== state.version) return null;
  const view = stage?.views.at(-1);
  return { drawn: !!view?.parts.get(pn)?.length, standIn: isStandIn(pn, view) };
}

/** The instance paths of the parts the shown model draws (instance path -> PN), for the lists that place a pair's
 * results on its parts: only while the model of `v`'s own kept build shows, whatever its paint read, else null. */
export function shownOccurrences(v: ServeVersion): ReadonlyMap<string, string> | null {
  const view = stage?.views.at(-1);
  if (!view || shownModel !== v.version || !v.build || shownBuild !== v.build.build_commit) return null;
  return view.occurrences;
}

/** What the model paints from: the compare's changes, the shown version's part titles and its check results. */
interface PaintData {
  changes: Map<string, PartChange>;
  same: Set<string>;
  titles: Map<string, string>;
  checks: readonly CheckResult[];
  base: BaseChecks;
}
const noPaint = (): PaintData => ({ changes: new Map(), same: new Set(), titles: new Map(), checks: [], base: null });

/** The check results and part titles of the build the compare pane shows, or null when they can't be read: that
 * pane then shows no check, and the rest of the viewer still paints. */
async function baseChecks(v: ServeVersion): Promise<BaseChecks> {
  try {
    const [results, parts] = await Promise.all([keptChecks(v), getParts(v.version)]);
    return { results, titles: new Map(parts.parts.map((p: ServePartRow) => [p.pn, p.title])) };
  } catch {
    return null;
  }
}

/** Read what the model paints from, and give it back: nothing is published here, so a read that a newer draw
 * supersedes leaves the viewer as it was. A compare that didn't load leaves the model unpainted and says so in the
 * viewer (the draw's error state). */
async function readPaint(
  cur: ServeVersion,
  want: ServeVersion | null,
  sideBase: ServeVersion | null,
): Promise<PaintData> {
  const [changed, parts, checks, base] = await Promise.all([
    want ? changesBetween(model(), want, cur) : null,
    getParts(cur.version),
    hasModel(cur) ? keptChecks(cur) : null,
    sideBase ? baseChecks(sideBase) : null,
  ]);
  const titles = new Map(parts.parts.map((p: ServePartRow) => [p.pn, p.title]));
  return {
    changes: new Map((changed?.parts ?? []).map((p) => [p.pn, p])),
    same: new Set(changed?.same ?? []),
    titles,
    checks: checks ?? [],
    base,
  };
}

/** Draw the viewer for the shown version and its compare. GL views rebuild only when one of those changes. */
export async function drawViewer(force = false): Promise<void> {
  const cur = versionOf(model(), state.version);
  const { want, model: withModel } = compareTarget();
  const mode = want ? state.mode : "single";
  const key = `${cur.version}|${want?.version}|${mode}`;
  if (key === loadedKey && !force) {
    repaint();
    return;
  }
  loadedKey = key;
  shownModel = null;
  shownBuild = null;
  drawn += 1;
  const gen = drawn;
  let paintFailure: string | null = null;
  let data: PaintData;
  const sideBase = mode === "side" && withModel && hasModel(cur) ? withModel : null;
  try {
    data = await readPaint(cur, want, sideBase);
  } catch (err) {
    paintFailure = err instanceof Error ? err.message : String(err);
    data = noPaint();
  }
  // Only the newest draw publishes what it read, on failure as on success: a superseded one never paints the model.
  if (gen !== drawn) return;
  ({ changes, same, titles, checks: checksNow, base: checksBase } = data);
  clearLabels();
  const built = hasModel(cur);
  keepFocus(host(), () =>
    fill(
      host(),
      h(
        "div.viewer-bar",
        {},
        viewerTitle(cur, want, withModel),
        h(
          "div.viewer-controls",
          {},
          baseSelect(cur),
          modeControl(!!withModel && built),
          built
            ? [labelsToggle(), selectToggle(), xrayToggle(), h("span.hidden-note", { id: "hidden-note" }, hiddenNote())]
            : null,
        ),
      ),
      paintFailure ? errorState(copy.viewer.paintError(cur.version), paintFailure, () => void drawViewer(true)) : null,
      stageBody(cur),
    ),
  );
  if (!built) {
    dropViews();
    return;
  }
  const usable = withModel && built ? withModel : null;
  try {
    await loadViews(gen, cur, mode === "side" ? usable : null, mode === "overlay" ? usable : null);
    if (gen !== drawn) return;
    document.getElementById("views")?.removeAttribute("aria-busy");
    shownModel = cur.version;
    shownBuild = cur.build?.build_commit ?? null;
    drawPartsFold();
    for (const fn of shownListeners) fn(cur.version);
  } catch (err) {
    if (gen !== drawn) return;
    fill(
      byId("views"),
      errorState(
        copy.viewer.error(cur.version),
        err instanceof Error ? err.message : String(err),
        () => void drawViewer(true),
      ),
    );
  }
}

async function loadViews(
  gen: number,
  cur: ServeVersion,
  sideBase: ServeVersion | null,
  overlayBase: ServeVersion | null,
): Promise<void> {
  const views = byId("views");
  if (!stage) {
    stage = new Stage(views);
    stage.skip = reference;
    // Picking listens on the viewer itself, which outlives every #views a draw builds, and finds the view from the
    // canvas under the pointer: a rebuilt model picks as the first one did.
    bindPicking(host(), {
      stage,
      reference,
      // A part picked on the model is already in view: the camera stays where the owner put it.
      select: (selected) => {
        fromViewer = true;
        set({ selected });
        fromViewer = false;
      },
    });
  }
  const current = stage;
  current.host = views;
  views.classList.toggle("side", !!sideBase);
  current.setViews(sideBase ? [sideBase.version, cur.version] : [cur.version]);
  // The labels hold their sides while the camera moves, and settle once it stops.
  for (const c of current.allControls) {
    c.addEventListener("start", () => cameraMoving(true));
    c.addEventListener("end", () => cameraMoving(false));
  }
  for (const [i, v] of current.views.entries()) {
    const name = sideBase && i === 0 ? sideBase.version : cur.version;
    v.renderer.domElement.setAttribute("aria-label", copy.viewer.canvas(name) + copy.viewer.keys);
  }
  const urls = sideBase ? [modelUrl(sideBase.version), modelUrl(cur.version)] : [modelUrl(cur.version)];
  await Promise.all(
    current.views.map((v, i) => {
      const url = urls[i];
      return url ? v.load(url) : Promise.resolve(null);
    }),
  );
  if (gen !== drawn) return;
  if (overlayBase) await overlayRemoved(current, overlayBase);
  if (gen !== drawn) return;
  // Frame the product's own parts once; a later load keeps the camera (the hot-swap rule).
  const sideBySide = sideBase !== null;
  current.fit(sideBySide !== lastSide, reference);
  lastSide = sideBySide;
  repaint();
}

async function overlayRemoved(on: Stage, base: ServeVersion): Promise<void> {
  const view = on.views[0];
  if (!view) return;
  const root = await loadScene(modelUrl(base.version));
  root.updateMatrixWorld(true);
  // Each removed part's own node comes across whole, with its world transform and its part number's name, so it sits
  // where it was, a click on it finds its part, and its label frames it there.
  const keep: THREE.Object3D[] = [];
  root.traverse((o) => {
    const pn = partOf(o);
    if (pn && changes.get(pn)?.change === "removed" && partOf(o.parent) !== pn) keep.push(o);
  });
  for (const node of keep) {
    view.scene.attach(node);
    node.traverse((o) => {
      const pn = partOf(o);
      if (!pn) return;
      // A removed part is drawn as its faces, see-through, without its edge lines.
      if (o instanceof THREE.Line || o instanceof THREE.Points) o.visible = false;
      else if (o instanceof THREE.Mesh) {
        o.userData.pn = pn;
        o.userData.base = o.material;
        view.parts.set(pn, [...(view.parts.get(pn) ?? []), o]);
      }
    });
  }
}

/** F takes the model full screen only from the model's own view (its bar and canvas). A control elsewhere in the
 * column, such as the timeline's Try again, would show a notice alone over the record; a hidden model holds no focus. */
function fullKeyApplies(target: Element | null): boolean {
  const view = document.getElementById("viewer");
  return view !== null && target !== null && view.contains(target);
}

/** L turns the labels on and off and F the full screen, unless focus is in a field that takes typing. */
function labelsKey(e: KeyboardEvent): void {
  const k = e.key.toLowerCase();
  if ((k !== "l" && k !== "f") || e.ctrlKey || e.metaKey || e.altKey) return;
  const target = e.target instanceof Element ? e.target : null;
  if (target?.closest("input, select, textarea, [contenteditable], .parts-fold")) return;
  // Single-key shortcuts work only while focus is in the viewer column, so typing elsewhere never sets them off.
  if (!target?.closest(".viewer-col")) return;
  if (k === "f") {
    if (!fullKeyApplies(target)) return;
    e.preventDefault();
    toggleFull();
    return;
  }
  e.preventDefault();
  set({ labels: !state.labels });
}

/** Escape clears the selection, unless it is closing something smaller first. */
function clearKey(e: KeyboardEvent): void {
  if (e.key !== "Escape" || e.defaultPrevented || !state.selected.length) return;
  if (document.querySelector(".term.open")) return;
  if (e.target instanceof Element && e.target.closest("select, input:not([type=checkbox]), textarea, details[open]"))
    return;
  set({ selected: [] });
}

export function initViewer(record: RecordModel): void {
  rec = record;
  initPartsFold({ parts: () => [...titles].map(([pn, title]) => ({ pn, title })), geometry: modelGeometry });
  const loop = () => {
    if (labelled && stage) placeLabels(stage.camera);
    requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);
  subscribe((_s, patch) => {
    if ("version" in patch || "base" in patch || "mode" in patch) {
      void drawViewer();
    } else if (["tab", "selected", "labels", "hidden", "selectColour", "xray", "stale"].some((k) => k in patch)) {
      const added = patch.selected?.find((pn) => !prevSelected.includes(pn));
      if (added && !isHidden(added) && !fromViewer) stage?.focus(added);
      repaint();
    }
    prevSelected = state.selected;
  });
  document.addEventListener("keydown", labelsKey);
  document.addEventListener("fullscreenchange", syncFull);
  document.addEventListener("keydown", clearKey);
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", repaint);
  document.addEventListener("bh:theme", repaint);
}
