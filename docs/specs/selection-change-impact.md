---
spec: selection-change-impact
title: Selection, change impact and re-checks
status: in-progress
capabilities:
  - selection-assessment
  - change-impact
  - design-recheck
questions: []
rules:
  - RULE-08
  - RULE-34
  - RULE-35
issues:
  closes:
    - id: IR-065
      block: SI-2
      test: test_one_shops_approval_is_not_credited_to_another_shop
    - id: IR-066
      block: SI-2
      test: test_a_proposed_catalogue_candidate_is_judged_on_its_own_evidence_and_not_reported_missing
    - id: IR-067
      block: SI-2
      test: test_a_printed_see_through_window_is_not_failed_and_a_translucent_diffuser_has_no_result
    - id: IR-068
      block: SI-2
      test: test_a_requirement_on_an_occurrence_keeps_its_requirement
    - id: IR-069
      block: SI-2
      test: test_authored_passes_do_not_override_computed_failures_or_weaker_criteria
    - id: IR-070
      block: SI-2
      test: test_a_requirement_covered_only_by_a_rejected_alternative_is_open
    - id: IR-075
      block: SI-8
      test: 'pending, no test yet: test_a_polymer_housing_with_metal_pins_is_judged_per_component'
    - id: IR-077
      block: SI-3
      test: 'pending, no test yet: test_an_empty_project_goes_from_intent_to_layout_with_no_placeholder_selection_record_or_digest'
    - id: IR-080
      block: SI-2
      test: test_a_value_of_the_wrong_shape_gives_one_schema_finding_and_no_report
    - id: IR-087
      block: SI-6
      test: test_a_stamp_made_before_midnight_verifies_after_it
  defers:
    - id: IR-048
      to: flow-engine
      reason: >-
        Which obligations a service class takes out of scope at a gate is the flow engine's gate obligations (FE-5).
        The selection and the impact services only read it.
    - id: IR-061
      to: gate-policy
      reason: Which gates close without the user is gate policy (FE-9). The recheck stamp binds to the gate it approves.
    - id: IR-073
      to: units-model
      reason: The unit vocabulary and the pressure load are the quantity contract's. Selection reads quantities as given.
    - id: IR-083
      to: flow-engine
      reason: >-
        Its acceptance test is the flow end to end, which FE-13 runs. SI-3 gives it the refresh that replaces the
        stub of bead bhn-58gb.
blocks:
  - id: SI-1
    title: The selection digest and the currency fact
    size: S
    requirements: [REQ-1, REQ-2]
    depends_on: []
  - id: SI-2
    title: The selection assessment and the occurrence resolver
    size: L
    requirements: [REQ-3, REQ-4, REQ-5, REQ-6, REQ-7, REQ-8]
    depends_on: [SI-1]
  - id: SI-3
    title: The refresh and the confirmation
    size: M
    requirements: [REQ-9, REQ-10]
    depends_on: [SI-2]
  - id: SI-4
    title: Change impact over two record states
    size: L
    requirements: [REQ-11, REQ-12, REQ-13, REQ-14]
    depends_on: [SI-1, capability:version-snapshots]
  - id: SI-5
    title: What a change reopens
    size: M
    requirements: [REQ-15, REQ-16, REQ-17]
    depends_on: [SI-4]
  - id: SI-6
    title: The recheck stamp and verify
    size: L
    requirements: [REQ-18, REQ-19, REQ-20]
    depends_on: [SI-4, AP-2]
  - id: SI-7
    title: The tool descriptors and payload contracts
    size: S
    requirements: [REQ-21]
    depends_on: [SI-2, SI-4, SI-6]
  - id: SI-8
    title: A multi-material part judged per component (needs owner approval of REQ-22 before it starts)
    size: M
    requirements: [REQ-22]
    depends_on: [SI-2]
---

# Selection, change impact and re-checks

Baseline: pointers checked against `main` at `ae8a2079`. The long form is the Spec Kit spec in `specs/013-selection-change-impact/` (spec, plan, data model, research and tasks). This page is the index entry: it holds the requirements, the blocks and the register entries, and the Spec Kit files keep the full text of each FR.

