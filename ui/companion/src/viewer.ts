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
// (a selected one less so), keeping each part's colour and outline, so inner parts and the fit between parts show. Shade
// by (shade.ts) colours the surfaces by status, change or kind, with a legend that counts each; the status cue stays in
// every mode. The model draws the detailed render unless the owner turns the fast preview on. Hidden parts are left out
// of every pane and its labels. Part labels (labels.ts) name the compare's changed parts, and with no compare, or on
// Checks, every part shown; a click on one selects and frames its part.

import * as THREE from "three";
import { getParts, modelUrl } from "./adapter/api";
import type { CheckResult, ServePartRow, ServeVersion } from "./adapter/contract";
import { copy } from "./copy";
import { byId, emptyState, errorState, fill, h, icon, iconButton, keepFocus, status } from "./dom";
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
import { CATEGORIES, categoryOf, countsOf, type PartFacts, type ShadeCategory } from "./shade";
import { isHidden, isSelected, picked, SHADES, set, state, subscribe } from "./state";
import { STATUS_KIND } from "./status";
import { show } from "./timeline";
import {
  dress,
  type Look,
  loadScene,
  occurrenceOf,
  type MadeOfPart,
  type Drawn,
  type PaintSpec,
  type PartMesh,
  partOf,
  STAND_IN_ROLES,
  Stage,
  type View,
} from "./stage";

let stage: Stage | null = null;
let rec: RecordModel | null = null;
let changes = new Map<string, PartChange>(); // PN -> the change
let same = new Set<string>(); // PNs the compare judged unchanged
/** The shown version's check results, or null when they weren't read: its parts then have no known result. */
let checksNow: readonly CheckResult[] | null = null;
/** The check results and part titles of the build whose model stands for the compared version (side by side's
 * first pane, and the overlay's removed parts), or null when none was read: those parts then have no known result. */
type BaseChecks = { results: readonly CheckResult[]; titles: Map<string, string> } | null;
let checksBase: BaseChecks = null;
/** Where a piece of geometry comes from: the version whose model drew it, that build's check marks (null while they
 * can't be read) and whether it is the compared or shown version's own model, which the compare describes. A model
 * that stands in for an unbuilt version is not. */
interface Source {
  version: string;
  marks: ResultMarks | null;
  own: boolean;
}
/** Each pane's sources at the last paint: its own model's, and in overlay the compared model's, whose removed parts
 * it borrows. */
interface PaneSource {
  main: Source;
  borrowed: Source | null;
}
let paneSources: PaneSource[] = [];
/** The parts the overlay draws from the compared version's model (its removed parts), and that model's instance
 * paths (instance path -> PN), which place its pair results. */
let borrowed = new Set<string>();
let borrowedOccurrences: ReadonlyMap<string, string> = new Map();
/** The legend kinds the last paint drew, over every pane. */
let drawnKinds = new Set<string>();
/** Parts the framing leaves out. The record names none yet: the roles of a GLB's parts (M6.3a) will. */
const reference: Set<string> = new Set();
let titles = new Map<string, string>(); // PN -> title, from the shown version's parts, in the record's order
/** What each part is made of, by part number: the shown version's rows, and the compared version's. A part's own
 * look comes from the version its geometry is drawn from. */
let madeNow = new Map<string, ServePartRow>();
let madeBase = new Map<string, ServePartRow>();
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
/** The surface colour of each Shade by category: the status colours for a check's mark, the Okabe-Ito set of
 * tokens.css for a change and a kind. `none` keeps the part's own material. */
const shadeColours = (): Record<ShadeCategory, string | undefined> => ({
  fail: cssVar("--color-fail"),
  unknown: cssVar("--color-unverified"),
  warn: cssVar("--color-warn"),
  pass: cssVar("--color-pass"),
  none: undefined,
  unavailable: undefined,
  added: cssVar("--shade-added"),
  changed: cssVar("--shade-changed"),
  removed: cssVar("--shade-removed"),
  same: cssVar("--shade-same"),
  made: cssVar("--shade-made"),
  bought: cssVar("--shade-bought"),
  standIn: cssVar("--shade-stand-in"),
});
/** The Shade by category each shown part's surface showed at the last paint, on one row per build's geometry: each
 * pane's own model, and the overlay's removed parts, from the compared version's. */
let shadeSeen = new Map<string, { version: string; parts: Map<string, ShadeCategory | null> }>();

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

