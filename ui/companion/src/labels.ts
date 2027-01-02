// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Part labels on the model: each changed part carries a boxed part number with one recorded change per line,
// joined to the part by a leader. With no compare, and on the Checks tab, each part shown carries its boxed number,
// with "Stand-in" under it for a stand-in and its title in the button's name, so the labels work in every mode and
// still leave the model in view on a phone. A click on a label selects its part (Shift, Cmd or Ctrl adds
// it) and frames it, through the `onPick` that `setLabels` is given. Labels sit in two columns at the pane's left and right edges, stacked by
// the height of their anchors, so they never overlap. A column that would run past the pane shows fewer lines
// per label (3, then 1, then the part number alone); "+N more" opens the rest in place. A part whose centre
// leaves the view keeps its label: the anchor clamps to the pane edge and an arrow there points the way.
// Side by side gives each pane its own labels with that version's values.
//
// The label elements are built once per compare and moved every frame, so focus on a "+N more" button holds
// while the camera moves.

import * as THREE from "three";
import { copy } from "./copy";
import { h, status } from "./dom";
import { type Change, type PartChange, parameterLabel, type ResultMark, valueText } from "./record";
import { STATUS_KIND } from "./status";

/** A label's kind: the compare's change of its part, or `same` for a part labelled without a compare. */
export type LabelKind = Change | "same";
/** A part that gets a label: a part the compare changed, or a part with no change to say, labelled by its title.
 * `results` holds the result its label names in each pane beside its part number: on the Checks tab its check mark,
 * and on every other tab a failure. */
export type LabelPart = (PartChange | { pn: string; change: "same"; title: string; note?: string }) & {
  results?: readonly (ResultMark | undefined)[];
};
/** What a click on a label asks for: select the part, adding it with `add`, and frame it. */
export type OnPick = (pn: string, add: boolean) => void;
import { isHidden, isSelected, state } from "./state";
import { type PartMesh, partOf, type View } from "./stage";

const LEVELS = [3, 1, 0]; // lines per label, from the most to the least
const EDGE = 16; // px between a label column and the pane edge: the viewer bar's inset
const GAP = 8; // px between stacked labels (the 4/8 scale)
const INSET = 8; // px the clamped anchor keeps from the pane edge
const NS = "http://www.w3.org/2000/svg";
/** A coordinate to 0.01 px: still a sub-pixel point for the anti-aliasing, without a long float in the DOM. */
const q = (n: number): number => Math.round(n * 100) / 100;

interface Line {
  name: string;
  value?: string;
}

/** Where an anchor lands in its pane: clamped to the edge (`out`) with the direction of an arrow, or on the part. */
interface Anchor {
  x: number;
  y: number;
  out: boolean;
  angle?: number;
}

/** One label: the part, what it says, the elements that show it and where it sits. */
interface Entry {
  pn: string;
  change: LabelKind;
  /** The part's check mark in this pane, named in the label's head, so the result never rests on colour alone. */
  result?: ResultMark | undefined;
  lines: Line[];
  /** What the label's button names beside the part number: its title and note, for a label that shows neither. */
  about: string[];
  centre: THREE.Vector3;
  meshes: PartMesh[];
  el: HTMLElement;
  items: HTMLElement[];
  more: HTMLButtonElement;
  key: string;
  level: number;
  w: number;
  h: number;
  open?: boolean;
  fitFor?: string | null;
  want: number;
  top?: number;
  right?: boolean;
  wasRight?: boolean;
  a?: Anchor;
  dir?: [number, number];
  rigid: { x: number; y: number };
  covered?: boolean;
  occAt?: number;
  hiddenSince?: number;
  mesh?: PartMesh;
  local?: THREE.Vector3;
  fromWorld?: THREE.Vector3;
  easeStart?: number;
}

/** What a label keeps across a rebuild, so it holds its side, height and anchor point. */
type Kept = Pick<Entry, "right" | "wasRight" | "top" | "local" | "mesh" | "dir">;

interface Pane {
  view: View;
  entries: Entry[];
  size?: string;
  order?: { left: string[]; right: string[] };
}

let panes: Pane[] = [];
let layer: HTMLElement | null = null;
let svg: SVGSVGElement | null = null;
let rowH = 16;
let listPad = 4; // px of padding the line list adds when it shows any line
const expanded = new Set<string>(); // `${pane}:${pn}` opened with +N more
let lastKey = "";

