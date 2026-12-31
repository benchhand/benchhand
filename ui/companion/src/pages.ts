// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The pages that replace the workbench under the band (design-v8.8-m6 §M6.2): Brief, spec.md and the requirements with
// their credit; Design, the decisions with their status and approval, and each exploration's rounds with their concepts (M6.10d); Develop and verify,
// every saved version with the tally of its kept build's checks; and the flow view, the stages and transitions of the
// flow with the current stage marked and each unmet condition. Each reads the newest saved version, as the band does.
// A page's reads are adopted only while it is still the page asked for and no newer draw started, so a late answer
// never paints over a newer page. A read of the record that fails (main.ts `reread`, `state.stale`) or a feed that is
// degraded draws the open page again, so a pending draw adopts nothing: while the record is stale a page shows the
// failure and nothing as current, and while the feed is degraded no credit or tally. A page read that fails is the
// band's too (`state.pageError`), so it never says Live over it. The workbench button or Escape goes back.

import type { ServeDecision, ServeRequirement, ServeVersion } from "./adapter/contract";
import { getDecisions, getExploration, getExplorations, getFiles, getRequirements, getText } from "./adapter/api";
import { copy } from "./copy";
import { byId, type Child, emptyState, errorState, fill, h, icon, reflowing, skeleton, status } from "./dom";
import { explorationView } from "./explorations";
import { edgesOf, evaluated, stageTitle, unmet } from "./flow";
import { explorationSection } from "./rounds";
import { latestOf, type RecordModel } from "./record";
import { type Page, set, state, subscribe } from "./state";
import { CREDIT_KIND } from "./status";
import { show } from "./timeline";

let rec: RecordModel | null = null;
const model = (): RecordModel => {
  if (!rec) throw new Error("the pages are not initialised");
  return rec;
};

/** Counts every draw: a draw whose reads finish after a newer one started adopts nothing. */
let generation = 0;

/** What the stale state's button runs: read the record again (main.ts `reread`). */
let retry: () => void = () => {};

const TITLE: Record<Page, string> = {
  brief: copy.phases.titles.brief,
  design: copy.phases.titles.design,
  develop: copy.phases.titles.develop,
  flow: copy.flow.title,
};
/** The title of a page, as its heading and the band say it. */
export const pageTitle = (page: Page): string => TITLE[page];

/** The newest saved version, which the phase pages read. */
function newest(): ServeVersion {
  const v = latestOf(model());
  if (!v) throw new Error(copy.page.noVersion);
  return v;
}

/** A requirement's row; its credit only when `confirmed`, else "Not confirmed" in no credit's colour. */
function requirementRow(r: ServeRequirement, confirmed: boolean) {
  const c = copy.brief;
  const credit = r.outcome.credit;
  return h(
    "tr.requirement",
    { "data-requirement": r.id, "data-credit": confirmed ? credit : "unconfirmed" },
    h("th", { scope: "row" }, r.id),
    h("td.prose", {}, r.requirement.text),
    h("td", {}, c.priority[r.requirement.priority]),
    confirmed
      ? h(
          "td",
          {},
          status(CREDIT_KIND[credit], c.credit[credit]),
          credit === "unknown" ? h("p.muted.credit-why", {}, r.outcome.message) : null,
        )
      : h("td", {}, status("nodata", c.unconfirmed)),
  );
}

