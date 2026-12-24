// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The column beside the model: one tab per kind of record, each about the shown version. Changes holds the
// recorded diff from the compared version, Checks the check results with what each failure holds, Parts the
// parts and their parameters (both versions' values while a compare is on), Files what can be viewed or
// downloaded. The open tab also decides what the model paints.

import { getFiles, getMetrics, getPart } from "./adapter/api";
import type { Check, FileEntry, MetricsBody, Value, Version } from "./adapter/types";
import { copy } from "./copy";
import {
  announce,
  bytes,
  byId,
  type Child,
  emptyState,
  errorState,
  fill,
  fmt,
  h,
  icon,
  skeleton,
  status,
  term,
  type UiEvent,
} from "./dom";
import {
  byLabel,
  type Changes,
  changesBetween,
  findingGroups,
  type GroupedFinding,
  type GroupKind,
  operationParts,
  type PartChange,
  type RecordFieldChange,
  type RecordModel,
  referenceParts,
  versionOf,
} from "./record";
import { isHidden, isSelected, picked, set, state, subscribe, type Tab, withVisibility } from "./state";
import { STATUS_KIND } from "./status";
import { fetchFile, RecordFetchError, recordUrl } from "./url";
import { openBlob, packAll, save } from "./zip";

let rec: RecordModel | null = null;
let drawn = "";
const TABS: readonly Tab[] = ["changes", "checks", "parts", "files"];
const model = (): RecordModel => {
  if (!rec) throw new Error("the record column is not initialised");
  return rec;
};
const body = () => byId("panel-body");
const partTitle = (pn: string): string => model().parts.find((p) => p.PN === pn)?.title ?? pn;
const families: Record<string, string> = copy.checks.families;
const familyTips: Record<string, string | undefined> = copy.checks.familyTip;
const checkName = (family: string): string => families[family] ?? family;
const adds = (e: { shiftKey: boolean; metaKey: boolean; ctrlKey: boolean }): boolean =>
  e.shiftKey || e.metaKey || e.ctrlKey;

/** A part reference: selects the part on the model and in Parts. Shift, Cmd or Ctrl adds it to the selection. */
const partRef = (pn: string, words: string = pn) =>
  h(
    "button.ref",
    {
      type: "button",
      title: partTitle(pn),
      "aria-pressed": String(isSelected(pn)),
      "data-pn": pn,
      onClick: (e) => set({ selected: picked(pn, adds(e)) }),
    },
    words,
  );

/** The unit a record key names itself (`engagement_length_mm`, `hinge_deg`). A key without one gets none. */
const unitOf = (key: string): string | null => key.match(/_(mm|deg)$/)?.[1] ?? null;
const withUnit = (key: string, v: Value | undefined): string => {
  const unit = unitOf(key);
  return unit && typeof v === "number" ? copy.parts.withUnit(fmt(v), unit) : fmt(v);
};
/** A value that changed: the old one struck, the new one after it. */
const changedValue = (from: Value, to: Value, key = "") =>
  h(
    "span.delta",
    {},
    h("del", {}, h("span.visually-hidden", {}, `${copy.changes.was} `), withUnit(key, from)),
    " ",
    h("ins", {}, h("span.visually-hidden", {}, `${copy.changes.now} `), withUnit(key, to)),
  );

/** Long text that changed: only the changed words, with a few words of context either side. */
function textDelta(from: Value, to: Value) {
  const a = String(from ?? "").split(/\s+/);
  const b = String(to ?? "").split(/\s+/);
  let p = 0;
  while (p < a.length && p < b.length && a[p] === b[p]) p += 1;
  let s = 0;
  while (s < a.length - p && s < b.length - p && a[a.length - 1 - s] === b[b.length - 1 - s]) s += 1;
  const CONTEXT = 4;
  const cut = (words: string[]) => (words.length > 12 ? [...words.slice(0, 12), "…"] : words).join(" ");
  const before = a.slice(Math.max(0, p - CONTEXT), p).join(" ");
  const after = a.slice(a.length - s, a.length - s + CONTEXT).join(" ");
  return h(
    "p.text-delta",
    {},
    p > CONTEXT ? "… " : "",
    before,
    " ",
    a.length - s > p
      ? h("del", {}, h("span.visually-hidden", {}, `${copy.changes.was} `), cut(a.slice(p, a.length - s)))
      : null,
    " ",
    b.length - s > p
      ? h("ins", {}, h("span.visually-hidden", {}, `${copy.changes.now} `), cut(b.slice(p, b.length - s)))
      : null,
    " ",
    after,
    s > CONTEXT ? " …" : "",
  );
}