## Capabilities

- [`selection-assessment`](../architecture/capabilities.md#selection-assessment): compare each part's material, process and architecture candidates against the use case and the requirements, and say which may be the final choice. Tool: `selection.assess` (`contracts/selection/assess.tsp#selectionAssessTool`). Contracts: `record/selection-assessment`, `record/manufacturing-selection`.
- [`change-impact`](../architecture/capabilities.md#change-impact): compare two states of the record over its dependency domains, so the right obligations and evidence go stale and the approvals spec can reopen the right items. Tool: `flow.impact` (`contracts/flow/impact.tsp#flowImpactTool`). Contract: `record/change-impact`.
- [`design-recheck`](../architecture/capabilities.md#design-recheck): bind the evidence packet of a staged record to the gate transition it was checked at, and verify that binding before a commit. Tools: `recheck.stamp` (`contracts/recheck/stamp.tsp#recheckStampTool`) and `recheck.verify` (`contracts/recheck/verify.tsp#recheckVerifyTool`). Contract: `record/recheck-stamp`. `recheck.diff` is dropped, because the prototype's `stamp.py` has no diff mode.

## Problem and users

A design record changes all the time, and three questions follow each change (`specs/013-selection-change-impact/spec.md#feature-specification-selection-change-impact-and-re-checks`). Is the material, process and architecture choice still sound? What does the change affect? Was the staged design rechecked before it was committed? In the prototype the agent wrote the selection digest by hand, and a new project needed a placeholder digest before its first valid run (IR-077). Selection matched results on too little identity and counted a rejected alternative's evidence (IR-065, IR-070). Recheck stamps compared dates (IR-087).

- **The user** chooses the material and process, approves gates, and confirms a reopened selection in chat.
- **The agent** calls the assessment, impact and recheck services and follows their findings.
- **The flow engine** calls the selection refresh at each stage advance, reads the currency fact at `layout_freeze`, and applies the recheck threshold that impact proposes.
- **The approvals spec** reads the change set to find the approved items a change touched.

## Requirements

Each requirement below condenses the FRs of the Spec Kit spec that its source line names. The FR text there is the long form.

- **REQ-1.** The selection digest is the SHA-256, through spec 007's `fingerprints.digest`, of the record inputs the assessment rules read (`DIGEST_SCOPE`). A part's colour and the confirmation of the choice are not inputs, and a material profile is. Metadata that only displays the recorded choice stays out by name. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-001, FR-053, FR-067), IR-077.
- **REQ-2.** The currency fact `current` is true when the recorded assessment's digest equals the digest of the current inputs, and false when it doesn't. It is absent when no assessment is recorded or the current digest can't be computed, and an absent fact fails `layout_freeze` closed. A recorded digest that differs gives `selection.assessment_stale`, severity error. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-044, FR-069, FR-074), `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-005).
- **REQ-3.** The assessment is read-only and deterministic for the same record, and it reads the typed, validated record. A value of the wrong shape, such as a list in `recommendation.primary`, is a schema finding and never a crash. `report_sha256` is the digest of the report without that field. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-006, FR-014, FR-018, FR-050), IR-080.
- **REQ-4.** For each decision, every candidate's result per hard constraint and requirement is pass, fail, unknown or not applicable, with the reason for each unknown, and candidates for different parts are separate decisions. An unassessed or incomplete use case allows only a conditional recommendation, and each missing fact that could change the choice or safety names its question. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-007, FR-008, FR-066).
- **REQ-5.** A candidate is a final primary only when no mandatory requirement fails or is unknown. A score never compensates a mandatory failure, and a conditional candidate is never final. A recorded final choice of an eliminated candidate gives `selection.choice_eliminated`. Source: RULE-34, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-009, FR-054).
- **REQ-6.** A result or approval matches a candidate on its full identity: provider, operation, capability, thickness, dimension state and test conditions, and an unknown stock coating stays unknown. A proposed candidate with no part record is judged on its own declared evidence. Only a see-through optical requirement rules out an additive route. Coverage counts only the chosen alternative's evidence. Source: IR-065, IR-066, IR-067, IR-070, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-010 to FR-013).
- **REQ-7.** Typical values and family guidance never pass a production requirement, a value measured at another temperature never passes at the operating temperature, and an authored pass never overrides a computed failure, a computed unknown or a stricter criterion. Bounds follow the criterion: a strict limit fails the limit itself, and an interval that straddles it is unknown. When no candidate is feasible, the assessment names the route families not yet considered, from one closed list. Source: IR-069, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-015 to FR-017, FR-066).
- **REQ-8.** An occurrence reference resolves to its part in one resolver that selection and impact both read, through spec 006's assembly inventory, so no requirement or fingerprint is dropped. A reference that resolves to no occurrence gives one `selection.occurrence_unresolved` finding that names it. Source: IR-068, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-025).
- **REQ-9.** The flow engine calls the refresh at each stage advance. The refresh compares the recorded digest with the digest of the current inputs, and writes nothing when they match. Only when the inputs changed does it re-run the assessment on the current record and record it with the digest of the inputs it read, with no placeholder record or digest. A confirmed choice whose inputs changed is reported reopened and is never restamped. The refresh writes through the record store under the project lock, runs after the advance is committed, and gives `absent` with no write when there is no `manufacturing/selection.yaml`. A refused refresh writes nothing. Source: IR-077, IR-083, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-002 to FR-004, FR-055, FR-069).
- **REQ-10.** A reopened selection is confirmed by a design decision the user makes in chat after reviewing a fresh report. The confirmation takes the digest of that report, re-runs the assessment under the project lock, and refuses with `selection.confirm_stale` or `selection.confirm_ineligible` when the digest differs or the chosen candidate isn't `final` in a non-conditional recommendation. The decision and the selection write publish together or not at all. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-046, FR-049, FR-051, FR-054, FR-068).
- **REQ-11.** Change impact compares two states of the record, the current one against a sealed version or an earlier state, over the domain fingerprints of spec 007's evidence assessment, and defines no second set. It lists, per subject, the changed domains, each stale obligation and stale evidence entry with the domains that made it stale, and evidence with no dependency metadata as stale `unrecorded`. An opt-in domain stales only the check families that declare it. Obligations derived from the record are recomputed, never stale. A broken assembly inventory gives a named problem. Source: ADR-0019, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-019, FR-020, FR-023, FR-024, FR-031).
- **REQ-12.** Evidence whose inputs did not change is a carry-forward candidate only, and impact never accepts a carry-forward. The result says whether the selection inputs changed by `input_digest()` of each side's own inputs, and reports "not compared" when a side has no selection record. Source: IR-053, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-021, FR-022).
- **REQ-13.** A guideline set's edit changes the `source` fingerprint of only the parts whose capability profile and material the set applies to. A part with no material, a missing material or an unknown component material takes every set of its profile, and a set without a material scope applies to every part on its profile. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-029).
- **REQ-14.** Impact is read-only. It computes every list from the whole comparison before any cut, and cuts only the `flow.impact` payload, each list sorted by its key at `IMPACT_MAX_ENTRIES`, with `truncated` naming each cut list. A reader treats a non-empty `truncated` as incomplete, never as proof that an omitted item is unaffected. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-030), `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-056).
- **REQ-15.** Impact proposes the earliest stage whose checks must run again, never later than the recorded `recheck_from`, from each stage's `recheck_domains`. It writes neither `recheck_from` nor `flow.stage`, and the flow engine applies a lowered threshold at the next transition with a decision record. Source: ADR-0019, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-026, FR-043, FR-058).
- **REQ-16.** Impact gives the change set that the approvals spec's affected-items rule reads: the changed subjects and domains, each new subject as an addition and each subject only on the earlier side as a removal. It never evaluates that rule or computes `changed_since_approval`. After design freeze it names the changed parts and every part that depends on them. `unchanged` means both sides were read in full and nothing changed. Source: ADR-0019, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-027, FR-028, FR-057).
- **REQ-17.** When a project guideline file is refused or a selection side can't be read, impact reports `status: incomplete`, lists each unread input with the subjects it might affect, and opens a `recheck` window of stages that a gate treats as not passed. It invents no domain change, and `incomplete` never proves a listed subject unaffected. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-059, FR-070, FR-076).
- **REQ-18.** A recheck stamp binds the evidence packet of the staged record to the gate transition that approved its stage, as the decision record states it, and never to a date. It is refused until the approving decision and the advance are both staged, and when the packet has a due unknown check, a partial changed-only check, a blocking result, or belongs to another record or stage. The packet is the evidence assessment of the staged blobs, never the working tree. Source: RULE-35, IR-087, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-032, FR-033, FR-047, FR-062, FR-071).
- **REQ-19.** The stamp is tool state at `.benchhand/recheck.json`, replaced atomically under the project lock, with a manifest that maps each record file of one Git snapshot to its `blob` id and `sha256`. Stamp and verify read one snapshot by object id, and verify compares `blob` values only. Verify refuses a missing stamp at or after the recheck threshold, a stale stamp, a stamp below `recheck_from` or two stages behind `flow.stage`, a raised threshold, and a stray untracked file in staged mode, and a stale finding lists the changed paths. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-034 to FR-036, FR-038, FR-045, FR-048, FR-060, FR-063, FR-079).
- **REQ-20.** Malformed stamp, decision or gate input gives one named finding in an envelope with `status: error`, on every path, and a moved HEAD, an unborn HEAD in committed mode, a read limit or a missing Git each give their own named result. Every work bound is a fixed constant with one definition and no setting. A bound or the deadline ends the Git child and gives `recheck.read_limit`, with no manifest, verdict or stamp. Source: RULE-08, IR-087, `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-037, FR-041, FR-061, FR-064, FR-072, FR-073, FR-077).
- **REQ-21.** `selection.assess`, `flow.impact` and `recheck.verify` are read tools, `recheck.stamp` is a write tool, each with stage-gate class `none`, declared as spec 011 descriptors and bound in Phase 3. Every result is spec 008's envelope and every finding its shape, with each tool's contract carrying a success example and a refusal or error example. This spec doesn't specify their validation, policy check, audit or caching. Source: `specs/013-selection-change-impact/spec.md#functional-requirements` (FR-039, FR-042, FR-064, FR-065).
- **REQ-22.** **Proposal.** A component of a part may name its own material profile. A component criterion reads it, and a part-level criterion holds only when every component passes. The spec's own text doesn't cover it. IR-075 joins to this capability through `selection.py`, and the register gives it to Phase 2. Source: IR-075.