/** The lines a label shows for one part, in one pane: each changed parameter, then what the compare measured. A
 * single pane shows `before → after`. Side by side shows that pane's own value alone: the compared version's in
 * the first pane, the shown version's in the second. */
function linesFor(p: LabelPart, pane: number, side: boolean): Line[] {
  // A stand-in says so on its label; any other part's label is its number alone, its title in the button's name.
  if (p.change === "same") return p.note ? [{ name: p.note }] : [];
  const params: Line[] = p.parameters.map((x) => {
    const before = valueText(x.before);
    const after = valueText(x.after);
    const name = parameterLabel(x);
    if (side) return { name, value: pane === 0 ? before : after };
    return {
      name,
      value: x.op === "added" ? after : x.op === "removed" ? before : `${before} ${copy.changes.arrow} ${after}`,
    };
  });
  if (!p.lines.length) {
    const name: Record<string, string> = { ...copy.viewer.change, ...copy.changes.change };
    const word = name[p.change];
    return params.length ? params : word ? [{ name: word }] : [];
  }
  return [
    ...params,
    ...p.lines.map((x) => ({
      name: copy.changes.change[x.kind === "added" ? "added" : "removed"],
      value: copy.changes.mm3(x.mm3),
    })),
  ];
}
/** One label line: the parameter name, then its values in tabular figures. */
const lineEl = (l: Line) =>
  h(
    "li",
    {},
    h("span.callout-name", {}, l.name),
    l.value === undefined ? null : [" ", h("span.callout-value", {}, l.value)],
  );

type Built = Omit<Entry, "el" | "items" | "more" | "key" | "level" | "w" | "h" | "want" | "rigid">;

/** Whether a click or key press adds to the selection. */
const adds = (e: MouseEvent): boolean => e.shiftKey || e.metaKey || e.ctrlKey;

function entryEl(base: Built, paneIndex: number, onPick: OnPick): Entry {
  const key = `${paneIndex}:${base.pn}`;
  const items = base.lines.map(lineEl);
  const more = h("button.callout-more", {
    type: "button",
    "data-key": `label:${key}`,
    "aria-expanded": "false",
    onClick: (ev) => {
      // Opening the rest of a label is not a pick of its part.
      ev.stopPropagation();
      if (expanded.has(key)) expanded.delete(key);
      else expanded.add(key);
      e.level = -1;
    },
    onKeydown: (ev) => {
      if (ev.key === "Escape" && expanded.has(key)) {
        ev.stopPropagation();
        expanded.delete(key);
        e.level = -1;
      }
    },
  }) as HTMLButtonElement;
  const pick = h(
    "button.callout-pn",
    {
      type: "button",
      "data-key": `label-pick:${key}`,
      "aria-pressed": String(isSelected(base.pn)),
      "aria-label": copy.viewer.labelPick(base.pn, base.about),
      title: copy.viewer.labelPick(base.pn, base.about),
    },
    base.pn,
  );
  // The whole box picks, its part number being the button that holds focus and names what a click does.
  const result = base.result ? status(STATUS_KIND[base.result]) : null;
  const el = h(
    `div.callout.change-${base.change}${base.result ? `.result-${base.result}` : ""}`,
    {
      dataset: { pn: base.pn, ...(base.result ? { result: base.result } : {}) },
      onClick: (ev) => onPick(base.pn, adds(ev)),
    },
    h("div.callout-head", {}, pick, result, more),
    h("ul.callout-list", {}, items),
  );
  const e: Entry = { ...base, el, items, more, key, level: -1, w: 0, h: 0, want: 0, rigid: { x: 0, y: 0 } };
  return e;
}

