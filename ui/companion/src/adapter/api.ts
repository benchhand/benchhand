// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page's only door to the record: JSON files under api/ (the fixtures of this package, fixtures/api/).
//
// TODO(M6.1a0): read the record through M6.1a0's contracts and the record server once they land. The URLs and the
// body types here are the adapter's own (types.ts). M6.2a mounts the real API and the event stream.

import type {
  Assembly,
  ConceptsBody,
  DecisionsBody,
  DiffBody,
  EventsBody,
  FilesBody,
  Flow,
  MetricsBody,
  PartBody,
  PartsIndex,
  Project,
  RequirementsBody,
  VersionsBody,
} from "./types";

const cache = new Map<string, Promise<unknown>>();

/** GET api/<path>.json, cached until it fails. A failure names the path and the status. */
async function get<T>(path: string): Promise<T> {
  let pending = cache.get(path);
  if (!pending) {
    pending = fetch(`api/${path}.json`).then((res) => {
      if (!res.ok) throw new Error(`GET api/${path} returned ${res.status}`);
      return res.json() as Promise<unknown>;
    });
    cache.set(path, pending);
  }
  try {
    return (await pending) as T;
  } catch (err) {
    cache.delete(path);
    throw err;
  }
}

export const getVersions = () => get<VersionsBody>("versions");
export const getFlow = () => get<Flow>("flow");
export const getPartsIndex = () => get<PartsIndex>("parts/index");
export const getPart = (pn: string) => get<PartBody>(`parts/${pn}`);
export const getAssembly = () => get<Assembly>("assembly");
export const getProject = () => get<Project>("project");
export const getDecisions = () => get<DecisionsBody>("decisions");
export const getRequirements = () => get<RequirementsBody>("requirements");
export const getConcepts = () => get<ConceptsBody>("concepts");
export const getFiles = (version: string) => get<FilesBody>(`files/${version}`);
export const getMetrics = (version: string) => get<MetricsBody>(`metrics/${version}`);
export const getEvents = () => get<EventsBody>("events");

/** The precomputed diff pairs the fixtures hold (fixtures/api/diff/). */
export const DIFF_PAIRS: readonly (readonly [string, string])[] = [
  ["v2", "v4"],
  ["v4", "v6"],
  ["v2", "v6"],
];
export const getDiff = (from: string, to: string) => get<DiffBody>(`diff/${from}-${to}`);