/** Whether the model draws the detailed render: always, unless the owner turned the fast preview on for this session
 * (a slow machine). */
export const detailed = (): boolean => !state.preview;

/** The opacity a stand-in is drawn at: see-through, so it reads as a shape standing in for a part, never as one. */
const STAND_IN_OPACITY = 0.55;
/** Whether a part's geometry in a view (by default the shown version's) is a stand-in, by that view's own roles. */
const isStandIn = (pn: string, view: View | undefined = stage?.views.at(-1)): boolean =>
  STAND_IN_ROLES.has(view?.roles.get(pn) ?? "");

/** The marks of one build's results over its parts, or null while they can't be read: not read, or the record can't
 * be read again, as the Checks tab then shows no tally. */
const marksFrom = (
  results: readonly CheckResult[] | null | undefined,
  parts: Iterable<string>,
  occurrences: ReadonlyMap<string, string>,
): ResultMarks | null => (state.stale || !results ? null : resultMarks(results, new Set(parts), occurrences));

/** The model that stands for the compared version at the last draw: its version and whether it is that version's own
 * (not the nearest built one's). */
let comparedModel: { version: string; own: boolean } | null = null;

/** Where one pane's geometry comes from. Side by side's first pane draws the compared version's model, with that
 * build's results; the other pane the shown version's, with its own, and in overlay the compared model's removed
 * parts with the compared build's results. */
function paneSource(v: View, index: number, side: boolean): PaneSource {
  const base = (occurrences: ReadonlyMap<string, string>): Source | null =>
    comparedModel && {
      ...comparedModel,
      marks: marksFrom(checksBase?.results, checksBase?.titles.keys() ?? [], occurrences),
    };
  const shown: Source = {
    version: state.version,
    marks: marksFrom(checksNow, titles.keys(), v.occurrences),
    own: true,
  };
  if (side && index === 0) return { main: base(v.occurrences) ?? shown, borrowed: null };
  return { main: shown, borrowed: borrowed.size ? base(borrowedOccurrences) : null };
}
const sourceOf = (src: PaneSource, pn: string): Source => (src.borrowed && borrowed.has(pn) ? src.borrowed : src.main);
/** A part's check mark in a pane, from the build whose model drew its geometry there. */
const markIn = (src: PaneSource, pn: string): ResultMark | undefined => sourceOf(src, pn).marks?.marks.get(pn);

/** One pane as the paint sees it: its view, its place (0 is the compared version in side by side) and its sources. */
interface Pane {
  v: View;
  index: number;
  side: boolean;
  src: PaneSource;
}

/** What a part is painted as, for `data-paint` and the legend: its check mark on Checks, and a failure on every tab,
 * else its compare kind, else `standIn` or nothing. */
function paintKind(pn: string, pane: Pane): ResultMark | CompareKind | "standIn" | null {
  const mark = markIn(pane.src, pn);
  if (state.tab === "checks") return mark ?? null;
  if (mark === "fail") return mark;
  return compareKind(pn) ?? (isStandIn(pn, pane.v) ? "standIn" : null);
}

/** A part's paint from the compare alone. A change is a tint, which outlines the part and keeps its own material; a
 * fade (the ghost, a stand-in) is a colour. */
function comparePaint(pn: string, pane: Pane, c: Colours, see: number): PaintSpec | null {
  const kind = compareKind(pn);
  if (!kind) return see < 1 ? { color: c.standIn, opacity: see } : null;
  if (pane.side && pane.index === 0 && kind === "added") return { color: c.ghost, opacity: 0.2 };
  if (kind === "uncompared") return { tint: c.uncompared, opacity: 0.45 * see };
  return { tint: c[kind], opacity: (kind === "removed" ? 0.5 : 1) * see };
}

/** A part's paint from the open tab, its check and the compare, whatever the selection. On Checks the tint is its
 * check's mark; on any other tab a known failure keeps the failure tint over its change's, so leaving Checks never
 * hides it, and a failed part never takes the colour a pass shares with an addition. */
function ownPaint(pane: Pane, c: Colours): Look {
  return (pn) => {
    if (reference.has(pn)) return { color: c.ghost, opacity: 0.25 };
    const see = isStandIn(pn, pane.v) ? STAND_IN_OPACITY : 1;
    const mark = markIn(pane.src, pn);
    if (state.tab === "checks") return mark ? { tint: c[mark], opacity: see } : { dim: c.ghost, opacity: see };
    const paint = comparePaint(pn, pane, c, see);
    return mark === "fail" ? { ...paint, tint: c.fail } : paint;
  };
}