const isLong = (v: Value): boolean => typeof v === "string" && v.length > 40;
const fieldName = (path: string): string => path.match(/([A-Za-z0-9_]+)(\[\d+\])?$/)?.[1] ?? path;
/** One changed value as a line of text: the name, the old value struck, the new one. */
const changeLine = (name: string, from: Value, to: Value, key = name) =>
  h("p.change-line", {}, h("span.change-name", {}, name), " ", changedValue(from, to, key));
/** A changed record field: the file and field it sits in, then the change as running text. */
const recordRow = (r: RecordFieldChange) =>
  h(
    "li.row.record-field",
    {},
    h("p.field-path", {}, h("span.path", {}, r.file), ` ${copy.changes.fieldSep} `, h("span", {}, r.path)),
    isLong(r.from) || isLong(r.to) ? textDelta(r.from, r.to) : changeLine(fieldName(r.path), r.from, r.to),
  );

/** A changed part: its number and title on one line, each changed parameter on its own line under it. */
const partChange = (p: PartChange) =>
  h(
    `li.row.change-${p.change}`,
    { dataset: { pn: p.pn } },
    h(
      "p.row-head",
      {},
      partRef(p.pn),
      h("span.row-title", {}, partTitle(p.pn)),
      p.change === "changed" ? null : h("span.muted", {}, copy.changes.change[p.change]),
    ),
    p.params.map((x) => changeLine(x.name, x.from, x.to)),
  );

async function changesTab(cur: Version): Promise<Child[]> {
  const base = state.base ? byLabel(model(), state.base) : null;
  if (!base) {
    return [emptyState(state.noCompare ? copy.changes.off(cur.label) : copy.changes.noBase(cur.label))];
  }
  const d = await changesBetween(base, cur);
  const out: Child[] = [h("h3.panel-heading", {}, copy.changes.heading(base.label, cur.label))];
  if (!d.recorded) out.push(h("p.note", {}, status("nodata", copy.changes.noDiff(base.label, cur.label))));
  // The parts and the record files are separate sections: a diff that changes only a record field still shows it.
  if (d.parts.length) {
    out.push(
      h("h4.group-heading", {}, d.recorded ? copy.changes.parts : copy.changes.partSet),
      h("ul.rows", {}, d.parts.map(partChange)),
    );
  } else {
    out.push(
      emptyState(
        d.recorded ? copy.changes.noChange(base.label, cur.label) : copy.changes.samePartList(base.label, cur.label),
      ),
    );
  }
  if (d.records.length) {
    out.push(h("h4.group-heading", {}, copy.changes.records), h("ul.rows", {}, d.records.map(recordRow)));
  }
  return out;
}

/* ---- Checks ---- */

const outcomeWords: Record<string, string> = copy.checks.outcome;
const groupNames: Record<string, string> = copy.checks.groups;
const severityWords: Record<string, string> = copy.checks.severity;

const doubts: Record<string, string> = copy.checks.doubt;

/** The counts the check credits (status.ts). Counts that don't add up show as not verified, never as passes. */
function countLine(c: Check) {
  const counts = c.counts;
  if (!counts) return h("p.counts.counts-unverified", {}, status("warn", copy.checks.countsUnverified));
  const bits: string[] = [];
  if (c.expected && counts.pass !== undefined) bits.push(copy.checks.passedOf(counts.pass, c.expected));
  else if (counts.pass) bits.push(`${counts.pass} ${copy.checks.outcome.pass}`);
  for (const k of ["fail", "unknown", "not_applicable"] as const) {
    if (counts[k]) bits.push(`${counts[k]} ${outcomeWords[k]}`);
  }
  return bits.length
    ? h(
        "p.counts",
        {},
        bits.flatMap((b, i) => [i ? " · " : null, h("span.count", {}, b)]),
      )
    : null;
}

