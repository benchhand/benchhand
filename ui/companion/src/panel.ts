// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The column beside the model: one tab per kind of record, each about the shown version. Changes holds the
// server's compare with the compared version, Checks the results of the version's kept build, Parts the parts of its
// tree, Files what can be downloaded. The open tab also decides what the model paints. The tabs read only what the
// contracts of `serve` carry; what they leave out (a part's parameters, the check's evidence, the phases) is M6.2b's
// and M6.2c's, and has no slot here.

import { fileUrl, getChecks, getFiles, getPart, getParts } from "./adapter/api";
import type { CheckResult, PartFile, ServeFile, ServePartRow, ServeVersion } from "./adapter/contract";
import { copy } from "./copy";
import {
  announce,
  bytes,
  byId,
  type Child,
  emptyState,
  errorState,
  fill,
  h,
  icon,
  skeleton,
  status,
  type UiEvent,
} from "./dom";
import {
  byLabel,
  type Changes,
  changesBetween,
  type ParameterDelta,
  parameterLabel,
  type PartChange,
  projectName,
  type RecordChange,
  type RecordModel,
  valueText,
  versionOf,
} from "./record";
import { isHidden, isSelected, picked, set, state, subscribe, type Tab, withVisibility } from "./state";
import { geometryNote } from "./partsfold";
import { STATUS_KIND } from "./status";
import { modelGeometry } from "./viewer";
import { fetchFile, RecordFetchError } from "./url";
import { packAll, save } from "./zip";

let rec: RecordModel | null = null;
let drawn = "";
/** The number of the newest draw. Each draw takes the next one, so a draw is told apart from another of the same tab,
 * version and base: only the newest paints, and an older one that finishes late leaves the body alone. */
let revision = 0;
const TABS: readonly Tab[] = ["changes", "checks", "parts", "files"];
const model = (): RecordModel => {
  if (!rec) throw new Error("the record column is not initialised");
  return rec;
};
const body = () => byId("panel-body");
let titles = new Map<string, string>(); // PN -> title, from the parts of the version the tab shows
const adds = (e: { shiftKey: boolean; metaKey: boolean; ctrlKey: boolean }): boolean =>
  e.shiftKey || e.metaKey || e.ctrlKey;

/** A part reference: selects the part on the model and in Parts. Shift, Cmd or Ctrl adds it to the selection. */
const partRef = (pn: string, words: string = pn) =>
  h(
    "button.ref",
    {
      type: "button",
      title: titles.get(pn) ?? pn,
      "aria-pressed": String(isSelected(pn)),
      "data-pn": pn,
      onClick: (e) => set({ selected: picked(pn, adds(e)) }),
    },
    words,
  );

/** The parts of the version a tab shows, which also names the parts the other tabs refer to. */
async function partsOf(cur: ServeVersion): Promise<ServePartRow[]> {
  const { parts } = await getParts(cur.version);
  titles = new Map(parts.map((p) => [p.pn, p.title]));
  return parts;
}

/* ---- Changes ---- */

const lineText = (x: PartChange["lines"][number]): string => copy.viewer.volume(x.kind, copy.changes.mm3(x.mm3));

/** A parameter of a changed part: its name, then the value it had and the value it has. The old value is struck. */
const parameterLine = (x: ParameterDelta) =>
  h(
    "p.change-line.param-line",
    { dataset: { param: parameterLabel(x) } },
    h("span.param-name", {}, parameterLabel(x)),
    " ",
    x.op === "added" ? h("span.muted", {}, copy.changes.paramOp.added) : h("del.old", {}, valueText(x.before)),
    x.op === "removed"
      ? h("span.muted", {}, copy.changes.paramOp.removed)
      : [" ", h("ins.new", {}, valueText(x.after))],
  );

/** A changed part: its number and title on one line, what the compare measured and the parameters it changed. */
const partChange = (p: PartChange) =>
  h(
    `li.row.change-${p.change}`,
    { dataset: { pn: p.pn } },
    h(
      "p.row-head",
      {},
      partRef(p.pn),
      h("span.row-title", {}, titles.get(p.pn) ?? ""),
      h("span.muted", {}, copy.changes.change[p.change]),
    ),
    p.parameters.map(parameterLine),
    p.lines.map((x) => h("p.change-line", {}, lineText(x))),
  );