/** What one pane knows of a part for Shade by: its check mark, whether its results could be read, its change and its
 * role. A change shades only geometry the compare describes: the compared or shown version's own model, and never an
 * addition in the compared version's pane, which keeps its ghost. */
function factsOf(pn: string, pane: Pane): PartFacts {
  const from = sourceOf(pane.src, pn);
  const kind = compareKind(pn) ?? undefined;
  const ghost = pane.side && pane.index === 0 && kind === "added";
  return {
    mark: from.marks?.marks.get(pn),
    known: !!from.marks && !from.marks.withheld.has(pn),
    change: from.own && !ghost ? kind : undefined,
    role: pane.v.roles.get(pn) ?? (madeNow.get(pn) ?? madeBase.get(pn))?.supply,
  };
}
const shadeOf = (pn: string, pane: Pane): ShadeCategory | null =>
  reference.has(pn) ? null : categoryOf(state.shade, factsOf(pn, pane));

/** The paint for one part, in one pane. The selection is a cue of its own over the part's paint: a selected part keeps
 * its status, its shade and its see-through look. */
function look(pane: Pane): Look {
  const c = paintColours();
  const own = ownPaint(pane, c);
  const shades = shadeColours();
  const marking = state.selectColour && state.selected.length > 0;
  return (pn): PaintSpec | null | undefined => {
    if (isHidden(pn)) return { visible: false };
    const mine = own(pn);
    const chosen = marking && isSelected(pn);
    const paint = chosen ? { ...mine, select: c.select } : marking && !mine ? { color: c.ghost, opacity: 0.35 } : mine;
    const category = shadeOf(pn, pane);
    const colour = category ? shades[category] : undefined;
    const spec = colour ? { ...paint, shade: colour } : paint;
    if (!state.xray) return spec;
    return chosen ? { ...spec, opacity: XRAY_SELECTED_OPACITY } : seeThrough(spec);
  };
}

/** The parts that get a label: with a compare and off Checks, the parts it changed; otherwise every part, by title.
 * On Checks each label names the part's mark in each pane, and on every other tab a known failure, each from the build
 * whose model drew the part there. `all` false keeps only the parts whose label names a result: they show with the
 * labels off, so a result is never shown by colour alone, and a failure never goes unnamed. */
function labelParts(views: View[], all: boolean): LabelPart[] {
  const note = (pn: string) => (isStandIn(pn) ? { note: copy.fold.standIn } : {});
  const checks = state.tab === "checks";
  const results = (pn: string) =>
    views.map((_, i) => {
      const src = paneSources[i];
      const mark = src ? markIn(src, pn) : undefined;
      return checks || mark === "fail" ? mark : undefined;
    });
  const plain = (pn: string) => ({ pn, change: "same" as const, title: titles.get(pn) ?? "", ...note(pn) });
  const shown = [...new Set(views.flatMap((v) => [...v.parts.keys()]))].filter((pn) => !reference.has(pn));
  const listed: LabelPart[] =
    state.base && !checks
      ? [...changes.values(), ...shown.filter((pn) => !changes.has(pn)).map(plain)].map((p) => ({
          ...p,
          ...note(p.pn),
        }))
      : shown.map(plain);
  return listed
    .map((p) => ({ ...p, results: results(p.pn) }))
    .filter((p) => p.results.some(Boolean) || (all && (p.change !== "same" || !state.base || checks)));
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
  const parts = ready ? labelParts(views, state.labels) : [];
  labelled = parts.length > 0;
  if (labelled) setLabels(views, parts, state.mode === "side" && views.length > 1, pickFromLabel);
  else clearLabels();
}

/** The light for the theme, in each look. The detailed render sets the room light's strength, the key light's, a rim
 * light from behind and the shadow's depth; the fast preview a fill and a key light and the rim. On the dark viewer
 * the model gets more of each, so its mid-tone holds at least 3:1 against the background. */
