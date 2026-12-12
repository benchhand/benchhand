<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Record validation and evidence

**Branch**: `specs/007-record-validation-evidence` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/007-record-validation-evidence/spec.md`, owner's list item 23. Clarify
signed off by the owner on 2026-11-28. The plan-alignment session of 2026-11-28 applied this spec's items from the
cross-spec ledger (spec commit `b3fd5e6a`).

## Summary

Validate gains the cross-document rules of `docs/specs/record-validation.md`. The evidence assessment gains the
`not_applicable` result, the service-class table that spec 001's gates read, and the rules for checks that a seal
carried. The plan builds it in this order:

1. The service-class table and its scope judgement. Spec 001's gate block B6 waits on it, so it lands first and
   alone.
2. The verification-row contract, then the matrix reader and its rules.
3. The evidence-cell rules, after spec 003's path changes.
4. Completeness, then the stage-aware missing-document rule over spec 001's `FlowStage.outputs`.
5. The four ported design-rule families and the `record/assembly` change.
6. The parts that wait on spec 003: margins from a sealed version, carried checks and the label collision.
7. In Phase 3, the three tools' descriptors.

Everything but the descriptors is Phase 2 library code in `benchhand-core`. Nothing here writes a record file, and
nothing adds a command.

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand-core/pyproject.toml`; ruff `target-version =
"py312"`). TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**: `benchhand-contracts` (the generated pydantic models and the published schemas), pydantic
v2 and PyYAML, all already in core. No new dependency. Validate calls no git; the assessment's path judge already
does (`record/evidence/path_judge.py:40`).

**Storage**: none. Validate and the assessment read the record and the sealed versions. The service-class table is
package data.

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/record/` and `tests/record/evidence/`;
- contract tests in `tests/` for the new and changed contracts' examples and the shipped table;
- no API test until Phase 3, when the descriptors exist.

The test names for the register entries come from `docs/specs/record-validation.md`, "Issue register". The oracle
cases ported from `reference/`, by file:

- `reference/skills/cad-record/tests/test_design_rules.py`: `:88` (the lamp example is clean at parts), `:92-125`
  (retainers), `:127-202` (torque paths), `:272-297` (margins, including the version snapshot at `:297`),
  `:334-362` (visibility) and `:369` (the margin default). The case at `:288` expects a raise. The port expects a
  named finding instead (research R11).
- `reference/skills/cad-record/tests/test_evidence.py`: `:753`, `:756`, `:768`, `:782`, `:791` and `:795`, the
  scope half of each (research R3).

The migrate reference test, `packages/benchhand-core/tests/record/test_migrate_service.py:52`, reruns with every
block (FR-029, SC-003). All test data is synthetic or the public lamp-arm fixture (FR-030).

**Target Platform**: wherever the core runs: macOS and Linux natively, and Windows through the container. Pure
Python.

**Project Type**: a library module in the uv workspace, with contract changes and one packaged data file.

**Performance Goals**: validate on the lamp-arm record stays under 1 s (estimate, measured in the phase doc). Every
new rule is linear in the documents it reads. The work bounds of FR-041 cap a record that users open: a 4 MiB text cap on every record file, and 64 levels and 1,000 aliases
for each record YAML document, which the one bounded loader in `record/formats.py` applies. The row and part-folder
counts have no bound of their own. An assessment is capped at 10,000 files and 1 GiB of hashed bytes. The values
are estimates, set well above the lamp-arm record, and live as named constants beside the reader that applies
them.

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:43`): `C901` at most 10 (`pyproject.toml:48`), and `PLR0912` (12),
  `PLR0915` (50) and `PLR0913` (5) at ruff's defaults. The torque walk and the CSV reader are split into helpers for
  that reason.
- `just typecheck` must report no errors.
- `just contracts-check` must pass, including the breaking check (research R6).
- No new feature flag: every rule is a finding on a library call, and nothing reaches a user until Phase 3.

