// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Facts derived from the record: which versions the page holds and which have a model, what changed between two
// versions, and which parts a check's results concern. Everything here is a function of the contract bodies
// (adapter/contract.ts); the only types it adds are the page's own views of them, which hold no field the record
// holds under another name. No words of its own.

import { forget, getChecks, getCompare, getFlow, getProject, getVersions } from "./adapter/api";
import type {
  CheckResult,
  CompareRow,
  EntityDiffChange,
  ServeCheckCounts,
  ServeFlow,
  ServeProject,
  ServeVersion,
} from "./adapter/contract";
import { ShapeError } from "./adapter/parse";
import { countsStatus, type CheckStatus } from "./status";

/** A body the page can do without: what it read, or why it couldn't. One field that fails its validator fails the body
 * it is in, never the rest of the record: the panel that reads the body shows the failure by name, and every other
 * panel goes on with what it holds. */
export type Section<T> = { ok: true; value: T } | { ok: false; error: string };

export interface RecordModel {
  /** The project's identity; a failed read is shown where the page names the project. */
  project: Section<ServeProject>;
  /** The saved versions, oldest first, as `/api/versions` lists them. The record is these: without them there is
   * nothing to show, so a failed read of them is the page's own failure. */
  versions: ServeVersion[];
  /** The flow; a failed read is shown in the band, where the flow is read. */
  flow: Section<ServeFlow>;
}

const section = async <T>(read: Promise<T>): Promise<Section<T>> =>
  read.then(
    (value) => ({ ok: true, value }),
    (err: unknown) => ({ ok: false, error: err instanceof Error ? err.message : String(err) }),
  );

async function read(): Promise<RecordModel> {
  const [project, versions, flow] = await Promise.all([section(getProject()), getVersions(), section(getFlow())]);
  return { project, versions: versions.versions, flow };
}

export const loadRecord = read;

/** Read the record again, after the server said it changed. The result is a record of its own: the caller adopts it
 * into the model the page holds (`adoptRecord`) only once it knows the read is still the one that counts. */
export async function refreshRecord(): Promise<RecordModel> {
  forget();
  return read();
}

/** Make the model the page holds the one a read returned. The versions the page already shows keep their place. */
export function adoptRecord(rec: RecordModel, next: RecordModel): void {
  Object.assign(rec, next);
}

/** The page's name for a project: its title when it has one, else its id. */
export const projectName = (project: ServeProject): string => project.identity.title ?? project.project_id;

export const latestOf = (rec: RecordModel): ServeVersion | undefined => rec.versions.at(-1);
/** A version's place in the timeline, counted from 1. */
export const numberOf = (rec: RecordModel, v: ServeVersion): number => rec.versions.indexOf(v) + 1;
/** A version has a model when it has a kept build: the server serves the build's GLB. */
export const hasModel = (v: ServeVersion): boolean => v.build !== null;
export const withModel = (rec: RecordModel): ServeVersion[] => rec.versions.filter(hasModel);
export const byLabel = (rec: RecordModel, label: string | null): ServeVersion | undefined =>
  rec.versions.find((v) => v.version === label);

/** The shown version. It is always one the record holds, so a missing one is a broken page and throws. */
export function versionOf(rec: RecordModel, label: string | null): ServeVersion {
  const v = byLabel(rec, label);
  if (!v) throw new Error(`the record has no version ${label}`);
  return v;
}

/** The version a compare defaults to: the closest earlier version that has a model. */
export function previousModel(rec: RecordModel, v: ServeVersion): ServeVersion | null {
  return (
    withModel(rec)
      .filter((x) => numberOf(rec, x) < numberOf(rec, v))
      .at(-1) ?? null
  );
}
export function nearestModel(rec: RecordModel, v: ServeVersion): ServeVersion | null {
  const models = withModel(rec);
  if (!models.length) return null;
  const at = numberOf(rec, v);
  return models.reduce((a, b) => (Math.abs(numberOf(rec, b) - at) < Math.abs(numberOf(rec, a) - at) ? b : a));
}

/** The status of a version for its timeline step: from the counts of its kept build's check results, which is
 * nothing at all for a version with no kept build. */
export const versionStatus = (v: ServeVersion): CheckStatus => countsStatus(v.build?.counts ?? null);

export type Change = "added" | "removed" | "changed";
/** What the compare says of a part: its change, `same` when it judged the part unchanged, `uncompared` when it could not
 * judge it. */
export type CompareKind = Change | "same" | "uncompared";
const FLIP: Record<Change, Change> = { added: "removed", removed: "added", changed: "changed" };

/** What a changed part gained or lost, in mm³, as the compare measured it (`a_only_mm3`, `b_only_mm3`). */
export interface ChangeLine {
  kind: "added" | "removed";
  mm3: number;
}
/** What one entity of the record held on each side of a compare: the contract's own `before` and `after`, which are
 * absent for something added or removed. */
