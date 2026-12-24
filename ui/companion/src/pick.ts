// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Picking parts on the model. A click selects the part under the cursor; Shift, Cmd or Ctrl adds it to the
// selection or takes it out; a click on empty space clears a plain selection. Clicking again on the same spot
// (within 4 px) steps into the stack of parts under the cursor, outermost first, with a "2 of 4 · PN-0118" hint
// by the cursor. Alt-click or a right-click opens a pick menu listing that stack, which previews each part as it
// is hovered or focused. Hidden parts are never picked. Customer equipment comes after the product's own parts,
// since it is drawn translucent around them.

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
  titleOf: (pn: string) => string | undefined;
  preview: (pn: string | null) => void;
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

/** The parts under a client point in one view, outermost first; hidden parts are skipped. */
export function stackAt(view: View, clientX: number, clientY: number): string[] {
  const el = view.renderer.domElement;
  const r = el.getBoundingClientRect();
  const ray = new THREE.Raycaster();
  ray.setFromCamera(
    new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1),
    view.camera,
  );
  // The overlay adds the compared version's removed meshes straight to the scene, beside the root.
  const hits = ray.intersectObjects(
    view.root ? [view.root, ...view.scene.children.filter((o) => o instanceof THREE.Mesh)] : [],
    true,
  );
  const own: string[] = [];
  const equipment: string[] = [];
  for (const hit of hits) {
    if (!hit.object.visible) continue;
    const pn = partOf(hit.object);
    if (!pn || isHidden(pn) || own.includes(pn) || equipment.includes(pn)) continue;
    (context().reference.has(pn) ? equipment : own).push(pn);
  }
  return [...own, ...equipment];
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

/* ---- The pick menu ---- */

/** The element that gets focus back when the menu closes: the canvas it opened from. */
const returnTo = new WeakMap<HTMLElement, HTMLElement>();

function closeMenu(refocus = true): void {
  const menu = document.getElementById("pick-menu");
  if (!menu) return;
  const back = returnTo.get(menu);
  menu.remove();
  context().preview(null);
  if (refocus) back?.focus();
}

function openMenu(e: MouseEvent, view: View): void {
  closeMenu(false);
  const stack = stackAt(view, e.clientX, e.clientY);
  if (!stack.length) return;
  const item = (pn: string) =>
    h(
      "button.pick-item",
      {
        type: "button",
        role: "menuitemcheckbox",
        "data-key": `pick:${pn}`,
        "aria-checked": String(state.selected.includes(pn)),
        onMouseenter: () => context().preview(pn),
        onFocus: () => context().preview(pn),
        onClick: (ev) => {
          closeMenu();
          choose(pn, adds(ev) || adds(e));
        },
      },
      h("span.ref-box", {}, pn),
      h("span.pick-title", {}, context().titleOf(pn) ?? ""),
      context().reference.has(pn) ? h("span.muted", {}, copy.pick.equipment) : null,
    );
  const menu = h(
    "div.pick-menu#pick-menu",
    {
      role: "menu",
      "aria-label": copy.pick.menu(stack.length),
      onMouseleave: () => context().preview(null),
      onKeydown: menuKey,
    },
    h("p.pick-head", { "aria-hidden": "true" }, copy.pick.menu(stack.length)),
    stack.map(item),
  );
  returnTo.set(menu, view.renderer.domElement);
  byId("viewer").append(menu);
  placeAt(menu, e);
  menu.querySelector<HTMLElement>(".pick-item")?.focus();
}

function menuKey(e: KeyboardEvent): void {
  const menu = e.currentTarget;
  if (!(menu instanceof HTMLElement)) return;
  const items = [...menu.querySelectorAll<HTMLElement>(".pick-item")];
  const active = document.activeElement;
  const at = active instanceof HTMLElement ? items.indexOf(active) : -1;
  const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[e.key];
  if (to !== undefined) {
    e.preventDefault();
    items[(to + items.length) % items.length]?.focus();
  } else if (e.key === "Escape" || e.key === "Tab") {
    e.preventDefault();
    e.stopPropagation();
    closeMenu();
  }
}

/** Bind picking to `root`, an element that holds every view the stage draws and outlives them: a rebuilt view
 * picks without binding again, since each event finds its view from the canvas it hit. `context` carries the stage,
 * the customer equipment, a part's title, the preview painter and `select`, which sets the selection without moving
 * the camera. */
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
    if (button !== 0) return; // a right-click opens the menu through the contextmenu event
    if (e.altKey) openMenu(e, view);
    else onClick(e, view);
  });
  root.addEventListener("contextmenu", (e) => {
    const view = viewOf(e.target);
    if (!view) return;
    e.preventDefault();
    openMenu(e, view);
  });
  document.addEventListener(
    "pointerdown",
    (e) => {
      if (!(e.target instanceof Element && e.target.closest("#pick-menu"))) closeMenu(false);
    },
    true,
  );
}