async function briefPage(): Promise<Child[]> {
  const shown = newest();
  const version = shown.version;
  const c = copy.brief;
  const [files, req] = await Promise.all([getFiles(version), getRequirements(version)]);
  // Credit is the evaluation of one build: it shows only when the requirements' build is the kept build the record
  // names for this version, by commit, never by version label, and while the feed can tell what the server reads.
  const kept = shown.build?.build_commit ?? null;
  const unconfirmed = state.degraded
    ? c.degraded
    : req.build_commit === kept
      ? null
      : req.build_commit === null || kept === null
        ? c.buildDisagree(version)
        : c.otherBuild(version);
  // spec.md is read only when the version's tree lists it: a file the listing names that doesn't load is an error,
  // never an empty brief.
  const listed = files.files.some((f) => f.path === "spec.md");
  const spec = listed ? await getText(version, "spec.md") : null;
  return [
    h("p.muted.page-of", {}, copy.page.of(version)),
    h(
      "section.page-section.brief-spec",
      { "aria-labelledby": "spec-title" },
      h("h2.page-heading", { id: "spec-title" }, c.spec),
      spec === null ? emptyState(c.noSpec(version)) : h("pre.spec-text", {}, spec),
    ),
    h(
      "section.page-section.brief-requirements",
      { "aria-labelledby": "req-title" },
      h("h2.page-heading", { id: "req-title" }, c.requirements(req.requirements.length)),
      req.build_commit === null && kept === null ? h("p.muted", {}, c.noBuild(version)) : null,
      unconfirmed ? h("p.muted.credit-note", {}, unconfirmed) : null,
      req.requirements.length
        ? reflowing(
            h(
              "table.data.req-table",
              {},
              h(
                "thead",
                {},
                h(
                  "tr",
                  {},
                  h("th", { scope: "col" }, c.cols.id),
                  h("th", { scope: "col" }, c.cols.text),
                  h("th", { scope: "col" }, c.cols.priority),
                  h("th", { scope: "col" }, c.cols.credit),
                ),
              ),
              h(
                "tbody",
                {},
                req.requirements.map((r) => requirementRow(r, unconfirmed === null)),
              ),
            ),
          )
        : emptyState(c.none(version)),
    ),
  ];
}

/** What a decision's approval says, from the server's reading of it (serve/decisions `approval`), never the file's. */
function approvalText(d: ServeDecision): Child {
  const c = copy.design;
  const { approval, status: stated } = d.decision;
  if (d.approval === "valid" && approval) return c.approved(c.status[approval.status], approval.by, approval.at);
  if (d.approval === "stale") return c.stale;
  if (d.approval === "missing") return c.missing(c.status[stated]);
  return h("span.muted", {}, c.noApproval);
}

function decisionRow(d: ServeDecision) {
  const c = copy.design;
  const { decision } = d;
  return h(
    "tr.decision",
    { "data-decision": decision.id, "data-status": d.status },
    h("th", { scope: "row" }, decision.id),
    h("td.prose", {}, decision.title),
    h("td", {}, c.status[d.status]),
    h("td", { "data-approval": d.approval }, approvalText(d)),
    h("td", {}, decision.date),
  );
}

/** How many explorations the Design page reads: each is a request of its own, and the page says when it shows fewer. */
const EXPLORATIONS_READ = 8;

async function explorationsSection(version: string): Promise<Child> {
  const c = copy.design;
  const { explorations } = await getExplorations(version);
  const read = explorations.slice(0, EXPLORATIONS_READ);
  const views = (await Promise.all(read.map((e) => getExploration(version, e.id)))).map(explorationView);
  return h(
    "section.page-section.design-explorations",
    { "aria-labelledby": "ex-title" },
    h("h2.page-heading", { id: "ex-title" }, c.explorations(explorations.length)),
    explorations.length > read.length ? h("p.muted", {}, c.explorationsCut(read.length, explorations.length)) : null,
    views.length ? views.map(explorationSection) : emptyState(c.noExplorations(version)),
  );
}

async function designPage(): Promise<Child[]> {
  const { version } = newest();
  const c = copy.design;
  const [{ decisions }, explorations] = await Promise.all([getDecisions(version), explorationsSection(version)]);
  return [
    h("p.muted.page-of", {}, copy.page.of(version)),
    h(
      "section.page-section.design-decisions",
      { "aria-labelledby": "dr-title" },
      h("h2.page-heading", { id: "dr-title" }, c.decisions(decisions.length)),
      h("p.muted", {}, c.approvalNote),
      decisions.length
        ? reflowing(
            h(
              "table.data.dr-table",
              {},
              h(
                "thead",
                {},
                h(
                  "tr",
                  {},
                  (["id", "title", "status", "approval", "date"] as const).map((k) =>
                    h("th", { scope: "col" }, c.cols[k]),
                  ),
                ),
              ),
              h("tbody", {}, decisions.map(decisionRow)),
            ),
          )
        : emptyState(c.none(version)),
    ),
    explorations,
  ];
}

