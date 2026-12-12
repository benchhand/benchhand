<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Approvals checklist: Decisions and approvals

**Purpose**: Review the requirements for what an approval covers, how items change state, how the next gate confirms
them, the freeze refusal, migrated approvals and the provisional step.

**Created**: 2026-12-10

**Feature**: [Specification](../spec.md) and [plan](../plan.md)

`[x]` means the item passes and cites the FR that covers it. An unchecked item fails, with its gap in one line for
analyze to fix. Neither mark says whether the feature works.

## Approval scope and fingerprints

- [x] CHK001 - Do the spec, research and the stories agree on which items an approval covers? [Consistency: FR-024,
  FR-058; Clarifications Q3; research R4; US3 scenario 1] **Pass after analyze 2026-12-10 (FR-024, FR-058, research R4, US3 scenario 1).** Gap was: FR-024, FR-058 and Key Entities say nine kinds.
  Research R4 still says five. US3 scenario 1 expects "exactly those three items" with no word on the other six kinds.
- [x] CHK002 - Is a fingerprint defined for each of the nine kinds? [Completeness: FR-025, FR-058; research R3]
  **Pass (FR-025, FR-058):** The five subject kinds use `digest()` over their per-domain fingerprints. The four
  others use `digest()` over the item's value as spec 001's basis gives it. Changed bytes and a moved file change it,
  and a touched modification time doesn't.
- [x] CHK003 - Does the spec state what happens when an item can't be fingerprinted? [Exception flow: FR-025,
  FR-048; plan Constitution V] **Pass after analyze 2026-12-10 (FR-069).** Gap was: That covers concept, envelope and joint before spec 007's subjects land. The
  plan's row V cites A-4 for "changed, never approved", but A-4 covers deletion only, and no FR covers this case.
- [x] CHK004 - Is an empty scope kept apart from a missing one? [Clarity: FR-057; US3 scenario 7] **Pass (FR-057):**
  An empty `items` list covers nothing and needs no confirmation. A missing `scope` marks an unscoped decision, and
  validate, the item states and the unconfirmed list keep the two apart.

## Item states and changes

- [x] CHK005 - Are the item states and their transitions complete, the restore case included? [Completeness: FR-028,
  FR-056, FR-059] **Pass (FR-028, FR-056, FR-059):** An item is `approved` while its fingerprint matches. It becomes
  `changed_since_approval` when the fingerprint differs, and `removed`, with no fingerprint, when it is gone. A
  restored fingerprint returns it to `approved`. The engine derives all of them on read.
- [x] CHK006 - Is the rule clear when `reapproval_scope` and an item's own fingerprint disagree? [Conflict: FR-028,
  FR-030] **Pass after analyze 2026-12-10 (FR-067).** Gap was: FR-028 derives each state from the item's own fingerprint, while FR-030 has CEL select the items a
  change affects, and no FR says which decides.
- [x] CHK007 - Is an addition defined for every kind the scope covers? [Coverage: FR-031, FR-058] **Pass after analyze 2026-12-10 (FR-031).** Gap was: FR-031
  names only a new part, joint or interface. The other six kinds of FR-058 have no addition rule.
- [x] CHK008 - Is it stated which items "affected" means when `evidence_sha256` changes? [Clarity: FR-032, FR-033;
  US3 scenario 3] **Pass after analyze 2026-12-10 (FR-068).** Gap was: FR-033 doesn't map a changed evidence digest to items when no item's fingerprint changed.
- [x] CHK009 - Is it measurable that a change leaves the stage and the other items alone? [Measurability: FR-029;
  SC-005] **Pass (FR-029, SC-005):** Changing 1 of N items marks exactly 1, and `flow.stage` stays the same.
- [x] CHK010 - Do the data model and Key Entities describe the `removed` state that FR-056 adds? [Consistency: FR-056;
  data-model; Key Entities] **Pass after analyze 2026-12-10 (FR-056, FR-069, data-model, Key Entities).** Gap was: The data model's state diagram moves a deleted item to `changed_since_approval`.
  Its freeze line, gate listing and Unconfirmed items entry leave out removals, and so does Key Entities.

## Confirmation at the next gate and the freeze

