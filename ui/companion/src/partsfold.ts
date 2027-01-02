// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The parts foldout: a list of every part of the shown version, opened from the model's own tools in every mode and
// tab, full screen included. Each row selects its part (Shift, Cmd or Ctrl adds it) and shows or hides it; the head
// selects, clears, shows or hides them all at once. A part the model has no geometry for says so in its row, and a
// part drawn from a stand-in (a bought, existing or environment part) is marked as one, so no row is a silent empty
// entry. The foldout replaces the right-click menu: the right button only pans.

import { copy } from "./copy";
import { fill, h, icon, keepFocus } from "./dom";
import { isHidden, isSelected, picked, set, state, withVisibility } from "./state";

/** What the foldout reads from the viewer: the shown version's parts and what its model holds of each. */
export interface FoldSource {
  /** The shown version's parts, in the record's order, with their titles. */
  parts: () => readonly { pn: string; title: string }[];
  /** Whether the shown model holds geometry of the part, and whether that geometry is a stand-in; null while the
   * model hasn't loaded. */
  geometry: (pn: string) => { drawn: boolean; standIn: boolean } | null;
}

let source: FoldSource | null = null;
let open = false;

const adds = (e: MouseEvent): boolean => e.shiftKey || e.metaKey || e.ctrlKey;

/** The toggle in the model's tools: a labelled button, pressed while the foldout is open. */
export function partsFoldToggle(): HTMLElement {
  return h(
    "button.btn.parts-fold-toggle",
    {
      type: "button",
      id: "parts-fold-toggle",
      "data-key": "parts-fold",
      "aria-expanded": String(open),
      "aria-controls": "parts-fold",
      title: copy.fold.toggleTip,
      onClick: () => setOpen(!open),
    },
    icon("eye"),
    h("span", {}, copy.fold.toggle),
  );
}

function setOpen(on: boolean, refocus = false): void {
  open = on;
  document.getElementById("parts-fold-toggle")?.setAttribute("aria-expanded", String(on));
  drawPartsFold();
  if (on) document.querySelector<HTMLElement>("#parts-fold .fold-pick")?.focus();
  else if (refocus) document.getElementById("parts-fold-toggle")?.focus();
}

/** What a part's row says of its geometry: none in the model, or a stand-in; nothing while the model is unread. */
export function geometryNote(geometry: { drawn: boolean; standIn: boolean } | null): string | null {
  if (!geometry) return null;
  return !geometry.drawn ? copy.fold.noGeometry : geometry.standIn ? copy.fold.standIn : null;
}

/** One part: its select toggle with its number and title, a note when its geometry is missing or a stand-in, and its
 * eye. */
function row(p: { pn: string; title: string }, from: FoldSource): HTMLElement {
  const geometry = from.geometry(p.pn);
  const drawn = geometry?.drawn ?? true;
  const shown = !isHidden(p.pn);
  const note = geometryNote(geometry);
  return h(
    `li.fold-row${isSelected(p.pn) ? ".is-selected" : ""}${drawn ? "" : ".no-geometry"}`,
    { dataset: { pn: p.pn } },
    h(
      "button.fold-pick",
      {
        type: "button",
        "data-key": `fold-pick:${p.pn}`,
        "aria-pressed": String(isSelected(p.pn)),
        title: copy.fold.pickTip(p.pn),
        onClick: (e) => set({ selected: picked(p.pn, adds(e)) }),
      },
      h("span.ref-box", {}, p.pn),
      h("span.fold-title", {}, p.title),
      note ? h("span.fold-note", {}, note) : null,
    ),
    h(
      "button.btn.btn-icon.btn-quiet.fold-eye",
      {
        type: "button",
        "data-key": `fold-vis:${p.pn}`,
        "aria-pressed": String(shown),
        "aria-label": copy.parts.show(p.pn),
        title: shown ? copy.parts.hideTip(p.pn) : copy.parts.showTip(p.pn),
        onClick: () => set({ hidden: withVisibility([p.pn], isHidden(p.pn)) }),
      },
      icon(shown ? "eye" : "eye-off"),
    ),
  );
}

/** Select all, clear the selection, show all and hide all: each a plain button, disabled when it would do nothing. */
function bulk(pns: string[]): HTMLElement {
  const f = copy.fold;
  const button = (key: string, words: string, disabled: boolean, run: () => void) =>
    h("button.btn.fold-bulk-btn", { type: "button", "data-key": `fold:${key}`, disabled, onClick: run }, words);
  return h(
    "div.fold-bulk",
    { role: "group", "aria-label": f.bulk },
    button("select-all", f.selectAll, pns.every(isSelected), () => set({ selected: [...pns] })),
    button("clear", f.clear, state.selected.length === 0, () => set({ selected: [] })),
    button("show-all", f.showAll, !pns.some(isHidden), () => set({ hidden: withVisibility(pns, true) })),
    button("hide-all", f.hideAll, pns.every(isHidden), () => set({ hidden: withVisibility(pns, false) })),
  );
}

/** Where focus goes when the bulk button that had it has disabled itself: the next enabled one of the group, after it,
 * else the one before it, else the close button. Select all, Clear, Show all and Hide all pair up, so a press leaves its
 * opposite next to take the focus; the foldout stays open and Escape still closes it. */
function nextBulk(disabled: HTMLElement): HTMLElement | null {
  const group = disabled.closest(".fold-bulk");
  const all = [...(group?.querySelectorAll<HTMLElement>("button") ?? [])];
  const at = all.indexOf(disabled);
  const enabled = (b: HTMLElement) => !b.matches(":disabled");
  return (
    all.slice(at + 1).find(enabled) ??
    all.slice(0, at).reverse().find(enabled) ??
    document.querySelector<HTMLElement>('#parts-fold [data-key="fold:close"]')
  );
}

/** Draw the foldout into its host in the model's stage, or leave the host empty while it is closed. */
export function drawPartsFold(): void {
  const host = document.getElementById("parts-fold-host");
  if (!host || !source) return;
  const from = source;
  keepFocus(
    host,
    () => {
      if (!open) {
        host.replaceChildren();
        return;
      }
      const parts = from.parts();
      const pns = parts.map((p) => p.pn);
      fill(
        host,
        h(
          "section.parts-fold#parts-fold",
          {
            "aria-labelledby": "parts-fold-title",
            onKeydown: (e) => {
              if (e.key !== "Escape") return;
              e.stopPropagation();
              setOpen(false, true);
            },
          },
          h(
            "div.fold-head",
            {},
            h("h3.fold-heading", { id: "parts-fold-title" }, copy.fold.heading(parts.length)),
            h(
              "button.btn.btn-icon.btn-quiet",
              {
                type: "button",
                "data-key": "fold:close",
                "aria-label": copy.fold.close,
                title: copy.fold.close,
                onClick: () => setOpen(false, true),
              },
              icon("x"),
            ),
          ),
          parts.length ? bulk(pns) : null,
          parts.length
            ? h(
                "ul.fold-list",
                {},
                parts.map((p) => row(p, from)),
              )
            : h("p.muted.fold-empty", {}, copy.fold.none),
        ),
      );
    },
    nextBulk,
  );
}

export function initPartsFold(from: FoldSource): void {
  source = from;
}
