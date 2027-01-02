// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Shade by (bhn-jddrf): the model's surfaces shaded by one fact of each part, with a legend that counts the parts in
// each category. `off` keeps each part's own material. `status` shades by the worst check of the build shown (the
// status colours), `change` by its change against the compared version and `kind` by whether the product makes it,
// buys it, or only stands it in (the Okabe-Ito colours of tokens.css, apart from the status colours). The status cue
// (outline, edges, the label's named result) stays in every mode: the shade only colours the surface.

import type { ResultMark } from "./record";
import type { Shade } from "./state";

export type ChangeCategory = "added" | "changed" | "removed" | "same";
export type KindCategory = "made" | "bought" | "standIn";
/** A part's category under a shade. `none` is a part no check names; `unavailable` a part whose results can't be
 * shown: its build's checks weren't read, the record can't be read again, or its passes are withheld while a result
 * names no part. */
export type ShadeCategory = ResultMark | "unavailable" | "none" | ChangeCategory | KindCategory;

/** Each mode's categories, in the legend's order. */
export const CATEGORIES: Record<Exclude<Shade, "off">, readonly ShadeCategory[]> = {
  status: ["fail", "unknown", "warn", "pass", "unavailable", "none"],
  change: ["added", "changed", "removed", "same"],
  kind: ["made", "bought", "standIn"],
};

/** What the viewer knows of one part in one pane. */
export interface PartFacts {
  mark?: ResultMark | undefined;
  /** Whether its results could be read and shown: false makes a part with no mark `unavailable`, not `none`. */
  known?: boolean | undefined;
  /** Its change against the compared version; undefined with no compare, or where the compare gave no answer. */
  change?: ChangeCategory | "uncompared" | undefined;
  /** Its occurrence role in the GLB (contracts/viewer/glb-extras), else its record's supply. */
  role?: string | undefined;
}

const STAND_IN = new Set(["existing", "context", "tooling"]);

/** A part's category under `shade`, or null when the shade gives it no colour (`off`, or a change not compared). */
export function categoryOf(shade: Shade, facts: PartFacts): ShadeCategory | null {
  if (shade === "status") return facts.mark ?? (facts.known === false ? "unavailable" : "none");
  if (shade === "change") return facts.change && facts.change !== "uncompared" ? facts.change : null;
  if (shade === "kind") return facts.role === "buy" ? "bought" : STAND_IN.has(facts.role ?? "") ? "standIn" : "made";
  return null;
}

/** How many parts fall in each category of `shade`, from each part's category: every category of the mode, at 0 where
 * no part falls. */
export function countsOf(
  shade: Exclude<Shade, "off">,
  categories: ReadonlyMap<string, ShadeCategory | null>,
): Map<ShadeCategory, number> {
  const counts = new Map<ShadeCategory, number>(CATEGORIES[shade].map((c) => [c, 0]));
  for (const c of categories.values()) if (c && counts.has(c)) counts.set(c, (counts.get(c) ?? 0) + 1);
  return counts;
}