export type Sides = Pick<EntityDiffChange, "before" | "after">;
/** A parameter of a part that the compare changed: its name and the value each side holds. */
export interface ParameterDelta extends Sides {
  name: string;
  /** The element of a vector parameter this change is of; absent for the whole parameter. */
  index?: number;
  op: EntityDiffChange["op"];
}
/** A part the compare found added, removed or changed, with the lines of what the compare measured and the
 * parameters the entity diff changed. */
export interface PartChange {
  pn: string;
  change: Change;
  lines: ChangeLine[];
  parameters: ParameterDelta[];
}
/** A part the compare could not judge: its row says why, and the page never reads it as unchanged. */
export interface Uncompared {
  pn: string;
  message: string;
}
/** A change of the entity diff that is no parameter of a listed part: shown as the record holds it. */
export type RecordChange = Pick<EntityDiffChange, "kind" | "key" | "field" | "index" | "op" | "before" | "after">;
export interface Changes {
  parts: PartChange[];
  uncompared: Uncompared[];
  /** Entity changes the part lines don't hold: other kinds, and parameters of a part no row lists as changed. */
  record: RecordChange[];
  /** The parts the compare judged unchanged, by hash or by an exact partition: the only parts read as the same. */
  same: string[];
  /** The compare's own word that every part got an answer. */
  complete: boolean;
}

function partChange(row: CompareRow, flip: boolean): PartChange | null {
  if (row.state === "added" || row.state === "removed") {
    return { pn: row.pn, change: flip ? FLIP[row.state] : row.state, lines: [], parameters: [] };
  }
  if (row.state !== "changed") return null;
  const [gained, lost] = flip ? [row.a_only_mm3, row.b_only_mm3] : [row.b_only_mm3, row.a_only_mm3];
  const lines: ChangeLine[] = [];
  if (gained > 0) lines.push({ kind: "added", mm3: gained });
  if (lost > 0) lines.push({ kind: "removed", mm3: lost });
  return { pn: row.pn, change: "changed", lines, parameters: [] };
}

const OP_FLIP: Record<EntityDiffChange["op"], EntityDiffChange["op"]> = {
  added: "removed",
  removed: "added",
  changed: "changed",
};

/** One entity change read from `from` to `to`: the same change read the other way round swaps its sides. */
function oriented(c: EntityDiffChange, flip: boolean): EntityDiffChange {
  if (!flip) return c;
  const { before, after, ...rest } = c;
  const out: EntityDiffChange = { ...rest, op: OP_FLIP[c.op] };
  if (after !== undefined) out.before = after;
  if (before !== undefined) out.after = before;
  return out;
}

/** A parameter's name as the page prints it: a vector's element after its name, `size[1]`. */
export const parameterLabel = (x: { name: string; index?: number }): string =>
  x.index === undefined ? x.name : `${x.name}[${x.index}]`;

/** A parameter's key is `<PN>/<name>` and its field is `value`: the part and the name the model reads. A vector
 * edited element by element comes as one change per element, each with its `index`. */
function parameterOf(c: EntityDiffChange): { pn: string; name: string; index?: number } | null {
  if (c.kind !== "parameter" || c.field !== "value") return null;
  const at = c.key.indexOf("/");
  if (at <= 0 || at >= c.key.length - 1) return null;
  const found = { pn: c.key.slice(0, at), name: c.key.slice(at + 1) };
  return c.index === undefined ? found : { ...found, index: c.index };
}

/** Changes from `from` to `to`, from the server's compare of the two. The compare is asked in version order, so a
 * `from` later than `to` reads the same compare the other way round. */
export async function changesBetween(rec: RecordModel, from: ServeVersion, to: ServeVersion): Promise<Changes> {
  const flip = numberOf(rec, from) > numberOf(rec, to);
  const d = await (flip ? getCompare(to.version, from.version) : getCompare(from.version, to.version));
  const parts = d.parts.flatMap((row) => partChange(row, flip) ?? []);
  const byPn = new Map(parts.map((p) => [p.pn, p]));
  const record: RecordChange[] = [];
  for (const c of d.entities.changes) {
    const read = oriented(c, flip);
    const param = parameterOf(read);
    const owner = param ? byPn.get(param.pn) : undefined;
    if (param && owner) {
      const delta: ParameterDelta = { name: param.name, op: read.op, before: read.before, after: read.after };
      if (param.index !== undefined) delta.index = param.index;
      owner.parameters.push(delta);
    } else
      record.push({
        kind: read.kind,
        key: read.key,
        field: read.field,
        index: read.index,
        op: read.op,
        before: read.before,
        after: read.after,
      });
  }
  // A machine snapshot's change is no part's: it is shown under Record with the process as its key.
  for (const m of d.entities.machines) {
    const read = oriented(
      { kind: "machine", key: m.process, field: m.field, op: m.op, before: m.before, after: m.after, reasons: [] },
      flip,
    );
    record.push({
      kind: read.kind,
      key: read.key,
      field: read.field,
      op: read.op,
      before: read.before,
      after: read.after,
    });
  }
  const uncompared = d.parts.flatMap((row) =>
    row.state === "error" || row.state === "unknown" ? [{ pn: row.pn, message: row.message }] : [],
  );
  const same = d.parts.flatMap((row) => (row.state === "unchanged" ? [row.pn] : []));
  return { parts, uncompared, record, same, complete: d.complete };
}

