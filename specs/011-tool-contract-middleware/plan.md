<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Tool contract and middleware

**Branch**: `specs/011-tool-contract-middleware` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/011-tool-contract-middleware/spec.md`, owner's list item 47, first in
dependency order. Clarify signed off by the owner on 2026-11-28.

## Summary

Every tool declares one descriptor, and every call runs through one fixed chain of six steps. The plan builds it
in this order:

1. The descriptor contract, the generated tool registry, the arguments digest and the catalogue check. This is the
   contract other specs block on, so it lands first and alone. The digest helper lands here too, so specs 003 and
   004 don't wait on spec 008 (ledger 004-M4, 003-M10).
2. The chain and its step interface in `benchhand_core.middleware`, with every step a pass-through: dispatch with
   its refusals and the one strict argument parser, the startup integrity check and the import rule that keeps
   it the only call path.
3. The validation, audit and provenance steps, with the containment check, the output allowlists, the audit
   budget and the call site of spec 008's cut. Then the result finaliser that implements spec 004's
   `ResultFinaliser` over those real steps.
4. The policy slot. It calls spec 001's stage check, and until that lands a stub that refuses every seal, freeze
   and release.
5. The cache and telemetry slots, as pass-throughs.

A final-chain acceptance test and the record-copy run close the spec.

All of it is Phase 2 and runs without the MCP server (FR-055). In Phase 3, spec 24's server hosts it. The
descriptor is a TypeSpec `const` typed by the descriptor model and attached to the tool's input model. The
compiler checks it, and the generator lifts it into a registry (research R2, from a spike against the pinned
TypeSpec 1.18.0).

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand-core/pyproject.toml:7`; ruff `target-version =
"py312"`). TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- `benchhand-contracts`: the published schemas, the generated pydantic v2 models and the runtime validator
  `validation.violations()`, on `jsonschema`, `referencing` and `regress`.
- pydantic v2 and PyYAML, both already in core.
- New: `rfc8785` for canonical JSON (research R5), and `platformdirs` for the platform's user state folder
  (research R9). Each licence is checked when the dependency is added.
- The MCP Python SDK isn't a dependency of the chain. Spec 24 builds the server on SDK v2
  (`docs/design-plan.md:356`), and must turn off the SDK's own input validation (research R13).

**Storage**: the audit is JSON Lines files under `.benchhand/logs/audit/`, or under `logs/audit/` in the user state
directory for a call with no project (spec FR-045). It uses default folder and file modes and has no byte
budget (superseded by ADR-0026: no 0700, 0600 or 64 MiB budget), with rotation at 8 MiB or the UTC day (FR-068, FR-071). The chain log, `chain.log` beside it, takes
telemetry failures (FR-034). There is no table in `state.sqlite`, because spec 003, FR-043 forbids an audit table.
Nothing else is stored.

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/middleware/`;
- a wiring test with recording steps, `packages/benchhand-core/tests/api/test_chain_wiring.py` (B2);
- a final-chain acceptance test through the real steps, `packages/benchhand-core/tests/api/test_chain_acceptance.py`
  (after B5);
- an import rule, `tests/test_call_path_imports.py`, and an installed-package smoke test,
  `tests/test_installed_registry.py` (B2);
- the record-copy run outside the test suite, `uv run python -m chain_run --record-copy <dir>` from
  `tools/chain_run/`, a dev tool that isn't packaged (T021);
- contract and generator tests in `tests/`.

Four prototype cases are ported as behaviour:

- `reference/skills/cad-record/tests/test_store.py:87`, a timing is never a key input;
- `test_store.py:90`, digests name explicit files;
- `test_store.py:77`, a canonical digest of the inputs;
- `reference/skills/cad-model/tests/test_cad_model.py:2859`, a named finding and no traceback.

The prototype has no MCP server and no audit, so nothing else applies. The conformance fixtures, one valid and
one invalid example per input model, come from `tools/gen/contracts_gen/examples.py`.

**Target Platform**: wherever the core runs: macOS and Linux natively, and Windows through the container (spec 010,
FR-069). The chain is pure Python.

**Project Type**: a library module in the uv workspace, with generated contract outputs and a dev-tool check.

**Performance Goals**: chain overhead under 10 ms per call for an arguments object under 10 KB, input hashing
excluded. This is an estimate, measured by the final-chain acceptance test and reported in the phase doc. The first
estimate was 5 ms; `bhn-gs4g4` measured the chain at 16 ms, cut the per-step copy of the arguments and input to one
copy per call (about 2.2 times faster on the same host), and revised the goal to 10 ms (ruling recorded in
`docs/phases/phase-2-tool-chain.md`, "Overhead per call"). Input
hashing is linear in the bytes the tool reports. Arguments over 1 MiB or 64 levels deep are refused before
validation (FR-069).

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:43`): `C901` at most 10, and `PLR0912` (12), `PLR0915` (50) and
  `PLR0913` (5) at ruff's defaults. That is why every step method takes one `CallState` (research R6).
