// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Facts derived from the record: where the design stands, what blocks the next milestone, what changed between
// two versions and which parts a check's findings concern. Pure functions over API bodies; no strings of their own
// except record values.

import { DIFF_PAIRS, getAssembly, getDiff, getFlow, getPartsIndex, getProject, getVersions } from "./adapter/api";
import type {
  Assembly,
  Change,
  Check,
  Finding,
  Flow,
  Gate,
  PartSummary,
  Project,
  Value,
  Version,
} from "./adapter/types";

export interface RecordModel {
  versions: Version[];
  latest: string;
  flow: Flow;
  parts: PartSummary[];
  assembly: Assembly;
  project: Project;
}

export async function loadRecord(): Promise<RecordModel> {
  const [versions, flow, partsIndex, assembly, project] = await Promise.all([
    getVersions(),
    getFlow(),
    getPartsIndex(),
    getAssembly(),
    getProject(),
  ]);
  return { versions: versions.versions, latest: versions.latest, flow, parts: partsIndex.parts, assembly, project };
}

const gateById = (flow: Flow, id: string): Gate | undefined => flow.gates.find((g) => g.id === id);
const lastApproval = (gate: Gate | undefined) =>
  [...(gate?.history ?? [])].reverse().find((h) => h.state === "approved");
/** A decision title without its gate prefix: "VARIANT gate: D shaft-root swivel" -> "D shaft-root swivel". */
const choiceOf = (title: string): string => title.replace(/^[A-Z_ ]+gate:\s*/, "");

export type PhaseState = "off" | "done" | "current" | "notReached";

/** A phase's place against the current phase. */
function phaseState(p: { optional?: boolean; enabled?: boolean }, i: number, currentIndex: number): PhaseState {
  if (p.optional && !p.enabled) return "off";
  if (i < currentIndex) return "done";
  return i === currentIndex ? "current" : "notReached";
}

export interface Stale {
  version: string;
  observed: string;
  changed: string[];
}

/** The owner commitment a decision records, when the record names its basis items as changed since
 * (`flow.commitments[].invalidations`, record product 1.2.0). A legacy record has no commitments, so it has none. */
export function invalidatedBy(rec: RecordModel, decision: string): Stale | null {
  const c = (rec.flow.commitments ?? []).filter((x) => x.decision === decision && x.invalidations?.length).at(-1);
  const last = c?.invalidations?.at(-1);
  if (!c || !last) return null;
  return {
    version: c.version,
    observed: last.observed_on,
    changed: [...new Set((c.invalidations ?? []).flatMap((i) => i.changed))],
  };
}

export interface Commit {
  gate: string;
  decision: string;
  version: string | null;
  stale: Stale | null;
  kind: "chosen" | "approved";
  title?: string;
}

/** What a gate committed: an approval, the chosen concept, or a commitment whose basis the record says changed. */
function commitOf(rec: RecordModel, g: Gate): Commit | null {
  const a = lastApproval(g);
  if (!a) return null;
  const stale = invalidatedBy(rec, a.decision);
  const base = { gate: g.id, decision: a.decision, version: a.version, stale };
  if (g.id === "variant") return { ...base, kind: "chosen", title: choiceOf(a.title) };
  if ((rec.flow.milestones ?? []).includes(g.id) || stale) return { ...base, kind: "approved" };
  return null;
}

export interface PhaseSummary {
  id: string;
  state: PhaseState;
  commits: Commit[];
}

/** The five phases with their state and what each committed, from flow.json. */
export function phaseSummary(rec: RecordModel): PhaseSummary[] {
  const { flow } = rec;
  const currentIndex = flow.phases.findIndex((p) => p.stages.includes(flow.stage));
  return flow.phases.map((p, i) => ({
    id: p.id,
    state: phaseState(p, i, currentIndex),
    commits: flow.gates
      .filter((g) => p.stages.includes(g.stage))
      .map((g) => commitOf(rec, g))
      .filter((c): c is Commit => c !== null),
  }));
}

export type GroupKind = "blocked" | "tool" | "unproven" | "other";
export interface GroupedFinding {
  op: string;
  finding: Finding;
  segments?: string | null;
}

/** Assembly-access findings in the groups the owner reads: blocked paths, missing tool envelopes, unproven paths. */
export function findingGroups(check: Check): Record<GroupKind, GroupedFinding[]> {
  const groups: Record<GroupKind, GroupedFinding[]> = { blocked: [], tool: [], unproven: [], other: [] };
  for (const f of check.findings ?? []) {
    const op = f.subject?.assembly_operation ?? f.subject?.part ?? f.id;
    const segments = f.uncertainty?.match(/(\d+) segment/)?.[1] ?? null;
    if (f.code === "assembly.part_path_blocked") groups.blocked.push({ op, finding: f });
    else if (f.code === "assembly.access_unknown" && /is a name only/.test(f.uncertainty ?? "")) {
      groups.tool.push({ op, finding: f });
    } else if (f.code === "assembly.access_unknown") groups.unproven.push({ op, finding: f, segments });
    else groups.other.push({ op, finding: f });
  }
  return groups;
}