/** What a compare says of each part: its change, `same` when the compare judged it unchanged, `uncompared` when it
 * gave no answer for it (a part with no row too), and null with no compare. The one reading the Parts tab and the model
 * share. The compare is indexed once, so asking of every part of a large version stays linear. */
export function compareKinds(d: Pick<Changes, "parts" | "same"> | null): (pn: string) => CompareKind | null {
  if (!d) return () => null;
  const changed = new Map(d.parts.map((p) => [p.pn, p.change]));
  const same = new Set(d.same);
  return (pn) => changed.get(pn) ?? (same.has(pn) ? "same" : "uncompared");
}

/** The check results of a version's kept build, read again only through the API's cache. The body must name the
 * build the record keeps for the version: results of another build (a rebuild the page's record doesn't hold yet, or
 * one it replaced) are refused, so no mark, count or colour borrows a build it doesn't describe. */
export async function keptChecks(v: ServeVersion): Promise<readonly CheckResult[]> {
  if (!v.build) throw new ShapeError(`${v.version} has no kept build`);
  const body = await getChecks(v.version);
  if (body.build_commit !== v.build.build_commit) {
    throw new ShapeError(
      `api/checks/${v.version} is about build ${body.build_commit}, not the kept build ${v.build.build_commit}`,
    );
  }
  return body.checks.checks;
}

/** How many results of each status a build's checks hold: the tally of the rows themselves. */
export function countsOf(results: readonly CheckResult[]): ServeCheckCounts {
  const counts: ServeCheckCounts = { pass: 0, fail: 0, warn: 0, unknown: 0, not_applicable: 0 };
  for (const r of results) counts[r.status] += 1;
  return counts;
}

/** A value of the record as the page prints it: a number or a word as it is, a list in brackets, anything else as
 * JSON. The record's own value, never a rounding of it. */
export function valueText(value: unknown): string {
  if (value === undefined) return "";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return `[${value.map(valueText).join(", ")}]`;
  return JSON.stringify(value);
}

/** A part's mark on the Checks tab: the worst status of the checks that name it. `pass` is a part whose every check
 * that applies passed; a part whose checks are all not applicable gets no mark. */
export type ResultMark = "fail" | "unknown" | "warn" | "pass";
/** The order of the marks, worst first: the same order a version's tally takes (status.ts `countsStatus`). */
const MARK_RANK: Record<ResultMark, number> = { fail: 0, unknown: 1, warn: 2, pass: 3 };

/** What a version's check results say of its parts on the Checks tab: each part's mark, and how many results that
 * are no pass name no part the page can place. */
export interface ResultMarks {
  marks: Map<string, ResultMark>;
  /** Results, not a pass and not `not_applicable`, whose subject names no part: a joint, a sweep side, a held joint,
   * a reach step, the project, or a pair the model can't place. While any does, no part shows `pass`. */
  unplaced: number;
  /** The parts whose every check passed but show no `pass`, because a result names no part: not a part with no check. */
  withheld: Set<string>;
}

/** The parts a result's subject names: the part itself (`<PN>`), the part of a load case (`<PN>/<case>`), or both parts
 * of a pair of instance paths (`<path>+<path>`, placed by `occurrences`, instance path -> PN). Empty for a subject that
 * names no part. */
export function subjectParts(
  subject: string,
  parts: ReadonlySet<string>,
  occurrences: ReadonlyMap<string, string>,
): string[] {
  if (parts.has(subject)) return [subject];
  const slash = subject.indexOf("/");
  if (slash > 0 && parts.has(subject.slice(0, slash))) return [subject.slice(0, slash)];
  const ends = subject.split("+");
  if (ends.length !== 2) return [];
  const pns = ends.flatMap((path) => occurrences.get(path) ?? []);
  return pns.length === 2 ? [...new Set(pns)] : [];
}

/** Part number -> the worst status of a check that names it, in its own word: a failure over a result not verified,
 * that over a warning, and that over a pass. A result names a part by its part number, by a load case of it, or as one
 * of a pair's two instances; a `not_applicable` result marks nothing. A result that is no pass and names no part the
 * page can place leaves every part without a `pass`: that part's checks may not all have passed. */
export function resultMarks(
  results: readonly CheckResult[],
  parts: ReadonlySet<string>,
  occurrences: ReadonlyMap<string, string> = new Map(),
): ResultMarks {
  const marks = new Map<string, ResultMark>();
  let unplaced = 0;
  for (const r of results) {
    if (r.status === "not_applicable") continue;
    const named = subjectParts(r.subject, parts, occurrences);
    if (!named.length && r.status !== "pass") unplaced += 1;
    for (const pn of named) {
      const was = marks.get(pn);
      if (!was || MARK_RANK[r.status] < MARK_RANK[was]) marks.set(pn, r.status);
    }
  }
  const withheld = new Set<string>();
  if (unplaced)
    for (const [pn, mark] of marks)
      if (mark === "pass") {
        marks.delete(pn);
        withheld.add(pn);
      }
  return { marks, unplaced, withheld };
}
