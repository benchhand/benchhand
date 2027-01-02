// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { describe, expect, it } from "vitest";
import { appearanceOf } from "../../src/look";

describe("appearanceOf", () => {
  // What the record says a part is made of, and the look the detailed render gives it: each case literal.
  it.each([
    ["a PETG part", { material: "petg", supply: "make" }, { color: "#5d7f9e", metalness: 0, roughness: 0.45 }],
    [
      "a carbon-filled PETG, by its first word",
      { material: "PETG-CF" },
      { color: "#5d7f9e", metalness: 0, roughness: 0.45 },
    ],
    ["a PLA part", { material: "pla", supply: "make" }, { color: "#c99a5b", metalness: 0, roughness: 0.55 }],
    ["an aluminium part", { material: "aluminium_6061" }, { color: "#c3c7cc", metalness: 1, roughness: 0.4 }],
    [
      "a stainless screw",
      { material: "stainless-304", supply: "buy" },
      { color: "#9ea3a8", metalness: 1, roughness: 0.32 },
    ],
    [
      "a bought part with no material: hardware",
      { supply: "buy" },
      { color: "#9ea3a8", metalness: 1, roughness: 0.32 },
    ],
    [
      "a part that is there already, with no material",
      { supply: "existing" },
      { color: "#a7a39b", metalness: 0, roughness: 0.7 },
    ],
    ["a part the record doesn't know", undefined, { color: "#a7a39b", metalness: 0, roughness: 0.7 }],
    [
      "a material no family knows, by its id's hash",
      { material: "unobtainium" },
      { color: "#7d8f6a", metalness: 0, roughness: 0.55 },
    ],
  ])("draws %s", (_name, part, look) => {
    expect(appearanceOf(part)).toEqual(look);
  });

  it("gives a material no family knows the same look every time, and another one another", () => {
    expect(appearanceOf({ material: "unobtainium" })).toEqual(appearanceOf({ material: " Unobtainium " }));
    expect(appearanceOf({ material: "unobtainium" }).color).not.toBe(appearanceOf({ material: "mithril" }).color);
  });
});
