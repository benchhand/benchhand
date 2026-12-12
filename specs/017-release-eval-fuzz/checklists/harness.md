<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Harness checklist: Release eval and fuzzing

**Purpose**: Review the requirements for the installed build, the round manifest, the inventory, the oracles, the
fuzz budgets and the corpus replay before analyze.

**Created**: 2026-12-12

**Feature**: [Specification](../spec.md) and [plan](../plan.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## The installed build

- [x] CHK001 - Does the install requirement stay within the resilience scope of ADR-0026? [Consistency: FR-001;
  US2 scenario 1; spec, Out of scope] **Fixed by analyze (FR-001, SEC-009).** Gap before analyze: FR-001 and US2 scenario 1 require a build
  attestation check of every wheel. That is a supply-chain proof, which ADR-0026 and the spec's own Out of scope
  exclude. The `SHA256SUMS` check already catches a broken download, and `docs/release/candidates.md` verifies one
  wheel only as guidance for a user.
- [x] CHK002 - Does the installed-build guard cover every process that loads benchhand? [Coverage: FR-002; plan R3,
  R15] **Fixed by analyze (FR-002).** Gap before analyze: R3 checks the `benchhand*` modules of the pytest process. R15 runs every call under test in a
  child, the stdio server or the debug-entry worker, and no requirement makes those children start from the
  candidate's environment or pass the same check.
- [x] CHK003 - Is the round manifest complete enough to reject a result from another run? [Completeness: FR-004;
  plan R4; plan, How a round runs, steps 4 and 7] **Pass (FR-004, plan step 7):** The manifest names the tag, the
  commit, the wheel sums, the harness revision, the platform and the tool versions. Each result line carries its
  digest, and the report rejects a mismatch.
- [x] CHK004 - Is the scratch boundary stated for every suite, with where kept evidence lives and when it goes?
  [Completeness: FR-005; edge case "A real record"; plan step 8] **Pass (FR-005, plan step 8):** Each journey,
  agent run and fuzz cell works on a fresh copy in a scratch directory. Transcripts, results and reproducers stay
  under `.git/agent-scratch/eval/<round>/` until the owner signs off.
- [x] CHK005 - Is the Linux evidence for F5 and F6 consistent with the installed-build rule and the full budgets?
  [Conflict: FR-002; FR-043 item 5; plan, Target Platform; plan, The CI and nightly split] **Fixed by analyze (plan, Target Platform).** Gap before analyze: The plan requires
  the tag's Linux CI run for F5 and F6. A missing result there is `unrun`. That run tests the checkout,
  which FR-002 forbids for a round suite. It runs F5 at the `ci` profile and F6 on one record kind, short of the
  full budget that FR-043 item 5 requires.

## The inventory and bindings

- [x] CHK006 - Are the source items and their ids derived without hand edits? [Completeness: FR-006 to FR-008;
  plan R13; plan, The case inventory format] **Pass (FR-008, R13):** The generator parses story headings,
  numbered Given lines, Edge Cases bullets and FR and SC ids. It also reads the register ids, the design plan's
  Verification bullets and the skills' headings. Only the binding is written by hand.
- [x] CHK007 - Is drift reported for each way a source item and its binding can part? [Coverage: FR-009; US1
  scenarios 2 and 3; plan R13] **Pass (FR-009):** The generator reports unbound items, bindings with no item and
  changed digests. An edge case's id is its position plus its digest, so a reorder shows as drift.
- [x] CHK008 - Is a `cited` case's result tied to one run on one commit? [Clarity: FR-010; plan step 5] **Pass
  (FR-010):** Only the test's green result in CI's JUnit artifact on the exact cut commit counts. A skipped,
  missing or stale result is `unrun`.

## The oracles

- [x] CHK009 - Is it defined which oracles apply to each case kind and fuzz target, so that a missing oracle can be
  detected? [Clarity: FR-034; plan, The case inventory format] **Fixed by analyze (FR-034, FR-008).** Gap before analyze: FR-034 makes a case `incomplete` when an
  oracle that applies is missing. The only statement of what applies is the binding's own `oracles` list, written
  by its author, so an omitted oracle reads as one that doesn't apply.
- [x] CHK010 - Is "valid arguments" defined for generated input? [Ambiguity: US5 scenario 1; FR-029; plan R1]
  **Fixed by analyze (US5 scenario 1).** Gap before analyze: An argument set that matches the input schema can still name a part the seeded project lacks. The spec
  doesn't say whether such a set must reach the tool's intended behaviour or may give a named refusal, so F1 has no
  expectation for most of its generated valid examples.
- [x] CHK011 - Does O2 have a memory cap for the cases outside the fuzz targets? [Completeness: FR-034 O2; FR-028;
  plan R15] **Fixed by analyze (FR-050, FR-034 O2).** Gap before analyze: O2 bounds memory by "the target's frozen cap", and FR-028 freezes a cap per fuzz target only.
  Simple cases, journeys and agent runs have no target, so their memory check has no number.
- [x] CHK012 - Is the list of `.benchhand/` writes that O5 allows given a source? [Clarity: FR-034 O5] **Fixed by analyze (FR-034 O5).** Gap before analyze: O5
  allows a state write "where its spec allows a write", and nothing lists those writes per tool for the harness to
  read. The smallest rule closes it: O5 compares the tree outside `.benchhand/`, and the cases that test state
  check `.benchhand/` themselves.
- [x] CHK013 - Are O6's repeat runs and their cost stated? [Measurability: FR-034 O6; FR-028; plan R6] **Fixed by analyze (FR-034 O6).** Gap before analyze: R6
  compares two runs on two copies of one tree. Nothing says whether every fuzz example runs twice, whether the
  second run counts toward a budget, or how O6 applies to F8 to F10, whose interleavings differ by design.
- [x] CHK014 - Can the harness find the per-call id and duration fields that O6 ignores? [Assumption: FR-034 O6;
  plan R6] **Fixed by analyze (plan R6).** Gap before analyze: R6 derives them from the published schemas, using `date-time` for times and "the fields the
  envelope and job contracts document" for the rest. It names no schema keyword that marks an id or a duration,
  so the derivation may need a list the harness keeps.
- [x] CHK015 - Can O7 be judged without special permissions? [Measurability: FR-034 O7; plan R15; ADR-0026]
  **Pass (O7, R15):** The sentinel project is hashed after each case and its bytes are searched for in each
  result. Normal runtime reads are outside O7, and no syscall tracing is needed.
- [x] CHK016 - Is a hang judged against a stated number for every call? [Measurability: FR-035; FR-034 O2; plan
  R15] **Pass (FR-035, R15):** A call uses its declared limit. A call with none
  uses 60 s, and the missing limit is a P2 finding. The harness enforces the deadline from outside the process.

## Fuzz budgets

- [x] CHK017 - Is the unit of each cap in the budget table clear? [Ambiguity: spec, Fuzz budgets; FR-028] **Fixed by analyze (spec, Fuzz budgets).** Gap before analyze:
  F1's cap is per tool. The 60 min of F2, the 30 min of F3 and the 60 min of F4 sit beside budgets given per file
  kind or per scope profile, so each cap reads as per target or per kind. The two readings differ several-fold in
  the 24-hour sum.
- [x] CHK018 - Is the budget freeze measurable and placed in time? [Measurability: FR-028; SC-009; plan, The round
  loop, step 1] **Pass (FR-028, plan step 1):** A dry run before rc.10 times a 5% slice. It freezes budgets and
  caps with 30% headroom, and F1 samples by risk when they don't fit. A target that hits its cap reports its budget
  unspent. A step still running at the 24-hour deadline leaves its cases `unrun`.
- [x] CHK019 - Is it stated what counts toward a budget? [Clarity: FR-028; plan R1] **Pass (FR-028, R1):** Only a
  generated example that ran and was checked against every oracle that applies. Replays, shrink steps and skipped
  examples don't count, and an example with a check left unobserved is `incomplete`.
- [x] CHK020 - Are cells kept independent, so that one failure doesn't end the others or its own budget?
  [Coverage: FR-028; plan R1] **Pass (FR-028, R1):** A failing cell records the failure with its example and goes
  on, and the shrink runs afterwards from the recorded example.

## The corpus replay

- [x] CHK021 - Is the replay defined for the reproducer of a finding that is still open? [Gap: FR-030; FR-040; US5
  scenario 5; plan, The CI and nightly split] **Fixed by analyze (FR-030).** Gap before analyze: FR-030 replays the corpus on every PR run. A reproducer
  passes only once its fix lands. A P1 waiting for the next candidate, or an accepted P2 left open, then fails
  every PR run. The spec doesn't say whether such a reproducer is expected to fail until its bead closes.
- [x] CHK022 - Is a crash that doesn't recur kept with its evidence and severity? [Edge case "A finding the round
  can't reproduce"; FR-030] **Pass (edge case, FR-030):** It keeps the severity of the oracle it broke, with its
  seed, environment and rerun count, and its target's budget isn't reduced.

## Notes

- Security cut (2026-12-06): CHK001 flags the one requirement that asks for a proof the cut removes.
- Owner simplicity rule: CHK012 proposes the smallest rule that closes its gap. The other open items ask the spec
  to define a term or a rule.
