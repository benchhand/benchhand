// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { appearanceOf, MATERIAL_COLOURS, MATERIAL_SATURATION } from "../../src/look";

describe("appearanceOf", () => {
  it.each([
    ["a carbon-filled PETG, by its first word", { material: "PETG-CF" }, { material: "petg" }],
    ["an aluminium alloy, by its grade", { material: "aluminium_6061" }, { material: "6082" }],
    ["a stainless screw as steel", { material: "stainless-304", supply: "buy" }, { material: "steel" }],
    ["a bought part with no material as hardware (steel)", { supply: "buy" }, { material: "steel" }],
    ["a part that is there already, with no material, as a part the record doesn't know", { supply: "existing" }, {}],
  ])("draws %s", (_name, part, like) => {
    expect(appearanceOf(part)).toEqual(appearanceOf(like));
  });

  it("tells plastic from metal, and one plastic from another", () => {
    expect(appearanceOf({ material: "petg" }).metalness).toBe(0);
    expect(appearanceOf({ material: "aluminium" }).metalness).toBe(1);
    expect(appearanceOf({ material: "petg" }).color).not.toBe(appearanceOf({ material: "pla" }).color);
  });

  it("gives a material no family knows the same look every time, from the palette", () => {
    expect(appearanceOf({ material: "unobtainium" })).toEqual(appearanceOf({ material: " Unobtainium " }));
    expect(MATERIAL_COLOURS).toContain(appearanceOf({ material: "unobtainium" }).color);
  });
});

/** HSL saturation of a `#rrggbb` colour, 0 to 1. */
function saturation(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16) / 255) as [number, number, number];
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const l = (max + min) / 2;
  return max === min ? 0 : (max - min) / (1 - Math.abs(2 * l - 1));
}

// The status colours the model outlines a part in, in every theme: a check's mark and a change. `same` and the ghost
// are greys and the stand-in a fade, not a status.
const STATUS = ["fail", "warn", "pass", "unverified", "changed", "added", "removed", "select"];
const tokens = readFileSync(
  path.join(path.dirname(fileURLToPath(import.meta.url)), "../../public/css/tokens.css"),
  "utf8",
);

/** Each theme's block of tokens: from one theme's failure colour to the next one's. */
const themes = tokens.split(/(?=--color-fail:)/).slice(1);

describe("the material palette", () => {
  const statusColours = STATUS.flatMap((name) =>
    [...tokens.matchAll(new RegExp(`--color-${name}:\\s*(#[0-9a-f]{6})`, "gi"))].map((m) => [name, m[1] ?? ""]),
  );

  it("has every status colour in every theme that sets one", () => {
    expect(themes.length).toBeGreaterThan(0);
    for (const block of themes) {
      const missing = STATUS.filter((name) => !new RegExp(`--color-${name}:\\s*#[0-9a-f]{6}`, "i").test(block));
      expect(missing).toEqual([]);
    }
  });

  it("keeps every material muted and every status colour vivid, so no material reads as a status", () => {
    const loud = MATERIAL_COLOURS.filter((c) => saturation(c) > MATERIAL_SATURATION);
    const faint = statusColours.filter(([, c]) => saturation(c ?? "") < 2 * MATERIAL_SATURATION);
    expect(loud).toEqual([]);
    expect(faint).toEqual([]);
  });
});
