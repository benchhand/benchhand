// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The band at the top of every screen: the project, the five phases with what each committed, the table of what
// blocks the next milestone on the latest version, the live status and the Follow latest toggle. Always on
// screen. A phase with a record of its own (Brief, Choose a design) is itself the link to that record's page.

import type { Version } from "./adapter/types";
import { copy } from "./copy";
import { announce, byId, fill, h, icon, keepFocus, status, term } from "./dom";
import {
  blockerFor,
  byLabel,
  type Commit,
  type GroupedFinding,
  type GroupKind,
  type PhaseSummary,
  phaseSummary,
  type RecordModel,
} from "./record";
import { set, state, subscribe } from "./state";
import { show } from "./timeline";

let rec: RecordModel | null = null;
let blockerOpen = false; // the blocker popover in the title bar
const model = (): RecordModel => {
  if (!rec) throw new Error("the band is not initialised");
  return rec;
};

/** The phases with a page of their own, and the page each opens. */
export const PAGE_OF = { brief: "brief", choose: "design", develop: "develop" } as const;
const pageOf = (id: string) => (PAGE_OF as Record<string, "brief" | "design" | "develop" | undefined>)[id];
const families: Record<string, string> = copy.checks.families;
const groupNames: Record<string, string> = copy.checks.groups;
const severityWords: Record<string, string> = copy.checks.severity;
const checkName = (family: string): string => families[family] ?? family;

/** A commitment whose basis changed, in the band: a warning and the word beside the phase's last line; the
 * changed items are in its definition and on the phase's page. */
function staleMark(c: Commit & { stale: NonNullable<Commit["stale"]> }) {
  return term(
    h("span.stale-mark", {}, icon("triangle-alert"), h("span", {}, copy.phases.stale)),
    copy.phases.staleTip(c.decision, c.stale.observed, c.stale.changed.map(copy.phases.basisItem).join(", ")),
    `stale:${c.gate}`,
  );
}

function commitLine(c: Commit) {
  if (c.kind === "approved") return h("span.commit", {}, status("pass", copy.phases.approved(c.decision)));
  return h("span.commit", {}, h("span.commit-text", {}, copy.phases.chosen(c.title ?? "", c.decision)));
}

function commitLines(p: PhaseSummary) {
  // A commitment whose basis changed keeps its line, with the warning at its end.
  return p.commits.map((c) => {
    const line = commitLine(c);
    if (c.stale) line.append(" ", staleMark({ ...c, stale: c.stale }));
    return line;
  });
}

function phaseTitle(p: PhaseSummary, t: string) {
  const mark = h("span.phase-mark", { "aria-hidden": "true" });
  const page = pageOf(p.id);
  if (!page) return h("span.phase-title", {}, mark, t);
  return h(
    "a.phase-title.phase-open",
    {
      href: `#/${page}`,
      "data-key": `phase:${p.id}`,
      "aria-current": state.page === page ? "page" : null,
      title: copy.phases.openTip(t),
      onClick: (e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        set({ page });
      },
    },
    mark,
    h("span", {}, t),
    icon("chevron-right"),
  );
}

function phase(p: PhaseSummary) {
  const titles: Record<string, string> = copy.phases.titles;
  const words = { current: copy.phases.current, done: copy.phases.done, notReached: copy.phases.notReached };
  const t = titles[p.id] ?? p.id;
  const open = state.page && state.page === pageOf(p.id) ? ".is-open" : "";
  return h(
    `li.phase.phase-${p.state}${open}`,
    { "aria-current": p.state === "current" ? "step" : null },
    phaseTitle(p, t),
    p.state === "off" ? null : h("span.visually-hidden", {}, words[p.state]),
    p.state === "off" ? h("span.commit.muted", {}, copy.phases.off) : null,
    commitLines(p),
  );
}

const phases = () => h("ol.phases", { "aria-label": copy.phases.label }, phaseSummary(model()).map(phase));

interface Reason {
  family: string;
  kind: GroupKind;
  count: number;
  list: GroupedFinding[];
  latest: Version;
}

/** One row per reason a failed check blocks the milestone: the reason, and how many findings give it. */
function reasonRows(
  latest: Version,
  failed: { family: string; groups: Record<GroupKind, GroupedFinding[]> }[],
): Reason[] {
  return failed.flatMap((f) =>
    (Object.entries(f.groups) as [GroupKind, GroupedFinding[]][])
      .filter(([, list]) => list.length)
      .map(([kind, list]) => ({ family: f.family, kind, count: list.length, list, latest })),
  );
}

function openCheck(latest: Version, family: string, kind: string): void {
  // From a phase page, go back to the workbench first: Checks lives there, hidden under the page.
  if (state.page) set({ page: null, push: true });
  show(latest.label);
  set({ tab: "checks" });
  // Checks renders after its data loads: wait for the group, then bring it into view, mark it and focus it.
  const t0 = performance.now();
  const go = () => {
    const row = document.getElementById(`check-${family}`);
    const target = document.getElementById(`check-${family}-${kind}`) ?? row;
    if (!target) {
      if (performance.now() - t0 < 3000) requestAnimationFrame(go);
      return;
    }
    row?.scrollIntoView({ block: "start" });
    target.scrollIntoView({ block: "nearest" });
    for (const e of document.querySelectorAll(".is-target")) e.classList.remove("is-target");
    target.classList.add("is-target");
    target.focus({ preventScroll: true });
  };
  requestAnimationFrame(go);
}

const SEVERITY = ["critical", "major", "minor"];

/** One blocker as one line of record fields: the check, its most severe finding's severity word, the finding codes
 * and the steps they name, the version and the number of findings. The line opens that finding group in Checks. */