/** Show `n` lines of a label (all of them when it is expanded), and measure it. */
function applyLevel(e: Entry, n: number): void {
  const open = expanded.has(e.key);
  const shown = open ? e.lines.length : Math.min(n, e.lines.length);
  if (e.level === shown && e.open === open) return;
  e.items.forEach((li, i) => {
    li.hidden = i >= shown;
  });
  e.el.classList.toggle("is-folded", shown === 0);
  const rest = e.lines.length - shown;
  e.more.hidden = !open && rest === 0;
  e.more.textContent = open ? copy.viewer.less : copy.viewer.more(rest);
  e.more.setAttribute("aria-expanded", String(open));
  e.more.setAttribute("aria-label", open ? copy.viewer.lessLabel(e.pn) : copy.viewer.moreLabel(e.pn, rest));
  e.level = shown;
  e.open = open;
  e.fitFor = null;
  if (!open) {
    const list = e.el.querySelector<HTMLElement>(".callout-list");
    list?.style.removeProperty("grid-template-rows");
    list?.style.removeProperty("grid-auto-flow");
  }
  e.w = e.el.offsetWidth;
  e.h = e.el.offsetHeight;
}

/** The height a label would take at `n` lines, from its measured height at its current level. "+N more" sits
 * beside the part number, so it adds no line of its own. */
function heightAt(e: Entry, n: number): number {
  if (expanded.has(e.key)) return e.h;
  const shown = Math.min(n, e.lines.length);
  const pad = shown > 0 && e.level === 0 ? listPad : shown === 0 && e.level > 0 ? -listPad : 0;
  return e.h + (shown - e.level) * rowH + pad;
}

/**
 * Build the labels for the panes. `parts` is the compare's part list ({pn, change, params}); `views` the stage's
 * views, the compared version first in side by side. A part with no geometry in a pane, or hidden, gets no label there.
 */
export function setLabels(views: View[], parts: LabelPart[], side: boolean, onPick: OnPick): void {
  layer = document.getElementById("callouts");
  if (!layer) return;
  const key = `${state.version}|${state.base}|${state.mode}`;
  if (key !== lastKey) {
    expanded.clear();
    memory.clear();
  }
  lastKey = key;
  const active = document.activeElement;
  const focusKey = active instanceof HTMLElement && layer.contains(active) ? active.dataset.key : null;
  const shown = parts.filter((p) => !isHidden(p.pn));
  panes = views.map((view, i) => {
    const entries: Entry[] = [];
    for (const p of shown) {
      const meshes = view.parts.get(p.pn);
      if (!meshes?.length) continue;
      if (!side && p.change === "removed" && state.mode !== "overlay") continue;
      const box = new THREE.Box3();
      for (const m of meshes) box.expandByObject(m);
      const result = p.results?.[i];
      const e = entryEl(
        {
          pn: p.pn,
          change: p.change,
          result,
          lines: linesFor(p, i, side),
          about: [
            ...(p.change === "same" && p.title ? [p.title] : []),
            ...(result ? [copy.status[STATUS_KIND[result]]] : []),
          ],
          centre: box.getCenter(new THREE.Vector3()),
          meshes,
        },
        i,
        onPick,
      );
      // A label that was on screen before this rebuild keeps its side, height and anchor point.
      Object.assign(e, memory.get(`${i}:${p.pn}`) ?? {});
      entries.push(e);
    }
    return { view, entries };
  });
  svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "callout-lines");
  svg.setAttribute("aria-hidden", "true");
  layer.replaceChildren(svg, ...panes.flatMap((p) => p.entries.map((e) => e.el)));
  const probe = panes.flatMap((p) => p.entries)[0];
  if (probe) {
    rowH = probe.items[0]?.getBoundingClientRect().height || rowH;
    const list = probe.el.querySelector(".callout-list");
    const cs = list ? getComputedStyle(list) : null;
    listPad = cs ? (Number.parseFloat(cs.paddingTop) || 0) + (Number.parseFloat(cs.paddingBottom) || 0) : listPad;
  }
  for (const pane of panes) for (const e of pane.entries) if (!e.local) pickAnchor(e, pane.view);
  if (focusKey) layer.querySelector<HTMLElement>(`[data-key="${focusKey}"]`)?.focus();
}

export function clearLabels(): void {
  panes = [];
  document.getElementById("callouts")?.replaceChildren();
}

/* ---- Motion: the layout holds while the camera moves and settles once it stops ---- */

const SETTLE_MS = 250; // after the camera stops, the one relayout that may swap sides and re-pick
const SPEED = 600; // px/s a label box may move toward its place
const TAU = 0.08; // s, the time constant of the exponential ease
const BAND = 0.15; // of the pane width: how far past the centre line an anchor goes before its label swaps
const ANCHOR_EASE_MS = 200;
const reduced = (): boolean => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