- `just typecheck` must report no errors.
- Phase 2 has no server and no `debug call`.
- No step may need more from the client than tool calls with text results (FR-025).

**Scale/Scope**: the catalogue has 107 tools, 101 of them live. Phase 2 registers no real tool, because the tools
arrive with their specs in Phase 3 and later. A session writes hundreds to a few thousand audit lines (estimate).

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The chain sits under the server, `debug call` and the read-only commands (FR-022). An admin descriptor is never an MCP tool (FR-007). No step depends on client capabilities (FR-025). Descriptions don't say when to use a tool (FR-005). |
| II. Contracts have one source | Pass | The descriptor, the registry, the stamp and the audit entry are TypeSpec under `contracts/tool/`. The registry and the tool schemas are generated. The catalogue schema takes its values by `$ref` (research R12). |
| III. Every integration is a provider | Pass | The chain imports no provider and no kernel. Provider reports come through spec 010's host (FR-066). The policy step holds no policy: spec 001's engine decides, over its policy providers. |
| IV. Flow is data, gates guide | Pass | The chain holds no stage rule (FR-039). Only `seal`, `freeze` and `release` are checked. There is no token or identity check (FR-041, ADR-0003). |
| V. Results are honest | Pass | A stage check that can't answer refuses (FR-032). The stub refuses too (research R8). Every violation is a finding (FR-035). No finding is dropped, and the order is kept (FR-028, FR-029). Exit 2 stays reserved (FR-031). |
| VI. Record is the truth | Pass | The audit is disposable logs, and nothing reads it (FR-045, FR-046). A seal, freeze or release hashes bytes (FR-051). |
| VII. STEP AP242 | Not applicable | No geometry or exchange format is involved. |
| VIII. Rewrite to the prototype's behaviour | Pass | No prototype code is ported. Four oracle cases are ported as tests, and `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | The final-chain acceptance test drives the real chain. No test checks generated code or a mock against itself. All test data is synthetic. |
| X. Public by default | Pass | Audit entries carry no argument values and no home paths (FR-044). New files carry SPDX headers. |
| Constraints | Pass | Python in the uv workspace, ruff limits (research R6), pyright, no flag needed (research R15), and `just check` before merge. |

No principle fails. The one item that needs justifying is the existing hand-written
`tools/catalogue/capability_catalogue/capabilities.schema.json`; see Complexity Tracking.

## Project Structure

### Documentation (this feature)

```text
specs/011-tool-contract-middleware/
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
├── main.tsp                         # imports the four new files
└── tool/
    ├── descriptor.tsp               # Tool.Descriptor: ToolDescriptor, its unions, ToolName, NoArguments, NoPayload
    ├── registry.tsp                 # Tool.Registry: ToolRegistry, ToolRegistryEntry (generated instances only)
    ├── provenance.tsp               # Tool.Provenance: ProvenanceStamp
    └── audit.tsp                    # Tool.Audit: AuditEntry, AuditSettings

tools/gen/contracts_gen/
├── normalise.py                     # lifts x-tool and x-tool-payload out of the published schemas
├── tools.py                         # new target: registry.json and the bundled tool schemas
└── sources.py                       # the new output directory joins OUTPUT_DIRS and the drift check

packages/benchhand-contracts/src/benchhand_contracts/tools/   # generated, never edited
├── registry.json
└── <tool>.input.schema.json, <tool>.output.schema.json

packages/benchhand-core/src/benchhand_core/middleware/
├── __init__.py                      # Chain, ChainSlots, CallContext, ResultFinaliser, the public names
├── chain.py                         # the fixed six-step order, inbound, outbound and commit, the failure table (FR-061)
├── dispatch.py                      # tool lookup, unknown-tool and admin refusals, the argument budget (FR-064, FR-069)
├── parse.py                         # parse_arguments: the one strict parser every edge uses (FR-067)
├── finaliser.py                     # spec 004's ResultFinaliser, built per job start (FR-062)
├── step.py                          # Step protocol, CallState, ToolReport
├── registry.py                      # loads registry.json, binds bodies, filters admin and flags, the startup check (FR-070)
├── descriptors.py                   # the descriptor checks of data-model.md
├── digest.py                        # RFC 8785 and sha256 (research R5), shared with specs 002, 003 and 004; lands in B1
├── containment.py                   # resolves a path inside the allowed roots (FR-065)
├── findings.py                      # the chain's stable finding codes (research R7)
├── validation.py                    # also the JSON domain check (FR-067)
├── policy.py                        # StageCheck protocol, StageCheckUnavailable stub
├── audit.py                         # allowlisted entry, permissions, budget and rotation (FR-066, FR-068, FR-071)
├── provenance.py                    # allowlisted stamp (FR-066)
├── bounding.py                      # the call site of spec 008's cut, an identity until 008 B6 (FR-063)
├── cache.py                         # pass-through
└── telemetry.py                     # pass-through, with the field allowlist for whatever fills it

packages/benchhand-core/tests/
├── middleware/test_descriptors.py, test_digest.py, test_dispatch.py, test_parse.py, test_finaliser.py, test_containment.py,
│   test_validation_step.py, test_policy_step.py, test_audit_step.py,
│   test_provenance_step.py, test_allowlists.py, test_cut_seam.py, test_chain_failures.py
└── api/test_chain_wiring.py, test_chain_acceptance.py

tests/
├── test_tool_contracts.py           # the new contracts' examples, registry against contracts
├── test_contracts_gen_tools.py      # the registry target, including a const that must not compile
├── test_contracts_gen_bundles.py    # the bundled schemas against accepted and refused instances
├── test_call_path_imports.py        # FR-060: no edge module imports a tool body
└── test_installed_registry.py       # FR-070: load the registry from installed wheels

tools/chain_run/                     # dev only, not packaged: the record-copy run of T021

tools/catalogue/capability_catalogue/checks.py, capabilities.schema.json
docs/architecture/capabilities.yaml, capabilities.md (regenerated)
docs/contract/tool-descriptor.md     # how a tool author declares a tool (SC-008)
docs/contract/versioning.md          # the provisional entries for the four new contracts
```

