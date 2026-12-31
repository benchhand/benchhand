// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// How a check's result reads on the page, in one place: the Checks rows, the timeline and the model's paint all take
// a status from here. It fails closed. Only `pass` earns the pass colour: a check that is `unknown`, `warn`,
// `not_applicable` or missing reads as what it is, in its own word and shape. A version's mark is a tally of its kept
// build's checks, never a verdict: its label says how many checks passed and failed, and never a bare "Passed".

import type { CheckResult, ServeCheckCounts, ServeRequirement } from "./adapter/contract";

/** A check's status, or `unavailable`: the version has no kept build, so it has no result at all. */
export type CheckStatus = CheckResult["status"] | "unavailable";

/** The mark of a version from the counts of its kept build's checks; `null` is a version with no kept build. */
export function countsStatus(counts: ServeCheckCounts | null): CheckStatus {
  if (!counts) return "unavailable";
  if (counts.fail > 0) return "fail";
  if (counts.unknown > 0) return "unknown";
  if (counts.warn > 0) return "warn";
  if (counts.pass > 0) return "pass";
  return counts.not_applicable > 0 ? "not_applicable" : "unavailable";
}

/** The status shape and colour (dom.ts `status`) each check status takes. */
export const STATUS_KIND = {
  pass: "pass",
  fail: "fail",
  warn: "caution",
  unknown: "warn",
  not_applicable: "na",
  unavailable: "nodata",
} as const satisfies Record<CheckStatus, string>;

/** A requirement's credit (serve/requirements, requirements_met's outcome). Colour is credit: only `credited` takes the
 * pass colour; `unknown` reads as not verified and `waived` in its own colour and word, so neither reads as met. */
export type Credit = ServeRequirement["outcome"]["credit"];
export const CREDIT_KIND = {
  credited: "pass",
  not_credited: "fail",
  unknown: "warn",
  waived: "waived",
} as const satisfies Record<Credit, string>;