/** What the record holds for one finding: its subject, code, and the why, consequence and remedy it states. */
function findingDetail(x: GroupedFinding, opPart: Map<string, string | undefined>) {
  const f = x.finding;
  const d = copy.checks.detail;
  const op = f.subject?.assembly_operation;
  const pn = (op ? opPart.get(op) : undefined) ?? f.subject?.part ?? null;
  const row = (label: string, value: Child) => (value ? [h("dt", {}, label), h("dd", {}, value)] : null);
  return h(
    "li.finding",
    {},
    h("span.op", {}, op ?? ""),
    h(
      "span.finding-subject",
      {},
      pn ? partRef(pn) : null,
      f.severity ? h("span.muted", {}, severityWords[f.severity] ?? f.severity) : null,
      x.segments ? h("span.muted", {}, copy.checks.segments(x.segments)) : null,
    ),
    h(
      "dl.finding-fields",
      {},
      row(d.code, f.code ? h("code", {}, f.code) : null),
      row(d.message, f.uncertainty ?? f.message),
      row(d.consequence, f.consequence),
      row(d.remedy, f.remedy),
    ),
  );
}

function findingList(c: Check) {
  const groups = findingGroups(c);
  const opPart = operationParts(model().assembly);
  const kinds = (Object.entries(groups) as [GroupKind, GroupedFinding[]][]).filter(([, list]) => list.length);
  if (!kinds.length) return null;
  return h(
    "div.findings",
    {},
    kinds.map(([kind, list]) => [
      h(
        "h5.finding-heading",
        { id: `check-${c.family}-${kind}`, tabindex: "-1" },
        status(kind === "blocked" ? "fail" : "warn", `${groupNames[kind]} · ${list.length}`),
      ),
      h(
        "ul.finding-list",
        {},
        list.map((x) => findingDetail(x, opPart)),
      ),
    ]),
  );
}

/** The check's evidence file, as a link to its row in Files. */
function evidence(c: Check, files: FileEntry[]) {
  const f = files.find((x) => x.check === c.family);
  if (!f) return null;
  return h(
    "p.evidence",
    {},
    h("span.muted", {}, `${copy.checks.detail.evidence} `),
    h(
      "button.link",
      {
        type: "button",
        "data-key": `evidence:${c.family}`,
        title: copy.checks.evidenceOpen(f.name),
        onClick: () => openFile(f),
      },
      icon("file-text"),
      h("span.path", {}, f.name),
    ),
  );
}

function openFile(f: FileEntry): void {
  set({ tab: "files" });
  const id = fileId(f);
  const tryFocus = (n: number) => {
    const el = document.getElementById(id);
    if (el) {
      el.scrollIntoView({ block: "center" });
      el.focus();
    } else if (n > 0) setTimeout(() => tryFocus(n - 1), 60);
  };
  tryFocus(20);
}

function checkRow(family: string, c: Check | undefined, cur: Version, files: FileEntry[]) {
  const name = checkName(family);
  // The same mapping as the timeline (status.ts): only a complete, explicit pass shows as passed.
  const kind = STATUS_KIND[c?.status ?? "unavailable"];
  // Anything short of a pass shows what the record holds about it.
  const failed = !!c && c.status !== "pass";
  return h(
    `li.check.check-${kind}`,
    { id: `check-${family}`, tabindex: "-1" },
    h(
      "div.row-head",
      {},
      h("span.check-name", {}, term(name, familyTips[family])),
      h("span.row-end", {}, c ? status(kind) : status(kind, copy.checks.noResult(cur.label))),
    ),
    c ? countLine(c) : null,
    c?.doubt ? h("p.counts.check-doubt", {}, doubts[c.doubt] ?? c.doubt) : null,
    failed && c?.producer ? h("p.counts", {}, copy.checks.producer(c.producer)) : null,
    failed && c ? findingList(c) : null,
    failed && c ? evidence(c, files) : null,
  );
}

async function checksTab(cur: Version): Promise<Child[]> {
  const present = cur.checks.map((c) => c.family);
  // Load simulation and motion sweep gate the analysis milestone, so their absence is shown, not hidden.
  const shown = [...present, ...["fea", "sweep"].filter((required) => !present.includes(required))];
  const files = (await getFiles(cur.label)).files;
  return [
    h("h3.panel-heading", {}, copy.checks.heading(cur.label)),
    h(
      "ul.rows",
      {},
      shown.map((f) =>
        checkRow(
          f,
          cur.checks.find((c) => c.family === f),
          cur,
          files,
        ),
      ),
    ),
  ];
}

