// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { describe, expect, it } from "vitest";
import type { ServeExploration } from "../../src/adapter/contract";
import { explorationBody } from "../../src/adapter/parse";
import { explorationView } from "../../src/explorations";
import { fixture } from "./fixtures";

const lamp = (id: string): ServeExploration =>
  explorationBody(fixture(`explorations/${id}`, "lamp"), `explorations/${id}`);

describe("explorationView", () => {
  it("shows a fate only for a round whose decision is accepted, and then the file's own word and reason", () => {
    const [shown, hidden] = explorationView(lamp("EX-002")).rounds;
    expect(shown?.fateShown).toBe(true);
    expect(shown?.concepts.map((c) => [c.id, c.fate, c.reason])).toEqual([
      ["weighted", "chosen", "Steel washers in the base resist tipping"],
      ["flat", "dropped", "Tips when the arm is out"],
      ["ring", "merged", "Its ring became the weighted base's rim"],
    ]);
    // DR-003 reads as proposed (its approval doesn't bind it): nothing of the round file's choice reaches the view.
    expect(hidden?.fateShown).toBe(false);
    expect(hidden?.decision).toEqual({ id: "DR-003", status: "proposed" });
    expect(hidden?.concepts.map((c) => [c.fate, c.reason])).toEqual([
      [null, null],
      [null, null],
    ]);
  });

  it("names the concept a merged one went into by its label", () => {
    const ring = explorationView(lamp("EX-002")).rounds[0]?.concepts[2];
    expect(ring?.into).toBe("Weighted round base");
  });

  it("scores a concept by its total, and says which criteria a missing score leaves it without", () => {
    const [first] = explorationView(lamp("EX-001")).rounds;
    expect(first?.concepts.map((c) => c.score)).toEqual([
      { kind: "total", percent: ((3 * 3 + 2 * 5 + 1 * 4) / (5 * 6)) * 100 },
      { kind: "total", percent: ((3 * 5 + 2 * 2 + 1 * 3) / (5 * 6)) * 100 },
      { kind: "incomplete", scored: 2, of: 3 },
    ]);
    // A missing score is a gap, never a 0.
    expect(first?.concepts[2]?.marks.map((m) => [m.id, m.score])).toEqual([
      ["stiffness", 2],
      ["print", 4],
      ["look", null],
    ]);
  });

  it("has no score for a round with no criteria", () => {
    const body = lamp("EX-002");
    for (const r of body.rounds) {
      delete r.round.criteria;
      for (const c of r.round.concepts) delete c.scores;
      for (const c of r.concepts) c.total = { percent: null, scored: 0, of: 0 };
    }
    expect(explorationView(body).rounds[0]?.concepts.map((c) => c.score)).toEqual([
      { kind: "none" },
      { kind: "none" },
      { kind: "none" },
    ]);
  });

  it("reads a chosen concept of a rejected decision as a recommendation, not a choice", () => {
    const body = lamp("EX-002");
    const round = body.rounds[0];
    if (!round) throw new Error("no round");
    round.decision_status = "rejected";
    // serve gives no `chosen` fate under a decision that isn't accepted, and the round file keeps its own status.
    const chosen = round.concepts[0];
    if (chosen) chosen.fate = null;
    const view = explorationView(body).rounds[0]?.concepts.map((c) => c.fate);
    expect(view).toEqual(["recommended", "dropped", "merged"]);
  });

  it("refuses a body whose served concepts are not the file's, or whose rounds are not numbered from 1", () => {
    const swapped = lamp("EX-001");
    const served = swapped.rounds[0]?.concepts;
    served?.reverse();
    expect(() => explorationView(swapped)).toThrow(/concept 1 is living-hinge in the file and snap-ball/);

    const short = lamp("EX-001");
    short.rounds[0]?.concepts.pop();
    expect(() => explorationView(short)).toThrow(/2 concepts served for 3/);

    const skipped = lamp("EX-001");
    if (skipped.rounds[1]) skipped.rounds[1].round.round = 3;
    expect(() => explorationView(skipped)).toThrow(/round 2 is numbered 3/);

    const counted = lamp("EX-001");
    counted.exploration.rounds = 5;
    expect(() => explorationView(counted)).toThrow(/5 rounds counted, 2 served/);
  });

  it("refuses a round whose file name carries another number than the round declares", () => {
    const renamed = lamp("EX-001");
    const last = renamed.rounds[1];
    if (!last) throw new Error("no round");
    last.path = last.path.replace("round-02.toml", "round-03.toml");
    expect(() => explorationView(renamed)).toThrow(/round-03\.toml declares round 2/);
  });

  it("reads a criterion called constructor with no score as unscored, not as the inherited constructor", () => {
    const body = lamp("EX-001");
    const first = body.rounds[0];
    const file = first?.round.concepts[0];
    if (!first || !file) throw new Error("no concept");
    first.round.criteria = [
      { id: "print", label: "Printable", weight: 1 },
      { id: "constructor", label: "Constructor fit", weight: 1 },
    ];
    file.scores = { print: 4 };
    expect(explorationView(body).rounds[0]?.concepts[0]?.marks.map((m) => [m.id, m.score])).toEqual([
      ["print", 4],
      ["constructor", null],
    ]);
  });

  it("refuses a body whose fates are shown under a decision that is not decided, or hidden under one that is", () => {
    const early = lamp("EX-001");
    const proposed = early.rounds[1];
    if (!proposed) throw new Error("no round");
    proposed.fate_shown = true;
    expect(() => explorationView(early)).toThrow(/fates shown under a proposed decision/);

    const late = lamp("EX-002");
    const accepted = late.rounds[0];
    if (!accepted) throw new Error("no round");
    accepted.fate_shown = false;
    expect(() => explorationView(late)).toThrow(/fates hidden under a accepted decision/);
  });

  it("refuses a chosen fate under a decision that is not accepted", () => {
    const body = lamp("EX-002");
    const round = body.rounds[0];
    if (!round) throw new Error("no round");
    round.decision_status = "rejected";
    expect(() => explorationView(body)).toThrow(/weighted is chosen under a rejected decision/);
  });

  it("takes the scale from the exploration, 5 when it names none", () => {
    expect(explorationView(lamp("EX-001")).scale).toBe(5);
    expect(explorationView(lamp("EX-002")).scale).toBe(10);
    const none = lamp("EX-001");
    delete none.exploration.file.scale;
    expect(explorationView(none).scale).toBe(5);
  });
});
