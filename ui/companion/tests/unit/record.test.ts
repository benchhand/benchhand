// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { beforeEach, describe, expect, it, vi } from "vitest";
import type { CheckResult, ServeCompare, ServeVersion, ServeVersions } from "../../src/adapter/contract";
import { fixture } from "./fixtures";

const compares = new Map<string, ServeCompare>();
/** What a read of a body fails with, by route, in a test that needs one to fail. */
const failing = new Map<string, string>();
const read = async (route: string) => {
  const why = failing.get(route);
  if (why) throw new Error(why);
  return fixture(route);
};
vi.mock("../../src/adapter/api", () => ({
  forget: () => undefined,
  getProject: () => read("project"),
  getFlow: () => read("flow"),
  getVersions: () => read("versions"),
  getCompare: async (from: string, to: string) => {
    const body = compares.get(`${from}-${to}`);
    if (!body) throw new Error(`no compare ${from}-${to}`);
    return body;
  },
}));

const record = await import("../../src/record");

const versions = (fixture("versions") as ServeVersions).versions;
const rec = (): Awaited<ReturnType<typeof record.loadRecord>> => ({
  project: { ok: true, value: fixture("project") } as never,
  flow: { ok: true, value: fixture("flow") } as never,
  versions: structuredClone(versions),
});
const at = (r: ReturnType<typeof rec>, label: string): ServeVersion => record.versionOf(r, label);

beforeEach(() => {
  compares.clear();
  failing.clear();
});

describe("loadRecord", () => {
  it("reads every body of the record", async () => {
    const got = await record.loadRecord();
    expect(got.project).toEqual({ ok: true, value: fixture("project") });
    expect(got.flow).toEqual({ ok: true, value: fixture("flow") });
    expect(got.versions).toEqual(versions);
  });

  it("keeps the versions and the project when the flow fails its validator, and names the flow's failure", async () => {
    failing.set("flow", "api/flow: /conditions/0/reason must be string");
    const got = await record.loadRecord();
    expect(got.flow).toEqual({ ok: false, error: "api/flow: /conditions/0/reason must be string" });
    expect(got.project.ok).toBe(true);
    expect(got.versions).toEqual(versions);
  });

  it("keeps the flow and the versions when the project fails", async () => {
    failing.set("project", "api/project: /identity must be object");
    const got = await record.loadRecord();
    expect(got.project).toEqual({ ok: false, error: "api/project: /identity must be object" });
    expect(got.flow.ok).toBe(true);
  });

  it("fails when the versions do: without them there is no record to show", async () => {
    failing.set("versions", "api/versions: /versions/0/version must match pattern");
    await expect(record.loadRecord()).rejects.toThrow("/versions/0/version");
  });
});

describe("the versions", () => {
  it("number from 1, oldest first, and have a model exactly when they have a kept build", () => {
    const r = rec();
    expect(r.versions.map((v) => record.numberOf(r, v))).toEqual([1, 2, 3, 4, 5, 6]);
    expect(record.withModel(r).map((v) => v.version)).toEqual(["0.2.0", "0.4.0", "0.6.0"]);
    expect(record.latestOf(r)?.version).toBe("0.6.0");
  });

  it("compare by default with the closest earlier version that has a model", () => {
    const r = rec();
    expect(record.previousModel(r, at(r, "0.6.0"))?.version).toBe("0.4.0");
    expect(record.previousModel(r, at(r, "0.5.0"))?.version).toBe("0.4.0");
    expect(record.previousModel(r, at(r, "0.2.0"))).toBeNull();
  });

  it("stand in the nearest version with a model for one without", () => {
    const r = rec();
    expect(record.nearestModel(r, at(r, "0.3.0"))?.version).toBe("0.2.0");
    expect(record.nearestModel(r, at(r, "0.5.0"))?.version).toBe("0.4.0");
    expect(record.nearestModel({ ...r, versions: [at(r, "0.1.0")] }, at(r, "0.1.0"))).toBeNull();
  });

  it("refuse to show a version the record does not hold", () => {
    expect(() => record.versionOf(rec(), "9.9.9")).toThrow("the record has no version 9.9.9");
  });

  it("take their status from their build's counts: none without a build, never a pass for an unverified check", () => {
    const r = rec();
    expect(record.versionStatus(at(r, "0.1.0"))).toBe("unavailable");
    expect(record.versionStatus(at(r, "0.2.0"))).toBe("unknown");
    expect(record.versionStatus(at(r, "0.4.0"))).toBe("fail");
  });
});