## Interfaces

- **MCP tools**, Phase 3: `selection.assess`, `flow.impact`, `recheck.stamp` and `recheck.verify`. The descriptors and payload contracts are on `main` (SI-7). Services land in Phase 2 and the tools bind in Phase 3 with spec 011's chain.
- **CLI:** none. A command that calls a service maps its envelope through spec 009's exit table.
- **Contracts:**
  - new, on `main`: `record/selection-assessment`, `record/change-impact` and `record/recheck-stamp`, each provisional at 0.x;
  - new, on `main`: the descriptors `selection/assess`, `flow/impact`, `recheck/stamp` and `recheck/verify`;
  - read: `record/manufacturing-selection`, whose `assessment.input_sha256` holds the digest the refresh writes (no change);
  - read: `flow/activation`'s `SelectionFacts.current` and `flow/flow`'s `FlowStage.recheck_domains`, which spec 001 owns;
  - read: `record/decision`'s gate transition, which the stamp binds to (AP-2).
- **Provider methods:** none. Geometry is the digest of each part's `model.py`, as spec 007 reads it.
- **Code:** `benchhand_core.record.selection`, `benchhand_core.record.impact` and `benchhand_core.recheck` in `packages/benchhand-core`.

## Issue register

| Entry | Disposition | Block | Test |
|---|---|---|---|
| IR-065 | port-fix | SI-2 | `test_one_shops_approval_is_not_credited_to_another_shop` |
| IR-066 | port-fix | SI-2 | `test_a_proposed_catalogue_candidate_is_judged_on_its_own_evidence_and_not_reported_missing` |
| IR-067 | port-fix | SI-2 | `test_a_printed_see_through_window_is_not_failed_and_a_translucent_diffuser_has_no_result` |
| IR-068 | design-input | SI-2 | `test_a_requirement_on_an_occurrence_keeps_its_requirement` |
| IR-069 | port-fix | SI-2 | `test_authored_passes_do_not_override_computed_failures_or_weaker_criteria` |
| IR-070 | port-fix | SI-2 | `test_a_requirement_covered_only_by_a_rejected_alternative_is_open` |
| IR-075 | contract, pending | SI-8 | pending, no test yet: `test_a_polymer_housing_with_metal_pins_is_judged_per_component` |
| IR-077 | design-input, pending | SI-3 | pending, no test yet: `test_an_empty_project_goes_from_intent_to_layout_with_no_placeholder_selection_record_or_digest` |
| IR-080 | port-fix | SI-2 | `test_a_value_of_the_wrong_shape_gives_one_schema_finding_and_no_report` |
| IR-087 | port-fix | SI-6 | `test_a_stamp_made_before_midnight_verifies_after_it` |