/* ---- Parts ---- */

async function partDetail(pn: string, latest: string) {
  const p = await getPart(pn);
  const params = Object.entries(p.params ?? {}).filter(([, v]) => typeof v === "number" || typeof v === "string");
  return h(
    "div.part-detail",
    { id: `detail-${pn}` },
    p.part.make_buy === "make" && p.part.material
      ? h("p.muted", {}, `${copy.parts.material}: ${p.part.material}`)
      : null,
    params.length
      ? [
          h("h5.finding-heading", {}, `${copy.parts.params} · ${copy.parts.paramsOf(latest)}`),
          h(
            "dl.params",
            {},
            params.map(([k, v]) => [h("dt", {}, k), h(typeof v === "number" ? "dd.val" : "dd", {}, withUnit(k, v))]),
          ),
        ]
      : h("p.muted", {}, copy.parts.noParams),
  );
}

const round1 = (v: number): number => Number(v.toFixed(1));

interface MetricRow {
  name: string;
  from: string;
  to: string;
}

/** Metric deltas the record holds for a part on both versions: volume, surface area, bounding box. */
function metricRows(pn: string, ma: MetricsBody | null, mb: MetricsBody | null): MetricRow[] {
  const a = ma?.parts[pn];
  const b = mb?.parts[pn];
  if (!a || !b) return [];
  const rows: MetricRow[] = [];
  const u = copy.parts.units;
  const entries = [
    ["volume_mm3", copy.parts.metricNames.volume_mm3, u.mm3, a.volume_mm3, b.volume_mm3],
    ["area_mm2", copy.parts.metricNames.area_mm2, u.mm2, a.area_mm2, b.area_mm2],
  ] as const;
  for (const [, name, unit, from, to] of entries) {
    if (typeof from !== "number" || typeof to !== "number" || round1(from) === round1(to)) continue;
    rows.push({ name, from: copy.parts.withUnit(round1(from), unit), to: copy.parts.withUnit(round1(to), unit) });
  }
  const sa = a.bbox_mm?.size?.map(round1);
  const sb = b.bbox_mm?.size?.map(round1);
  if (sa && sb && sa.join() !== sb.join()) {
    const size = (s: number[]) => copy.parts.withUnit(copy.parts.size(s[0] ?? 0, s[1] ?? 0, s[2] ?? 0), u.mm);
    rows.push({ name: copy.parts.metricNames.size, from: size(sa), to: size(sb) });
  }
  return rows;
}

/** A value cell: mono for a raw number, the text face for words. */
const valueCell = (cls: string, key: string, v: Value) =>
  h(`td.${cls}${typeof v === "number" ? ".val" : ""}`, {}, withUnit(key, v));

/** Both versions' values side by side: parameter, then the compared version, then the shown one. */
function compareTable(base: Version, cur: Version, params: PartChange["params"], metrics: MetricRow[]) {
  if (!params.length && !metrics.length) return null;
  return h(
    "table.data.compare",
    {},
    h("caption.visually-hidden", {}, copy.parts.compared(base.label, cur.label)),
    h(
      "thead",
      {},
      h("tr", {}, h("td", {}), h("th", { scope: "col" }, base.label), h("th", { scope: "col" }, cur.label)),
    ),
    h(
      "tbody",
      {},
      params.map((x) =>
        h(
          "tr",
          {},
          h("th", { scope: "row" }, x.name),
          valueCell("was", x.name, x.from),
          valueCell("now", x.name, x.to),
        ),
      ),
      metrics.map((m) =>
        h("tr.metric", {}, h("th", { scope: "row" }, m.name), h("td.was.val", {}, m.from), h("td.now.val", {}, m.to)),
      ),
    ),
  );
}

interface CompareData {
  base: Version | null;
  diffs: Map<string, PartChange>;
  ma: MetricsBody | null;
  mb: MetricsBody | null;
}

