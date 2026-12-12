<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Flow engine and gate policy

**Branch**: `specs/001-flow-engine-gate-policy` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/001-flow-engine-gate-policy/spec.md`, owner's list item 14. Clarify
signed off by the owner on 2026-11-28.

## Summary

The flow engine makes the design process data. It loads `flow.yaml`, refuses an out-of-order step with its reason
and the step that comes first, and becomes the normal writer of the stage and the gate decisions. The plan builds
it in this order:

1. The contracts: a stage-check slot in the flow definition, the activation models that type every flow slot,
   and a policy contract that refuses `auto` on the design-freeze and release gates. Spec 002 blocks on the
   activation models, so this block lands first and alone.
2. The loader, which reports every issue of a broken flow in one pass, with its path, line, column and caret.
3. The shipped flow, which reproduces the prototype's graph at `412b5d9`.
4. The policy service, the transitions with their VOIDs, the gate obligations and the rule-list merge.
5. The next actions, the stage check that spec 011's policy step calls, and the design freeze.
6. The end-to-end flow test, from `ground` to a frozen version with no hand edit.

All of that is Phase 2, as services in `benchhand_core.flow`, with no MCP tool (spec assumption "Phases").
Phase 3 declares the three flow tools as spec 011 descriptors, adds their contracts and binds their bodies
through spec 011's chain (B11). Phase 4 swaps in the producers of the late facts (FR-060).

Two unwritten specs sit on the path: the approvals spec (list item 16) and the selection spec (list item 22).
Both depend on this one, and this one needs a piece of each. The lead settled both (001-Q1, 001-Q6): each
delivers its piece as an early feature, and this plan stubs those pieces and names the swap points (M1, M9).

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand-core/pyproject.toml`; ruff `target-version =
"py312"`, `pyproject.toml:31`). TypeSpec for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- `benchhand-contracts`: the generated pydantic models of `flow/flow`, `flow/rules`, `record/policy`,
  `policy/contribution`, `record/decision`, `record/product`, `record/evidence-assessment` and
  `envelope/envelope`, and the runtime validator.
- PyYAML and pydantic v2, both already in core. The strict YAML loader in `benchhand_core.record.formats`
  already refuses a duplicate key with its line (`formats.py:43`).
- Spec 002's CEL host adapter (`load`, `check`, `program`, `eval`, `identity`) on `cel-expr-python`, its rules
  bundles and its scope files. `cel-expr-python` is a dev dependency on `main` at `bb817137`, and spec 002 makes it a runtime one.
  Spec 002 sets no CEL cost budget (002, Assumptions), and FR-063 sets no activation-list bound, so
  `cel-expr-python`'s own iteration budget stops a long comprehension.

  Superseded by security cut S23 (bead `bhn-5wqf.23`). History: "Spec 002 sets no CEL cost budget (002,
  Assumptions), so FR-063 bounds the activation lists instead."
- The record service on `main`: `record.store` (read, write, `save_decision`), `record.evidence.assess`, the
  acceptance digest in `record.evidence.digest` and the fingerprints in `record.evidence.fingerprints`.
- Spec 011's `StageCheck` protocol in `benchhand_core.middleware.policy` (its B4).

No new third-party dependency.

**Storage**: none of its own. The stage and the frozen marker live in the product record (`flow.stage`,
`flow.frozen`, `contracts/record/product.tsp:50`). The gate decisions are decision records. The policy is
`hw/policy.yaml`. Nothing goes into `state.sqlite` or a cache (constitution VI, SC-009). The record folder is
`hw/` until bead `bhn-aef` renames it to `design/` (spec assumption; Complexity Tracking).

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/flow/`, one file per story (see Project Structure);
- a wheel check in `packages/benchhand-core/tests/test_core_wheel.py` that the shipped flow loads from an
  installed wheel, outside the checkout;
- contract tests in `tests/`: `test_flow_contract.py`, `test_policy_contract.py` and a new
  `test_flow_activation_contract.py`;
- in Phase 3, one API test through spec 011's chain, `packages/benchhand-core/tests/api/test_flow_tools.py`.

The prototype has no flow engine: its gates were prose, and its agent wrote the stage by hand. These prototype
cases guard behaviour the engine keeps, and are ported as engine tests:

- `reference/skills/cad-record/tests/test_validate.py:454`: only the user's approval freezes a version, through
  a provisional and VOID cycle (FR-049), into `test_freeze.py`;
- `test_validate.py:758` and `:771`: an accepted decision approves, and a missing or malformed one never does
  and says why (FR-018), into `test_transition.py`;
- `reference/skills/cad-record/tests/test_release.py:966`: a freeze on a proposed decision refuses the release
  (FR-049), into `test_stage_check.py`;
- `reference/skills/cad-record/tests/test_evidence.py:133`, `:158`, `:189` and `:194`: an incomplete packet is
  unknown, not-assessed never becomes pass, and the gate names each not-assessed obligation (FR-021), into
  `test_obligations.py`;
- `test_evidence.py:753`: an unknown service class blocks the release (FR-020), into `test_obligations.py`.

The fixture `tests/fixtures/flow/prototype-412b5d9/` is the graph oracle (FR-002, SC-002). The merge cases of
`tests/test_policy_contract.py:139` to `:258` run on `main` on the test stand-in in `tests/rule_lists.py`. They move
to `test_merge.py` and run on the engine's merge, and the stand-in's merge is deleted, so no test checks a stand-in
against itself.

**Target Platform**: wherever the core runs: macOS and Linux natively, and Windows through the container. The
engine is pure Python.

**Project Type**: a library module of `benchhand-core`, with packaged data (the shipped flow) and contract changes.

**Performance Goals**: loading the shipped flow under 1 s, done once per server start; a transition under 100 ms
without the evidence assessment, inside the host's synchronous budget with it (spec assumption "Transitions are
synchronous"). Both are estimates, measured in the tests and reported in the phase doc.

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:42`): `C901` at most 10 (`max-complexity = 10`), and `PLR0912` (12),
  `PLR0915` (50) and `PLR0913` (5) at ruff's defaults. The interpreter is a set of small functions over one
  `TransitionState`, so no function takes more than five arguments (research R9).