IR-068's acceptance runs through every reader. SI-2 covers the selection side, and `test_an_interface_named_by_occurrence_keeps_the_fingerprint_of_its_part` in `tests/record/impact/test_compare.py` covers impact's. The process-check and drawing readers of the register entry are those capabilities' own. IR-077 stays pending until SI-3's refresh and its test land, so it isn't closed yet, and the validate half is RV-6's (REQ-6 of the [record validation spec](record-validation.md)).

| Entry | Deferred to | Why |
|---|---|---|
| IR-048 | `flow-engine` | Service-class scope at a gate is FE-5. |
| IR-061 | `gate-policy` | Which gates close without the user is FE-9. |
| IR-073 | `units-model` | The unit vocabulary is the quantity contract's. |
| IR-083 | `flow-engine` | Its test is the flow end to end (FE-13), which calls SI-3's refresh in place of the stub. |

IR-075 isn't in the Spec Kit spec's register list. No capability owns it, so SI-8 would close it as a proposal, and it stays pending until the owner approves REQ-22 and SI-8's test lands. The [flow engine spec](flow-engine.md) now defers IR-173, the use-case questions, to `evidence-assessment` in place of this spec's capability: this spec builds no question rules, and spec 007's `record/evidence/use_case.py` holds the use-case assessment.

