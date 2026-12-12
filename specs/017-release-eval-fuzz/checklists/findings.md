<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Findings checklist: Release eval and fuzzing

**Purpose**: Review the requirements for severity, crash classes, triage, filing, owner acceptance and the exit
criteria before analyze.

**Created**: 2026-12-12

**Feature**: [Specification](../spec.md) and [plan](../plan.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## Severity

- [x] CHK001 - Is it clear which generated inputs count as input "a user can produce"? [Ambiguity: FR-036 P1;
  FR-027; ADR-0026] **Fixed by analyze (FR-036 P1).** Gap before analyze: P1 covers a crash, hang or broken contract on input a user can produce. Fuzzing
  generates inputs such as a 4,096-byte name or a deep nesting, and no rule says who judges whether a user could
  produce them or what level the rest get. Triage can then drop a crash by calling its input unrealistic. The
  smallest rule closes it: ADR-0026 already names malformed and oversized files, so every input that reaches a
  boundary from a file or a call counts.
- [x] CHK002 - Is the level stated for a finding that fits two levels? [Clarity: FR-036; FR-034 O5] **Fixed by analyze (FR-036).** Gap before analyze: A
  refusal that changes the project tree breaks O5, a P1. The same change can delete or damage a user's file, a P0.
  FR-036 doesn't say that the higher level applies.
- [x] CHK003 - Do the safety failures each get one level? [Consistency: FR-036; FR-025; edge case "A fuzz input
  that escapes the project"] **Pass (FR-036, FR-025, edge case):** A wrong pass, a write outside the project and an
  approval nobody gave are P0. A change to the sentinel tree is P0 and stops the target, and an O7 break short of
  that is P1.
- [x] CHK004 - Is it stated whether a `blocked` case is a finding? [Clarity: FR-020; FR-036 P1; edge case "A
  blocked prerequisite"] **Fixed by analyze (edge case "A blocked prerequisite").** Gap before analyze: P1 includes "a journey that can't finish", and a journey whose FreeCAD is missing
  can't finish. The spec doesn't say whether a missing prerequisite on the runner is a P1 product finding, a
  harness bead, or only a `blocked` count that keeps the round from being clean.
- [x] CHK005 - Are the level and the route of a finding against a wrong spec defined? [Gap: edge case "A spec that
  is wrong"; FR-036; FR-038] **Fixed by analyze (edge case "A spec that is wrong").** Gap before analyze: The case stays failing, so the finding blocks the release. FR-036 gives it no
  level, and FR-038 doesn't say whether it is filed under the next candidate. "That spec's owner" is no role in
  the spec's list of actors.
- [x] CHK006 - Is an open P3 consistent with the exit criteria? [Consistency: FR-040; FR-043 items 2 and 3] **Pass
  (FR-040, FR-043):** A P3 may stay open without acceptance, and the exit criteria count only P0, P1 and P2.

## Crash classes and duplicates

- [x] CHK007 - Is the crash class defined for a failure with no exception and no finding code? [Clarity: FR-031;
  Key Entities, Finding; plan R5] **Fixed by analyze (FR-031, plan R5).** Gap before analyze: A wrong value or a wrong pass has neither an exception type nor a
  finding code, so its class is the oracle and the tool alone. Two unrelated wrong results of one tool then merge
  into one finding. Key Entities calls a finding "one crash class or failed case", which leaves the rule for a
  failed case open.
- [x] CHK008 - Are a known class and a recurring fixed class told apart? [Coverage: edge cases "A known crash
  class" and "A fixed crash class that recurs"; FR-043 item 5] **Pass (edge cases):** A match with an open finding
  adds a reproducer and is no new class. A match with a closed finding reopens it and counts as new for the exit
  criteria.
- [x] CHK009 - Is a harness fault kept apart from a product finding? [Coverage: plan, Filing findings, steps 2 and
  3; plan, Risks] **Pass (plan):** The review lane checks each finding against its reproducer outside the harness,
  and a harness fault becomes a bead on the harness.

## Triage and filing

- [x] CHK010 - Does each finding carry what a reviewer needs to confirm it? [Completeness: FR-037; plan, Filing
  findings, step 2] **Pass (FR-037):** Crash class, severity, source items, minimal reproducer, candidate and the
  broken oracle. The review checks the retained evidence, so a replay that passes doesn't discard a finding.
- [x] CHK011 - Are the review and filing steps assigned, with the label and parent for each kind of round?
  [Clarity: FR-038; FR-045; FR-046] **Pass (FR-038, FR-045):** A lane drafts, a lane of another model family
  reviews and the lead files. A finding of a round that isn't clean gets `release:0.3.0`, the next `rc.N` label and
  the next cut bead as parent. A finding of a clean round goes to the release backlog without `release:0.3.0`.
- [x] CHK012 - Is a nightly failure given a triage and filing route? [Gap: plan, The CI and nightly split; FR-038]
  **Fixed by analyze (FR-038).** Gap before analyze: The plan turns a nightly failure into a finding for the lead to triage. No FR says whether it gets a
  level and a bead before the next round. The smallest rule closes it: a nightly failure goes through the same
  triage and filing as a round's.
- [x] CHK013 - Is each fix's regression test measurable? [Measurability: FR-039; SC-007] **Pass (FR-039,
  SC-007):** The test is the reproducer or the case, and it must fail on the candidate the finding came from and
  pass on the fix. Agent findings are covered in the agents checklist.

## Owner acceptance

- [x] CHK014 - Is an accepted P2 recorded so that a reader can check it? [Completeness: FR-040; US8 scenario 3;
  plan, Filing findings, step 4] **Pass (FR-040):** The report carries the owner's words and date, and the
  acceptance holds only when the finding fails no required case.
- [x] CHK015 - Does FR-040's waiver clause name any case? [Consistency: FR-040] **Fixed by analyze (FR-040).** Gap before analyze:
  FR-040 makes every bound case, every agent task and every fuzz target required, then allows waiving "a
  non-required case". The spec defines no case that isn't required, so the clause names an empty set. Remove it,
  or name the cases it covers.

## Coverage and the exit criteria

- [x] CHK016 - Is the result of a `cited` case whose test ran red stated? [Completeness: FR-010; FR-012] **Fixed by analyze (FR-010).** Gap before analyze:
  FR-010 maps green to covered, and skipped, missing or stale to `unrun`. It doesn't map a red result, which
  should be `fail`.
- [x] CHK017 - Is each exit criterion measurable and consistent with the success criteria? [Measurability: FR-043,
  SC-002, SC-005, SC-006, SC-008] **Pass (FR-043):** The report can read each of the six items off its results.
  They match SC-002's zero counts and SC-005's full budgets. They also match SC-006's open findings and SC-008's
  agent runs.
- [x] CHK018 - Is the order of the loop stated, with what waits for the owner's sign-off? [Clarity: FR-044;
  Clarifications Q14; plan, The round loop] **Pass (FR-044, plan):** Cut, run, triage, split, file, publish.
  Reviewed fixes may merge to `main` while sign-off is pending, and the next tag and the stable promotion wait for
  it. Build step B9 amends `docs/release/candidates.md` to match.
- [x] CHK019 - Is there a rule for a loop that doesn't reach a clean round? [Coverage: plan, Risks; Clarifications
  Q15] **Pass (plan, Risks):** The owner may accept a P2, and the lead reports to the owner after the third round
  without a clean verdict.
- [x] CHK020 - Is the report's place and content stated? [Completeness: FR-042; plan, The round loop, step 5]
  **Pass (FR-042, plan):** `docs/phases/rcN-eval-fuzz.md` holds the manifest and the plan. It also holds the
  results by suite, the
  coverage, the budgets spent, the findings with their beads, the accepted findings and the verdict.

## Notes

- Owner simplicity rule: CHK015 is a removal candidate. CHK001 and CHK012 each propose the smallest rule that
  closes their gap.
