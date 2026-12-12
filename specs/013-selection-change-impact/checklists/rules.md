<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Rules checklist: Selection, change impact and re-checks

**Purpose**: Review the selection, impact and recheck rules for clarity and edge cases before analyze.

**Created**: 2026-12-10

**Feature**: [Specification](../spec.md), [plan](../plan.md), [data model](../data-model.md) and
[research](../research.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## Selection assessment

- [x] CHK001 - Are the per-requirement outcomes, and the reason an unknown carries, defined? [Clarity: FR-007; data
  model, `evaluations[]`] **Pass (FR-007):** Each outcome is pass, fail, unknown or not applicable, and each
  unknown has its reason. Candidates for different parts are separate decisions.
- [x] CHK002 - Is "final primary" defined so that no score can offset a mandatory failure? [Clarity: FR-009]
  **Pass (FR-009; data model, `candidates[]`):** A candidate is final only when no mandatory requirement fails or
  is unknown, and a conditional candidate is never final.
- [x] CHK003 - Does FR-009 say what a recorded final choice of an eliminated candidate blocks, and with which
  finding? [Clarity: FR-009] **Gap:** "MUST block" names neither the gate nor the finding. **Fixed by analyze:** FR-054 (`selection.choice_eliminated`).
- [x] CHK004 - Is "ineligible" in the confirmation defined against the candidate statuses? [Clarity: FR-049;
  FR-009] **Gap:** The statuses are `final`, `conditional` and `eliminated`, and nothing says whether a conditional
  candidate can be confirmed. **Fixed by analyze:** FR-054.
- [x] CHK005 - Are the identity fields that a result must match listed in full? [Completeness: FR-010] **Pass
  (FR-010):** Provider, operation, capability, thickness, dimension state and test conditions. An unknown stock
  coating stays unknown.
- [x] CHK006 - Are value quality and bounds stated so that a test can decide each case? [Measurability: FR-015,
  FR-016] **Pass (FR-015, FR-016):** Typical values and family guidance never pass, and a value at another
  temperature doesn't. A strict bound fails at the limit, an interval across a strict limit is unknown, and a
  ratio passes as a number or a percent.
- [x] CHK007 - Does the spec say what marks a missing fact as one that "could change the choice or
  safety"? [Clarity: FR-008] **Gap:** FR-008 doesn't say that the record's open-question flags
  (`material_to_choice`, `safety_relevant`) decide it, or that spec 007's use-case assessment reads them. **Fixed by analyze:** FR-066.
- [x] CHK008 - Are the route families of FR-017 drawn from a defined list? [Completeness: FR-017] **Gap:** Neither
  the spec, the plan nor the data model lists the families. The oracle tests use additive, hybrid, machined,
  purchased and sheet. **Fixed by analyze:** FR-066.
- [x] CHK009 - Are the report's determinism and order defined? [Measurability: FR-018; data model, Order] **Pass
  (FR-018, data model):** Decisions sort by part number, candidates by id and evaluations by requirement id.
- [x] CHK010 - Is one occurrence resolver required, with a named outcome for a reference that doesn't resolve?
  [Consistency: FR-025; R5] **Pass (FR-025, R5):** Selection and impact share a resolver over spec 006's
  inventory, and an unresolved reference gives a named finding.

## Change impact

- [x] CHK011 - Does impact reuse one fingerprint set? [Consistency: FR-019] **Pass (FR-019, R6):** It reuses spec
  007's domain fingerprints and defines no second set.
- [x] CHK012 - Are stale evidence, unrecorded evidence and carry-forward candidates distinguished? [Clarity:
  FR-020, FR-021] **Pass (FR-020, FR-021):** Each stale entry lists its domains, evidence with no dependency
  metadata is `unrecorded`, and unchanged evidence is a candidate only, never accepted.
- [x] CHK013 - Is the selection comparison defined when a side has no digest? [Edge case: FR-022] **Pass (FR-022;
  data model, `selection`):** It reads "not compared", never unchanged.
- [x] CHK014 - Does the change set cover a removed subject? [Coverage: FR-020, FR-027; data model, `status`]
  **Gap:** The change set has changed subjects and additions, but a deleted part, interface or requirement has no
  defined place, and `status` counts only domains, additions and the selection. **Fixed by analyze:** FR-057 (removals).
- [x] CHK015 - Are the impact result's order and its cut defined, as FR-018 and FR-052 do for the report and the
  verdict? [Consistency: FR-041; data model, `truncated`] **Gap:** No order is set for the impact lists, so which
  entries survive a cut at `impact.max_entries` is undefined. **Fixed by analyze:** FR-056.
- [x] CHK016 - Is the proposed recheck threshold defined for its edge cases? [Edge case: FR-026; R7] **Gap:** The
  spec doesn't cover a record with no recorded `recheck_from`, a change whose stage is later than `flow.stage`
  (an orientation change at `layout` maps to `detail`) or an addition (US4 scenario 4). **Fixed by analyze:** FR-058.
- [x] CHK017 - Are the affected parts after design freeze defined? [Clarity: FR-028; R9] **Pass (FR-028, R9):**
  They are the changed parts and every part that a joint, an interface or an assembly step links to one of them,
  closed transitively over the inventory.
- [x] CHK018 - Is the scope of a guideline set's edit defined for each part? [Completeness: FR-029; US5] **Pass
  (FR-029):** Only parts whose profile and material the set applies to change. A part with no material, a missing
  material or an unknown component material takes every set of its profile.
- [x] CHK019 - Is the impact of a refused project guideline file defined? [Edge case: Edge Cases] **Gap:** The edge
  case says the loaded record carries the problem, but no FR says whether impact reports it as a finding or
  whether the parts of that set go stale. **Fixed by analyze:** FR-059.
- [x] CHK020 - Are the ledger, record-derived obligations and a broken inventory kept out of false staleness?
  [Coverage: FR-024, FR-031] **Pass (FR-024, FR-031):** The ledger is never a dependency, derived obligations are
  recomputed, and a broken inventory gives a named problem, never an empty result.

## Recheck

- [x] CHK021 - Is the stamp bound to the transition, with a test that rules out a date? [Measurability: FR-032,
  FR-047; US6 scenario 1] **Pass (FR-032, FR-047):** A stamp made at 23:59 verifies at 00:01 against the unchanged
  staged tree, and a stamp is refused until the decision and the advance are staged.
- [x] CHK022 - Are "a due unknown check" and "a partial changed-only check" defined? [Clarity: FR-033] **Gap:**
  Neither term is defined in this spec or in spec 007. **Fixed by analyze:** FR-062.
- [x] CHK023 - Is "two stages behind `flow.stage`" exact? [Clarity: FR-034; US6 scenario 5] **Gap:** The FR
  doesn't say whether it means two or more, or whether a stamp one stage behind passes. **Fixed by analyze:** FR-063.
- [x] CHK024 - Is the baseline that a raised threshold is judged against named? [Clarity: FR-036; Edge Cases]
  **Gap:** "MUST NOT move later" doesn't say later than what: HEAD's `recheck_from`, the stamp's stage or the
  index's value. **Fixed by analyze:** FR-063.
- [x] CHK025 - Does a stale stamp's finding list what changed, with a defined cut? [Completeness: FR-038, FR-048,
  FR-052] **Pass (FR-038, FR-048, FR-052):** It lists each added, edited and deleted path, keeps the first paths
  in sorted order and counts the rest.

## Ported cases

- [x] CHK026 - Can SC-003 be checked for every oracle file? [Measurability: SC-003; R16] **Pass (SC-003, R16):**
  Each file has a case count and a block, and each case not ported is listed with its reason.
- [x] CHK027 - Does each register entry that this spec closes have its acceptance test in SC-004? [Consistency:
  SC-004; US1; R16] **Gap:** US1, the plan's Summary and R16 close IR-083 in B3, but SC-004 lists eight entries
  without it. **Fixed by analyze:** SC-004 (IR-083 added).

## Notes

The task beads are under the implement step (`bd query 'spec_id="013-selection-change-impact"'`). Analyze
applies the fixes for the unchecked items.