let moving = false; // OrbitControls between start and end
let lastChange = 0; // when the camera last moved
let lastPose = "";
let lastFrame = 0;
let settledAt = 0; // the settle pass that has run
const memory = new Map<string, Kept>(); // `${pane}:${pn}` -> where the label was, across rebuilds

/** viewer.ts reports OrbitControls start and end. */
export function cameraMoving(on: boolean): void {
  moving = on;
  lastChange = performance.now();
}

function motionState(camera: THREE.Camera, now: number): { inMotion: boolean; settle: boolean } {
  const pose = camera.matrixWorld.elements.map((v) => v.toFixed(5)).join();
  if (pose !== lastPose) {
    lastPose = pose;
    lastChange = now;
  }
  const still = !moving && now - lastChange >= SETTLE_MS;
  const settle = still && settledAt < lastChange;
  if (settle) settledAt = now;
  return { inMotion: !still, settle };
}

/* ---- Anchors: a point on the part's surface, fixed in that mesh's own frame ---- */

/** The first visible, opaque thing a ray from the camera to `world` hits before it, other than the part itself. */
function occluded(view: View, e: Entry, world: THREE.Vector3): boolean {
  if (!view.root) return false;
  const r = new THREE.Raycaster();
  const from = view.camera.position;
  const dir = world.clone().sub(from);
  const far = dir.length();
  r.set(from, dir.normalize());
  r.far = far - far * 1e-3;
  for (const hit of r.intersectObject(view.root, true)) {
    const m = hit.object;
    const material = m instanceof THREE.Mesh && !Array.isArray(m.material) ? m.material : null;
    if (!m.visible || (material?.transparent && material.opacity < 0.5)) continue;
    if (partOf(m) !== e.pn) return true;
  }
  return false;
}

/** The mesh vertex nearest the part's centre that nothing covers; failing that, the nearest vertex anyway. */
function nearestVertex(e: Entry, view: View): { mesh: PartMesh; world: THREE.Vector3 } | null {
  const cands: { m: PartMesh; w: THREE.Vector3; d: number }[] = [];
  for (const m of e.meshes) {
    const pos = m.geometry.attributes.position;
    if (!pos) continue;
    const stride = Math.max(1, Math.floor(pos.count / 200));
    for (let i = 0; i < pos.count; i += stride) {
      const w = m.localToWorld(new THREE.Vector3().fromBufferAttribute(pos, i));
      cands.push({ m, w, d: w.distanceTo(e.centre) });
    }
  }
  cands.sort((x, y) => x.d - y.d);
  const pick = cands.slice(0, 24).find((c) => !occluded(view, e, c.w)) ?? cands[0];
  return pick ? { mesh: pick.m, world: pick.w } : null;
}

/** Pick the anchor: the first hit on the part along the ray to its centre; failing that, the mesh vertex nearest
 * the centre that nothing covers; failing that, that vertex anyway. Stored in the mesh's local frame. */
function pickAnchor(e: Entry, view: View, ease = false): void {
  if (!view.root) return;
  const r = new THREE.Raycaster();
  const from = view.camera.position;
  r.set(from, e.centre.clone().sub(from).normalize());
  const hit = r.intersectObjects(e.meshes, false).find((x) => x.object.visible);
  let mesh = hit?.object as PartMesh | undefined;
  let world = hit?.point;
  if (!world) {
    const found = nearestVertex(e, view);
    mesh = found?.mesh;
    world = found?.world;
  }
  if (!world || !mesh) return;
  if (ease && e.local && e.mesh) e.fromWorld = e.mesh.localToWorld(e.local.clone());
  e.easeStart = ease ? performance.now() : 0;
  e.mesh = mesh;
  e.local = mesh.worldToLocal(world.clone());
  e.hiddenSince = 0;
  if (layer && moving) layer.dataset.repicks = String(Number(layer.dataset.repicks || 0) + 1);
}