const LIGHTS = {
  light: { room: 0.9, fill: 2.2, key: 1.5, keyFast: 1.6, rim: 0, rimFast: 0, shadow: 0.2 },
  dark: { room: 1.4, fill: 3.6, key: 2.4, keyFast: 3.0, rim: 1.2, rimFast: 1.4, shadow: 0.35 },
};
function applyLights(view: View): void {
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
  rim.intensity = view.detail ? lights.rim : lights.rimFast;
  view.fill.intensity = lights.fill;
  view.key.intensity = view.detail ? lights.key : lights.keyFast;
  view.scene.environmentIntensity = lights.room;
  (view.ground.material as THREE.ShadowMaterial).opacity = lights.shadow;
}

/** The colour a part shows its kind in: the status its outline, edges or paint drew, else the colour it is faded to.
 * A status asked for but not drawn counts for nothing. */
const markOf = (spec: PaintSpec | null | undefined, drawn: Drawn | undefined): string | undefined =>
  drawn?.tint ?? (spec?.tint ? undefined : spec?.color);

/** The legend kind whose colour a part is drawn in: `own` for the part's own material, and `other` for a colour no
 * legend entry names, which would be a bug. The selection is a cue of its own (`data-select`). */
function paintedAs(kind: keyof Colours | null, mark: string | undefined, c: Colours): string {
  if (!mark) return "own";
  return kind && mark === c[kind] ? kind : "other";
}

/** Whether the shade a part was given is the one its surface shows: its colour, or for a category with no colour its
 * own material, which a selection paints over. */
const shadeShows = (category: ShadeCategory, drawn: Drawn, shades: ReturnType<typeof shadeColours>): boolean => {
  const colour = shades[category];
  return colour === undefined ? !drawn.selected : drawn.shade === colour;
};

/** Paint one view, and say on its canvas what it drew, so the paint can be read without reading pixels: `data-tinted`
 * the parts whose compare status shows there, as `PN:change`; `data-paint` every shown part by the legend's kind of
 * the cue it shows; `data-cue` where a status shows, as `PN:hull`, `PN:edges` or `PN:paint`; `data-select` the parts
 * the selection glow shows on; and `data-shade` each part by the Shade by category its surface shows. A hidden part is
 * not listed. */
function paintView(v: View, index: number, side: boolean): void {
  const c = paintColours();
  const shades = shadeColours();
  const src = paneSource(v, index, side);
  paneSources[index] = src;
  const pane: Pane = { v, index, side, src };
  const paint = look(pane);
  const specs = new Map<string, PaintSpec | null | undefined>();
  const drawn = v.paint((pn) => {
    const spec = paint(pn);
    specs.set(pn, spec);
    return spec;
  });
  const tinted: string[] = [];
  const painted: string[] = [];
  const cues: string[] = [];
  const selected: string[] = [];
  const shaded: string[] = [];
  const opacity: string[] = [];
  for (const [pn, d] of drawn) {
    const category = shadeOf(pn, pane);
    if (category && shadeShows(category, d, shades)) {
      shaded.push(`${pn}:${category}`);
      const row = `${index}:${sourceOf(src, pn) === src.borrowed ? "borrowed" : "main"}`;
      const seen = shadeSeen.get(row) ?? { version: sourceOf(src, pn).version, parts: new Map() };
      seen.parts.set(pn, category);
      shadeSeen.set(row, seen);
    }
    opacity.push(`${pn}:${specs.get(pn)?.opacity ?? 1}`);
    const mark = markOf(specs.get(pn), d);
    const kind = changes.get(pn)?.change;
    if (kind && state.base && state.tab !== "checks" && d.tint === c[kind]) tinted.push(`${pn}:${kind}`);
    const as = paintedAs(paintKind(pn, pane), mark, c);
    painted.push(`${pn}:${as}`);
    drawnKinds.add(as);
    if (d.on) cues.push(`${pn}:${d.on}`);
    if (d.selected) {
      selected.push(pn);
      drawnKinds.add("selected");
    }
  }
  const data = v.renderer.domElement.dataset;
  data.tinted = tinted.sort().join(" ");
  data.paint = painted.sort().join(" ");
  data.cue = cues.sort().join(" ");
  data.select = selected.sort().join(" ");
  data.shade = shaded.sort().join(" ");
  // Every shown part with the opacity it is drawn at, and whether x-ray is on, so the see-through can be read without
  // reading pixels.
  data.opacity = opacity.sort().join(" ");
  data.xray = state.xray ? "on" : "off";
}

