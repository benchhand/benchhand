// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { describe, expect, it } from "vitest";
import type { CheckResult, ServePartRow } from "../../src/adapter/contract";
import { arrangeChecks, arrangeParts, type CheckItem, NO_PART, type PartItem } from "../../src/arrange";
import type { ResultMark } from "../../src/record";

const result = (check: string, subject: string, status: CheckResult["status"]): CheckResult =>
  ({ check, subject, status, milestone: "build", message: "m" }) as CheckResult;
const item = (check: string, subject: string, status: CheckResult["status"], parts = [subject]): CheckItem => ({
  result: result(check, subject, status),
  parts,
});

const items: CheckItem[] = [
  item("cad.solid_valid", "DLT-0001", "pass"),
  item("cad.solid_valid", "DLT-0002", "pass"),
  item("fdm.min_feature", "DLT-0002", "fail"),
  item("assembly.part_path", "DLT-0003", "unknown"),
  item("mass_target", "DLT-0004", "warn"),
  item("drawing.sheet", "DLT-0001", "not_applicable"),
  item("joint.reach", "joint-1", "unknown", []),
];
// What the model paints: a part's worst status. DLT-0001 passes everything that applies to it, DLT-0002 fails one check.
const marks = new Map<string, ResultMark>([
  ["DLT-0001", "pass"],
  ["DLT-0002", "fail"],
  ["DLT-0003", "unknown"],
  ["DLT-0004", "warn"],
]);

describe("arrangeChecks", () => {
  it("groups by status, worst first, and keeps the results that passed", () => {
    const groups = arrangeChecks(items, marks, "status", "check");
    expect(groups.map((g) => g.key)).toEqual(["fail", "unknown", "warn", "pass", "not_applicable"]);
    const pass = groups.find((g) => g.key === "pass");
    expect(pass?.items.map((i) => `${i.result.check} ${i.result.subject}`)).toEqual([
      "cad.solid_valid DLT-0001",
      "cad.solid_valid DLT-0002",
    ]);
  });

  it("makes a status group stand for the parts the model paints in that status, not the parts of its rows", () => {
    const groups = arrangeChecks(items, marks, "status", "check");
    const pns = (key: string) => groups.find((g) => g.key === key)?.pns;
    // DLT-0002 has a passing result too, but it is painted failed: hiding Passed must not hide it.
    expect(pns("pass")).toEqual(["DLT-0001"]);
    expect(pns("fail")).toEqual(["DLT-0002"]);
    expect(pns("unknown")).toEqual(["DLT-0003"]);
    // A not applicable result marks nothing: its group stands for the parts it names that no other result marks.
    expect(pns("not_applicable")).toEqual([]);
  });

  it("groups by check, alphabetically, and by part with the results that name no part last", () => {
    expect(arrangeChecks(items, marks, "check", "part").map((g) => g.key)).toEqual([
      "assembly.part_path",
      "cad.solid_valid",
      "drawing.sheet",
      "fdm.min_feature",
      "joint.reach",
      "mass_target",
    ]);
    const byPart = arrangeChecks(items, marks, "part", "check");
    expect(byPart.map((g) => g.key)).toEqual(["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004", NO_PART]);
    expect(byPart[0]?.items.map((i) => i.result.check)).toEqual(["cad.solid_valid", "drawing.sheet"]);
    // A part's group stands for that part alone; the group of results with no part stands for none.
    expect(byPart.map((g) => g.pns)).toEqual([["DLT-0001"], ["DLT-0002"], ["DLT-0003"], ["DLT-0004"], []]);
  });

  it("puts a pair's result in the group of each of its two parts", () => {
    const pair = [item("assembly.interference", "a+b", "fail", ["DLT-0001", "DLT-0002"])];
    const groups = arrangeChecks(pair, marks, "part", "check");
    expect(groups.map((g) => g.key)).toEqual(["DLT-0001", "DLT-0002"]);
    expect(arrangeChecks(pair, marks, "check", "check")[0]?.pns).toEqual(["DLT-0001", "DLT-0002"]);
  });

  it("sorts inside a group by check, by part or by status", () => {
    const one = (sort: "check" | "part" | "status") =>
      arrangeChecks(items, marks, "none", sort)[0]?.items.map((i) => `${i.result.check}|${i.result.subject}`);
    expect(one("check")?.slice(0, 3)).toEqual([
      "assembly.part_path|DLT-0003",
      "cad.solid_valid|DLT-0001",
      "cad.solid_valid|DLT-0002",
    ]);
    expect(one("part")?.slice(0, 3)).toEqual([
      "cad.solid_valid|DLT-0001",
      "drawing.sheet|DLT-0001",
      "cad.solid_valid|DLT-0002",
    ]);
    expect(one("status")?.map((x) => x.split("|")[0])).toEqual([
      "fdm.min_feature",
      "assembly.part_path",
      "joint.reach",
      "mass_target",
      "cad.solid_valid",
      "cad.solid_valid",
      "drawing.sheet",
    ]);
  });

  it("gives one group with no key for no grouping, and none for no results", () => {
    expect(arrangeChecks(items, marks, "none", "check")).toHaveLength(1);
    expect(arrangeChecks([], marks, "none", "check")).toEqual([]);
    expect(arrangeChecks([], marks, "status", "check")).toEqual([]);
  });

  it("never reorders or drops a result: every result is in the groups at least once", () => {
    for (const group of ["status", "check", "part", "none"] as const) {
      const all = arrangeChecks(items, marks, group, "check").flatMap((g) => g.items);
      expect(new Set(all)).toEqual(new Set(items));
    }
  });
});