function anchorWorld(e: Entry, mesh: PartMesh, local: THREE.Vector3, now: number): THREE.Vector3 {
  const w = mesh.localToWorld(local.clone());
  if (!e.easeStart || !e.fromWorld) return w;
  const t = Math.min(1, (now - e.easeStart) / ANCHOR_EASE_MS);
  if (t >= 1 || reduced()) {
    e.easeStart = 0;
    return w;
  }
  return e.fromWorld.clone().lerp(w, 1 - (1 - t) ** 3);
}

/** Where the anchor lands in its pane. Off screen, it clamps to the inset edge along the direction from the pane
 * centre; behind the camera it keeps the last on-screen direction, so the arrow never flips. */
function anchor(e: Entry, world: THREE.Vector3, camera: THREE.Camera, w: number, hgt: number): Anchor {
  const p = world.clone().project(camera);
  const behind = p.z > 1;
  let px = ((p.x + 1) / 2) * w;
  let py = ((1 - p.y) / 2) * hgt;
  const out = behind || Math.abs(p.x) > 1 || Math.abs(p.y) > 1;
  const cx = w / 2;
  const cy = hgt / 2;
  if (!out) {
    e.dir = [px - cx, py - cy];
    return { x: px, y: py, out };
  }
  const [dx, dy] = behind ? (e.dir ?? [0, 1]) : [px - cx || 0.001, py - cy || 0.001];
  if (!behind) e.dir = [dx, dy];
  const t = Math.min(Math.abs((cx - INSET) / (dx || 0.001)), Math.abs((cy - INSET) / (dy || 0.001)));
  px = cx + dx * t;
  py = cy + dy * t;
  return { x: px, y: py, out, angle: Math.atan2(dy, dx) };
}

/** Move `from` toward `to`: an exponential ease, capped at SPEED. */
function ease(from: number | undefined, to: number, dt: number): number {
  if (from === undefined || reduced()) return to;
  const step = (to - from) * (1 - Math.exp(-dt / TAU));
  const cap = SPEED * dt;
  return from + Math.max(-cap, Math.min(cap, step));
}

/** An expanded label taller than `room`: flow its lines into up to three columns so it fits. */
function fitOpen(e: Entry, room: number): void {
  const list = e.el.querySelector<HTMLElement>(".callout-list");
  if (!list) return;
  list.style.removeProperty("grid-template-rows");
  list.style.removeProperty("grid-auto-flow");
  e.h = e.el.offsetHeight;
  if (e.h <= room || e.lines.length < 2) {
    e.w = e.el.offsetWidth;
    return;
  }
  const cols = Math.min(3, Math.ceil(e.h / Math.max(room, rowH * 2)));
  list.style.setProperty("grid-template-rows", `repeat(${Math.ceil(e.lines.length / cols)}, auto)`);
  list.style.setProperty("grid-auto-flow", "column");
  e.w = e.el.offsetWidth;
  e.h = e.el.offsetHeight;
}

/** The label's anchor height, which a label with a place always has. */
const anchorY = (e: Entry): number => e.a?.y ?? 0;

/** Keep a column in its last order; two neighbours trade places only when one anchor passes the other by more
 * than a label row. A label new to the column takes its place by anchor height. */
function order(column: Entry[], prev: string[]): string[] {
  const rank = new Map(prev.map((pn, i) => [pn, i]));
  column.sort((a, b) => {
    const ra = rank.get(a.pn);
    const rb = rank.get(b.pn);
    return ra !== undefined && rb !== undefined ? ra - rb : anchorY(a) - anchorY(b);
  });
  for (let pass = 0; pass < column.length; pass++) {
    let swapped = false;
    for (let i = 0; i + 1 < column.length; i++) {
      const here = column[i];
      const next = column[i + 1];
      if (here && next && anchorY(here) - anchorY(next) > rowH) {
        column[i] = next;
        column[i + 1] = here;
        swapped = true;
      }
    }
    if (!swapped) break;
  }
  return column.map((e) => e.pn);
}

/**
 * The place each label in a column wants inside [top, bottom], with the most lines that fit: by its anchor height,
 * never onto the one above it. When even the folded column is taller than the pane, it runs past the bottom, the
 * labels that name a failure first at its top, so a failure stays named in the pane and in its keyboard order.
 */
