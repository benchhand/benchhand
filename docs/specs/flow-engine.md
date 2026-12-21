---
spec: flow-engine
title: The flow engine, gate policy and next actions
status: draft
capabilities:
  - flow-engine
  - gate-policy
  - result-envelope
questions:
  - envelope-phase
rules:
  - RULE-05
  - RULE-08
  - RULE-14
  - RULE-27
  - RULE-34
  - RULE-35
issues:
  closes:
    - id: IR-001
      block: FE-5
      test: test_an_approved_waiver_settles_a_process_check_fail_at_the_gate_and_the_same_fail_without_it_blocks
    - id: IR-048
      block: FE-5
      test: test_an_out_of_scope_obligation_blocks_no_gate_and_shows_an_info_row_while_a_production_design_still_blocks
    - id: IR-061
      block: FE-9
      test: test_under_key_approvals_the_detail_gate_closes_without_the_user_and_the_design_freeze_gate_asks
    - id: IR-083
      block: FE-13
      test: test_a_stage_advances_and_its_decision_record_is_written_through_the_services_with_no_hand_edit
    - id: IR-085
      block: FE-3
      test: test_a_yaml_error_is_a_finding_with_its_line_and_a_malformed_record_gives_status_error_with_findings
  defers:
    - id: IR-081
      to: decision-records
      reason: The refusal of an undeclared backward gate is a check on the decision the engine writes.
    - id: IR-166
      to: guide-service
      reason: >-
        Its acceptance test is on the stage guides. The checks_by_iteration list that reads the profile is data the
        guide spec cites.
    - id: IR-173
      to: evidence-assessment
      reason: >-
        The use-case questions and their not_applicable fill belong to the use-case assessment, which spec 007 built in
        `record/evidence/use_case.py`. The selection spec builds no question rules.
    - id: IR-175
      to: guide-service
      reason: The intent-stage questions are guide content.
    - id: IR-049
      to: evidence-assessment
      reason: >-
        The one contract-defined table of service classes and their rule dispositions is the evidence assessment's.
        FE-5 reads it and keeps no class list of its own.
    - id: IR-086
      to: version-snapshots
      reason: >-
        The comparison with a freeze snapshot is versioning. Its test stays as the register writes it: a project with
        no freeze reports that, and nothing compares against the built snapshot. FE-12 records the freeze it reads.
blocks:
  - id: FE-1
    title: The flow loader
    size: M
    requirements: [REQ-1, REQ-2, REQ-3]
    depends_on: [CP-9]
  - id: FE-2
    title: The real flow/flow.yaml
    size: M
    requirements: [REQ-1]
    depends_on: [FE-1, CP-11]
  - id: FE-3
    title: The result envelope in core
    size: S
    requirements: [REQ-19, REQ-21, REQ-22]
    depends_on: [question:envelope-phase]
  - id: FE-4
    title: The interpreter, its transitions and refusals
    size: L
    requirements: [REQ-4, REQ-5, REQ-6, REQ-7, REQ-9, REQ-26]
    depends_on: [FE-2, FE-3, AP-1]
  - id: FE-5
    title: Gate obligations from the evidence assessment
    size: M
    requirements: [REQ-10, REQ-11]
    depends_on: [FE-4, capability:evidence-assessment]
  - id: FE-6
    title: The VOID cascade
    size: M
    requirements: [REQ-8]
    depends_on: [FE-4, AP-1]
  - id: FE-7
    title: Gate modes, rigor and policy changes
    size: M
    requirements: [REQ-12, REQ-13, REQ-14]
    depends_on: [FE-4, FE-8, AP-1]
  - id: FE-8
    title: Merging contributed rule lists and gate requirements
    size: M
    requirements: [REQ-15, REQ-16, REQ-17]
    depends_on: [FE-1, CP-11]
  - id: FE-9
    title: Middle gates without the user under the key-gates profile
    size: S
    requirements: [REQ-18, REQ-27]
    depends_on: [FE-7]
  - id: FE-10
    title: Next actions from the gate state
    size: M
    requirements: [REQ-20]
    depends_on: [FE-4]
  - id: FE-11
    title: Tool calls against flow.stage
    size: S
    requirements: [REQ-23]
    depends_on: [FE-4]
  - id: FE-12
    title: The design freeze
    size: M
    requirements: [REQ-24]
    depends_on: [FE-5, capability:version-snapshots]
  - id: FE-13
    title: The flow end to end through the services
    size: M
    requirements: [REQ-25]
    depends_on: [FE-6, FE-7, FE-10, SI-3]
  - id: FE-14
    title: A version frozen through a provisional and VOID cycle
    size: S
    requirements: [REQ-6, REQ-8, REQ-24]
    depends_on: [FE-6, FE-12]
