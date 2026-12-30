// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Facts of the flow (`GET /api/flow`, contracts/serve/flow): the five phases with the stages of each, the conditions
// out of the current stage that are unmet, and the transitions as edges. A function of the body only, with no words of
// its own. Every condition is advice (O3): an unmet one blocks nothing, so nothing here says "blocked".

import type { ServeFlow } from "./adapter/contract";

type Stage = ServeFlow["stages"][number];
export type Phase = Stage["phase"];
export type Condition = ServeFlow["conditions"][number];

/** The place of each of the five phases in the band (design-v8.8-m6 §M6.2, O31 (b)). A `Record` of the contract's
 * phases, so the typecheck fails when a phase is added to the contract or this list holds one it doesn't. */
const ORDER: Record<Phase, number> = { brief: 0, design: 1, develop: 2, issue: 3, make: 4 };
/** The five phases, in the order the band shows them. */
// SAFETY: the keys of a Record<Phase, number> are the phases.
export const PHASES: readonly Phase[] = (Object.keys(ORDER) as Phase[]).sort((a, b) => ORDER[a] - ORDER[b]);

/** One phase with the stages of the flow that belong to it, in flow order. */
export interface PhaseStages {
  phase: Phase;
  stages: Stage[];
}

/** Each of the five phases with its stages, in flow order. Every stage has a phase in the contract, so every stage
 * is under one of the five; a phase no stage names has none. */
export function phasesOf(flow: ServeFlow): PhaseStages[] {
  return PHASES.map((phase) => ({ phase, stages: flow.stages.filter((s) => s.phase === phase) }));
}

/** The stage the flow is at, as the flow lists it; undefined when the body's current stage is none of its stages. */
export const currentStage = (flow: ServeFlow): Stage | undefined => flow.stages.find((s) => s.id === flow.current);

/** The title of a stage of the flow, or its id when the flow has no such stage. */
export const stageTitle = (flow: ServeFlow, id: string): string => flow.stages.find((s) => s.id === id)?.title ?? id;

/** The conditions out of the current stage that are unmet: a `fail`, and an `unknown`, which is never read as met. */
export const unmet = (flow: ServeFlow): Condition[] => flow.conditions.filter((c) => c.result !== "pass");

/** Whether the body evaluated every condition out of the current stage, as its contract says `conditions` does: the
 * current stage is one of `stages`, and `conditions` holds exactly one evaluation of each `when` of each transition out
 * of it, by pointer, and none other. When it didn't, what is unmet is not known, and an empty list never reads as
 * none unmet. */
export function evaluated(flow: ServeFlow): boolean {
  if (!currentStage(flow)) return false;
  const want = flow.transitions.flatMap((t, i) =>
    t.from === flow.current ? (t.when ?? []).map((_, j) => `/transitions/${i}/when/${j}`) : [],
  );
  const got = flow.conditions.map((c) => c.pointer);
  return got.length === want.length && new Set(got).size === got.length && want.every((p) => got.includes(p));
}

/** The finding code an unmet condition comes with (flow.guide's warning, design-v8.7 §5 Flow graph). */
export const CONDITION_UNMET = "flow.condition_unmet";

/** One edge of the flow view per transition, in the flow's order, with the conditions out of it that this read
 * evaluated (only those out of the current stage are). */
export interface Edge {
  from: string;
  to: string;
  /** Its index in the body's `transitions`. */
  index: number;
  conditions: Condition[];
}
export function edgesOf(flow: ServeFlow): Edge[] {
  return flow.transitions.map((t, index) => ({
    from: t.from,
    to: t.to,
    index,
    conditions: flow.conditions.filter((c) => c.pointer.startsWith(`/transitions/${index}/`)),
  }));
}
