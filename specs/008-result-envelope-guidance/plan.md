<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Result envelope and guidance

**Branch**: `specs/008-result-envelope-guidance` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/008-result-envelope-guidance/spec.md`, item 17 of the owner's list.
The owner signed off clarify on 2026-11-28. Spec 011's plan at `418f1f26` is the reference for the form and for
the tool contract. The analyze pass writes against spec 011 at `9fee8f37` (its FR-058, FR-063 and FR-069, and its
plan's A6 and A7).

## Summary

Every tool returns one envelope, made by one builder, and `flow.guide` tells the agent where it is. The plan builds
it in this order:

1. The finding contract change that spec 011's validation step blocks on: a finding about a tool argument, the
   named project path, and `line`. It lands first and alone.
2. The envelope builder in `benchhand_core.envelope`. It applies the status rules, the finding order, the verdict
   rule, the warm report and the guidance rules. With it, the envelope gains `warm` and `not_assessed`.
3. The envelope's `provenance` part and the tool-name reference, once spec 011's contracts exist.
4. The guide content, cut per stage from the prototype's prose, and the guide service in `benchhand_core.guide`.
5. In Phase 3: bounded results with `result.retrieve`, `flow.guide` as an MCP tool, and the server instructions.
6. Later: quantities on findings when spec 005's quantity type lands, the bootstrap skill and profiles in Phase 6,
   and the register tests that need real providers in Phase 4.

Blocks 1 to 4 and the guide service are Phase 2 and run without the MCP server. The tools reach hosts when spec
24 registers them in Phase 3.

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand-core/pyproject.toml`; ruff `target-version =
"py312"`, `pyproject.toml:31`). TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- `benchhand-contracts`: the generated pydantic v2 models and the runtime validator `validation.violations()`.
- PyYAML, already in core, for the problem mark of a YAML error.
- The standard library's `sqlite3`, through spec 003's state database, for the `result_handles` table.
- Spec 011's `benchhand_core.middleware`: the call context, the registry and the chain that calls `bound()`.
- No new third-party dependency. The guide service slices Markdown by heading and renders nothing.

**Storage**:

- Cut results are kept in memory for the server session (research R12).
- With a project open, one row per cut result goes to a `result_handles` table in `.benchhand/state.sqlite`, so a
  later session can refuse a stale handle with the re-run call. The table is disposable (spec 003 FR-040).
- The guide content and the bootstrap text are package data of `benchhand-core`.

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/envelope/` and `packages/benchhand-core/tests/guide/`;
- API tests in `packages/benchhand-core/tests/api/` that drive `flow.guide` and `result.retrieve` through spec
  011's real chain (Phase 3);
- contract tests in `tests/`.

Prototype cases ported as behaviour (research R5, R6, R8, R11, R16, R17):

| Oracle | What it guards | Ported into |
| --- | --- | --- |
| `reference/skills/cad-record/tests/test_emit.py:149` | errors block, warnings never do | `tests/envelope/test_builder.py`, the order |
| `test_emit.py:154` | a finding is described by identity, subject and message | `test_builder.py`, the first finding's guidance |
| `test_emit.py:97` | the short form names the verdict, the first blockers and a count of the rest | `tests/envelope/test_bounded.py` |
| `test_emit.py:113` | a result that fits prints whole | `test_bounded.py`, under the bound no cut |
| `test_emit.py:120` | the saved whole equals the full output | `test_bounded.py`, parts joined equal the whole |
| `test_emit.py:104` | the checks that abstained are named | `test_builder.py`, the left-out finding |
| `reference/skills/cad-model/tests/test_cad_model.py:1681` | an abstaining row is unknown, never pass | `test_builder.py`, the verdict |
| `test_cad_model.py:1746` | a failure outweighs an unknown | `test_builder.py`, the verdict order |
| `test_cad_model.py:1133` | skipped occurrences stay unknown | `test_builder.py`, FR-005 |
| `reference/skills/cad-record/tests/test_yaml_loader.py:122` | a YAML error names its file | `tests/envelope/test_conventions.py` |
| `reference/skills/cad-record/tests/test_validate.py:501` | a malformed value gives a finding and the run goes on | `test_conventions.py` |
| `test_validate.py:981` | a bare word read as a boolean is reported with its fix | `test_conventions.py` |
| `reference/skills/cad-flow/tests/test_flow_profile.py:78` | the nine start questions, verbatim | `tests/guide/test_guide_content.py`, with IR-171's change to line 45's question |
| `reference/harness/test_generate.py:75` | neutral agent sources hold only their metadata | `tests/guide/test_bootstrap_text.py`, the profile body |

All test data is synthetic, or the public lamp-arm fixture in `reference/examples/lamp-arm`.

**Target Platform**: wherever the core runs: macOS and Linux natively, and Windows through the container (spec 010,
FR-069). The builder and the guide service are pure Python.

**Project Type**: two library modules in the uv workspace, with contract changes, package data and generated
outputs.

**Performance Goals** (estimates, measured in the tests and reported in the phase doc):

- `build()` runs one schema check per build, pinned by a work-count test; 100 findings build in under 15 ms on the laptop, which is informational and not a CI gate.
- `bound()` is linear in the findings and the marked payload lists, and takes under 20 ms for 10,000 findings.
- `flow.guide` returns in under 200 ms with the record read once, far inside the host's call budget of about 30 s
  (ADR-0018).

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:42`): `C901` at most 10 (`max-complexity`, `pyproject.toml:48`), and
  `PLR0912` (12), `PLR0915` (50) and `PLR0913` (5) at ruff's defaults. `build()` takes one parts object, and
  `bound()` takes the envelope and the call context, so neither passes five arguments.
