// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// An exploration on the Design page (bead bhn-bn3w.9.30, M6.10d): a strip of its rounds, the open round under it with
// each concept, and on a phone the concepts as a list. The strip is a set of tabs with one tab stop: the arrow keys,
// Home and End move between rounds and open the one they land on. A fate is a word in the page's ink, never a check
// colour: pass, fail and warn are the checks', and a concept's fate is not a check result. A fate is drawn only when the
// round's fates are shown (explorations.ts).

import { copy } from "./copy";
import { type Child, emptyState, fill, h } from "./dom";
import type { ConceptView, ExplorationView, Mark, RoundView, Score } from "./explorations";
import { recordUrl } from "./url";

/** The round each exploration shows, by id, so a draw again (the record changed) keeps the round a person opened. */
const opened = new Map<string, number>();

const c = copy.design;

function scoreLine(score: Score): Child {
  if (score.kind === "total")
    return h("p.concept-score", { "data-score": "total" }, c.score(Math.round(score.percent)));
  if (score.kind === "incomplete")
    return h("p.concept-score.muted", { "data-score": "incomplete" }, c.incomplete(score.scored, score.of));
  return null;
}

function fateLine(concept: ConceptView): Child {
  if (concept.fate === null) return null;
  const words = concept.fate === "merged" && concept.into ? c.mergedInto(concept.into) : c.fate[concept.fate];
  return h("p.concept-fate", {}, h("span.fate", { "data-fate": concept.fate }, words));
}

function breakdown(marks: Mark[], scale: number): Child {
  if (!marks.length) return null;
  return h(
    "details.concept-marks",
    {},
    h("summary", {}, c.breakdown(marks.length)),
    h(
      "dl.marks",
      {},
      marks.map((m) => [
        h("dt", {}, m.label, " ", h("span.muted", {}, `(${c.weight(m.weight)})`)),
        h("dd", { "data-mark": m.id }, m.score === null ? h("span.muted", {}, c.unscored) : c.markOf(m.score, scale)),
      ]),
    ),
  );
}

function sketchOf(concept: ConceptView): Child {
  const src = concept.sketch === null ? null : recordUrl(concept.sketch);
  return h(
    "div.concept-sketch",
    {},
    src
      ? h("img", { src, alt: c.sketchOf(concept.label), loading: "lazy", decoding: "async" })
      : h("span.muted", {}, c.noSketch),
  );
}

function conceptCard(concept: ConceptView, scale: number) {
  return h(
    "li.concept",
    { "data-concept": concept.id, "data-fate": concept.fate ?? "none" },
    sketchOf(concept),
    h(
      "div.concept-body",
      {},
      h("h5.concept-label", {}, concept.label, " ", h("span.muted.concept-id", {}, concept.id)),
      fateLine(concept),
      concept.reason ? h("p.concept-reason", {}, concept.reason) : null,
      concept.summary ? h("p.concept-summary", {}, concept.summary) : null,
    ),
    scoreLine(concept.score),
    breakdown(concept.marks, scale),
  );
}

function roundBody(round: RoundView, scale: number): Child[] {
  const status = round.decision?.status ? c.status[round.decision.status] : null;
  return [
    h("h4.round-title", {}, c.roundOf(round.number, round.title)),
    h(
      "p.muted.round-meta",
      {},
      round.date,
      " · ",
      round.decision ? c.decisionOf(round.decision.id, status) : c.noDecision,
    ),
    round.summary ? h("p.round-summary.prose", {}, round.summary) : null,
    round.fateShown ? null : h("p.muted.fates-hidden", {}, c.fatesHidden(round.decision?.id ?? null)),
    // The count sets the grid: five or six concepts, the most a round keeps open, sit three to a row (bead bhn-mkaqs).
    h(
      "ul.concepts",
      { "data-count": String(round.concepts.length) },
      round.concepts.map((x) => conceptCard(x, scale)),
    ),
  ];
}

/** The round to open: the one a person opened, while the exploration still has it, else the newest. */
function startAt(view: ExplorationView): number {
  const was = opened.get(view.id);
  return view.rounds.some((r) => r.number === was) && was !== undefined ? was : (view.rounds.at(-1)?.number ?? 0);
}

/** One exploration: its title, the strip of its rounds and the open round. */
export function explorationSection(view: ExplorationView): HTMLElement {
  const heading = h("h3.exploration-title", {}, view.title, " ", h("span.muted", {}, view.id));
  if (!view.rounds.length)
    return h("section.exploration", { "data-exploration": view.id }, heading, emptyState(c.noRounds));
  const panel = h("div.round", { role: "tabpanel", id: `round-${view.id}` });
  const tabs = view.rounds.map((r) =>
    h(
      "button.round-tab",
      {
        type: "button",
        role: "tab",
        id: `round-tab-${view.id}-${r.number}`,
        "aria-controls": panel.id,
        "data-round": String(r.number),
        onClick: () => choose(r.number),
      },
      h("span.round-tab-n", {}, c.round(r.number)),
      " ",
      h("span.round-tab-date.muted", {}, r.date),
    ),
  );
  const strip = h(
    "div.round-strip",
    { role: "tablist", "aria-label": c.rounds(view.title, view.rounds.length), onKeydown: onKey },
    tabs,
  );

  /** The round a person asked for: kept, so a draw again shows it. The one a draw opens by itself is not kept. */
  function choose(number: number): void {
    opened.set(view.id, number);
    open(number);
  }

  function open(number: number): void {
    const round = view.rounds.find((r) => r.number === number);
    if (!round) return;
    for (const t of tabs) {
      const on = t.dataset.round === String(number);
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      if (on) panel.setAttribute("aria-labelledby", t.id);
    }
    panel.dataset.round = String(number);
    fill(panel, roundBody(round, view.scale));
  }

  function onKey(e: KeyboardEvent): void {
    const at = Math.max(
      0,
      tabs.findIndex((t) => t.dataset.round === panel.dataset.round),
    );
    const to = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const next = tabs[(to + tabs.length) % tabs.length];
    if (!next) return;
    choose(Number(next.dataset.round));
    next.focus();
  }

  open(startAt(view));
  return h("section.exploration", { "data-exploration": view.id }, heading, strip, panel);
}