- `just typecheck` must report no errors.
- Phase 2 has no server, so no MCP tool and no flag.
- A stage check that can't evaluate refuses, and so does a loader without a CEL host (constitution V).

**Scale/Scope**: 13 stages, 8 gates and 12 edges in the shipped flow; four rule lists; a project holds tens of
gate decisions. Three tools in Phase 3.

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The stage moves only through the transition service, which Phase 3 exposes as `flow.transition` (FR-008). `policy.set` is an admin command the user runs, never an MCP tool (FR-050). Guidance comes from the next actions the engine derives (FR-038). |
| II. Contracts have one source | Pass | Every new or changed shape is TypeSpec under `contracts/` (B1, B11). The Phase 2 transition service takes the generated `GateDecisionRequest` until spec 16's transition request exists, so no shape is copied (research R7). |
| III. Every integration is a provider | Pass | Policy providers contribute rule lists and requirements as data, loaded by spec 002's host from the provider's package (002, FR-039). The engine imports no provider and no kernel. |
| IV. Flow is data, rules are CEL, gates guide | Pass | `flow.yaml` holds the graph and the stage-check conditions (FR-001, FR-045). Every condition is CEL, checked at load (FR-004). Design freeze and release always ask (FR-027). Only seal, freeze and release are stage-checked (FR-043). No token or identity check. |
| V. Results are honest | Pass | Unknown never passes (FR-021, FR-022). A stage check that can't evaluate refuses (FR-045). A loader without a CEL host refuses (research R6). A freeze needs its evidence digest (FR-047). |
| VI. Record is the truth | Justified | The stage, decisions and policy live in the record, and the gate state is derived from them (research R10, SC-009). The record folder is `hw/` until `bhn-aef`; see Complexity Tracking. |
| VII. STEP AP242 | Not applicable | No geometry or exchange format is involved. |
| VIII. Rewrite to the prototype's behaviour | Pass | The shipped flow reproduces the prototype graph at `412b5d9` (FR-002). Nine oracle cases are ported as tests, and `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | Synthetic records only. The merge tests move off the stand-in onto the real merge. The CEL stand-in is test-only and is never what a test asserts on. |
| X. Public by default | Pass | Synthetic test data, no home paths, SPDX headers on every new file. |
| Constraints | Pass | Python in `benchhand-core`, ruff limits (research R9), pyright, no flag (Phase 2 has no surface; the Phase 3 tools ship with the server), `just check` before merge. |

No principle fails.

## Project Structure

### Documentation (this feature)

```text
specs/001-flow-engine-gate-policy/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
├── quickstart.md    # Phase 1
└── checklists/
```