function targets(column: Entry[], top: number, bottom: number): void {
  for (const e of column) if (e.level < 0) applyLevel(e, LEVELS[0] ?? 3);
  const room = bottom - top;
  const fits = (n: number) => column.reduce((s, e) => s + heightAt(e, n) + GAP, -GAP) <= room;
  const level = LEVELS.find(fits) ?? 0;
  for (const e of column) applyLevel(e, level);
  if (!fits(0)) column.splice(0, column.length, ...failuresFirst(column));
  const open = column.filter((e) => e.open);
  const closed = column.filter((e) => !e.open).reduce((s, e) => s + e.h + GAP, 0);
  const fitKey = `${Math.round(room)}|${Math.round(closed)}`;
  if (open.some((e) => e.fitFor !== fitKey)) {
    for (const e of open) {
      fitOpen(e, (room - closed) / open.length - GAP);
      e.fitFor = fitKey;
    }
  }
  let y = top;
  for (const e of column) {
    e.want = Math.max(anchorY(e) - e.h / 2, y);
    y = e.want + e.h + GAP;
  }
  let limit = bottom;
  for (const e of [...column].reverse()) {
    if (e.want + e.h > limit) e.want = Math.max(top, limit - e.h);
    limit = e.want - GAP;
  }
  y = top;
  for (const e of column) {
    e.want = Math.max(e.want, y);
    y = e.want + e.h + GAP;
  }
}

/** The column with the labels that name a failure first, each group in its own order. */
const failuresFirst = (column: Entry[]): Entry[] => [
  ...column.filter((e) => e.result === "fail"),
  ...column.filter((e) => e.result !== "fail"),
];

/** Ease each label toward its place, then push down any that would overlap the one above: no overlap wins. */
function settleColumn(column: Entry[], top: number, dt: number, hold: boolean): void {
  let y = top;
  for (const e of column) {
    e.top = hold && e.top !== undefined ? e.top : ease(e.top, e.want, dt);
    e.top = Math.max(e.top, y);
    y = e.top + e.h + GAP;
  }
}

function arrow(x: number, y: number, angle: number, kind: LabelKind): SVGElement {
  const s = 7;
  const pts = [
    [s, 0],
    [-s * 0.6, s * 0.7],
    [-s * 0.6, -s * 0.7],
  ]
    .map(
      ([px = 0, py = 0]) =>
        `${q(x + px * Math.cos(angle) - py * Math.sin(angle))},${q(y + px * Math.sin(angle) + py * Math.cos(angle))}`,
    )
    .join(" ");
  const el = document.createElementNS(NS, "polygon");
  el.setAttribute("points", pts);
  el.setAttribute("class", `callout-arrow change-${kind}`);
  return el;
}

/** One leader: a halo in the surface colour under the line, both at sub-pixel points. */
function leader(points: string, kind: LabelKind, dim: boolean, e: Entry): SVGElement[] {
  const make = (cls: string) => {
    const el = document.createElementNS(NS, "polyline");
    el.setAttribute("points", points);
    el.setAttribute("class", cls);
    return el;
  };
  const line = make(`callout-line change-${kind}${dim ? " is-occluded" : ""}`);
  // For the browser tests: the part, whether the anchor is clamped to the edge, and where the stored point projects.
  line.dataset.pn = e.pn;
  line.dataset.out = String(!!e.a?.out);
  line.dataset.rigid = `${q(e.rigid.x)},${q(e.rigid.y)}`;
  return [make("callout-halo"), line];
}

/** Choose each label's side. It keeps its side until its anchor passes the centre line by BAND of the pane
 * width, and swaps only on the settle pass, never while the camera moves. */
function side(e: Entry, anchorX: number, w: number, settle: boolean): void {
  if (e.right === undefined) {
    e.right = anchorX > w / 2;
    return;
  }
  if (!settle) return;
  const off = (anchorX - w / 2) / w;
  if (e.right && off < -BAND) e.right = false;
  else if (!e.right && off > BAND) e.right = true;
}