**Scale/Scope**: about 15 new rules across 9 modules, 1 new contract, 2 changed contracts, and 3 descriptors in
Phase 3. A record holds tens of documents and up to a few hundred parts and verification rows (estimate).

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | Phase 2 adds no tool and no command (FR-028). The three tools are Phase 3 descriptors that run through spec 011's chain. |
| II. Contracts have one source | Pass | The service-class table's shape, the verification-row change, the torque-path change and the Phase 3 tool models are TypeSpec under `contracts/`. The table's values are data checked against the contract (research R2). The CSV reader takes its columns from the generated model (research R4). |
| III. Every integration is a provider | Pass | No provider, kernel or git call in validate. The build's use of the completeness rule belongs to `model-build`. |
| IV. Flow is data, rules are CEL, gates guide | Pass | The stage that produces a document comes from `flow.yaml` (FR-014). The rules' stage starts follow the oracle tests and the `Stage` enumeration. Validate holds no gate logic; spec 001 applies the scope judgement. |
| V. Results are honest | Pass | Every malformed input is a named finding (FR-026). A skipped item is named (FR-027). A staged result is never credited (FR-035). An unknown class puts everything in scope. Until spec 001 ships stage outputs, validate reports more, never less (research R9). |
| VI. Record is the truth | Pass | Validate and the assessment are read-only. The table is shipped data, and nothing is cached on disk. |
| VII. STEP AP242 | Not applicable | No geometry or exchange format is involved. |
| VIII. Rewrite to the prototype's behaviour | Pass | The design rules and the scope table port the prototype at the reference commit, and the oracle tests are ported, not edited. One departure is deliberate: a malformed margin is a finding, not a raise (research R11). |
| IX. Tests test real behaviour | Pass | Each rule's test runs validate or the assessment on a synthetic record. The scope test compares the judgement with captured prototype answers. |
| X. Public by default | Pass | Synthetic records and the lamp-arm fixture only. New files carry SPDX headers. |
| Constraints | Justified | Python in the uv workspace, the ruff limits, pyright and `just check`. The breaking check rejects the verification-row change as a minor bump, so it is a major bump (lead, 007-Q3); see Complexity Tracking. |

No principle fails.

## Project Structure

### Documentation (this feature)

```text
specs/007-record-validation-evidence/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
└── quickstart.md    # Phase 1
```