## Prototype behaviour replaced

| Prototype | Inventory | Replaced by | Oracle tests |
|---|---|---|---|
| `selection.py` | `docs/architecture/prototype-inventory.md#cad-record` | the selection assessment, digest and refresh (SI-1 to SI-3, SI-8) | `reference/skills/cad-record/tests/test_selection.py#AssessmentBeforeFinalRecommendation` |
| `impact.py` | `docs/architecture/prototype-inventory.md#cad-record` | change impact and what it reopens (SI-4, SI-5) | `reference/skills/cad-record/tests/test_impact.py#Fingerprints`, `reference/skills/cad-record/tests/test_guideline_staleness.py#Staleness`, `reference/skills/cad-record/tests/test_guideline_material_staleness.py#MaterialStaleness` |
| `stamp.py` | `docs/architecture/prototype-inventory.md#cad-recheck` | the recheck stamp and verify (SI-6) | `reference/skills/cad-recheck/tests/test_recheck.py#RecheckHookTests` |

The prototype's `verify-project` fixture is rebuilt as synthetic fixtures under the test folders, and the prototype's tracked stamp isn't kept: the stamp is tool state under `.benchhand/`. Success criterion SC-003 of the Spec Kit spec counts the ported cases: 37 selection, 61 impact, 28 guideline staleness and 61 recheck cases, or each one not ported with its reason.

## Non-goals

