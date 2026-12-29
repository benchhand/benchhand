// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The adapter's boundary: a body is checked before the page reads it, and what comes out is the contract's own type
// (contract.ts), never a shape of the page's. The page has no validator of the contract's schema to run (the Ajv
// validators are generated for tests, not shipped), so each parser checks the fields the page reads: a missing one, a
// wrong type, an explicit null where the contract has none, or a count that is not a whole number throws with the path
// of the first field that is wrong, and the page shows an error instead of reading a guess. The server validates
// every body against its schema before it sends it, and a Python test validates the fixtures the same way
// (packages/benchhand-core/tests/preview/test_companion_fixtures.py), so a field the page does not read is the
// contract's.

import type {
  ServeChecks,
  ServeCompare,
  ServeEvent,
  ServeFiles,
  ServeFlow,
  ServePart,
  ServePartsIndex,
  ServeProject,
  ServeVersions,
} from "./contract";

export type Parser<T> = (x: unknown, at: string) => T;

/** A body, or a field of one, that does not have the shape the page reads. */
export class ShapeError extends Error {}
const fail = (at: string, want: string): never => {
  throw new ShapeError(`${at} is not ${want}`);
};

const isObject = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);

const str: Parser<string> = (x, at) => (typeof x === "string" ? x : fail(at, "a string"));
const num: Parser<number> = (x, at) => (typeof x === "number" && Number.isFinite(x) ? x : fail(at, "a number"));
const count: Parser<number> = (x, at) =>
  typeof x === "number" && Number.isSafeInteger(x) && x >= 0 ? x : fail(at, "a whole number of zero or more");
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

/** An object whose named fields pass their parsers. The object itself is what comes out. */
const shape =
  (fields: Record<string, Parser<unknown>>): Parser<Record<string, unknown>> =>
  (x, at) => {
    if (!isObject(x)) return fail(at, "an object");
    for (const [k, p] of Object.entries(fields)) p(x[k], `${at}.${k}`);
    return x;
  };

/** A parser that checks `fields` and gives the body back as the contract type `T`.
 *
 * SAFETY: only the named fields are checked here. The rest of `T` holds because the server validates a body against
 * its schema before it sends it, and the tests validate the fixtures the same way (the module comment). */
const body =
  <T>(fields: Record<string, Parser<unknown>>): Parser<T> =>
  (x, at) =>
    shape(fields)(x, at) as T;

const STATUS = oneOf("pass", "fail", "warn", "unknown", "not_applicable");
const counts = shape({ pass: count, fail: count, warn: count, unknown: count, not_applicable: count });

export const versionsBody: Parser<ServeVersions> = body({
  versions: list(
    shape({
      version: str,
      message: str,
      summary: str,
      build: nullable(shape({ build_commit: str, counts })),
    }),
  ),
  previous: nullable(str),
});

export const projectBody: Parser<ServeProject> = body({
  project_id: str,
  identity: shape({ title: opt(str) }),
});

export const flowBody: Parser<ServeFlow> = body({
  current: str,
  stages: list(shape({ id: str, title: str })),
  transitions: list(shape({ from: str, to: str })),
  conditions: list(shape({ to: str, message: str, next: str, result: oneOf("pass", "fail", "unknown") })),
});

export const partsIndexBody: Parser<ServePartsIndex> = body({
  version: str,
  parts: list(shape({ pn: str, title: str, supply: oneOf("make", "buy", "existing") })),
});

export const partBody: Parser<ServePart> = body({
  version: str,
  pn: str,
  // `parameters` may be absent (a part with none), never null: an absent map is the part's own word that it has none.
  part: shape({ title: str, supply: oneOf("make", "buy", "existing"), parameters: opt(shape({})) }),
});

export const checksBody: Parser<ServeChecks> = body({
  version: str,
  build_commit: str,
  checks: shape({
    checks: list(
      shape({
        milestone: oneOf("save", "build", "release"),
        check: str,
        subject: str,
        status: STATUS,
        message: str,
        basis: opt(oneOf("machine", "calibrated", "generic")),
        reason: opt(str),
        measured: opt(shape({ quantity: str, value: num, unit: str })),
      }),
    ),
  }),
});

export const filesBody: Parser<ServeFiles> = body({
  version: str,
  files: list(shape({ path: str, size: count })),
});

const ROW_STATE = oneOf("unchanged", "changed", "added", "removed", "error", "unknown");
export const compareBody: Parser<ServeCompare> = body({
  a: shape({ version: str }),
  b: shape({ version: str }),
  entities: shape({
    changes: list(
      shape({ kind: str, key: str, field: opt(str), index: opt(count), op: oneOf("added", "removed", "changed") }),
    ),
    machines: list(shape({ process: str, field: str, op: oneOf("added", "removed", "changed") })),
  }),
  parts: list(shape({ pn: str, state: ROW_STATE })),
  complete: (x, at) => (typeof x === "boolean" ? x : fail(at, "true or false")),
});

/** One event of the stream, from the JSON of a message's `data` line. An event of a type this page doesn't know is
 * an error, since a type the contract adds should show up here rather than be dropped. */
export const eventBody: Parser<ServeEvent> = (x, at) => {
  if (!isObject(x)) return fail(at, "an object");
  const type = oneOf(
    "version.saved",
    "build.queued",
    "build.started",
    "build.finished",
    "build.attached",
    "build.failed",
    "release.composed",
    "flow.stage_changed",
    "resync",
  )(x.type, `${at}.type`);
  const fields: Record<string, Record<string, Parser<unknown>>> = {
    "version.saved": { version: str },
    "build.queued": { version: str, job: str },
    "build.started": { version: str, job: str },
    "build.finished": { version: str, job: str },
    "build.attached": { version: str, build_commit: str },
    "build.failed": { version: str, job: str, reason: str },
    "release.composed": { version: str, tag: str },
    "flow.stage_changed": { from: nullable(str), to: str },
    resync: {},
  };
  // SAFETY: the type is one of the contract's, and the fields the page reads of it were checked.
  return shape(fields[type] ?? {})(x, at) as unknown as ServeEvent;
};