There is no `contracts/` folder under the spec. Shapes have one source, `contracts/` at the repository root
(ADR-0017), and the section [Contracts](#contracts-typespec-under-contracts) lists what this plan adds there.

### Source code (repository root)

```text
contracts/
├── main.tsp                         # imports the new files
├── flow/
│   ├── flow.tsp                     # changed (B1): stage_checks and FlowStage.outputs
│   ├── activation.tsp               # new (B1): Flow.Activation, the variables of every flow slot and list kind
│   └── transition.tsp               # new (B11): Flow.Transition, the transition tool's input and payload
├── policy/
│   └── effective.tsp                # new (B11): Policy.Effective, the policy.get and policy.set contracts
└── record/
    └── policy.tsp                   # changed (B1): 2.0.0, auto refused on design_freeze and release

packages/benchhand-core/src/benchhand_core/flow/
├── __init__.py                      # FlowEngine, load_flow, the public names
├── data/                            # the shipped flow: flow.yaml, four .celpolicy lists and their bundles
├── cel.py                           # FlowCel protocol (check, eval), CelHostUnavailable (swap: spec 002's adapter)
├── locate.py                        # YAML node marks: path, line, column and caret of a value
├── limits.py                        # the FR-063 bounds, one module of constants
├── loader.py                        # structure, cross-references, standalone checks, contributions
├── definition.py                    # LoadedFlow, the checked in-process view of one flow
├── boundary.py                      # the write boundary, on one record transaction (FR-061; security cut S13)
├── files.py                         # contained file access: the plain read path (FR-062; security cut S13)
├── legacy_settle.py                 # deleted by security cut S26 (bhn-5wqf.26); History: settled an earlier release's flow commits once (FR-061; S12, S13)
├── policy.py                        # PolicyService: effective modes, the key-gate rule, set()
├── decisions.py                     # DecisionWriter protocol and the record-service writer (swap: spec 16)
├── facts.py                         # FactReader: the late facts' read interface (FR-060; swap: Phase 4)
├── activation.py                    # builds the Flow.Activation instance for each slot
├── gates.py                         # gate state from decision records, the VOID scope
├── obligations.py                   # gate obligations from the evidence assessment
├── merge.py                         # rule-list composition by kind, contributed requirements
├── transition.py                    # the transition service
├── next_actions.py                  # next actions from the gate state
├── stage_check.py                   # FlowStageCheck, spec 011's StageCheck
├── freeze.py                        # the frozen marker, its reader and its evidence digest
└── findings.py                      # the engine's stable finding codes

packages/benchhand-core/src/benchhand_core/record/rules/decisions.py   # FR-034: auto on a key gate

packages/benchhand-core/tests/flow/
├── conftest.py                      # synthetic records; the test-only CEL stand-in
├── test_loader.py                   # US2
├── test_shipped_flow.py             # FR-002, SC-002
├── test_policy.py                   # US5
├── test_flow_write.py               # FR-061, SC-012 (security cut S13)
├── test_legacy_settle.py            # deleted by security cut S26 (bhn-5wqf.26); History: FR-061, the saved trees of an earlier release's flow state
├── test_transition.py               # US1, US3
├── test_transition_integration.py   # the public transition over next actions, obligations and the merge
├── test_obligations.py              # US4
├── test_merge.py                    # US8, the cases moved from tests/test_policy_contract.py
├── test_next_actions.py             # US6
├── test_stage_check.py              # US7, SC-008
├── test_freeze.py                   # US7, FR-047 to FR-049
└── test_end_to_end.py               # US9, SC-006, SC-009
packages/benchhand-core/tests/api/test_flow_tools.py      # Phase 3, through spec 011's chain
tools/flow_run/                                           # dev tool, not packaged: the phase gates' record-copy run

tests/test_flow_contract.py, test_policy_contract.py, test_flow_activation_contract.py
docs/contract/flow.md, policy.md, versioning.md          # the contract changes and their notes
```

*Superseded by security cut S13:* `files.py` holds the confined file access, as the plain contained read.
`test_flow_write.py` tests the boundary. Superseded by security cut S26 (bead bhn-5wqf.26): the settler and `test_legacy_settle.py` are deleted.
History: `test_legacy_settle.py` tests the settler on saved trees.

History: `boundary.py  # the write boundary and confined file access (FR-061, FR-062)` and
`test_write_boundary.py  # FR-061, FR-062, SC-012`.

**Structure decision**: the engine is a module of `benchhand-core`, whose package description already names the
flow engine (`packages/benchhand-core/pyproject.toml:6`). The shipped flow is package data of that module
(research R1). The `benchhand policy` commands are spec 009's, in `packages/benchhand/src/benchhand/cli.py`, over
the policy service. No new package.

## Contracts (TypeSpec under `contracts/`)

The fields are in [data-model.md](data-model.md); this section lists the models, their files and their versions.

**Changed** (this spec owns them):

1. `contracts/flow/flow.tsp`, namespace `Flow.Flow`, root `Flow`: `0.1.0` to `0.2.0`, still provisional.
   - Add the optional `stage_checks`, with one CEL expression for each of `seal`, `freeze` and `release`. Each is
     evaluated against `Flow.Activation.StageCheckActivation` and says whether a tool of that class may run at
     the current stage (FR-045). The field is optional so that the prototype fixture stays valid. A flow without
     it refuses every seal, freeze and release.
   - Add the optional `outputs` to `FlowStage`: the record documents the stage produces, which spec 007's
     validate reads (FR-058, lead 001-Q5).
   - Additive, so a minor bump. **Migration note**: none. No flow file exists outside this repository, and the
     fixture stays valid.
2. `contracts/record/policy.tsp`, namespace `Records.Policy`, root `Policy`: `1.1.0` to `2.0.0`.
   - `gates.design_freeze.mode` and `gates.release.mode` refuse `auto` (FR-027). `default: auto` stays valid,
     and the engine reads it as `ask` for those two gates.
   - The description states the key-gate rule.
   - It refuses instances that 1.1.0 accepted, so a major bump (`docs/contract/versioning.md`, "Version bumps").
     **Migration note**: migration writes no policy file (spec, Current state), so only a hand-written file can
     hold such a mode. Loading it gives a finding that names the gate, and the user sets it with
     `benchhand policy set`.

**New** (this spec):

3. `contracts/flow/activation.tsp`, namespace `Flow.Activation`, provisional `0.1.0`. It holds the variables
   each flow slot and each rule-list kind sees. Spec 002's scope files point at these models (002, FR-001 and
   FR-014), so **this is the first deliverable** (M3). The models are:
   - `GateActivation` for gate requirements;
   - `EdgeActivation` for edge guards;
   - `VoidScopeActivation` for the VOID scope;
   - `StageCheckActivation` for the stage checks, with the gate state so the release check reads the release
     gate's approval (FR-057);
   - `ChecksByIterationActivation`, `DispatchActivation`, `FidelityActivation` and `RigorActivation` for the
     four rule-list kinds;
   - `RecordFacts`, the record facts the shipped flow reads, with the profile-check findings (FR-059).

   A late fact (the concept handoff, the light reviews and the critique verdicts) is an optional field, and the
   shipped flow guards it with `has()` (FR-060; ledger 002-M3).

   The approval-scope selector's scope belongs to the spec that owns scoped re-approval (002, Assumptions), so it
   is not here. Every model is sealed and has one shape per node, as ADR-0020's structural scopes require.
   Where a slot reads a record node as it is, such as an obligation, it references that node's contract instead
   of copying it.
4. `contracts/flow/transition.tsp`, namespace `Flow.Transition`, provisional `0.1.0` (B11, Phase 3).
   - `TransitionInput is Flow.Flow.TransitionRequest`, the approvals spec's request (AP-9), carrying the
     `x-tool` descriptor `const` for `flow.transition`.
   - `TransitionPayload`: `stage_before`, `stage`, `gates` (a list of `GateState`) and `decisions_written`.
   - `GateState`: `gate`, `state`, which is one of `open`, `provisional`, `full_passed`, `approved` and `void`,
     and the optional `version`. Spec 008's `GuidePayload.open_gates` references it (008 bead `bhn-c1dt`).
