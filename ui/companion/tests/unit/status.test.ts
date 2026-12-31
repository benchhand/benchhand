// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { describe, expect, it } from "vitest";
import { countsStatus, STATUS_KIND } from "../../src/status";

const ZERO = { pass: 0, fail: 0, warn: 0, unknown: 0, not_applicable: 0 };

describe("countsStatus", () => {
  it("is unavailable for a version with no kept build", () => {
    expect(countsStatus(null)).toBe("unavailable");
  });

  it.each([
    ["only passes", { ...ZERO, pass: 4 }, "pass"],
    ["passes and not-applicable checks", { ...ZERO, pass: 4, not_applicable: 2 }, "pass"],
    ["a pass and a warning", { ...ZERO, pass: 4, warn: 1 }, "warn"],
    ["a pass and an unverified check", { ...ZERO, pass: 4, unknown: 1 }, "unknown"],
    ["a failure among passes, warnings and unknowns", { ...ZERO, pass: 4, warn: 1, unknown: 2, fail: 1 }, "fail"],
    ["only not-applicable checks", { ...ZERO, not_applicable: 3 }, "not_applicable"],
    ["no check at all", { ...ZERO }, "unavailable"],
  ] as const)("reads %s as %s", (_name, counts, status) => {
    expect(countsStatus(counts)).toBe(status);
  });
});

describe("STATUS_KIND", () => {
  it("gives the pass look to pass alone", () => {
    const passing = Object.entries(STATUS_KIND).filter(([, kind]) => kind === "pass");
    expect(passing).toEqual([["pass", "pass"]]);
  });

  it("gives every status a look of its own", () => {
    const kinds = Object.values(STATUS_KIND);
    expect(new Set(kinds).size).toBe(kinds.length);
  });
});
