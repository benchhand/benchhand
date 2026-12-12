<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# API and contract checklist: Selection, change impact and re-checks

**Purpose**: Review the tool surface, the payload contracts and the cross-spec interfaces before analyze.

**Created**: 2026-12-10

**Feature**: [Specification](../spec.md), [plan](../plan.md) and [data model](../data-model.md)

`[x]` means the item passes and cites what covers it. An unchecked item fails and names its gap, which analyze
fixes. Neither mark says whether the feature works.

## Completeness and clarity

- [x] CHK001 - Are each tool's kind, stage-gate class, phase and descriptor source stated? [Completeness: FR-039;
  plan B7] **Pass (FR-039, R12):** Three read tools and one write tool, each with class `none`, declared as spec
  011 descriptors in Phase 2 and bound in Phase 3. All four are `sync`, and FR-040 gives the job path.
- [x] CHK002 - Does each tool have a defined argument shape? [Completeness: data model, Tool arguments] **Pass
  (data model, Tool arguments):** `selection.assess` and `recheck.stamp` take none, `flow.impact` takes
  `since_version`, and `recheck.verify` takes `committed`, default false (FR-035).
- [x] CHK003 - Does each tool have a defined result payload? [Gap: FR-039; plan, Contracts; data model] **Gap:**
  The data model names payloads for `selection.assess`, `flow.impact` and `recheck.verify`, and none for
  `recheck.stamp`. **Fixed by analyze:** FR-064 (`recheck.stamp` returns the written stamp).
- [x] CHK004 - Is `flow.impact` specified for a project with no sealed version, or for a `since_version` that names
  no version? [Edge case: FR-019; US3; data model, Tool arguments] **Gap:** The tool takes only a sealed version,
  and neither case has an outcome. **Fixed by analyze:** FR-064 (`impact.version_unknown`).
- [x] CHK005 - Does the spec name every finding code the services give, with its severity? [Completeness: FR-005,
  FR-033, FR-034, FR-037, FR-047, FR-049] **Gap:** The spec names four codes and the plan names
  `recheck.git_unavailable`. Only FR-005 gives a severity, and the refusals of FR-033 and FR-034 and the
  malformed inputs of FR-037 have no code. **Fixed by analyze:** FR-065, FR-005.
- [x] CHK006 - Does the spec say what "exit 1" means for a service whose result is spec 008's envelope? [Clarity:
  FR-037, FR-042; data model, Recheck verdict] **Gap:** The verdict has `status: fail` and no exit code, and the
  spec defines no command line. **Fixed by analyze:** FR-037, FR-064.
- [x] CHK007 - Is `report_sha256` defined so that `selection.assess` and the confirmation compute the same value?
  [Clarity: FR-050] **Pass (FR-050, data model):** It is `fingerprints.digest` of the payload with the field left
  out, attached after hashing.
- [x] CHK008 - Is the selection-currency fact defined for each state, with a guard that keeps a missing fact from
  passing `layout_freeze`? [Clarity: FR-044; US1 scenario 5] **Pass (FR-044, data model):** It is true when the
  digests match, false when they differ and absent when no assessment is recorded. `layout_freeze` requires it
  under `has()`.

## Consistency

- [x] CHK009 - Are the changes to contracts other specs own listed with their owner and version step?
  [Consistency: plan, Contracts] **Pass (plan, Contracts; data model):** `SelectionFacts.current`,
  `FlowStage.recheck_domains`, the `impact` table and the decision's transition each name their owner and step.
- [x] CHK010 - Is one term used for a comparison that finds no change? [Consistency: US3 scenario 4; FR-020; data
  model, Change impact] **Gap:** US3 says "no impact", and the payload's `status` is `unchanged` or `impact`. **Fixed by analyze:** FR-057 (`unchanged`).
- [x] CHK011 - Do the spec and plan agree that this spec declares descriptors only? [Consistency: FR-039; plan,
  Constitution Check I] **Pass (FR-039):** Both leave validation, policy, audit, provenance, caching and
  telemetry to spec 011's chain.
- [x] CHK012 - Are the new contracts' first version and bump rule stated? [Consistency: plan, Contracts] **Pass
  (plan, Contracts; data model):** Each starts at `0.1.0` and stays 0.x, and a break bumps the minor version
  (ADR-0026 cut 13).

## Cross-spec interfaces

- [x] CHK013 - Is each cross-spec interface named with its direction? [Completeness: plan, Cross-spec interfaces;
  spec, Assumptions] **Pass (plan, Cross-spec interfaces):** The table names each interface and its producer for
  specs 001, 003, 006, 007, 008, 009 and 011, and list item 16.
- [x] CHK014 - Is the change set's subject key spelled so that list item 16's affected-items rule can match it to an
  approved item? [Clarity: FR-027; R8; data model, `changed`] **Gap:** R8 lists the subject kinds (PN, interface,
  operation, requirement), but no key format says how a kind and an id combine. **Fixed by analyze:** FR-057 (`fingerprints.subject_key`).
- [x] CHK015 - Is the boundary with the approvals spec stated on both sides? [Consistency: FR-027; Clarifications
  Q4] **Pass (FR-027, Assumptions):** This spec gives the change set and never evaluates the affected-items rule,
  the item fingerprints or `changed_since_approval`. List item 16's own Q4 agrees.
- [x] CHK016 - Are the form and the single writer of the proposed recheck threshold defined? [Clarity: FR-026,
  FR-043] **Pass (FR-026, FR-043; data model):** `proposed_recheck_from` is an optional stage. Spec 001's engine
  applies it at the next transition, lowering only, with a decision record.

## Acceptance criteria

- [x] CHK017 - Can the tool surface be checked by an objective test? [Measurability: SC-001; plan B7] **Pass
  (SC-001, plan B7):** A contract test validates each example, the catalogue check compares the registry with the
  catalogue, and `git grep 'STUB(bhn-58gb)'` must return nothing.

## Notes

The task beads are under the implement step (`bd query 'spec_id="013-selection-change-impact"'`). Analyze
applies the fixes for the unchecked items.
