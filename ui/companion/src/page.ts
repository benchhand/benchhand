// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The pages of the two phases with a record of their own. Brief holds the intent decision and the requirements;
// Choose a design holds the variant decision, the alternatives it weighed with the chosen one marked, any approval
// in that phase whose check results changed since, and the concept study. Each page replaces the workbench under
// the band; Back or Escape returns to it, and the browser's Back does the same.

import { getConcepts, getDecisions, getRequirements } from "./adapter/api";
import type { Decision, ScoreRow, Version } from "./adapter/types";
import { copy } from "./copy";
import { byId, type Child, errorState, fill, fmt, h, icon, skeleton, status } from "./dom";
import { type LightboxItem, lightboxImage } from "./lightbox";
import { type Commit, phaseSummary, type RecordModel } from "./record";
import { type PageName, readHidden, readPage, set, state, subscribe } from "./state";
import { show } from "./timeline";
import { recordUrl } from "./url";

let rec: RecordModel | null = null;
let entered = false; // the page was opened from the workbench, so Back can pop that history entry
let drawn: PageName | null = null;
const model = (): RecordModel => {
  if (!rec) throw new Error("the pages are not initialised");
  return rec;
};

/** A decision title as the page writes it: the record's upper-case gate word ("VARIANT gate") in sentence case. */
const sentenceCase = (t: string): string =>
  t.replace(/^([A-Z])([A-Z]{2,})\b/, (_m, a: string, rest: string) => a + rest.toLowerCase());
const decisionOf = (decisions: Decision[], gateId: string): Decision | undefined => {
  const g = model().flow.gates.find((x) => x.id === gateId);
  const a = [...(g?.history ?? [])].reverse().find((x) => x.state === "approved");
  return a ? decisions.find((d) => d.id === a.decision) : undefined;
};

function decisionBlock(d: Decision | undefined) {
  if (!d) return null;
  return h(
    "section.decision",
    { "aria-labelledby": `dr-${d.id}` },
    h("h2.page-section", { id: `dr-${d.id}` }, sentenceCase(d.title)),
    h("p.muted", {}, copy.brief.decided(d.id, d.date)),
    d.summary ? h("p.prose", {}, d.summary) : null,
    d.refs?.length
      ? h(
          "p.refs",
          {},
          h("span.muted", {}, copy.brief.refs),
          d.refs.map((r) => h("span.chip-ref", {}, r)),
        )
      : null,
  );
}

async function briefPage(): Promise<Child[]> {
  const [{ decisions }, req] = await Promise.all([getDecisions(), getRequirements()]);
  const uc = model().project.use_case ?? {};
  const field = (label: string, value: string | undefined) =>
    value ? [h("dt", {}, label), h("dd.prose", {}, value)] : null;
  const c = copy.brief.cols;
  const priorities: Record<string, string> = copy.brief.priority;
  const methods: Record<string, string> = copy.brief.method;
  return [
    h(
      "div.page-main",
      {},
      decisionBlock(decisionOf(decisions, "intent")),
      uc.purpose?.value || uc.users?.value
        ? h("dl.fields", {}, field(copy.brief.purpose, uc.purpose?.value), field(copy.brief.users, uc.users?.value))
        : null,
    ),
    h(
      "section.page-aside",
      { "aria-labelledby": "req-title" },
      h("h2.page-section", { id: "req-title" }, copy.brief.requirementsOf(req.requirements.length)),
      h(
        "table.data.req-table",
        {},
        h(
          "thead",
          {},
          h(
            "tr",
            {},
            h("th", { scope: "col" }, c.id),
            h("th", { scope: "col" }, c.text),
            h("th", { scope: "col" }, c.priority),
            h("th", { scope: "col" }, c.verified),
          ),
        ),
        h(
          "tbody",
          {},
          req.requirements.map((r) => {
            const method = r.verification?.method;
            return h(
              "tr",
              {},
              h("th", { scope: "row" }, r.id),
              h("td.prose", {}, r.text),
              h("td", {}, priorities[r.priority] ?? r.priority),
              h("td", {}, method ? (methods[method] ?? method) : ""),
            );
          }),
        ),
      ),
    ),
  ];
}

type StaleCommit = Commit & { stale: NonNullable<Commit["stale"]> };

/** A commitment in this phase whose basis the record says changed: an "Out of date" chip that opens the basis
 * items that changed, from `flow.commitments[].invalidations`. */
