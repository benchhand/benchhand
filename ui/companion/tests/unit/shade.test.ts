// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { describe, expect, it } from "vitest";
import { categoryOf, countsOf, type ShadeCategory } from "../../src/shade";

describe("categoryOf", () => {
  it.each([
    ["buy", "bought"],
    ["existing", "standIn"],
    ["context", "standIn"],
    ["tooling", "standIn"],
    ["make", "made"],
    [undefined, "made"],
  ])("Kind puts a part of role %s under %s", (role, want) => {
    expect(categoryOf("kind", { role })).toBe(want);
  });

  it("Status takes the part's mark, and a part no check names is none, never a pass", () => {
    expect(categoryOf("status", { mark: "fail" })).toBe("fail");
    expect(categoryOf("status", {})).toBe("none");
  });

  it("Status says a part whose results can't be shown is unavailable, not a part no check names", () => {
    expect(categoryOf("status", { known: false })).toBe("unavailable");
    expect(categoryOf("status", { known: true })).toBe("none");
    // A mark is a read result: it stands whatever else is unknown.
    expect(categoryOf("status", { mark: "fail", known: false })).toBe("fail");
  });

  it("Change leaves a part the compare gave no answer for, or with no compare, unshaded", () => {
    expect(categoryOf("change", { change: "uncompared" })).toBeNull();
    expect(categoryOf("change", {})).toBeNull();
    expect(categoryOf("change", { change: "removed" })).toBe("removed");
  });

  it("Off shades nothing", () => {
    expect(categoryOf("off", { mark: "fail", change: "added", role: "buy" })).toBeNull();
  });
});

describe("countsOf", () => {
  it("counts each part once under its category and lists every category of the mode, at 0 where none falls", () => {
    const parts = new Map<string, ShadeCategory | null>([
      ["A", "made"],
      ["B", "standIn"],
      ["C", "made"],
      ["D", null],
      ["E", "fail"],
    ]);
    expect(Object.fromEntries(countsOf("kind", parts))).toEqual({ made: 2, bought: 0, standIn: 1 });
  });
});
