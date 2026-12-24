// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The adapter's boundary: every body is checked against the shape types.ts gives it before the page reads it, and
// mapped to the page's own view where the two differ (a version's checks carry a status, status.ts). A body that
// does not match throws with the path of the first field that is wrong, so the page shows an error instead of
// reading a guess. An explicit null where the shape has no null, a bool where it wants a number, and a missing
// required field are all refused; fields the shape does not name are left out.
//
// TODO(M6.1a0): replace these parsers with the generated validators of contracts/serve (#1230) once it lands on main,
// keeping the mapping to the view types here.

import { count, judge, worstStatus } from "../status";
import type {
  Assembly,
  Check,
  ConceptsBody,
  DecisionsBody,
  DiffBody,
  EventsBody,
  FilesBody,
  Finding,
  Flow,
  MetricsBody,
  PartBody,
  PartsIndex,
  Project,
  RequirementsBody,
  ScoreRow,
  Value,
  Version,
  VersionsBody,
} from "./types";

export type Parser<T> = (x: unknown, at: string) => T;

/** A body, or a field of one, that does not have the shape the page reads. */
export class ShapeError extends Error {}
const fail = (at: string, want: string): never => {
  throw new ShapeError(`${at} is not ${want}`);
};

const isObject = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);

const str: Parser<string> = (x, at) => (typeof x === "string" ? x : fail(at, "a string"));
const num: Parser<number> = (x, at) => (typeof x === "number" && Number.isFinite(x) ? x : fail(at, "a number"));
const int: Parser<number> = (x, at) => (Number.isSafeInteger(x) ? (x as number) : fail(at, "a whole number"));
const bool: Parser<boolean> = (x, at) => (typeof x === "boolean" ? x : fail(at, "true or false"));
/** Anything: the status mapping judges it (status.ts). */
const raw: Parser<unknown> = (x) => x;
const value: Parser<Value> = (x, at) =>
  x === null || typeof x === "string" || typeof x === "boolean" ? x : num(x, at);
const oneOf =
  <T extends string>(...values: T[]): Parser<T> =>
  (x, at) =>
    values.includes(x as T) ? (x as T) : fail(at, `one of ${values.join(", ")}`);
const nullable =
  <T>(p: Parser<T>): Parser<T | null> =>
  (x, at) =>
    x === null ? null : p(x, at);
/** An optional field: absent is fine, an explicit null is not. */
const opt =
  <T>(p: Parser<T>): Parser<T | undefined> =>
  (x, at) =>
    x === undefined ? undefined : p(x, at);
const list =
  <T>(p: Parser<T>): Parser<T[]> =>
  (x, at) =>
    Array.isArray(x) ? x.map((item, i) => p(item, `${at}[${i}]`)) : fail(at, "a list");
const dict =
  <T>(p: Parser<T>): Parser<Record<string, T>> =>
  (x, at) =>
    isObject(x)
      ? Object.fromEntries(Object.entries(x).map(([k, v]) => [k, p(v, `${at}.${k}`)]))
      : fail(at, "an object");

type Shape = Record<string, Parser<unknown>>;
type Out<S extends Shape> = { [K in keyof S]: ReturnType<S[K]> };
const shape =
  <S extends Shape>(fields: S): Parser<Out<S>> =>
  (x, at) => {
    if (!isObject(x)) return fail(at, "an object");
    const out: Record<string, unknown> = {};
    for (const [k, p] of Object.entries(fields)) {
      const v = p(x[k], `${at}.${k}`);
      if (v !== undefined) out[k] = v;
    }
    return out as Out<S>;
  };

const outcome = oneOf("pass", "fail", "unknown", "not_applicable");

const finding: Parser<Finding> = shape({
  id: str,
  code: str,
  severity: opt(oneOf("critical", "major", "minor")),
  outcome,
  subject: opt(shape({ assembly_operation: opt(str), part: opt(str) })),
  uncertainty: opt(str),
  message: opt(str),
  consequence: opt(str),
  remedy: opt(str),
});

/** A check as the record holds it, mapped to the page's view: its status, the reason it reads short of its result,
 * and the counts it credits, from the whole evidence and its findings (status.ts). */
const check: Parser<Check> = (x, at) => {
  const c = shape({
    family: str,
    producer: opt(str),
    findings: opt(list(finding)),
    result: raw,
    complete: raw,
    outcomes: raw,
    expected: raw,
    outcome_counts: raw,
  })(x, at);
  const findings = c.findings ?? [];
  const { status, doubt, counts } = judge({ ...c, findings });
  const expected = count(c.expected);
  return { family: c.family, status, doubt, producer: c.producer, findings, expected: expected || null, counts };
};

/** One check per family. A family the record holds more than once reads as its worst record, never better than
 * not verified, with no counts credited: the Checks row, the timeline and the blockers then read the same check. */