---

# The flow engine, gate policy and next actions

Baseline: pointers checked against `main` at `58dea29e`. Its companion is the [CEL pipeline spec](cel-pipeline.md), which compiles and verifies the expressions this engine runs.

## Capabilities

- [`flow-engine`](../architecture/capabilities.md#flow-engine): load `flow.yaml`, check its expressions, and run the state machine. Tool: `flow.transition` (planned, Phase 3), the one tool that moves the flow. The owner chose it on 2026-11-27 over `flow.advance`, `flow.record_decision` and `flow.record_provisional` (`docs/contract/flow.md#decided-2026-11-27-one-transition-tool`). Contracts: `flow/flow`, `record/product`, `common/cel`.
- [`gate-policy`](../architecture/capabilities.md#gate-policy): the gate modes and rigor of `hw/policy.yaml`, and policy providers' rule lists and gate requirements. Tools: `policy.get` and `policy.set` (proposed, Phase 3); CLI: `policy get`, `policy set` (Phase 3). Contracts: `record/policy`, `policy/contribution`.
- [`result-envelope`](../architecture/capabilities.md#result-envelope): the one envelope every tool returns, with `next_actions`. The contract is on `main` at `0.1.0`, provisional. Contracts: `envelope/envelope`, `common/finding`, `provider/protocol#/$defs/Artifact`.

## Problem and users

In the prototype the process lives in prose. The agent writes `hw/decisions/` and `flow.stage` itself, and `validate.py` catches mistakes only afterwards (`docs/design-plan.md#context`). The engine makes the flow data, refuses an out-of-order step with its reason and the next step, and becomes the normal writer of `flow.stage`. Gates steer the process. They are not a security control (`docs/contract/policy.md#policy`).

- **The user** approves gates and sets how each gate asks.
- **The agent** calls the engine, through the Phase 3 tools, and follows its refusals and next actions instead of rereading the guide.
- **Policy-provider authors** add rule lists and gate requirements as data.

## Requirements

- **REQ-1.** `flow/flow.yaml` holds every stage with a guide fragment per role, the gates with their kind and CEL `requires`, the edges with their gate and guard, `void_scope` and `rules`, and validates against `flow/flow`. Source: `docs/contract/flow.md#stages-gates-and-edges`, `docs/design-plan.md#5-flow-engine-and-rules-d14`.
- **REQ-2.** The loader refuses a duplicate YAML key, two gates with one id, an edge that names an undeclared gate, an expression that doesn't compile or type-check, and a literal `"none"` from the flow's own fidelity list. Source: `docs/contract/flow.md#stages-gates-and-edges`, `docs/contract/flow.md#reserved-values`, `docs/phases/phase-0-1.md#what-phase-2-starts-with`.
- **REQ-3.** The loader checks every standalone expression once at start against its scope's manifest, and reports every issue at once with its path in the file, its line, its column and a caret. `requires`, guards and the stage-check conditions must give `bool`. Source: `docs/design-plan.md#5-flow-engine-and-rules-d14`, [ADR-0020, "Standalone expressions"](../adr/0020-cel-rule-pipeline.md#standalone-expressions).
- **REQ-4.** Every record is validated against its JSON Schema before it enters an activation. Source: `docs/design-plan.md#5-flow-engine-and-rules-d14`, `docs/adr/0020-cel-rule-pipeline.md#presence-semantics`.
- **REQ-5.** An out-of-order transition is refused with a reason and at least one next action. Source: `docs/design-plan.md#5-flow-engine-and-rules-d14`, `docs/design-plan.md#verification`, `docs/contract/envelope.md#status-and-verdict`.
- **REQ-6.** A `single-human` gate advances on the user's approval. A `provisional+full+human` gate advances at the provisional step, the full check runs on the same version, and the human gate opens after it. The provisional step names its `version`, and it is refused unless every fast check for that version passed and is current, its fingerprints matching. Source: `docs/contract/flow.md#stages-gates-and-edges`, `docs/design-plan.md#verification`, `docs/contract/flow.md#decided-2026-11-27-one-transition-tool`.
- **REQ-7.** An empty or declined answer leaves the gate open. Source: `docs/design-plan.md#11-adaptive-interaction-layer-d8`, `docs/design-plan.md#verification`.
- **REQ-8.** A VOID reopens the voided stage and every later stage that `void_scope` selects. The interpreter records the VOIDs after a failing full check itself. Source: `docs/contract/flow.md#stages-gates-and-edges`, `docs/contract/flow.md#gate-decisions`, `docs/design-plan.md#verification`.
- **REQ-9.** The interpreter is the normal writer of `flow.stage`. A direct edit of `hw/` is not prevented; `validate` reports it. A stage advance is approved only by its gate's decision record (RULE-35). Source: `docs/design-plan.md#5-flow-engine-and-rules-d14`, `docs/design-plan.md#5-flow-engine-and-rules-d14`.
- **REQ-10.** A gate judges each obligation from the evidence assessment, which applies approved and scoped dispositions, never from the raw packet outcomes. Source: IR-001.
- **REQ-11.** The gates read the service-class rules at every stage, from the one contract-defined table of classes and rule dispositions, and keep no class list of their own (IR-049). An out-of-scope obligation is skipped with an info finding that names the rule and the class, and a known fail out of scope blocks no gate (RULE-27). Unknown never passes (RULE-05), and a packet of passes and not-assessed checks is not_assessed (RULE-34). Source: IR-048.
- **REQ-12.** `hw/policy.yaml` sets each gate's mode, `ask`, `chat` or `auto`, and the rigor. A mode other than `ask` cites the decision that records the relaxation. Without the file every gate asks and the rigor is `standard`. A gate's `requires` reads the mode as `policy.mode`. Source: `docs/contract/policy.md#the-projects-policy-file`, `docs/design-plan.md#5-flow-engine-and-rules-d14`.
- **REQ-13.** A policy change writes a decision record. Source: `docs/design-plan.md#decisions`, `docs/design-plan.md#verification`.
- **REQ-14.** Under `regulated`, the requirements of the rigor lists apply as well as each gate's own, and rigor holds only when the union of their messages is empty. Source: `docs/contract/policy.md#the-projects-policy-file`, `docs/contract/policy.md#provider-contributions`.
- **REQ-15.** For each kind, the engine evaluates the contributed lists in ascending provider name, then the flow's list, whose result is final. A list that gives its kind's reserved no-match value passes to the next. The loader refuses a contributed list whose last choice isn't its kind's no-match value, because its default would mask every later list (`docs/adr/0020-cel-rule-pipeline.md#alternatives`). Rigor is the union of every list's messages, each once, and no list can waive one. Source: `docs/contract/policy.md#provider-contributions`, `docs/adr/0020-cel-rule-pipeline.md#alternatives`, `docs/phases/phase-0-1.md#decided`.
- **REQ-16.** A gate's contributed requirements hold as well as the flow's, checked after them in provider order. The loader refuses a requirement for a gate that `flow.yaml` doesn't declare, or for a step the gate doesn't have. Source: `docs/contract/policy.md#provider-contributions`.
- **REQ-17.** A merged fidelity outside F0 to F3, or a dispatch handler id that no handler has, gives UNKNOWN with a finding that names the value, never a pass. Source: `docs/phases/phase-0-1.md#what-phase-2-starts-with`, RULE-05.
- **REQ-18.** Under the key-gates profile, a middle gate closes without the user when its full check passes, citing the relaxation decision and the full-check packet. The key gates still need the user, and the variant gate means CONCEPT (RULE-14). Migrate tells such a project how to set `hw/policy.yaml` (`docs/contract/record-migration.md#documented-not-applied`). Source: IR-061.
- **REQ-19.** `packages/benchhand-core` builds the envelope, the home of the prototype's `emit.py` (`docs/architecture/reference-map.yaml#skills/cad-record/scripts/cli.py`). `status` is `ok`, `refused`, `pending` or `error`, with the parts each one requires, and `verdict` is set only by a check on an `ok` result. Source: `docs/contract/envelope.md#status-and-verdict`.
- **REQ-20.** Every result carries `next_actions`: the tool calls that make sense next, most useful first, with the arguments the server can fill, a `reason`, and `needs_user` when the call needs the user. Source: `docs/contract/envelope.md#finding-order`, `docs/design-plan.md#9-guidance-from-the-server-minimal-steering-d11`. A refused `flow.transition` names the missing step or approval: a `flow.transition` call with the `to` and `version` the server knows, and `needs_user` true when the step needs an approval (`docs/contract/flow.md#decided-2026-11-27-one-transition-tool`). A result that leaves a human gate open, such as a passing full check, also lists that gate's `flow.transition` call, with `needs_user` true. Source: owner, 2026-11-28.
- **REQ-21.** A YAML error is a finding with its file and line, and a malformed record gives status `error` with findings, never a crash. Exit 2 stays for usage and infrastructure errors (RULE-08). Source: IR-085.
- **REQ-22.** The envelope's first finding is the first actionable one, and `guidance` names it with its subject and `path:line`, such as a build error's PN and file line, or a blocking pair and its overlap volume. An agent that reads only the summary then meets the finding it must act on first, instead of an info row. Source: owner, 2026-11-28. The prototype's compact summary names the blockers (`reference/skills/cad-record/tests/test_emit.py#EmitterTests.test_the_summary_names_verdict_exit_five_blockers_the_rest_and_the_full_file`). The bounded envelope itself stays with `bounded-results`.
- **REQ-23.** Building and checking tools run at any stage, so the user can explore. Only a tool that seals, freezes or releases has a stage check against `flow.stage`, and an out-of-order call fails it in the shape of REQ-5, with a reason and a next action. Source: owner, 2026-11-28 (`docs/contract/flow.md#decided-2026-11-28-stages-key-gates-and-the-freeze-digest`), `docs/architecture/data-flow.md#e-migrate`.
- **REQ-24.** The design-freeze gate records `flow.frozen` on a sealed version, with the evidence digest of its assessment. A freeze requires `evidence_sha256` and is refused when the evidence assessment refuses, and then it records no `flow.frozen`. Source: `docs/design-plan.md#steps-phased`, owner, 2026-11-28 (`docs/contract/flow.md#decided-2026-11-28-stages-key-gates-and-the-freeze-digest`).
- **REQ-26.** `flow.transition {to?, version?, decision?, approval?}` is the one way the flow moves. Which steps need an approval comes from the gate's `kind` in `flow.yaml` and its mode in `hw/policy.yaml`, and a plain edge needs no approval. A human gate is refused without an `approval` of channel `chat` or `app` with `by` and `quote`, unless its mode is `auto`, when the engine records `channel: auto`. Source: `docs/contract/flow.md#decided-2026-11-27-one-transition-tool`.
- **REQ-25.** A flow test advances a stage, writes its decision record and refreshes the selection digest through the services, with no hand edit of the record. Source: IR-083.
- **REQ-27.** The `design_freeze` and `release` gates always need the user's explicit approval and are never `auto`. A policy that gives either gate the mode `auto` is refused when it loads, and `default: auto` leaves both at `ask`. Any other gate may be `auto` when the policy cites the decision that set it (REQ-12). A test sets a mode through a test-only override that the engine's caller passes in, and `hw/policy.yaml` has no such field. Source: owner, 2026-11-28 (`docs/contract/flow.md#decided-2026-11-28-stages-key-gates-and-the-freeze-digest`, `docs/contract/policy.md#the-projects-policy-file`).

## Interfaces

- **MCP tools**, all Phase 3: `flow.transition` (planned), whose request the [decisions and approvals spec](decisions-approvals.md) changes in AP-9, and `policy.get` (proposed) and no MCP tool that changes the policy (spec 011, FR-018: `benchhand policy set` changes it). Phase 2 builds the services they call. `flow.advance`, `flow.record_decision` and `flow.record_provisional` are dropped.
- **CLI**, Phase 3: `benchhand policy get` and `benchhand policy set`.
- **Contracts:** `flow/flow`, `record/policy`, `policy/contribution`, `envelope/envelope` and `common/finding`, all read as they are on `main`. No contract changes here. `flow/flow`'s `reapproval_scope` belongs to the approvals spec.
- **Provider methods:** none. A policy provider's contribution is data.
- **Code:** a `flow` package in `packages/benchhand-core` (loader, interpreter, policy, merge, envelope), and `flow/flow.yaml`.

## Issue register

| Entry | Disposition | Block | Test |
|---|---|---|---|
| IR-001 | design-input | FE-5 | `test_an_approved_waiver_settles_a_process_check_fail_at_the_gate_and_the_same_fail_without_it_blocks` |
| IR-048 | design-input | FE-5 | `test_an_out_of_scope_obligation_blocks_no_gate_and_shows_an_info_row_while_a_production_design_still_blocks` |
| IR-061 | design-input | FE-9 | `test_under_key_approvals_the_detail_gate_closes_without_the_user_and_the_design_freeze_gate_asks` |
| IR-083 | already-covered | FE-13 | `test_a_stage_advances_and_its_decision_record_is_written_through_the_services_with_no_hand_edit` |
| IR-085 | already-covered | FE-3 | `test_a_yaml_error_is_a_finding_with_its_line_and_a_malformed_record_gives_status_error_with_findings` |

IR-083 and IR-085 are the plan's `c7q.2` and `c7q.4` (`docs/design-plan.md#steps-phased`).

| Entry | Deferred to | Why |
|---|---|---|
| IR-081 | `decision-records` | A check on the decision the engine writes. |
| IR-166 | `guide-service` | Its acceptance test is on the stage guides. |
| IR-173 | `evidence-assessment` | The use-case questions belong to the use-case assessment. |
| IR-175 | `guide-service` | The intent-stage questions are guide content. |
| IR-049 | `evidence-assessment` | The one service-class table is the assessment's. FE-5 reads it. |
| IR-086 | `version-snapshots` | Comparing with a freeze snapshot is versioning. FE-12 records the freeze it reads. |

## Prototype behaviour replaced

| Prototype | Inventory | Replaced by | Oracle tests |
|---|---|---|---|
| `stages.py` `stages`, the stage order | `docs/architecture/prototype-inventory.md#cad-record` | `flow/flow.yaml` stages and edges | the fixture `tests/fixtures/flow/prototype-412b5d9/flow.yaml` |
| `validate.py` `check_flow` | `docs/architecture/prototype-inventory.md#cad-record` | the interpreter's transitions | `reference/skills/cad-record/tests/test_validate.py#ValidateProject.test_only_the_users_approval_freezes_a_version_through_a_provisional_and_void_cycle` |
| `emit.py` `envelope` | `docs/architecture/prototype-inventory.md#cad-record` | the core envelope | `reference/skills/cad-record/tests/test_emit.py#EmitterTests.test_the_envelope_carries_status_findings_and_the_payload_untouched` |
| `emit.py` `verdict_of`, `describe` | `docs/architecture/prototype-inventory.md#cad-record` | `verdict` and the finding text | `reference/skills/cad-record/tests/test_emit.py#EmitterTests.test_a_finding_is_described_by_identity_subject_and_message`, `reference/skills/cad-record/tests/test_emit.py#EmitterTests.test_verdict_falls_back_to_ok` |
| `emit.py` `emit`, the compact summary | `docs/architecture/prototype-inventory.md#cad-record` | `guidance` and REQ-22 | `reference/skills/cad-record/tests/test_emit.py#EmitterTests.test_the_summary_names_verdict_exit_five_blockers_the_rest_and_the_full_file` |
| `skills/cad-flow/references/` "Gate control" prose | the reference map's `flow/flow.yaml` home | gates, VOID cascade and refusals | ported as flow tests |

The prototype's `emit.py` output modes (`--json`, `CAD_OUTPUT`, a terminal against a pipe) are CLI behaviour, not the envelope, and stay out.

## Non-goals

- The MCP tools and CLI commands that return the envelope: Phase 3.
- The stage guides (`flow/guides/*.md`) and `flow.guide`: the `guide-service` capability, not yet specced. FE-2 keeps the fixture's fragment names.
- Decision records, approval scopes and `changed_since_approval`: the [decisions and approvals spec](decisions-approvals.md).
- Running the checks that a gate reads: check orchestration, Phase 4.
- The bounded envelope with `truncated` and a retrieve handle: `bounded-results`.

## Open questions

| Question | Blocking | Blocks that wait |
|---|---|---|
| [`envelope-phase`](../architecture/capabilities.md#envelope-phase) | no | FE-3 builds the envelope in Phase 2 and leaves the tools to Phase 3 |

## Blocks

### FE-1: The flow loader

Size M. After CP-9.

**Scope.** Load `flow.yaml` with the strict YAML reader, validate it against `flow/flow`, check the in-file references of REQ-2, and check every standalone expression through the CEL adapter, collecting every issue with its location.

**Acceptance.** Loader tests: one refusal for each case of REQ-2; a typo in a guard and a non-`bool` `requires` reported together in one run, each with its path, line, column and caret; the fixture flow loads.

### FE-2: The real flow/flow.yaml

Size M. After FE-1 and CP-11.

**Scope.** Write `flow/flow.yaml` from the prototype fixture: every stage, the four single human gates, the staged gates at L1 to L4, the edges and `void_scope`, with `policy.mode` in the human requirements and the shipped rule lists under `rules`.

**Acceptance.** The flow loads with no issue. A test walks every edge of the fixture and finds the same edge in the flow.

### FE-3: The result envelope in core

Size S. Depends on `envelope-phase`, which this block settles by building the envelope in Phase 2 and leaving the tools to Phase 3.

**Scope.** A builder in `packages/benchhand-core` that makes a valid `envelope/envelope` for each status, puts the first actionable finding first (REQ-22), and turns a parse error or a malformed record into findings.

**Acceptance.** Envelope tests:

- each status with its required parts, and a refused envelope without `next_actions` refused by the contract;
- the IR-085 test, whose YAML-error finding names the offending value in its message;
- a check result with an info finding and a blocking one lists the blocking one first and names it in `guidance`.

### FE-4: The interpreter, its transitions and refusals

Size L. After FE-2, FE-3 and AP-1.

**Scope.** The state machine of REQ-5 to REQ-7:

- read the record, validated first;
- refuse an out-of-order transition with a reason and a next action;
- run both gate kinds, and leave a gate open on an empty or declined answer;
- record decisions through AP-1, and write `flow.stage` through the record store.

**Acceptance.** Transition tests for REQ-26: a plain edge moves with no approval; a human gate without an approval is refused, and under `auto` it closes with `channel: auto`. The plan's flow tests at `docs/design-plan.md#verification` and `docs/design-plan.md#verification`: an out-of-order transition refused with its reason and next action, an empty or declined answer that leaves the gate open, and a PROVISIONAL without passing fast checks refused. A staged-gate test where the full check runs on the provisional version, and a full check on another version is refused.

### FE-5: Gate obligations from the evidence assessment

Size M. After FE-4. Needs `evidence-assessment` (Phase 1, partial) to apply scoped dispositions and the service-class scope.

**Scope.** Gate `requires` read the evidence assessment's per-obligation outcomes and the service-class scope, and the gate reports an out-of-scope obligation as an info finding.

**Acceptance.** The IR-001 and IR-048 tests in the table above. A test that the gate takes its class list from the evidence assessment's table (IR-049). A gate test where an UNKNOWN obligation never passes and a packet of passes and not-assessed checks gives not_assessed.

### FE-6: The VOID cascade

Size M. After FE-4 and AP-1.

**Scope.** Evaluate `void_scope` for each later stage on a VOID, reopen the voided stage and the selected ones, and record the interpreter's own VOID after a failing full check.

**Acceptance.** The plan's cascade test (`docs/design-plan.md#verification`): a VOID at the parts gate reopens parts and the stages `void_scope` selects, and leaves the earlier stages. A failing full check writes one VOID decision that cites the provisional one.

### FE-7: Gate modes, rigor and policy changes

Size M. After FE-4, FE-8 (the rigor union the regulated gate reads) and AP-1.

**Scope.** Read `hw/policy.yaml`, apply each gate's mode, evaluate the rigor lists under `regulated`, and record a policy change as a decision through a policy service that the Phase 3 tools and CLI call.

**Acceptance.** Policy tests:

- with no policy file, every gate asks;
- `chat` and `auto` each close a gate through their channel;
- a relaxation without its decision is refused;
- a policy change writes a decision record (`docs/design-plan.md#verification`);
- a regulated record with an unmet rigor message fails its gate.

### FE-8: Merging contributed rule lists and gate requirements

Size M. After FE-1 and CP-11.

**Scope.** The merge of REQ-15, the contributed gate requirements of REQ-16, and the out-of-domain handling of REQ-17, on the compiled bundles.

**Acceptance.** The merge cases of `tests/test_policy_contract.py` run on the engine's merge instead of the stand-in. Tests:

- each reserved value passes to the next list;
- a contributed list whose last choice isn't its kind's no-match value is refused at load;
- a later list keeps an earlier list's rigor message;
- a requirement that names an undeclared gate is refused;
- an out-of-domain fidelity and handler id each give UNKNOWN with a finding.

### FE-9: Middle gates without the user under the key-gates profile

Size S. After FE-7.

**Scope.** Close a middle gate on a passing full check under `auto`, citing the relaxation decision and the full-check packet. Refuse `auto` at the `design_freeze` and `release` gates (REQ-27), and give tests the override.

**Acceptance.** The IR-061 test in the table above. Policy tests for REQ-27:

- a policy that gives `design_freeze` or `release` the mode `auto` is refused at load;
- `default: auto` leaves both asking and any other gate closing under `auto`;
- the test-only override sets a mode in a test, and no `hw/policy.yaml` field does.

### FE-10: Next actions from the gate state

Size M. After FE-4.

**Scope.** Derive `next_actions` from the gate state as REQ-20 says, and fill the arguments the server knows. The open-gate entry follows REQ-20.

**Acceptance.** Tests:

- a human gate refused without an approval names `flow.transition` to that gate, with `needs_user` true;
- a transition past a missing step names that step's `flow.transition` call first;
- a passing fast check on a staged gate names the provisional step, `flow.transition` with its `version`, and `needs_user` false.

### FE-11: Tool calls against flow.stage

Size S. After FE-4.

**Scope.** A stage check that the Phase 3 and Phase 4 tools which seal, freeze or release call first (REQ-23). Building and checking tools don't call it.

**Acceptance.** A test where a seal, freeze or release call at the wrong stage is refused with a reason and a next action, and the same call at its stage passes. A test where a build call and a check call run at every stage and are never refused for it.

### FE-12: The design freeze

Size M. After FE-5. Needs `version-snapshots`. The freeze records `flow.frozen` on a version sealed under `.benchhand/sealed/versions/<V>/`, as [ADR-0023](../adr/0023-storage-layout.md) places it; the code writes `hw/` until bead `bhn-aef` renames the record folder to `design/`.

**Scope.** On the design-freeze approval, record `flow.frozen` on the sealed version with the assessment's evidence digest, and refuse the freeze when the assessment refuses (REQ-24).

**Acceptance.** A freeze test that seals a version and records its digest, and one where a refused assessment refuses the freeze, names the refusal and records no `flow.frozen`. Before the design-freeze approval, `flow.frozen` is unset, so versioning finds no freeze and no built version stands in for one (IR-086).

### FE-13: The flow end to end through the services

Size M. After FE-6, FE-7 and FE-10. Needs SI-3, the selection refresh, for the selection digest.

**Scope.** An end-to-end flow test from GROUND to LAYOUT on a synthetic record, through the engine's services only.

**Acceptance.** The IR-083 test in the table above, which also refreshes the selection digest.

### FE-14: A version frozen through a provisional and VOID cycle

Size S. After FE-6 and FE-12.

**Scope.** No new code: a flow test across the provisional step, the VOID cascade and the design freeze, on the blocks that build each one.

**Acceptance.** A ported `reference/skills/cad-record/tests/test_validate.py#ValidateProject.test_only_the_users_approval_freezes_a_version_through_a_provisional_and_void_cycle` case: only the user's approval freezes a version through a provisional and VOID cycle.