/** A change of the record that no part line holds: its entity, then its field, with the value each side holds. */
const recordChange = (c: RecordChange) =>
  h(
    "li.row.record-change",
    { dataset: { entity: `${c.kind}:${c.key}` } },
    h(
      "p.row-head",
      {},
      h("code", {}, `${c.kind} ${c.key}`),
      c.field ? h("span.muted", {}, c.index === undefined ? c.field : `${c.field}[${c.index}]`) : null,
      h("span.muted", {}, copy.changes.recordOp[c.op]),
    ),
    c.op === "changed" || c.before !== undefined || c.after !== undefined
      ? h(
          "p.change-line",
          {},
          c.before === undefined ? null : h("del.old", {}, valueText(c.before)),
          c.before !== undefined && c.after !== undefined ? ` ${copy.changes.arrow} ` : null,
          c.after === undefined ? null : h("ins.new", {}, valueText(c.after)),
        )
      : null,
  );

async function changesTab(cur: ServeVersion): Promise<Child[]> {
  const base = state.base ? byLabel(model(), state.base) : null;
  if (!base) {
    return [emptyState(state.noCompare ? copy.changes.off(cur.version) : copy.changes.noBase(cur.version))];
  }
  const [d, ,]: [Changes, ServePartRow[]] = await Promise.all([changesBetween(model(), base, cur), partsOf(cur)]);
  const out: Child[] = [h("h3.panel-heading", {}, copy.changes.heading(base.version, cur.version))];
  if (d.parts.length) {
    out.push(h("h4.group-heading", {}, copy.changes.parts), h("ul.rows", {}, d.parts.map(partChange)));
  } else if (d.complete && !d.uncompared.length && !d.record.length) {
    // Only a compare that answered for every part can say nothing changed.
    out.push(emptyState(copy.changes.noChange(base.version, cur.version)));
  }
  if (d.record.length) {
    out.push(
      h("h4.group-heading", {}, copy.changes.record),
      h("p.note", {}, copy.changes.recordNote),
      h("ul.rows", {}, d.record.map(recordChange)),
    );
  }
  if (d.uncompared.length) {
    out.push(
      h("h4.group-heading", {}, copy.changes.uncompared),
      h("p.note", {}, status("warn", copy.changes.uncomparedNote)),
      h(
        "ul.rows",
        {},
        d.uncompared.map((u) =>
          h("li.row", { dataset: { pn: u.pn } }, h("p.row-head", {}, partRef(u.pn), h("span.muted", {}, u.message))),
        ),
      ),
    );
  }
  if (!d.complete) out.push(h("p.note", {}, status("warn", copy.changes.incomplete)));
  return out;
}

/* ---- Checks ---- */

/** One result of a check, as the kept build recorded it: the check, its subject, its status in its own word and
 * shape, what it measured and what it says. Only a `pass` result takes the pass colour (status.ts). */
function checkRow(r: CheckResult) {
  const kind = STATUS_KIND[r.status];
  return h(
    `li.check.check-${kind}`,
    { dataset: { check: r.check, subject: r.subject } },
    h(
      "div.row-head",
      {},
      h("span.check-name", {}, h("code", {}, r.check)),
      titles.has(r.subject) ? partRef(r.subject) : h("span.muted", {}, r.subject),
      h("span.row-end", {}, status(kind)),
    ),
    r.measured
      ? h("p.counts.check-measured", {}, copy.checks.measured(r.measured.quantity, r.measured.value, r.measured.unit))
      : null,
    r.basis ? h("p.counts.check-basis", {}, copy.checks.basis[r.basis]) : null,
    r.reason ? h("p.counts.check-reason", {}, h("code", {}, copy.checks.reason(r.reason))) : null,
    h("p.counts.check-message", {}, `${copy.checks.milestone[r.milestone]} · ${r.message}`),
  );
}