5. `contracts/policy/effective.tsp`, namespace `Policy.Effective`, provisional `0.1.0` (B11, Phase 3).
   - `PolicyGetInput is Tool.Descriptor.NoArguments`, carrying the `policy.get` descriptor.
   - `EffectivePolicy`: `gates`, a map from gate id to `{mode, source, decision?}`, where `source` is `gate`,
     `default`, `key_gate` or `no_policy`; `default`; `rigor`.
   - `PolicyChangeRequest` holds exactly one change: a gate and its mode, the default mode, or the rigor. It also
     holds the decision that records a relaxation, and the user's words, which the decision record quotes. It
     carries the `policy.set` descriptor (lead 001-Q3).
   - `PolicyChangePayload`: `policy`, the `EffectivePolicy` after the change, and `decision`, the id written.

Spec 008 owns `flow.guide` and `contracts/flow/guide.tsp` (lead 001-Q2), so this plan adds no guide contract.

**Proposed by the 2026-11-30 hybrid amendment** (not made until the owner approves): the per-file changes in
[docs/contract/flow-hybrid-delta.md](../../docs/contract/flow-hybrid-delta.md), for the phases, `asks_user`,
the expected checks, commitments, findings with dispositions, trials and the profile identity (spec FR-066 to
FR-075). The new task beads they need are listed in the spec's amendment section.

Each provisional contract stays at 0.x while benchhand is pre-release, as spec 011's do. A break bumps the minor
version, and registration gates on the compatible version (ADR-0026, cut 13). *Superseded: the earlier plan promoted
each to `1.0.0` when spec 24 registered the tools in Phase 3.*

**Changed, in contracts other specs own** (requested here, made in the owning spec's contract task):

| File | Change | Owner | Version |
| --- | --- | --- | --- |
| `contracts/flow/flow.tsp` | `TransitionRequest {to?, version?, decision?, approval?}` replaces `GateDecisionRequest` | approvals spec, item 16 (AP-9) | minor, provisional |
| `contracts/record/decision.tsp` | a gate decision names the transition it approves (`from`, `to`), and cites the relaxation decision, the full-check packet and the decision that accepts unproved intervals | approvals spec, item 16 (AP-1) | minor |
| `contracts/record/decision.tsp` or a new file | a decision kind for a policy change (FR-030) | approvals spec, item 16 | minor |
| the IR-049 service-class table | one contract-defined table of classes and rule dispositions, read through `scope.in_scope()` | spec 007 (lead 001-Q4; 007 FR-032, FR-033) | new |

**Generated** (never written): the pydantic models and TypeScript types of every file above, their reference
pages and, once spec 011's tools target exists, the registry entries and bundled tool schemas.

## Build order and phases

Each block is a label on its task beads at the tasks step. A block that needs another spec's piece waits on it
through a `related` link with a stub and a swap bead (beads ledger rule); the one hard cross-spec edge is spec
011's stage-check swap `bhn-ibwg` on B8.

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Flow contracts** (first deliverable) | 2 | nothing | none |
| **B2. Loader** | 2 | B1; spec 002's adapter `check` (002, FR-026) and bundle verification (002, FR-024, FR-039); spec 008's read-error finding (008, FR-035) | `CelHostUnavailable` refuses every load with `flow.load.cel_unavailable`. Tests use a test-only stand-in that checks syntax only. **Swap**: `FlowCel` takes spec 002's adapter; the type-check cases, such as a requirement that gives a number, run from then on. YAML errors use `record.formats.FormatError` as a finding; **swap** to spec 008's read-error finding, and the disclosure cases of FR-064 rerun on it. |
| **B3. Shipped flow** | 2 | B1, B2; spec 002's B8, which writes the shipped lists and bundles (002, FR-021; ledger 002-M1) | Without shipped bundles, the loader refuses in production; tests load with the stand-in. B3 publishes the guide fragment names, checked against `FlowGuideFragment`'s pattern, so spec 008 can write the files (critique C2). **Swap**: once spec 008's guide files land, a test resolves every fragment to a packaged file. |
| **B4. Policy service and write boundary** | 2 | B1, B2; the approvals spec's contract feature, for its decision writer (AP-1; lead 001-Q1); spec 003's project lock (003, FR-069) and spec 005's record transaction (005, FR-081) | `DecisionWriter`'s default renders the decision through `record.store`. **Swap**: spec 16's writer. The boundary calls the project lock and the record transaction directly and starts after they land; no stub (ADR-0026). |
| **B5. Transitions and VOID** | 2 | B2 to B4; the approvals spec's contract feature, for the gate-decision fields (M1; lead 001-Q1); spec 003's version snapshots (003, FR-016, Phase 2 service) | A gate decision's transition is the one edge through its gate, until spec 16 adds the field. Versions are read as the evidence service reads them on `main` (`record/evidence/reader.py`, into `built.py`'s types); **swap** to spec 003's sealed-version reader. The late facts come through `FactReader`, which reads none until Phase 4; **swap** to their producers. |
| **B6. Gate obligations and merge** | 2 | B5; spec 002's `eval` and bundles; spec 007's B1, the IR-049 table and `scope.in_scope()` (lead 001-Q4) | Without the table, no obligation is out of scope. FR-020's information row isn't produced, IR-048 stays open, and nothing passes that shouldn't. **Swap**: `scope.in_scope()`. |
| **B7. Next actions** | 2 | B5 | none. The shape is `EnvelopeNextAction` on `main`. |
| **B8. Stage check** (early deliverable for spec 011) | 2 | B3, B5's release step, B7; spec 011's `StageCheck` protocol (011, B4) | If spec 011's B4 hasn't merged, the check is a function with the protocol's declared signature (critique C2). **Swap**, in spec 011's bead `bhn-ibwg`: `ChainSlots.stage_check` takes `FlowStageCheck`, and spec 011's policy-step tests rerun against it. |
| **B9. Design freeze** | 2 | B5, B8; spec 003's seal service, presence check and collision check | as in B5 |
| **B10. Integration and end to end** | 2 | B4 to B9; the selection spec's early digest refresh (M9; lead 001-Q6) | The refresh is a hook that the test sees called. IR-083's acceptance (SC-011) completes when spec 22's refresh lands. |
| **B11. Flow tools** | 3 | spec 011's B1 to B4; the approvals spec's `TransitionRequest` (AP-9); spec 008's envelope builder (008, FR-034) | none: Phase 3 starts after these. Spec 009's commands and spec 24's registration are downstream of B11 (critique C3). |