**Structure decision**: the chain is a module of `benchhand-core` (research R1). Its generated inputs live in
`benchhand-contracts`, and its catalogue check in the existing catalogue tool. No new package.

## Contracts (TypeSpec under `contracts/`)

Each new contract starts provisional at `0.1.0`, like the envelope (`docs/contract/versioning.md:108`). It stays
at 0.x while benchhand is pre-release (ADR-0026, cut 13: a break bumps the minor version). *Superseded: the earlier
plan moved it to `1.0.0` when spec 24 registered the first tools in Phase 3.* The fields are in
[data-model.md](data-model.md); this section lists the models and their files.

**New** (this spec):

1. `contracts/tool/descriptor.tsp`, namespace `Tool.Descriptor`, root `ToolDescriptor`. It holds:
   - the fields `name`, `title`, `description`, `access`, `stage_gate_class`, `execution_mode`, an optional
     `idempotency_key`, `phase`, an optional `flag`, and `annotations` with `read_only`, `destructive`,
     `idempotent` and `open_world`;
   - the unions `Access`, `StageGateClass` and `ExecutionMode`;
   - the scalar `ToolName`, with the next-action pattern;
   - `NoArguments` and `NoPayload`, closed empty objects.

   The file also documents the two input-model extensions, `x-tool` and `x-tool-payload`. Its examples give one
   read, one write and one admin descriptor. **This is the first deliverable.**
2. `contracts/tool/registry.tsp`, namespace `Tool.Registry`, root `ToolRegistry`: `tools`, a list of
   `ToolRegistryEntry`. Each entry has `descriptor`, `input` and `payload`, each an `$id` with its `x-version`, and
   `input_schema` and `output_schema`. Only the generator writes its instances.
3. `contracts/tool/provenance.tsp`, namespace `Tool.Provenance`, root `ProvenanceStamp`:
   - `tool` and `contracts`, which holds the input and payload `$id` and version, for a known tool;
   - `unknown_tool: true` in their place for an unknown tool name (FR-043, FR-049, FR-066), with no name and no hash;
   - `benchhand_version`;
   - the shape change (cut-plan S15): `tool_sha256` is removed, and the `oneOf` requires exactly one of `tool` and `unknown_tool`. Contract `tool/provenance` goes from `0.1.1` to `0.2.0`, a minor bump because it breaks a 0.x contract (ADR-0026, cut 13). *Superseded: the earlier shape named an unknown tool by `tool_sha256`.*
   - `arguments_sha256`, using `Provider.Protocol.Sha256`;
   - `inputs`, a list of `{root?, path, sha256}`, where `root` names `user-config`, `package` or `provider` for a
     file outside the project (FR-065);
   - `providers`, a list of `{name, version, code_sha256?}`;
   - `cached`.
4. `contracts/tool/audit.tsp`, namespace `Tool.Audit`. Root `AuditEntry`:
   - `time`, using `Jobs.Job.Timestamp`;
   - `call_id`, `tool`, `access` and `stage_gate_class`, each optional for a dispatch refusal (FR-064). An unknown tool name gives `unknown_tool: true` and no `tool`, in the same exactly-one-of rule as the stamp, with no `tool_sha256`;
   - `arguments_sha256`, absent when validation refused;
   - `status`, using `Envelope.Envelope.EnvelopeStatus`;
   - `reason_code`, `finding_codes` and `duration_ms`. There is no free-text field (FR-066);
   - `job_id`, using `Jobs.Job.JobId`;
   - `provenance`.

   A second model, `AuditSettings`, holds `retention_days` and `rotate_bytes` (FR-047, FR-071). `budget_bytes` and `lock_wait_ms` are retired (ADR-0026).

   S15 hands both shape changes over together, because `AuditEntry` embeds `ProvenanceStamp` (`contracts/tool/audit.tsp`) and a change to the audit model alone can't produce a valid stamp for an unknown tool. `tool/audit` goes from `0.1.1` to `0.2.0`. The generator regenerates every composed schema that embeds the stamp, `tool/audit` and `envelope/envelope`, with the minor bump the breaking-change check asks of each. The arguments digest `arguments_sha256` stays separate and is unchanged.

