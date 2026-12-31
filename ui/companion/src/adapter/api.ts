// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The page's only door to the record: the read API of `benchhand serve` (`GET /api/...`, contracts/serve/), on the
// page's own origin. Each body is fetched without a redirect and within a byte cap (url.ts), checked against what the
// page reads of it (parse.ts) and cached until it fails. A failure names the route and what was wrong. The model and
// a file's bytes are not bodies: they are URLs (`modelUrl`, `fileUrl`) that the stage and the Files tab fetch.

import type {
  ServeChecks,
  ServeCompare,
  ServeDecisions,
  ServeExploration,
  ServeExplorations,
  ServeFiles,
  ServeFlow,
  ServePart,
  ServePartsIndex,
  ServeProject,
  ServeRequirements,
  ServeVersions,
} from "./contract";
import {
  checksBody,
  compareBody,
  decisionsBody,
  explorationBody,
  explorationsBody,
  filesBody,
  flowBody,
  type Parser,
  partBody,
  partsIndexBody,
  projectBody,
  requirementsBody,
  ShapeError,
  versionsBody,
} from "./parse";
import { fetchRecord, LIMITS } from "../url";

/** The route of the event stream, the one body the page does not read whole (events.ts). */
export const EVENTS_URL = "api/events";

const cache = new Map<string, Promise<unknown>>();

/** GET `api/<route>` (no redirect, url.ts), check it with `parse`, and keep it until it fails or `forget` drops it. */
async function get<T>(route: string, parse: Parser<T>): Promise<T> {
  let pending = cache.get(route);
  if (!pending) {
    pending = fetchRecord(`api/${route}`, LIMITS.json).then((bytes) => {
      const body: unknown = JSON.parse(new TextDecoder().decode(bytes));
      return parse(body, `api/${route}`);
    });
    cache.set(route, pending);
  }
  try {
    // SAFETY: a route's entry holds what the one parser of that route returned.
    return (await pending) as T;
  } catch (err) {
    cache.delete(route);
    throw err;
  }
}

/** Drop what was read of the record, so the next read asks the server again: after the record changed. */
export function forget(): void {
  cache.clear();
}

/** A version the page puts in a path or a query: one segment, never `.` or `..`, nothing the URL syntax reads. */
const segment = (version: string): string => {
  if (!version || version === "." || version === ".." || /[/\\?#%]/.test(version))
    throw new ShapeError(`${JSON.stringify(version)} is not a version`);
  return encodeURIComponent(version);
};
/** A body that names the version it is about must name the one asked for. */
const about = <T>(body: T, at: string, got: string, want: string): T => {
  if (got !== want) throw new ShapeError(`${at} is about ${JSON.stringify(got)}, not ${JSON.stringify(want)}`);
  return body;
};

export const getProject = (): Promise<ServeProject> => get("project", projectBody);
export const getVersions = (): Promise<ServeVersions> => get("versions", versionsBody);
export const getFlow = (): Promise<ServeFlow> => get("flow", flowBody);

export const getParts = async (version: string): Promise<ServePartsIndex> => {
  const route = `parts/index?version=${segment(version)}`;
  const body = await get(route, partsIndexBody);
  return about(body, `api/${route}`, body.version, version);
};
/** One part of a version: its part.toml, whose parameters the Parts tab lists. */
export const getPart = async (version: string, pn: string): Promise<ServePart> => {
  if (!/^[A-Z]{2,5}-\d{4}$/.test(pn)) throw new ShapeError(`${JSON.stringify(pn)} is not a part number`);
  const route = `parts/${pn}?version=${segment(version)}`;
  const body = await get(route, partBody);
  about(body, `api/${route}`, body.pn, pn);
  return about(body, `api/${route}`, body.version, version);
};
export const getChecks = async (version: string): Promise<ServeChecks> => {
  const route = `checks/${segment(version)}`;
  const body = await get(route, checksBody);
  return about(body, `api/${route}`, body.version, version);
};
export const getFiles = async (version: string): Promise<ServeFiles> => {
  const route = `files/${segment(version)}`;
  const body = await get(route, filesBody);
  return about(body, `api/${route}`, body.version, version);
};
/** Each requirement of a saved version, with its pairs' results and its requirements_met outcome. */
export const getRequirements = async (version: string): Promise<ServeRequirements> => {
  const route = `requirements?version=${segment(version)}`;
  const body = await get(route, requirementsBody);
  return about(body, `api/${route}`, body.version, version);
};
/** Each decision of a saved version, with its status and approval as the file states them. */
export const getDecisions = async (version: string): Promise<ServeDecisions> => {
  const route = `decisions?version=${segment(version)}`;
  const body = await get(route, decisionsBody);
  return about(body, `api/${route}`, body.version, version);
};
/** Each exploration of a saved version's tree, by id, with its round count. */
export const getExplorations = async (version: string): Promise<ServeExplorations> => {
  const route = `explorations?version=${segment(version)}`;
  const body = await get(route, explorationsBody);
  return about(body, `api/${route}`, body.version, version);
};
/** One exploration of a saved version and each of its rounds, by number. The body must be the exploration asked for. */
export const getExploration = async (version: string, id: string): Promise<ServeExploration> => {
  if (!/^EX-\d{3}$/.test(id)) throw new ShapeError(`${JSON.stringify(id)} is not an exploration id`);
  const route = `explorations/${id}?version=${segment(version)}`;
  const body = await get(route, explorationBody);
  about(body, `api/${route}`, body.exploration.id, id);
  return about(body, `api/${route}`, body.version, version);
};
/** One file of a version's tree as text: the file route's bytes, decoded as UTF-8, within the body cap. A file that
 * isn't UTF-8 is an error, never text with replacement characters. */
export const getText = async (version: string, path: string): Promise<string> =>
  new TextDecoder("utf-8", { fatal: true }).decode(await fetchRecord(fileUrl(version, path), LIMITS.json));

/** The compare of two saved versions, `from` the older. */
export const getCompare = async (from: string, to: string): Promise<ServeCompare> => {
  const route = `diff/${segment(from)}-${segment(to)}`;
  const body = await get(route, compareBody);
  about(body, `api/${route}`, body.a.version, from);
  return about(body, `api/${route}`, body.b.version, to);
};

/** The URL of a version's model: the kept build's GLB. */
export const modelUrl = (version: string): string => `api/model/${segment(version)}`;
/** The URL of one file of a version's tree, by its path in the tree, one segment at a time. */
export const fileUrl = (version: string, path: string): string =>
  `api/files/${segment(version)}/${path.split("/").map(encodeURIComponent).join("/")}`;