function staleBlock(c: StaleCommit, decisions: Decision[]) {
  const d = decisions.find((x) => x.id === c.decision);
  const tableId = `stale-list-${c.decision}`;
  const table = h(
    "div.stale-list",
    { id: tableId, hidden: true },
    h("p.muted", {}, copy.phases.staleList(c.stale.version, c.stale.observed)),
    h(
      "ul.stale-items",
      {},
      c.stale.changed.map((x) => h("li", {}, copy.phases.basisItem(x))),
    ),
    h("p.muted", {}, copy.phases.staleAgain),
  );
  const toggle = (e: { currentTarget: HTMLElement }) => {
    const open = e.currentTarget.getAttribute("aria-expanded") !== "true";
    e.currentTarget.setAttribute("aria-expanded", String(open));
    table.hidden = !open;
  };
  return h(
    "section.stale",
    { "aria-labelledby": `stale-${c.decision}` },
    h("h2.page-section", { id: `stale-${c.decision}` }, d ? sentenceCase(d.title) : c.decision),
    h(
      "p.stale-line",
      {},
      h(
        "button.chip-stale",
        {
          type: "button",
          "data-key": `stale-chip:${c.decision}`,
          "aria-expanded": "false",
          "aria-controls": tableId,
          onClick: toggle,
        },
        icon("triangle-alert"),
        h("span", {}, copy.phases.stale),
        icon("chevron-down"),
      ),
    ),
    table,
  );
}

/** One alternative: its name, chosen or not, and the record fields it carries. */
const optionLetter = (name: string): string | null => name.match(/^([A-Z])\b/)?.[1] ?? null;
/** A candidate name as both groups write it: the record letter, a middle dot, then the name ("A · One large knob"). */
const label = (name: string): string => name.replace(/^([A-Z])\s+(?!·)/, "$1 · ");