/** The compare's part diffs and both versions' metrics; empty with no comparison. */
async function compareData(cur: Version): Promise<CompareData> {
  const base = state.base ? (byLabel(model(), state.base) ?? null) : null;
  if (!base) return { base, diffs: new Map(), ma: null, mb: null };
  const d: Changes = await changesBetween(base, cur);
  const [ma, mb] = await Promise.all([getMetrics(base.label), getMetrics(cur.label)]);
  return { base, diffs: new Map(d.parts.map((p) => [p.pn, p])), ma, mb };
}

async function partsTab(cur: Version): Promise<Child[]> {
  const ref = referenceParts(model());
  const inVersion = model().parts.filter((p) => cur.parts.includes(p.PN));
  const groups = [
    ["made", inVersion.filter((p) => p.make_buy === "make")],
    ["bought", inVersion.filter((p) => p.make_buy !== "make" && !ref.has(p.PN))],
    ["reference", inVersion.filter((p) => ref.has(p.PN))],
  ] as const;
  const { base, diffs, ma, mb } = await compareData(cur);
  const details = new Map(
    await Promise.all(
      [...opened]
        .filter((pn) => cur.parts.includes(pn))
        .map(async (pn) => [pn, await partDetail(pn, model().latest)] as const),
    ),
  );
  const row = (p: { PN: string; title: string }) => {
    const params = diffs.get(p.PN)?.params ?? [];
    const metrics = base ? metricRows(p.PN, ma, mb) : [];
    const changed = params.length || metrics.length;
    const pnRef = partRef(p.PN);
    pnRef.dataset.key = `ref:${p.PN}`;
    pnRef.title = copy.parts.selectTip(p.title);
    const classes = [
      isSelected(p.PN) ? ".is-selected" : "",
      isHidden(p.PN) ? ".is-hidden" : "",
      changed ? ".change-changed" : "",
    ].join("");
    return h(
      `li.row.part-row${classes}`,
      {
        dataset: { pn: p.PN },
        onClick: (e) => {
          const onControl = e
            .composedPath()
            .some((el) => el instanceof Element && el.matches("button, a, input, summary"));
          if (!onControl) set({ selected: picked(p.PN, adds(e)) });
        },
      },
      h("div.row-head.part-head", {}, visibilityBox(p.PN), pnRef, h("span.row-title", {}, p.title), foldButton(p.PN)),
      base ? compareTable(base, cur, params, metrics) : null,
      details.get(p.PN) ?? null,
    );
  };
  return [
    h(
      "div.panel-head",
      {},
      h("h3.panel-heading", {}, copy.parts.heading(cur.label, inVersion.length)),
      h(
        "span.muted.selected-count",
        { "aria-live": "polite" },
        state.selected.length ? copy.parts.selectedCount(state.selected.length) : "",
      ),
    ),
    visibilityAll(inVersion.map((p) => p.PN)),
    h(
      "div.parts-list",
      { onKeydown: listKey },
      groups
        .filter(([, list]) => list.length)
        .map(([g, list]) => [
          h(
            "h4.group-heading",
            {},
            g === "reference" ? term(copy.parts.reference, copy.parts.referenceTip) : copy.parts[g],
          ),
          h("ul.rows", {}, list.map(row)),
        ]),
    ),
  ];
}

/** One part's eye: a toggle button, pressed while the part shows on the model. Space or Enter toggles it. It
 * changes visibility only, never the selection. */
function visibilityBox(pn: string) {
  const shown = !isHidden(pn);
  return h(
    "button.btn.btn-icon.btn-quiet.vis-eye",
    {
      type: "button",
      "data-key": `vis:${pn}`,
      "data-vis": pn,
      "aria-pressed": String(shown),
      "aria-label": copy.parts.show(pn),
      title: shown ? copy.parts.hideTip(pn) : copy.parts.showTip(pn),
      onClick: () => set({ hidden: withVisibility([pn], isHidden(pn)) }),
    },
    icon(shown ? "eye" : "eye-off"),
  );
}

/** Show all parts, as an eye too: pressed when every part shows, mixed when some are hidden, off when all are.
 * Pressing it shows every part, or hides them all when every one already shows. */