- `just typecheck` must report no errors.
- No guidance may depend on anything beyond tool calls with text results (FR-033).
- The bound is one constant, `RESULT_BOUND_BYTES = 20_000` (research R9).

**Scale/Scope**:

- 13 stages and 7 agent profiles in the prototype's flow (`tests/fixtures/flow/prototype-412b5d9/flow.yaml:17`
  to `:57`), about 20 fragments.
- A result holds from none to some thousands of findings. A sweep's pairs are the largest case (estimate).

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | Guidance comes from `flow.guide` and the server instructions (FR-014, FR-029). The bootstrap skill and the profiles keep no process (FR-030, FR-031). A cut result is fetched through a tool, `result.retrieve`, which works on the baseline host (FR-033, ADR-0018). |
| II. Contracts have one source | Pass | Every shape change is TypeSpec under `contracts/`. The two descriptors are `const`s. The guide payload references spec 001's gate model and copies no pattern. `ProjectPath` removes a would-be copy (FR-044). |
| III. Every integration is a provider | Pass | The builder imports no provider. `warm` comes from spec 010's host report (research R7). |
| IV. Flow is data, gates guide | Pass | The guide's gates and next actions come from spec 001's engine (FR-017), and its checks from the rule list (FR-018). The guide holds no stage rule and never moves the stage (FR-019). |
| V. Results are honest | Pass | The verdict is the weakest part's (FR-004). Left-out items give a finding and no pass (FR-005). The cut keeps the status and verdict of the whole and counts the errors it hides (FR-041). Malformed input gives a finding (FR-035). The first finding is the first actionable one (FR-036). |
| VI. Record is the truth | Pass | `flow.guide` and `result.retrieve` only read. Cut results live in memory and a disposable table. |
| VII. STEP AP242 | Not applicable | No geometry or exchange format is involved. |
| VIII. Rewrite to the prototype's behaviour | Pass | The guides are cut from the prototype's prose at `reference_commit` and changed only where a register entry says (FR-022). Fourteen oracle cases are ported as tests. `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | The builder tests use synthetic results. The Phase 3 API tests drive the real chain. The guide tests run over the shipped content. No test checks a generated model. |
| X. Public by default | Pass | The test data is synthetic or the lamp-arm fixture. Guide examples use lamp-arm part numbers only. New files carry SPDX headers. |
| Constraints | Pass | Python in the uv workspace, ruff limits by parts objects, pyright, and `just check` before merge. No feature flag: nothing user-facing ships before spec 24 registers the tools in Phase 3, as spec 011 decided for its chain (its research R15). |

No principle fails. Two items are justified in [Complexity Tracking](#complexity-tracking).

## Project Structure

### Documentation (this feature)

```text
specs/008-result-envelope-guidance/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
├── quickstart.md    # Phase 1
└── checklists/
```

The spec has no `contracts/` folder. Shapes have one source, `contracts/` at the repository root (ADR-0017), and
the section [Contracts](#contracts-typespec-under-contracts) lists what this plan adds there.

### Source code (repository root)

```text
contracts/
├── main.tsp                         # imports the two new files
├── common/finding.tsp               # B1: ProjectPath, FindingArgument, line; B8: measured, limit
├── envelope/envelope.tsp            # B2: warm, warm_reason, not_assessed; B3: provenance, ToolName; B6: truncated, RetrieveHandle
├── envelope/retrieve.tsp            # B6: Envelope.Retrieve: RetrieveRequest, RetrievedPart, resultRetrieveTool
└── flow/guide.tsp                   # B5, B7: Flow.Guide: GuideRequest, GuidePayload, GuideTool, flowGuideTool