- [x] CHK011 - Does the gate listing cover changed items with diffs, additions, removals and migrated decisions?
  [Completeness: FR-034, FR-040, FR-056; A-5; research R5] **Pass (FR-034, FR-040, FR-056, R5):** The listing diffs
  each item against the sealed approved version. Without a sealed version it shows the fingerprints and says why.
- [x] CHK012 - Is it clear which earlier decision a re-approval cites after a second change? [Clarity: FR-035]
  **Pass after analyze 2026-12-10 (FR-035, FR-066).** Gap was: "The decision that first approved them" could mean the first decision or the latest scope that listed the
  item.
- [x] CHK013 - Is it stated which human gates other than a freeze refuse on an unconfirmed item? [Conflict: FR-034
  to FR-036, FR-056] **Pass after analyze 2026-12-10 (FR-056, FR-064).** Gap was: FR-056 refuses the next gate "like any unconfirmed item". FR-034 and FR-035 make that
  gate list and re-approve its items, and FR-036 refuses only a freeze.
- [x] CHK014 - Can an unconfirmed item be confirmed when the freeze is the next human gate? [Scenario gap: FR-036,
  FR-042, FR-061; US4 scenario 3] **Pass after analyze 2026-12-10 (FR-061, FR-064).** Gap was: The freeze decision confirms only removals. A changed item or a migrated
  decision still refuses it, and no FR names the step that confirms them first.
- [x] CHK015 - Is the order of confirmations and checks at a freeze stated, with a test? [Completeness: FR-061]
  **Pass (FR-061, FR-064):** The freeze lists every unconfirmed entry. Its decision must confirm every entry it
  listed, in the same transaction, and the check applies those confirmations first and then runs on what remains. An
  entry the owner wasn't shown can't be confirmed, and one test covers a changed item, a removal and a migrated
  decision on the same freeze. Superseded by FR-061 (bead `bhn-px53.speckit.analyze`, review r1 of PR #330).
  History: "The freeze lists every unconfirmed item. Its decision confirms the removals it listed, in the same
  transaction, and the check then runs on what remains. A removal the owner wasn't shown can't be confirmed, and a
  named test covers the order."
- [x] CHK016 - Are migrated gate approvals found, listed, confirmed and enforced from the record alone?
  [Completeness: FR-039 to FR-042, FR-046, FR-053] **Pass (FR-039 to FR-042, FR-046):** The engine finds them by the
  migrate trace, and they cover no items. The next gate's "migrated decisions" section lists only them, and FR-064
  governs the rest of the card. The approval names them in `confirms`, and the freeze and the unconfirmed list read
  `confirms` on decisions of either kind. Superseded by FR-040 (bead `bhn-px53.speckit.analyze`, review r1 of
  PR #330). History: "The next gate lists only them."

## Provisional step

- [x] CHK017 - Are the provisional step's request rules and its decision defined? [Completeness: FR-020, FR-022]
  **Pass (FR-020, FR-022):** The step needs `version` and takes no `approval`. Its decision has `channel: auto` and
  cites the evidence.
- [x] CHK018 - Does the spec define where the set of fast checks comes from, and the outcome for a version with
  none? [Edge cases: FR-021] **Pass after analyze 2026-12-10 (FR-070).** Gap was: FR-021 requires "every fast check for that version" but names neither the
  source of the set nor the empty case.

## Dependencies with spec 001 and spec 007

- [x] CHK019 - Is the boundary with spec 001's commitments stated? [Dependency: FR-049, FR-055, FR-060] **Pass
  (FR-049, FR-055, FR-060):** The specs share one fingerprint function and one unconfirmed list. Each commitment takes
  its named subset of the scope, and each spec keeps its own staleness rule. Commitments keep their basis until task
  `bhn-o0p6` lands.
- [x] CHK020 - Are the freeze success criteria measurable? [Measurability: SC-006] **Pass (SC-006):** No freeze goes
  through while an item or a migrated approval is unconfirmed, and every refusal names each item.

## Notes

Analyze reads the open items: CHK001, CHK003, CHK006 to CHK008, CHK010, CHK012 to CHK014 and CHK018. Analyze fixed each of them on 2026-12-10 (`analyze.md`).
