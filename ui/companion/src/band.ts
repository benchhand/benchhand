// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The band at the top of every screen: the project, the stage the flow is at, how many conditions out of it are unmet
// with a popover of each and its next action, the live status and the Follow latest toggle, and below them the flow's
// one timeline: the five phases as groups, each with its stages inside as steps, in flow order, the ones before the
// current stage marked done (design-v8.8-m6 §M6.2, O31 (b)). Always on screen. A condition is advice (O3): an unmet
// one closes nothing, and the band never says the next stage is blocked. A phase with a page of its own is the link
// to it; a step is not a control, so it is drawn as a point on the line, never as a button.

import { copy } from "./copy";
import { announce, byId, fill, h, icon, keepFocus, term } from "./dom";
import { CONDITION_UNMET, currentStage, evaluated, type Phase, phasesOf, stageTitle, unmet } from "./flow";
import { pageTitle } from "./pages";
import { projectName, type RecordModel } from "./record";
import { type Page, set, state, subscribe } from "./state";
import { show } from "./timeline";

let rec: RecordModel | null = null;
const model = (): RecordModel => {
  if (!rec) throw new Error("the band is not initialised");
  return rec;
};

/** Whether the popover of unmet conditions is open. */
let unmetOpen = false;

/** What the current stage is and what it needs, for the Stage term's definition: its phase, what it writes, and
 * how many conditions out of it are unmet, as far as the read evaluated them. */
function stageDefinition(): string {
  const { flow } = model();
  const at = currentStage(flow);
  const b = copy.band;
  if (!at) return b.noStageTip;
  const needs = !evaluated(flow) ? b.needsUnknown : unmet(flow).length ? b.needs(unmet(flow).length) : b.needsNone;
  return [b.stageIs(at.title, copy.phases.titles[at.phase]), b.writes(at.outputs), needs, b.advice]
    .filter(Boolean)
    .join(" ");
}

function stage() {
  const { flow } = model();
  const at = currentStage(flow);
  return h(
    "p.stage",
    {},
    term(h("span.muted", {}, copy.band.stage), stageDefinition(), "stage"),
    " ",
    h("span.stage-title", {}, at ? at.title : copy.band.noStage),
  );
}

function closeUnmet(refocus: boolean): void {
  unmetOpen = false;
  drawBand();
  if (refocus) document.querySelector<HTMLElement>('[data-key="unmet-toggle"]')?.focus();
}

/** "N conditions unmet", which opens a popover of each condition out of the current stage that fails or is unknown:
 * its code, the stage it leads to, its message and its next action, as flow.guide gave them. Nothing shows when every
 * condition is met, and "Conditions not known" when the read didn't evaluate each of them (flow.ts `evaluated`). */
function unmetItem() {
  const { flow } = model();
  const u = copy.unmet;
  if (!evaluated(flow)) return h("p.unmet-item.unmet-unknown", {}, term(u.notEvaluated, u.notEvaluatedTip, "unmet"));
  const list = unmet(flow);
  if (!list.length) return null;
  const pop = h(
    "div.unmet-pop",
    { id: "unmet-pop", role: "dialog", "aria-labelledby": "unmet-pop-title", hidden: !unmetOpen },
    h("p.unmet-pop-title", { id: "unmet-pop-title" }, u.title(stageTitle(flow, flow.current))),
    h("p.muted.unmet-note", {}, u.note),
    h(
      "ul.unmet-lines",
      {},
      list.map((c) =>
        h(
          "li.unmet-line",
          { "data-code": CONDITION_UNMET, "data-pointer": c.pointer, "data-result": c.result },
          h(
            "p.unmet-head",
            {},
            h("span.code", {}, CONDITION_UNMET),
            h("span.muted", {}, u.to(stageTitle(flow, c.to))),
            h("span.unmet-result", {}, u.result[c.result === "fail" ? "fail" : "unknown"]),
          ),
          h("p.unmet-message", {}, c.message),
          c.reason ? h("p.muted.unmet-reason", {}, c.reason) : null,
          h("p.unmet-next", {}, h("span.muted", {}, u.next), " ", h("code.unmet-next-action", {}, c.next)),
        ),
      ),
    ),
  );
  return h(
    "div.unmet-item",
    {
      onKeydown: (e) => {
        if (e.key === "Escape" && unmetOpen) {
          e.stopPropagation();
          closeUnmet(true);
        }
      },
    },
    h(
      "button.btn.unmet-status",
      {
        type: "button",
        "data-key": "unmet-toggle",
        "aria-expanded": String(unmetOpen),
        "aria-controls": "unmet-pop",
        "aria-haspopup": "dialog",
        onClick: () => {
          unmetOpen = !unmetOpen;
          drawBand();
        },
      },
      icon("triangle-alert"),
      h("span", {}, u.status(list.length)),
    ),
    pop,
  );
}

