// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The controls that arrange a list of the record column: a Group by and a Sort by choice, and for each group a heading
// with an eye that shows or hides the parts the group stands for on the model. The eye writes the same hidden list
// as a part's own eye (state.ts), so the model, the Parts foldout and the address all follow it.

import { copy } from "./copy";
import { type Child, fill, h, icon } from "./dom";
import { isHidden, set, withVisibility } from "./state";

export interface Choice<T extends string> {
  value: T;
  label: string;
}

/** A labelled choice of one of `options`: its label is always there, never a placeholder. */
function choice<T extends string>(
  key: string,
  label: string,
  options: readonly Choice<T>[],
  value: T,
  on: (v: T) => void,
) {
  return h(
    "label.field",
    {},
    h("span.field-label", {}, label),
    h(
      "select.select",
      {
        "data-key": key,
        onChange: (e) => {
          const picked = options.find((o) => o.value === (e.target as HTMLSelectElement).value);
          if (picked) on(picked.value);
        },
      },
      options.map((o) => h("option", { value: o.value, selected: o.value === value ? true : null }, o.label)),
    ),
  );
}

/** The Group by and Sort by choices of a list. */
export function arrangeBar<G extends string, S extends string>(spec: {
  groups: readonly Choice<G>[];
  group: G;
  onGroup: (g: G) => void;
  sorts: readonly Choice<S>[];
  sort: S;
  onSort: (s: S) => void;
}): HTMLElement {
  return h(
    "div.arrange-bar",
    { role: "group", "aria-label": copy.arrange.label },
    choice("arrange:group", copy.arrange.group, spec.groups, spec.group, spec.onGroup),
    choice("arrange:sort", copy.arrange.sort, spec.sorts, spec.sort, spec.onSort),
  );
}

/** The eye of a group: pressed while every part it stands for shows on the model, mixed while some are hidden. */
function syncGroupEye(btn: HTMLElement): void {
  const pns = (btn.dataset.pns ?? "").split(",").filter(Boolean);
  const hidden = pns.filter(isHidden).length;
  const pressed = hidden === 0 ? "true" : hidden === pns.length ? "false" : "mixed";
  const label = btn.dataset.label ?? "";
  btn.setAttribute("aria-pressed", pressed);
  btn.title = pressed === "true" ? copy.arrange.hideTip(label, pns.length) : copy.arrange.showTip(label, pns.length);
  fill(btn, icon(pressed === "false" ? "eye-off" : "eye"));
}

/** Bring every group eye under `root` up to the hidden parts, without redrawing the list. */
export function syncGroupEyes(root: ParentNode): void {
  for (const btn of root.querySelectorAll<HTMLElement>("button[data-vis-group]")) syncGroupEye(btn);
}

/** A group's heading: what the group is, how many it holds, and an eye for its parts. With no part to stand for, the
 * group has no eye. `name` is the group in words, for the eye's name. */
export function groupBar(spec: { key: string; name: string; heading: Child; count: string; pns: readonly string[] }) {
  const eye = spec.pns.length
    ? h("button.btn.btn-icon.btn-quiet.group-eye", {
        type: "button",
        "data-key": `group-vis:${spec.key}`,
        "data-vis-group": spec.key,
        "data-pns": spec.pns.join(","),
        "data-label": spec.name,
        "aria-label": copy.arrange.eye(spec.name),
        onClick: () => set({ hidden: withVisibility([...spec.pns], spec.pns.some(isHidden)) }),
      })
    : null;
  if (eye) syncGroupEye(eye);
  return h(
    "div.group-bar",
    {},
    h("h4.group-heading", {}, spec.heading, " ", h("span.muted.group-count", {}, spec.count)),
    eye,
  );
}
