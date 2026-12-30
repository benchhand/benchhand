// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The shapes the page reads, and only these: the types generated from contracts/serve/ (ADR-0017, `task contracts`),
// re-exported under the names the page uses. No shape of the record is written by hand anywhere in the page; a view
// the page needs is built from these in record.ts, and a type that is not here is not a record shape.

export type { CompareRow, EntityDiffChange, ServeCompare } from "../../../shared/contracts/serve/diff";
export type { ServeError } from "../../../shared/contracts/serve/error";
export type { ServeEvent } from "../../../shared/contracts/serve/events";
export type { CheckResult, ServeChecks } from "../../../shared/contracts/serve/checks";
export type {
  ExplorationFile,
  ProjectRoundCriterion,
  RoundFile,
  ServeConcept,
  ServeExploration,
  ServeExplorationEntry,
  ServeRound,
} from "../../../shared/contracts/serve/exploration";
export type { ServeExplorations } from "../../../shared/contracts/serve/explorations";
export type { ServeFile, ServeFiles } from "../../../shared/contracts/serve/files";
export type { ServeDecision, ServeDecisions } from "../../../shared/contracts/serve/decisions";
export type { ServeFlow } from "../../../shared/contracts/serve/flow";
export type { PartFile, ServePart } from "../../../shared/contracts/serve/part";
export type { ServePartRow, ServePartsIndex } from "../../../shared/contracts/serve/parts-index";
export type { ServeProject } from "../../../shared/contracts/serve/project";
export type { ServeRequirement, ServeRequirements } from "../../../shared/contracts/serve/requirements";
export type { ServeCheckCounts, ServeVersion, ServeVersions } from "../../../shared/contracts/serve/versions";