/** A control that opens a page in place of the workbench, and marks the one open. */
function pageLink(page: Page, label: string, tip: string, ...children: (HTMLElement | string)[]) {
  return h(
    "button.phase-open",
    {
      type: "button",
      "data-key": `page:${page}`,
      "aria-current": state.page === page ? "page" : null,
      title: tip,
      "aria-label": label,
      onClick: () => set({ page: state.page === page ? null : page }),
    },
    ...children,
  );
}

/** A phase's name: the full title, and on a phone, where the strip is five across, a short one for the eye alone. */
const phaseTitle = (phase: Phase) =>
  h(
    "span.phase-title",
    {},
    h("span.phase-long", {}, copy.phases.titles[phase]),
    h("span.phase-short", { "aria-hidden": "true" }, copy.phases.short[phase]),
  );

/** The phases with a page of their own, and the page each opens. */
const PAGE_OF: Partial<Record<Phase, Page>> = { brief: "brief", design: "design", develop: "develop" };

/** A step's place against the current stage: done before it, the current one, or still to come. */
function stepState(flow: RecordModel["flow"], id: string): "done" | "current" | "next" {
  const at = flow.stages.findIndex((s) => s.id === flow.current);
  const here = flow.stages.findIndex((s) => s.id === id);
  if (here === at) return "current";
  return at >= 0 && here < at ? "done" : "next";
}

/** The flow's timeline: the five phases, each with the stages of the flow that belong to it in flow order as its
 * steps, the current one marked. */
function phases() {
  const { flow } = model();
  const at = currentStage(flow);
  const p = copy.phases;
  return h(
    "div.phases-row",
    {},
    h(
      "ol.phases",
      { "aria-label": p.label },
      phasesOf(flow).map(({ phase, stages }) => {
        const title = p.titles[phase];
        const page = PAGE_OF[phase];
        const here = at?.phase === phase;
        return h(
          `li.phase${here ? ".is-current" : ""}`,
          { "data-phase": phase, "aria-current": here ? "step" : null },
          page ? pageLink(page, title, p.openTip(title), phaseTitle(phase)) : phaseTitle(phase),
          stages.length
            ? h(
                "ol.phase-stages",
                {},
                stages.map((s) => {
                  const where = stepState(flow, s.id);
                  return h(
                    `li.phase-stage.is-${where}`,
                    { "data-stage": s.id, "aria-current": where === "current" ? "step" : null },
                    h("span.step-dot", { "aria-hidden": "true" }),
                    h("span.step-title", {}, s.title),
                    where === "next" ? null : h("span.visually-hidden", {}, ` · ${p[where]}`),
                  );
                }),
              )
            : h("p.muted.phase-empty", {}, p.noStage),
        );
      }),
    ),
  );
}

function live() {
  const l = copy.live;
  const c = state.connection;
  // The more cautious state wins, so the band never says Live while what it shows may be old or may miss a change:
  // a failed last read of the record first, then a failed last read of the open page, then a stream that is open but
  // can't tell what the server reads.
  const unavailable = c === "open" && state.degraded;
  const pageFailed = state.page && state.pageError ? copy.load.error(pageTitle(state.page)) : null;
  const words = state.stale
    ? l.stale
    : (pageFailed ?? (unavailable ? l.degraded : { open: l.open, closed: l.closed, connecting: l.connecting }[c]));
  const tip = state.stale
    ? l.staleTip
    : pageFailed
      ? l.pageFailedTip
      : c === "closed"
        ? l.closedTip
        : unavailable
          ? l.degradedTip
          : null;
  const dot = state.stale || pageFailed ? "closed" : unavailable ? "degraded" : c;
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
        unmetItem(),
        h("div.band-end", {}, live(), themeSwitch()),
      ),
      phases(),
    ),
  );
}

export function initBand(record: RecordModel): void {
  rec = record;
  subscribe((_s, patch) => {
    if (
      [
        "connection",
        "degraded",
        "pending",
        "ready",
        "versions",
        "follow",
        "version",
        "stale",
        "page",
        "pageError",
      ].some((k) => k in patch)
    )
      drawBand();
    if (patch.ready) announce(copy.live.released(patch.ready));
  });
  drawBand();
  // A press outside the popover of unmet conditions closes it.
  document.addEventListener(
    "pointerdown",
    (e) => {
      if (unmetOpen && !(e.target instanceof Element && e.target.closest(".unmet-item"))) closeUnmet(false);
    },
    true,
  );
}
