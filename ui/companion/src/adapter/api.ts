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
  versionsBody,
} from "./parse";

const cache = new Map<string, Promise<unknown>>();

/** GET api/<path>.json on the page's origin (no redirect, url.ts) and check it against its shape (parse.ts),
 * cached until it fails. A failure names the path and what was wrong. */
async function get<T>(path: string, parse: Parser<T>): Promise<T> {
  let pending = cache.get(path);
  if (!pending) {
    pending = fetchRecord(`api/${path}.json`, LIMITS.json).then((bytes) => {
      const body: unknown = JSON.parse(new TextDecoder().decode(bytes));
      return parse(body, `api/${path}`);
    });
    cache.set(path, pending);
  }
  try {
    // SAFETY: each path is cached by one getter below, with one parser, so the cached value has that parser's type.
    return (await pending) as T;
  } catch (err) {
    cache.delete(path);
    throw err;
  }
}

export const getVersions = () => get("versions", versionsBody);
export const getFlow = () => get("flow", flowBody);
export const getPartsIndex = () => get("parts/index", partsIndexBody);
export const getPart = (pn: string) => get(`parts/${pn}`, partBody);
export const getAssembly = () => get("assembly", assemblyBody);
export const getProject = () => get("project", projectBody);
export const getDecisions = () => get("decisions", decisionsBody);
export const getRequirements = () => get("requirements", requirementsBody);
export const getConcepts = () => get("concepts", conceptsBody);
export const getFiles = (version: string) => get(`files/${version}`, filesBody);
export const getMetrics = (version: string) => get(`metrics/${version}`, metricsBody);
export const getEvents = () => get("events", eventsBody);

/** The precomputed diff pairs the fixtures hold (fixtures/api/diff/). */
export const DIFF_PAIRS: readonly (readonly [string, string])[] = [
  ["v2", "v4"],
  ["v4", "v6"],
  ["v2", "v6"],
];
export const getDiff = (from: string, to: string) => get(`diff/${from}-${to}`, diffBody);
