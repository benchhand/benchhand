<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Quickstart: validating the flow engine and gate policy

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Data model**: [data-model.md](data-model.md)

Each scenario below names its commands and expected outcomes, not code. The test files are the ones in
[plan.md, Project Structure](plan.md#source-code-repository-root). Every record a test uses is synthetic.

## Prerequisites

- The tools that `mise.toml` pins: `mise install`.
- The Python workspace: `uv sync --all-packages`.
- The TypeSpec toolchain: `pnpm --dir contracts install --frozen-lockfile`.
- For scenarios 2 to 10 with real type checks: spec 002's CEL host adapter and the shipped bundles. Without them,
  the tests run on the syntax-only stand-in, and the type-check cases are skipped with a reason naming spec 002.

## 1. The contracts compile, and the key-gate rule is in the schema (B1; FR-027, FR-045)

```sh
task contracts
task contracts-drift
uv run pytest tests/test_flow_contract.py tests/test_policy_contract.py tests/test_flow_activation_contract.py
```

Expected:

- `flow/flow.schema.json` is `0.2.0` and has `stage_checks`. The prototype fixture still validates.
- `record/policy.schema.json` is `2.0.0`. A policy with `gates.design_freeze.mode: auto` or
  `gates.release.mode: auto` is refused, and `default: auto` with its decision is accepted.
- `flow/activation.schema.json` exists. Every variable that the fixture's expressions and rule lists read is
  declared in it.
- `task contracts-drift` reports no difference.

## 2. A broken flow fails at load with every issue located (B2; US2; FR-003, FR-004, SC-003)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_loader.py
```

Expected:

- Copies of the fixture seeded with a duplicate key, two gates with one id, an edge naming an undeclared gate and
  a literal `"none"` in the flow's fidelity list are each refused, with path, line, column and caret.
- One copy with a guard typo and a requirement that gives a number reports both issues in one load. The number
  case needs spec 002's adapter.
- Loading with no CEL host refuses with `flow.load.cel_unavailable`.

## 3. The shipped flow reproduces the prototype graph (B3; FR-002, SC-002)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_shipped_flow.py
task test-wheel
```

Expected:

- The shipped flow loads with 0 issues.
- Every stage, gate, edge and the VOID scope of `tests/fixtures/flow/prototype-412b5d9/flow.yaml` is in it.
- Every human requirement reads `policy.mode`.
- The wheel check loads the shipped flow from an installed wheel, outside the checkout.

## 4. Gate modes and the key gates (B4; US5; FR-025 to FR-031, SC-005)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_policy.py packages/benchhand-core/tests/record/test_record_validate.py
```

Expected:

- With no policy file, every gate reads `ask` and the rigor `standard`.
- A relaxation without its decision is refused at load, and so is `auto` on design freeze or release, through a
  gate entry or the test-only override.
- Under `default: auto`, design freeze and release read `ask`, with source `key_gate`.
- A change through the policy service writes a decision record.
- Validation reports a gate decision with channel `auto` on design freeze or release (FR-034).

## 5. Transitions and VOIDs (B5; US1, US3; SC-001)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_transition.py
```

Expected:

- A plain edge moves at once.
- A skipped gate, and a human gate without an approval, are refused with a reason and a next action, and the stage
  doesn't move.
- An empty, blank or declined answer records nothing.
- A staged gate goes through provisional, full check and human approval on one version. A full check on another
  version doesn't count.
- A failing full check records one VOID. The voided stage and the stages that `void_scope` selects reopen, and
  earlier ones keep their state.

## 6. Obligations and the merge (B6; US4, US8; SC-004)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_obligations.py packages/benchhand-core/tests/flow/test_merge.py
```

Expected:

- A fail settled by an approved waiver doesn't block, and the same fail without it does.
- An unknown obligation never passes, and passes with not-assessed checks aggregate to not_assessed.
- The out-of-scope information row appears only once spec 007's `scope.in_scope()` lands. Until then the test is
  skipped with a reason that names spec 007's B1.
- Contributed lists run in ascending provider name, then the flow's list. Rigor is the union, and no contribution
  waives a flow message.

## 7. Next actions (B7; US6; SC-007)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_next_actions.py
```

Expected: after a refusal, the first next action is the missing step's transition call; a passing full check
lists the human gate with `needs_user` true; passing fast checks list the provisional step with its version and
`needs_user` false.

*Amended 2026-12-20.* The suite is a table of distinct guidance and refusal cases (18 literal guidance rows and one
literal row per distinct refusal; every refusal row pins its output and every emitted transition is replayed once on
a fresh copy), not every gate state at 100% (SC-007).

## 8. The stage check (B8; US7; SC-008)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_stage_check.py packages/benchhand-core/tests/middleware/test_policy_step.py
```

Expected:

- With the release gate approved, across all 13 stages `seal` is allowed from `layout` on, `freeze` only at
  `design_freeze` and `release` only at `release`. Every other ask is refused with a reason and a next action.
- At `release` without the release gate's approval, a `release` ask is refused, and the first next action is the
  release gate's transition with `needs_user` true (FR-057).
- There is no rule for class `none`.
- An unreadable record or an absent `stage_checks` refuses.
- Spec 011's policy-step tests pass with `FlowStageCheck` in the slot.

## 9. The design freeze (B9; FR-047 to FR-049)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_freeze.py
```

Expected:

- The design-freeze approval with a passing assessment writes `flow.frozen` with the sealed version, its manifest
  sha256, the decision and the evidence sha256.
- A refusing assessment refuses the freeze, names the refusal and writes no marker.
- A version that went through a provisional step and a VOID is frozen only by the user's approval.

## 10. End to end, with no hand edit (B10; US9; SC-006, SC-009, SC-011)

```sh
uv run pytest packages/benchhand-core/tests/flow/test_end_to_end.py
```

Expected:

- A synthetic record goes from `ground` to a frozen version through the services only, with a provisional and
  VOID cycle on the way.
- The test deletes the state database and every cache mid-flow, and the stage, every gate decision and the policy
  read back unchanged.
- The selection-digest hook is called at each stage advance. IR-083 closes once spec 22's refresh replaces the
  hook.

## 11. The phase gate: a copy of a real record

Copy the public lamp-arm record into a scratch directory (`mktemp -d`), never into the repository, and run the
engine on it with the dev tool:

```sh
uv run python -m flow_run --record-copy "$copy"
```

It does the following:

- load the shipped flow and read the effective policy;
- ask the stage check about `seal`, `freeze` and `release` at the record's stage;
- derive the next actions from its gate state.

Expected: no exception, every refusal carries a reason and a next action, and the record's files are unchanged
unless a transition was asked for. The output goes into `docs/phases/phase-2-flow-engine.md`. Phase 3 runs the
same tool with `--through-chain`, and Phase 4 with the late facts' producers.

## 12. Phase 3: the flow tools through the chain (B11)

```sh
uv run pytest packages/benchhand-core/tests/api/test_flow_tools.py
task capabilities
```

Expected:

- Each flow tool's descriptor passes spec 011's descriptor check.
- `policy.set` is never registered as an MCP tool, and no MCP tool writes `hw/policy.yaml`.
- A refused transition returns an envelope with status `refused`, not a raised error.
- The catalogue entries use spec 011's vocabularies (SC-010).
