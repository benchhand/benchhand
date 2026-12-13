<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Decisions and approvals

**Branch**: `specs/012-decisions-approvals` | **Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/012-decisions-approvals/spec.md`, the owner's list item 16, which takes
up `docs/specs/decisions-approvals.md` (AP-1 to AP-9). The owner answered Q1 to Q5 on 2026-12-03 and signed off the clarified
spec at `e357c9d6` (Inbox `msg_01M8XKTVPYAFHZN3WFDVRAW7PM`).

## Summary

The engine writes every decision through one writer and records what each human approval covers. A change then
reopens only the changed items, and the next human gate confirms them. The plan builds it in this order:

1. **The contract feature (B1).** The transition request in `flow/flow` and one `record/decision` bump that carries
   every field this spec adds. Spec 001 blocks on this feature only (lead 001-Q1), and swaps its stub writer and its
   old request for it (001 tasks T012 and T015, stub bead `bhn-6en6`). It lands first and alone.
2. **The decision writer (B2, B3).** Numbering, the index, the request rules and the interval citation, then the
   update call: retitle, status change, rename and link rewrite. It renders through spec 001's `DecisionWriter`
   seam and writes inside spec 001's write boundary, which spec 001 extends for the index, the update and the retitle
   (D1, task `bhn-mol-g7o.7`). B2 and B3 block on that task.
3. **Undeclared transitions and the provisional step (B4, B5).** These run on spec 001's loader (FE-1) and
   interpreter (FE-4).
4. **Approval scopes and item states (B6, B7).** The per-item fingerprint, `ApprovedItemState`, `reapproval_scope`
   and the evidence-digest binding. The fingerprints of concept, envelope and joint wait on spec 007's new subjects.
5. **The unconfirmed-items service (B8).** It is the seam that spec 001's commitment staleness reads (Q4), so it
   lands as its own feature before the gate listing.
6. **Confirmation and migrated decisions (B9, B10).** The gate listing with diffs, re-approval, the freeze
   refusal, and the migrated gate approvals.
7. **The flow test (B11).** REQ-16 end to end, and the record-copy run.

It is all Phase 2 library work. `flow.transition` is spec 001's Phase 3 tool (B11 there), and the design-decision
tool is the typed record operations spec's (epic `bhn-32ac`, bead `bhn-qnui`).

The lead ruled on the plan's five decisions on 2026-12-03, each as recommended; see
[Rulings on the plan's decisions](#rulings-on-the-plans-decisions). The lead ruled D6 and D7 after review round 1.

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand-core/pyproject.toml`), and TypeSpec for the
contracts (`contracts/package.json`).

**Primary Dependencies**: `benchhand-contracts`, with its generated pydantic v2 models and its validator. The record
store (`record/store.py`), the evidence service (`record/evidence/`), and spec 001's flow loader, interpreter, write
boundary and `DecisionWriter` seam (`flow/boundary.py`, `flow/decisions.py`). It needs no new third-party
dependency.