/** A criterion's short name: the record's criterion up to its first comma or bracket. */
const shortCriterion = (c: string): string => (c.split(/[,(]/)[0] ?? c).trim();

interface Candidate {
  name: string;
  status: "chosen" | "rejected" | "open";
  decision?: string | null;
  key: string;
  score?: number;
  image?: string;
}
interface DesignContext {
  rows: ScoreRow[];
  total: ScoreRow | undefined;
  pictures: LightboxItem[];
}

const num = (v: string | number | undefined): number => Number(v);

/** One candidate: its name and sketch, its decision status, its score with the breakdown, and the scores on the
 * three criteria that weigh most. Every value comes from the record; a candidate shows only what it has. */
function designCard(c: Candidate, ctx: DesignContext) {
  const dr = c.decision ?? null;
  const st =
    c.status === "chosen"
      ? status("pass", copy.choose.chosenIn(dr))
      : c.status === "rejected"
        ? h("span.muted", {}, copy.choose.notChosenIn(dr))
        : h("span.muted", {}, copy.choose.undecided);
  const top =
    c.score === undefined
      ? []
      : ctx.rows
          .filter((r) => r[c.name] !== undefined)
          .map((r, i) => ({ r, i }))
          .sort((x, y) => num(y.r.weight) - num(x.r.weight) || x.i - y.i)
          .slice(0, 3)
          .map((x) => x.r);
  const at = ctx.pictures.findIndex((x) => x.src === c.image);
  return h(
    `li.concept${c.status === "chosen" ? ".is-chosen" : ""}`,
    {},
    c.image && at >= 0 ? lightboxImage(ctx.pictures, at, { width: "320", height: "240" }) : null,
    h("h4.concept-name", {}, label(c.name)),
    h("p.concept-status", {}, st),
    c.score === undefined || !ctx.total ? null : scoreBlock(c, ctx.rows, ctx.total, c.key),
    top.length
      ? h(
          "dl.key-figures",
          { "aria-label": copy.choose.keyFigures(label(c.name)) },
          top.map((r) => [
            h("dt", {}, shortCriterion(r.criterion)),
            h("dd", {}, copy.choose.outOf(fmt(num(r[c.name])))),
          ]),
        )
      : null,
  );
}

function designGroup(id: string, title: string, list: Candidate[], ctx: DesignContext) {
  return h(
    "section.design-group",
    { "aria-labelledby": id },
    h("h3.design-group-title", { id }, title, h("span.muted", {}, ` · ${list.length}`)),
    h(
      "ul.concepts",
      {},
      list.map((c) => designCard(c, ctx)),
    ),
  );
}

async function designPage(): Promise<Child[]> {
  const [{ decisions }, concepts] = await Promise.all([getDecisions(), getConcepts()]);
  const variant = decisionOf(decisions, "variant");
  const ho = concepts.handoff ?? {};
  const dr = variant?.id ?? null;
  // The designs the variant gate weighed: the handoff's variant, then its alternatives with their disposition.
  const variants: Candidate[] = [];
  if (ho.variant) variants.push({ name: ho.variant.label, status: "chosen", decision: dr, key: "v0" });
  for (const [i, a] of (ho.alternatives ?? []).entries()) {
    variants.push({
      name: a.label,
      status: a.disposition === "chosen" ? "chosen" : "rejected",
      decision: dr,
      key: `v${i + 1}`,
    });
  }
  const phase = phaseSummary(model()).find((p) => p.id === "choose");
  const stale = (phase?.commits ?? []).filter((c): c is StaleCommit => c.stale !== null);
  const total = concepts.scoring?.find((s) => s.criterion === "total");
  const rows = (concepts.scoring ?? []).filter((r) => r.criterion !== "total");
  // The concept study: every candidate in its scoring table, best first. No decision in the record names it.
  const study: Candidate[] = total
    ? Object.entries(total)
        .filter(([k]) => k !== "criterion" && k !== "weight")
        .map(([name, score], i) => ({
          name,
          score: Number(score),
          status: "open" as const,
          key: `c${i}`,
          // Only an image the record server serves on the page's origin (url.ts); any other gets no picture.
          image: recordUrl(concepts.images?.find((im) => im.includes(`concept-${optionLetter(name)}-`))) ?? undefined,
        }))
        .sort((a, b) => (b.score ?? 0) - (a.score ?? 0))
    : [];
  const pictures = study
    .filter((x) => x.image)
    .map((x) => ({ src: x.image ?? "", caption: copy.choose.image(label(x.name)) }));
  const ctx: DesignContext = { rows, total, pictures };
  return [
    h(
      "div.page-main",
      {},
      decisionBlock(variant),
      h(
        "section.designs",
        { "aria-labelledby": "designs-title" },
        h("h2.page-section", { id: "designs-title" }, copy.choose.designs(variants.length + study.length)),
        variants.length ? designGroup("variants-title", copy.choose.variants(dr), variants, ctx) : null,
        study.length ? designGroup("study-title", copy.choose.study(concepts.study ?? ""), study, ctx) : null,
      ),
    ),
    stale.length
      ? h(
          "div.page-aside",
          {},
          stale.map((c) => staleBlock(c, decisions)),
        )
      : null,
  ];
}

/** A candidate's score, and a fold with its breakdown: criterion, weight, score and weighted value, then the
 * total. Weighted is weight times score over 5, so the weights' 100 is the most a candidate can reach. */
function scoreBlock(s: Candidate, rows: ScoreRow[], total: ScoreRow, i: string) {
  const id = `score-${i}`;
  const score = s.score ?? 0;
  const has = rows.some((r) => r.weight !== undefined && r[s.name] !== undefined);
  const cols = ["criterion", "weight", "score", "weighted"] as const;
  const table = has
    ? h(
        "table.data.score-table",
        { id, hidden: true },
        h("caption.visually-hidden", {}, copy.choose.scoreOf(label(s.name))),
        h(
          "thead",
          {},
          h(
            "tr",
            {},
            cols.map((c) => h(c === "criterion" ? "th" : "th.end", { scope: "col" }, copy.choose.cols[c])),
          ),
        ),
        h(
          "tbody",
          {},
          rows.map((r) =>
            h(
              "tr",
              {},
              h("th", { scope: "row" }, r.criterion),
              h("td.num", {}, fmt(num(r.weight))),
              h("td.num", {}, fmt(num(r[s.name]))),
              h("td.num", {}, fmt((num(r.weight) * num(r[s.name])) / 5)),
            ),
          ),
        ),
        h(
          "tfoot",
          {},
          h(
            "tr",
            {},
            h("th", { scope: "row" }, copy.choose.totalRow),
            h("td.num", {}, fmt(num(total.weight))),
            h("td"),
            h("td.num", {}, fmt(score)),
          ),
        ),
      )
    : null;
  const note = has ? h("p.muted.score-note", { hidden: true }, copy.choose.scoreTip) : null;
  const toggle = (e: { currentTarget: HTMLElement }) => {
    const open = e.currentTarget.getAttribute("aria-expanded") !== "true";
    e.currentTarget.setAttribute("aria-expanded", String(open));
    if (table) table.hidden = !open;
    if (note) note.hidden = !open;
  };
  // The breakdown explains itself in its first line, so the toggle needs no hover definition to cover the card.
  return h(
    "div.concept-score",
    {},
    has
      ? h(
          "button.score-toggle",
          { type: "button", "data-key": `score:${i}`, "aria-expanded": "false", "aria-controls": id, onClick: toggle },
          h("span", {}, copy.choose.score),
          " ",
          h("span.val", {}, fmt(score)),
          icon("chevron-down"),
        )
      : h("span", {}, copy.choose.score, " ", h("span.val", {}, fmt(score))),
    note,
    table,
  );
}

/** Each built version as one row, newest first: its label, and its check outcomes summed over the checks whose
 * counts add up (status.ts). A check whose counts don't is summed into no column, and the row says how many such
 * checks it has. A row opens that version in the workbench, as the timeline does. The API serves no per-version
 * change summary, so none shows. */
function developPage(): Child[] {
  const c = copy.develop;
  const sums = (v: Version) => {
    const t: Record<string, number> = {};
    for (const ch of v.checks) {
      for (const [k, n] of Object.entries(ch.counts ?? {})) t[k] = (t[k] ?? 0) + (n ?? 0);
    }
    return t;
  };
  const open = (version: string) => {
    set({ page: null, push: true });
    show(version);
    requestAnimationFrame(() => document.querySelector<HTMLElement>('.step[aria-checked="true"]')?.focus());
  };
  const cols = ["pass", "fail", "unknown", "not_applicable"] as const;
  const rows = [...model().versions].reverse();
  return [
    h(
      "section.iterations",
      { "aria-labelledby": "iterations-title" },
      h("h2.page-section", { id: "iterations-title" }, c.heading(rows.length)),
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
            cols.map((k) => h("th.end", { scope: "col" }, c.cols[k])),
          ),
        ),
        h(
          "tbody",
          {},
          rows.map((v) => {
            const t = sums(v);
            const none = !v.checks.length;
            const unverified = v.checks.filter((ch) => !ch.counts).length;
            return h(
              `tr.iteration${v.label === state.version ? ".is-shown" : ""}`,
              {
                "data-version": v.label,
                onClick: (e) => {
                  if (!e.target.closest("button")) open(v.label);
                },
              },
              h(
                "th",
                { scope: "row" },
                h(
                  "button.iteration-open",
                  {
                    type: "button",
                    "data-key": `iteration:${v.label}`,
                    "aria-label": c.open(v.label),
                    "aria-current": v.label === state.version ? "true" : null,
                    onClick: () => open(v.label),
                  },
                  h("span", {}, v.label),
                  icon("arrow-up-right"),
                ),
                unverified ? h("span.muted.iteration-unverified", {}, ` · ${c.unverified(unverified)}`) : null,
              ),
              none
                ? h("td.muted", { colspan: "4" }, c.noChecks)
                : cols.map((k) => h("td.num", {}, t[k] ? String(t[k]) : h("span.muted", {}, "0"))),
            );
          }),
        ),
      ),
    ),
  ];
}