There is no `contracts/` folder under the spec. Shapes have one source, `contracts/` at the repository root
(ADR-0017). The section [Contracts](#contracts-typespec-under-contracts) lists what this plan adds there.

### Source code (repository root)

```text
contracts/
├── main.tsp                               # imports the new files
├── record/
│   ├── service-scope.tsp                  # new: Records.ServiceScope (B1)
│   ├── verification-row.tsp               # changed (B2)
│   └── assembly.tsp                       # changed: torque_path.type (B7)
└── validation/
    └── tools.tsp                          # new in Phase 3: Validation.Tools (B12)

packages/benchhand-core/src/benchhand_core/record/
├── validate.py                            # the host: composes the rules below
├── formats.py                             # the verification CSV by header name (B3)
├── rules/
│   ├── verification.py                    # criteria drift, not_applicable coverage (B3)
│   ├── decisions.py                       # the shared unknown-decision rule (B3)
│   ├── evidence_cells.py                  # new (B4)
│   ├── completeness.py                    # new, shared with the build (B5)
│   ├── stage_documents.py                 # new (B6)
│   ├── bom.py                             # skips what completeness reports (B5)
│   ├── torque.py                          # new (B7)
│   ├── retention.py                       # new (B7)
│   ├── margins.py                         # new (B8, B9)
│   └── visibility.py                      # new (B8)
└── evidence/
    ├── data/service-scope.yaml            # new: the table (B1)
    ├── scope.py                           # new: loader and scope judgement (B1)
    ├── assess.py                          # _verification: not_applicable, shared decision rule (B3)
    ├── paths.py, path_judge.py            # the shared location rule (B4), after spec 003 B9
    └── ledger.py, reader.py               # carried-check citations (B10), after spec 003 B9

packages/benchhand-core/tests/record/
├── test_record_validate.py                # the register tests and the rule tests
├── test_design_rules.py                   # new: the ported oracle cases
└── evidence/
    ├── test_service_scope.py              # new: equivalence and consumer tests
    ├── service_scope.412b5d9.json         # new: captured prototype answers
    ├── capture_service_scope_412b5d9.py   # new: the capture script
    └── test_evidence.py                   # not_applicable, staged and carried checks

tests/
└── test_record_contracts.py               # the new and changed contracts' examples and the shipped table

docs/contract/versioning.md                # the verification-row and assembly entries, the migration note
docs/architecture/capabilities.yaml        # the three tools' entries move to the descriptor vocabulary (B12)
```

**Structure decision**: no new package or module tree. Each rule family is one module under `record/rules/`, and
`validate.py` stays the one host (research R1).

## Contracts (TypeSpec under `contracts/`)

The fields are in [data-model.md](data-model.md). This section lists the models, their files and their versions.

**New**:

1. `contracts/record/service-scope.tsp`, namespace `Records.ServiceScope`, root `ServiceScopeTable`, provisional
   `0.1.0`. It holds:
   - `always_in_scope`, a list of obligation family prefixes;
   - `classes`, a map from service class to `ServiceClassPolicy`, with `families` (a list of prefixes, or `all`),
     `levels` and `claims` (each a set of `Common.evidence_level`), and the booleans `trial` and `waivers`.

   Its example is self-contained and valid; the shipped table's values are checked in B1's table task. **This is the
   first deliverable**: spec 001's B6 blocks on it. Migration note:
   none; it is a new contract that no record holds.
2. Phase 3: `contracts/validation/tools.tsp`, namespace `Validation.Tools`, provisional `0.1.0`. It holds
   `EvidenceAssessInput`, `EvidenceDigestInput` and the `EvidenceDigest` payload, and the three descriptors as
   `const`s typed by `Tool.Descriptor.ToolDescriptor` (spec 011). Migration note: none.

**Changed** (this spec owns the changes):

| File | Namespace | Change | Version |
| --- | --- | --- | --- |
| `contracts/record/verification-row.tsp` | `Records.VerificationRow` | `result` gains `not_applicable`; optional `reason` and `decision`; a `not_applicable` row needs one of them, and a `waived` row needs both | `1.0.0` to `2.0.0` (lead, 007-Q3); a minor bump fails the breaking check (research R6). Migration note: a `waived` row needs both columns. |
| `contracts/record/assembly.tsp` | `Records.Assembly` | `torque_path.type` gains `weld`, `braze` and `solder` | minor: `1.0.0` to `1.1.0`, or the next minor after spec 005's or 006's change. Migration: none. |

**Changed, in contracts other specs own**: none. This spec reads `FlowStage.outputs` (spec 001, B1) and reuses
`Common.Finding` (spec 008, B1) without changing them.

**Generated** (never written): the pydantic models and TypeScript types of every file above, their reference pages,
and in Phase 3 the registry entries and bundled tool schemas.

## Tools (Phase 3)

Each tool is a spec 011 descriptor, a `const` in `contracts/validation/tools.tsp` (B12). The values come from the
catalogue (`docs/architecture/capabilities.yaml:3493`, `:3639` and `:3653`). The names are the catalogue's (lead,
2026-11-28, 007-Q4).

| Tool | Access | Stage-gate class | Execution mode | Idempotency key | Phase | Flag | Annotations |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `record.validate` | `read` | `none` | `sync` | none | 3 | none | read-only, not destructive, idempotent, closed world |
| `evidence.assess` | `read` | `none` | `sync-or-job` | none | 3 | none | read-only, not destructive, idempotent, closed world |
| `evidence.digest` | `read` | `none` | `sync` | none | 3 | none | read-only, not destructive, idempotent, closed world |

