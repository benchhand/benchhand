// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The adapter's boundary: a body is checked against the schema of its serve contract before the page reads any field
// of it, and what comes out is the contract's own type (contract.ts), never a shape of the page's. The check is the
// generated Ajv validator of the contract (ui/shared/contracts/serve/*.validate, ADR-0017), the same one the contract
// tests run, so the page and the server hold a body to one rule: a missing field, a wrong type, an explicit null where
// the contract has none, a pattern a part number or a version must match, or a part that makes without a process all
// fail, and a body that fails is "didn't load", never a claim that something is absent or empty. The validators are not
// committed: `task contract-validators` generates them into ui/shared/.validators/, and the build (scripts/build.mjs)
// and the unit tests (vitest.config.ts) resolve the `.validate.js` imports there. Every body the page reads has a
// validator, so there is no hand-check here.

import type {
  ServeChecks,
  ServeCompare,
  ServeDecisions,
  ServeEvent,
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
import { validate as checks } from "../../../shared/contracts/serve/checks.validate.js";
import { validate as decisions } from "../../../shared/contracts/serve/decisions.validate.js";
import { validate as diff } from "../../../shared/contracts/serve/diff.validate.js";
import { validate as events } from "../../../shared/contracts/serve/events.validate.js";
import { validate as exploration } from "../../../shared/contracts/serve/exploration.validate.js";
import { validate as explorations } from "../../../shared/contracts/serve/explorations.validate.js";
import { validate as files } from "../../../shared/contracts/serve/files.validate.js";
import { validate as flow } from "../../../shared/contracts/serve/flow.validate.js";
import { validate as part } from "../../../shared/contracts/serve/part.validate.js";
import { validate as partsIndex } from "../../../shared/contracts/serve/parts-index.validate.js";
import { validate as project } from "../../../shared/contracts/serve/project.validate.js";
import { validate as requirements } from "../../../shared/contracts/serve/requirements.validate.js";
import { validate as versions } from "../../../shared/contracts/serve/versions.validate.js";

export type Parser<T> = (x: unknown, at: string) => T;

/** A body, or a field of one, that does not have the shape the page reads. */
export class ShapeError extends Error {}

/** What the page uses of a generated validator: a verdict, and the errors of the last call. */
interface Violation {
  instancePath: string;
  message?: string;
}
interface Check {
  (data: unknown): boolean;
  errors?: readonly Violation[] | null;
}

/** A parser that gives the body back as the contract type `T` when `validate` accepts it, and throws a ShapeError
 * naming the route and the first place the body breaks the contract when it doesn't.
 *
 * SAFETY: `validate` is the generated validator of the contract that `T` is generated from. */
const validated =
  <T>(validate: Check): Parser<T> =>
  (x, at) => {
    if (validate(x)) return x as T;
    // Of a union (an event), every branch reports, and the one that got furthest into the body says the most.
    const first = (validate.errors ?? []).reduce<Violation | undefined>(
      (best, e) => (!best || e.instancePath.length > best.instancePath.length ? e : best),
      undefined,
    );
    const where = first?.instancePath ? ` ${first.instancePath}` : "";
    throw new ShapeError(`${at}:${where} ${first?.message ?? "does not match its contract"}`);
  };

export const versionsBody: Parser<ServeVersions> = validated(versions);
export const projectBody: Parser<ServeProject> = validated(project);
export const flowBody: Parser<ServeFlow> = validated(flow);
export const partsIndexBody: Parser<ServePartsIndex> = validated(partsIndex);
export const partBody: Parser<ServePart> = validated(part);
export const checksBody: Parser<ServeChecks> = validated(checks);
export const filesBody: Parser<ServeFiles> = validated(files);
export const compareBody: Parser<ServeCompare> = validated(diff);
export const requirementsBody: Parser<ServeRequirements> = validated(requirements);
export const explorationsBody: Parser<ServeExplorations> = validated(explorations);
export const explorationBody: Parser<ServeExploration> = validated(exploration);
export const decisionsBody: Parser<ServeDecisions> = validated(decisions);
/** One event of the stream, from the JSON of a message's `data` line. An event of a type the contract doesn't have is
 * an error, since a type the contract adds should show up here rather than be dropped. */
export const eventBody: Parser<ServeEvent> = validated(events);