- Writing `changed_since_approval`, re-approving, the affected-items rule and the gate packet's changed section: the [approvals spec](approvals.md). SI-5 gives it the change set.
- The flow engine's call of the refresh, the `current` field of `SelectionFacts` and the `layout_freeze` requirement: the [flow engine spec](flow-engine.md). SI-1 and SI-3 produce what it reads.
- The design-decision tool that calls the confirmation (bead `bhn-qnui`, the typed record operations). SI-3 tests the confirmation directly.
- Accepting a carry-forward, which is a decision (bead `bhn-ntv`), and its use at release, Phase 4 (IR-053).
- Feature-reference resolution against a built model (IR-041) and per-check-scope result storage (IR-121), both Phase 4.
- Installing a git hook that calls verify, and a `recheck.diff` tool.
- A hazards domain: ADR-0022's contract lands after Phase 4.

## Open questions

None. The catalogue's open question `no-phase` is resolved for `design-recheck` by this spec's clarification of 2026-12-03 (the services land in Phase 2, the tools bind in Phase 3), and it stays open for the middleware chain and the other capabilities that it names.

## Blocks

Blocks SI-1 to SI-7 are B1 to B7 of the Spec Kit plan. On `main` at the baseline, SI-1, SI-2 and SI-4 to SI-7 are merged, and SI-3 (the refresh and the confirmation) is not built: `record/selection/` has no refresh module, so the selection-digest hook of spec 001's end-to-end test (bead `bhn-58gb`) has nothing to swap in. That is why the status is `in-progress`.

### SI-1: The selection digest and the currency fact

Size S. No dependencies.

**Scope.** `DIGEST_SCOPE`, `input_digest()` over it and the currency fact, with `selection.assessment_stale` (REQ-1, REQ-2). `benchhand_core.record.selection.digest` calls `fingerprints.digest` and keeps no copy of the canonical form.

**Acceptance.** The ported digest cases of `test_impact.py`, class `Selection`, and `test_a_recorded_assessment_goes_stale_when_its_inputs_change`, `test_a_colour_change_keeps_the_assessment_current` and `test_confirming_the_choice_is_no_selection_input` in `tests/record/selection/test_digest.py`. A test where changing only an occurrence binding makes the old assessment not current, and a test that each scope path has an edit that changes the digest.

### SI-2: The selection assessment and the occurrence resolver

Size L. After SI-1.

**Scope.** The typed-record reader, the shared occurrence resolver over spec 006's inventory, the rules of REQ-4 to REQ-7 (one module per rule group, under the ruff complexity limit) and the deterministic report, with the `record/selection-assessment` payload contract.

**Acceptance.** The 36 ported selection cases of `test_selection.py` (B1 owns the digest case) and the register tests of IR-065, IR-066, IR-067, IR-068, IR-069, IR-070 and IR-080 in the table above. A test that the record is byte-identical after the assessment, and one that the report is deterministic and sorted.

### SI-3: The refresh and the confirmation