describe("changesBetween", () => {
  const rows = [
    { pn: "A-0001", state: "unchanged", method: "hash" },
    { pn: "A-0002", state: "changed", method: "exact", shared_mm3: 90, a_only_mm3: 2, b_only_mm3: 8 },
    { pn: "A-0003", state: "added" },
    { pn: "A-0004", state: "removed" },
    { pn: "A-0005", state: "unknown", method: "unknown", reason: "diff.no_geometry", message: "no geometry" },
    { pn: "A-0006", state: "error", method: "exact", message: "the kernel stopped" },
  ];
  const entities = { changes: [] as unknown[], machines: [] as unknown[] };
  const body = { a: { version: "0.2.0" }, b: { version: "0.4.0" }, entities, parts: rows, complete: false } as never;

  it("lists what was added, removed and changed, and what the compare could not judge, never as unchanged", async () => {
    compares.set("0.2.0-0.4.0", body);
    const r = rec();
    const got = await record.changesBetween(r, at(r, "0.2.0"), at(r, "0.4.0"));
    expect(got.parts).toEqual([
      {
        pn: "A-0002",
        change: "changed",
        lines: [
          { kind: "added", mm3: 8 },
          { kind: "removed", mm3: 2 },
        ],
        parameters: [],
      },
      { pn: "A-0003", change: "added", lines: [], parameters: [] },
      { pn: "A-0004", change: "removed", lines: [], parameters: [] },
    ]);
    expect(got.uncompared).toEqual([
      { pn: "A-0005", message: "no geometry" },
      { pn: "A-0006", message: "the kernel stopped" },
    ]);
    // Only the row the compare judged unchanged reads as the same.
    expect(got.same).toEqual(["A-0001"]);
    expect(got.complete).toBe(false);
  });

  it("lists an unjudged part as not compared even when the body says complete, so the page never says no part changed", async () => {
    // A body the contract refuses (complete is false exactly when a row is unknown), read here as it stands.
    compares.set("0.2.0-0.4.0", { ...(body as object), parts: [rows[4]], complete: true } as never);
    const r = rec();
    const got = await record.changesBetween(r, at(r, "0.2.0"), at(r, "0.4.0"));
    expect(got.parts).toEqual([]);
    expect(got.uncompared).toEqual([{ pn: "A-0005", message: "no geometry" }]);
    expect(got.complete).toBe(true);
  });

  it("reads a compare asked the other way round as the same compare turned over", async () => {
    compares.set("0.2.0-0.4.0", body);
    const r = rec();
    const got = await record.changesBetween(r, at(r, "0.4.0"), at(r, "0.2.0"));
    expect(got.parts.map((p) => [p.pn, p.change])).toEqual([
      ["A-0002", "changed"],
      ["A-0003", "removed"],
      ["A-0004", "added"],
    ]);
    expect(got.parts[0]?.lines).toEqual([
      { kind: "added", mm3: 2 },
      { kind: "removed", mm3: 8 },
    ]);
  });
});

