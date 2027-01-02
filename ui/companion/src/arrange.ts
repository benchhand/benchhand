// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// How the Checks tab and the Parts tab arrange their rows: the groups a list splits into, the order inside a group,
// and the parts each group stands for, which its eye shows or hides on the model. A function of the record's facts
// only, with no words of its own (copy.ts has them), so a group's parts are the parts the model paints in that group's
// colour and a test can read the arrangement without a browser.

import type { CheckResult, ServePartRow } from "./adapter/contract";
import type { CompareKind, ResultMark } from "./record";

/** A list split into groups, in the order shown. `pns` are the parts a group stands for on the model. */
export interface Group<T> {
  key: string;
  items: T[];
  pns: string[];
}

/** The order of the groups of a kind: the keys it lists come first, in its order, then any other, by name. */
function inOrder<T>(groups: Map<string, T[]>, order: readonly string[]): [string, T[]][] {
  const rank = (k: string) => (order.includes(k) ? order.indexOf(k) : order.length);
  return [...groups].sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b, undefined, { numeric: true }));
}

/** `items` by each key `keysOf` gives (an item with several keys is in several groups, one with none is in none). */
function split<T>(items: readonly T[], keysOf: (item: T) => readonly string[]): Map<string, T[]> {
  const out = new Map<string, T[]>();
  for (const item of items) {
    for (const key of new Set(keysOf(item))) {
      const bucket = out.get(key);
      if (bucket) bucket.push(item);
      else out.set(key, [item]);
    }
  }
  return out;
}

const text = (a: string, b: string): number => a.localeCompare(b, undefined, { numeric: true });
const unique = (xs: readonly string[]): string[] => [...new Set(xs)];

/* ---- Checks ---- */

/** A result of the kept build's checks, with the parts its subject names. */
export interface CheckItem {
  result: CheckResult;
  /** The parts the subject names: one for a part or its load case, two for a pair, none for a joint or the project. */
  parts: string[];
}

export const CHECK_GROUPS = ["status", "check", "part", "none"] as const;
export type CheckGroup = (typeof CHECK_GROUPS)[number];
export const CHECK_SORTS = ["check", "part", "status"] as const;
export type CheckSort = (typeof CHECK_SORTS)[number];

/** Worst first: the order a part's mark takes (record.ts `resultMarks`), and after it, what no check applies to. */
export const STATUS_ORDER = ["fail", "unknown", "warn", "pass", "not_applicable"] as const;
const statusRank = (s: string): number => STATUS_ORDER.indexOf(s as (typeof STATUS_ORDER)[number]);

/** A check result that names no single part goes in this group of a by-part list. */
export const NO_PART = "";

const CHECK_SORT: Record<CheckSort, (a: CheckItem, b: CheckItem) => number> = {
  check: (a, b) => text(a.result.check, b.result.check) || text(a.result.subject, b.result.subject),
  part: (a, b) => text(a.result.subject, b.result.subject) || text(a.result.check, b.result.check),
  status: (a, b) =>
    statusRank(a.result.status) - statusRank(b.result.status) ||
    text(a.result.check, b.result.check) ||
    text(a.result.subject, b.result.subject),
};

/** The parts a by-status group stands for: the parts whose mark is that status, which is what the model paints in that
 * status's colour. A `not_applicable` result marks nothing, so its group stands for the parts it names that no other
 * result marks. */
function statusParts(status: string, items: readonly CheckItem[], marks: ReadonlyMap<string, ResultMark>): string[] {
  if (status === "not_applicable") return unique(items.flatMap((i) => i.parts)).filter((pn) => !marks.has(pn));
  return [...marks].filter(([, mark]) => mark === status).map(([pn]) => pn);
}

/** The check results as groups: by status (worst first), by check, by part, or in one group with no key. Inside a
 * group they follow `sort`. `marks` is each part's mark, as the model paints it. */