**Changed, in contracts other specs own** (requested here, made in the owning spec's contract task):

| File | Change | Owner | Version |
| --- | --- | --- | --- |
| `contracts/common/finding.tsp` | a way to name a tool argument without a project file, and the rule's schema path | spec 008 | minor |
| `contracts/common/finding.tsp` | `Finding.path`'s rule lifted into a named project-relative path scalar, which the stamp reuses | spec 008 | patch |
| `contracts/envelope/envelope.tsp` | optional `provenance: Tool.Provenance.ProvenanceStamp` | spec 008 | minor, provisional |
| `contracts/envelope/envelope.tsp` | `EnvelopeNextAction.tool` references `Tool.Descriptor.ToolName` | spec 008 | patch |
| `contracts/provider/protocol.tsp` | the code digest in `InitializeResult` | spec 010, FR-029 | minor, Phase 4 |

Until the `ToolName` change lands, a contract test holds the two patterns equal.

**Generated** (never written): `registry.json`, the bundled input and output schema of each tool, the pydantic
models of the four contracts, their TypeScript types and their reference docs.

## Build order and phases

The order is the one the owner asked for. At the tasks step each block is a label (`b1` to `b5`) on the task beads under
the implement step, and `blocks` edges between those tasks carry the block order. A block that needs another spec's
contract links to that spec's epic as `related` and names the wait in the task, with a stub swap bead where a stub
stands in (beads ledger rule).

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Descriptor contract, digest and catalogue check** (first deliverable) | 2 | nothing | Consumers keep their descriptor values as the tables in their specs (spec 001, FR-052; spec 003, FR-050). **Swap**: each owning spec writes its table as a `const` once B1 merges. |
| **B2. The chain, dispatch and the call-path rule** | 2 | B1 | Spec 24 can integrate `Chain.call` against the pass-through steps. The cut call site is an identity until spec 008's B6. |
| **B3. Validation, audit, provenance and the finaliser** | 2 | B2, and four other specs: spec 008 (M1 `bhn-ivuq`, M2 `bhn-2sa4`), spec 003 (the logs zone), spec 004 (the `ResultFinaliser` protocol, `bhn-dpom`) and spec 009 (the audit table `bhn-x2a0`, M9) | The finding order uses a stable severity sort; **swap** to spec 008's builder (research R7). The audit writes to `.benchhand/logs/audit/`; **swap** to spec 003's logs-zone path once its storage service lands. The stamp's `inputs[].path` copies `Finding.path`'s rule under a temporary equality test until spec 008's shared scalar lands (**swap**). The audit settings come from the chain's configuration until spec 009's loader reads its audit table (**swap**). Argument findings have no stub, because a finding without a file isn't valid today: this part blocks on M1. |
| **B4. Policy slot** | 2 | B2; spec 001's stage check (FR-043); spec 004's refusal of seal, freeze and release kinds in `jobs.start` (M4) | `StageCheckUnavailable` refuses every `seal`, `freeze` and `release` call. **Swap**: `ChainSlots.stage_check` takes the engine's check, and the policy tests rerun. |
| **B5. Cache and telemetry slots** | 2 | B2 | They stay pass-throughs. The fact cache fills the cache slot in Phase 4, and spec 24 fills the telemetry slot. |

What each block holds:

- **B1**:
  - the `tool/descriptor` and `tool/registry` contracts;
  - the normaliser's lift of `x-tool` and `x-tool-payload`, and the registry generator target;
  - the bundled input and output schemas, a separate task (analyze C7), with `payload` optional (FR-010);
  - the checks in `descriptors.py`;
  - `digest.py`, so specs 003 and 004 can reuse it early (ledger 004-M4);
  - the `capabilities.schema.json` vocabularies by `$ref`, and the catalogue check against `registry.json`;
  - the catalogue edits of FR-016 to FR-019 and FR-059, with bead `bhn-9rf` enrolled;
  - `docs/contract/tool-descriptor.md`.
- **B2**:
  - `step.py`, `chain.py`, `registry.py` and `findings.py`;
  - six pass-through steps in the fixed order, with inbound, outbound and commit;
  - `dispatch.py`: unknown-tool and admin refusals by trusted surface, and the argument budget (FR-064,
    FR-069);
  - the failure table (FR-061);
  - `parse.py`, the strict parser, with the size and depth budget (FR-067, FR-069);
  - `bounding.py`, the cut call site, an identity until spec 008's B6 (FR-063). On `cli` it calls
    `refresh_guidance()` once the finding-order swap lands;
  - the startup integrity check and the installed-package smoke test (FR-070);
  - the call-path import rule and the Phase 2 entry check (FR-060);
  - the wiring test with recording steps and synthetic tools (FR-056).
- **B3**:
  - `validation.py`, with the JSON domain check (FR-035 to FR-037, FR-067);
  - `containment.py` (FR-065);
  - `provenance.py` and the `tool/provenance` contract (FR-048 to FR-052);
  - `audit.py` and the `tool/audit` contract (FR-043 to FR-047, FR-068);
  - the output allowlists (FR-066); the seeded-secret test is superseded by ADR-0026;
  - the audit rotation and pruning by age (FR-071); the byte budget is superseded by ADR-0026;
  - `finaliser.py`, the chain's implementation of spec 004's `ResultFinaliser`, over the real steps (FR-062);
  - the cut-seam test, which waits on spec 008's B6 (FR-063, SC-012). It also checks the handle's
    `envelope.handle_not_saved` and `envelope.handle_expired` outcomes (FR-029) and the order of later findings
    (FR-028).
- **B4**: `policy.py`, with the `StageCheck` protocol, the `StageCheckUnavailable` default, the refusal in spec
  001's FR-010 shape, and the job start through the same slot (FR-023).
- **B5**: `cache.py` and `telemetry.py` as pass-throughs, and the US7 envelope-equality test.
- **Closing**: the final-chain acceptance test through the real steps, after B3, B4 and B5 (FR-056), then the
  record-copy run of the review gate.
- **B4**: `policy.py`, with the `StageCheck` protocol, the `StageCheckUnavailable` default, the refusal in spec
  001's FR-010 shape, and the job start through the same slot (FR-023).
- **B5**: `cache.py` and `telemetry.py` as pass-throughs, and the US7 envelope-equality test.

**Later phases, done by other specs over this one**:

- **Phase 3, spec 24** hosts the chain, registers tools from `registry.json`, and evaluates flags once. It turns
  off the SDK's input validation (R13), parses arguments in the JSON domain of FR-067, sets the request budgets,
  and defines the OpenTelemetry boundary of the telemetry slot. Its acceptance runs the server conformance, the
  MCP entry check of FR-060 and the start refusal for a tool without a descriptor (FR-056).
- **Phase 3, spec 009** routes `debug call`, the read-only subcommands and `benchhand policy set` through
  `Chain.call`, and adds the `debug call` and command-line entry checks of FR-060.
- **Phase 3, spec 008** adds bounded results and `result.retrieve` (FR-058). The chain's cut call site then calls
  `bound()` (FR-063).
- **Phase 3**: each owning spec declares its tools' descriptors. The four `tool/*` contracts stay at 0.x (ADR-0026, cut 13; the earlier promotion to `1.0.0` is superseded).
- **Phase 4, spec 010** reports providers with their code digests to the provenance step, and declares the
  provider-CLI mount's two descriptors.
- **Phase 4**: the fact cache fills the cache slot.

Spec 004 is needed from B4 on, because a job start passes the policy slot, and for the result finaliser of FR-062,
which spec 004's B5 calls. Until the job tools exist in Phase 3, the wiring and acceptance tests cover job starts
with a synthetic `sync-or-job` tool.

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 001 at `33048e74`;
- 003 at `c9ebeaf1`;
- 004 at `72f96c27`;
- 008 at `2723ad27`;
- 009 at `b1c12eb2`;
- 010 at `260609ab`.

**Consistent**:

- Spec 001:
  - FR-043 to FR-046 give the stage check;
  - FR-030 and FR-050 keep the policy change CLI-only;
  - FR-052 holds the flow tools' descriptor values and matches this spec's vocabularies;
  - FR-054 and FR-055 leave the chain's work to this spec.
- Spec 003: FR-044 puts the audit under `.benchhand/logs/`; FR-050 to FR-053 hold the `version.seal` and
  `version.parts` descriptors.
- Spec 004: FR-019 names the `idempotency_key` field; FR-046 and A-14 defer to this spec.
- Spec 008:
  - FR-039 and FR-040 leave the retrieve call's descriptor to this spec;
  - FR-008 gives the finding order;
  - its Phase 2 builder and Phase 3 bounded results match this plan.
- Spec 009: FR-007, FR-023, FR-046 and FR-047 route through the chain and keep `debug call` off admin descriptors.
- Spec 010: FR-029, FR-047, FR-053, FR-066, FR-068 and FR-070 match this spec.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | 008 | `Finding.path` is required and names a project file (`contracts/common/finding.tsp:27`), and `Finding` has no field for a schema path. Spec 008's FRs add only `line` (FR-007) and quantities (FR-012). This spec's FR-038 assigns that change to spec 008, but spec 008 lists no requirement for it. | B3's argument findings can't validate. FR-035 needs the pointer and the schema path. | Spec 008 adds an FR and a contract task: a finding about a tool argument, with no file, carrying the schema path. **Decided** (lead, 2026-11-28): spec 008 takes it on, and B3 blocks on it. |
| M2 | 008 | Spec 008's envelope entity and FRs have no provenance part. This spec's FR-052 says spec 008 places the stamp. | FR-048 can't be met. | Spec 008 adds optional `provenance` to the envelope, referencing `Tool.Provenance.ProvenanceStamp`. |
| M3 | 008 | No spec 008 FR says that a cut payload stays valid against the tool's payload contract. This spec's FR-037 assumed it. | A truncated result could fail outbound validation and turn into `error`. | **Fixed** at analyze: FR-037 cites spec 008, FR-037 and FR-041, and FR-063 places the cut after provenance and before the outbound validation, with one seam test (lead decision 008-Q2). |
| M4 | 004 | `jobs.start` takes a job `kind` and arguments (spec 004, FR-019), and this spec gives it class `none` (FR-017). FR-023 needs a job start to pass with the descriptor of the tool whose work it runs, and spec 004 maps no kind to a tool. | A release started through `jobs.start` with a release kind would skip the stage check. | **Decided** (lead, 2026-11-28): `jobs.start` refuses seal, freeze and release kinds, and only the tool of that class starts such a job (spec FR-023). Spec 004 adds the refusal. |
| M5 | 004 | Spec 004's inputs digest (FR-020) names no algorithm. This spec's arguments digest is the sha256 of RFC 8785 JSON (FR-049). | The audit's digest and the journal's digest of the same call could differ. | Spec 004 reuses `benchhand_core.middleware.digest`, which lands in B1. The digest leaves out the idempotency key field (FR-049, ledger 004-Q5). This doesn't block. |
| M6 | 004 | Spec 004 doesn't say that `jobs.result` returns the envelope the chain finalised when the job ended (FR-023, research R11). Where a finished result is kept is ADR-0023's open item. | The stamp and the first audit entry of a job's result could be missing. | **Decided** at analyze: spec 004's B5 calls `ResultFinaliser` once per job, and `jobs.result` nests the finalised envelope (FR-062, ledger 004-M3). |
| M7 | 003 | This spec's FR-059 takes `version.seal`'s catalogue phase from FR-017, which gives none. Spec 003, FR-050 puts the MCP tool in phase 3 and the service in Phase 2. | The catalogue entry's phase is ambiguous. | **Fixed**: FR-017 and FR-059 give `version.seal` phase 3, and the spec's assumption names the Phase 2 service and the phase 3 tool. |
| M8 | 009 and 008 | FR-043 and FR-045 put one audit entry per call in the project's `.benchhand/logs/`. These calls can run without a project: `doctor` (spec 009, FR-023), `setup`, and `flow.guide` with no project (spec 008, FR-020). | There is no place for their entries. | **Decided** (lead, 2026-11-28): such a call writes to `logs/audit/` under the user state directory, `BENCHHAND_STATE_DIR` or the platform default (spec FR-045). |
| M9 | 009 | Spec 009 owns `benchhand.toml` (lead, 2026-11-28), and lists no audit setting. FR-047's retention setting lives there. | Until spec 009 adds it, the setting can't be read from a file. | `AuditSettings` is defined in `tool/audit`, and spec 009 composes it into `benchhand.toml`. The chain defaults to 30 days until then. Spec 009 is a dependency of B3's retention part (spec FR-047). |
| M10 | 001 | This spec's US4 and FR-039 cite spec 001, FR-046, the shipped stage rules, for the stage check the policy step calls. That check is spec 001, FR-043. | **Fixed**: US4 and FR-039 cite spec 001, FR-043. |
| M11 | catalogue and 009 | The catalogue's CLI entries carry both `access` and `role`. `rules compile` is `write` with role `admin`, and `debug call` is `write` with role `dev`. This spec reclassifies only `policy set`, `setup` and `<provider> <cmd>` (FR-007, FR-019). | The other CLI entries keep the old vocabulary. | Spec 009 classifies its CLI entries when it writes their descriptors. B1 changes only the entries this spec names. |
| M12 | 24, not written | This plan relies on spec 24 for four things: registration from `registry.json`; SDK input validation turned off (mcp 1.30.0 defaults `validate_input=True`, research R13); no FastMCP decorated tools; and flags evaluated once and passed to the registry. | If spec 24 misses one, FR-036 or FR-013 breaks at the server. | **Requirement on spec 24**, which already lists it: register every tool from `registry.json` with the SDK's input validation off and without FastMCP decorated tools, and pass the flags evaluated once at start to the registry. |

Spec 009, FR-018 keeps `record migrate` outside the chain until spec 46 declares its descriptor. It isn't a
declared tool, so FR-022 holds. The call-path import rule lists it as its only exception, and spec 46 removes that
exception when it routes the command through the chain (FR-060).

## Constitution Check (after design)

| Principle | Result | What the design added |
| --- | --- | --- |
| I | Pass | `Chain.call` is the one entry point. The registry refuses an admin descriptor for MCP. |
| II | Pass | Four new contracts. The descriptor values are `const`s that the compiler checks, and the registry and the tool schemas are generated (research R2, R3). Changes to other specs' contracts go through those specs. |
| III | Pass | The provider list comes from spec 010's host report. The chain imports neither the SDK nor a provider. |
| IV | Pass | The `StageCheck` protocol carries no rule. The stub refuses and never allows. |
| V | Pass | The commit phase writes the final status to the audit and stores an ok miss in the cache (research R6). A step failure becomes a named finding. Unknown means refuse. |
| VI | Pass | The audit is JSON Lines under `.benchhand/logs/audit/`, pruned by age, and read by nothing. The stamp holds no time. |
| VII | Not applicable | |
| VIII | Pass | The oracle cases are ported as tests. No prototype code is ported. |
| IX | Pass | The wiring test checks the order, and the final-chain acceptance test drives the real steps. The stand-in stage check is test-only, and no test checks a mock against itself. |
| X | Pass | Each output has a field allowlist, and the audit holds digests and codes only. The seeded-secret test is superseded by ADR-0026. SPDX headers are on every new file. |
| Constraints | Pass | Every step method takes one argument (`PLR0913`). There is no flag (research R15). |

## Decisions on the plan's questions

The lead decided all four on 2026-11-28:

1. **Q1, the argument finding (M1)**: yes. Spec 008 adds a finding about a tool argument, with no project file
   and with the rule's schema path. B3 blocks on it.
2. **Q2, job kinds (M4)**: (b). `jobs.start` refuses seal, freeze and release kinds. Only the tool of that class,
   such as `version.seal` or `release.package`, starts such a job from its own body. Spec 004 adds the refusal.
3. **Q3, the audit without a project (M8)**: the entry goes to `logs/audit/` under the user state directory,
   `BENCHHAND_STATE_DIR` or the platform's user state folder.
4. **Q4, the commit phase**: accepted. `commit` writes the audit line, stores a cache miss and emits telemetry,
   in that order, after validation's outbound check (research R6).

## Decisions at analyze

The owner approved the analysis on 2026-11-28. How each finding lands in the design:

| Finding | Design | Where |
| --- | --- | --- |
| C1 | `tests/test_call_path_imports.py` walks the edge packages' imports and fails on a direct tool-body import; no exception for `record migrate`, which imports no tool body (bhn-nwazt) | B2; FR-060 |
| C2 | the failure table in `chain.py`, one test per row | B2; FR-061 |
| C3 | spec 004's `ResultFinaliser.finalise(finished) -> bytes`, built per start with the starting call's context, digest and tool report | B3; FR-062; research R11; [The finaliser seam](#the-finaliser-seam-with-spec-004) |
| C4 | `bounding.py` sits between outbound provenance and outbound validation; the seam test waits on spec 008's B6 | B2, B3; FR-063; research R17 |
| C5 | wiring test in B2, final-chain acceptance after B5, the record-copy run as a dev tool in T021 | FR-056 |
| C6 | a temporary path-equality test and a swap bead; spec 009 retention case in the audit task | B3 |
| C7 | registry generation and schema bundling are two tasks | B1 |
| C8 | the raw value stays outside `CallState` and reaches validation alone, through `check(raw, call)` | data-model.md; research R6 |
| C9 | the tool decides `pending` before it starts; hit and miss stamps differ only in `cached` | FR-011, FR-050 |
| S1 | `dispatch.py` looks up per surface: `mcp` and `debug` leave out admin, `cli` includes it, from a surface set by edge code (ledger 009-M7) | B2; FR-064 |
| S2 | `containment.py` resolves at open time, links followed, regular files only, inside the project or a named root (ledger 009-M2) | B3; FR-065; research R18 |
| S3 | one allowlist per output (the seeded-secret test is superseded by ADR-0026) | B3; FR-066 |
| S4 | the I-JSON check before schema validation, one parsed value | B3; FR-067 |
| S5 | best effort, private permissions, model-written lines, a finding on a failed append | B3; FR-068 |
| S6 | 1 MiB and 64 levels at dispatch; result budgets in spec 008, request budgets in spec 24 | B2; FR-069 |
| S7 | registry load checks and an installed-wheel smoke test | B2; FR-070 |
| S8 | 64 MiB budget, 8 MiB rotation | B3; FR-071 |

## The finaliser seam with spec 004

One signature, from spec 004's research R10 and data model, which this plan adopts (FR-062):

```text
class ResultFinaliser(Protocol):                      # spec 004, benchhand_core.jobs.finalise (bhn-dpom)
    def finalise(self, finished: FinishedJob) -> bytes: ...

FinishedJob                                            # spec 004
    job_id, tool, arguments (validated), status (succeeded | failed | cancelled), output (bytes or none)

CallState.job_finaliser() -> ResultFinaliser           # spec 011, benchhand_core.middleware.finaliser (bhn-zjg6)
    holds: CallContext, descriptor, arguments_sha256, ToolReport of the starting call
```

- The tool body calls `call.job_finaliser()` and passes the result in spec 004's `JobStart`.
- Spec 004's service calls `finalise` once when it reaps a job, and writes the returned bytes as the kept result.
- The bytes are RFC 8785 canonical JSON of the finalised envelope, so spec 004's `resultSha256` is their sha256.
- Spec 004 builds the protocol in `bhn-dpom`, and `bhn-zjg6` waits on it. Spec 004 never waits on spec 011 for it.

## Changes listed for other specs' analyze

This pass doesn't edit other specs. Each change goes to the owning spec's analyze step:

| # | Spec | Change | Why |
| --- | --- | --- | --- |
| A1 | 004 | The data model names `FinishedJob` and its fields: job id, tool, validated call arguments, final status and output or none. `ResultFinaliser` stays `finalise(finished) -> bytes`. | FR-062 builds on it; the data model names the argument only as "finished". |
| A2 | 004 | The returned bytes are RFC 8785 canonical JSON, and `resultSha256` is the sha256 of those bytes. | It keeps one digest rule for the kept result (research R11 of spec 004). |
| A3 | 004 | `bhn-dpom` drops "agree its signature with bhn-zjg6, which names `finalise(job_id, tool_name, envelope)`". The agreed signature is A1's. | That signature is retired. |
| A4 | 004 | FR-049 says "MUST NOT run the chain again" of the kept result only. The `jobs.result` call's own envelope passes the chain, with its own audit entry and stamp (lead decision 004-Q4). | The verify found the text reads as if the lookup call itself skipped the chain. |
| A5 | 004 | A test in spec 004 shows the kept bytes survive a restart, and that repeated `jobs.result` lookups return them unchanged. | FR-062's lookup moment relies on it; the finaliser can't test persistence. |
| A6 | 008 | FR-037 says what happens when the parts it keeps whole don't fit the bound: spec 011's fallback (FR-063). The fallback keeps the fields each status requires, and moves a reason over `FALLBACK_REASON_BYTES` and the guidance to the saved result. | Today FR-037 assumes they always fit, and keeps the reason and guidance whole. |
| A7 | 008 | A retrieve handle is bound to the call's project as well as its session. The saved results have byte and count limits, and a defined refusal when they're full. | FR-069 passes the project and session; the limits and refusals are spec 008's (analyze S6). Spec 008 applied this at `8524b8b3` (FR-048), and FR-029 names its outcomes (lead amendment for 008, after the approval packet). |
| A8 | 004 | A `contracts/jobs/job.tsp` change, so that a job handle has a largest serialised form: `Timestamp` and `OptionalTimestamp` take UTC only, `Z` with at most three fractional digits. `logPath` and `resultPath` get `maxLength` 512 and a pattern with no control characters. `error` gets `maxLength` 500, and `progress.message` keeps 500. `ExitCode` gets a numeric bound inside the I-JSON safe-integer range; today it is unconstrained, and the validator accepts 9007199254740993, which doesn't round-trip through binary64. Every other string or number in the handle gets an explicit bound. The limits are proposals for 004 to set. A narrower timestamp refuses instances it accepts today, so 004 chooses the version step. Spec 004 task `bhn-mol-zg6.2` carries the change. | FR-063's pending fallback keeps the handle whole within `JOB_HANDLE_MAX_BYTES`. A re-verify measured a schema-valid pending envelope at 20,288 bytes through the fractional digits alone. T025 waits on `bhn-mol-zg6.2` through a `blocks` edge (a 011 leaf-swap exception). |
| A9 | 008 | `common/finding`'s `Finding` gains an optional `after_cut`, only ever `true`. The chain sets it on every finding a step adds after the cut, or after `refresh_guidance()` on `cli`. A saved finding never carries it. | FR-028: a client tells the later findings from the saved ones, which `result.retrieve` returns (lead amendment for 008, after the approval packet). Spec 008 is adding it. |

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`, which is optional. It
was not run. To run it: `/speckit.agent-context.update`.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| `tools/catalogue/capability_catalogue/capabilities.schema.json` stays a hand-written JSON Schema | It is the existing schema of a planning document, not a message or a record shape, so constitution II doesn't cover it. This plan replaces its access, class and mode values with `$ref`s to the published descriptor schema, so it copies none of the descriptor's vocabulary. | Moving the catalogue's schema into `contracts/` would publish a planning document as a product contract. |
| A third step method, `commit` | It keeps the audit's status equal to the final envelope's, and the cache's entry the final stamped envelope (research R6). | Writing the audit during the outbound pass records the status from before validation's outbound check, which can be wrong. |
