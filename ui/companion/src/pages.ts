// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The pages that replace the workbench under the band (design-v8.8-m6 §M6.2): Brief, spec.md and the requirements with
// their credit; Design, the decisions with their status and approval, and no concept cards (O30); Develop and verify,
// every saved version with the tally of its kept build's checks; and the flow view, the stages and transitions of the
// flow with the current stage marked and each unmet condition. Each reads the newest saved version, as the band does.
// A page's reads are adopted only while it is still the page asked for and no newer draw started, so a late answer
// never paints over a newer page. The workbench button or Escape goes back.

import type { ServeDecision, ServeRequirement } from "./adapter/contract";
import { getDecisions, getFiles, getRequirements, getText } from "./adapter/api";
import { copy } from "./copy";
import { byId, type Child, emptyState, errorState, fill, h, icon, skeleton, status } from "./dom";
import { edgesOf, stageTitle, unmet } from "./flow";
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

const TITLE: Record<Page, string> = {
  brief: copy.phases.titles.brief,
  design: copy.phases.titles.design,
  develop: copy.phases.titles.develop,
  flow: copy.flow.title,
};

/** The newest saved version, which the phase pages read. */
function newest(): string {
  const v = latestOf(model());
  if (!v) throw new Error(copy.page.noVersion);
  return v.version;
}

function requirementRow(r: ServeRequirement) {
  const c = copy.brief;
  const credit = r.outcome.credit;
  return h(
    "tr.requirement",
    { "data-requirement": r.id, "data-credit": credit },
    h("th", { scope: "row" }, r.id),
    h("td.prose", {}, r.requirement.text),
    h("td", {}, c.priority[r.requirement.priority]),
    h(
      "td",
      {},
      status(CREDIT_KIND[credit], c.credit[credit]),
      r.outcome.credit === "unknown" ? h("p.muted.credit-why", {}, r.outcome.message) : null,
    ),
  );
}

async function briefPage(): Promise<Child[]> {
  const version = newest();
  const c = copy.brief;
  const [files, req] = await Promise.all([getFiles(version), getRequirements(version)]);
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
      req.build_commit === null ? h("p.muted", {}, c.noBuild(version)) : null,
      req.requirements.length
        ? h(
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
            h("tbody", {}, req.requirements.map(requirementRow)),
          )
        : emptyState(c.none(version)),
    ),
  ];
}

function decisionRow(d: ServeDecision) {
  const c = copy.design;
  const { decision } = d;
  const approval = decision.approval;
  return h(
    "tr.decision",
    { "data-decision": decision.id, "data-status": decision.status },
    h("th", { scope: "row" }, decision.id),
    h("td.prose", {}, decision.title),
    h("td", {}, c.status[decision.status]),
    h(
      "td",
      { "data-approval": approval ? approval.status : "none" },
      approval ? c.approved(c.status[approval.status], approval.by, approval.at) : h("span.muted", {}, c.noApproval),
    ),
    h("td", {}, decision.date),
  );
}

async function designPage(): Promise<Child[]> {
  const version = newest();
  const c = copy.design;
  const { decisions } = await getDecisions(version);
  return [
    h("p.muted.page-of", {}, copy.page.of(version)),
    h(
      "section.page-section.design-decisions",
      { "aria-labelledby": "dr-title" },
      h("h2.page-heading", { id: "dr-title" }, c.decisions(decisions.length)),
      h("p.muted", {}, c.approvalNote),
      decisions.length
        ? h(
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
          )
        : emptyState(c.none(version)),
    ),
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
              v.build
                ? COUNTED.map((k) => h("td.num", { "data-count": k }, String(v.build?.counts[k] ?? 0)))
                : h("td.muted", { colspan: String(COUNTED.length) }, c.noBuild),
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
      h("h2.page-heading", { id: "flow-unmet-title" }, f.unmet(open.length)),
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
        : h("p.muted", {}, f.noneUnmet(here)),
    ),
  ];
}

const RENDER: Record<Page, () => Child[] | Promise<Child[]>> = {
  brief: briefPage,
  design: designPage,
  develop: developPage,
  flow: flowPage,
};

/** Draw the page the state asks for, or show the workbench again. */
async function drawPage(): Promise<void> {
  const main = byId("main");
  const el = byId("page");
  generation += 1;
  const mine = generation;
  const page = state.page;
  main.hidden = page !== null;
  el.hidden = page === null;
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
  let content: Child[];
  try {
    content = await RENDER[page]();
  } catch (err) {
    if (mine !== generation) return;
    fill(
      body,
      errorState(title, err instanceof Error ? err.message : String(err), () => void drawPage()),
    );
    body.removeAttribute("aria-busy");
    return;
  }
  if (mine !== generation) return;
  fill(body, content);
  body.removeAttribute("aria-busy");
}

/** Escape on a page goes back to the workbench, unless it closed a definition or a popover first. */
function escKey(e: KeyboardEvent): void {
  if (e.key !== "Escape" || !state.page || e.defaultPrevented) return;
  e.preventDefault();
  set({ page: null });
}

export function initPages(record: RecordModel): void {
  rec = record;
  subscribe((_s, patch) => {
    // A page is drawn again when it changes, and when the record was read again while one is open.
    if ("page" in patch || (patch.versions && state.page)) {
      const opened = "page" in patch && state.page !== null;
      void drawPage().then(() => {
        if (opened) document.getElementById("page-title")?.focus();
      });
    }
  });
  document.addEventListener("keydown", escKey);
  if (state.page) void drawPage();
}
