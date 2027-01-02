// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Picking parts on the model. A click selects the part under the cursor; Shift, Cmd or Ctrl adds it to the
// selection or takes it out; a click on empty space clears a plain selection. Clicking again on the same spot
// (within 4 px) steps into the stack of parts under the cursor, outermost first, with a "2 of 4 · PN-0118" hint
// by the cursor. Only a part's faces are picked: its edge lines are drawn over it and would catch a ray far from
// the part. The right button only pans (stage.ts) and opens no menu; the parts foldout (partsfold.ts) lists every
// part. Hidden parts are never picked. Customer equipment comes after the product's own parts, since it is drawn
// translucent around them.

import * as THREE from "three";
import { copy } from "./copy";
import { byId, h } from "./dom";
import { isHidden, picked, state } from "./state";
import { partOf, type Stage, type View } from "./stage";

const SAME_SPOT = 4; // px between two clicks that count as the same spot
const DRAG = 4; // px a pointer may move before the press is a drag that orbits
const HINT_MS = 1600;

export interface PickContext {
  stage: Stage;
  reference: ReadonlySet<string>;
  /** Set the selection without moving the camera. */
  select: (selected: string[]) => void;
}

interface Last {
  x: number;
  y: number;
  stack: string[];
  at: number;
}

let ctx: PickContext | null = null;
let last: Last | null = null; // the last click and the stack under it
let hintTimer = 0;
const context = (): PickContext => {
  if (!ctx) throw new Error("picking is not bound");
  return ctx;
};

/** The parts a ray meets among `roots`, nearest first, the customer equipment in `reference` after the product's own.
 * Only a part's faces count: a line's ray threshold is in world units (1 by default, a metre in a GLB), so an edge
 * line "hits" wherever the ray passes within a metre of it, far in front of the part under the cursor. A part that
 * is not drawn, or that `hidden` names, is skipped. */
export function partsAlong(
  ray: THREE.Raycaster,
  roots: readonly THREE.Object3D[],
  reference: ReadonlySet<string>,
  hidden: (pn: string) => boolean,
): string[] {
  const own: string[] = [];
  const equipment: string[] = [];
  for (const hit of ray.intersectObjects([...roots], true)) {
    if (!(hit.object instanceof THREE.Mesh) || !shown(hit.object)) continue;
    const pn = partOf(hit.object);
    if (!pn || hidden(pn) || own.includes(pn) || equipment.includes(pn)) continue;
    (reference.has(pn) ? equipment : own).push(pn);
  }
  return [...own, ...equipment];
}

/** The parts under a client point in one view, outermost first; hidden parts are skipped. */
export function stackAt(view: View, clientX: number, clientY: number): string[] {
  const el = view.renderer.domElement;
  const r = el.getBoundingClientRect();
  const ray = new THREE.Raycaster();
  ray.setFromCamera(
    new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1),
    view.camera,
  );
  // The overlay adds the compared version's removed parts to the scene, each under its own occurrence node, beside the
  // root.
  const roots = view.root ? [view.root, ...view.scene.children.filter((o) => o !== view.root && partOf(o))] : [];
  return partsAlong(ray, roots, context().reference, isHidden);
}

/** Whether an object and every ancestor of it is drawn. */
function shown(object: THREE.Object3D): boolean {
  for (let o: THREE.Object3D | null = object; o; o = o.parent) if (!o.visible) return false;
  return true;
}

const viewOf = (target: EventTarget | null): View | undefined =>
  context().stage.views.find((v) => v.renderer.domElement === target);
const adds = (e: MouseEvent): boolean => e.shiftKey || e.metaKey || e.ctrlKey;

function choose(pn: string, add: boolean): void {
  context().select(picked(pn, add));
}

function onClick(e: MouseEvent, view: View): void {
  const stack = stackAt(view, e.clientX, e.clientY);
  if (!stack.length) {
    last = null;
    hideHint();
    if (!adds(e) && state.selected.length) context().select([]);
    return;
  }
  const before = last;
  const again =
    !!before &&
    Math.hypot(e.clientX - before.x, e.clientY - before.y) <= SAME_SPOT &&
    before.stack.join() === stack.join();
  const at = before && again ? (before.at + 1) % stack.length : 0;
  last = { x: e.clientX, y: e.clientY, stack, at };
  const pn = stack[at];
  if (!pn) return;
  // Stepping into the stack replaces the part the last click picked, so the selection holds the deeper one.
  if (again && !adds(e)) context().select([pn]);
  else if (again) {
    const previous = stack[(at - 1 + stack.length) % stack.length];
    context().select([...state.selected.filter((x) => x !== previous), pn]);
  } else choose(pn, adds(e));
  if (stack.length > 1) showHint(e, copy.pick.hint(at + 1, stack.length, pn));
  else hideHint();
}

/* ---- The hint by the cursor ---- */

function hintEl(): HTMLElement {
  return (
    document.getElementById("pick-hint") ??
    byId("viewer").appendChild(h("div.pick-hint#pick-hint", { "aria-live": "polite", hidden: true }))
  );
}
function placeAt(el: HTMLElement, e: MouseEvent): void {
  const box = byId("viewer").getBoundingClientRect();
  el.style.left = `${Math.min(e.clientX - box.left + 12, box.width - el.offsetWidth - 8)}px`;
  el.style.top = `${Math.min(e.clientY - box.top + 12, box.height - el.offsetHeight - 8)}px`;
}
function showHint(e: MouseEvent, words: string): void {
  const el = hintEl();
  el.textContent = words;
  el.hidden = false;
  placeAt(el, e);
  clearTimeout(hintTimer);
  hintTimer = window.setTimeout(hideHint, HINT_MS);
}
function hideHint(): void {
  const el = document.getElementById("pick-hint");
  if (el) el.hidden = true;
}

/** Bind picking to `root`, an element that holds every view the stage draws and outlives them: a rebuilt view
 * picks without binding again, since each event finds its view from the canvas it hit. `context` carries the stage,
 * the customer equipment and `select`, which sets the selection without moving the camera. */
export function bindPicking(root: HTMLElement, pickContext: PickContext): void {
  ctx = pickContext;
  let down: { x: number; y: number; button: number } | null = null;
  root.addEventListener("pointerdown", (e) => {
    down = viewOf(e.target) ? { x: e.clientX, y: e.clientY, button: e.button } : null;
  });
  root.addEventListener("pointerup", (e) => {
    const view = viewOf(e.target);
    if (!down || !view || Math.hypot(e.clientX - down.x, e.clientY - down.y) > DRAG) {
      down = null;
      return;
    }
    const { button } = down;
    down = null;
    if (button === 0) onClick(e, view);
  });
  // The right button pans the camera; on the model it opens no menu, the browser's included.
  root.addEventListener("contextmenu", (e) => {
    if (viewOf(e.target)) e.preventDefault();
  });
}