What each block holds:

- **B1**:
  - `flow/flow` 0.2.0 with `stage_checks` and `FlowStage.outputs`;
  - `flow/activation` 0.1.0;
  - `record/policy` 2.0.0;
  - the contract tests, `docs/contract/flow.md`, `policy.md` and `versioning.md`'s entries.
- **B2**:
  - `locate.py`, `limits.py`, `cel.py`, `loader.py` and `definition.py`;
  - the refusals of FR-003 and FR-006;
  - the one-pass report of FR-004, with path, line, column and caret, after one structural finding stops an
    unparsable file;
  - rule lists only from verified bundles (FR-005);
  - every record validated before it enters an evaluation (FR-007), through the record service;
  - the bounds of FR-063 and the disclosure rule of FR-064.
- **B3**:
  - `flow/data/flow.yaml`, with every stage, gate, edge and the VOID scope of the fixture;
  - human requirements that read `policy.mode` (FR-002);
  - the shipped stage checks of FR-046 and FR-057;
  - the stage outputs of FR-058 and the profile placement of FR-059;
  - the `has()` guards of FR-060;
  - the `rules` entries that name spec 002's four lists and bundles, which B3 doesn't author;
  - `test_shipped_flow.py` and the wheel check.
- **B4**:
  - `boundary.py`, `policy.py` and `decisions.py`;
  - FR-025 to FR-031: modes, the default, rigor, relaxation citations, the key gates and the test-only override;
  - `set()` writing its decision record;
  - the write boundary of FR-061 (one record transaction per decision, under the project lock) and the confined file access of FR-062, with their consumer tests once B5 and B9
    land;
  - FR-034's validation rule in `record/rules/decisions.py`.
- **B5**:
  - `activation.py`, `facts.py`, `gates.py` and `transition.py`;
  - FR-008 to FR-018: plain edges, single human gates, the three steps of a staged gate, the empty-answer
    refusal and VOIDs, with the pending VOID, its timing and stage of FR-017;
  - the release gate's approval step of FR-057;
  - the key-gates profile of FR-032.
- **B6**:
  - `obligations.py` and `merge.py`;
  - FR-019 to FR-023: obligations from the assessment, service-class scope, unknown never passes, the
    out-of-domain results, concept overlays;
  - FR-035 and FR-036: the merge;
  - the merge cases moved from `tests/test_policy_contract.py`.
- **B7**: `next_actions.py`, FR-038 to FR-041, for transition results and for results that change what the gate
  state allows, such as a check.
- **B8**: `stage_check.py`, FR-043 to FR-046 and the release check of FR-057. Class `none` has no rule, and a
  condition that can't be evaluated refuses.
- **B9**: `freeze.py`, FR-047 to FR-049 and FR-065. The design-freeze approval writes `flow.frozen` on a sealed
  version, with the evidence digest of its assessment, and refuses when the assessment refuses, when cited bytes
  are absent, when the label collides, or when the version or its bytes change before the marker. `freeze.py`
  also holds the frozen-marker reader that spec 003's baselines read.
- **B10**:
  - `test_transition_integration.py`: the public transition over the finished next actions, obligations and
    merge;
  - `test_end_to_end.py`: `ground` to `layout` to a frozen version through a provisional and VOID cycle, through
    the services only, with each late fact fed through `FactReader`; the state database and caches deleted
    mid-flow (SC-009);
  - `tools/flow_run/`, the dev tool each phase gate runs on a record copy:
    `uv run python -m flow_run --record-copy <copy>`.
- **B11**:
  - `flow/transition.tsp` and `policy/effective.tsp`;
  - the descriptor `const`s of FR-052;
  - the bindings of `flow.transition`, `policy.get` and `policy.set` through spec 011's chain;
  - the catalogue edits of FR-050 and FR-056;
  - the reports of FR-054;
  - `tests/api/test_flow_tools.py` through the chain.

  Spec 009 builds `benchhand policy get` and `set` over `policy.get`, `policy.set` and the policy service (009,
  FR-040 to FR-042; bead `bhn-xooa`), and spec 24 registers the MCP tools. Both are downstream of the bindings.

**Early deliverables other specs block on**:

- B1's `flow/activation`, for spec 002's flow and rule-list scopes (002, FR-002 and FR-014).
- B1's `FlowStage.outputs`, for spec 007's FR-014.
- B8's `FlowStageCheck`, for spec 011's B4 swap.
- B4's policy service, for spec 009's `policy get` and `policy set` in Phase 3.
- B9's frozen-marker reader, for spec 003's baselines (003 bead `bhn-psgd`).
- B11's `GateState`, for spec 008's guide payload (008 bead `bhn-c1dt`).

Spec 011's B1, the descriptor contract, is needed only by B11.

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 002 at `5d2cfe0e`;
- 003 at `c9ebeaf1`;
- 004 at `0850387a`;
- 005 at `52f683d2`;
- 006 at `8e1081c7`;
- 007 at `83056673`;
- 008 at `a1da84f1`;
- 009 at `99c500f2`;
- 010 at `260609ab`;
- 011 at `418f1f26`.

The approvals spec (item 16) and the selection spec (item 22) aren't written. Their epics are `bhn-px53` and
`bhn-h0b4`.

**Consistent**:

- Spec 011:
  - FR-017 gives `flow.transition` class `none`, and no catalogue tool class `freeze`, because a freeze goes
    through the transition. The `freeze` stage rule (FR-046) stays, because the class exists.
  - FR-039 and FR-040 call the stage check of FR-043 in the shape of FR-010, and research R8's
    `StageCheck.check(context, stage_gate_class)` is what B8 implements.
  - FR-042 routes `benchhand policy set` through the chain and this spec's policy service.
  - The descriptor values of FR-052 pass its descriptor checks (data model, "Checks").
- Spec 002:
  - FR-026 returns every issue with its line, column and output type, which FR-004 needs;
  - FR-024 and FR-039 give the verified bundles of FR-005;
  - the merge and the out-of-domain results are left to this spec, as FR-022 and FR-035 take them.
- Spec 003:
  - FR-050 gives `version.seal` class `seal`, and FR-021 compares only with a sealed version (FR-048);
  - its Phase 2 seal service is what the freeze needs.
- Spec 004: FR-048 refuses seal, freeze and release job kinds, so no job skips the stage check.
- Spec 005 leaves the gate policy and the key-gates profile to this spec (IR-061, line 644).
- Spec 006 adds obligation rows that the gates read, and changes nothing here.
- Spec 008:
  - FR-017 builds the guide's open gates and next action from this spec's FR-038 to FR-040;
  - FR-034 to FR-036 own the builder and the finding order, as FR-037 and FR-041 say;
  - the next-action shape on `main` is what B7 fills.
- Spec 009, FR-040 to FR-042: `policy get` and `policy set` go through this spec's policy service, and
  `policy.get` is this spec's.
- Spec 010: no flow interface.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | approvals (item 16), not written | This spec writes decisions through spec 16's decision writer (FR-011, FR-014, FR-018, FR-030), takes its transition request (FR-008, AP-9), and needs a gate decision that names its transition and cites the relaxation, the full-check packet and the decision that accepts unproved intervals (FR-016, FR-032). `record/decision` has none of those fields (`contracts/record/decision.tsp:59`). The epic graph has `bhn-px53` blocked by this spec's epic `bhn-k8ci`, so the two wait on each other. | B5 and B11 can't finish. The cycle stalls both epics at the tasks step. | Q1. Recommended: spec 16 delivers its contract feature first, and the edges become feature-level. B4 and B5 run on the stub writer meanwhile. |
| M2 | 002 | FR-002 lists the flow's standalone slots (gate requirements, edge guards, `when`, the VOID scope, the approval-scope selector), without the stage-check condition of this spec's FR-045. | No scope types the stage checks, so they can't be checked at load. | Spec 002 adds the stage-check slot to FR-002, with scope `Flow.Activation.StageCheckActivation`. |
| M3 | 002 | 002 says it types the flow's variables and this spec decides what they are (Assumptions), and its scopes point at nodes of published contracts (FR-001). Neither spec says who writes those nodes. The raw record can't be a scope: its facts are `oneOf` unions (`contracts/record/common.tsp:458`), which 002's FR-003 refuses. | Spec 002's flow scopes have nothing to point at. | This plan writes `Flow.Activation` in B1 (research R2). Spec 002 adds to its assumption that its flow scopes point at it. |
| M4 | 002 and this spec | This spec's FR-004, 002's FR-002, ADR-0020 and the design plan name `when` expressions, but `flow/flow` has no `when` field and the fixture has none. | A slot with no field, and a scope for nothing. | Both specs drop `when` at analyze; the edge guard is the edge's condition (research R4). |
| M5 | 008 | 008's FR-019 and Assumptions say spec 011 owns `flow.guide`'s descriptor and input schema. Spec 011 owns no tool's descriptor but its own, and this spec's FR-052 and FR-053 declare `flow.guide` and its contracts. 008's FR-020 also returns `ok` with no project, where FR-052's description says "Needs a valid record". | Two specs could write the guide's contracts, and the descriptor contradicts the behaviour. | Q2. Recommended: spec 008 owns `flow.guide` whole, and this spec drops it from FR-052 and FR-053 at analyze. |
| M6 | 009 | 009's FR-054 and FR-056 declare a `policy.set` descriptor and its payload. This spec's FR-052 and FR-053 declare the same command and contracts, under the name `benchhand policy set`, which isn't a valid tool name (011, FR-004). | Two descriptors for one operation, and one fails the name check. | Q3. Recommended: this spec declares `policy.set`, under that name, and spec 009 cites it, as it already does for `policy.get` (009, line 494). |
| M7 | 007 | 007's FR-014 reads which stage produces a record document from "the stage outputs in `flow.yaml`, which spec 001 owns" (owner, 2026-11-28). This spec has no such FR, and `FlowStage` holds only `guides`. | 007's FR-014 can't be built. | Q5. Recommended: this spec adds an FR at analyze and B1 adds the optional `FlowStage.outputs`. |
| M8 | no written spec | IR-049 asks for one contract-defined table of service classes and rule dispositions. This spec's FR-020 reads it, and no spec owns it. | FR-020 and IR-048 can't close. | Q4. Recommended: spec 007, which owns the evidence assessment. B6 stubs it. |
| M9 | selection (item 22), not written | FR-051 and IR-083 refresh the selection digest, which `selection-assessment` owns. The epic `bhn-h0b4` is blocked by this spec's epic. | B10's IR-083 acceptance can't complete. | Q6. Recommended: spec 22 delivers the refresh service as an early feature, and B10 blocks on it. |
| M10 | 011 | FR-054 makes the flow tools report each policy-provider contribution file as an input. The stamp's `inputs[].path` is project-relative (011, data model), and a contribution lives in the provider's package. | The contribution can't be stamped as an input. | This spec reports a contribution under the stamp's `providers`, with the provider's name and version and the sha256 of its contribution files as `code_sha256`. This spec rewords FR-054 at analyze, and spec 011 confirms that `providers` covers a data-only provider. |
| M11 | 003 | 003 cites this spec's FR-044 for the stage check (lines 526 and 619). The decision is FR-043, and the shipped seal stages are FR-046. | Wrong citation. | Spec 003 cites FR-043 and FR-046. |
| M12 | 005 | 005's table gives IR-166, the profile read by stage guidance, to this spec (line 706). Spec 008's FR-018 owns it. | Wrong owner in the table. | Spec 005 points IR-166 at spec 008. |
| M13 | 010 | The protocol has a `policy` kind and a `policy/evaluate` hook (`contracts/provider/protocol.tsp:53`, `:443`), but no manifest field or hook names a policy provider's contribution file. 002's FR-039 reads bundles from the provider package. | The host can't find a contribution. No policy provider has a phase, so this doesn't block Phase 2. | Spec 010 adds the manifest field when the first policy provider is planned. Until then the engine takes contributions as loaded inputs (research R15). |