/** Update one entry for this frame: its anchor, its occlusion and its side. */
function trackEntry(e: Entry, pane: Pane, r: DOMRect, ox: number, oy: number, maxW: number, ctx: FrameContext): void {
  const { mesh, local } = e;
  if (!mesh || !local) return;
  const { now, dt, settle, camera } = ctx;
  const world = anchorWorld(e, mesh, local, now);
  // Occlusion is read at 10 Hz; a covered anchor is drawn hollow and kept until the camera settles.
  if (!e.occAt || now - e.occAt > 100 || settle) {
    e.occAt = now;
    e.covered = occluded(pane.view, e, world);
    if (e.covered && !e.hiddenSince) e.hiddenSince = now;
    if (!e.covered) e.hiddenSince = 0;
  }
  const raw = anchor(e, world, camera, r.width, r.height);
  const at = mesh.localToWorld(local.clone()).project(camera);
  e.rigid = { x: ox + ((at.x + 1) / 2) * r.width, y: oy + ((1 - at.y) / 2) * r.height };
  // The clamped edge point eases like a label, so the arrow slides along the edge.
  e.a = raw.out
    ? { ...raw, x: ease(e.a?.out ? e.a.x : undefined, raw.x, dt), y: ease(e.a?.out ? e.a.y : undefined, raw.y, dt) }
    : raw;
  if (settle && (e.covered || raw.out) && e.hiddenSince && now - e.hiddenSince >= SETTLE_MS) {
    pickAnchor(e, pane.view, true);
  }
  side(e, e.a.x, r.width, settle);
  e.el.style.maxWidth = `${maxW}px`;
  e.el.classList.toggle("is-selected", isSelected(e.pn));
  e.el.querySelector(".callout-pn")?.setAttribute("aria-pressed", String(isSelected(e.pn)));
}

interface FrameContext {
  now: number;
  dt: number;
  settle: boolean;
  hold: boolean;
  camera: THREE.Camera;
}

/** Draw the leader and the dot or arrow of one placed label. */
function marksFor(e: Entry, ox: number, oy: number, x: number, a: Anchor): SVGElement[] {
  const ex = e.right ? x : x + e.w;
  const ey = oy + (e.top ?? 0) + Math.min(e.h / 2, rowH);
  const elbow = e.right ? ex - 24 : ex + 24;
  const ax = ox + a.x;
  const ay = oy + a.y;
  const marks = leader(`${q(ax)},${q(ay)} ${q(elbow)},${q(ey)} ${q(ex)},${q(ey)}`, e.change, !!e.covered && !a.out, e);
  if (a.out) {
    marks.push(arrow(ax, ay, a.angle ?? 0, e.change));
  } else {
    const dot = document.createElementNS(NS, "circle");
    dot.setAttribute("cx", String(q(ax)));
    dot.setAttribute("cy", String(q(ay)));
    dot.setAttribute("r", "3");
    dot.setAttribute("class", `callout-dot change-${e.change}${e.covered ? " is-occluded" : ""}`);
    marks.push(dot);
  }
  return marks;
}

/** A label's height folded to its part number, and the gap under it. */
function foldedHeight(e: Entry): number {
  if (e.level < 0) applyLevel(e, LEVELS[0] ?? 3);
  return heightAt(e, 0) + GAP;
}
/** Move each failing label the `right` column (or the left) can't hold, even folded, to the other column while that
 * one has room for its own failures and this one: a failure is named in its pane before any other label is. */
function spillFailures(live: Entry[], right: boolean, room: number, otherRoom: number): void {
  const here = failuresFirst(live.filter((e) => !!e.right === right));
  let used = -GAP;
  let otherUsed = live
    .filter((e) => !!e.right !== right && e.result === "fail")
    .reduce((s, e) => s + foldedHeight(e), -GAP);
  for (const e of here) {
    used += foldedHeight(e);
    if (used <= room || e.result !== "fail" || otherUsed + foldedHeight(e) > otherRoom) continue;
    e.right = !right;
    used -= foldedHeight(e);
    otherUsed += foldedHeight(e);
  }
}

/** The things over the model that a column of labels keeps clear of. */
const OVER_MODEL = ["#legend", ".viewer-tools"];
/** How far down a pane's left or right column of labels reaches: above the legend or the tools where either covers
 * that half of the pane, else near the pane's own bottom edge. */
function columnBottom(r: DOMRect, right: boolean): number {
  const [x0, x1] = right ? [r.left + r.width / 2, r.right] : [r.left, r.left + r.width / 2];
  let bottom = r.height - EDGE;
  for (const sel of OVER_MODEL) {
    const b = document.querySelector(sel)?.getBoundingClientRect();
    if (!b?.height || b.right <= x0 || b.left >= x1 || b.bottom <= r.top || b.top >= r.bottom) continue;
    bottom = Math.min(bottom, b.top - r.top - GAP);
  }
  return bottom;
}

