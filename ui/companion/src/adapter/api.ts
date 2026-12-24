// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page's only door to the record: JSON files under api/ (the fixtures of this package, fixtures/api/).
//
// TODO(M6.1a0): read the record through M6.1a0's contracts and the record server once they land. The URLs and the
// body types here are the adapter's own (types.ts, checked by parse.ts). M6.2a mounts the real API and the event
// stream.

import { fetchRecord, LIMITS } from "../url";
import {
  assemblyBody,
  conceptsBody,
  decisionsBody,
  diffBody,
  eventsBody,
  filesBody,
  flowBody,
  metricsBody,
  type Parser,
  partBody,
  partsIndexBody,
  projectBody,
  requirementsBody,
  ShapeError,
  versionsBody,
} from "./parse";

/** One cache per parser, so a path two getters could both name (a part numbered `index` and `parts/index`) never
 * hands one getter the other's body. */
const caches = new WeakMap<Parser<unknown>, Map<string, Promise<unknown>>>();

/** GET api/<path>.json on the page's origin (no redirect, url.ts) and check it against its shape (parse.ts),
 * cached until it fails. A failure names the path and what was wrong. */
async function get<T>(path: string, parse: Parser<T>): Promise<T> {
  let cache = caches.get(parse);
  if (!cache) {
    cache = new Map();
    caches.set(parse, cache);
  }
  let pending = cache.get(path);
  if (!pending) {
    pending = fetchRecord(`api/${path}.json`, LIMITS.json).then((bytes) => {
      const body: unknown = JSON.parse(new TextDecoder().decode(bytes));
      return parse(body, `api/${path}`);
    });
    cache.set(path, pending);
  }
  try {
    // SAFETY: this cache holds only what `parse` returned, so the value has its type.
    return (await pending) as T;
  } catch (err) {
    cache.delete(path);
    throw err;
  }
}

/** An id the page puts in a path: one path segment, never `.` or `..`. */
const segment = (id: string): string => {
  if (!id || id === "." || id === ".." || /[/\\?#%]/.test(id))
    throw new ShapeError(`${JSON.stringify(id)} is not an id`);
  return id;
};
/** A body that names what it is about must name what was asked for. */
const about = <T>(body: T, at: string, got: unknown, want: string): T => {
  if (got !== want) throw new ShapeError(`${at} is about ${JSON.stringify(got)}, not ${JSON.stringify(want)}`);
  return body;
};

export const getVersions = () => get("versions", versionsBody);
export const getFlow = () => get("flow", flowBody);
export const getPartsIndex = () => get("parts/index", partsIndexBody);
export const getPart = async (pn: string) => {
  const p = await get(`parts/${segment(pn)}`, partBody);
  return about(p, `api/parts/${pn}`, p.part.PN, pn);
};
export const getAssembly = () => get("assembly", assemblyBody);
export const getProject = () => get("project", projectBody);
export const getDecisions = () => get("decisions", decisionsBody);
export const getRequirements = () => get("requirements", requirementsBody);
export const getConcepts = () => get("concepts", conceptsBody);
export const getFiles = async (version: string) => {
  const f = await get(`files/${segment(version)}`, filesBody);
  return about(f, `api/files/${version}`, f.version, version);
};
export const getMetrics = async (version: string) => {
  const m = await get(`metrics/${segment(version)}`, metricsBody);
  return about(m, `api/metrics/${version}`, m.version, version);
};
export const getEvents = () => get("events", eventsBody);

/** The precomputed diff pairs the fixtures hold (fixtures/api/diff/). */
export const DIFF_PAIRS: readonly (readonly [string, string])[] = [
  ["v2", "v4"],
  ["v4", "v6"],
  ["v2", "v6"],
];
export const getDiff = async (from: string, to: string) => {
  const d = await get(`diff/${segment(from)}-${segment(to)}`, diffBody);
  return about(d, `api/diff/${from}-${to}`, `${d.from}-${d.to}`, `${from}-${to}`);
};