const row = (pn: string, title: string, supply: ServePartRow["supply"]): ServePartRow =>
  ({ pn, title, supply }) as ServePartRow;
const parts: PartItem[] = [
  { row: row("DLT-0001", "Base plate", "make"), mark: "pass", change: "same" },
  { row: row("DLT-0002", "Hinge arm", "make"), mark: "fail", change: "changed" },
  { row: row("DLT-0003", "Axle", "buy"), mark: "unknown", change: "added" },
  { row: row("DLT-0004", "Cover", "existing"), mark: null, change: "uncompared" },
  { row: row("DLT-0005", "Bolt", "buy"), mark: "warn", change: "same" },
];

describe("arrangeParts", () => {
  const keys = (group: Parameters<typeof arrangeParts>[1], sort: Parameters<typeof arrangeParts>[2] = "number") =>
    arrangeParts(parts, group, sort).map((g) => [g.key, g.items.map((i) => i.row.pn)]);

  it("groups by kind: made, bought, existing", () => {
    expect(keys("kind")).toEqual([
      ["make", ["DLT-0001", "DLT-0002"]],
      ["buy", ["DLT-0003", "DLT-0005"]],
      ["existing", ["DLT-0004"]],
    ]);
  });

  it("groups by check status, worst first, and a part with no result last", () => {
    expect(keys("status").map(([k]) => k)).toEqual(["fail", "unknown", "warn", "pass", "none"]);
  });

  it("groups by change: changed, added, removed, unchanged, not compared, and no comparison last", () => {
    expect(keys("change").map(([k]) => k)).toEqual(["changed", "added", "same", "uncompared"]);
    const none = arrangeParts(
      parts.map((p) => ({ ...p, change: null })),
      "change",
      "number",
    );
    expect(none.map((g) => g.key)).toEqual(["none"]);
  });

  it("makes a group stand for exactly the parts it lists", () => {
    for (const g of arrangeParts(parts, "status", "number")) expect(g.pns).toEqual(g.items.map((i) => i.row.pn));
  });

  it("sorts by number, title, status or change, with the part number as the tie-break", () => {
    const sorted = (sort: Parameters<typeof arrangeParts>[2]) =>
      arrangeParts(parts, "none", sort)[0]?.items.map((i) => i.row.pn);
    expect(sorted("number")).toEqual(["DLT-0001", "DLT-0002", "DLT-0003", "DLT-0004", "DLT-0005"]);
    expect(sorted("title")).toEqual(["DLT-0003", "DLT-0001", "DLT-0005", "DLT-0004", "DLT-0002"]);
    expect(sorted("status")).toEqual(["DLT-0002", "DLT-0003", "DLT-0005", "DLT-0001", "DLT-0004"]);
    expect(sorted("change")).toEqual(["DLT-0002", "DLT-0003", "DLT-0001", "DLT-0005", "DLT-0004"]);
  });

  it("breaks a tie of titles by part number, whatever order the parts come in", () => {
    const twins: PartItem[] = [
      { row: row("DLT-0009", "Spacer", "make"), mark: null, change: null },
      { row: row("DLT-0007", "Spacer", "make"), mark: null, change: null },
      { row: row("DLT-0008", "Axle", "make"), mark: null, change: null },
    ];
    const order = arrangeParts(twins, "none", "title")[0]?.items.map((i) => i.row.pn);
    expect(order).toEqual(["DLT-0008", "DLT-0007", "DLT-0009"]);
  });

  it("does not change the list it is given", () => {
    const before = parts.map((p) => p.row.pn);
    arrangeParts(parts, "status", "title");
    expect(parts.map((p) => p.row.pn)).toEqual(before);
  });
});