async function checksTab(cur: ServeVersion): Promise<Child[]> {
  if (!cur.build) return [emptyState(copy.checks.notBuilt(cur.version))];
  // The tally comes from a record the page could not read again: it is not shown as current.
  if (state.stale) return [errorState(copy.tabs.checks, state.stale)];
  const [checks] = await Promise.all([getChecks(cur.version), partsOf(cur)]);
  const results = checks.checks.checks;
  return [
    h("h3.panel-heading", {}, copy.checks.heading(cur.version)),
    h("p.counts", {}, copy.checks.counts(cur.build.counts)),
    results.length ? h("ul.rows", {}, results.map(checkRow)) : emptyState(copy.checks.none(cur.version)),
  ];
}

/* ---- Parts ---- */

/** Part numbers whose parameters are open in the Parts tab. */
const opened = new Set<string>();

type Parameters = NonNullable<PartFile["parameters"]>;

/** The parameters a version's part.toml holds for a part: the part's response, or an error. A 404, a body that
 * isn't a part of that version and a null `parameters` are never an empty map: only a part whose body omits
 * `parameters` has none. */
async function parametersOf(version: string, pn: string): Promise<Parameters> {
  return (await getPart(version, pn)).part.parameters ?? {};
}

/** The compared version's parameters for a part, or null when the version's own index of parts establishes that it
 * holds no such part. A part its index lists must answer, or the read fails. */
async function baseParametersOf(version: string, pn: string): Promise<Parameters | null> {
  const { parts } = await getParts(version);
  return parts.some((p) => p.pn === pn) ? parametersOf(version, pn) : null;
}

/** A part's parameters on the shown version, and on the compared version beside them when the part is there. A
 * value that differs between the two is marked. Nothing is read of the part but what its part.toml holds. */
async function parameterTable(cur: ServeVersion, base: ServeVersion | null, pn: string): Promise<HTMLElement> {
  const [now, before] = await Promise.all([
    parametersOf(cur.version, pn),
    base ? baseParametersOf(base.version, pn) : null,
  ]);
  const names = [...new Set([...Object.keys(now), ...Object.keys(before ?? {})])];
  const head = h(
    "tr",
    {},
    h("th", { scope: "col" }, copy.parts.parameter),
    base ? h("th", { scope: "col" }, base.version) : null,
    h("th", { scope: "col" }, cur.version),
  );
  const cell = (set: Parameters | null, name: string, v: ServeVersion) =>
    h("td", {}, set === null ? h("span.muted", {}, copy.parts.notHeld(v.version)) : valueText(set[name]));
  const rows = names.map((name) => {
    const differs = !!base && JSON.stringify(now[name]) !== JSON.stringify(before?.[name]);
    return h(
      `tr${differs ? ".is-changed" : ""}`,
      { dataset: { param: name } },
      h("th", { scope: "row" }, name),
      base ? cell(before, name, base) : null,
      cell(now, name, cur),
    );
  });
  if (!names.length) return h("p.muted", {}, copy.parts.noParameters);
  return h(
    "table.param-table",
    {},
    h("caption.visually-hidden", {}, copy.parts.parameters(cur.version)),
    h("thead", {}, head),
    h("tbody", {}, rows),
  );
}

/** The detail under a part's row: loaded when the row opens, and an error in place when it doesn't load. */
function parameterDetail(cur: ServeVersion, base: ServeVersion | null, pn: string): HTMLElement {
  const box = h("div.part-detail", { dataset: { detail: pn } }, h("p.loading", {}, "…"));
  parameterTable(cur, base, pn).then(
    (t) => fill(box, t),
    (err: unknown) =>
      fill(
        box,
        h(
          "p.note",
          {},
          status(
            "fail",
            copy.parts.couldNot(
              pn,
              err instanceof Error ? (err instanceof RecordFetchError ? err.why : err.message) : String(err),
            ),
          ),
        ),
      ),
  );
  return box;
}