**Storage**: the record only: `hw/decisions/DR-###-<slug>.md` and `hw/decisions/index.md`, written through spec
001's write boundary under the project lock (`.benchhand/lock`, 003 FR-069). Item states, the unconfirmed-items list and the gate listing are derived on
read and never stored (constitution VI).

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/record/` (writer, rules) and `tests/flow/` (item states, provisional
  step, confirmation);
- contract tests in `tests/` for both contracts, with one valid and one invalid example per new field;
- the REQ-16 flow test through the services (B11), which spec 001's FR-051 flow test extends;
- the record-copy run against a copy of a real record, outside the suite, reported in the phase document.

The prototype oracles are ported as named cases; see [Oracle cases](#oracle-cases). All test data is synthetic.

**Target Platform**: wherever the core runs. The work is pure Python.

**Project Type**: a library in the uv workspace, with generated contract outputs.

**Performance Goals**: computing the item states of a record with 200 approved items in under 1 s, excluding the
evidence service's own fingerprinting. This is an estimate, measured in B7. A write is bounded by spec 001's
boundary.

**Constraints**:

- ruff at zero, including `C901` at most 10 and `PLR0913` at 5;
- `just typecheck` clean;
- the work limits of ADR-0024: the writer reads decisions through the record store's bounded reads, and a link
  rewrite reads only the record documents the store reads, under the same limits;
- no file layout or shape outside `contracts/` (ADR-0017).

**Scale/Scope**: a project holds tens to a few hundred decisions (estimate). The numbering stops at DR-999 (FR-006).

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | No tool of its own (FR-043). `flow.transition` is spec 001's, and the design-decision tool is `bhn-qnui`'s. Every refusal carries `next_actions` (FR-044). |
| II. Contracts have one source | Pass | Every shape change is TypeSpec under `contracts/`, regenerated; there is no `specs/012-…/contracts/` folder. See [Contract deltas](#contract-deltas). |
| III. Every integration is a provider | Not applicable | No provider or kernel is touched. |
| IV. Flow is data, rules are CEL, gates guide | Pass | `reapproval_scope` is CEL in `flow.yaml`, compiled by spec 002's pipeline (FR-030). The engine guides and doesn't sign (FR-045). |
| V. Results are honest | Pass | A stale fast check refuses (FR-021). An item that can't be fingerprinted is `unreadable`, never approved, and refuses a fresh approval (FR-069; analyze 2026-12-10, which supersedes the citation of A-4 here). A refused write changes nothing (FR-007). |
| VI. Record is the truth | Pass | Decisions live in the record. Item states and the unconfirmed list are derived on read (B7, B8). The index is derived and overwritten (FR-008). |
| VII. STEP AP242 | Not applicable | No geometry. |
| VIII. Rewrite to the prototype's behaviour | Pass | The writer's oracle is `test_decision_records.py`, ported as named cases. `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | The writer tests read the files back from disk, and the REQ-16 flow test runs the real services. |
| X. Public by default | Pass | Synthetic fixtures only. New files carry SPDX headers. |
| Constraints | Pass | uv workspace, ruff limits, pyright, `just check` before merge. |

No principle fails. The two items that needed the owner, D1 (the write boundary) and D5 (finding migrated gate
approvals), are ruled; see the rulings below.

## Project Structure

### Documentation (this feature)

```text
specs/012-decisions-approvals/
├── spec.md
├── plan.md          # this file
├── research.md      # R1 to R9
├── data-model.md    # entities, contract deltas, item state
├── quickstart.md    # validation walkthrough
└── checklists/requirements.md
```

No `contracts/` folder: `contracts/` at the repository root is the only source of shapes (ADR-0017).

### Source code (repository root)

The plan names the homes; the tasks step fixes the files.

- `contracts/flow/flow.tsp` and `contracts/record/decision.tsp`: the deltas below.
- `packages/benchhand-core/src/benchhand_core/record/`: the decision writer and its update call, beside the record
  store, with the index renderer. The validate rules extend `record/rules/decisions.py`.
- `packages/benchhand-core/src/benchhand_core/flow/`: the provisional step, the item states, the unconfirmed-items
  service and the gate listing, beside spec 001's interpreter. The writer implements spec 001's `DecisionWriter`
  protocol (`flow/decisions.py`).
- Tests beside each, plus the contract tests in `tests/`.

## Contract deltas

Every delta is TypeSpec, regenerated with `just contracts`, and recorded by `just contracts-check`.