const COUNTED = ["pass", "fail", "warn", "unknown", "not_applicable"] as const;

function developPage(): Child[] {
  const c = copy.develop;
  const rows = [...model().versions].reverse();
  const open = (label: string) => {
    set({ page: null });
    show(label);
  };
  return [
    h(
      "section.page-section.iterations",
      { "aria-labelledby": "iterations-title" },
      h("h2.page-heading", { id: "iterations-title" }, c.heading(rows.length)),
      h(
        "table.data.iterations-table",
        {},
        h("caption.visually-hidden", {}, c.caption),
        h(
          "thead",
          {},
          h(
            "tr",
            {},
            h("th", { scope: "col" }, c.version),
            COUNTED.map((k) => h("th.end", { scope: "col" }, c.cols[k])),
          ),
        ),
        h(
          "tbody",
          {},
          rows.map((v) =>
            h(
              "tr.iteration",
              { "data-version": v.version },
              h(
                "th",
                { scope: "row" },
                h(
                  "button.iteration-open",
                  {
                    type: "button",
                    "data-key": `iteration:${v.version}`,
                    "aria-label": c.open(v.version),
                    onClick: () => open(v.version),
                  },
                  h("span", {}, v.version),
                  icon("arrow-up-right"),
                ),
              ),
              !v.build
                ? h("td.muted", { colspan: String(COUNTED.length) }, c.noBuild)
                : state.degraded
                  ? h("td.muted.tally-unconfirmed", { colspan: String(COUNTED.length) }, c.unconfirmed)
                  : COUNTED.map((k) => h("td.num", { "data-count": k }, String(v.build?.counts[k] ?? 0))),
            ),
          ),
        ),
      ),
    ),
  ];
}

function flowPage(): Child[] {
  const { flow } = model();
  const f = copy.flow;
  const edges = edgesOf(flow);
  const open = unmet(flow);
  const known = evaluated(flow);
  const here = stageTitle(flow, flow.current);
  return [
    h(
      "section.page-section.flow-stages",
      { "aria-labelledby": "flow-stages-title" },
      h("h2.page-heading", { id: "flow-stages-title" }, f.stages(flow.stages.length)),
      h(
        "ol.flow-stage-list",
        {},
        flow.stages.map((s) =>
          h(
            `li.flow-stage${s.id === flow.current ? ".is-current" : ""}`,
            { "data-stage": s.id, "data-phase": s.phase, "aria-current": s.id === flow.current ? "step" : null },
            h("span.flow-stage-title", {}, s.title),
            h("span.muted", {}, copy.phases.titles[s.phase]),
            s.id === flow.current ? h("span.flow-current", {}, f.current) : null,
          ),
        ),
      ),
    ),
    h(
      "section.page-section.flow-edges",
      { "aria-labelledby": "flow-edges-title" },
      h("h2.page-heading", { id: "flow-edges-title" }, f.transitions(edges.length)),
      h(
        "ol.flow-edge-list",
        {},
        edges.map((e) =>
          h(
            `li.flow-edge${e.from === flow.current ? ".is-out" : ""}`,
            { "data-from": e.from, "data-to": e.to, "data-transition": String(e.index) },
            h("span.flow-edge-title", {}, f.edge(stageTitle(flow, e.from), stageTitle(flow, e.to))),
            e.conditions.length
              ? h(
                  "ul.flow-conditions",
                  {},
                  e.conditions.map((c) =>
                    h(
                      "li.flow-condition",
                      { "data-pointer": c.pointer, "data-result": c.result },
                      c.result === "pass"
                        ? h("span.flow-met", {}, f.met)
                        : h("span.flow-unmet", {}, copy.unmet.result[c.result]),
                      " ",
                      h("span", {}, c.message),
                    ),
                  ),
                )
              : null,
          ),
        ),
      ),
    ),
    h(
      "section.page-section.flow-unmet",
      { "aria-labelledby": "flow-unmet-title" },
      h("h2.page-heading", { id: "flow-unmet-title" }, known ? f.unmet(open.length) : f.unmetUnknown),
      known ? null : h("p.muted.flow-not-evaluated", {}, f.notEvaluated(here)),
      open.length
        ? h(
            "ul.flow-unmet-list",
            {},
            open.map((c) =>
              h(
                "li.flow-unmet-line",
                { "data-pointer": c.pointer, "data-result": c.result },
                h("p.unmet-message", {}, c.message),
                c.reason ? h("p.muted", {}, c.reason) : null,
                h("p", {}, h("span.muted", {}, copy.unmet.next), " ", h("code", {}, c.next)),
              ),
            ),
          )
        : known
          ? h("p.muted", {}, f.noneUnmet(here))
          : null,
    ),
  ];
}