describe("changesBetween and the entity diff", () => {
  const rows = [
    { pn: "A-0001", state: "changed", method: "exact", shared_mm3: 90, a_only_mm3: 2, b_only_mm3: 8 },
    { pn: "A-0002", state: "unchanged", method: "hash" },
  ];
  const change = (key: string, before: unknown, after: unknown, extra: Record<string, unknown> = {}) => ({
    kind: "parameter",
    key,
    field: "value",
    op: "changed",
    before,
    after,
    reasons: [],
    ...extra,
  });
  const set = (changes: unknown[], machines: unknown[] = []) =>
    compares.set("0.2.0-0.4.0", {
      a: { version: "0.2.0" },
      b: { version: "0.4.0" },
      entities: { changes, machines },
      parts: rows,
      complete: true,
    } as never);

  it("gives a changed part its parameters, with the value each side holds", async () => {
    set([change("A-0001/wall", 3, 3.25), change("A-0001/holes", [1, 2], [1, 3])]);
    const r = rec();
    const got = await record.changesBetween(r, at(r, "0.2.0"), at(r, "0.4.0"));
    expect(got.parts[0]?.parameters).toEqual([
      { name: "wall", op: "changed", before: 3, after: 3.25 },
      { name: "holes", op: "changed", before: [1, 2], after: [1, 3] },
    ]);
    expect(got.record).toEqual([]);
  });

  it("reads the other way round as the same change turned over, sides and op", async () => {
    set([change("A-0001/wall", 3, 3.25), change("A-0001/hole", undefined, 5, { op: "added" })]);
    const r = rec();
    const got = await record.changesBetween(r, at(r, "0.4.0"), at(r, "0.2.0"));
    expect(got.parts[0]?.parameters).toEqual([
      { name: "wall", op: "changed", before: 3.25, after: 3 },
      { name: "hole", op: "removed", before: 5, after: undefined },
    ]);
  });

  it("keeps every other change as the record holds it: other kinds, and a parameter of a part no row lists as changed", async () => {
    set([
      change("A-0002/wall", 1, 2),
      { kind: "requirement", key: "REQ-1", field: "limit", op: "changed", before: "62 g", after: "60 g", reasons: [] },
      change("nokey", 1, 2),
    ]);
    const r = rec();
    const got = await record.changesBetween(r, at(r, "0.2.0"), at(r, "0.4.0"));
    expect(got.parts[0]?.parameters).toEqual([]);
    expect(got.record.map((c) => `${c.kind} ${c.key}`)).toEqual([
      "parameter A-0002/wall",
      "requirement REQ-1",
      "parameter nokey",
    ]);
  });

  it("keeps the element of a vector parameter a change is of, on the part's parameters and turned over", async () => {
    set([change("A-0001/size", 4, 5, { index: 1 }), change("A-0001/size", undefined, 9, { index: 2, op: "added" })]);
    const r = rec();
    const got = await record.changesBetween(r, at(r, "0.2.0"), at(r, "0.4.0"));
    expect(got.parts[0]?.parameters).toEqual([
      { name: "size", index: 1, op: "changed", before: 4, after: 5 },
      { name: "size", index: 2, op: "added", before: undefined, after: 9 },
    ]);
    expect(got.parts[0]?.parameters.map(record.parameterLabel)).toEqual(["size[1]", "size[2]"]);
    expect(got.record).toEqual([]);
    const back = await record.changesBetween(r, at(r, "0.4.0"), at(r, "0.2.0"));
    expect(back.parts[0]?.parameters[1]).toEqual({
      name: "size",
      index: 2,
      op: "removed",
      before: 9,
      after: undefined,
    });
  });

  it("lists a machine snapshot's change under Record, with the process as its key, and turns it over", async () => {
    set([], [{ process: "fdm", field: "nozzle_mm", op: "changed", before: 0.4, after: 0.6, reasons: [] }]);
    const r = rec();
    const got = await record.changesBetween(r, at(r, "0.2.0"), at(r, "0.4.0"));
    expect(got.record).toEqual([
      { kind: "machine", key: "fdm", field: "nozzle_mm", index: undefined, op: "changed", before: 0.4, after: 0.6 },
    ]);
    const back = await record.changesBetween(r, at(r, "0.4.0"), at(r, "0.2.0"));
    expect(back.record[0]).toMatchObject({ before: 0.6, after: 0.4 });
  });

  it("prints a value as the record holds it", () => {
    expect(record.valueText(3.25)).toBe("3.25");
    expect(record.valueText("62 g")).toBe("62 g");
    expect(record.valueText([1, [2, "a"]])).toBe("[1, [2, a]]");
    expect(record.valueText(true)).toBe("true");
    expect(record.valueText({ min: 1 })).toBe('{"min":1}');
    expect(record.valueText(undefined)).toBe("");
  });
});

