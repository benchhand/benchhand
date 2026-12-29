// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Facts derived from the record: which versions the page holds and which have a model, what changed between two
// versions, and which parts a check's results concern. Everything here is a function of the contract bodies
// (adapter/contract.ts); the only types it adds are the page's own views of them, which hold no field the record
// holds under another name. No words of its own.

import { forget, getCompare, getFlow, getProject, getVersions } from "./adapter/api";
import type { CheckResult, CompareRow, ServeFlow, ServeProject, ServeVersion } from "./adapter/contract";
import { countsStatus, type CheckStatus } from "./status";

export interface RecordModel {
  project: ServeProject;
  /** The saved versions, oldest first, as `/api/versions` lists them. */
  versions: ServeVersion[];
  flow: ServeFlow;
}

async function read(): Promise<RecordModel> {
  const [project, versions, flow] = await Promise.all([getProject(), getVersions(), getFlow()]);
  return { project, versions: versions.versions, flow };
}

export const loadRecord = read;

/** Read the record again, after the server said it changed, into the model the page holds. The versions the page
 * already shows keep their place. */
export async function refreshRecord(rec: RecordModel): Promise<void> {
  forget();
  Object.assign(rec, await read());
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
const FLIP: Record<Change, Change> = { added: "removed", removed: "added", changed: "changed" };

/** What a changed part gained or lost, in mm³, as the compare measured it (`a_only_mm3`, `b_only_mm3`). */
export interface ChangeLine {
  kind: "added" | "removed";
  mm3: number;
}
/** A part the compare found added, removed or changed, with the lines of what the compare measured. */
export interface PartChange {
  pn: string;
  change: Change;
  lines: ChangeLine[];
}
/** A part the compare could not judge: its row says why, and the page never reads it as unchanged. */
export interface Uncompared {
  pn: string;
  message: string;
}
export interface Changes {
  parts: PartChange[];
  uncompared: Uncompared[];
  /** The compare's own word that every part got an answer. */
  complete: boolean;
}

function partChange(row: CompareRow, flip: boolean): PartChange | null {
  if (row.state === "added" || row.state === "removed") {
    return { pn: row.pn, change: flip ? FLIP[row.state] : row.state, lines: [] };
  }
  if (row.state !== "changed") return null;
  const [gained, lost] = flip ? [row.a_only_mm3, row.b_only_mm3] : [row.b_only_mm3, row.a_only_mm3];
  const lines: ChangeLine[] = [];
  if (gained > 0) lines.push({ kind: "added", mm3: gained });
  if (lost > 0) lines.push({ kind: "removed", mm3: lost });
  return { pn: row.pn, change: "changed", lines };
}

/** Changes from `from` to `to`, from the server's compare of the two. The compare is asked in version order, so a
 * `from` later than `to` reads the same compare the other way round. */
export async function changesBetween(rec: RecordModel, from: ServeVersion, to: ServeVersion): Promise<Changes> {
  const flip = numberOf(rec, from) > numberOf(rec, to);
  const d = await (flip ? getCompare(to.version, from.version) : getCompare(from.version, to.version));
  const parts = d.parts.flatMap((row) => partChange(row, flip) ?? []);
  const uncompared = d.parts.flatMap((row) =>
    row.state === "error" || row.state === "unknown" ? [{ pn: row.pn, message: row.message }] : [],
  );
  return { parts, uncompared, complete: d.complete };
}

/** Part number -> the worst result of a check that names it, "fail" or "warn" (not verified), over the part numbers
 * the version holds: only a result whose subject is a part of the version marks one. */
export function resultMarks(results: readonly CheckResult[], parts: ReadonlySet<string>): Map<string, "fail" | "warn"> {
  const out = new Map<string, "fail" | "warn">();
  for (const r of results) {
    if (!parts.has(r.subject)) continue;
    if (r.status === "fail") out.set(r.subject, "fail");
    else if ((r.status === "unknown" || r.status === "warn") && !out.has(r.subject)) out.set(r.subject, "warn");
  }
  return out;
}