function repaint(): void {
  const views = stage?.views ?? [];
  const side = state.mode === "side" && views.length > 1;
  for (const v of views) applyLights(v);
  drawnKinds = new Set();
  shadeSeen = new Map();
  paneSources = [];
  for (const [i, v] of views.entries()) paintView(v, i, side);
  drawLegend();
  refreshLabels();
  drawViewControls();
  drawPartsFold();
}

/** A legend group of keys, named for a screen reader alone (the legend shows no title); null when it has none. */
const legendGroup = (cls: string, items: HTMLElement[], attrs: Record<string, unknown> = {}) =>
  items.length ? h(`span.legend-group.${cls}`, { role: "group", ...attrs }, items) : null;

function drawLegend(): void {
  const el = document.getElementById("legend");
  if (!el) return;
  const swatch = (kind: string, words: string) =>
    h(`span.swatch.swatch-${kind}`, { dataset: { key: kind } }, h("span.chip", { "aria-hidden": "true" }), words);
  const p = copy.viewer.paint;
  // The legend names the colours the last paint drew on the shown parts, in every pane, and no other.
  const kinds = drawnKinds;
  const order = ["fail", "unknown", "warn", "pass", "changed", "added", "removed", "same", "uncompared"] as const;
  const mode = state.shade;
  const shaded = mode !== "off";
  // With a shade on, a status or change the shade counts is one key, the shade's, which stands for its fill and its
  // outline both; only the outline cues the shade doesn't count keep a key, a ring chip with no words of its own.
  const counted = new Set<string>(shaded ? CATEGORIES[mode] : []);
  const cues = order.filter((k) => kinds.has(k) && !counted.has(k)).map((k) => swatch(k, p[k]));
  // A stand-in takes its own colour only where nothing else paints it; elsewhere its label and the parts list say so.
  const rest = [
    ...(kinds.has("selected") ? [swatch("select", p.select)] : []),
    ...(kinds.has("standIn") ? [swatch("stand-in", p.standIn)] : []),
  ];
  fill(el, [
    shadeLegend(),
    legendGroup(shaded ? "legend-outlines" : "legend-cues", cues, shaded ? { "aria-label": p.outlines } : {}),
    ...rest,
    ...checksNotes(),
  ]);
}

/** The Shade by legend: each category of the mode that any shown surface falls in, with its colour and how many shown
 * parts' surfaces show it; a failure's count always, at 0 too. Side by side, and the overlay's removed parts, count each
 * build's geometry on a row of its own, named by its version. */
function shadeLegend(): HTMLElement | null {
  const mode = state.shade;
  if (mode === "off") return null;
  const t = copy.viewer.shade;
  if (mode === "change" && !state.base)
    return legendGroup("shade-legend", [h("span.legend-note", {}, t.needsCompare)], {
      id: "shade-legend",
      "aria-label": t.surfaces,
    });
  const word = (c: ShadeCategory): string =>
    mode === "status"
      ? c === "none" || c === "unavailable"
        ? t[c]
        : copy.status[STATUS_KIND[c as ResultMark]]
      : (t.names[c] ?? c);
  const rows = [...shadeSeen.values()];
  const named = rows.length > 1;
  const row = (seen: { version: string; parts: Map<string, ShadeCategory | null> }) => {
    const counts = countsOf(mode, seen.parts);
    const items = CATEGORIES[mode]
      .filter((c) => (counts.get(c) ?? 0) > 0 || c === "fail")
      .map((c) =>
        h(
          `span.swatch.swatch-shade-${c}`,
          { dataset: { shade: c, count: String(counts.get(c) ?? 0), version: seen.version } },
          h("span.chip", { "aria-hidden": "true" }),
          word(c),
          h("span.shade-count", {}, String(counts.get(c) ?? 0)),
        ),
      );
    return h(
      "span.shade-row",
      { dataset: { version: seen.version } },
      named ? h("span.shade-version", {}, seen.version) : null,
      items,
    );
  };
  return legendGroup("shade-legend", rows.map(row), { id: "shade-legend", "aria-label": t.surfaces });
}

/** On Checks, why a part the colours leave out has none: the record couldn't be read again, a result names no part, or
 * the compared build's checks weren't read. */
