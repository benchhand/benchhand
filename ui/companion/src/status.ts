// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// How a check's evidence reads on the page, in one place: the Checks rows, the timeline, the band's blockers and the
// model's paint all take a check's status from here. It fails closed. Only an explicit, complete pass earns pass
// credit: a result of "pass" with `complete: true`, at least one outcome, as many outcomes as expected, and counts
// with no failed or unverified outcome. Anything less reads as what it is:
// - `incomplete`: a pass over fewer outcomes than expected, or one the record does not call complete;
// - `unknown`: the check could not verify, or its numbers contradict its result;
// - `unavailable`: no result, or one the page does not know.

export type CheckStatus = "pass" | "fail" | "incomplete" | "unknown" | "unavailable";

/** A check's evidence as the record body holds it, before it is trusted. */
export interface CheckEvidence {
  result?: unknown;
  complete?: unknown;
  outcomes?: unknown;
  expected?: unknown;
  outcome_counts?: unknown;
}

/** A whole, non-negative number, or null. A bool or a fraction is not a count. */
const count = (x: unknown): number | null => (typeof x === "number" && Number.isInteger(x) && x >= 0 ? x : null);

const OUTCOMES = new Set(["pass", "fail", "unknown", "not_applicable"]);

/** Whether the outcome counts agree with a pass over `outcomes`: only known outcomes, none failed or unverified, at
 * least one passed, and they add up. No counts at all leave the pass to its other fields. */
function countsAgree(counts: unknown, outcomes: number): boolean {
  if (counts === undefined) return true;
  if (typeof counts !== "object" || counts === null || Array.isArray(counts)) return false;
  const entries = Object.entries(counts);
  let sum = 0;
  let passed = 0;
  for (const [k, v] of entries) {
    const n = count(v);
    if (n === null || !OUTCOMES.has(k) || ((k === "fail" || k === "unknown") && n > 0)) return false;
    sum += n;
    if (k === "pass") passed = n;
  }
  return entries.length === 0 || (passed > 0 && sum === outcomes);
}

/** A pass's status: `pass` only with the whole evidence, else incomplete or unknown. */
function passStatus(c: CheckEvidence): CheckStatus {
  const outcomes = count(c.outcomes);
  const expected = c.expected === undefined ? outcomes : count(c.expected);
  if (outcomes === null || expected === null) return "unknown";
  if (c.complete !== true || outcomes < 1 || outcomes < expected) return "incomplete";
  if (outcomes !== expected || !countsAgree(c.outcome_counts, outcomes)) return "unknown";
  return "pass";
}

/** The status of one check; `undefined` is a check the version has no record of. */
export function checkStatus(c: CheckEvidence | undefined): CheckStatus {
  if (!c) return "unavailable";
  if (c.result === "fail") return "fail";
  if (c.result === "unknown") return "unknown";
  if (c.result !== "pass") return "unavailable";
  return passStatus(c);
}

/** Worst first: one failed check makes a failed version, and a version passes only when every check passed. */
const WORST_FIRST: readonly CheckStatus[] = ["fail", "incomplete", "unknown", "unavailable", "pass"];

/** A version's status over its checks' statuses. No check at all is no evidence: `unavailable`. */
export function worstStatus(statuses: readonly CheckStatus[]): CheckStatus {
  return WORST_FIRST.find((s) => statuses.includes(s)) ?? "unavailable";
}

/** The status shape and colour (dom.ts `status`) each check status takes. */
export const STATUS_KIND = {
  pass: "pass",
  fail: "fail",
  incomplete: "incomplete",
  unknown: "warn",
  unavailable: "nodata",
} as const satisfies Record<CheckStatus, string>;