function visibilityAll(pns: string[]) {
  const btn = h("button.btn.btn-quiet.vis-eye.vis-eye-all", {
    type: "button",
    id: "vis-all",
    "data-key": "vis-all",
    onClick: () => set({ hidden: withVisibility(pns, pns.some(isHidden)) }),
  });
  syncAll(btn, pns);
  return h("div.vis-all", {}, btn);
}
function syncAll(btn: HTMLElement, pns: string[]): void {
  const hidden = pns.filter(isHidden).length;
  const pressed = hidden === 0 ? "true" : hidden === pns.length ? "false" : "mixed";
  btn.setAttribute("aria-pressed", pressed);
  btn.title = pressed === "true" ? copy.parts.hideAllTip : copy.parts.showAllTip;
  btn.dataset.pns = pns.join(",");
  fill(
    btn,
    icon(pressed === "false" ? "eye-off" : "eye"),
    h("span", {}, copy.parts.showAll),
    pressed === "mixed" ? [" ", h("span.muted", {}, copy.parts.hiddenOf(hidden, pns.length))] : null,
  );
}

/** A part's fold: opens its details in place, without selecting it. Several can be open at once. */
const opened = new Set<string>();
function foldButton(pn: string) {
  const open = opened.has(pn);
  return h(
    "button.btn.btn-icon.btn-quiet.fold",
    {
      type: "button",
      "data-key": `fold:${pn}`,
      "aria-expanded": String(open),
      "aria-controls": `detail-${pn}`,
      "aria-label": copy.parts.details(pn),
      title: copy.parts.details(pn),
      onClick: () => {
        if (opened.has(pn)) opened.delete(pn);
        else opened.add(pn);
        void drawBody(true);
      },
    },
    icon("chevron-down"),
  );
}

/** Up and Down move between parts; with Shift they also add the part moved to to the selection. */
function listKey(e: UiEvent): void {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const refs = [...e.currentTarget.querySelectorAll<HTMLElement>("button.ref[data-key^='ref:']")];
  const here = e.target.closest("li.row")?.querySelector<HTMLElement>("button.ref[data-key^='ref:']");
  const at = here ? refs.indexOf(here) : -1;
  const current = refs[at];
  const next = refs[at + (e.key === "ArrowDown" ? 1 : -1)];
  if (!current || !next) return;
  e.preventDefault();
  next.focus();
  next.scrollIntoView({ block: "nearest" });
  if (!e.shiftKey) return;
  const add = [current.dataset.pn, next.dataset.pn].filter((pn): pn is string => !!pn && !isSelected(pn));
  if (add.length) set({ selected: [...state.selected, ...add] });
}

/* ---- Files ---- */

const FILE_KINDS: Record<string, string[]> = {
  model: ["STEP", "STL", "3MF"],
  drawing: ["PDF"],
  print: ["3MF"],
  report: ["PDF", "JSON"],
  guide: ["MD"],
};
const fileId = (f: FileEntry): string => `file-${f.id.replace(/[^A-Za-z0-9_-]/g, "-")}`;

/** A file the record server serves: the file list gives its URL, on the page's own origin (url.ts). A file the
 * record holds no copy of, or one whose URL leaves the origin or isn't HTTP(S), gets no row and no button. */
type Served = FileEntry & { href: string };
function served(f: FileEntry): Served | null {
  const href = recordUrl(f.url);
  return href ? { ...f, href } : null;
}

type Packing = { done: number; total: number } | { error: string } | { saved: string } | null;
let packing: Packing = null;
const isBusy = (p: Packing): p is { done: number; total: number } => !!p && "done" in p;

function showProgress(done: number, all: number): void {
  packing = { done, total: all };
  const p = document.getElementById("pack-status");
  if (p) p.textContent = done === all ? copy.files.packing : copy.files.fetching(done, all);
  const bar = document.getElementById("pack-bar") as HTMLProgressElement | null;
  if (bar) bar.value = done;
}

/** Fetch and pack every ready file; each lands in the zip under its kind, or under its own path. */
async function runPack(ready: Served[], name: string): Promise<void> {
  packing = { done: 0, total: ready.length };
  void drawBody(true);
  const files = ready.map((f) => ({
    name: f.name,
    path: f.name.includes("/") ? f.name : `${f.kind}/${f.name}`,
    url: f.href,
  }));
  try {
    const blob = await packAll(files, showProgress);
    packing = { saved: name };
    save(blob, name);
    announce(copy.files.saved(name));
  } catch (err) {
    packing = { error: err instanceof Error && "file" in err ? String(err.file) : String(err) };
  }
  void drawBody(true);
}