packages/benchhand-core/src/benchhand_core/
├── envelope/
│   ├── __init__.py                  # build, bound, order_findings, weakest, the public names
│   ├── builder.py                   # B2: the status rules and the guidance rules
│   ├── order.py                     # B2: the finding order and the first actionable finding
│   ├── verdict.py                   # B2: weakest(), shared with spec 001 FR-021
│   ├── warm.py                      # B2: ProviderUse and the warm report
│   ├── conventions.py               # B2: interference, build error, measurement, left-out items, read errors
│   ├── bounded.py                   # B6: RESULT_BOUND_BYTES and bound()
│   └── retrieve.py                  # B6: ResultStore, handles, the result.retrieve body
├── guide/
│   ├── __init__.py
│   ├── service.py                   # B5: the guide payload, refusals and next actions
│   ├── fragments.py                 # B5: fragment resolution and heading slugs
│   ├── tools.py                     # B5: the tools relevant now and their notes
│   └── bootstrap/
│       ├── instructions.md          # B7: the server instructions
│       ├── SKILL.md                 # B9: the bootstrap skill
│       └── agent-profile.md         # B9: the profile body template
└── record/formats.py, errors.py, finding.py   # B1, B2: keep the line and value; helpers gain line and warning

<the shipped flow's folder>/guides/  # B4: 13 stage files, open-project.md, tools.md

packages/benchhand-core/tests/
├── envelope/test_builder.py, test_conventions.py, test_bounded.py, test_retrieve.py
├── guide/test_guide_service.py, test_guide_content.py, test_bootstrap_text.py
└── api/test_flow_guide.py, test_result_retrieve.py     # Phase 3, through spec 011's Chain.call

tests/
├── test_finding_contract.py         # B1, B8
├── test_envelope_contract.py        # extended for B2, B3 and B6
└── test_bounded_payloads.py         # B6: every x-bounded mark sits on a list without minItems