**Resolved at analyze (2026-11-28)**, from the lead's decisions in the cross-spec ledger:

- M1: spec 16 delivers its contract feature first (001-Q1). B4 and B5 run on the stub writer, with swap beads.
- M2, M3, M4: spec 002 applied them (ledger, 002 section). FR-004 drops `when` and names the stage-check slot.
- M5: spec 008 owns `flow.guide` (001-Q2). FR-052 and FR-053 drop it.
- M6: this spec declares `policy.set` under that name (001-Q3), and spec 009 cites it.
- M7: FR-058 adds `FlowStage.outputs` (001-Q5).
- M8: spec 007 owns the IR-049 table and `scope.in_scope()` (001-Q4).
- M9: spec 22 delivers its refresh as an early feature (001-Q6).
- M10: FR-054 reports contributions as providers; spec 011 applied the stamp side.
- M11, M12, M13: the owning specs apply them. M12's IR-166 goes to spec 008, and FR-059 places the profile
  findings that 005-M10 asked for.

## Spec 011 conformance

Each item of the checklist, for the tools this spec owns:

| # | Item | Result | Evidence |
| --- | --- | --- | --- |
| 1 | Each tool is a descriptor | Pass | FR-052 gives all fields for `flow.transition`, `policy.get` and `policy.set`. B11 writes them as `const`s typed by `ToolDescriptor` on each input model. Spec 008 owns `flow.guide`'s descriptor. |
| 2 | Classes | Pass | All three are `none` (FR-056). `flow.transition` is `none`, because the engine's transition rules order the freeze (FR-046). |
| 3 | Read and admin | Pass | `policy.get` changes nothing. `policy.set` is `admin`, run only by `benchhand policy set`, through the chain (FR-050, 011 FR-042). |
| 4 | Envelope and contracts | Pass | Each tool names only a payload contract. Next actions reuse `EnvelopeNextAction`, and findings reuse `Common.Finding`. No hand-written schema. |
| 5 | Descriptions | Pass | The descriptions say what each tool does and its preconditions. |
| 6 | No middleware of its own | Pass | FR-055: no validation, audit, provenance, cache or telemetry, and no cut of its own results. The engine's own rules, such as an empty answer, are tool-specific rules beyond schema validation. |
| 7 | Stage rules from spec 001 | Pass | This spec is their source (FR-043 to FR-046, FR-057). B8 serves them to spec 011's policy step. |
| 8 | Report inputs and providers | Pass | FR-054 reports every record and policy file read, and each contribution as a provider. The freeze hashes file bytes (FR-047). |
| 9 | Job tools | Not applicable | All three are `sync` (spec assumption), so spec 011's job `ResultFinaliser` (011, FR-062) doesn't apply. |
| 10 | Refusals are envelopes | Pass | FR-054. A refusal is `refused` with a reason and a next action (FR-010), or `error` with findings. |
| 11 | No audit as input | Pass | FR-055. |
| 12 | Catalogue vocabularies | Pass | FR-056 retires `requests-transition` and `records-policy-change`. FR-050 drops the `policy.set` MCP entry. |

## Constitution Check (after design)