const RENDER: Record<Page, () => Child[] | Promise<Child[]>> = {
  brief: briefPage,
  design: designPage,
  develop: developPage,
  flow: flowPage,
};

/** The page whose draw last started, so a failure of another page's read is not this one's. */
let drawing: Page | null = null;

/** Draw the page the state asks for, or show the workbench again. `focus` moves focus to the page's title as it opens,
 * before any read, so no read that answers later moves it. Only the newest draw adopts what it read, says the page
 * failed, or clears that. */
async function drawPage(focus = false): Promise<void> {
  const main = byId("main");
  const el = byId("page");
  generation += 1;
  const mine = generation;
  const page = state.page;
  main.hidden = page !== null;
  el.hidden = page === null;
  if (page !== drawing && state.pageError) set({ pageError: null });
  drawing = page;
  if (!page) {
    fill(el);
    document.title = copy.docTitle;
    // The model was hidden: let it size its canvas again.
    window.dispatchEvent(new Event("resize"));
    return;
  }
  const title = TITLE[page];
  const body = h(`div.page-body.page-${page}`, { "aria-busy": "true" }, skeleton(6));
  fill(
    el,
    h(
      "div.page-head",
      {},
      h(
        "button.btn.btn-quiet.page-back",
        {
          type: "button",
          "data-key": "page-back",
          "aria-keyshortcuts": "Escape",
          title: copy.page.backTip,
          onClick: () => set({ page: null }),
        },
        icon("arrow-left"),
        h("span", {}, copy.page.back),
      ),
      h("h1.page-title", { id: "page-title", tabindex: "-1" }, title),
    ),
    body,
  );
  el.setAttribute("aria-labelledby", "page-title");
  document.title = copy.page.docTitle(title);
  if (focus) document.getElementById("page-title")?.focus();
  // The record could not be read again: what a page would show of it is not current, so it shows the failure.
  if (state.stale) {
    fill(body, errorState(copy.load.record, state.stale, retry));
    body.removeAttribute("aria-busy");
    return;
  }
  let content: Child[];
  try {
    content = await RENDER[page]();
  } catch (err) {
    if (mine !== generation) return;
    const why = err instanceof Error ? err.message : String(err);
    fill(
      body,
      errorState(title, why, () => void drawPage()),
    );
    body.removeAttribute("aria-busy");
    set({ pageError: why });
    return;
  }
  if (mine !== generation) return;
  fill(body, content);
  body.removeAttribute("aria-busy");
  if (state.pageError) set({ pageError: null });
}

/** Escape on a page goes back to the workbench, unless it closed a definition or a popover first. */
function escKey(e: KeyboardEvent): void {
  if (e.key !== "Escape" || !state.page || e.defaultPrevented) return;
  e.preventDefault();
  set({ page: null });
}

export function initPages(record: RecordModel, reread: () => void): void {
  rec = record;
  retry = reread;
  subscribe((_s, patch) => {
    // A page is drawn again when it changes, and while one is open when the record was read again, a read of it
    // failed, or the feed's state changed: each makes a pending draw's reads out of date.
    const changed = "page" in patch;
    if (changed || (state.page && (patch.versions || "stale" in patch || "degraded" in patch))) {
      void drawPage(changed && state.page !== null);
    }
  });
  document.addEventListener("keydown", escKey);
  if (state.page) void drawPage();
}