async function partsTab(cur: ServeVersion): Promise<Child[]> {
  const parts = await partsOf(cur);
  const base = (state.base ? byLabel(model(), state.base) : null) ?? null;
  const changed = new Map((base ? (await changesBetween(model(), base, cur)).parts : []).map((p) => [p.pn, p.change]));
  const groups = [
    ["made", parts.filter((p) => p.supply === "make")],
    ["bought", parts.filter((p) => p.supply === "buy")],
    ["existing", parts.filter((p) => p.supply === "existing")],
  ] as const;
  const row = (p: ServePartRow) => {
    const pnRef = partRef(p.pn);
    pnRef.dataset.key = `ref:${p.pn}`;
    pnRef.title = copy.parts.selectTip(p.title);
    const change = changed.get(p.pn);
    const classes = [
      isSelected(p.pn) ? ".is-selected" : "",
      isHidden(p.pn) ? ".is-hidden" : "",
      change ? `.change-${change}` : "",
    ].join("");
    return h(
      `li.row.part-row${classes}`,
      {
        dataset: { pn: p.pn },
        onClick: (e) => {
          const onControl = e
            .composedPath()
            .some((el) => el instanceof Element && el.matches("button, a, input, summary"));
          if (!onControl) set({ selected: picked(p.pn, adds(e)) });
        },
      },
      h(
        "div.row-head.part-head",
        {},
        visibilityBox(p.pn),
        pnRef,
        h("span.row-title", {}, p.title),
        h("span.muted", {}, p.material ?? ""),
        geometryNote(modelGeometry(p.pn)) ? h("span.part-note", {}, geometryNote(modelGeometry(p.pn))) : null,
        expander(p.pn),
      ),
      opened.has(p.pn) ? parameterDetail(cur, base, p.pn) : null,
    );
  };
  return [
    h(
      "div.panel-head",
      {},
      h("h3.panel-heading", {}, copy.parts.heading(cur.version, parts.length)),
      h(
        "span.muted.selected-count",
        { "aria-live": "polite" },
        state.selected.length ? copy.parts.selectedCount(state.selected.length) : "",
      ),
    ),
    visibilityAll(parts.map((p) => p.pn)),
    h(
      "div.parts-list",
      { onKeydown: listKey },
      groups
        .filter(([, list]) => list.length)
        .map(([g, list]) => [h("h4.group-heading", {}, copy.parts[g]), h("ul.rows", {}, list.map(row))]),
    ),
  ];
}