export function arrangeChecks(
  items: readonly CheckItem[],
  marks: ReadonlyMap<string, ResultMark>,
  group: CheckGroup,
  sort: CheckSort,
): Group<CheckItem>[] {
  const sorted = [...items].sort(CHECK_SORT[sort]);
  if (group === "none") return sorted.length ? [{ key: "", items: sorted, pns: [] }] : [];
  const keysOf: Record<Exclude<CheckGroup, "none">, (i: CheckItem) => string[]> = {
    status: (i) => [i.result.status],
    check: (i) => [i.result.check],
    part: (i) => (i.parts.length ? i.parts : [NO_PART]),
  };
  const order = group === "status" ? STATUS_ORDER : [];
  // A by-part list ends with the results that name no part; the rest go by part number.
  const groups = inOrder(split(sorted, keysOf[group]), order);
  if (group === "part") groups.sort(([a], [b]) => (a === NO_PART ? 1 : b === NO_PART ? -1 : text(a, b)));
  return groups.map(([key, list]) => ({
    key,
    items: list,
    pns:
      group === "status"
        ? statusParts(key, list, marks)
        : unique(list.flatMap((i) => i.parts)).filter((pn) => group !== "part" || pn === key),
  }));
}

/* ---- Parts ---- */

/** A part of the version, with what the tabs group and sort it by. */
export interface PartItem {
  row: ServePartRow;
  /** The worst status of the checks that name it, or null for a part with no result the model marks. */
  mark: ResultMark | null;
  /** What the compare says of it, or null with no comparison. */
  change: CompareKind | null;
}

export const PART_GROUPS = ["kind", "status", "change", "none"] as const;
export type PartGroup = (typeof PART_GROUPS)[number];
export const PART_SORTS = ["number", "title", "status", "change"] as const;
export type PartSort = (typeof PART_SORTS)[number];

/** A part with no mark, or with no comparison, goes in this group. */
export const NONE = "none";

const KIND_ORDER = ["make", "buy", "existing"] as const;
export const MARK_ORDER = ["fail", "unknown", "warn", "pass", NONE] as const;
export const CHANGE_ORDER = ["changed", "added", "removed", "same", "uncompared", NONE] as const;
const rankIn = (order: readonly string[], key: string): number => {
  const at = order.indexOf(key);
  return at < 0 ? order.length : at;
};

const PART_KEY: Record<Exclude<PartGroup, "none">, (p: PartItem) => string> = {
  kind: (p) => p.row.supply,
  status: (p) => p.mark ?? NONE,
  change: (p) => p.change ?? NONE,
};
const PART_ORDER: Record<Exclude<PartGroup, "none">, readonly string[]> = {
  kind: KIND_ORDER,
  status: MARK_ORDER,
  change: CHANGE_ORDER,
};
const PART_SORT: Record<PartSort, (a: PartItem, b: PartItem) => number> = {
  number: (a, b) => text(a.row.pn, b.row.pn),
  title: (a, b) => text(a.row.title, b.row.title) || text(a.row.pn, b.row.pn),
  status: (a, b) => rankIn(MARK_ORDER, a.mark ?? NONE) - rankIn(MARK_ORDER, b.mark ?? NONE) || text(a.row.pn, b.row.pn),
  change: (a, b) =>
    rankIn(CHANGE_ORDER, a.change ?? NONE) - rankIn(CHANGE_ORDER, b.change ?? NONE) || text(a.row.pn, b.row.pn),
};

/** The parts as groups: by kind (made, bought, existing), by check status (worst first), by change, or in one group.
 * Inside a group they follow `sort`. A group stands for the parts it lists. */
export function arrangeParts(items: readonly PartItem[], group: PartGroup, sort: PartSort): Group<PartItem>[] {
  const sorted = [...items].sort(PART_SORT[sort]);
  if (group === "none") return sorted.length ? [{ key: "", items: sorted, pns: [] }] : [];
  const groups = inOrder(
    split(sorted, (p) => [PART_KEY[group](p)]),
    PART_ORDER[group],
  );
  return groups.map(([key, list]) => ({ key, items: list, pns: list.map((p) => p.row.pn) }));
}