| Principle | Result | What the design added |
| --- | --- | --- |
| I | Pass | Next actions name the transition call, so the agent needs no guide reread. The policy changes only through the policy service, which only `benchhand policy set` calls outside tests. |
| II | Pass | Three new contracts and two changed ones. The scopes point at `Flow.Activation`, and the Phase 2 service takes generated models only (research R7). |
| III | Pass | Contributions arrive as loaded inputs from spec 002's host. The engine calls no provider. |
| IV | Pass | The stage checks are CEL in `flow.yaml`. The key-gate rule holds in the schema, at load and in validation (research R3). VOIDs reopen only what the VOID scope selects. |
| V | Pass | `CelHostUnavailable`, an unevaluable stage check and a missing `stage_checks` all refuse. The IR-049 stub keeps every obligation in scope, so it can fail a gate wrongly but never pass one. |
| VI | Justified | The gate state is derived from decision records on every call (research R10), and nothing is cached. `hw/` until `bhn-aef`. |
| VII | Not applicable | |
| VIII | Pass | The shipped flow is checked edge by edge against the fixture. The oracle cases are ported as tests. |
| IX | Pass | The merge tests run on the real merge. The stand-in CEL host is a test fixture, and the type-check cases wait for the real adapter instead of running on it. |
| X | Pass | No new data source. SPDX headers on every new file. |
| Constraints | Pass | One state object per step function (research R9). No flag. |

## Questions for the owner

The lead settled all six as ownership and technical calls (cross-spec ledger, 2026-11-28), each as recommended,
and analyze applied them. None goes to the owner. The questions stay below as the record of the options.

| Q | Decision | Where it landed |
| --- | --- | --- |
| Q1, approvals (M1) | (a) Spec 16 delivers its contract feature first. B4 and B5 run on the stub writer. | B4, B5 and their swap beads |
| Q2, `flow.guide` (M5) | (a) Spec 008 owns it whole. | FR-052, FR-053 |
| Q3, `policy.set` (M6) | (a) This spec declares `policy.set`, which `benchhand policy set` runs. Spec 009 cites it. | FR-030, FR-050, FR-052 |
| Q4, the IR-049 table (M8) | (a) Spec 007 owns it, with `scope.in_scope()`. | FR-020, B6's swap bead |
| Q5, stage outputs (M7) | (a) This spec adds `FlowStage.outputs`. | FR-058, B1, B3 |
| Q6, the selection digest (M9) | (a) Spec 22 delivers its refresh as an early feature. | FR-051, B10's swap bead |

1. **Q1, the approvals spec (M1)**: how does this spec get its decision writer, transition request and gate-decision
   fields while spec 16 waits on this one?
   - (a) Spec 16 delivers its contract feature first (the transition request, the gate-decision fields and the
     writer). B5's human steps and B11 block on that feature only, and the epic edge becomes feature-level.
   - (b) This spec writes the Phase 2 writer and the gate-decision fields, and spec 16 adopts them.
   - (c) This spec waits for spec 16.

   Recommended: (a). B4 and B5 proceed on the stub writer, and (b) would have this spec define spec 16's shapes.
2. **Q2, `flow.guide` (M5)**: which spec owns its descriptor and contracts?
   - (a) Spec 008, which builds the guide service and its behaviour (008, FR-014 to FR-020). This spec drops it
     from FR-052 and FR-053.
   - (b) This spec. Spec 008 cites FR-052, and this spec's description follows 008's FR-020.

   Recommended: (a). The behaviour and the shape then have one owner.
3. **Q3, `policy.set` (M6)**: which spec declares the descriptor?
   - (a) This spec, named `policy.set`. Spec 009 drops it from FR-054 and FR-056.
   - (b) Spec 009. This spec keeps the contracts and drops the column from FR-052.

   Recommended: (a). The request, the payload and the service are this spec's, and spec 009 already cites
   `policy.get` the same way.
4. **Q4, the IR-049 table (M8)**: which spec owns the one service-class table?
   - (a) Spec 007, which owns the evidence assessment that applies it.
   - (b) Spec 005, which owns the record model.
   - (c) This spec.

   Recommended: (a). IR-049's acceptance test is an equivalence over obligation families and evidence levels,
   which is the assessment's ground.
5. **Q5, stage outputs (M7)**: spec 007's clarify put the stage that produces each record document in `flow.yaml`,
   owned here. Does this spec take it on?
   - (a) Yes: an FR at analyze, and `FlowStage.outputs` in B1.
   - (b) No: spec 007 keeps the mapping, which reverses its clarify answer.

   Recommended: (a). It follows the owner's 007 answer, and it's a small additive field.
6. **Q6, the selection digest (M9)**: how does FR-051 refresh the digest while spec 22 waits on this one?
   - (a) Spec 22 delivers its refresh service as an early feature, and B10 blocks on it.
   - (b) FR-051 drops the digest, and IR-083's acceptance moves to spec 22.

   Recommended: (a). IR-083 is one acceptance test, and splitting it leaves no spec running it whole.

## Extension hooks

`.specify/extensions.yml` registers no `before_plan` hook, and four optional `after_plan` hooks:
`speckit.agent-context.update`, `speckit.critique.run`, `speckit.refine.status` and
`speckit.security-review.plan`. None was run. The critique and the security review are steps of this spec's
molecule (`bhn-mol-b9d`, `bhn-mol-bg4`).

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| The engine writes the record under `hw/`, where constitution VI says `design/` | The record service on `main` reads and writes `hw/`, and bead `bhn-aef` (spec 003) renames it. The engine uses the record service's root, so the rename moves it too. | Writing `design/` now would split the record across two folders until the rename lands. |
| `record/policy` takes a major bump | FR-027 refuses a policy that 1.1.0 accepts. | Refusing only in the loader would leave the contract accepting a file the engine refuses, so `record validate` and an editor would pass it. |
