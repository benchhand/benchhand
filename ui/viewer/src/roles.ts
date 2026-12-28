// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The role filter and the single-part view of a viewer (design-v8.8 M6.3a), apart from the page and from three.js, so
// the offline viewer and the companion share it. A node of the GLB carries a `GlbMark`, the `extras.benchhand` object
// of `contracts/viewer/glb-extras.tsp`, in the type generated from that contract; this module reads it and decides
// what shows. It never draws.

import type { GlbOccurrenceMark, GlbRole } from "../../shared/contracts/viewer/glb-extras";

/** The roles in the order a viewer lists them. */
export const ROLES: readonly GlbRole[] = ["make", "buy", "existing", "context", "tooling", "construction"];

const LABELS: Readonly<Record<GlbRole, string>> = {
  make: "Make",
  buy: "Buy",
  existing: "Existing",
  context: "Context",
  tooling: "Tooling",
  construction: "Construction",
};

export function roleLabel(role: GlbRole): string {
  return LABELS[role];
}

function isRole(value: unknown): value is GlbRole {
  return typeof value === "string" && ROLES.some((role) => role === value);
}

/**
 * The occurrence mark of a node's `userData.benchhand`: undefined when the node is no occurrence, and an error when
 * it claims to be one and the mark isn't whole, so a GLB the contract refuses is never shown as if it were read.
 */
export function occurrenceMark(mark: unknown): GlbOccurrenceMark | undefined {
  if (typeof mark !== "object" || mark === null || !("kind" in mark) || mark.kind !== "occurrence") return undefined;
  if (
    "pn" in mark &&
    typeof mark.pn === "string" &&
    "occurrence" in mark &&
    typeof mark.occurrence === "string" &&
    "role" in mark &&
    isRole(mark.role) &&
    "hidden" in mark &&
    typeof mark.hidden === "boolean"
  ) {
    return { kind: "occurrence", pn: mark.pn, occurrence: mark.occurrence, role: mark.role, hidden: mark.hidden };
  }
  throw new Error("an occurrence's mark holds no part number, instance path, role and hidden flag");
}

/** What the viewer needs of each occurrence: its mark, in the order the GLB lists them. */
export type Entry = Pick<GlbOccurrenceMark, "pn" | "occurrence" | "role" | "hidden">;

/**
 * What a reader has chosen: which roles show, each occurrence's own switch, and the one part number opened alone.
 * The part view and the filters never both apply: opening a part sets the filters aside, and any change to a filter
 * or a switch, or "Show all", closes the part view first, so every control says what the canvas shows.
 */
export interface ViewState {
  readonly entries: ReadonlyArray<Entry>;
  /** The roles that show. */
  readonly roles: Set<GlbRole>;
  /** Whether each occurrence's own switch is on, by index into `entries`. */
  readonly own: boolean[];
  /** The part number of the part shown alone, or none. */
  part: string | undefined;
}

/** The start state: every role on, each occurrence on unless its mark says `hidden`, no part alone. */
export function startState(entries: ReadonlyArray<Entry>): ViewState {
  return { entries, roles: new Set(ROLES), own: entries.map((entry) => !entry.hidden), part: undefined };
}

/** The roles the entries hold, in listing order, with how many occurrences each holds. */
export function rolesPresent(entries: ReadonlyArray<Entry>): Array<{ role: GlbRole; count: number }> {
  return ROLES.map((role) => ({ role, count: entries.filter((entry) => entry.role === role).length })).filter(
    (found) => found.count > 0,
  );
}

/** The part numbers the entries hold, sorted. */
export function partNumbers(entries: ReadonlyArray<Entry>): string[] {
  return [...new Set(entries.map((entry) => entry.pn))].sort();
}

/** Whether occurrence `index` shows, before any assembly step: while a part is open, each occurrence of its part number where the scene places it, else the role and the occurrence's own switch. */
export function shows(state: ViewState, index: number): boolean {
  const entry = state.entries[index];
  if (state.part !== undefined) return entry.pn === state.part;
  return state.roles.has(entry.role) && state.own[index];
}

/** Open `pn` alone, every occurrence of it where the scene places it, or close the part view with none. */
export function choosePart(state: ViewState, pn: string | undefined): void {
  state.part = pn;
}

/** Whether a role's switch reads on: while a part is open, when an occurrence of that role shows; else its filter. */
export function roleOn(state: ViewState, role: GlbRole): boolean {
  if (state.part === undefined) return state.roles.has(role);
  return state.entries.some((entry, index) => entry.role === role && shows(state, index));
}

/** Turn the role filter's switch for `role` on or off, closing the part view. */
export function setRole(state: ViewState, role: GlbRole, on: boolean): void {
  state.part = undefined;
  if (on) state.roles.add(role);
  else state.roles.delete(role);
}

/** Turn occurrence `index`'s own switch on or off, closing the part view. */
export function setOwn(state: ViewState, index: number, on: boolean): void {
  state.part = undefined;
  state.own[index] = on;
}

/**
 * Show `role` alone: every other role off, and every occurrence of `role` on, whatever its mark started as. It closes
 * the part view, so the canvas shows the role, not the part.
 */
export function isolate(state: ViewState, role: GlbRole): void {
  state.part = undefined;
  state.roles.clear();
  state.roles.add(role);
  state.entries.forEach((entry, index) => {
    if (entry.role === role) state.own[index] = true;
  });
}

/** The start state again: every role on, each occurrence as its mark starts it, no part alone. */
export function reset(state: ViewState): void {
  state.roles.clear();
  for (const role of ROLES) state.roles.add(role);
  state.entries.forEach((entry, index) => {
    state.own[index] = !entry.hidden;
  });
  state.part = undefined;
}

const PART_HASH = /^#part=(.+)$/;

/** The part number a page's `#part=<PN>` names, or none. */
export function partOfHash(hash: string): string | undefined {
  const found = PART_HASH.exec(hash);
  return found === null ? undefined : decodeURIComponent(found[1]);
}
