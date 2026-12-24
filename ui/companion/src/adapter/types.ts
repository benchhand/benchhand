// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The record as the companion reads it: the bodies of the fixture API under fixtures/api/, as parse.ts checks them,
// with a version's checks mapped to the page's view (a status in place of the raw result, status.ts).
//
// TODO(M6.1a0): these shapes are a local adapter, not contract shapes (ADR-0017). M6.1a0's contracts
// replace them, and the page reads the generated types from @benchhand/shared instead. Until then each type lists
// only the fields the page uses, so a field the page starts to read shows up here first.

import type { CheckStatus, Counts, Doubt, Outcome } from "../status";

export type { Outcome };

/** A record value the page prints as it is: a number, a word or nothing. */
export type Value = string | number | boolean | null;

export type Severity = "critical" | "major" | "minor";

export interface Finding {
  id: string;
  code: string;
  severity?: Severity;
  outcome: Outcome;
  subject?: { assembly_operation?: string; part?: string };
  uncertainty?: string;
  message?: string;
  consequence?: string;
  remedy?: string;
}

/** One check on a version, as the page shows it: one per family (parse.ts combines a family the record holds twice).
 * The body's `result`, `complete`, `outcomes`, `expected`, `outcome_counts` and findings become `status`, `doubt`
 * and `counts` (status.ts): `counts` is null unless the totals add up, and `expected` is a safe count or null. */
export interface Check {
  family: string;
  status: CheckStatus;
  doubt: Doubt | null;
  producer?: string;
  findings: Finding[];
  expected: number | null;
  counts: Counts | null;
}

export interface GateEvent {
  decision: string;
  gate: string;
  state: string;
  version: string;
}

export interface Version {
  label: string;
  number: number;
  parts: string[];
  /** The URL of the version's model, or null when the build made none. */
  glb: string | null;
  gate_events: GateEvent[];
  sealed: boolean;
  checks: Check[];
}

export interface VersionsBody {
  latest: string;
  versions: Version[];
}

export interface GateHistoryEntry {
  decision: string;
  title: string;
  date: string;
  state: string;
  version: string | null;
}

export interface Gate {
  id: string;
  stage: string;
  state: string;
  history: GateHistoryEntry[];
}

export interface Stage {
  id: string;
  index: number;
  title: string;
}

export interface Phase {
  id: string;
  title: string;
  stages: string[];
  optional?: boolean;
  enabled?: boolean;
}

export interface Invalidation {
  observed_on: string;
  changed: string[];
}

export interface Commitment {
  decision: string;
  version: string;
  invalidations?: Invalidation[];
}

export interface Flow {
  stage: string;
  stages: Stage[];
  phases: Phase[];
  milestones?: string[];
  gates: Gate[];
  commitments?: Commitment[];
}

export interface PartSummary {
  PN: string;
  title: string;
  make_buy: string;
}

export interface PartsIndex {
  parts: PartSummary[];
}

export interface PartBody {
  part: { PN: string; make_buy: string; material?: string };
  params?: Record<string, Value>;
}

export interface Assembly {
  subassemblies: { id: string; title: string; parts: string[] }[];
  occurrences: { id: string; PN: string }[];
  operations: { id: string; part?: string }[];
}

export interface Project {
  id: string;
  use_case?: {
    purpose?: { value?: string };
    users?: { value?: string };
  };
}

export interface Decision {
  id: string;
  title: string;
  date: string;
  summary?: string;
  refs?: string[];
}

export interface DecisionsBody {
  decisions: Decision[];
}

export interface Requirement {
  id: string;
  text: string;
  priority: string;
  verification?: { method?: string };
}

export interface RequirementsBody {
  requirements: Requirement[];
}

/** One row of the concept scoring table: the criterion, its weight and one score per candidate, by name. */
export type ScoreRow = { criterion: string } & Record<string, string | number | undefined>;

export interface ConceptsBody {
  study?: string;
  images?: string[];
  scoring?: ScoreRow[];
  handoff?: {
    variant?: { label: string };
    alternatives?: { label: string; disposition: string }[];
  };
}

export interface FileEntry {
  id: string;
  name: string;
  kind: string;
  format: string;
  stage?: string;
  size?: number;
  /** Where the record server serves the file, or nothing when it holds no copy. */
  url?: string;
  check?: string;
  part?: string;
}

export interface FilesBody {
  version: string;
  files: FileEntry[];
}

export interface PartMetrics {
  volume_mm3?: number;
  area_mm2?: number;
  bbox_mm?: { size?: number[] };
}

export interface MetricsBody {
  version: string;
  parts: Record<string, PartMetrics>;
}

export interface ParamChange {
  name: string;
  from: Value;
  to: Value;
}

export type Change = "added" | "removed" | "changed";

export interface DiffBody {
  from: string;
  to: string;
  parts: { PN: string; change: Change; params?: ParamChange[] }[];
  record: { file: string; count: number; changes: { path: string; from: Value; to: Value }[] }[];
}

/** One step of a recorded event stream: `at` is the delay from the start in milliseconds. */
export interface EventStep {
  at: number;
  type: string;
  data: {
    version?: string;
    percent?: number;
    step?: string;
    kind?: string;
    family?: string;
    result?: string;
  };
}

export interface EventsBody {
  build: EventStep[];
}
