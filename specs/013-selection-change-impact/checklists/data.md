<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data checklist: Selection, change impact and re-checks

**Purpose**: Review the record writes, the transaction boundary, the stored stamp and the bounds before analyze.

**Created**: 2026-12-10

**Feature**: [Specification](../spec.md), [plan](../plan.md) and [data model](../data-model.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## Read-only services

- [x] CHK001 - Is the read-only promise measurable for each read service? [Measurability: FR-006, FR-030; SC-005]
  **Pass (FR-006, FR-030, SC-005):** The record must be byte-identical after `selection.assess` and `flow.impact`,
  and SC-005 checks the record tree's digest in 100% of the read-only cases.
- [x] CHK002 - Is it stated that nothing is cached and every result is recomputed from the record? [Completeness:
  plan, Storage] **Pass (plan, Storage; Constitution Check VI):** Nothing goes in `state.sqlite`, and the digest is
  the currency check.

## The refresh

- [x] CHK003 - Is the refresh's write scope stated? [Completeness: FR-002 to FR-004; plan, Constitution Check after
  design] **Pass (FR-004; plan VI):** It writes `assessment` and `status` in `manufacturing/selection.yaml` through
  `record.store`, and never creates the file.
- [x] CHK004 - Do the FRs require the refresh to hold the project lock across its read-check-write? [Consistency:
  FR-004; plan, Inside the lock span] **Gap:** The plan requires it, and FR-045, FR-049 and FR-051 state the lock
  for the stamp and the confirmation, but FR-004 says only "through the record store". **Fixed by analyze:** FR-055.
- [x] CHK005 - Is the effect of a refresh finding on the advance defined, given that the refresh runs after the
  transition's commit? [Conflict: US1 scenario 4; plan, The refresh runs after the commit] **Gap:** US1 says "the
  advance gets the finding", but the advance has committed by then, and nothing says whether the finding fails
  it or is only reported. **Fixed by analyze:** FR-055.
- [x] CHK006 - Is the refresh specified for a project with no `selection.yaml`? [Edge case: US1 scenario 1;
  SC-002; R3] **Gap:** R3 and the data model give `absent` and write nothing, but no FR states it. US1
  scenario 1 reads as if the refresh records an assessment in a new project. **Fixed by analyze:** FR-055, US1 scenario 1.
- [x] CHK007 - Is it stated that a confirmed choice whose inputs changed is reported and never restamped?
  [Clarity: FR-003; data model, State of the selection] **Pass (FR-003, R3):** The refresh gives `reopened` with
  no write, and `current` stays false until a new confirmation.
- [x] CHK008 - Is the refresh's cost kept out of the transition, with its estimates and their measurement stated?
  [Non-functional: plan, Refresh cost and the write boundary; Performance Goals] **Pass (plan):** The currency
  fact is computed on read and runs no assessment. The assessment runs only when the digests differ. The earlier
  estimates of 50 ms and 500 ms are no budgets since 2026-12-20 (bhn-92cn8); the closing test reported the times once, and no test times them now (historical).

## The confirmation

- [x] CHK009 - Is the confirmation's transaction boundary defined, including what a refusal leaves behind?
  [Completeness: FR-049, FR-051] **Pass (FR-049, FR-051):** It validates under the project lock, then publishes the
  decision and the selection write as one record transaction of spec 001's write boundary. A refusal leaves
  neither behind.
- [x] CHK010 - Is an edit between the user's review and the confirmation covered? [Coverage: FR-049, FR-050]
  **Pass (FR-049):** The confirmation re-runs the assessment and refuses with `selection.confirm_stale` when the
  report digest differs from the reviewed one.

## The recheck stamp

- [x] CHK011 - Are the stamp's place, its writer's lock and its crash outcome defined? [Completeness: FR-045; D2]
  **Pass (FR-045, D2):** It lives at `.benchhand/recheck.json` and is written under the project lock to a fresh
  temporary name, then renamed in one step, so a reader sees the old or the new stamp whole.
- [x] CHK012 - Is the result stated for a fresh clone, which has no stamp? [Edge case: D2; FR-034] **Pass (plan
  D2):** `.benchhand/` is ignored by default, so verify there reports a missing stamp at or after the threshold.
- [x] CHK013 - Is the set of record files that the manifest lists and the stray-file rule judges defined? [Clarity:
  FR-034, FR-048] **Gap:** Neither FR says which folder or files count, or how ignored files and `.benchhand/` are
  treated. **Fixed by analyze:** FR-060.
- [x] CHK014 - Are the tree each verify mode reads and the digest it compares defined? [Clarity: FR-035] **Pass
  (FR-035, R11):** Staged mode reads the index and committed mode reads HEAD, for the decision, the profile and the
  record digest. A decision only in the working tree doesn't count.
- [x] CHK015 - Is the outcome defined when the manifest passes its entry bound? [Edge case: FR-048] **Gap:**
  FR-048 bounds the entry count but doesn't say whether the stamp is refused or cut, and the bound has no name
  (task `bhn-qoj4n`). **Fixed by analyze:** FR-048, FR-061 (`RECHECK_MAX_MANIFEST_ENTRIES`, refused).

## Digest, bounds and bad input

- [x] CHK016 - Are the selection digest's scope and canonical form defined? [Clarity: FR-001; R2; D4] **Pass
  (FR-001, R2, D4):** R2 lists the inputs and the excluded fields, and the digest hashes through
  `fingerprints.digest` with no copy.
- [x] CHK017 - Do the impact and manifest bounds follow ADR-0026, which turned user-tunable work caps into fixed
  constants? [Conflict, candidate for removal: FR-041, FR-048; R13; plan, Constraints] **Gap:** FR-041 and FR-048
  require limit-registry entries and an `impact` settings table. ADR-0026 §3 and the ADR-0024 amendment replace
  such caps with constants, so analyze rules on them, as the `bhn-qoj4n` note asks. **Fixed by analyze:** FR-041, FR-061 (fixed constants).
- [x] CHK018 - Are bad record inputs covered without a crash or a write? [Coverage: Edge Cases; FR-014, FR-037;
  SC-006] **Pass (Edge Cases, FR-014, SC-006):** A failed schema or an unsupported record version gives a named
  finding and writes nothing, and SC-006 requires 0 crashes.

## Notes

The task beads are under the implement step (`bd query 'spec_id="013-selection-change-impact"'`). Analyze
applies the fixes for the unchecked items.
