// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version timeline under the model: one step per saved version, oldest first. A step shows the version's place,
// whether it has a 3D model and the tally of its kept build's checks, as words ("3 checks passed, 0 failed") and as a
// mark (status.ts). The tally is not a verdict on the version. Choosing a step
// shows that version and compares it with the version before it that has a model. The steps are one radio
// group: Tab enters at the shown version, the arrow keys move, Home and End jump.

import type { ServeVersion } from "./adapter/contract";
import { copy } from "./copy";
import { byId, errorState, fill, h, keepFocus } from "./dom";
import { byLabel, hasModel, numberOf, previousModel, type RecordModel, versionStatus } from "./record";
import { set, state, subscribe } from "./state";
import { STATUS_KIND } from "./status";

let rec: RecordModel | null = null;
const model = (): RecordModel => {
  if (!rec) throw new Error("the timeline is not initialised");
  return rec;
};
const host = () => byId("timeline");

/** A step's status shape: the same as its version's Checks rows (status.ts). */
const stepKind = (v: ServeVersion) => STATUS_KIND[state.stale ? "unavailable" : versionStatus(v)];

/** Show a version, compared with the version before it that has a model, unless the owner turned the compare off. */
export function show(label: string): void {
  const v = byLabel(model(), label);
  if (!v) return;
  set({ version: label, base: state.noCompare ? null : (previousModel(model(), v)?.version ?? null), selected: [] });
}

function stepName(v: ServeVersion): string {
  // A version gets the tally of its recorded checks, never a verdict word: a pass is one check's result.
  const bits = [
    hasModel(v) ? copy.timeline.model : copy.timeline.noModel,
    v.build ? (state.stale ? copy.timeline.unconfirmed : copy.timeline.tally(v.build.counts)) : copy.timeline.noResult,
  ];
  if (v.version === state.base) bits.push(copy.timeline.base);
  return copy.timeline.stepName(v.version, bits);
}

function step(v: ServeVersion): HTMLElement {
  const shown = v.version === state.version;
  const classes = [
    `result-${stepKind(v)}`,
    hasModel(v) ? "has-model" : "",
    v.version === state.base ? "is-base" : "",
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
      dataset: { v: v.version },
      onClick: () => show(v.version),
    },
    h("span.step-model", { "aria-hidden": "true" }),
    h("span.step-n", { "aria-hidden": "true" }, String(numberOf(model(), v))),
    h("span.step-result", { "aria-hidden": "true" }),
  );
}

function pendingStep(): HTMLElement | null {
  if (!state.pending || byLabel(model(), state.pending.version)) return null;
  return h(
    "span.step.is-pending",
    {
      role: "img",
      "aria-label": copy.timeline.building(state.pending.version),
      title: copy.timeline.building(state.pending.version),
    },
    h("span.step-model", { "aria-hidden": "true" }),
    h("span.step-n", { "aria-hidden": "true" }, String(model().versions.length + 1)),
    h("span.step-result", { "aria-hidden": "true" }),
  );
}

function onKey(e: KeyboardEvent): void {
  const list = model().versions;
  const i = list.findIndex((v) => v.version === state.version);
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
  show(next.version);
  requestAnimationFrame(() =>
    host()
      .querySelector<HTMLElement>(`[data-v="${CSS.escape(next.version)}"]`)
      ?.focus(),
  );
}

const keepShownInView = () =>
  host().querySelector('[aria-checked="true"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });

/** What the stale notice button runs: read the record again. */
let retry: () => void = () => {};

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
      state.stale ? errorState(copy.load.record, state.stale, retry) : null,
    ),
  );
  // Under 1440 the steps can outrun the row: keep the shown version in view.
  keepShownInView();
}

export function initTimeline(record: RecordModel, reread: () => void): void {
  rec = record;
  retry = reread;
  // The record column's handle and the window change the row's width: keep the shown version in view.
  new ResizeObserver(keepShownInView).observe(host());
  subscribe((_s, patch) => {
    if ("version" in patch || "base" in patch || "pending" in patch || "versions" in patch || "stale" in patch)
      drawTimeline();
  });
  drawTimeline();
}
