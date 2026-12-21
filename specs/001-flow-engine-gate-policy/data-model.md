<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: Flow engine and gate policy

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that
[plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape may
be copied from here into code (ADR-0017). Field names below are the planned TypeSpec names.

## Wire entities, which have contracts

### Flow definition (changed)

Source: `contracts/flow/flow.tsp`, namespace `Flow.Flow`, model `Flow`, `0.2.0`, provisional. The existing fields
stay: `flow_version`, `stages`, `gates`, `edges`, `rules`, `void_scope` and `reapproval_scope`.

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `stage_checks.seal` | when a tool of class `seal` may run | CEL over `StageCheckActivation`, giving a boolean | FR-045, FR-046 |
| `stage_checks.freeze` | when a tool of class `freeze` may run | as above | FR-045, FR-046 |
| `stage_checks.release` | when a tool of class `release` may run | as above | FR-045, FR-046 |
| `stages.<id>.outputs` | the record documents the stage produces | optional; each a record document name | FR-058; spec 007, FR-014 |

`stage_checks` is optional, and a flow without it refuses every seal, freeze and release (research R14).

**Loader checks, beyond what the schema can say** (FR-003 to FR-006, FR-063):

| Check | Fails when |
| --- | --- |
| Bounds | a flow, policy or contribution file is over 4 MiB or nested deeper than 64 levels (`flow.load.limit_exceeded`) |
| Structure | the file can't be parsed into YAML nodes: one structural finding with its line, and the load stops |
| Duplicate key | a YAML mapping gives a key twice |
| Gate ids | two gates share an id |
| Edge gate | an edge names a gate the flow doesn't declare |
| Standalone CEL | an expression doesn't compile or type-check against its slot's scope, or a requirement, guard or stage check doesn't give a boolean |
| Reserved fidelity | an output of the flow's own fidelity list is the literal `"none"` |
| Contributed list | a contributed list's last choice isn't its kind's no-match value |
| Contributed requirement | a requirement names a gate the flow doesn't declare, or a step the gate doesn't have |
| Policy gates | the policy names a gate the flow doesn't declare |
| Rule-list bundle | a list's bundle is missing, stale or fails its payload check (spec 002, FR-024) |
| Approval-scope selector | the flow sets `reapproval_scope` before the approvals spec delivers its scope (FR-004) |

Over a parseable file, every issue carries the path in the file, the line, the column and a caret (research R5),
and one load reports up to 100 of them, then one finding with the count of the rest (FR-063). An excerpt is the
one source line of the expression, cut to 200 characters around the column, and never a non-expression value
(FR-064).

### Flow activation (new)

Source: `contracts/flow/activation.tsp`, namespace `Flow.Activation`, `0.1.0`, provisional. Every model is sealed,
and every node has one shape (ADR-0020, "Structural scopes"). A field marked *derived* is computed by the engine;
the record doesn't store it.

**`GateActivation`**: what a gate requirement sees, for any of its steps.

| Variable | Fields | Source |
| --- | --- | --- |
| `gate` | `id`, `kind`, `stage` | the flow |
| `version` | `label`; `fast_checks`, a list of `{id, status, current}`; `drawings`, a list of `{id, published}` | the built or sealed version and its check results; `current` is derived from the fingerprints |
| `full_check` | `status`, `version`; `cases`, a list of `{kind, status}`; `sweep.unproved_intervals`, a list of interval ids | the full-check packet on this version |
| `light_review` | `mechanical.returned`, `dfm.returned`; `findings.items`, a list of `{severity}`, each field optional. `findings` wraps its list in a message, so `has(light_review.findings)` tells findings not yet returned from a return with none | a late fact (FR-060): read through `FactReader.light_reviews(version)`. The engine always binds it, as `{}` until check orchestration produces it (Phase 4), so a requirement guards each field with `has()` |
| `prev_human_gate` | `id`, `approved` (derived) | the gate state of the previous human gate |
| `policy` | `mode`, `rigor` | the effective policy for this gate |
| `answer` | `present`, `approved` (derived); `cites`, a list of decision ids | the approval in the request. Only the human step has it, and an empty, blank or declined answer reads `approved: false` (FR-012) |
| `provisional` | `id` | the gate's provisional decision on this version |
| `decisions` | a list of `{id, version, accepts_unproved_intervals}` | the decision records |
| `gates` | a list of `{id, kind, approved}` | the gate state of every gate |
| `record` | `RecordFacts` | below |

The design plan's example reads `approvals` and `answer.confirms(item)`, for scoped re-approval (ADR-0019). That
part of the scope belongs to the spec that owns scoped re-approval, and isn't here.

**`RecordFacts`**: the record facts the shipped flow reads, all derived from the validated record.

| Field | Meaning |
| --- | --- |
| `use_case.present` | the use case is recorded |
| `requirements` | a list of `{id, binds_visibility}`: the requirement's id, and whether a visibility check verifies it (derived) |
| `interfaces.present` | the interfaces document exists |
| `selection.decision.present` | the concept selection has its decision: `decision` of the manufacturing-selection record (`record/manufacturing-selection`, on `main`) |
| `concept.handoff.checked` | optional, a late fact (FR-060): the concept handoff was checked, read through `FactReader.concept_handoff()` (IR-172's owner, Phase 4) |
| `bom.reconciled` | the BOM reconciles with the assembly |
| `made_parts` | a list of `{pn, manufacturing_outputs.complete}` |
| `frozen.present` | the record has a frozen marker |
| `flow.profile` | a list of `{turns_check_off}`, the approved profile's settings: listed only when the decision the profile cites approves, carries the `subject` `product.flow.profile` and its `subject_digest` is the current profile's |
| `profile.findings` | a list of `{code}`, the open findings of spec 005's profile check, which block from `specify` on (FR-059) |

**`EdgeActivation`**: what an edge guard sees: `record` (`RecordFacts`) and `critique`, a late fact read through
`FactReader.critique()` (FR-060), with `mechanical.verdict.present`, `dfm.verdict.present` and `findings.items`, a
list of `{disposition.present}`. The engine always binds `critique`, as `{}` until its producer lands, and each of its
fields is optional, so a guard checks each with `has()`. `findings` wraps its list in a message, because a list has
no presence of its own (ADR-0020).

**`VoidScopeActivation`**: evaluated once for each stage after the voided one.

| Variable | Fields |
| --- | --- |
| `stage` | `id`, `index`, `built_on`: the version the stage's approval is on, empty when it has none |
| `voided` | `stage.id`, `stage.index`, `version` |

**`StageCheckActivation`**: `stage`, with `id` and `index`, and `gates`, a list of `{id, approved}`. The index is the
stage's position in the record's stage enum. The shipped `release` condition reads the release gate's approval
from `gates` (FR-057).

**Rule-list activations**, one per kind, with the variables the prototype lists read:

| Model | Variables |
| --- | --- |
| `ChecksByIterationActivation` | `iteration`; `gates`, a map from gate id to `{approved}`; `version`, with `git_commit` and `has_independent_joint`; `unit`, with `moving_pairs_changed` |
| `DispatchActivation` | `obligation`, which references the record's obligation node rather than copying it; `operation`, the route operation that `obligation.subject.operation` names, always bound, as `{}` when the subject names none, with an optional `kind` that a list guards with `has(operation.kind)` |
| `FidelityActivation` | `stage`; `stage_order`, a map from stage id to its index |
| `RigorActivation` | `policy.rigor`; `record.flow.profile`, as in `RecordFacts` |

`tests/test_flow_activation_contract.py` checks that every variable the fixture's expressions and lists read is
declared, so the contract and the shipped flow can't drift.

### Gate policy (changed)

Source: `contracts/record/policy.tsp`, namespace `Records.Policy`, model `Policy`, `2.0.0`. The fields stay:
`policy_version`, `default`, `decision`, `gates` and `rigor`.

| Rule | FR |
| --- | --- |
| `gates.design_freeze.mode` and `gates.release.mode` are never `auto` | FR-027 |
| A mode or default other than `ask` needs its `decision` (already in 1.1.0) | FR-026 |
| No field sets a mode for tests | FR-028 |

### Transition tool contracts (new, Phase 3)

Source: `contracts/flow/transition.tsp`, namespace `Flow.Transition`, `0.1.0`, provisional.

| Model | Field | Meaning |
| --- | --- | --- |
| `TransitionInput` | (all) | `is Flow.Flow.TransitionRequest`, the approvals spec's request (AP-9), with the `flow.transition` descriptor |
| `TransitionPayload` | `stage_before` | the stage before the call |
| | `stage` | the stage after it |
| | `gates` | a `GateState` for each gate the call touched |
| | `decisions_written` | the decision ids the call wrote, in order |

Superseded by bhn-mol-g7o.11: `GateState` has its own contract, `contracts/flow/gate-state.tsp`, namespace `Flow.GateState`, `0.1.0` provisional, published as `flow/gate-state.schema.json`. `TransitionPayload.gates` will refer to that schema and not redefine it. Spec 008's `GuidePayload.open_gates` refers to it since bhn-c1dt. The fields are unchanged: `gate` is a `Records.Common.gate_id`, `state` is one of the five values in the history table below, and the optional `version` is a `Records.Common.version`.

History: these rows listed `GateState` in this table, under `contracts/flow/transition.tsp`:

| Model | Field | Meaning |
| --- | --- | --- |
| `GateState` | `gate` | the gate id |
| | `state` | `open`, `provisional`, `full_passed`, `approved` or `void` |
| | `version` | the version the state is on, when there is one |

### Policy tool contracts (new, Phase 3)

Source: `contracts/policy/effective.tsp`, namespace `Policy.Effective`, `0.1.0`, provisional.

| Model | Field | Meaning |
| --- | --- | --- |
| `PolicyGetInput` | (all) | `is Tool.Descriptor.NoArguments`, with the `policy.get` descriptor |
| `EffectivePolicy` | `gates` | a map from every gate id the flow declares to `{mode, source, decision?}` |
| | `gates.<id>.source` | `gate` (its own entry), `default`, `key_gate` (a key gate the default would relax) or `no_policy` |
| | `default` | the default mode |
| | `rigor` | `standard` or `regulated` |
| `PolicyChangeRequest` | `gate` and `mode`, or `default`, or `rigor` | exactly one change |
| | `decision` | the decision that records a relaxation, required for a mode other than `ask` |
| | `quote` | the user's words, which the decision record quotes |
| `PolicyChangePayload` | `policy` | the `EffectivePolicy` after the change |
| | `decision` | the decision id written (FR-030) |

`PolicyChangeRequest` carries the `policy.set` descriptor (lead 001-Q3).

### Guide tool contracts (spec 008's)

Spec 008 owns `flow.guide`, `contracts/flow/guide.tsp` and its descriptor (lead 001-Q2). Its `GuidePayload.open_gates`
references this spec's `GateState`, and its `fragment` references `Flow.Flow.FlowGuideFragment`.

### Descriptors (Phase 3)

Each tool's descriptor is a `const` typed by `Tool.Descriptor.ToolDescriptor`, with the values of spec FR-052, on
its input model: `flow.transition` on `TransitionInput`, `policy.get` on `PolicyGetInput` and `policy.set` on
`PolicyChangeRequest`.

## In-process entities, which are not wire shapes

These are Python types in `benchhand_core.flow`. They cross no process boundary and aren't written to disk, so
ADR-0017 doesn't apply. Whatever of them reaches the wire or the record goes through a contract above.

| Entity | Holds | Notes |
| --- | --- | --- |
| `LoadedFlow` | the validated `Flow` model, each gate's steps, each edge, the checked program of every expression and rule list, the contributions in provider order | built once by `load_flow` |
| `LoadIssue` | code, path in the file, line, column, source line, caret, message | becomes a `Common.Finding`; FR-004 |
| `FlowCel` | `check(scope, expression)`, `eval(program, activation)` | a Protocol; spec 002's `CelHost` implements it as it is (ledger 002-M2); research R6 |
| `FactReader` | `concept_handoff()`, `light_reviews(version)`, `critique()`, each giving the generated `Flow.Activation` part or none | a Protocol; the Phase 2 default reads none, and Phase 4 swaps in the producers (FR-060) |
| `WriteBoundary` | a decision and its effect, and the sha256 of each record file the call read | under the project lock, recovers any record journal, re-checks each sha256 (a change gives `flow.write.conflict`), allocates the decision id, and writes the decision and each effect in one `RecordTransaction`. Readers learn from the record which decisions are in force (FR-061; ADR-0026). The earlier commit design is superseded (research R17). Superseded by security cut S26 (bead bhn-5wqf.26): the boundary no longer settles legacy flow state. History: it settled legacy flow state when `.benchhand/flow/commits/` existed (`storage.busy` while an old process held the old flow lock, `flow.legacy_state_unresolved` when a commit couldn't be decided, and an info `flow.legacy_settled.set_aside` or `flow.legacy_settled.kept_save` for each file it left) |
| `Contribution` | provider name and version, its `PolicyContribution`, its verified bundles | input to `load_flow`; research R15 |
| `PolicyService` | reads `hw/policy.yaml`, gives the `EffectivePolicy`, `set(change)` | the only writer of the policy; FR-030 |
| `DecisionWriter` | `render(decision)`: the decision file's path and text | a Protocol; the default renders through `record.store`, and the boundary writes the text in its record transaction; research R8 |
| `TransitionState` | the loaded flow, the record, the effective policy, the requested `to`, `version` and `GateDecisionRequest`, the derived gate states, the decisions to write, the refusal | the one argument of every step function; research R9 |
| `FlowResult` | status (`ok`, `refused` or `error`), reason, findings, next actions, the payload data | what the engine gives spec 008's builder |
| `FlowStageCheck` | `check(context, stage_gate_class)` | implements spec 011's `StageCheck`; research R14 |
| `FrozenMarkerReader` | `frozen(record)`: the frozen version's label and digests, or none | in `freeze.py`; spec 003's baselines read it (FR-047) |

## State transitions

### A staged gate (`provisional+full+human`) on one version

```text
            provisional step: fast checks pass and are current
  open ──────────────────────────────────────────────────────▶ provisional ── the edge advances
   ▲                                                                │
   │                                                                │ full check on the same version passes
   │                                                                ▼
   │                                                           full_passed
   │                                                                │
   │                                         human step: approved   │   (auto mode: closes without the user,
   │                                                                ▼    except the key gates)
   │                                                            approved
   │                                                                │
   └─────────── VOID: a failing full check, a MAJOR light-review ◀──┘
                finding, or a VOID the user names
```

- The provisional step is idempotent per gate and version, and never takes an approval (FR-014).
- A full check on another version doesn't count (FR-015).
- A failing full check or a MAJOR light-review finding gives a pending VOID: readers see the gate as `void` and the
  stage as the voided stage as soon as the result exists. The engine records the VOID itself at the next
  transition call that the reopened state allows, before that call's own step. A call that the reopened state
  refuses makes no write of its own. Superseded by security cut S26 (bead bhn-5wqf.26): the settler is deleted, so recovery settles no legacy flow state. History: "though its recovery may settle legacy flow state (FR-061)". Offering the same result again writes nothing. A VOID the user names is a transition
  with decision `void` and an approval (FR-017).
- A VOID moves the gate back to `open`, and reopens the later stages that `void_scope` selects (research R10). The
  first next action is the reopened gate's first step.

### A single human gate (`single-human`)

`open` goes to `approved` on the user's approval, or on its own under mode `auto` for a gate that isn't a key
gate. An empty, blank or declined answer leaves it `open` (FR-012, FR-013). The `release` gate sits on no edge: its
approval is a transition step at stage `release` that leaves the stage there, and the `release` stage check reads
it (FR-057). The step's call is `to: release`, `version` from `flow.frozen.version`, and a `GateDecisionRequest`
for gate `release` with status `approved`, completed by the user's approval. It resolves no edge.

### The stage

`flow.stage` moves along an edge when the edge's gate allows it and its guard holds. A plain edge moves at once,
and a staged gate's edge moves at the provisional step. A VOID moves the stage back to the voided stage when it
was later. The engine is the normal writer; a hand edit isn't prevented, and validation reports it (FR-018).

### The frozen marker

`flow.frozen` is unset until the design-freeze gate's human step passes. Then it is set once, with the sealed
version, its manifest sha256, the approving decision and the evidence sha256 (FR-047, FR-048). A refusing
assessment, absent cited bytes, a colliding label, or a version or bytes changed since the assessment leave it
unset (FR-047, FR-065). The marker's digest is that of the bytes the assessment judged. A crash after the
record transaction's commit point leaves neither the decision nor the marker in place, so readers see the version
unfrozen. After it, both are in place. Recovery (005 FR-081) restores the earlier bytes of an unfinished
transaction, and it never overwrites a `product.yaml` that changed since the freeze read it: it refuses with
`record.recovery_conflict` instead (FR-061; ADR-0026).

## 2026-11-30 hybrid amendment: new entities

Proposed only. The shapes are proposed in [docs/contract/flow-hybrid-delta.md](../../docs/contract/flow-hybrid-delta.md),
and none is a contract until the owner approves it. The replay's draft profile and draft record
(`tools/replay/phase_replay/hybrid-profile.yaml` and the copy's `hybrid.yaml`) show them as data.

| Entity | Holds | Stored | FR |
| --- | --- | --- | --- |
| Phase | the phase id and label, its view, and the stages it covers | the profile holds the mapping; a record's phase is *derived* and never stored | FR-066, FR-067 |
| `asks_user` | one boolean per human step of a gate | the profile | FR-074 |
| Commitment | `kind` (`brief`, `approach`, `freeze` or `issue`), `version`, `decision`, `basis`, a map from named basis item to sha256, and append-only `invalidations` | the record | FR-068, FR-069 |
| Commitment state | `current`, `stale` or `unconfirmed`, the changed basis items, and whether it was migrated | *derived* | FR-069 |
| Finding with disposition | `version`, run, `obligation`, `code`, `outcome`, `disposition` (`open`, `waived` or `accepted_not_verified`), `requirement` and `decision` for an accepted one | the record, append-only | FR-070, FR-071 |
| Route and attempts | the owning activity, and the count of versions in a row on which the finding's inputs changed. 0.3.0 derives only the activity and leaves the count absent: each open failing or unknown finding asks the owner (amended 2026-12-20; the count is bead `bhn-mol-g7o.25`) | *derived* | FR-070 |
| Failed version | a version with a failed applicable result of an expected check | *derived* from its own check results | FR-017, FR-072 |
| Expected checks | the checks a version's full check, a freeze or an issue expects | *derived* from the pinned `checks_by_iteration` list; the profile's `check_evidence` maps each to its bundles | FR-072 |
| Trial | `revision`, `version`, `specimen`, `requirement`, `conditions`, `result` | the record | FR-073 |
| Release purpose | `revision`, `claims_trial_evidence` | the record | FR-073 |
| Profile identity | the profile id and revision a record runs under | the record | FR-075 |

### A commitment

```text
  none ── owner approves in chat ──▶ current ── a basis item changes ──▶ stale
                                       ▲                                    │
                                       └──── owner re-confirms in chat ────┘
```

A stale commitment counts for no later step. When the basis changes back, the commitment stays stale until the
owner re-confirms it, which records a new commitment (FR-069). A migrated approval is marked unconfirmed, and blocks
freeze and issue until the owner re-confirms it (FR-069, FR-075).