/** Lay out one pane: track its entries, stack them in two columns and place their elements. */
function placePane(pane: Pane, pi: number, base: DOMRect, ctx: FrameContext): SVGElement[] {
  const r = pane.view.container.getBoundingClientRect();
  const ox = r.left - base.left;
  const oy = r.top - base.top;
  const maxW = Math.max(120, r.width / 2 - EDGE * 2);
  // A new pane size or root font size changes every label's measure: measure again.
  const size = `${Math.round(r.width)}|${Math.round(r.height)}|${getComputedStyle(document.documentElement).fontSize}`;
  if (pane.size !== size) {
    pane.size = size;
    for (const e of pane.entries) {
      e.el.style.maxWidth = `${maxW}px`;
      e.level = -1;
    }
    const probe = pane.entries[0]?.items[0];
    if (probe) rowH = probe.getBoundingClientRect().height || rowH;
  }
  for (const e of pane.entries) trackEntry(e, pane, r, ox, oy, maxW, ctx);
  const live = pane.entries.filter((e) => e.a);
  // Keep the legend and the tools clear where they cover a column, and the pane's version tag at its top left.
  const tag = pane.view.container.querySelector<HTMLElement>(".tag");
  const below = tag?.offsetHeight ? tag.offsetTop + tag.offsetHeight + GAP : EDGE;
  const [leftBottom, rightBottom] = [columnBottom(r, false), columnBottom(r, true)];
  spillFailures(live, false, leftBottom - below, rightBottom - EDGE);
  spillFailures(live, true, rightBottom - EDGE, leftBottom - below);
  const left = live.filter((e) => !e.right);
  const right = live.filter((e) => e.right);
  pane.order = pane.order ?? { left: [], right: [] };
  pane.order.left = order(left, pane.order.left);
  pane.order.right = order(right, pane.order.right);
  targets(left, below, leftBottom);
  targets(right, EDGE, rightBottom);
  for (const e of [...left, ...right]) {
    if (e.right !== e.wasRight) {
      e.top = e.top ?? e.want;
      e.wasRight = e.right;
    }
  }
  settleColumn(left, below, ctx.dt, ctx.hold);
  settleColumn(right, EDGE, ctx.dt, ctx.hold);
  const marks: SVGElement[] = [];
  for (const e of live) {
    if (!e.a) continue;
    const x = e.right ? ox + r.width - EDGE - e.w : ox + EDGE;
    e.el.style.transform = `translate(${Math.round(x)}px, ${Math.round(oy + (e.top ?? 0))}px)`;
    e.el.classList.toggle("right", !!e.right);
    // A label whose place the pane can't hold runs past its bottom, under the clip: it leaves the tab order and the
    // screen, and its part is still in the Parts foldout. Its place, not where it is easing through, decides.
    const past = e.want + e.h > r.height;
    if (e.el.inert !== past) e.el.inert = past;
    e.el.classList.toggle("is-past", past);
    if (!past) marks.push(...marksFor(e, ox, oy, x, e.a));
    memory.set(`${pi}:${e.pn}`, {
      right: e.right,
      wasRight: e.wasRight,
      top: e.top,
      local: e.local,
      mesh: e.mesh,
      dir: e.dir,
    });
  }
  return marks;
}

/** Move every label to its place for this frame. */
export function placeLabels(camera: THREE.Camera): void {
  if (!panes.length || !layer?.isConnected || !svg) return;
  // The camera's inverse matrix is only brought up to date by a render or this call. Before the first render it is
  // the identity, and a point at z = 0 would project to NaN.
  camera.updateMatrixWorld();
  const now = performance.now();
  const dt = Math.min(0.1, lastFrame ? (now - lastFrame) / 1000 : 0.016);
  lastFrame = now;
  const { inMotion, settle } = motionState(camera, now);
  const ctx: FrameContext = { now, dt, settle, hold: inMotion && reduced(), camera };
  const base = layer.getBoundingClientRect();
  const marks = panes.flatMap((pane, pi) => placePane(pane, pi, base, ctx));
  svg.replaceChildren(...marks);
}