function blockerLine(r: Reason, gate: string, close: (refocus: boolean) => void) {
  const codes = [...new Set(r.list.map((x) => x.finding.code))];
  const sev = SEVERITY.find((s) => r.list.some((x) => x.finding.severity === s));
  const sevWord = sev ? (severityWords[sev] ?? null) : null;
  const ops = [...new Set(r.list.map((x) => x.op).filter(Boolean))];
  const opText = ops.length > 3 ? `${ops.slice(0, 3).join(", ")} +${ops.length - 3}` : ops.join(", ");
  const kindName = groupNames[r.kind] ?? r.kind;
  return h(
    "li",
    {},
    h(
      "button.blocker-line",
      {
        type: "button",
        "data-key": `blocker:${r.family}:${r.kind}`,
        "aria-label": copy.blocker.lineLabel(
          gate,
          `${kindName}, ${checkName(r.family)}`,
          sevWord,
          codes.join(", "),
          r.latest.label,
          r.count,
        ),
        onClick: () => {
          close(false);
          openCheck(r.latest, r.family, r.kind);
        },
      },
      h(
        "span.blocker-check",
        {},
        status(r.kind === "blocked" ? "fail" : "warn", groupNames[r.kind] ?? checkName(r.family)),
        h("span.blocker-sev", {}, [checkName(r.family), sevWord].filter(Boolean).join(" · ")),
      ),
      h(
        "span.blocker-codes",
        {},
        codes.map((c) => h("span.code", {}, c)),
        opText ? h("span.muted.blocker-ops", {}, opText) : null,
      ),
      h("span.muted.blocker-meta", {}, `${r.latest.label} · ${copy.blocker.findings(r.count)}`),
      icon("arrow-up-right"),
    ),
  );
}

/** The title bar's blocker item: a warning, the gate it blocks and a count, opening a popover of the blockers.
 * Nothing shows when nothing blocks. */
function blockerItem(): HTMLElement | null {
  const latest = byLabel(model(), model().latest);
  if (!latest) return null;
  const b = blockerFor(model(), latest);
  if (!latest.checks.length || !b.failed.length) return null;
  const milestones: Record<string, string> = copy.milestones;
  const gate = (b.milestone ? milestones[b.milestone] : null) ?? b.milestone ?? "";
  const rows = reasonRows(latest, b.failed);
  const close = (refocus = true) => {
    blockerOpen = false;
    drawBand();
    if (refocus) document.getElementById("blocker-status")?.focus();
  };
  const pop = h(
    "div.blocker-pop",
    { id: "blocker-pop", role: "dialog", "aria-labelledby": "blocker-pop-title", hidden: !blockerOpen },
    h("p.blocker-pop-title", { id: "blocker-pop-title" }, copy.blocker.popTitle(gate, latest.label)),
    h(
      "ul.blocker-lines",
      {},
      rows.map((r) => blockerLine(r, gate, close)),
    ),
  );
  // Escape closes it from the toggle or a line; focus leaving the item closes it, so Tab never lands on a control
  // the popover covers (WCAG 2.4.11).
  return h(
    "div.blocker-item",
    {
      onKeydown: (e) => {
        if (e.key === "Escape" && blockerOpen) {
          e.stopPropagation();
          close();
        }
      },
      onFocusout: (e) => {
        if (!blockerOpen || e.currentTarget.contains(e.relatedTarget as Node | null)) return;
        setTimeout(() => {
          if (blockerOpen && !document.querySelector(".blocker-item")?.contains(document.activeElement)) close(false);
        });
      },
    },
    h(
      "button.btn.blocker-status",
      {
        type: "button",
        id: "blocker-status",
        "data-key": "blocker-toggle",
        "aria-expanded": String(blockerOpen),
        "aria-controls": "blocker-pop",
        "aria-haspopup": "dialog",
        onClick: () => {
          blockerOpen = !blockerOpen;
          drawBand();
          if (blockerOpen) document.querySelector<HTMLElement>("#blocker-pop .blocker-line")?.focus();
        },
      },
      icon("triangle-alert"),
      h("span", {}, copy.blocker.status(gate)),
      h("span.badge", { "aria-label": copy.blocker.count(rows.length) }, String(rows.length)),
    ),
    pop,
  );
}

function live() {
  const l = copy.live;
  const c = state.connection;
  const words = {
    open: l.open,
    busy: l.busy,
    closed: l.closed,
    connecting: l.connecting,
    replay: l.replay,
    replaying: l.replaying,
  }[c];
  const tip = c === "closed" ? l.closedTip : c === "replay" || c === "replaying" ? l.replayTip : null;
  const bits = [h(`span.live-dot.live-${c}`, { "aria-hidden": "true" }), tip ? term(words, tip) : h("span", {}, words)];
  if (state.pending) bits.push(h("span.live-build", {}, l.building(state.pending.version, state.pending.percent)));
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
        h("p.brand", {}, h("span.product", {}, copy.product), h("span.project", {}, model().project.id)),
        blockerItem(),
        h("div.band-end", {}, live(), themeSwitch()),
      ),
      phases(),
    ),
  );
}

export function initBand(record: RecordModel): void {
  rec = record;
  subscribe((_s, patch) => {
    if (["connection", "pending", "ready", "versions", "follow", "version", "page"].some((k) => k in patch)) drawBand();
    if (patch.ready) announce(copy.live.released(patch.ready));
  });
  drawBand();
  // A press outside the blocker popover closes it.
  document.addEventListener(
    "pointerdown",
    (e) => {
      if (blockerOpen && !(e.target instanceof Element && e.target.closest(".blocker-item"))) {
        blockerOpen = false;
        drawBand();
      }
    },
    true,
  );
}
