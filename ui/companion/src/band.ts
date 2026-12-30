// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The band at the top of every screen: the project, the stage the flow is at, the live status and the Follow latest
// toggle. Always on screen. The five phases with their stages, and what blocks the next stage, are M6.2c's.

import { copy } from "./copy";
import { announce, byId, fill, h, icon, keepFocus, term } from "./dom";
import { projectName, type RecordModel } from "./record";
import { set, state, subscribe } from "./state";
import { show } from "./timeline";

let rec: RecordModel | null = null;
const model = (): RecordModel => {
  if (!rec) throw new Error("the band is not initialised");
  return rec;
};

/** The title of the stage the flow is at, from the flow's own stage list. */
const stageTitle = (flow: RecordModel["flow"]): string =>
  flow.stages.find((s) => s.id === flow.current)?.title ?? flow.current;

function stage() {
  const { flow } = model();
  return h(
    "p.stage",
    {},
    term(h("span.muted", {}, copy.band.stage), copy.band.stageTip, "stage"),
    " ",
    h("span.stage-title", {}, stageTitle(flow)),
  );
}

function live() {
  const l = copy.live;
  const c = state.connection;
  // The more cautious state wins, so the band never says Live while what it shows may be old or may miss a change:
  // a failed last read of the record first, then a stream that is open but can't tell what the server reads.
  const unavailable = c === "open" && state.degraded;
  const words = state.stale
    ? l.stale
    : unavailable
      ? l.degraded
      : { open: l.open, closed: l.closed, connecting: l.connecting }[c];
  const tip = state.stale ? l.staleTip : c === "closed" ? l.closedTip : unavailable ? l.degradedTip : null;
  const dot = state.stale ? "closed" : unavailable ? "degraded" : c;
  const bits = [
    h(`span.live-dot.live-${dot}`, { "aria-hidden": "true" }),
    tip ? term(words, tip) : h("span", {}, words),
  ];
  if (state.pending) bits.push(h("span.live-build", {}, l.building(state.pending.version)));
  if (state.ready && state.ready !== state.version) {
    bits.push(
      h(
        "button.btn.btn-accent",
        {
          type: "button",
          "data-key": "ready",
          onClick: () => {
            const v = state.ready;
            set({ ready: null });
            if (v) show(v);
            // The pressed button is gone once the version shows: hand focus to the toggle beside it (WCAG 2.4.3).
            requestAnimationFrame(() => document.querySelector<HTMLElement>('[data-key="follow"]')?.focus());
          },
        },
        l.ready(state.ready),
      ),
    );
  }
  bits.push(
    h(
      "button.btn.follow",
      {
        type: "button",
        "data-key": "follow",
        "aria-pressed": String(state.follow),
        title: l.followTip,
        onClick: () => set({ follow: !state.follow }),
      },
      icon(state.follow ? "circle-check" : "circle"),
      h("span", {}, l.follow),
    ),
  );
  return h("div.live", { role: "group", "aria-label": l.label }, bits);
}

function themeSwitch() {
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  return h(
    "button.btn.btn-icon.theme",
    {
      type: "button",
      role: "switch",
      "data-key": "theme",
      "aria-checked": String(dark),
      "aria-label": copy.theme.label,
      title: copy.theme.label,
      onClick: () => {
        root.dataset.theme = dark ? "light" : "dark";
        document.dispatchEvent(new Event("bh:theme"));
        drawBand();
      },
    },
    icon(dark ? "sun" : "moon"),
  );
}

export function drawBand(): void {
  const band = byId("band");
  keepFocus(band, () =>
    fill(
      band,
      h(
        "div.band-top",
        {},
        h("p.brand", {}, h("span.product", {}, copy.product), h("span.project", {}, projectName(model().project))),
        stage(),
        h("div.band-end", {}, live(), themeSwitch()),
      ),
    ),
  );
}

export function initBand(record: RecordModel): void {
  rec = record;
  subscribe((_s, patch) => {
    if (
      ["connection", "degraded", "pending", "ready", "versions", "follow", "version", "stale"].some((k) => k in patch)
    )
      drawBand();
    if (patch.ready) announce(copy.live.released(patch.ready));
  });
  drawBand();
}