function packStatus() {
  const failed = packing && "error" in packing ? packing.error : null;
  const saved = packing && "saved" in packing ? packing.saved : null;
  return h(
    "p.pack-status",
    { id: "pack-status", role: failed ? "alert" : "status" },
    isBusy(packing) ? copy.files.fetching(packing.done, packing.total) : null,
    failed ? status("fail", copy.files.failed(failed)) : null,
    saved ? status("pass", copy.files.saved(saved)) : null,
  );
}

function downloadAll(cur: Version, ready: Served[]) {
  const name = copy.files.allName(model().project.id, cur.label);
  const total = ready.reduce((s, f) => s + (f.size ?? 0), 0);
  const busy = isBusy(packing);
  return h(
    "div.download-all",
    {},
    h(
      "button.btn.btn-accent",
      {
        type: "button",
        "data-key": "download-all",
        disabled: busy || !ready.length,
        "aria-describedby": "pack-status",
        title: copy.files.allTip(ready.length, cur.label, bytes(total)),
        onClick: () => void runPack(ready, name),
      },
      icon(busy ? "loader-circle" : "file-archive"),
      h("span", {}, copy.files.all),
    ),
    h("span.muted.pack-note", {}, `${ready.length} · ${bytes(total)}`),
    isBusy(packing)
      ? h("progress", {
          id: "pack-bar",
          max: String(packing.total),
          value: String(packing.done),
          "aria-label": copy.files.all,
        })
      : null,
    packStatus(),
  );
}

/** A file that didn't open or download: its id, and what went wrong, shown in its row. */
let fileFailure: { id: string; text: string } | null = null;

/** Open or download one file from the page's own copy of it: fetched on the page's origin with no redirect followed
 * and its bytes capped (url.ts), then handed to the browser as a local blob, so no link leaves the page. A document
 * opens only when the server gives it its media type. A refusal shows in the file's row. */
async function getFile(f: Served): Promise<void> {
  const pdf = f.format === "PDF";
  const name = f.name.split("/").at(-1) ?? f.name;
  try {
    const blob = await fetchFile(f.href, pdf ? "application/pdf" : null);
    fileFailure = null;
    if (pdf) openBlob(blob, name);
    else save(blob, name);
  } catch (err) {
    const why = err instanceof RecordFetchError ? err.why : String(err);
    fileFailure = { id: f.id, text: pdf ? copy.files.notOpened(f.name, why) : copy.files.notDownloaded(f.name, why) };
  }
  void drawBody(true);
}

function fileRow(f: Served) {
  const pdf = f.format === "PDF";
  const label = pdf ? copy.files.open(f.name) : copy.files.download(f.name, bytes(f.size));
  const end = h(
    "button.btn.btn-icon",
    {
      type: "button",
      "data-key": `file:${f.id}`,
      "aria-label": label,
      title: label,
      onClick: () => void getFile(f),
    },
    icon(pdf ? "file-text" : "download"),
  );
  const failed = fileFailure?.id === f.id ? fileFailure.text : null;
  const textual = f.kind === "drawing" || f.kind === "report" || f.kind === "guide";
  return h(
    "li.row.file",
    { id: fileId(f), tabindex: "-1" },
    h(
      "div.row-head",
      {},
      icon(textual ? "file-text" : "box"),
      h("span.file-name.path", {}, f.name),
      f.part && !f.name.includes(f.part) ? h("span.muted", {}, f.part) : null,
      h("span.row-end", {}, h("span.muted", {}, `${f.format} · ${bytes(f.size)}`), end),
    ),
    failed ? h("p.file-status", { role: "alert" }, status("fail", failed)) : null,
  );
}

async function filesTab(cur: Version): Promise<Child[]> {
  const list = (await getFiles(cur.label)).files.filter((f) => FILE_KINDS[f.kind]?.includes(f.format));
  // Files lists only what the record server holds; a file it has no copy of gets no row.
  const ready = list.map(served).filter((f): f is Served => f !== null);
  if (!ready.length) return [emptyState(copy.files.none(cur.label))];
  const groupTitles: Record<string, string> = copy.files.groups;
  return [
    h("h3.panel-heading", {}, copy.files.heading(cur.label)),
    downloadAll(cur, ready),
    Object.keys(FILE_KINDS).map((kind) => {
      const own = ready.filter((f) => f.kind === kind);
      return own.length ? [h("h4.group-heading", {}, groupTitles[kind]), h("ul.rows", {}, own.map(fileRow))] : null;
    }),
  ];
}