function onePerFamily(checks: Check[]): Check[] {
  const byFamily = new Map<string, Check[]>();
  for (const c of checks) byFamily.set(c.family, [...(byFamily.get(c.family) ?? []), c]);
  return [...byFamily.values()].flatMap(([first, ...rest]): Check[] => {
    if (!first) return [];
    if (!rest.length) return [first];
    const same = [first, ...rest];
    return [
      {
        family: first.family,
        status: worstStatus([...same.map((c) => c.status), "unknown"]),
        doubt: "duplicate",
        producer: first.producer,
        findings: same.flatMap((c) => c.findings),
        expected: null,
        counts: null,
      },
    ];
  });
}

const version: Parser<Version> = (x, at) => {
  const v = shape({
    label: str,
    number: int,
    parts: list(str),
    glb: nullable(str),
    gate_events: list(shape({ decision: str, gate: str, state: str, version: str })),
    sealed: bool,
    checks: list(check),
  })(x, at);
  return { ...v, checks: onePerFamily(v.checks) };
};

export const versionsBody: Parser<VersionsBody> = shape({ latest: str, versions: list(version) });

export const flowBody: Parser<Flow> = shape({
  stage: str,
  stages: list(shape({ id: str, index: int, title: str })),
  phases: list(shape({ id: str, title: str, stages: list(str), optional: opt(bool), enabled: opt(bool) })),
  milestones: opt(list(str)),
  gates: list(
    shape({
      id: str,
      stage: str,
      state: str,
      history: list(shape({ decision: str, title: str, date: str, state: str, version: nullable(str) })),
    }),
  ),
  commitments: opt(
    list(
      shape({
        decision: str,
        version: str,
        invalidations: opt(list(shape({ observed_on: str, changed: list(str) }))),
      }),
    ),
  ),
});

export const partsIndexBody: Parser<PartsIndex> = shape({
  parts: list(shape({ PN: str, title: str, make_buy: str })),
});

export const partBody: Parser<PartBody> = shape({
  part: shape({ PN: str, make_buy: str, material: opt(str) }),
  params: opt(dict(value)),
});

export const assemblyBody: Parser<Assembly> = shape({
  subassemblies: list(shape({ id: str, title: str, parts: list(str) })),
  occurrences: list(shape({ id: str, PN: str })),
  operations: list(shape({ id: str, part: opt(str) })),
});

const said = opt(shape({ value: opt(str) }));
export const projectBody: Parser<Project> = shape({
  id: str,
  use_case: opt(shape({ purpose: said, users: said })),
});

export const decisionsBody: Parser<DecisionsBody> = shape({
  decisions: list(shape({ id: str, title: str, date: str, summary: opt(str), refs: opt(list(str)) })),
});

export const requirementsBody: Parser<RequirementsBody> = shape({
  requirements: list(shape({ id: str, text: str, priority: str, verification: opt(shape({ method: opt(str) })) })),
});

const scoreRow: Parser<ScoreRow> = (x, at) => {
  const row = dict((v, where) => (typeof v === "string" ? v : num(v, where)))(x, at);
  return { ...row, criterion: str(row.criterion, `${at}.criterion`) };
};

export const conceptsBody: Parser<ConceptsBody> = shape({
  study: opt(str),
  images: opt(list(str)),
  scoring: opt(list(scoreRow)),
  handoff: opt(
    shape({
      variant: opt(shape({ label: str })),
      alternatives: opt(list(shape({ label: str, disposition: str }))),
    }),
  ),
});

export const filesBody: Parser<FilesBody> = shape({
  version: str,
  files: list(
    shape({
      id: str,
      name: str,
      kind: str,
      format: str,
      stage: opt(str),
      size: opt(int),
      url: opt(str),
      check: opt(str),
      part: opt(str),
    }),
  ),
});

export const metricsBody: Parser<MetricsBody> = shape({
  version: str,
  parts: dict(shape({ volume_mm3: opt(num), area_mm2: opt(num), bbox_mm: opt(shape({ size: opt(list(num)) })) })),
});

const change = oneOf("added", "removed", "changed");
export const diffBody: Parser<DiffBody> = shape({
  from: str,
  to: str,
  parts: list(shape({ PN: str, change, params: opt(list(shape({ name: str, from: value, to: value }))) })),
  record: list(shape({ file: str, count: int, changes: list(shape({ path: str, from: value, to: value })) })),
});

export const eventsBody: Parser<EventsBody> = shape({
  build: list(
    shape({
      at: num,
      type: str,
      data: shape({
        version: opt(str),
        percent: opt(num),
        step: opt(str),
        kind: opt(str),
        family: opt(str),
        result: opt(str),
      }),
    }),
  ),
});