/** The next open milestone and the failed checks on a version that block it. */
export function blockerFor(rec: RecordModel, version: Version) {
  const milestone = (rec.flow.milestones ?? [])
    .map((id) => gateById(rec.flow, id))
    .find((g) => g && g.state !== "approved");
  const failed = version.checks.filter((c) => c.result === "fail");
  return {
    milestone: milestone?.id ?? null,
    failed: failed.map((c) => ({ family: c.family, groups: findingGroups(c) })),
  };
}

export const withModel = (rec: RecordModel): Version[] => rec.versions.filter((v) => v.glb);
export const byLabel = (rec: RecordModel, label: string | null): Version | undefined =>
  rec.versions.find((v) => v.label === label);

/** The shown version. It is always one the record holds, so a missing one is a broken page and throws. */
export function versionOf(rec: RecordModel, label: string | null): Version {
  const v = byLabel(rec, label);
  if (!v) throw new Error(`the record has no version ${label}`);
  return v;
}

/** The version a compare defaults to: the closest earlier version that has a model. */
export function previousModel(rec: RecordModel, v: Version): Version | null {
  return (
    withModel(rec)
      .filter((x) => x.number < v.number)
      .at(-1) ?? null
  );
}
export function nearestModel(rec: RecordModel, v: Version): Version | null {
  const models = withModel(rec);
  if (!models.length) return null;
  return models.reduce((a, b) => (Math.abs(b.number - v.number) < Math.abs(a.number - v.number) ? b : a));
}

const FLIP: Record<Change, Change> = { added: "removed", removed: "added", changed: "changed" };

export interface PartChange {
  pn: string;
  change: Change;
  params: { name: string; from: Value; to: Value }[];
}
export interface RecordFieldChange {
  file: string;
  path: string;
  from: Value;
  to: Value;
}
export interface Changes {
  recorded: boolean;
  parts: PartChange[];
  records: RecordFieldChange[];
}

/** Changes from `from` to `to`: the recorded diff when the pair has one, else the recorded part lists. */
export async function changesBetween(from: Version, to: Version): Promise<Changes> {
  const pair = DIFF_PAIRS.find(
    ([a, b]) => (a === from.label && b === to.label) || (a === to.label && b === from.label),
  );
  if (pair) {
    const d = await getDiff(pair[0], pair[1]);
    const flip = pair[0] !== from.label;
    const parts = d.parts.map((p) => ({
      pn: p.PN,
      change: flip ? FLIP[p.change] : p.change,
      params: (p.params ?? []).map((x) => (flip ? { name: x.name, from: x.to, to: x.from } : x)),
    }));
    const records = d.record
      .filter((r) => r.count > 0)
      .flatMap((r) =>
        r.changes.map((c) => ({ file: r.file, path: c.path, from: flip ? c.to : c.from, to: flip ? c.from : c.to })),
      );
    return { recorded: true, parts, records };
  }
  const a = new Set(from.parts);
  const b = new Set(to.parts);
  const parts: PartChange[] = [
    ...[...b].filter((pn) => !a.has(pn)).map((pn) => ({ pn, change: "added" as const, params: [] })),
    ...[...a].filter((pn) => !b.has(pn)).map((pn) => ({ pn, change: "removed" as const, params: [] })),
  ];
  return { recorded: false, parts, records: [] };
}

/** Assembly operation id -> part number, resolving `@occurrence` references. */
export function operationParts(assembly: Assembly): Map<string, string | undefined> {
  const occ = new Map(assembly.occurrences.map((o) => [o.id, o.PN]));
  return new Map(
    assembly.operations.map((o) => [o.id, o.part?.startsWith("@") ? (occ.get(o.part.slice(1)) ?? o.part) : o.part]),
  );
}

/** Part number -> worst finding outcome on a version: "fail" or "warn" (not verified). */
export function findingMarks(rec: RecordModel, version: Version): Map<string, "fail" | "warn"> {
  const opPart = operationParts(rec.assembly);
  const out = new Map<string, "fail" | "warn">();
  for (const c of version.checks) {
    for (const f of c.findings ?? []) {
      const op = f.subject?.assembly_operation;
      const pn = (op ? opPart.get(op) : undefined) ?? f.subject?.part;
      if (!pn) continue;
      if (f.outcome === "fail") out.set(pn, "fail");
      else if (!out.has(pn)) out.set(pn, "warn");
    }
  }
  return out;
}

/** Customer equipment, drawn for fit and ghosted on the model. */
export const referenceParts = (rec: RecordModel): Set<string> =>
  new Set(rec.assembly.subassemblies.filter((s) => s.id === "customer-equipment").flatMap((s) => s.parts));

/** The worst check result on a version, for its timeline step. */
export function worstResult(version: Version): "nodata" | "fail" | "warn" | "pass" {
  const r = version.checks.map((c) => c.result);
  if (!r.length) return "nodata";
  if (r.includes("fail")) return "fail";
  if (r.includes("unknown")) return "warn";
  return "pass";
}
