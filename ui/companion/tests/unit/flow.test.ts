// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The flow's facts on the lamp's real `/api/flow` body (lamp-fdm at `specify` with its requirements.toml emptied, the
// shipped flow): each stage under its own phase, an unknown condition counted as unmet, one edge per transition.

import { describe, expect, it } from "vitest";
import type { ServeFlow } from "../../src/adapter/contract";
import { edgesOf, evaluated, PHASES, phasesOf, unmet } from "../../src/flow";
import { fixture } from "./fixtures";

const lamp = (): ServeFlow => fixture("flow", "lamp") as ServeFlow;

describe("phasesOf", () => {
  it("lists the five phases in order, each with its stages in flow order, and no stage twice or outside them", () => {
    const grouped = phasesOf(lamp());
    expect(grouped.map((p) => p.phase)).toEqual(["brief", "design", "develop", "issue", "make"]);
    expect(Object.fromEntries(grouped.map((p) => [p.phase, p.stages.map((s) => s.id)]))).toEqual({
      brief: ["ground", "intent", "specify"],
      design: ["concept", "layout"],
      develop: ["parts", "detail", "bom", "analysis", "critique", "reconcile"],
      issue: ["design_freeze", "release"],
      make: [],
    });
  });

  it("puts a stage under the phase its own body names, whatever its place", () => {
    const flow = lamp();
    const ground = flow.stages[0];
    if (ground) ground.phase = "make";
    expect(
      phasesOf(flow)
        .find((p) => p.phase === "make")
        ?.stages.map((s) => s.id),
    ).toEqual(["ground"]);
    expect(PHASES).toHaveLength(5);
  });
});

describe("unmet", () => {
  it("counts a fail and an unknown as unmet and a pass as met", () => {
    const flow = lamp();
    expect(unmet(flow).map((c) => c.result)).toEqual(["unknown", "unknown"]);
    const [first, second] = flow.conditions;
    if (first && second) {
      first.result = "pass";
      second.result = "fail";
    }
    expect(unmet(flow).map((c) => c.pointer)).toEqual(["/transitions/2/when/1"]);
  });
});

describe("evaluated", () => {
  it("holds for the real body, whose conditions are each when out of the current stage", () => {
    expect(evaluated(lamp())).toBe(true);
    // A stage with no condition out of it is evaluated with none.
    expect(evaluated({ ...lamp(), current: "concept", conditions: [] })).toBe(true);
  });

  it("fails when a condition out of the current stage has no evaluation, or one is there twice or from elsewhere", () => {
    const flow = lamp();
    const [first, second] = flow.conditions;
    if (!first || !second) throw new Error("the lamp's flow has two conditions");
    expect(evaluated({ ...flow, conditions: [] })).toBe(false);
    expect(evaluated({ ...flow, conditions: [first] })).toBe(false);
    expect(evaluated({ ...flow, conditions: [first, first] })).toBe(false);
    expect(evaluated({ ...flow, conditions: [first, { ...second, pointer: "/transitions/4/when/0" }] })).toBe(false);
    expect(evaluated({ ...flow, conditions: [first, second, { ...second, pointer: "/transitions/2/when/2" }] })).toBe(
      false,
    );
  });

  it("fails when the current stage is none of the flow's stages, as a stage the project names and the flow lacks", () => {
    expect(evaluated({ ...lamp(), current: "sketch", conditions: [] })).toBe(false);
  });
});

describe("edgesOf", () => {
  it("gives one edge per transition, in order, with the conditions this read evaluated out of it", () => {
    const flow = lamp();
    const edges = edgesOf(flow);
    expect(edges.map((e) => [e.from, e.to])).toEqual(flow.transitions.map((t) => [t.from, t.to]));
    expect(edges).toHaveLength(12);
    expect(edges.filter((e) => e.conditions.length).map((e) => [e.index, e.conditions.length])).toEqual([[2, 2]]);
  });
});