const RENDER: Record<PageName, () => Promise<Child[]> | Child[]> = {
  brief: briefPage,
  design: designPage,
  develop: developPage,
};
/** The phase each page belongs to. */
export const PHASE_OF: Record<PageName, "brief" | "choose" | "develop"> = {
  brief: "brief",
  design: "choose",
  develop: "develop",
};

/** Leave the page for the workbench: pop the history entry the page added, or replace it when opened directly. */
export function closePage(): void {
  if (entered) history.back();
  else set({ page: null });
}

async function drawPage(): Promise<void> {
  const main = byId("main");
  const el = byId("page");
  const was = drawn;
  const name = state.page;
  drawn = name;
  main.hidden = !!name;
  el.hidden = !name;
  if (!name) {
    fill(el);
    document.title = copy.docTitle;
    window.dispatchEvent(new Event("resize")); // the viewer was hidden: let it size its canvas again
    if (was) document.querySelector<HTMLElement>(`[data-key="phase:${PHASE_OF[was]}"]`)?.focus();
    return;
  }
  const titles: Record<string, string> = copy.phases.titles;
  const title = titles[PHASE_OF[name]] ?? name;
  const body = h(`div.page-body.page-${name}`, { "aria-busy": "true" }, skeleton(6));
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
          onClick: closePage,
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
  byId("page-title").focus();
  try {
    const content = await RENDER[name]();
    if (drawn !== name) return;
    fill(body, content);
  } catch (err) {
    fill(
      body,
      errorState(title, err instanceof Error ? err.message : String(err), () => void drawPage()),
    );
  } finally {
    body.removeAttribute("aria-busy");
  }
}

/** Escape on a page goes back to the workbench, unless it closed a definition or the lightbox first. */
function escKey(e: KeyboardEvent): void {
  if (e.key !== "Escape" || !state.page || e.defaultPrevented) return;
  if ((e.target instanceof Element && e.target.closest("dialog")) || document.querySelector("dialog[open]")) return;
  e.preventDefault();
  closePage();
}

export function initPage(record: RecordModel): void {
  rec = record;
  subscribe((_s, patch) => {
    if (!("page" in patch)) return;
    if (patch.page && !patch.fromHistory) entered = true;
    if (!patch.page) entered = false;
    void drawPage();
  });
  window.addEventListener("popstate", () => set({ page: readPage(), hidden: readHidden(), fromHistory: true }));
  document.addEventListener("keydown", escKey);
  if (state.page) void drawPage();
}