| File | Change | FR | Bump | Owner |
| --- | --- | --- | --- | --- |
| `contracts/flow/flow.tsp` | publish `TransitionRequest` `{to?, version?, decision?, approval?, listing_sha256?}` and remove `GateDecisionRequest` (D2); the request's approval channel is `chat` or `app` only; `decision` is `void` or spec 001's release marker `{gate: release, status: approved}` (review r2 of PR #330) | FR-001, FR-002, FR-004, FR-062, FR-065, FR-073 | breaking: the breaking check reports the removal, and `versioning.md` announces it under the pre-release rule; provisional `0.x`, so the next minor | this spec (AP-9) |
| `contracts/envelope/envelope.tsp` | the example names `flow.transition` | FR-003 | none (an example) | this spec |
| `contracts/record/decision.tsp` `gate_decision` | optional `transition {from, to}` | FR-015 | minor | this spec (AP-2) |
| same | optional `scope`, a `$ref` to `flow/flow`'s `ApprovalScope`, for a human-gate approval | FR-024 | minor | this spec (AP-5) |
| same | optional `evidence_sha256` | FR-032 | minor | this spec (AP-6) |
| same | optional `confirms`, the shape of `design_decision.confirms` | FR-046 | minor | this spec (AP-8) |
| same | an `approval` allowed on `void`; the user-named VOID fills it | FR-047 | minor (a widening; the check may report `unproven-change`, as for 1.1.0, `docs/contract/versioning.md:344`) | this spec |
| same | optional `relaxation` and `accepts_intervals` decision ids; the packet stays in `evidence` (D3) | FR-051 | minor | this spec |
| same, `design_decision` | optional `chosen_options` and `carry_forward {version, evidence}` (analyze 2026-12-10 named them) | FR-018 | minor | this spec (AP-3) |
| same | optional `policy` scope, the policy's sha256 before and after (D4) | FR-052 | minor | this spec |
| same | optional prototype gate-key trace `migrated_gate {from, to}`, written only by `record migrate` (D5); on `main` since bead `bhn-snsr`, so B1 reuses it | FR-053 | none here | this spec; `docs/contract/record-migration.md` documents it |
| same | optional `approval.manifest_sha256` beside the scope; on `main` in 2.0.0 | spec 005 FR-027 | none here | spec 005 (not this spec) |
| `contracts/flow/flow.tsp` `ApprovalScope` | `items` accepts an empty list (`@minItems(1)` dropped, `flow.tsp:314`), a loosening | FR-057 | minor | this spec |
| `contracts/flow/flow.tsp` `ApprovedItemKind`, `ApprovedItemState` | four more kinds, `requirement`, `verification`, `variant`, `scores` (D6). `removed` and `unreadable` statuses with no fingerprint (D7, FR-069). `decision`, the baseline, stays required, so a never-approved item is never an `ApprovedItemState` (FR-069). `ApprovedItem.reapproves`, the item's baseline decision (FR-066) | FR-058, FR-059, FR-069 | in B1's single bump | this spec |
| `contracts/flow/flow.tsp` `GateView` | new: `{gate, transition?, version, items, migrated_decisions, evidence_blockers, incomplete_scope, evidence_sha256?, listing_sha256}`. Each item is `{kind, id, status, baseline?, fingerprint?, diff, truncated}`, status `changed`, `added`, `removed` or `unreadable`; an `added` item validates only without `baseline`, any other only with it, and a `removed` or `unreadable` one has no `fingerprint`. `diff` is text under a per-item cap. Each `incomplete_scope` entry is `{kind, id, path?}`, a never-approved item that can't be fingerprinted (reviews r1 and r2 of PR #330) | FR-065, FR-069, FR-073 | in B1's single bump | this spec (B1) |
| `contracts/flow/transition.tsp` `TransitionPayload` (spec 001's, not yet on `main`) | optional `gate_view`, a `GateView`: the view a human-gate next action offers, and the fresh view of an `approval.view_stale` refusal. `common/finding` doesn't change (review r1 of PR #330) | FR-073 | with the file's first version, or its next provisional minor if it is published first | spec 001's B11, bead `bhn-mol-g7o.16` (review r2 of PR #330), which consumes B1's `GateView` |
| `contracts/flow/activation.tsp` | the `reapproval_scope` selector's activation model, `item` and `change` (lead ruling 002-M11, bead `bhn-8pg19`), `x-status: provisional` | FR-030, FR-067 | the next minor of `flow/activation` | this spec |
| `contracts/record/decision.tsp` `gate_decision` | optional `removes`, the `{kind, id}` of each confirmed removal (D7); the widened kinds reach `scope` through its `$ref` (D6) | FR-058, FR-059 | in B1's single minor | this spec |
| `contracts/flow/flow.tsp` `reapproval_scope` and the provisional marks | read; they leave `x-status: provisional` only when the owner decides, after B7 merges | FR-028 to FR-030 | none here | this spec reads them |

**Sequencing `record/decision`.** Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C7): `main` holds `record/decision`
2.0.0, with spec 001's `commits`, `accepts`, `confirms` and `migrated_gate` and spec 005's `manifest_sha256`, and
`flow/flow` 0.4.0. B1 takes the next minor of each from there. History: three specs change it: spec 001 (1.1.0 on
`main`: `commits`, `accepts`, `confirms` on design decisions), spec 005 (`manifest_sha256`, planned as 1.0.0 to
1.1.0, so it now takes a later minor) and this spec. The rules:

- This spec lands all of its `record/decision` fields in **one minor bump** in B1, one bump per file for the delta.
  That gives spec 001's swap tasks one version to wait on, and one place to rebase. `flow/flow` takes its own bump.
- **No contract PR opens until B1 is ready, and the lead is asked first.**
- Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, review r1 of PR #330): spec 001's and spec
  005's changes are on `main`, so B1 is sequenced against no open PR and carries no `STUB` marker. History: "Whichever
  of specs 001, 005 and 012 merges second takes the next minor and rebases its generated files. Until the parallel PR
  lands, the second carries a `STUB(<bead>)` marker on its version line and its swap bead, so the bump is fixed at
  merge and never promised ahead of it." and "The lead then sequences it against the open 001 and 005 contract
  PRs."
- Spec 005's `manifest_sha256` sits under `approval`, and this spec's scope is a sibling field, so the two changes
  touch different `$defs` entries and don't conflict in substance.

## Build order and phases

| Block | Phase | Needs | Lands | FRs | Beads |
| --- | --- | --- | --- | --- | --- |
| **B1. Contract feature** | 2 | none (D2 to D5 ruled); the lead is asked before its PR opens | the request, one `record/decision` minor bump, the selector's activation model, the envelope example, the contract tests | FR-001 to FR-004, FR-015, FR-018, FR-024 (field only), FR-032 (field only), FR-046, FR-047, FR-051 to FR-053 (fields), FR-054 (contract part), FR-057, FR-058 (the nine kinds), FR-059 (`removed` and `unreadable` with no fingerprint, `reapproves` and `removes`), FR-062 and FR-065 (request fields), FR-067 (the model), FR-062 (the release marker in `decision`), FR-069 and FR-073 (`GateView` and its four sections, `incomplete_scope`), FR-072 (the request-contract test: the `TransitionRequest` schema refuses a bad channel or a blank `by` or `quote`; the `flow.transition` chain test is bead `bhn-mol-g7o.16`'s) | `bhn-e8i` (AP-9), `bhn-3go9c`, `bhn-8pg19` (the selector model), `bhn-tac25` (the store's trace check), with the field parts of `bhn-ej4`, `bhn-ntv`, `bhn-0mn`, `bhn-cy7`, `bhn-4ic` |
| **B2. Writer: new decisions** | 2 | B1; spec 001's task `bhn-mol-g7o.7` (D1); spec 005's task `bhn-6rao` (the record transaction under the project lock, passed down when the boundary already holds it; the earlier separate `decisions/` lock is superseded by ADR-0026) | the lock-free renderer (FR-005). 001's boundary or 005's `RecordTransaction` publishes, both under the project lock (`.benchhand/lock`, 003 FR-069), which the boundary holds and passes down; a contention test runs both paths together with no duplicate or skipped id. Approval follows the engine's resolved requirement, policy overrides included, with an override test (FR-009). numbering, the index, request rules, approval, VOID with approval, interval citation, read-back; implements `DecisionWriter`, which ends stub `bhn-6en6` | FR-005 to FR-012, FR-044, FR-047 (writer part), FR-019, FR-054 (writer and validate), FR-062 (the user-named VOID after the stage advanced) | `bhn-pu2` (AP-1); AP-3's remaining task from `bhn-ntv`: FR-019's read/write round trip of the chosen options and the carry-forward disposition, and the migrate reference regression (IR-084 test) |
| **B3. Writer: update** | 2 | B2; spec 001's task `bhn-mol-g7o.7` (D1); spec 005's task `bhn-6rao` | retitle with rename and link rewrite, status change, supersede, rewrite keeping its number, the trace kept on update | FR-013, FR-014, FR-053 (update part), FR-071 | `bhn-uoi`, then `bhn-pl62` |
| **B4. Undeclared transitions** | 2 | B2; spec 001 FE-1 | the writer's refusal and validate's finding; the target rule; the legacy read of a gate decision without a transition | FR-016, FR-017, FR-062, FR-063 | `bhn-ej4` (AP-2); the request-side target rule in `bhn-pah5n` |
| **B5. Provisional step** | 2 | B2; spec 001 FE-4 | the fast-check gate over the step's required set, the idempotent decision | FR-020 to FR-023, FR-070, FR-062 (the repeat after the stage advanced, and the ambiguous provisional request: `to: parts`, `to: detail` and no `to` after `layout → parts`; then, after `parts → detail` on the same version, no `to` refused naming all three edges, `to: detail` returning the recorded decision and `to: bom` starting the next step) | `bhn-xuc` (AP-4) |
| **B6. Approval scope** | 2 | B2; spec 007's new subjects for three kinds; spec 001's task `bhn-o0p6` (D6) | the item set over nine kinds, the per-item sha256 by the shared `digest()`, the refusal of an incomplete scope | FR-024, FR-025, FR-057 (empty scope), FR-058, FR-069 (refusal, `incomplete_scope` on a first approval), FR-027 (boundary only), FR-048 (consumer) | `bhn-0mn` (AP-5) |
| **B7. Item states** | 2 | B6; spec 001 FE-1, FE-4; spec 002 for `reapproval_scope` | `ApprovedItemState` against each item's baseline, additions, the selector, the evidence-digest binding | FR-028 to FR-033, FR-056 (the `removed` state), FR-066 (baseline), FR-067, FR-068 (binding, `approval.evidence_unavailable`, an evidence mismatch and a selector addition on one reread), FR-069 (state) | `bhn-cy7` (AP-6), `bhn-s500q` |
| **B8. Unconfirmed-items service** | 2 | B7 | the one list of changed and unreadable items, unconfirmed removals, evidence blockers and unconfirmed migrated decisions; it finds the migrated decisions by their trace, so B10 builds on it | FR-037, FR-042 (the list part), FR-049, FR-055, FR-060 (each commitment's named subset of the scope), FR-066 (what confirms), FR-068 (blocker) | `bhn-570ki`, split from `bhn-3jc` (AP-7) |
| **B9. Confirmation at the next gate** | 2 | B8; spec 001 FE-4, FE-12 | the gate listing with diffs and its digest, re-approval naming each baseline, the confirmations of every listed entry, the freeze refusal | FR-034 to FR-036, FR-038, FR-056 (confirming a removal), FR-061 (the freeze confirms what it listed, then checks what remains), FR-062 (the approval after the stage advanced, and the release action's refusal and replay), FR-064, FR-065 (the four sections and their digest), FR-073 (the refusal with the fresh view and the replay, as a service test; the `flow.transition` chain test is bead `bhn-mol-g7o.16`'s) | rest of `bhn-3jc` (AP-7), `bhn-gtik9` |
| **B10. Migrated gate approvals** | 2 | B8, B9; the trace field of B1 and its migrate rule (D5) | the gate card from B8's list, `confirms`, the freeze refusal | FR-039 to FR-041, FR-042 (the refusal) | `bhn-4ic` (AP-8), `bhn-h9tl1` |
| **B11. Flow test and record copy** | 2 | B2 to B10 | REQ-16 end to end; the record-copy run in the phase document | FR-038, FR-045, SC-001 to SC-010 | none (a task under the implement step) |

FR-026 is `evidence-assessment`'s. FR-048's subjects are spec 007's. FR-050 is `bhn-qnui`'s.

**What lands first for other specs to block on:**

- **B1** is the feature spec 001's T012 and T015 swap to, and spec 005's B9 swap waits on B2 (005 M11).
- **B8** is the service spec 001's commitment staleness reads (Q4, FR-049). Spec 001's commitment-staleness task
  links to B8's task. It doesn't block on this spec's implement step.
- This spec consumes spec 007's new-subjects task in B6 (Q3, FR-048), by a task edge from B6's per-item fingerprint
  task to spec 007's task.

The edges follow the 011 rule (lead, 2026-11-28): task to task, `related` plus an `external_dependency` note where a
`blocks` edge would deadlock against the epic edges.

**Bead splits at the tasks step.** No bead is reparented now. At the tasks step each moves under the implement step
with `bd update <id> --parent <implement-id> --spec-id 012-decisions-approvals`.

| Bead | Split |
| --- | --- |
| `bhn-e8i` AP-9 | none (S) |
| `bhn-pu2` AP-1 | three tasks: numbering and index; request rules, approval and VOID; interval citation |
| `bhn-uoi` | none; under B3 |
| `bhn-pl62` | none; under B3, after `bhn-uoi` |
| `bhn-ej4` AP-2 | the field goes into B1; the refusal and the finding stay one task |
| `bhn-ntv` AP-3 | the field goes into B1; the reader and writer handling stay one task |
| `bhn-xuc` AP-4 | none (S) |
| `bhn-0mn` AP-5 | two: the contract reference (into B1) and the per-item fingerprint (B6) |
| `bhn-cy7` AP-6 | two: item states with `reapproval_scope` and additions; the evidence-digest binding |
| `bhn-3jc` AP-7 | two: the unconfirmed-items service (B8); the gate listing, re-approval and freeze refusal (B9) |
| `bhn-4ic` AP-8 | two: finding former gate approvals after reload; confirmation and the freeze refusal |

## Oracle cases

Each case is ported to the version 3 shape. `reference/` is not edited.

| Oracle | Block | Ported as |
| --- | --- | --- |
| `reference/skills/cad-record/tests/test_decision_records.py:83` `test_the_first_record_is_numbered_one_and_named_after_its_title` | B2 | the same name |
| `:112` `test_numbers_continue_after_the_highest_existing_record` | B2 | the same name |
| `:117` `test_an_explicit_number_that_is_taken_is_refused_and_the_record_stays` | B2 | the same name |
| `:124` `test_writing_creates_a_missing_directory` | B2 | the same name |
| `:133` `test_invalid_input_is_refused_before_anything_is_written` | B2 | the same name, asserting byte-identical `hw/decisions/` |
| `:154` `test_superseded_by_is_written_as_a_front_matter_list` | B3 | the same name |
| `:161` `test_superseded_by_must_name_an_existing_other_record` | B3 | the same name |
| `:190` `test_writing_a_gate_with_an_unknown_stage_is_refused_and_leaves_the_directory` | B4 | `test_a_gate_decision_for_an_undeclared_transition_is_refused_and_leaves_the_directory` |
| `:203` `test_a_written_record_reads_back_equal_to_its_input` | B2 | the same name |
| `:216` `test_the_index_is_not_read_as_a_record` | B2 | the same name |
| `:343` `test_a_number_above_999_is_refused` | B2 | the same name |
| `:377` `test_the_file_number_names_the_record_not_the_title` | B3 | the same name, after a retitle |
| `:411` `test_writing_regenerates_an_index_listing_every_record_by_number` | B2 | the same name |
| `:421` `test_a_hand_edit_of_the_index_is_overwritten_by_the_next_write` | B2 | the same name |
| `reference/skills/cad-record/tests/test_validate.py:463` `test_a_decision_the_reader_refuses_never_approves_and_names_why` | B4 | the same name, beside the undeclared-transition finding |
| `test_validate.py:541` `test_a_provisional_decision_never_opens_an_engineering_change` | B5 | the same name |
| `reference/skills/cad-record/tests/test_flow_profile_gate.py:182` `test_a_cited_decision_that_does_not_approve_blocks_with_the_approvals_reason` | B4 | a regression case on validate's existing rule |

The register tests come from `docs/specs/decisions-approvals.md`:

- IR-081 in B4;
- IR-084 in B1 and AP-3's task;
- IR-214 in B3;
- IR-240 in B3;
- IR-060 in B7.

The parsing cases of `test_decision_records.py:227` to `:371` stay with the record store's reader on `main`.

## Cross-spec interfaces

| With | This spec gives | This spec takes | Mismatch |
| --- | --- | --- | --- |
| spec 001 | B1's request and fields; B2's `DecisionWriter`; B8's service; the freeze checks of FR-036 and FR-042 | the loader (FE-1), interpreter (FE-4), freeze (FE-12), write boundary, gate modes | settled by D1 to D4; the boundary change is spec 001's task `bhn-mol-g7o.7` |
| spec 002 | `reapproval_scope`'s slot, which spec 002's FR-002 already lists | the compiled expression and its scope | none |
| spec 003 | none | version snapshots, for the diff of FR-034 (A-5) | none |
| spec 005 | the scope that `manifest_sha256` sits beside; the writer its profile recorder swaps to | none | `record/decision` versioning, settled by the sequencing rule above |
| spec 005 | its `RecordTransaction` takes the project lock (`.benchhand/lock`) whenever it writes `decisions/`, or runs under the lock the flow boundary already holds (task `bhn-6rao`, lead ruling, option A); blocks B2 and B3 | B2's contention test | 005's transaction internals stay 005's |
| spec 007 | a consumer of fingerprints and the digest | the new subjects (FR-048); the canonical digest | none |
| spec 008 | none | the envelope, findings and `next_actions` | none |
| spec 011 | the request contract that `flow.transition`'s descriptor names | the descriptor and chain | none |
| list item "Typed record operations" (`bhn-32ac`) | the writer and its update, which `record.write_decision` (`bhn-qnui`) wraps | none | none |

## Rulings on the plan's decisions

The lead accepted all five recommendations on 2026-12-03. The original options are kept in the PR history; this
section records what was ruled and what it changes. D6 and D7 came from review round 1 and were ruled the same day. No decision is pending.

### D1. The write boundary owns the decision index, the update and the retitle

Ruling: **extend spec 001's write boundary**; no second writer. Spec 001's boundary (`flow/boundary.py`) also owns:

- the decision index `hw/decisions/index.md`, regenerated in the same commit as each decision write (FR-008);
- an update of an existing decision under its own id (FR-013, FR-014);
- a retitle's rename and its link rewrites in record documents the call read (FR-013).

All of them stay inside FR-061's lock span under the project lock (`.benchhand/lock`), with the same hash re-check and one record transaction with its recovery (superseded by ADR-0026: the flow lock file and the commit publish are gone). The `DecisionWriter` seam gains an update method, and numbering stays the boundary's.

- Spec 001 changes its boundary in task **`bhn-mol-g7o.7`**, under its implement step: a `docs(spec):` change to its
  FR-061 and research R17, then the boundary change. Its PR goes back once to spec 001's durability reviewer as a
  write-boundary change.
- **B2 and B3 block on `bhn-mol-g7o.7`.** The edge is filed at this spec's tasks step, not now.
- Spec 012 supplies the rendering, the index text and the link-rewrite rule (research R7). Spec 001 owns the commit.

### D2. `TransitionRequest` replaces `GateDecisionRequest`

Ruling: **publish `TransitionRequest` and remove `GateDecisionRequest`** (FR-001). The removal is breaking:

- B1 runs the breaking check, `PYTHONPATH=tools/gen uv run python -m contracts_gen breaking --base origin/main`,
  which reports the removed `$defs` entry.
- `docs/contract/versioning.md` announces it under the pre-release rule. `flow/flow` is provisional, so it takes the
  next minor of `0.x`, not `1.0.0`.

Users of `GateDecisionRequest` on `main` (`git grep`, 2026-12-03). No module in `benchhand-core` reads it; spec
001's lane migrates these in B1's consumer task:

| Kind | Path |
| --- | --- |
| Source | `contracts/flow/flow.tsp` |
| Generated | `packages/benchhand-contracts/src/benchhand_contracts/schemas/flow/flow.schema.json`, `models/flow/flow_schema.py`, `examples/flow/flow.examples.json`; `ui/shared/contracts/flow/flow.ts`, `flow.validate.js`, `flow.validate.d.ts`; `docs/contract/generated/flow/flow.md` and the domain-model pages under `docs/contract/generated/domain-model/flow/` |
| Tests | `tests/test_flow_contract.py:25`, `:71`, `:409` |
| Fixture comments | `tests/fixtures/flow/hybrid/flow.yaml:109`, `tests/fixtures/flow/prototype-412b5d9/flow.yaml:100`, `tests/fixtures/flow/prototype-412b5d9/hybrid-flow.yaml:113` |
| Docs | `docs/contract/flow.md`, `docs/contract/flow-hybrid-delta.md`, `docs/contract/versioning.md`, `docs/phases/phase-0-1.md`, `docs/specs/decisions-approvals.md`, `docs/architecture/capabilities.yaml` (the dropped tools' `input`) |

### D3. Two typed citations on a gate decision

Ruling: `gate_decision` gains two optional decision ids, **`relaxation`** and **`accepts_intervals`**, filled by
the engine (FR-051). The full-check packet stays in `evidence`. Validate checks each citation: it must name a
decision, the decision must approve, and `accepts_intervals` must be on the same version.

### D4. A policy change is a design decision with a policy scope

Ruling: a policy change is a `design_decision` with a new optional **`policy`** scope, the policy file's sha256
before and after (FR-052). It follows `commits` and `accepts`: only a decision with this scope authorises a policy
change, and only the change it names. Spec 001's policy service (FR-030) writes it through this spec's writer.

### D5. Migrate keeps the prototype gate key as a trace

Ruling: `design_decision` gains an optional trace of the prototype gate key, `{from, to}` (FR-053).

- `docs/contract/record-migration.md` documents it beside the existing gate rule.
- Only `record migrate` writes it. That is an exception to spec 001's FR-018 and FR-061, the engine as the normal
  writer through the write boundary; the ruling called it the "FR-060 exception". The same page states it.
- The engine only reads it, in B8 and B10, to list exactly the former gate approvals. Superseded by analyze
  2026-12-10 (bead `bhn-px53.speckit.analyze`, security review SEC-007): a write that adds, changes or removes the trace is refused, and one that keeps
  it unchanged, such as a retitle, succeeds (FR-053). History: "The writer refuses the field on any other write."

### D6. Approval scopes are commitment bases, with widened kinds and one fingerprint function

Ruling: **widen `ApprovedItemKind`** with `requirement`, `verification`, `variant` and `scores`, beside the
original five (FR-058). That honours the owner's Q4: a commitment's basis is its gate decision's approval scope.

- **One fingerprint function**, spec 007's `digest()` in `benchhand_core.record.evidence.fingerprints`, for both
  specs (FR-025). Subject kinds digest their per-domain fingerprints; the four new kinds digest the item's value as
  spec 001's basis gives it.
- **Each spec keeps its own staleness rule** (FR-055). Spec 001 FR-069's "stays invalid after a byte restore" is
  deliberate, and the two rules stay separate.
- **One bump.** The kinds ride B1's single bump. `ApprovedItemKind` lives in `flow/flow`, so it is part of that
  file's one B1 bump, and `record/decision` sees it through `scope`'s `$ref` within its own single B1 minor.
- Spec 001 adopts the function and the kinds in task **`bhn-o0p6`** under its implement step (filed by the lead),
  related to `bhn-mol-g7o.7`. It **blocks B6**; the edge is filed at this spec's tasks step.

### D7. A removal is a `removed` state and a `removes` list

Ruling: `ApprovedItemStatus` gains **`removed`**, with no fingerprint on the item state, and the confirming gate
decision gains **`removes`**, the `{kind, id}` of each removal it confirms (FR-059).

- A removal with no confirming decision is unconfirmed. The next human gate lists it and its approval confirms it,
  and a freeze confirms what it listed and then checks what remains (FR-056, FR-061, FR-064). Superseded by FR-064
  (bead `bhn-px53.speckit.analyze`, review r1 of PR #330). History: "A removal with no confirming decision is
  unconfirmed, so the next gate's step is refused like any other unconfirmed item, and a freeze is refused
  (FR-056)."
- Migration never produces `removed`.

## Review round 1 fixes (2026-12-03)

An independent review at `fb012ef3` returned six findings. The fixes:

- **Writer and lock (P1).** The writer reuses the record store's decision checks and rendering, and never calls `save_decision`. That call takes the lock through its own open (`record/store.py:1243`), and so does the boundary (`flow/boundary.py:296`), so calling it inside the boundary would block. After ADR-0026 both take the project lock (`.benchhand/lock`), and the boundary passes the held `ProjectLock` down. Only the boundary locks and publishes (FR-005, R1).
- **Edgeless release (P1).** The release gate sits on no edge (spec 001 FR-057). Its decision has no `transition`, and only that gate may omit it (FR-054). B2 tests it through the writer and validate.
- **Basis types and staleness (P1).** The five approval kinds don't hold the hybrid brief's requirements and verification plans, and an approval item clears on restored bytes while a commitment stays invalidated (spec 001 FR-069). Ruled as D6 below: widened kinds, one shared fingerprint function, separate staleness rules (FR-049, FR-055, FR-058).
- **Empty scope (P1).** `ApprovalScope.items` accepts an empty list, a minor bump of `flow/flow`. An empty scope differs from a missing one (FR-057). B6 tests both.
- **Deleted items (P2).** A deleted item is `removed`, with no current fingerprint, and the next gate confirms the removal explicitly. B9 tests that the confirmation clears the freeze blocker (FR-056). The shapes are D7 below (FR-059).
- **AP-3's round trip (P2).** B2 owns FR-019: the read/write round trip of the new design-decision fields and the migrate reference regression.

## Review round 2 fixes (2026-12-03)

A second review at `6039af73` returned four P1 and two P2 findings, all fixed within the rulings:

- **Commitment subsets (P1).** The approval scope stays whole; each commitment takes the subset spec 001 FR-068 names, so an interface edit doesn't invalidate the brief. Freeze and issue keep their sealed-file bindings (FR-049, FR-060; B8).
- **Agent-owned steps (P1).** Whether an approval is needed follows spec 001's effective step ownership: mode `auto` or `asks_user: false` (FR-009; B2).
- **One lock per path (P1).** The renderer is lock-free. Spec 001's boundary publishes gate decisions, and spec 005's `RecordTransaction` publishes a decision with its profile. B2 tests that the 005 path takes one lock (FR-005). This stays within D1.
- **Removal before a freeze (P1).** The freeze decision may confirm the removals the step listed, in the same transaction, and the freeze check then runs on what remains (FR-036, FR-061; B9).
- **B1 acceptance (P2).** B1 checks FR-058 and FR-059.
- **SC-003 (P2).** The edgeless release decision is exempt from the transition count.

## Constitution Check (after design)

Unchanged from the check before design. D1 keeps one write transaction under one lock (VI). D3, D4 and D5 keep meaning
in typed contract fields (II, V). No block adds a stored derived state.

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`, which is optional and not
run here. It has no `before_plan` hook.

## Complexity Tracking

None.
