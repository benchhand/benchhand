// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// On a phone (below 720 px) the page is one column: the model, then the record as a sheet under it. The sheet's toggle
// gives the record the height of the screen and takes it back (app.css, "A phone"). On the desktop, the handle between
// the model and the record column. The column is fluid (tokens.css `--size-panel`) until the
// owner drags the handle or moves it with the arrow keys; that width is kept in localStorage as a
// share of the window. The model takes the
// rest, and its canvas follows through the view's ResizeObserver.

import { copy } from "./copy";
import { byId, fill, icon } from "./dom";

const KEY = "bh.panelShare"; // the column's share of the window, so a set width scales with it
const MIN = 320;
const STEP = 16;
const max = () => Math.round(window.innerWidth * 0.5);
const clamp = (w: number) => Math.max(MIN, Math.min(max(), Math.round(w)));

function stored(): number | null {
  try {
    const share = Number(localStorage.getItem(KEY));
    return share ? share * window.innerWidth : null;
  } catch {
    return null;
  }
}
function store(w: number | null): void {
  try {
    if (w === null) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, (w / window.innerWidth).toFixed(4));
  } catch {
    /* the width lasts the session */
  }
}

/** The sheet's toggle. The page keeps the choice in `data-sheet` on the workbench, which the style sheet reads. */
function initSheet(bench: HTMLElement): void {
  const toggle = byId("sheet-toggle");
  toggle.setAttribute("aria-label", copy.layout.sheet);
  toggle.title = copy.layout.sheetTip;
  toggle.addEventListener("click", () => {
    const full = bench.dataset.sheet !== "full";
    bench.dataset.sheet = full ? "full" : "";
    toggle.setAttribute("aria-pressed", String(full));
    fill(toggle, icon(full ? "chevron-down" : "chevron-up"));
  });
  fill(toggle, icon("chevron-up"));
}

export function initLayout(): void {
  const bench = byId("main");
  const panel = bench.querySelector(".panel");
  const handle = byId("panel-handle");
  if (!panel) throw new Error("the page has no record column");
  initSheet(bench);
  handle.setAttribute("aria-label", copy.layout.handle);
  handle.title = copy.layout.handleTip;
  const sync = () => {
    handle.setAttribute("aria-valuemin", String(MIN));
    handle.setAttribute("aria-valuemax", String(max()));
    handle.setAttribute("aria-valuenow", String(Math.round(panel.getBoundingClientRect().width)));
  };
  const apply = (w: number | null, keep = true) => {
    if (w === null) bench.style.removeProperty("--panel-w");
    else bench.style.setProperty("--panel-w", `${clamp(w)}px`);
    if (keep) store(w === null ? null : clamp(w));
    sync();
  };
  const saved = stored();
  if (saved) apply(saved, false);
  handle.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    handle.classList.add("is-dragging");
    const move = (ev: PointerEvent) => apply(bench.getBoundingClientRect().right - ev.clientX);
    const up = () => {
      handle.classList.remove("is-dragging");
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
  });
  handle.addEventListener("keydown", (e) => {
    const now = panel.getBoundingClientRect().width;
    const to = { ArrowLeft: now + STEP, ArrowRight: now - STEP, Home: MIN, End: max() }[e.key];
    if (to !== undefined) {
      e.preventDefault();
      apply(to);
    }
  });
  // Double-click returns the column to its fluid width.
  handle.addEventListener("dblclick", () => apply(null));
  new ResizeObserver(sync).observe(panel);
  window.addEventListener("resize", () => {
    const share = stored();
    if (share) apply(share, false);
    else sync();
  });
}