The input and payload contracts are in [data-model.md](data-model.md#phase-3-tool-contracts-new). Each description
says what the tool does and its precondition, never when to call it (critique C2, FR-044):

| Tool | Title | Description |
| --- | --- | --- |
| `record.validate` | Validate the record | Checks the project's record against its contracts and the cross-document rules, and returns the findings. Needs a project with a record. Changes nothing. |
| `evidence.assess` | Assess the evidence | Assesses the evidence of one sealed version: each obligation's status, the per-level facets and staleness. Needs a sealed version; without `version`, reads the latest. A large version runs as a job. |
| `evidence.digest` | Compute the acceptance digest | Returns the acceptance digest of one sealed version and the inventory of hashed files. Needs a sealed version; without `version`, reads the latest. |

Version selection, the refusals and the `pending` preflight are FR-044. The inputs each tool reports to the chain are
FR-045.

## Build order and phases

Each block is one feature bead at the tasks step. A block that needs another spec's contract blocks on that spec's
contract feature only, with a stub swap bead where a stub exists.

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Service-class table** (first deliverable, for spec 001 B6) | 2 | nothing | None. |
| **B2. Verification-row contract** | 2 | nothing (2.0.0, lead 007-Q3) | None. |
| **B3. Verification matrix** | 2 | B2 | None. |
| **B4. Evidence cells** | 2 | B3; spec 003 B9, for merge order (M8 of 003) | None. Without B9, B4 would edit the same path modules. |
| **B5. Completeness** | 2 | nothing; spec 006 B2 (the role resolver, `rules/roles.py`) for FR-017's role filter | Every occurrence counts as `product`, which is the record on `main`: no occurrence has a role yet. **Swap**: the BOM-row check takes the placed part numbers from 006's resolver, and the IR-218 test gains a context and a tooling occurrence. 006 B2 also changes `rules/bom.py`'s quantity rule, so whichever lands second rebases. The build's call is `model-build`'s. |
| **B6. Stage documents** | 2 | spec 001 FR-058 (`FlowStage.outputs`, 001 B1) and the shipped flow with outputs (001 B3, M3) | With no stage-output map, validate keeps reporting every missing document at every stage. **Swap**: the flow engine and `record.validate` build the map from the loaded flow definition (FR-014), and the RV-6 tests rerun on the shipped flow. The fallback is not accepted as shipped behaviour, so both review gates wait on the swap. |
| **B7. Torque paths and axial retainers** | 2 | nothing; spec 005's and spec 006's `record/assembly` changes, for version order only. The `record/assembly` contract task ships alone; the joining-operation rule waits on it and on the torque walk | None. |
| **B8. Clearance margins and visibility bindings** | 2 | nothing | None. |
| **B9. Margins from a sealed version** | 2, or the phase of spec 003's snapshot reader | B8; spec 003's version-snapshot reader (003 FR-015, B7) | None: the block waits. US7 is P3 and blocks nothing. |
| **B10. Carried and staged check results** | 2 | spec 003 B9 (the reader accepts `.benchhand/sealed/`) and B7 (the seal's list of carried checks). The verified reader (FR-039) lands before the carried-check credit | None. Until B10, a cited sealed path is scratch, which credits nothing. |
| **B11. Label collision in validate** | 2 | spec 003 B7 (`storage/labels.py`); spec 003's Q1, answered by the owner: the losing claim is deleted in git | None. |
| **B12. Tool descriptors** | 3 | the library blocks each tool wraps (B1, B3, B6, B10, B11); spec 011 B1 (descriptor contract) and B2 (the chain and the finaliser, 011 FR-062); spec 004 B5 (job kinds); spec 24 (registration, for the server only) | None: Phase 3 starts after these. |

What each block holds:

- **B1**:
  - `record/service-scope.tsp`, its example and its contract test;
  - `evidence/data/service-scope.yaml` and `evidence/scope.py`;
  - the capture script and `service_scope.412b5d9.json`;
  - `test_service_scope.py`: the equivalence over every family, level and class (SC-009), the class keys against
    `Common.service_class`, and the consumer test for this spec's code;
  - the IR-049 acceptance tests (SC-009).
- **B2**: `record/verification-row.tsp`, its new examples, the `versioning.md` entry and migration note, and the
  regenerated artefacts. The migrate reference test reruns.
- **B3**:
  - `formats.py` by header name (FR-001 to FR-003);
  - criteria drift (FR-004);
  - `not_applicable` coverage in validate and in the assessment's `_verification` (FR-006, FR-007);
  - the shared unknown-decision rule in `rules/decisions.py` (FR-008);
  - the IR-055, IR-056 and IR-226 tests.
- **B4**: `rules/evidence_cells.py` and the shared location function in `evidence/paths.py` (FR-010 to FR-013), and
  the IR-063 test.
- **B5**: `rules/completeness.py`, the BOM quantity rule's skip, and the IR-218 test (FR-016 to FR-018).
- **B6**: `rules/stage_documents.py`, with the part-records rule moved into it (FR-014, FR-015), and the RV-6
  acceptance tests for missing documents (US4, scenario 4).
- **B7**: `rules/torque.py`, `rules/retention.py`, the `record/assembly` change, and the ported oracle cases
  `:88-202` (FR-019 to FR-021), with the IR-094 test.
- **B8**: `rules/margins.py` and `rules/visibility.py`, and the oracle cases `:272-296` and `:334-369` (FR-022,
  FR-023).
- **B9**: the margin rule's reading of a sealed version's record, and the oracle case `:297` (FR-024).
- **B10**: the ledger's sealed citation, the staged-result refusal and the staleness test (FR-034 to FR-036).
- **B11**: validate's call to spec 003's collision check (FR-037).
- **B12**: `contracts/validation/tools.tsp`, the three catalogue entries in the descriptor vocabulary, one API
  test through spec 011's `Chain.call` per tool with no server, and `evidence.assess`'s job path (FR-044, FR-045).

The review findings add work that crosses blocks: the verified evidence reader (FR-039, B10), safe diagnostic text
(FR-040, B3 and B4), the work bounds (FR-041, split between the record reads and the assessment), the git
observation (FR-042, B4), record findings with a line (FR-038, B3) and the partial-record rule (FR-043, B5 and B6).

FR-025 to FR-027 and FR-029 to FR-030 apply to every block. Each block's tests include a malformed-input case (SC-004)
and rerun the migrate reference test (SC-003).

**Phase 2**: B1 to B11. B9 moves to the phase of spec 003's snapshot reader if that isn't Phase 2.

**Later phases, done over this spec**:

- **Phase 3**: B12. Spec 24 registers the three tools.
- **Phase 4**: release packaging reads `not_applicable` and the table's `claims`, `trial` and `waivers` (FR-009).
  The build calls the completeness rule (`model-build`).

**Early deliverables other specs block on**:

- B1's table and `scope.in_scope()`, for spec 001's B6 swap (001 FR-020).
- B2's `not_applicable` result and columns, for release packaging in Phase 4.

**Merge order with other specs**: spec 003's B9 lands before B4 and B10, because it owns the path rules in
`reader.py`, `paths.py`, `path_judge.py` and `digest.py` (ledger 003-M8). B4 and B10 rebase on it. Specs 005 and 006
add rules to `validate.py`. Each adds one call, so the conflicts are one line.

## Spec 011 conformance

This spec owns three tools, all Phase 3 (B12). Phase 2 adds no tool.

| # | Checklist item | Result |
| --- | --- | --- |
| 1 | Each tool is a descriptor with every field | Met at B12: the table under [Tools](#tools-phase-3) gives name, access, class, mode, key, phase, flag and annotations. The title and description are written with the `const`s. The input and payload contracts are in `contracts/validation/tools.tsp`. |
| 2 | Building, checking and record tools are class `none` | Met: all three are `read` and `none`. |
| 3 | Read tools change nothing; admin only from the CLI | Met: validate and the assessment are read-only library calls (FR-028). No `admin` tool. |
| 4 | The result is the envelope; contracts in TypeSpec; shared shapes reused | Met: payloads are `NoPayload`, the existing `EvidenceAssessment` and a new `EvidenceDigest`. Findings are `Common.Finding` (spec 008). No copy of a shared shape. |
| 5 | Descriptions say what and the preconditions, not when | Met at B12, reviewed there. |
| 6 | No validation, stage, audit, provenance, cache or telemetry rules of its own; no own truncation | Met: FR-028 leaves them to spec 011. The record rules are tool-specific rules beyond schema validation. Long finding lists go to spec 008's builder. FR-025 keeps the producer's order and leaves the first actionable finding to 008 FR-008 (M1, applied). |
| 7 | Stage rules come from spec 001 through the policy step | Met: no stage check on a tool. The rules' stage starts are record rules from the oracle tests, and the producing stage comes from `flow.yaml` (FR-014). |
| 8 | Tools report every input file and provider | Met at B12 (FR-045): each tool reports the record documents, the loaded flow definition and the shipped scope table under the `package` root. The evidence tools add the ledger, each packet manifest and payload, and each file hashed into the digest inventory. On the job path, `evidence.assess` reports every file before the job starts, and a citation that doesn't resolve refuses the call (FR-044). A B12 test compares each tool's report with the files it opened, and the completed job's stamp with the files the job opened. No provider is called. |
| 9 | A job tool's work passes the chain with its own descriptor; key per spec 004 | Met at B12 (FR-044): `evidence.assess` is `sync-or-job`, resolves its version once, registers its job kind with spec 004 (004-Q3) and finalises once through the chain's per-start finaliser (011 FR-062). It is read, so it declares no key. |
| 10 | A refusal is an envelope; the chain adds audit and stamp | Met: validate and the assessment return findings, never raise (FR-026). The chain adds the audit and the stamp. |
| 11 | No audit entry is an input to a decision | Met: nothing here reads the audit. |
| 12 | Catalogue entries use the descriptor vocabularies; no writing tool is `gate: unspecified` | Met at B12: the three entries move to the descriptor vocabulary. On `main` at `bb817137` they are `gate: none` (`docs/architecture/capabilities.yaml:3493`, `:3639`, `:3653`). |

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip, and spec 011 at `418f1f26`. Plans exist
for 001, 003, 004, 005, 008 and 011.

**Consistent**:

- Spec 001: FR-020 reads the one table (now B1); B1's `FlowStage.outputs` is planned for this spec's FR-014
  (001 plan, "Early deliverables"); FR-007 validates every record through the record service.
- Spec 003: FR-012 (sealed paths), FR-024 (the collision finding), FR-057 (the carried-check list) and B9 (the path
  modules) match FR-034 to FR-037 and the merge order above.
- Spec 004: none of its interfaces is used before Phase 3. `evidence.assess` as a job follows 004-Q3.
- Spec 005: it adds rules to `validate()` and bumps `record/assembly` for `x-dimension`. The second change to land
  takes the next minor (both specs say so).
- Spec 006: it adds rules to validate and rows to the assessment (006, Dependencies), and bumps `record/assembly`. The
  version-order rule is the same. Its M1, the role filter on the BOM-row check, is applied to FR-017 and B5.
- Spec 008: `Common.Finding` 1.1.0 makes `path` optional and adds `line` (008 B1). Every finding here names a file,
  so it is valid under both.
- Spec 011: the descriptor contract, `NoArguments` and `NoPayload` match B12.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | 007 (this spec) | FR-025 said "the first finding of a result is the first actionable one". Spec 008's builder orders findings (008 FR-008), and 011 checklist item 6 says a spec doesn't order its own results. | Two places could order the same findings. | Applied at analyze: FR-025 keeps the producer's order and cites 008 FR-008. |
| M2 | 007 (this spec) | FR-005, FR-031 and SC-005 asked for minor bumps of `record/verification-row`. The breaking check rejects both rules as minor (research R6). | `just contracts-check` fails. | Applied at analyze (lead 007-Q3): `2.0.0` in FR-005, FR-031 and SC-005. |
| M3 | 001 | 001's B1 adds `FlowStage.outputs`, but no 001 block fills it in the shipped `flow.yaml`, and the prototype's flow has no such field. | B6 can't swap, and IR-077's validate half stays open. | Spec 001's B3 writes the outputs of [data-model.md, Stage outputs](data-model.md#stage-outputs) into the shipped flow. |
| M4 | 008 | Spec 008 depends on this spec for "the findings the record service reports, with their file and line" (008 plan, M4). This spec has no requirement on `line`, and the record store's YAML errors don't go through 008's YAML finding. | Record findings ship without a line. | Applied at analyze (lead 007-Q5): FR-038, and the B3 task routes the record reader's YAML errors through spec 008's finding with `line`. |
| M5 | 002 | 002's Dependencies say this spec owns the record validation that 002 FR-027 calls. FR-027 is schema validation before a rule runs, which the record store's read does on `main` (`record/store.py`, `read_record`). This spec doesn't change it. | A reader looks for FR-027's implementation in the wrong place. | Spec 002 cites the record store's contract read, not this spec. |
| M6 | 001 | 001 plan B6's swap names the table only. The swap also needs the scope judgement's unknown-class rule: with no class, everything is in scope. | A swap that read the table directly could drop obligations for a record with no class. | Spec 001's B6 calls `scope.in_scope()`, which carries the rule, and its tasks step links the swap bead to this spec's B1. No text change in spec 001. |

## Constitution Check (after design)

| Principle | Result | What the design added |
| --- | --- | --- |
| I | Pass | No tool before Phase 3. B12's descriptors go through spec 011's chain. |
| II | Pass | One new contract with shipped data checked against it, two changed contracts, one Phase 3 contract. The CSV columns come from the generated model. |
| III | Pass | No provider or git call in validate. Spec 003's collision check is a core call. |
| IV | Pass | Stage outputs from `flow.yaml`. The scope judgement holds no gate rule. |
| V | Pass | The B6 stub over-reports, never under-reports. Staged results are scratch. A malformed table is a finding. |
| VI | Pass | Read-only. The table is in-memory only. |
| VII | Not applicable | |
| VIII | Pass | Oracle cases from `test_design_rules.py` and `test_evidence.py`, plus captured prototype answers. One deliberate departure, recorded in research R11. |
| IX | Pass | The scope test compares with the prototype's answers, not with the shipped table. No test checks generated code. |
| X | Pass | Synthetic data and the lamp-arm fixture only. SPDX headers on every new file. |
| Constraints | Justified | Every rule module stays under the ruff limits. The breaking check needs the 2.0.0 bump (007-Q3); see Complexity Tracking. |

## Questions for the owner

The lead settled all five on 2026-11-28 (cross-spec ledger, 007-Q1 to 007-Q5), each as recommended below. The
analyze step applied them: Q1 to FR-035, Q2 to FR-036, Q3 to FR-005, FR-031 and SC-005, Q4 to FR-028, and Q5 to
FR-038.

1. **Q1, staged check results before a seal (FR-035).** Does a gate before the seal read staged check results?
   - (a) No. A staged result is scratch (`evidence.scratch_path`) until a seal carries it.
   - (b) Yes. A gate reads the staged results of the latest completed staged build, and the seal later carries
     them.

   **Recommendation: (a).** A gate never passes on a result that a seal might refuse to carry (constitution V), and
   it is spec 003's recommendation. The cost is that a project seals before each gate that needs check evidence.
2. **Q2, a changed checker (FR-036).** Does a changed checker make a carried check stale?
   - (a) No. Staleness comes from the record's inputs, as in the prototype. The stamp names the checker code, so a
     re-check stays a visible choice.
   - (b) Yes, once the provider host reports code digests in Phase 4 (spec 010, FR-029).

   **Recommendation: (a) for Phase 2.** (b) can't be built before Phase 4, and it would make every checker upgrade
   invalidate every result. Revisit when spec 010's code digests exist.
3. **Q3, the verification-row version (FR-005, FR-031).** The breaking check rejects both changes as a minor bump.
   - (a) `2.0.0`, with the migration note. FR-005, FR-031 and SC-005 change to say so.
   - (b) Keep a minor bump. The `waived` rule moves out of the contract into a validate finding, and the breaking
     check learns that an `if` keyed on a new enum value can't reject an old instance.
   - (c) Keep a minor bump and add an exemption list to the breaking check.

   **Recommendation: (a).** It follows `docs/contract/versioning.md` and spec 001's `record/policy` 2.0.0. It keeps
   the rule in the contract, so a schema-aware editor sees it. No migrate row is needed.
4. **Q4, the tool names (`validate-surface`).** The catalogue proposes `record.validate`, `evidence.assess` and
   `evidence.digest` for Phase 3. The open question asks the owner to name the `record.*` tools one by one.
   - (a) The three catalogue names.
   - (b) `record.validate`, `record.evidence_assess` and `record.evidence_digest`, to keep every record tool under
     `record.*`.

   **Recommendation: (a).** They are already in the catalogue and in spec 011's text. B12 is Phase 3, so this blocks
   nothing now.
5. **Q5, record findings with a line (M4).** Does this spec take on spec 008's request?
   - (a) Yes: an FR at analyze, and a task in B3 that routes the record reader's YAML errors through spec 008's
     finding with `line`.
   - (b) No: the record store's errors stay as they are, and spec 008's FR-036 has no line for record files.

   **Recommendation: (a).** The record store's reader is the one place that knows the line, and 008 B1 adds the
   field in Phase 2.

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`, which is optional. It
was not run. To run it: `/speckit.agent-context.update`.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| `record/verification-row` `2.0.0` (lead, 007-Q3) | The `waived` rule rejects a 1.0.0 row, so the breaking check needs a major version (research R6). | A minor bump fails `just contracts-check`, and an exemption list would weaken the check for every contract. |
| The B6 stub reports every missing document at every stage | `FlowStage.outputs` and its shipped values are spec 001's. | A table in validate would be a second copy of the owner's choice of `flow.yaml` (FR-014). |