Size M. After SI-2. Needs bead `bhn-zu8y` (the lock span of spec 001's write boundary covers `manufacturing/selection.yaml`).

**Scope.** `SelectionRefresh.plan()` and `apply()`, which give `unchanged`, `assessed`, `reopened` or `absent`, and write through the record store under the project lock. `confirm(decision, reviewed_sha256)`, which validates under the lock and publishes the decision and the selection write together. Bead `bhn-58gb` swaps spec 001's stub hook for this service. The call of `confirm()` from the design-decision tool stays `STUB(bhn-qnui)` until that task lands.

**Acceptance.** The IR-077 test, still pending, in the table above, which takes an empty synthetic project from `intent` to `layout` with no placeholder record or digest. Ported tests: `a_changed_selection_input_reopens_the_confirmed_choice`, `a_colour_change_keeps_a_confirmed_selection_current` and `confirming_the_choice_is_no_selection_input`. Confirmation tests: a stale reviewed digest, an ineligible candidate and a conditional recommendation each refuse and leave neither the decision nor the selection write behind, and `report_sha256` from `selection.assess` equals the one `confirm()` recomputes. A refused refresh leaves the record as it was.

### SI-4: Change impact over two record states

Size L. After SI-1. Needs `version-snapshots` for the sealed-version reader.

**Scope.** `compare(before, after)` over spec 007's subject fingerprints, the two sides (a sealed version or a record folder), the stale lists, the carry-forward candidates, the selection comparison, guideline staleness and the bounded `flow.impact` payload, with the `record/change-impact` contract. Until spec 003's snapshot reader lands, the sides read the legacy version folder through `read_snapshot`, and its swap is part of this block.

**Acceptance.** The 61 ported cases of `test_impact.py`, less those SI-3 and SI-5 own, and the 28 guideline cases, less those `tests/record/evidence/` already guards. A materials change since a built version reports the material domain, the stale creep obligation and a changed selection, and writes nothing. `test_two_equal_recorded_digests_over_different_inputs_report_the_selection_changed` and `test_without_digests_the_selection_is_not_compared` in `tests/record/impact/test_compare.py`.

### SI-5: What a change reopens

Size M. After SI-4. Waits on spec 001's contract task that adds `recheck_domains` to `FlowStage` and on its new profile revision that fills it in (spec 013 FR-074, FR-078; plan D1). No block of the [flow engine spec](flow-engine.md) owns either yet, and the checker has no capability to name, so until they land SI-5 reads `recheck_domains` from a test flow. The prototype-derived `flow.yaml` of FE-2 is not the prerequisite: it stays pinned and unchanged.

**Scope.** The proposed recheck threshold from each stage's `recheck_domains`, the change set with additions and removals, the `recheck` window of an incomplete comparison, and the affected parts after freeze. Impact writes neither `recheck_from` nor `flow.stage`.

**Acceptance.** The ported `a_reopened_stage_never_raises_the_recheck_threshold`, as `test_a_reopened_stage_never_raises_the_recheck_threshold` in `tests/record/impact/test_reopen.py`. New tests for the change set, a removed subject, the affected parts after freeze, and an unreadable selection side on each side (earlier, with a matching current digest, and current), where the gate over the window doesn't pass.

### SI-6: The recheck stamp and verify

Size L. After SI-4 and AP-2.

**Scope.** `recheck/git.py` reads one snapshot by object id, `stamp()` and `verify(mode)` follow REQ-18 to REQ-20, and the stamp binds the transition that AP-2 records. The `record/recheck-stamp` contract and the manifest of `blob` and `sha256` entries. The block also needs spec 003 to list `recheck.json` in FR-003 as tool state (requested on `bhn-zmoz`).

**Acceptance.** The IR-087 test in the table above, and the 61 ported cases of `test_recheck.py` with the `verify-project` fixture rebuilt. A test that `recheck.json` is listed as tool state in spec 003's list of `.benchhand/` places (B6: spec 003 FR-003, requested on `bhn-zmoz`). New tests: two successive stamps, where the second replaces the first whole. A stamp refused before the decision and the advance are both staged. An added, an edited and a deleted record file, each listed by verify. A SHA-1 and a SHA-256 repository (skipped when the installed Git can't make one). A branch switch during capture, a first commit in each mode, an unborn HEAD in committed mode and a broken ref.

### SI-7: The tool descriptors and payload contracts

Size S. After SI-2, SI-4 and SI-6.

**Scope.** The four descriptors as constants, with their arguments and payloads, and the catalogue edits that name each tool's input and payload contract.

**Acceptance.** `tests/test_spec013_tool_contracts.py` validates each tool's examples, a success and a refusal or error, against its bundled output schema, and the catalogue check compares the registry with the catalogue.

### SI-8: A multi-material part judged per component

Size M. After SI-2. A proposal: the owner approves REQ-22 before this block starts.

**Scope.** A component criterion reads the component's own `material_profile`, and a part-level criterion holds only when every component passes. A part with no component material profile is judged as before on its part-level material.

**Acceptance.** The IR-075 test, still pending, in the table above: a polymer housing with metal pins gives each component its own result, and a part-level criterion fails while one component fails.