function checksNotes(): HTMLElement[] {
  if (state.tab !== "checks") return [];
  const p = copy.viewer.paint;
  const note = (words: string) => h("span.legend-note", {}, words);
  if (state.stale) return [note(p.withheld)];
  const out: HTMLElement[] = [];
  const sources = paneSources.flatMap((s) => [s.main, ...(s.borrowed ? [s.borrowed] : [])]);
  const unplaced = Math.max(0, ...sources.map((s) => s.marks?.unplaced ?? 0));
  if (unplaced) out.push(note(p.unplaced(unplaced)));
  if (comparedModel && !checksBase && (paneSources.length > 1 || borrowed.size > 0)) out.push(note(p.noBaseChecks));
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

/** Shade by: what the surfaces are coloured by, for the rest of the browser session. */
function shadeControl() {
  const t = copy.viewer.shade;
  return h(
    "label.field.viewer-shade",
    { title: t.tip },
    h("span.field-label.visually-hidden-phone", {}, t.label),
    h(
      "select.select",
      {
        id: "shade-select",
        "aria-label": t.label,
        onChange: (e) => {
          const value = (e.target as HTMLSelectElement).value;
          set({ shade: SHADES.find((v) => v === value) ?? "off" });
        },
      },
      SHADES.map((v) => h("option", { value: v, selected: state.shade === v ? true : null }, t[v])),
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
/** The fast preview on or off, for the rest of the browser session: off, the model draws the detailed render. */
function previewToggle() {
  return h(
    "button.btn.btn-icon",
    {
      type: "button",
      id: "preview-toggle",
      "data-key": "preview",
      "aria-pressed": String(state.preview),
      "aria-label": copy.viewer.previewShort,
      title: copy.viewer.previewTip,
      onClick: () => set({ preview: !state.preview }),
    },
    icon("box"),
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
/** "N hidden" with Show all, while any part is hidden, and how many of them fail a check of a build whose model shows
 * (either pane of side by side, and the compared build for the overlay's removed parts): a hidden failure is never out
 * of sight and out of mind. */
function hiddenNote(): (HTMLElement | null)[] {
  if (!state.hidden.length) return [];
  // Before a draw's first paint, the shown build's results by part number alone.
  const shown: PaneSource = {
    main: { version: state.version, marks: marksFrom(checksNow, titles.keys(), new Map()), own: true },
    borrowed: null,
  };
  const sources = paneSources.length ? paneSources : [shown];
  const failed = state.hidden.filter((pn) => sources.some((src) => markIn(src, pn) === "fail")).length;
  return [
    h("span.hidden-count", {}, icon("eye-off"), copy.viewer.hiddenCount(state.hidden.length)),
    failed ? h("span.hidden-failed", { id: "hidden-failed" }, status("fail", copy.viewer.hiddenFailed(failed))) : null,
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
  document.getElementById("preview-toggle")?.setAttribute("aria-pressed", String(state.preview));
  const shade = document.getElementById("shade-select") as HTMLSelectElement | null;
  if (shade && shade.value !== state.shade) shade.value = state.shade;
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
        previewToggle(),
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
  /** The shown build's results, or null when they weren't read. */
  checks: readonly CheckResult[] | null;
  base: BaseChecks;
  /** What each part is made of, in the shown version and in the compared one whose model is drawn. */
  madeNow: Map<string, ServePartRow>;
  madeBase: Map<string, ServePartRow>;
}
const noPaint = (): PaintData => ({
  changes: new Map(),
  same: new Set(),
  titles: new Map(),
  checks: null,
  base: null,
  madeNow: new Map(),
  madeBase: new Map(),
});
const byPart = (rows: readonly ServePartRow[]): Map<string, ServePartRow> => new Map(rows.map((p) => [p.pn, p]));

/** The check results and part titles of the build whose model stands for the compared version, or null when they
 * can't be read: its parts then have no known result, and the rest of the viewer still paints. */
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
  baseModel: ServeVersion | null,
  withModel: ServeVersion | null,
): Promise<PaintData> {
  const [changed, parts, checks, base, baseParts] = await Promise.all([
    want ? changesBetween(model(), want, cur) : null,
    getParts(cur.version),
    hasModel(cur) ? keptChecks(cur) : null,
    baseModel ? baseChecks(baseModel) : null,
    // The compared model's parts only give their look: a part the read misses is drawn in the neutral look.
    withModel ? getParts(withModel.version).catch(() => null) : null,
  ]);
  const titles = new Map(parts.parts.map((p: ServePartRow) => [p.pn, p.title]));
  return {
    changes: new Map((changed?.parts ?? []).map((p) => [p.pn, p])),
    same: new Set(changed?.same ?? []),
    titles,
    checks,
    base,
    madeNow: byPart(parts.parts),
    madeBase: byPart(baseParts?.parts ?? []),
  };
}

/** Draw the viewer for the shown version and its compare. GL views rebuild only when one of those changes. */
export async function drawViewer(force = false): Promise<void> {
  const cur = versionOf(model(), state.version);
  const { want, model: withModel } = compareTarget();
  const mode = want ? state.mode : "single";
  const key = `${cur.version}|${want?.version}|${mode}|${detailed()}`;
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
  // Side by side and the overlay both draw the compared model's geometry, so both read that build's results.
  const baseModel = mode !== "single" && withModel && hasModel(cur) ? withModel : null;
  try {
    data = await readPaint(cur, want, baseModel, withModel);
  } catch (err) {
    paintFailure = err instanceof Error ? err.message : String(err);
    data = noPaint();
  }
  // Only the newest draw publishes what it read, on failure as on success: a superseded one never paints the model.
  if (gen !== drawn) return;
  ({ changes, same, titles, checks: checksNow, base: checksBase, madeNow, madeBase } = data);
  comparedModel = baseModel ? { version: baseModel.version, own: baseModel === want } : null;
  paneSources = [];
  borrowed = new Set();
  borrowedOccurrences = new Map();
  clearLabels();
  const built = hasModel(cur);
  keepFocus(host(), () =>
    fill(
      host(),
      h(
        "div.viewer-bar",
        {},
        viewerTitle(cur, want, withModel),
        // Shade by sits beside the title, so on a phone the compare controls keep their one row.
        built ? shadeControl() : null,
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
  current.detail = detailed();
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
      return url ? v.load(url, sideBase && i === 0 ? madeIn(madeBase) : madeIn(madeNow)) : Promise.resolve(null);
    }),
  );
  if (gen !== drawn) return;
  if (overlayBase) await overlayRemoved(gen, current, overlayBase);
  if (gen !== drawn) return;
  // Frame the product's own parts once; a later load keeps the camera (the hot-swap rule).
  const sideBySide = sideBase !== null;
  current.fit(sideBySide !== lastSide, reference);
  lastSide = sideBySide;
  repaint();
}

/** What a part is made of by one version's rows, and by the other's when that one has no row of it. */
const madeIn =
  (rows: Map<string, ServePartRow>): MadeOfPart =>
  (pn) =>
    rows.get(pn) ?? madeNow.get(pn) ?? madeBase.get(pn);

/** Bring the compared model's removed parts into the overlay, and keep which parts they are and that model's instance
 * paths, so their results come from the compared build, whose geometry they are. */
async function overlayRemoved(gen: number, on: Stage, base: ServeVersion): Promise<void> {
  const view = on.views[0];
  if (!view) return;
  const root = await loadScene(modelUrl(base.version));
  if (gen !== drawn) return;
  root.updateMatrixWorld(true);
  const occurrences = new Map<string, string>();
  root.traverse((o) => {
    const mark = occurrenceOf(o);
    if (mark) occurrences.set(mark.occurrence, mark.pn);
  });
  // Each removed part's own node comes across whole, with its world transform and its part number's name, so it sits
  // where it was, a click on it finds its part, and its label frames it there.
  const keep: THREE.Object3D[] = [];
  root.traverse((o) => {
    const pn = partOf(o);
    if (pn && changes.get(pn)?.change === "removed" && partOf(o.parent) !== pn) keep.push(o);
  });
  borrowed = new Set(keep.flatMap((o) => partOf(o) ?? []));
  borrowedOccurrences = occurrences;
  for (const node of keep) {
    view.scene.attach(node);
    node.traverse((o) => {
      const pn = partOf(o);
      if (!pn) return;
      // A removed part is drawn as its faces in its own material, see-through, without its edge lines.
      if (o instanceof THREE.Line || o instanceof THREE.Points) o.visible = false;
      else if (o instanceof THREE.Mesh) {
        if (view.detail) dress(o as PartMesh, pn, madeIn(madeBase));
        else {
          o.userData.pn = pn;
          o.userData.base = o.material;
        }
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
    if ("version" in patch || "base" in patch || "mode" in patch || "preview" in patch) {
      void drawViewer();
    } else if (
      ["tab", "selected", "labels", "hidden", "selectColour", "xray", "stale", "shade"].some((k) => k in patch)
    ) {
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
