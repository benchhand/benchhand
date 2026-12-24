// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version timeline under the model: one step per version, v1 to the latest. A step shows the version
// number, whether it has a 3D model, its worst check status (status.ts, as its Checks rows show it) and any approval
// recorded on it. Choosing a step
// shows that version and compares it with the version before it that has a model. The steps are one radio
// group: Tab enters at the shown version, the arrow keys move, Home and End jump.

import type { Version } from "./adapter/types";
import { copy } from "./copy";
import { byId, fill, h, keepFocus } from "./dom";
import { byLabel, previousModel, type RecordModel, versionStatus } from "./record";
import { set, state, subscribe } from "./state";
import { STATUS_KIND } from "./status";

let rec: RecordModel | null = null;
const model = (): RecordModel => {
  if (!rec) throw new Error("the timeline is not initialised");
  return rec;
};
const host = () => byId("timeline");

/** A step's status shape: the same as its version's Checks rows (status.ts). */
const stepKind = (v: Version) => STATUS_KIND[versionStatus(v)];

/** Show a version, compared with the version before it that has a model, unless the owner turned the compare off. */
export function show(label: string): void {
  const v = byLabel(model(), label);
  if (!v) return;
  set({ version: label, base: state.noCompare ? null : (previousModel(model(), v)?.label ?? null), selected: [] });
}

function stepName(v: Version): string {
  const bits = [v.glb ? copy.timeline.model : copy.timeline.noModel, copy.status[stepKind(v)]];
  for (const g of v.gate_events.filter((e) => e.state === "approved")) {
    bits.push(copy.timeline.gate(g.gate, g.state, g.decision));
  }
  if (v.label === state.base) bits.push(copy.timeline.base);
  return copy.timeline.stepName(v.label, bits);
}

function step(v: Version): HTMLElement {
  const shown = v.label === state.version;
  const approved = v.gate_events.some((e) => e.state === "approved");
  const classes = [
    `result-${stepKind(v)}`,
    v.glb ? "has-model" : "",
    v.label === state.base ? "is-base" : "",
    approved ? "has-gate" : "",
  ].filter(Boolean);
  return h(
    `button.step.${classes.join(".")}`,
    {
      type: "button",
      role: "radio",
      "aria-checked": String(shown),
      tabindex: shown ? "0" : "-1",
      "aria-label": stepName(v),
      title: stepName(v),
      dataset: { v: v.label },
      onClick: () => show(v.label),
    },
    h("span.step-model", { "aria-hidden": "true" }),
    h("span.step-n", { "aria-hidden": "true" }, String(v.number)),
    h("span.step-result", { "aria-hidden": "true" }),
  );
}

function pendingStep(): HTMLElement | null {
  if (!state.pending) return null;
  return h(
    "span.step.is-pending",
    {
      role: "img",
      "aria-label": copy.timeline.building(state.pending.version),
      title: copy.timeline.building(state.pending.version),
      style: { "--progress": `${state.pending.percent}%` },
    },
    h("span.step-model", { "aria-hidden": "true" }),
    h("span.step-n", { "aria-hidden": "true" }, state.pending.version.replace(/^v/, "")),
    h("span.step-result", { "aria-hidden": "true" }),
  );
}

function onKey(e: KeyboardEvent): void {
  const list = model().versions;
  const i = list.findIndex((v) => v.label === state.version);
  const to = {
    ArrowLeft: i - 1,
    ArrowUp: i - 1,
    ArrowRight: i + 1,
    ArrowDown: i + 1,
    Home: 0,
    End: list.length - 1,
  }[e.key];
  if (to === undefined) return;
  e.preventDefault();
  const next = list[Math.max(0, Math.min(list.length - 1, to))];
  if (!next) return;
  show(next.label);
  requestAnimationFrame(() => host().querySelector<HTMLElement>(`[data-v="${next.label}"]`)?.focus());
}

const keepShownInView = () =>
  host().querySelector('[aria-checked="true"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });

export function drawTimeline(): void {
  const list = model().versions;
  keepFocus(host(), () =>
    fill(
      host(),
      h("h2.visually-hidden", { id: "timeline-label" }, copy.timeline.label),
      h(
        "div.steps",
        { role: "radiogroup", "aria-labelledby": "timeline-label", onKeydown: onKey },
        list.map(step),
        pendingStep(),
      ),
    ),
  );
  // Under 1440 the steps can outrun the row: keep the shown version in view.
  keepShownInView();
}

export function initTimeline(record: RecordModel): void {
  rec = record;
  // The record column's handle and the window change the row's width: keep the shown version in view.
  new ResizeObserver(keepShownInView).observe(host());
  subscribe((_s, patch) => {
    if ("version" in patch || "base" in patch || "pending" in patch || "versions" in patch) drawTimeline();
  });
  drawTimeline();
}