docs/contract/envelope.md            # the order rule (FR-009), warm, not_assessed, truncation, retrieve
docs/contract/versioning.md          # the migration notes of each bump
docs/architecture/capabilities.yaml  # bounded-results planned; flow.guide's contracts; the open question closed
```

Spec 001's plan names the shipped flow's folder. The design plan calls it `flow/` (§2), and the fragments sit in
its `guides/` (`contracts/flow/flow.tsp:73`).

**Structure decision**: two modules of `benchhand-core` (research R1). The generated outputs stay in
`benchhand-contracts`. No new package.

## Contracts (TypeSpec under `contracts/`)

The fields are in [data-model.md](data-model.md). This section lists the models, their files and their versions.
Each bump adds a migration note to `docs/contract/versioning.md` (FR-001, research R2).

**Changed** (this spec owns them):

| File, namespace | Models | Change | Block | Version |
| --- | --- | --- | --- | --- |
| `contracts/common/finding.tsp`, `Common.Finding` | `Finding`, new `FindingArgument`, new scalar `ProjectPath` | See [data-model.md, Finding](data-model.md#finding): `path` becomes an optional `ProjectPath`; `argument`, `line`, `column` and `host_path` are new; a finding with neither `path` nor `argument` names its `subject` (lead 010-Q3). | B1 | `1.0.0` to `1.1.0`, minor. Migration: none for producers, because every `1.0.0` finding is still valid. Consumers must accept a finding without `path`. |
| same | `Finding` | optional `measured` and `limit`, each `Common.Quantity.quantity` | B8 | `1.1.0` to `1.2.0`, minor. Migration: none. |
| `contracts/envelope/envelope.tsp`, `Envelope.Envelope` | `Envelope` | required `warm`; optional `warm_reason`, required when `warm` is false; verdict adds `not_assessed` | B2 | `0.1.0` to `0.2.0`, breaking while provisional. Migration: every producer sets `warm`, and every consumer accepts `not_assessed`. No instance was published. |
| same | `Envelope`, `EnvelopeNextAction` | optional `provenance: Tool.Provenance.ProvenanceStamp`; `EnvelopeNextAction.tool` references `Tool.Descriptor.ToolName` | B3 | `0.2.0` to `0.3.0`, minor. The name pattern stays the same, so the reference alone is a patch, and it rides with this minor. |
| same | `Envelope`, new `EnvelopeTruncation`, new scalar `RetrieveHandle` | optional `truncated` | B6 | `0.3.0` to `0.4.0`, minor. Migration: none. |

**New** (this spec):

| File, namespace | Models | Block | Version |
| --- | --- | --- | --- |
| `contracts/flow/guide.tsp`, `Flow.Guide` | `GuideRequest` (with `x-tool` and `x-tool-payload`), `GuidePayload`, `GuideTool`, const `flowGuideTool` | B5 for the models, B7 for the const. Lead 001-Q2 / 008-Q1. | `0.1.0`, provisional |
| `contracts/envelope/retrieve.tsp`, `Envelope.Retrieve` | `RetrieveRequest` (with `x-tool` and `x-tool-payload`), `RetrievedPart`, const `resultRetrieveTool` | B6 | `0.1.0`, provisional |

**Contract conventions**: payload contracts mark each list that the cut may shorten with
`@extension("x-bounded", true)`. `tests/test_bounded_payloads.py` refuses a mark on a list with `minItems` or on a
property that isn't a list (research R11).

**Shared shapes used, not copied**: `Tool.Descriptor.ToolName`, `ToolDescriptor` and `Tool.Provenance.ProvenanceStamp`
(spec 011), `Common.Quantity.quantity` (spec 005), `Flow.Flow.FlowGuideFragment` and spec 001's `GateState`
(spec 001), `Records.Common.stage`, and `Jobs.Job.JobHandle`.

**Changes this spec asks of other specs' contracts**: none. Mismatch M1 asks spec 001 to leave `flow.guide`'s two
contracts to this spec.

**Generated** (never written): the pydantic models and TypeScript types of the changed and new contracts, their
reference docs, and, through spec 011's tools target, the bundled input and output schemas of `flow.guide` and
`result.retrieve`.

## Tool descriptors

This spec owns two tools. Each is a `const` typed by `Tool.Descriptor.ToolDescriptor` in the file of its input
model, attached with `x-tool` and `x-tool-payload` (spec 011 research R2). The full values are in
[data-model.md, The two tool descriptors](data-model.md#the-two-tool-descriptors).

| Tool | Access | Class | Mode | Key | Phase | Flag | Annotations | Input | Payload |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `flow.guide` | `read` | `none` | `sync` | none | 3 | none | read-only, not destructive, idempotent, closed world | `Flow.Guide.GuideRequest` | `Flow.Guide.GuidePayload` |
| `result.retrieve` | `read` | `none` | `sync` | none | 3 | none | read-only, not destructive, idempotent, closed world | `Envelope.Retrieve.RetrieveRequest` | `Envelope.Retrieve.RetrievedPart` |

`flow.guide`'s values are spec 001 FR-052's, with the description changed (mismatch M1). `result.retrieve`'s are
spec 011 FR-058's, and this spec adds its title, description and annotations.

## Build order and phases

Each block is one feature bead at the tasks step. A block that needs another spec's contract blocks on that spec's
contract feature only, with a stub swap bead (beads ledger rule).

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Finding contract `1.1.0`** (first deliverable) | 2 | nothing | None. Spec 011's B3 blocks on it for its argument findings and its stamp's paths. Spec 001's engine findings use its `line` (001 FR-041). |
| **B2. The envelope builder and envelope `0.2.0`** | 2 | B1 | Next actions are an input; spec 001's engine fills them once its FR-038 lands. The provider uses for `warm` are an input too: tools with no provider pass none, and **swap** to spec 010's host report when it lands (mismatch M10). Spec 011's B3 **swaps** its stable sort for `order_findings` (its research R7). |
| **B3. Envelope `0.3.0`: provenance and the tool name** | 2 | B2; spec 011 B1 (`ToolName`); spec 011's `tool/provenance` contract (its B3) | Until it lands, spec 011's contract test holds the two name patterns equal. Spec 011's provenance step blocks on this block. |
| **B4. The guide content** | 2 | spec 001's shipped flow, for the fragment names | The guide tests run against `tests/fixtures/flow/prototype-412b5d9/flow.yaml`. **Swap**: point them at the shipped flow. |
| **B5. The guide service and the `flow/guide` models** | 2 | B2, B4; spec 001's gate-state reader (`bhn-bmzl`), next actions (`bhn-pfx`) and checks-by-iteration evaluation (001 FR-038 to FR-040); spec 001's `GateState` (`bhn-p7y1`, or its Phase 2 split under 001's owner question 7) | A `FlowStateSource` protocol, with a fixture state for each stage in the tests. **Swap**: spec 001's engine. The `GuidePayload` model lands once spec 001's `GateState` exists. Until then the tests check the service's in-process result. |
| **B6. Bounded results and `result.retrieve`** | 3 | B2 and B3. Spec 011's B1, for the descriptor, and its B2, for the chain's call to `bound()` with its budget and fallback (011 FR-063). Spec 003's state database (`bhn-n5h2`). *Superseded by ADR-0026, cut 4 (item 66): the earlier dependency on private permissions (`bhn-4upx`) is gone, because the state store holds no private rows.* Spec 004's session (004 FR-001). Lead 008-Q2 and 008-Q5, owner 008-Q3. | The tests call `bound()` directly. **Swap**: spec 011's chain calls it on the outbound pass. |
| **B7. `flow.guide` on MCP and the server instructions** | 3 | B5; spec 011 B1; spec 24, which registers the tools and delivers the instructions | None. The API test runs through spec 011's `Chain.call` without the server. |
| **B8. Quantities on findings, finding `1.2.0`** | when spec 005's `common/quantity` lands (005 FR-061); Phase 2 if it lands there | spec 005's quantity contract | None. The messages already name the value and the limit (B2). |
| **B9. The bootstrap skill and the profile bodies** | text and test in 3, with B7; installed in 6 | B7; the Phase 6 harness install | None. |
| **B10. Register tests that need real providers** | 4, and 7 for the golden run | B6; the drawings provider (IR-204); the resident kernels (item 30, bead `bhn-6t0`); the golden end-to-end run (SC-010) | None. |

What each block holds:

- **B1**:
  - the `common/finding` change and its versioning note;
  - the regenerated models;
  - `benchhand_core.record.finding` helpers that take `line`, and a `warning` helper;
  - `tests/test_finding_contract.py`: both, neither, an argument finding, `line` of 0, a `1.0.0` example still
    valid.
- **B2**:
  - `builder.py`, `order.py`, `verdict.py`, `warm.py` and `conventions.py` (FR-002 to FR-013, FR-034 to FR-036);
  - the YAML line and value kept in `record/formats.py` and `record/errors.py` (FR-035);
  - the envelope `0.2.0` change;
  - the order rule in `docs/contract/envelope.md` (FR-009);
  - `test_builder.py` and `test_conventions.py`.

  Beads `bhn-9l9`, `bhn-4vc` (its envelope part), `bhn-9mh`, `bhn-yft` (the message) and `bhn-6t0` (the field)
  enroll here.
- **B3**: the envelope `0.3.0` change, and its contract tests (SC-014).
- **B4**:
  - the 13 stage files, `open-project.md` and `tools.md`;
  - `test_guide_content.py`: resolution and anchors (FR-021), examples (FR-023), IR-171, IR-175, RULE-06 and the
    nine start questions.

  The CI `prose` job lints the guides (FR-027).
- **B5**:
  - `service.py`, `fragments.py` and `tools.py` (FR-014 to FR-018, FR-020, FR-028, FR-032);
  - the `flow/guide` models;
  - `test_guide_service.py`: every stage for the lead and every role, the lead fallback, refusals, units,
    profiles with FEA and stack-up off, no project, and a running job.
- **B6**:
  - `bounded.py` and `retrieve.py` (FR-037 to FR-042);
  - the envelope `0.4.0` change;
  - `envelope/retrieve.tsp`;
  - the `x-bounded` convention and `test_bounded_payloads.py`;
  - the `result_handles` table;
  - the `bounded-results` catalogue entry moved to planned, with its open question closed;
  - `test_bounded.py`, `test_retrieve.py` and the API test `test_result_retrieve.py`.
- **B7**:
  - the `flowGuideTool` const;
  - the catalogue's `flow.guide` input and output;
  - `bootstrap/instructions.md` with its 512-character test (FR-029);
  - the API test `test_flow_guide.py`, which compares the guide's next action with a transition result's in the
    same state (SC-006).
- **B8**: the `common/finding` `1.2.0` change, and the measurement convention that fills both quantities.
- **B9**: `bootstrap/SKILL.md` and `agent-profile.md`, with `test_bootstrap_text.py` (FR-030, FR-031).
- **B10**: bead `bhn-1et` (IR-204, the drawing under the bound), and the guidance part of the golden run.

**Early deliverables that other specs block on**:

- B1, for spec 011's B3 and spec 001's engine findings;
- `order_findings` and `weakest` in B2, for spec 011's B3 and spec 001's gate aggregation;
- B3, for spec 011's provenance step.

**Out of this plan**: the kernel's error location (bead `bhn-4vc`, Phase 4 part), the resident kernels
(`bhn-6t0`), idempotency keys on `model.build` and `jobs.start`, SARIF export, and the prompts, resources and
Skills over MCP as delivery mechanisms (spec, Out of scope). Beads `bhn-pfx` and `bhn-e8i` stay with spec 001 and
the approvals spec.

## Spec 011 conformance

The checklist at spec 011's plan step, item by item, for the two tools this spec owns:

| # | Item | Result | Evidence |
| --- | --- | --- | --- |
| 1 | Each tool is a descriptor with every field | Pass | Both tables in [data-model.md](data-model.md#the-two-tool-descriptors) give name, title, description, access, class, input and payload contracts, mode, key, phase, flag and annotations. |
| 2 | Classes | Pass | Both are `read` and `none`. Neither builds, checks, seals, freezes or releases. |
| 3 | Read tools change nothing | Pass | `flow.guide` reads the record and the flow state. `result.retrieve` reads the session's saved results. Neither is `admin`. The `result_handles` row is written by the cut of another tool's result, in derived state, not in the record, the sealed output or the flow state. |
| 4 | The result is the envelope, and the contracts are TypeSpec | Pass | Both payload contracts and both input contracts are in `contracts/`. They reuse `ToolName`, `FlowGuideFragment`, `stage`, spec 001's `GateState`, and the finding, and copy none of them. |
| 5 | Descriptions say what, not when | Pass | Both descriptions say what the tool returns and what it needs. The guide's tool notes say when (FR-032). |
| 6 | No own middleware, and no own cut | Pass | Neither tool validates its arguments, checks a stage, audits, stamps, caches or emits telemetry. Their only own rules are the role, unit, fragment and handle refusals. Both results are cut by `bound()`, which spec 011's chain calls for every tool on the MCP surface, with its budget and fallback (011 FR-063). |
| 7 | Stage rules from spec 001 | Pass | The guide reads its gates, its next actions and its checks from spec 001's engine (FR-017, FR-018). |
| 8 | Report every input file and provider | Pass | `flow.guide` reports the record files and the policy contribution files it read, through the record service, and the shipped flow, the fragment and `tools.md` under spec 011's root `package` (FR-052; critique C7; 011 FR-051). `result.retrieve` reads no project file and calls no provider. |
| 9 | Job tools | Not applicable | Both tools are `sync`. |
| 10 | Refusals are envelopes | Pass | Each refusal is `refused` with a reason, a coded finding and a next action (data model, codes). The builder keeps the first actionable finding first. The chain adds the audit entry and the stamp. |
| 11 | No audit as an input | Pass | The re-run call of a stale handle comes from the `result_handles` row, never from the audit. |
| 12 | Catalogue vocabularies | Pass | `flow.guide` is `read`, `gate: none`, and B7 names its input and output. Spec 011's B1 adds `result.retrieve` (its FR-059). |

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 001 at `33048e74`;
- 003 at `c9ebeaf1`;
- 004 at `0850387a`;
- 005 at `52f683d2`;
- 007 at `83056673`;
- 009 at `99c500f2`;
- 010 at `260609ab`;
- 011 at `418f1f26`.

Specs 002 and 006 name no interface with this spec.

**Consistent**:

- Spec 001:
  - FR-021 orders verdicts as FR-004 does;
  - FR-037, FR-041 and FR-042 leave the envelope, the order and the YAML finding to this spec;
  - FR-038 to FR-040 give the next actions that the builder carries and the guide reads;
  - FR-001 gives each stage a fragment per role.
- Spec 003: FR-043 lets a later table, such as `result_handles`, land with the capability that fills it, and
  FR-040 keeps it disposable.
- Spec 004:
  - FR-001 and FR-029 give the session lifetime that a handle follows;
  - FR-049 returns a job's envelope as the chain finalised it. The cut runs at finalisation, so a cut job result
    keeps its handle for the session.
- Spec 005: FR-057 and FR-061 put the one quantity type in `common/quantity`, for this spec's finding (owner,
  2026-11-28). This settles the spec's open assumption on the quantity type's owner.
- Spec 009: FR-007 and FR-008 print findings and one envelope of this spec, with the first actionable finding
  first.
- Spec 011:
  - FR-035 and FR-038 match B1;
  - FR-048 and FR-052 match B3;
  - FR-058 gives `result.retrieve`'s values;
  - research R7 swaps its sort for `order_findings`.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | 001 | FR-052 declares `flow.guide`'s descriptor, and FR-053 adds "the guide request, the guide payload". This spec's FR-014 to FR-016 and FR-020 say what the guide returns and refuses. FR-052's description says "Needs a valid record", while FR-020 asks for an `ok` result with no open project. | Two specs would define one payload. The description would state a precondition that the tool doesn't have. | Question Q1. Recommended: spec 001 drops `flow.guide` from FR-053, and keeps or drops its FR-052 column. This spec writes the `const` with those values and the description in the data model. Spec 001 edits its FR-052 and FR-053. |
| M2 | 001 | FR-021 and this spec's FR-004 state one verdict order, and neither says which code holds it. | Two implementations of one order could drift. | Spec 001's gate aggregation calls `benchhand_core.envelope.weakest`. Spec 001 records the dependency at its plan step. |
| M3 | 001 | Spec 001 has no plan yet. The guides must ship beside `flow.yaml`, and the guide needs one engine call that gives the stage, the open gates with what each needs, and the next actions. It also needs a gate entry model in the transition payload. | B4 and B5 can't name their paths and inputs. | Spec 001's plan places the shipped flow as package data of `benchhand-core`, and names the state call and the gate entry model. This spec swaps its stubs then. |
| M4 | 007 | This spec depends on spec 007 for "the findings the record service reports, with their file and line". Spec 007 says nothing about `line`, and doesn't route its YAML errors through this spec's finding, as spec 001 FR-042 does. | Record findings could ship without a line. | Spec 007 adds a requirement like spec 001 FR-042: the record service reports read errors through `read_error_finding`, and sets `line` where its reader knows it. |
| M5 | 011 | FR-037 has validation check a result "after spec 008's builder has cut" it, but the data model's outbound order has the stamp added after the tool body. A result cut in the body could pass the bound once the stamp is on it. | The bound would fail on results with large stamps. | Question Q2. Recommended: spec 011's chain calls `bound()` after the provenance, cache and audit steps' outbound acts and before validation's outbound check. Spec 011 adds that to its data model and research R6. |
| M6 | 011 | FR-037 cites this spec's FR-039, the retrieve handle, for the cut. The cut is FR-037 and FR-041. Spec 011's own M3 already plans the fix. | A wrong citation. | Spec 011 fixes it at its analyze step. |
| M7 | 011 | For a NaN or Infinity in the arguments, the validator returns an empty `schema_path` (`validation.py:44`). This spec's `FindingArgument.schema_path` is non-empty. | That one finding would fail its own contract. | Spec 011's validation step uses the input contract's `$id` as the schema path for that case. |
| M8 | 011 | Research R3 narrows `payload` to the payload contract in the bundled output schema, and doesn't say whether `payload` stays optional. A payload with no `x-bounded` list that doesn't fit leaves the part shown. | A required `payload` would make such a cut fail validation. | Spec 011 keeps `payload` optional in the bundled output schemas. |
| M9 | 009 | FR-008 prints one envelope for `--json` and `debug call`. This spec's FR-037 bounds every result, and a handle printed by a CLI command dies when the command ends. | The CLI would print handles that can't be fetched. | Question Q3. Recommended: this spec bounds only the `mcp` surface. Spec 009 needs no change. The owner's answer amends this spec's FR-037. |
| M10 | 010 | FR-064 leaves the `warm` field to item 30, and the host's provider report (FR-066) doesn't say whether a provider started for the call. The builder needs that fact per provider. | `warm` can't be filled for provider calls before item 30. | Spec 010's host report says, per provider, whether it started for this call. Item 30 refines what warm means for a resident kernel. |
| M11 | 004 | The builder fills the job id into the `jobs.status` and `jobs.result` call (FR-006). Spec 004 hasn't defined those input contracts, and `JobHandle` names the field `jobId` (`contracts/jobs/job.tsp:121`). | The argument name is unknown. | Spec 004 names the field in its input contracts. B2 uses it. |
| M12 | 24, not written | Spec 24 delivers the server instructions and the envelope. If it sends the envelope both as structured content and as a text copy, the host sees about twice the bound. | The bound is sized for that (research R9), and the instructions must arrive verbatim. | **Requirement on spec 24**: deliver `instructions.md` verbatim, send at most one text copy of the envelope, and register `result.retrieve` with the other tools. |

## Constitution Check (after design)

| Principle | Result | What the design added |
| --- | --- | --- |
| I | Pass | `result.retrieve` is a plain tool. Every guidance path is text in a tool result. |
| II | Pass | Two new contracts and three versioned changes, all TypeSpec. The `x-bounded` mark is an extension in the same source. `GuideRequest.role` carries no copied pattern. |
| III | Pass | `ProviderUse` comes from spec 010's host. The builder imports neither a provider nor the SDK. |
| IV | Pass | `FlowStateSource` is spec 001's engine, behind a protocol with no rule of its own. |
| V | Pass | `weakest` returns `not_assessed` for nothing assessed. `bound()` never changes the status or the verdict, and the estimate counts what it hides. |
| VI | Pass | The result store is memory and one disposable table. |
| VII | Not applicable | |
| VIII | Pass | The fourteen oracle cases are named by file and line. |
| IX | Pass | Two API tests drive the real chain. The guide tests read the shipped content. |
| X | Pass | The guide examples use lamp-arm part numbers. `state.sqlite` stays out of git under the managed ignores of `.benchhand/` (ADR-0023, item 3). |
| Constraints | Pass | `build()` and `bound()` take parts objects (`PLR0913`). No flag. |

## Questions for the owner

All five are settled (cross-spec ledger, 2026-11-28): Q1 (a), Q2 (a), Q4 (a) and Q5 (a) by the lead, and Q3 (a) by
the owner. The spec's FRs and Clarifications apply them. The text below records the questions as asked.

1. **Q1, who owns `flow.guide`'s contracts (M1)**:
   - (a) spec 008 owns the request, the payload and the `const`, and spec 001 drops them from its FR-053;
   - (b) spec 001 owns them, and spec 008 fills them from its content and service.

   Recommended: (a), because this spec's FRs define every part of the payload and its refusals. Either way,
   spec 001's description loses "Needs a valid record".
2. **Q2, where the cut runs (M5)**:
   - (a) spec 011's chain calls `bound()` after provenance and before validation's outbound check;
   - (b) the tool body cuts, keeping room for the stamp.

   Recommended: (a). The stamp's size grows with the record, so (b) can't keep the bound.
3. **Q3, the bound on the command line (M9)**:
   - (a) bound only the `mcp` surface, and print the whole envelope on the CLI;
   - (b) bound everywhere;
   - (c) on the CLI, save the whole result to a file artifact and print the cut part.

   Recommended: (a). A CLI handle can't outlive its command. The answer amends FR-037.
4. **Q4, the phase of `Finding.line` and the order rule**: the spec's Assumptions put both in Phase 3. Spec 001
   needs `path:line` in Phase 2, and spec 011's B3 calls the order function in Phase 2.
   - (a) move both to Phase 2, in B1 and B2;
   - (b) keep Phase 3: spec 011 keeps its own sort through Phase 2, and the engine's findings carry no line.

   Recommended: (a). Both are small, and nothing else changes.
5. **Q5, the re-run call after a session ends (research R12)**:
   - (a) a `result_handles` table in `state.sqlite` keeps each cut result's tool and arguments;
   - (b) the refusal names only the original tool, and FR-040 drops "with its arguments";
   - (c) memory only, with `flow.guide` as the next action.

   Recommended: (a). It meets FR-040, and spec 004 keeps a job's arguments for the same kind of call.

## Extension hooks

`.specify/extensions.yml` registers no `before_plan` hook. It registers optional `after_plan` hooks, including
`speckit.agent-context.update` and `speckit.critique.run`. They were not run. The critique runs as this molecule's
own step.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| A `result_handles` table in `state.sqlite` | FR-040 asks for the re-run call with its arguments after the session ends, and memory ends with the session. | Memory only can't give the arguments. A handle that carries the arguments grows with them. |
| The guide service reads Markdown headings as structure: the fragment anchors and the tool notes | `FlowGuideFragment` already names a heading anchor (`contracts/flow/flow.tsp:73`). The notes are prose that reviewers read with the guides (FR-027). | A YAML notes file would be a new owned shape, needing a contract for a list of sentences. |
