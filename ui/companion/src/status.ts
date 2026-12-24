// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// How a check's evidence reads on the page, in one place: the Checks rows, the timeline, the band's blockers, the
// Develop table and the model's paint all take a check's status and counts from here. It fails closed. Only an
// explicit, complete pass earns pass credit: a result of "pass" with `complete: true`, an expected total of its own,
// as many outcomes as expected, a nonempty count map that adds up to them with at least one pass and no failed or
// unverified outcome, and no failed or unverified finding. Anything less reads as what it is, with the reason:
// - `fail`: the result is a failure, or a finding failed;
// - `incomplete`: a pass over fewer outcomes than expected, or one the record does not call complete;
// - `unknown`: the check could not verify, or its evidence is missing or contradicts its result;
// - `unavailable`: no result, or one the page does not know.
// Counts are credited only when they add up: a count map with an unknown outcome, a number that is not a safe whole
// number, a total other than the check's outcomes, or outcomes with no expected total of their own or past it, are
// credited to no column, anywhere.

export type CheckStatus = "pass" | "fail" | "incomplete" | "unknown" | "unavailable";
export type Outcome = "pass" | "fail" | "unknown" | "not_applicable";
export type Counts = Partial<Record<Outcome, number>>;

/** Why a check reads short of what its result says. `null` when its result stands as it is. */
export type Doubt =
  | "no_outcomes"
  | "no_expected"
  | "no_counts"
  | "counts"
  | "over_expected"
  | "finding_failed"
  | "finding_unknown"
  | "duplicate";

/** A check's evidence as the record body holds it, before it is trusted. The findings are parsed already. */
export interface CheckEvidence {
  result?: unknown;
  complete?: unknown;
  outcomes?: unknown;
  expected?: unknown;
  outcome_counts?: unknown;
  findings?: readonly { outcome: string }[];
}

/** What the page may say about one check: its status, why it reads short of its result, and the counts it credits
 * (null when they are missing or don't add up). */
export interface Judged {
  status: CheckStatus;
  doubt: Doubt | null;
  counts: Counts | null;
}

/** A safe, whole, non-negative number, or null. A bool, a fraction or a number past 2^53 is not a count. */
export const count = (x: unknown): number | null =>
  Number.isSafeInteger(x) && (x as number) >= 0 ? (x as number) : null;

const OUTCOMES: readonly Outcome[] = ["pass", "fail", "unknown", "not_applicable"];
const isOutcome = (k: string): k is Outcome => (OUTCOMES as readonly string[]).includes(k);

/** The counts, when they are a nonempty map of known outcomes to safe counts that add up to `outcomes`, out of an
 * expected total they do not pass; otherwise null. */
function creditedCounts(c: CheckEvidence): Counts | null {
  const counts = c.outcome_counts;
  const outcomes = count(c.outcomes);
  const expected = count(c.expected);
  if (outcomes === null || expected === null || outcomes > expected) return null;
  if (typeof counts !== "object" || counts === null || Array.isArray(counts)) return null;
  const entries = Object.entries(counts);
  if (!entries.length) return null;
  const out: Counts = {};
  let sum = 0;
  for (const [k, v] of entries) {
    const n = count(v);
    if (n === null || !isOutcome(k)) return null;
    out[k] = n;
    sum += n;
  }
  if (!Number.isSafeInteger(sum) || sum !== outcomes) return null;
  return out;
}

/** A pass's status: `pass` only with the whole evidence, else incomplete or unknown, with the reason. */
function passStatus(c: CheckEvidence, counts: Counts | null): Omit<Judged, "counts"> {
  const outcomes = count(c.outcomes);
  const expected = count(c.expected);
  if (outcomes === null) return { status: "unknown", doubt: "no_outcomes" };
  if (expected === null) return { status: "unknown", doubt: "no_expected" };
  if (outcomes > expected) return { status: "unknown", doubt: "over_expected" };
  if (c.complete !== true || outcomes < 1 || outcomes < expected) {
    return { status: "incomplete", doubt: counts || c.outcome_counts === undefined ? null : "counts" };
  }
  if (!counts) return { status: "unknown", doubt: c.outcome_counts === undefined ? "no_counts" : "counts" };
  if (!counts.pass || counts.fail || counts.unknown) return { status: "unknown", doubt: "counts" };
  if ((c.findings ?? []).some((f) => f.outcome === "unknown")) return { status: "unknown", doubt: "finding_unknown" };
  return { status: "pass", doubt: null };
}

/** The status of one check; `undefined` is a check the version has no record of. A failed finding makes a failed
 * check whatever its result says. */
export function judge(c: CheckEvidence | undefined): Judged {
  if (!c) return { status: "unavailable", doubt: null, counts: null };
  const counts = creditedCounts(c);
  const findingFailed = (c.findings ?? []).some((f) => f.outcome === "fail");
  if (c.result === "fail") return { status: "fail", doubt: null, counts };
  if (findingFailed) return { status: "fail", doubt: "finding_failed", counts };
  if (c.result === "unknown") return { status: "unknown", doubt: null, counts };
  if (c.result !== "pass") return { status: "unavailable", doubt: null, counts };
  return { ...passStatus(c, counts), counts };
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
