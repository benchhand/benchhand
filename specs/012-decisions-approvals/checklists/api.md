<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# API and contract checklist: Decisions and approvals

**Purpose**: Review the transition request, the `record/decision` and `flow/flow` deltas, the refusal findings and
the tool surface before analyze.

**Created**: 2026-12-10

**Feature**: [Specification](../spec.md) and [plan](../plan.md)

`[x]` means the item passes and cites the FR that covers it. An unchecked item fails, with its gap in one line for
analyze to fix. Neither mark says whether the feature works.

## Completeness and clarity

- [x] CHK001 - Does the spec define `TransitionRequest`'s fields, what each one means and how `GateDecisionRequest`
  is removed? [Completeness: FR-001, FR-004; plan D2] **Pass (FR-001, FR-004, D2):** FR-001 defines all four fields and
  makes the removal a breaking change. `versioning.md` announces it at the next minor of the provisional `0.x`. FR-004
  excludes an interval field. D2 lists every user of the old request.
- [x] CHK002 - Is it stated when the request needs `to`, and how the request picks one of two edges through one
  gate? [Clarity: FR-001, FR-017; US1 scenario 6] **Pass after analyze 2026-12-10 (FR-062).** Gap was: No FR says when `to` is required or what an absent `to`
  means. The data model's "absent for a step on the current gate" is not in the spec.
- [x] CHK003 - Does the request contract state its full set of channel values? [Completeness: FR-002, FR-009]
  **Pass after analyze 2026-12-10 (FR-002, FR-062).** Gap was: FR-002 refuses only `form`. No FR says whether a request with channel `auto` is refused, though the data
  model allows only `chat` or `app`.
- [x] CHK004 - Does the spec name every field it adds? [Clarity: FR-018, FR-053] **Pass after analyze 2026-12-10 (FR-018, FR-053).** Gap was: FR-018 says the plan picks
  the names of the chosen options and the carry-forward disposition, but the plan defers them to B1. Neither document
  lists the values the disposition can take. FR-053's trace has no field name (task `bhn-tac25` calls it
  `migrated_gate`).
- [x] CHK005 - Does the spec define what `reapproval_scope` reads and what it returns? [Completeness: FR-030; research
  R6] **Pass after analyze 2026-12-10 (FR-067).** Gap was: FR-030 says only that the expression "selects the approved items a change affects". The activation
  model that lead ruling 002-M11 assigns to B1 (task `bhn-8pg19`) is in no FR.
- [x] CHK006 - Are the finding codes of the new refusals named? [Measurability: FR-044] **Pass after analyze 2026-12-10 (FR-072).** Gap was: FR-044 requires a
  stable code on every refusal but names none of the new ones. Examples are channel `form`, an undeclared transition,
  a stale fast check, an unconfirmed item and an added trace, so a test can't pin them.

## Consistency

- [x] CHK007 - Are the contract bumps stated per file, and do they agree with SC-009 and the sequencing rule?
  [Consistency: FR-001, FR-015, FR-057 to FR-059; SC-009; plan Contract deltas] **Pass (FR-001, FR-057 to FR-059,
  SC-009, plan sequencing):** `record/decision` takes one minor bump in B1. `flow/flow` takes one bump under the
  pre-release rule, which carries the removal, the empty scope, the four new kinds and `removed`. The plan orders the
  bumps against specs 001 and 005.
- [x] CHK008 - Do the data model and the plan list the same new `gate_decision` fields? [Consistency: FR-059;
  data-model Gate decision] **Pass after analyze 2026-12-10 (FR-059, data-model Gate decision).** Gap was: The data model's gate-decision table leaves out `removes`. It appears only under
  Approval scope, while the plan's Contract deltas list it on `gate_decision`.
- [x] CHK009 - Is the `void` approval rule the same in the record contract, the writer and validate? [Consistency:
  FR-010, FR-047; Clarifications Q2] **Pass (FR-010, FR-047, R9):** The contract allows the approval. The writer fills
  it on a VOID the user named and leaves it out on the engine's own VOIDs. Validate reports a `void` approved through
  `auto`.
- [x] CHK010 - Do FR-015, FR-016, FR-017, FR-054 and SC-003 give one rule for a gate decision without a transition?
  [Consistency: FR-015 to FR-017, FR-054; SC-003] **Pass (FR-054, FR-063, SC-003):** Only the edgeless release gate
  may leave out `transition` on a new write, and the writer refuses that omission on any other gate. A stored legacy
  decision in the 2.0.0 shape without a transition loads with validate's warning `decision.transition_missing` and
  never authorises an edge. SC-003 exempts the release decision from the count. Superseded by FR-063 (bead
  `bhn-px53.speckit.analyze`, review r1 of PR #330). History: "Only the edgeless release gate may leave out
  `transition`. The writer refuses that omission on any other gate, validate reports it, and SC-003 exempts the
  release decision from the count."
- [x] CHK011 - Is the `form` asymmetry stated: refused in a request, still accepted in a stored record?
  [Clarity: FR-002] **Pass (FR-002):** The request refuses `form`. The record contract still accepts it for existing
  records.

## Scenario coverage and boundaries

- [x] CHK012 - Is the tool surface bounded: no MCP tool and no CLI command of this spec's own, and a named owner for
  each deferred tool? [Coverage: FR-003, FR-043, FR-050; A-8, A-9] **Pass (FR-043, FR-050):** `flow.transition` is
  spec 001's tool behind a spec 011 descriptor. FR-013's update is a library service. `record.write_decision` is
  bead `bhn-qnui`'s, in Phase 3. FR-003 keeps the two old tools dropped.
- [x] CHK013 - Are the gate decision's typed citations defined, along with what validate checks on each one?
  [Completeness: FR-011, FR-051; plan D3] **Pass (FR-051):** `relaxation` and `accepts_intervals` are decision ids that
  the engine fills. Validate reports a citation that names no decision, a decision that doesn't approve, or, for
  `accepts_intervals`, a decision on another version.
- [x] CHK014 - Is the boundary with spec 005's `manifest_sha256` stated so the two contract changes don't collide?
  [Dependency: FR-027; plan sequencing] **Pass (FR-027, plan):** Spec 005 owns the field, and this spec leaves room
  for it. The plan puts the two changes in different `$defs` entries.
- [x] CHK015 - Are the provisional marks on `ApprovalScope` and `ApprovedItemState` given an exit rule?
  [Completeness: plan Contract deltas; data-model] **Pass (plan, data-model):** They leave `x-status: provisional`
  only when the owner decides, after B7 merges.

## Notes

Analyze reads the open items: CHK002 to CHK006 and CHK008. Analyze fixed each of them on 2026-12-10 (`analyze.md`).