describe("resultMarks", () => {
  const result = (subject: string, status: CheckResult["status"]): CheckResult =>
    ({ milestone: "build", check: "c", subject, status, message: "m" }) as CheckResult;
  const parts = new Set(["A-0001", "A-0002", "A-0003"]);

  const marksOf = (results: CheckResult[], occurrences?: Map<string, string>) =>
    [...record.resultMarks(results, parts, occurrences).marks].sort();

  it("marks a part by its worst status in its own word: fail, then not verified, then warning, then pass", () => {
    const marks = marksOf([
      result("A-0001", "pass"),
      result("A-0002", "unknown"),
      result("A-0002", "fail"),
      result("A-0003", "warn"),
      result("A-0003", "pass"),
      result("A-0003", "unknown"),
    ]);
    expect(marks).toEqual([
      ["A-0001", "pass"],
      ["A-0002", "fail"],
      ["A-0003", "unknown"],
    ]);
  });

  it("keeps a warning apart from a result not verified, and marks nothing for a part whose checks don't apply", () => {
    const marks = marksOf([result("A-0001", "warn"), result("A-0001", "pass"), result("A-0002", "not_applicable")]);
    expect(marks).toEqual([["A-0001", "warn"]]);
  });

  it("never lets a later doubt soften a failure", () => {
    expect(marksOf([result("A-0001", "fail"), result("A-0001", "unknown")])).toEqual([["A-0001", "fail"]]);
  });

  it("marks a part by the load cases filed under it: a pass on the part and a failed load case is a failure", () => {
    // fea.strength and fea.stiffness name `<PN>/<case>` (checks/expected.py `load_case_subject`).
    const marks = marksOf([result("A-0001", "pass"), result("A-0001/drop", "fail"), result("A-0002/drop", "warn")]);
    expect(marks).toEqual([
      ["A-0001", "fail"],
      ["A-0002", "warn"],
    ]);
  });

  it("marks both parts of a failing pair by their occurrences, so neither shows passed", () => {
    // Interference names `<instance path>+<instance path>` (checks/interference.py `subject_of`); the GLB's
    // occurrence marks place each path on its part.
    const occurrences = new Map([
      ["a-0001", "A-0001"],
      ["arm/a-0002", "A-0002"],
    ]);
    const marks = marksOf(
      [result("A-0001", "pass"), result("A-0002", "pass"), result("a-0001+arm/a-0002", "fail")],
      occurrences,
    );
    expect(marks).toEqual([
      ["A-0001", "fail"],
      ["A-0002", "fail"],
    ]);
  });

  it("shows no part passed while a result that is no pass names no part it can place", () => {
    // A joint side, a held joint, a reach step and a pair of paths the model doesn't hold name no part.
    for (const subject of ["hinge/low", "open/hinge", "step-2", "project", "x+y"]) {
      const out = record.resultMarks(
        [result("A-0001", "pass"), result("A-0002", "warn"), result(subject, "unknown")],
        parts,
      );
      expect([...out.marks], subject).toEqual([["A-0002", "warn"]]);
      expect(out.unplaced, subject).toBe(1);
      // The withheld pass is said apart, so the page can tell it from a part no check names.
      expect([...out.withheld], subject).toEqual(["A-0001"]);
    }
    // Only passes and results that don't apply leave the passes standing.
    const clean = record.resultMarks(
      [result("A-0001", "pass"), result("hinge/low", "pass"), result("step-2", "not_applicable")],
      parts,
    );
    expect([...clean.marks]).toEqual([["A-0001", "pass"]]);
    expect(clean.unplaced).toBe(0);
    expect([...clean.withheld]).toEqual([]);
  });
});

describe("projectName", () => {
  it("is the title, else the id", () => {
    const project = fixture("project") as never as { project_id: string; identity: { title?: string } };
    expect(record.projectName(project as never)).toBe("demo-latch");
    expect(record.projectName({ ...project, identity: {} } as never)).toBe(project.project_id);
  });
});