const RENDER: Record<Tab, (cur: Version) => Promise<Child[]>> = {
  changes: changesTab,
  checks: checksTab,
  parts: partsTab,
  files: filesTab,
};

async function drawBody(force = false): Promise<void> {
  const cur = versionOf(model(), state.version);
  const key = `${state.tab}|${cur.label}|${state.base}`;
  if (key === drawn && !force) {
    markSelected();
    return;
  }
  if (key !== drawn) {
    packing = null;
    fileFailure = null;
  }
  drawn = key;
  const el = body();
  el.setAttribute("aria-busy", "true");
  const slow = setTimeout(() => fill(el, skeleton(4)), 120);
  const active = document.activeElement;
  const focusKey = active instanceof HTMLElement && el.contains(active) ? active.dataset.key : null;
  try {
    const content = await RENDER[state.tab](cur);
    if (drawn !== key) return;
    fill(el, content);
    if (focusKey) el.querySelector<HTMLElement>(`[data-key="${focusKey}"]`)?.focus();
  } catch (err) {
    fill(
      el,
      errorState(copy.tabs[state.tab], err instanceof Error ? err.message : String(err), () => void drawBody(true)),
    );
  } finally {
    clearTimeout(slow);
    el.removeAttribute("aria-busy");
  }
}

/** Bring the drawn tab up to the selection and visibility without redrawing it. */
function markSelected(): void {
  for (const b of body().querySelectorAll<HTMLElement>("button.ref[data-pn]")) {
    b.setAttribute("aria-pressed", String(isSelected(b.dataset.pn ?? "")));
  }
  for (const r of body().querySelectorAll<HTMLElement>("li.part-row")) {
    r.classList.toggle("is-selected", isSelected(r.dataset.pn ?? ""));
  }
  for (const btn of body().querySelectorAll<HTMLElement>("button[data-vis]")) {
    const pn = btn.dataset.vis ?? "";
    const shown = !isHidden(pn);
    btn.setAttribute("aria-pressed", String(shown));
    btn.title = shown ? copy.parts.hideTip(pn) : copy.parts.showTip(pn);
    fill(btn, icon(shown ? "eye" : "eye-off"));
    btn.closest("li.row")?.classList.toggle("is-hidden", !shown);
  }
  const all = document.getElementById("vis-all");
  if (all) syncAll(all, (all.dataset.pns ?? "").split(","));
  const count = body().querySelector(".selected-count");
  if (count) count.textContent = state.selected.length ? copy.parts.selectedCount(state.selected.length) : "";
}

function tabKey(e: UiEvent): void {
  const i = Math.max(0, TABS.indexOf(state.tab));
  const to = { ArrowLeft: i - 1, ArrowRight: i + 1, Home: 0, End: TABS.length - 1 }[e.key];
  if (to === undefined) return;
  e.preventDefault();
  const next = TABS[(to + TABS.length) % TABS.length];
  if (!next) return;
  set({ tab: next });
  const t = document.getElementById(`tab-${next}`);
  t?.focus();
  t?.scrollIntoView({ block: "nearest" });
}

function drawTabs(): void {
  fill(
    byId("tabs"),
    TABS.map((t) =>
      h(
        "button.tab",
        {
          type: "button",
          role: "tab",
          id: `tab-${t}`,
          "aria-selected": String(state.tab === t),
          "aria-controls": "panel-body",
          tabindex: state.tab === t ? "0" : "-1",
          onClick: () => set({ tab: t }),
          onKeydown: tabKey,
        },
        copy.tabs[t],
      ),
    ),
  );
  body().setAttribute("aria-labelledby", `tab-${state.tab}`);
}

export function initPanel(record: RecordModel): void {
  rec = record;
  byId("tabs").setAttribute("aria-label", copy.tabs.label);
  subscribe((_s, patch) => {
    if ("tab" in patch) drawTabs();
    if ("tab" in patch || "version" in patch || "base" in patch || "selected" in patch || "hidden" in patch) {
      void drawBody();
    }
  });
  drawTabs();
  void drawBody();
}