/** The disclosure of a part's parameters, pressed while they show. It opens the detail in place. */
function expander(pn: string) {
  const on = opened.has(pn);
  return h(
    "button.btn.btn-icon.btn-quiet.part-expand",
    {
      type: "button",
      "data-key": `expand:${pn}`,
      "aria-expanded": String(on),
      "aria-label": on ? copy.parts.collapse(pn) : copy.parts.expand(pn),
      title: on ? copy.parts.collapse(pn) : copy.parts.expand(pn),
      onClick: () => {
        if (on) opened.delete(pn);
        else opened.add(pn);
        void drawBody(true);
      },
    },
    icon(on ? "chevron-up" : "chevron-down"),
  );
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

/** Fetch and pack every file of the version; each lands in the zip under its own path. */
async function runPack(version: string, files: ServeFile[], name: string): Promise<void> {
  packing = { done: 0, total: files.length };
  void drawBody(true);
  const entries = files.map((f) => ({ name: f.path, path: f.path, url: fileUrl(version, f.path) }));
  try {
    const blob = await packAll(entries, showProgress);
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

function downloadAll(cur: ServeVersion, files: ServeFile[]) {
  const name = copy.files.allName(projectName(model().project), cur.version);
  const total = files.reduce((s, f) => s + f.size, 0);
  const busy = isBusy(packing);
  return h(
    "div.download-all",
    {},
    h(
      "button.btn.btn-accent",
      {
        type: "button",
        "data-key": "download-all",
        disabled: busy || !files.length,
        "aria-describedby": "pack-status",
        title: copy.files.allTip(files.length, cur.version, bytes(total)),
        onClick: () => void runPack(cur.version, files, name),
      },
      icon(busy ? "loader-circle" : "file-archive"),
      h("span", {}, copy.files.all),
    ),
    h("span.muted.pack-note", {}, `${files.length} · ${bytes(total)}`),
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

/** A file that didn't download: its path, and what went wrong, shown in its row. */
let fileFailure: { path: string; text: string } | null = null;

/** Download one file of the version's tree: fetched on the page's origin with no redirect followed and its bytes
 * capped (url.ts), then handed to the browser as a local blob, so no link leaves the page. A refusal shows in the
 * file's row. */
async function getFile(version: string, f: ServeFile): Promise<void> {
  const name = f.path.split("/").at(-1) ?? f.path;
  try {
    save(await fetchFile(fileUrl(version, f.path), null), name);
    fileFailure = null;
  } catch (err) {
    const why = err instanceof RecordFetchError ? err.why : String(err);
    fileFailure = { path: f.path, text: copy.files.notDownloaded(f.path, why) };
  }
  void drawBody(true);
}

const fileKey = (f: ServeFile): string => `file-${f.path.replace(/[^A-Za-z0-9_-]/g, "-")}`;

function fileRow(version: string, f: ServeFile) {
  const label = copy.files.download(f.path, bytes(f.size));
  const failed = fileFailure?.path === f.path ? fileFailure.text : null;
  return h(
    "li.row.file",
    { id: fileKey(f), tabindex: "-1" },
    h(
      "div.row-head",
      {},
      icon("file-text"),
      h("span.file-name.path", {}, f.path),
      h(
        "span.row-end",
        {},
        h("span.muted", {}, bytes(f.size)),
        h(
          "button.btn.btn-icon",
          {
            type: "button",
            "data-key": `file:${f.path}`,
            "aria-label": label,
            title: label,
            onClick: () => void getFile(version, f),
          },
          icon("download"),
        ),
      ),
    ),
    failed ? h("p.file-status", { role: "alert" }, status("fail", failed)) : null,
  );
}

async function filesTab(cur: ServeVersion): Promise<Child[]> {
  const { files } = await getFiles(cur.version);
  if (!files.length) return [emptyState(copy.files.none(cur.version))];
  return [
    h("h3.panel-heading", {}, copy.files.heading(cur.version)),
    downloadAll(cur, files),
    h(
      "ul.rows",
      {},
      files.map((f) => fileRow(cur.version, f)),
    ),
  ];
}

const RENDER: Record<Tab, (cur: ServeVersion) => Promise<Child[]>> = {
  changes: changesTab,
  checks: checksTab,
  parts: partsTab,
  files: filesTab,
};

async function drawBody(force = false): Promise<void> {
  const cur = versionOf(model(), state.version);
  const key = `${state.tab}|${cur.version}|${state.base}`;
  if (key === drawn && !force) {
    markSelected();
    return;
  }
  if (key !== drawn) {
    packing = null;
    fileFailure = null;
  }
  drawn = key;
  const mine = ++revision;
  const tab = state.tab;
  const current = (): boolean => revision === mine;
  const el = body();
  el.setAttribute("aria-busy", "true");
  // A draw a newer one superseded leaves the body to it: its placeholder never covers the newer draw's content.
  const slow = setTimeout(() => {
    if (current()) fill(el, skeleton(4));
  }, 120);
  const active = document.activeElement;
  const focusKey = active instanceof HTMLElement && el.contains(active) ? active.dataset.key : null;
  try {
    const content = await RENDER[tab](cur);
    if (!current()) return;
    fill(el, content);
    if (focusKey) el.querySelector<HTMLElement>(`[data-key="${focusKey}"]`)?.focus();
  } catch (err) {
    if (current()) {
      fill(
        el,
        errorState(copy.tabs[tab], err instanceof Error ? err.message : String(err), () => void drawBody(true)),
      );
    }
  } finally {
    clearTimeout(slow);
    if (current()) el.removeAttribute("aria-busy");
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

/** Draw the open tab again: after the record changed under it. */
export const redrawPanel = (): void => void drawBody(true);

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
    if ("stale" in patch && state.tab === "checks") void drawBody(true);
    if ("tab" in patch || "version" in patch || "base" in patch || "selected" in patch || "hidden" in patch) {
      void drawBody();
    }
  });
  drawTabs();
  void drawBody();
}
