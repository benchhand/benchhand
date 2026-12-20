<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Record model extensions

**Branch**: `specs/005-record-model-extensions` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/005-record-model-extensions/spec.md`, owner's list item 20. Clarify
signed off by the owner on 2026-11-28. The design-parameter specs were added the same day, from decision bead
`bhn-hdy4`.

## Summary

The record gains nine additive extensions. Each one is a contract change in TypeSpec, the record-service code that
reads it, and its tests:

1. the shared quantity type in a new `common/quantity` contract, with one unit table, a declared dimension on every
   quantity field, and a conversion and comparison in the canonical unit;
2. the product identity fields;
3. the facts of a bought part's geometry, from which its F3 basis is derived;
4. supplier data as calibration, with a fixed precedence;
5. the sealed-manifest hash on an approval;
6. FreeCAD addon pins and a Python lock in the provider manifest;
7. design-parameter specs on a part (`bhn-hdy4`);
8. the project-start questions, their atomic recording and their check;
9. the annotation set's contract and record rules;
10. FDM print settings and cosmetic faces on a part, with their record rules (`bhn-mntz.1`, `bhn-mntz.2`).

The quantity contract is the deliverable other specs block on, so it lands first and alone. Everything runs as
library code in `benchhand-core` without the MCP server. The three `project.*` tools that wrap the profile functions
are Phase 3 (B11): this spec declares their descriptors (lead decision 005-Q1) and binds them through spec 011's
chain. All the rest is Phase 2.

**Analyze decisions (2026-11-28)**: the review findings are applied in [analyze.md](analyze.md). The owner's FDM
requests go in this spec's Phase 2 as block B12, not in a Phase 4 change with spec 7. Lead decisions 005-Q1 to
005-Q3 and the owner's 005-Q4 settle the four questions below.

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand-core/pyproject.toml:7`; ruff `target-version =
"py312"`). TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- `benchhand-contracts`: the published schemas, the generated pydantic v2 models and the runtime validator, on
  `jsonschema`, `referencing` and `regress` (`packages/benchhand-contracts/src/benchhand_contracts/validation.py:24`).
- PyYAML, already in core (`packages/benchhand-core/pyproject.toml:8`). The text-preserving editor
  `benchhand_core.record.migrate.yaml_edit` is reused for the profile writer.
- No new third-party dependency.

**Storage**: record files only:

- the existing `hw/product.yaml`, `hw/parts/<PN>/part.yaml` and `hw/decisions/DR-###-<slug>.md`;
- one new optional authored file, `hw/annotations.yaml`.

Spec 003 renames `hw/` to `design/`, and the paths follow its `documents.py` constants. Nothing goes into
`state.sqlite`.

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/record/`, and the profile in
  `packages/benchhand-core/tests/record/profile/`;
- the `x-dimension` keyword in `packages/benchhand-contracts/tests/test_validation.py`;
- contract and generator tests in `tests/`.

The oracle cases ported are named by file in research R6 (units) and R12 (profile):

- every case of `reference/skills/cad-flow/tests/test_flow_profile.py` and
  `reference/skills/cad-record/tests/test_flow_profile_gate.py`;
- the unit cases of `reference/skills/cad-record/tests/test_manufacturing_intent.py`,
  `reference/skills/cad-record/tests/test_schema_manufacturing.py` and
  `reference/skills/cad-design/tests/test_process_checks.py`.

The prototype has no fidelity basis, identity, manifest hash, addon pin, parameter spec or annotation set, so those
tests are new behaviour. All data is synthetic. The FDM profile cases may use the public lamp-arm fixture's
`DR-010-flow-profile.md` (`reference/examples/lamp-arm/hw/decisions/`), as the oracle does.

**Target Platform**: wherever the core runs: macOS and Linux natively, and Windows through the container (spec 010,
FR-069). The code is pure Python.

**Project Type**: library modules in the uv workspace, with contract changes and generated outputs.

**Performance Goals**: none beyond today's validate. The `x-dimension` keyword does a dictionary lookup per quantity.
The cost is an estimate, measured in the phase doc.

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:43`): `C901` at most 10 (`pyproject.toml:48`), and `PLR0912` (12),
  `PLR0915` (50) and `PLR0913` (5) at ruff's defaults. The profile's conflict checks are one function per conflict
  kind, run from a table, so no function nears the branch limit.
- `just typecheck` must report no errors.
- The core never imports or runs a part's `model.py`, FreeCAD or a kernel (constitution III).
- Phase 2 has no server.

**Scale/Scope**:

- about 50 quantity-typed properties across 10 record contracts gain `x-dimension`
  (`grep` of `Common.quantity`, `quantity_fact` and `Common.load` in `contracts/record/`);
- 34 unit-suffixed field names stay as they are (spec, Current state);
- 9 project-start questions and 16 profile fields (`test_flow_profile_gate.py:57`).

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | Phase 2 adds no MCP tool and no CLI command. The three profile tools are Phase 3, through spec 011's chain (B11). No requirement depends on client capabilities. |
| II. Contracts have one source | Pass | Every shape is TypeSpec under `contracts/` (FR-043). The unit table is contract data (research R3). The aliases refer, never copy (R2). Defaults come from the schema's `default` (R12). No spec-local `contracts/` folder. |
| III. Every integration is a provider | Pass | The manifest change is contract only. The core never runs a part script (spec A-14) and imports no FreeCAD. |
| IV. Flow is data, gates guide | Pass | No stage table: the profile check and the fidelity check return findings, and spec 001's rules place them (FR-008). The manifest hash is in the decision record, beside the approval it belongs to. |
| V. Results are honest | Pass | An envelope with no source isn't cleared (FR-013). A missing sealed manifest is unverified (FR-030). A comparison across dimensions is UNKNOWN (FR-056, FR-065). An unknown identity field is reported as unknown (FR-024). Every malformed input is a named finding (FR-047). |
| VI. Record is the truth | Pass | No fidelity level is stored (FR-016). The annotation set's derived content is never stored in the authored record (FR-041). Parameter defaults live in the record (A-14). STEP files are named by sha256. |
| VII. STEP AP242 | Not applicable | No export changes. A supplier STEP is only named, by its sha256. |
| VIII. Rewrite to the prototype's behaviour | Pass | The profile and unit oracle cases are ported. No prototype code is ported, and `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | Tests drive the real store, validate and validator. No test checks generated code or a mock against itself. No test needs FreeCAD. All data is synthetic or the public lamp-arm fixture. |
| X. Public by default | Pass | Identity fields hold a user's data in the user's project, never in this repo. Test data is synthetic. New files carry SPDX headers. |
| Constraints | Pass | Python in the uv workspace, ruff limits (above), pyright, no flag (research R16), and `just check` before merge. |

No principle fails. One item needs justifying, a validating `x-` keyword. See Complexity Tracking.

## Project Structure

### Documentation (this feature)

```text
specs/005-record-model-extensions/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
├── quickstart.md    # Phase 1
└── checklists/
```

There is no `contracts/` folder under the spec. Shapes have one source, `contracts/` at the repository root
(ADR-0017), and [Contracts](#contracts-typespec-under-contracts) lists what this plan adds there.

### Source code (repository root)

```text
contracts/
├── main.tsp                              # imports common/quantity and record/annotations
├── common/quantity.tsp                   # new: Common.Quantity
├── record/annotations.tsp                # new: Records.Annotations
├── record/{common,part,product,decision,manufacturing-capabilities}.tsp   # changed
├── record/{assembly,interfaces,manufacturing-guideline,manufacturing-materials,
│           manufacturing-selection,requirements}.tsp                      # x-dimension only
├── provider/manifest.tsp                 # changed
└── project/profile.tsp                   # new in Phase 3 (B11, lead decision 005-Q1)

tools/gen/contracts_gen/
├── normalise.py                          # x-alias, only if the B1 spike needs it (research R2)
└── breaking.py                           # the alias rule (lead decision 005-Q2, research R7)

packages/benchhand-contracts/src/benchhand_contracts/
├── quantity.py                           # reads the x-units table from the packaged schema
└── validation.py                         # the x-dimension keyword

packages/benchhand-core/src/benchhand_core/record/
├── units.py                              # to_canonical, compare
├── identity.py                           # read
├── fidelity.py                           # basis, check
├── calibration.py                        # select
├── parameters.py                         # the list of a part's parameter specs (FR-068)
├── print_settings.py                     # the list of a part's FDM print settings (FR-076)
├── finding.py                            # + warning()
├── errors.py                             # unit finding codes (research R5)
├── store.py                              # + save_document_text, RecordTransaction, the journal under the project lock
├── documents.py                          # + the annotations document
├── validate.py                           # joins the new rules
├── profile/{__init__,questions,recorder,check,conflicts}.py
└── rules/{annotations,parameters,print_settings,urls}.py, rules/decisions.py (manifest hash)

packages/benchhand-core/tests/record/
├── test_units.py, test_identity.py, test_fidelity.py, test_calibration_select.py,
│   test_manifest_hash.py, test_parameters.py, test_annotations.py, test_record_transaction.py,
│   test_save_document_text.py, test_print_settings.py, test_work_limits.py
│   (test_url_credentials.py: removed with record.url_credentials, security cut S19)
└── profile/test_questions.py, test_record.py, test_check.py, test_conflicts.py

packages/benchhand-contracts/tests/test_validation.py      # x-dimension cases added
tests/
├── test_quantity_contract.py             # unit table one source, round trip, x-dimension everywhere
├── test_part_contract.py                 # bought_geometry and parameters examples (exists, extended)
├── test_contracts.py                     # examples of the changed contracts (exists, extended)
├── test_contracts_gen_breaking.py        # the alias rule (005-Q2)
└── test_record_model_compatibility.py    # the whole-change check against the pre-change base (SC-009, SC-010)

docs/contract/versioning.md               # the version entries, the alias rule and the FR-060 exception
docs/architecture/reference-map.yaml      # the profile's home (research R1)
docs/architecture/capabilities.yaml       # the units-model and design-parameter capabilities (spec A-13)
```

**Structure decision**: every function is in the record service of `benchhand-core`. The unit table's loader and
the dimension keyword are in the runtime of `benchhand-contracts`, so schema validation everywhere applies them.
There is no new package.

## Contracts (TypeSpec under `contracts/`)

The fields are in [data-model.md](data-model.md). This section lists the models, their files and the version bumps.
The targets assume this spec's change lands first on each file. Whichever lands second takes the next minor
(research R17).

**New**:

1. `contracts/common/quantity.tsp`, namespace `Common.Quantity`, version `1.0.0`. **First deliverable (B1).**
   - `quantity`: the shape moved from `record/common`, unchanged: `value`, or `lower` and `upper`, and `units`.
   - `units`: the 40 names, unchanged, with the `x-units` table.
   - `dimension`: a closed union of the 22 dimensions.

   Migration note: none. `record/common` refers to it, and no record changes.
2. `contracts/record/annotations.tsp`, namespace `Records.Annotations`, provisional `0.1.0`, roots `AnnotationEdits`
   (the document `hw/annotations.yaml`) and `AnnotationSet` (the derived set), with `group`, `callout`, `material`,
   `finish`, `note`, `weld` and `assembly_step`. Migration note: none; the file is optional.
3. Phase 3, B11 (lead decision 005-Q1): `contracts/project/profile.tsp`, namespace `Project.Profile`, provisional
   `0.1.0`. It holds the input and payload models of `project.questions`, `project.record_profile` and
   `project.check_profile` (spec FR-077), with their descriptors as `const`s typed by
   `Tool.Descriptor.ToolDescriptor` (spec 011).
   The values, from the catalogue (`docs/architecture/capabilities.yaml:3434`):

   | Tool | Access | Stage-gate class | Execution mode | Idempotency key | Phase | Annotations |
   | --- | --- | --- | --- | --- | --- | --- |
   | `project.questions` | `read` | `none` | `sync` | none | 3 | read-only, not destructive, idempotent, closed world |
   | `project.record_profile` | `write` | `none` | `sync` | none | 3 | not read-only, not destructive, not idempotent (a second call replaces the profile under a new decision), closed world |
   | `project.check_profile` | `read` | `none` | `sync` | none | 3 | read-only, not destructive, idempotent, closed world |

   `project.questions` and `project.check_profile` take `Tool.Descriptor.NoArguments`. `project.check_profile`'s
   payload reuses the shared finding (spec 008), and its result is `ok` with the verdict `fail` when a finding has
   severity error, else `pass` (FR-077). No flag.

**Changed** (each a minor bump, with no migration: every record that validates now still validates, FR-046, bar the
one exception of FR-060):

| File | Namespace | Change | Version |
| --- | --- | --- | --- |
| `contracts/record/common.tsp` | `Records.Common` | `quantity` and `units` become definitions that refer to `Common.Quantity`; new scalars `line` and `public_url` (https, no userinfo); `x-dimension` on its quantity fields | 1.1.0 to 1.2.0 |
| `contracts/record/part.tsp` | `Records.Part` | optional `bought_geometry` (for `buy` only), optional `parameters` map of `parameter_spec`, optional `print_settings` on an `fdm` operation, a `cosmetic` critical-surface role with `marked_by`, optional `supports.tradeoffs`, and `x-dimension` | 1.2.0 to 1.3.0 |
| `contracts/record/product.tsp` | `Records.Product` | optional `identity` with `title`, `maker`, `contact`, `licensor`; `flow.profile.storage_results_in_git` leaves `required` (FR-087); `x-dimension` | 1.0.0 to 1.1.0 |
| `contracts/record/decision.tsp` | `Records.Decision` | optional `approval.manifest_sha256`; such a gate decision needs `version` | 1.0.0 to 1.1.0 |
| `contracts/record/manufacturing-capabilities.tsp` | `Records.ManufacturingCapabilities` | `calibration.result.samples` required unless the source is `supplier`; without `samples`, `source.revision` required; `x-dimension` | 1.0.0 to 1.1.0 |
| `contracts/record/assembly.tsp`, `interfaces.tsp`, `manufacturing-guideline.tsp`, `manufacturing-materials.tsp`, `manufacturing-selection.tsp`, `requirements.tsp` | their `Records.*` | `x-dimension` on each quantity field | each 1.0.0 to 1.1.0 |
| `contracts/provider/manifest.tsp` | `Provider.Manifest` | `environment` `freecad` branch: optional `addons` and `lock`, the lock as the named model `EnvironmentLock` (ledger 010-M6); new scalar `HttpsUrl` (no userinfo) | 1.0.0 to 1.1.0 |

The `x-dimension` bump is minor and not patch, because the Python validator then rejects a unit of the wrong
dimension (research R4, FR-060). That rejection is the one exception to FR-046, and each versioning entry states it.
The generated TypeScript validators treat `x-dimension` as an annotation (FR-086).

**Not changed here**: `contracts/common/finding.tsp`. Spec 008 adds the structured measured and limit values,
referring to `Common.Quantity.quantity` (FR-057).

**Generated** (never written): the published schemas, the pydantic models, the TypeScript types, the reference docs
and the conformance fixtures of every new and changed contract (FR-043, FR-045).

## Build order and phases

Each block is a label on flat tasks under the implement step (tasks step, lead decision). A task that needs another
spec's work relates to that spec's task with an `external_dependency` note, and gets a stub and a swap task where it
runs before the producer lands.

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Quantity contract** (first deliverable) | 2 | nothing | none |
| **B2. Units behaviour and dimension declarations** | 2 | B1 | none |
| **B3. Product identity** | 2 | nothing | none |
| **B4. Bought-part geometry and the fidelity basis** | 2 | nothing. Spec 006's `record/part` change comes first only for version order. Whichever lands first adds spec 003's bounded regular-file read helper (FR-063, `bhn-kumu`; ADR-0026 supersedes the no-follow walk of its earlier design) | none. The F3 rule list (spec 001) and the Phase 4 detail gate call `fidelity.check` when they land. |
| **B5. Supplier calibration** | 2 | B2 | none. The Phase 4 process checks call `calibration.select`. |
| **B6. Approval manifest hash** (FR-079 and SC-006 deferred, `bhn-sqtk`, `bhn-xwfx`) | 2 | B3's `record/common` bump only for version order; spec 003's version-snapshot reader | `SealedManifests` returns "absent", so every hash is `decision.manifest_unverified`. **Swap**: spec 003's seal and verification (`bhn-4wby`, `bhn-iiwk`; spec 003, FR-015) once spec 003 defines the manifest's byte hash (M4); the match, mismatch, absent and failed-verification tests then run on a sealed fixture. |
| **B7. FreeCAD environment pins** | 2 | nothing; spec 010's FR-071 change only for version order | none. The environment builder (spec 010, item 28) consumes it in Phase 4. |
| **B8. Design-parameter specs** (`bhn-hdy4`) | 2 | B1, B2 | none. Spec 29 compares the record's defaults with `PARAMS`, and spec 36 writes the parameters file. |
| **B9. Project profile** | 2 | spec 003's storage choice (`bhn-1lo4`) for the storage question | The decision is written with `store.save_decision`. **Swap**: the approvals spec's decision writer (AP-1, bead `bhn-pu2`), when it lands, used inside the record transaction. Stage placement of the check's findings is spec 001's (M10), with no stub: the check returns findings. |
| **B10. Annotation set** | 2 | B1; spec 006's contract feature (step ids and kinds, `make_buy: existing`, the purchased-part class, stable identity) | References resolve against the assembly contract as it is now: operation ids, `make` and `buy`, no class. **Swap**: spec 006's contract, and the reference tests rerun with `existing`, the class and its step ids. The swap task's hard edges to spec 006's B1, B2 and B4 are a lead-approved exception. |
| **B11. Profile tools** | 3 | B9; spec 011's descriptor contract (`bhn-py0d`) and chain (`bhn-wksz`, `bhn-56to`) | none. Spec 24 registers the tools after B11's generated descriptors and bindings. |
| **B12. FDM print settings and cosmetic faces** (`bhn-mntz.1`, `bhn-mntz.2`) | 2 | B1, B2 | none. Specs 7, 9 and 36 read the fields when they land. |

What each block holds:

- **B1**:
  - `common/quantity.tsp` with `quantity`, `units`, `dimension` and the `x-units` table;
  - the `record/common` reference definitions, and the spike of research R2, with the `x-alias` normaliser rule only
    if it is needed;
  - `benchhand_contracts/quantity.py`;
  - `tests/test_quantity_contract.py`, minus the `x-dimension` sweep and the conversion round trips, which are B2's;
  - the uniqueness scan of SC-014: no `quantity` or `units` definition outside `common/quantity`;
  - the breaking check's alias rule and its doc (lead decision 005-Q2), so that B1 needs no earlier task;
  - the capability entry for the units model (spec A-13).

  Specs 008 (FR-012), 011 (FR-003), 006 and 002 refer to the quantity type, so B1 lands alone, first.
- **B2**:
  - `x-dimension` on every quantity property, in the ten record contracts that hold one;
  - the validator keyword, with the prior-valid wrong-dimension fixture and its Python and TypeScript verdicts
    (FR-086);
  - the finding codes in `errors.py`;
  - `record/units.py`, with the comparison outcomes and the SC-011 round trips;
  - the ported unit oracle cases;
  - the `x-dimension` sweep in `test_quantity_contract.py`;
  - the whole-change compatibility check against the pre-change base (SC-009, SC-010, FR-043, FR-045).
- **B3**: `Common.line`, `product.identity`, and the `bhn-d94` contract half; then `record/identity.py`.
- **B4**:
  - `part.bought_geometry`, with `Common.public_url`;
  - `record/fidelity.py`, with the decision table of data-model.md;
  - `warning()` in `record/finding.py`;
  - SC-003's four-part fixture.
- **B5**: the calibration contract change, `record/calibration.py`, the supplier labelling test (SC-004), and the
  userinfo refusal in the new URL fields (FR-082). There is no credential warning (ADR-0026).
- **B6**:
  - `approval.manifest_sha256`;
  - the comparison in `record/rules/decisions.py`, and the approval evidence state (FR-079, deferred);
  - the `SealedManifests` protocol, with its three states, and its stub (deferred).
  - FR-079 and SC-006 are deferred: the security cut of 2026-12-06 closed `bhn-sqtk` and `bhn-xwfx` as will not do,
    so no code builds the sealed-manifest states, the comparison or the evidence state.
- **B7**: the manifest change, and its examples and contract tests (SC-007).
- **B8**:
  - `part.parameters`;
  - `record/rules/parameters.py` in `validate()`;
  - `record/parameters.py`;
  - SC-015's fixture.
- **B9**:
  - the storage contract change of FR-087;
  - `profile/` (questions, applicability, recorder, check, conflicts);
  - `save_document_text` in the store;
  - `RecordTransaction`, with the journal and recovery under the project lock (FR-081);
  - the question-text test of FR-010. The shipped guide prose is spec 008's (`bhn-635k`);
  - the work bounds of FR-083, shared with B10;
  - the ported oracle cases, with a recorded reason for each case that doesn't apply (SC-001);
  - the reference-map move.
- **B10**: `record/annotations.tsp` with the edit identity of FR-084, the document spec,
  `record/rules/annotations.py`, and SC-008's fixture.
- **B11**:
  - `contracts/project/profile.tsp` with the three descriptors and their payloads (FR-077), and their catalogue
    entries;
  - then the bindings of the three tools to the profile functions through spec 011's chain, with one chain test:
    success, refusal order, the argument budget refusing before the body, complete input reporting (FR-078), the
    audit entry, and the outbound path, with a seeded secret that appears in no result (FR-082).
- **B12**:
  - `print_settings` on an `fdm` operation, the `cosmetic` critical-surface role with `marked_by`, and
    `supports.tradeoffs` in `record/part`;
  - `record/rules/print_settings.py` in `validate()`: the infill range (FR-073), and the cosmetic-face trade-off on
    an approved pose (FR-075);
  - `record/print_settings.py`, the per-operation list (FR-076);
  - SC-016's fixture.

**Later phases, done by other specs over this one**:

- **Phase 3**: spec 24 registers B11's tools. Spec 008 adds structured measured and limit values to the shared
  finding. The gate packet of spec 16 reads FR-079's approval evidence (FR-079 is deferred; `bhn-sqtk`, `bhn-xwfx`).
- **Phase 4**:
  - the detail gate's F3 reading and the BOM and release listing of envelope-only parts (IR-031);
  - the supplier STEP import (RULE-41, with bead `bhn-1fn`);
  - the process checks that consume `calibration.select`;
  - the FreeCAD environment builder that installs the addons and checks the lock (spec 28 and spec 010, with the
    install-time checks of security review S4);
  - the annotation set's derivation and consumers;
  - the build kernel's `PARAMS` comparison (spec 29) and the bundle's `model/` folder (spec 36);
  - the print-setting recommendation and pose ranking (spec 7), the derating and mass (spec 9) and the print sheet
    (spec 36) over B12's fields.

## Spec 011 conformance

Checked item by item against `011-conformance-checklist.md` (spec 011 at `418f1f26`). In Phase 2 this spec owns no
tool. The three tools of block B11 are Phase 3, and the answers below cover them.

| # | Item | Result |
| --- | --- | --- |
| 1 | Each tool is a descriptor with every field | Met for B11: the table under [Contracts](#contracts-typespec-under-contracts) gives name, access, class, mode, key, phase, flag and annotations. Title and description are written with the `const`s. Input and payload contracts are in `project/profile.tsp`. |
| 2 | Building, checking and record tools are `none` | Met: all three are `none`. None seals, freezes or releases. |
| 3 | Read tools change nothing; admin is CLI only | Met: `project.questions` and `project.check_profile` only read. No tool is `admin`. |
| 4 | The result is the envelope; contracts in TypeSpec; shared shapes reused | Met: payload contracts only, in TypeSpec. The check's payload reuses spec 008's finding. This spec *owns* the quantity type that item names. |
| 5 | Descriptions say what and the preconditions, not when | Met: they are written to that rule at B11, and reviewed there. |
| 6 | No validation, stage check, audit, provenance, cache or telemetry of its own; no cutting of results | Met: the record checks are record-rule findings, not middleware. Nothing bounds a result. |
| 7 | Stage rules come from spec 001 | Met: FR-008 holds no stage table. The fidelity check and the profile check return findings, and spec 001's rules decide when they block (M10). |
| 8 | Tools report every input file and provider | Met for B11 (FR-078): `product.yaml`, each part file, the cited decision, the requirements, the interfaces, the FEA case files, and each file whose earlier bytes `project.record_profile` reads before rewriting it. They call no provider. |
| 9 | A job tool's work passes the chain | Not applicable: all three are `sync`. |
| 10 | A refusal is an envelope | Met: recording's refusals (FR-003, FR-005, FR-006) are findings, returned as `error` by the chain. No function raises to the caller for a user error. |
| 11 | No audit entry as input | Met: nothing reads the audit. |
| 12 | Catalogue entries use the descriptor vocabularies; no writing tool is `gate: unspecified` | Met at B11: the three entries move to the descriptor vocabularies. Today they are `gate: none` (`docs/architecture/capabilities.yaml:3440`). |

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 001 at `33048e74`;
- 002 at `5d2cfe0e`;
- 003 at `c9ebeaf1`;
- 004 at `0850387a`;
- 006 at `8e1081c7`;
- 007 at `83056673`;
- 008 at `a1da84f1`;
- 009 at `99c500f2`;
- 010 at `260609ab`;
- 011 at `418f1f26`.

**Consistent**:

- Spec 001, FR-022 keeps the fidelity domain `F0` to `F3`, as FR-017 needs.
- Spec 004 isn't touched. No block runs a job.
- Spec 006, FR-033 and spec 007, Dependencies both say the second change to a shared contract takes the next minor.
- Spec 007 hosts `validate()`. B6, B8 and B10 add rules to it, and nothing changes its host.
- Spec 009, FR-025 reads the profile's `fea.enabled`, which this spec doesn't change.
- Spec 010, FR-032 gives the addon shape to this spec.
- Spec 011, FR-003 reuses the quantity type, which B1 delivers.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix |
| --- | --- | --- | --- | --- |
| M1 | 005 and 011 (and 007) | This spec's A-10 says spec 011 owns the descriptors of `project.questions`, `project.record_profile` and `project.check_profile`. Spec 011's plan and checklist item 1 say each owning spec declares its tools' descriptors in Phase 3. Spec 007 says the same as A-10 for `record.validate`, `evidence.assess` and `evidence.digest`. | Nobody declares those descriptors. | Settled by lead decision 005-Q1 (a). A-10 is corrected and FR-077 added at analyze. Spec 007 corrected its line (`b3fd5e6a`). |
| M2 | 008 | Spec 008 still says the quantity type's owner is this spec "pending the owner's confirmation", and names no contract. | FR-012's quantity fields have no named target. | Spec 008 drops "pending", and refers to `Common.Quantity.quantity` in `contracts/common/quantity.tsp` (owner, 2026-11-28). |
| M3 | ledger | The epic of this spec (`bhn-h1c3`) blocks the epics of specs 16, 21, 23 and others, but not spec 17's (`bhn-rfso`, spec 008), whose FR-012 needs B1. | Spec 008's quantity task could start before B1. | Settled at analyze: a `related` edge, not a `blocks` edge (ruling 2 allows no other cross-spec `blocks`). Spec 008's `bhn-0jw2` relates to `bhn-6g32` (B1) and checks that B1 has landed before it starts. |
| M4 | 003 | FR-029 compares an approval's hash with "the sealed manifest's hash for its version". Spec 003, FR-015 seals a version with a manifest, but it defines no single sha256 that identifies the sealed version. Its build digest (FR-054) is a hash of a staged build's canonical JSON, not of the version manifest file. | B6's comparison and the freeze's `manifest_sha256` (`contracts/record/product.tsp:326`) have no defined value. | Spec 003 states that a sealed version's manifest is a file, that its byte sha256 is the version's manifest hash, that a freeze and an approval record that value, and that its reader returns it per version. |
| M5 | 003 | Spec 003 lists "a part's `rev` field" as this spec's. `rev` already exists (`contracts/record/part.tsp:19`). | None in behaviour; a dependency that points nowhere. | Spec 003 cites the existing field and drops the dependency. |
| M6 | 003 and 005 | This spec's beads table maps `bhn-1fn`, the warning about supplier STEP terms, to a docs task here. Spec 003 puts it in the Phase 4 supplier STEP import. | The bead could be enrolled twice. | This spec drops `bhn-1fn` from its table at analyze. It stays with the Phase 4 import. |
| M7 | 010 | Spec 010, FR-071 adds a list of pinned upstream files (URL and sha256) to `provider/manifest`, and B7 adds `addons` and `lock`. Neither names the URL scalar it uses. | Two https patterns, and two edits to one contract in one release. | Spec 010 reuses B7's `Provider.Manifest.HttpsUrl` and `Provider.Protocol.Sha256`. The second to land takes the next minor. |
| M8 | 006 | FR-035's sourcing groups (make, buy, existing; fasteners and hardware in buy) and spec 006's scene groups (`[Made]`, `[Purchased]` with seven subgroups, `[Existing]`, `[Reference]`, spec 006 FR-036 and FR-037) are two vocabularies for one grouping. | Drawings and the viewer could group differently from the scene. | No change to spec 006. B10's `group.sourcing` refers to spec 006's `make_buy` and its purchased-part class by reference, and copies neither. |
| M9 | 006 | The assembly order of FR-039 names fasteners with their torque. Spec 006's steps carry the torque (`fasten`; spec 006, FR-015). | A torque in two places could disagree. | No change to spec 006. B10's steps refer to spec 006's step ids, and a restated torque that differs is `annotations.torque_mismatch` (data model). |
| M10 | 001 | FR-008 leaves to spec 001 the stage from which profile findings block ("from specify on"; "a build checks at layout at the earliest"). Spec 001 has no requirement or shipped rule that places them. This spec's table also gives IR-166 to spec 001, which gives it to the guide service (spec 001, Dependencies). | The profile check's findings block at no stage. | Spec 001 adds the profile findings to its shipped stage rules. This spec corrects the IR-166 row at analyze. |
| M11 | 16, not written | Recording writes a decision (FR-005), and the approvals spec owns the decision writer (AP-1, `bhn-pu2`) and the approval scope (AP-5, `bhn-0mn`) beside which `manifest_sha256` sits. | B9 writes through the store until AP-1 lands. | **Requirement on spec 16**: its writer accepts a design decision with a body, and AP-5 places the scope in `approval` beside `manifest_sha256`. B9's stub swaps to AP-1's writer. |
| M12 | 002 | Decision bead `bhn-hdy4` gives spec 002 the CEL rules across design parameters. Spec 002 has no requirement for them. | A clash of two in-range parameters goes unchecked. | Spec 002 adds an FR for rule lists over a part's `parameters` (FR-067 here). Its scope generator types `default`, `min` and `max` as quantities. |
| M13 | 29 and 36, not written | The record's parameter defaults and the script's `PARAMS` must agree (spec A-14). The release's parameters file comes from the record (FR-068). | Without spec 29's comparison, the record and the script can drift. | **Requirement on spec 29**: the build compares `PARAMS` with the record's defaults, and a difference is a finding. **On spec 36**: the parameters file is generated from `record.parameters`. |
| M14 | 005 | FR-025 cites "the contract's existing `text` rule", but `Common.text` only sets a minimum length of 1 (`contracts/record/common.tsp:102`). The one-line rule is `Records.Decision.title` (`contracts/record/decision.tsp:28`). SC-001 names `test_flow_profile_gate.py` without its folder, `reference/skills/cad-record/tests/`. | A one-line rule that doesn't exist where cited. | B3 adds `Common.line`. Both citations fixed at analyze. |
| M15 | 008 | Spec 008's task `bhn-0jw2` refers to `Common.Quantity.Quantity`. This plan names the moved model `Common.Quantity.quantity`, the `$defs` name that `record/common` already publishes. | Two spellings of one name. | This spec keeps `quantity`, so the alias in `record/common` is a bare `$ref` to an entry of the same name. Spec 008 refers to `Common.Quantity.quantity`. |
| M16 | 002 | Lead decision 002-Q2 puts rules across a part's design parameters in the part record as condition-and-message pairs. No spec names the field. | The pairs have no contract home. | Spec 002 adds the field to `record/part`, beside `parameters`. The second change to land takes the next minor (R17). FR-068 gives each value in its canonical unit, as 002-Q2 needs. |
| M17 | 003 | FR-081's journal lives under `.benchhand/`, which spec 003 lays out and partly treats as scratch (`bhn-9rr9`). | A cleanup could delete recovery state. | Spec 003's layout lists `.benchhand/record-txn/` as recovery state that no cleanup removes (`bhn-exmc`). |
| M18 (deferred with FR-079, the security cut of 2026-12-06; `bhn-sqtk`, `bhn-xwfx` closed as will not do) | 16 and 36, not written | FR-079 gives each approval an evidence state. A freeze, release or gate packet that counted an unverified hash as verified would defeat it. | An approval could pass on a hash nobody verified. | **Requirement on spec 16**: the gate packet and the freeze read the evidence state, and only `verified` counts. **On spec 36**: release does the same. Each holds four acceptance cases, against the stub reader of `bhn-sqtk` or the real one. A `verified` hash counts. An `absent` state doesn't count. A `failed` state doesn't count, and `decision.manifest_integrity` blocks. A legacy decision with no hash stays valid, has no manifest evidence, and doesn't count as verified. |
| M19 | 28 and 010 | Security review S4 lists the install-time checks of B7's pins. B7 is contract only. | Nothing checks a pin before it runs. | **Requirement on spec 010** (its environment builder, `bhn-5by1`), with one named negative test per check. A `lock.path` lies outside the provider root or goes through a link. A lock is not a regular file. Lock bytes differ from `lock.sha256`. A package lacks a hash pin, or an external include pulls it in. An install step runs through a shell. **On spec 28** (the FreeCAD runtime): an addon checked out at a commit other than `addons[].commit` is refused. Each check has that one owner. |

Spec 006's existing-part dimension range has its own basis vocabulary (`measured`, `standard`, `user-declared`,
`assumed`; spec 006, FR-004). The bought-part dimension source here uses `datasheet`, `measurement` and
`customer`. The subjects differ, and both follow their owner decisions (RULE-40; plan §12a), so this isn't listed as
a mismatch.

## Constitution Check (after design)

| Principle | Result | What the design added |
| --- | --- | --- |
| I | Pass | Still no Phase 2 tool. B11's descriptors go through spec 011's chain. |
| II | Pass | Two new contracts and twelve changed ones, all in TypeSpec. The unit table is `x-units` in the contract, the aliases are bare `$ref`s, and the question defaults are read from the schema. Nothing is hand-written. |
| III | Pass | The core reads no part script. The manifest pins are shape only, and the provider host checks the lock in Phase 4. |
| IV | Pass | `fidelity.check` and `check_profile` stay out of `validate()` and hold no stage. The manifest hash goes in the decision record. |
| V | Pass (the FR-079 clause is deferred, `bhn-sqtk`) | `units.compare` gives UNKNOWN across dimensions. The parameter range check gives UNKNOWN on a dimension mismatch. `SealedManifests` defaults to "absent", never to "matching", and only a verified match counts as approval evidence (FR-079). |
| VI | Pass | `AnnotationEdits` is authored and `AnnotationSet` is derived and never stored there. `RecordTransaction` restores every earlier byte on failure. |
| VII | Not applicable | |
| VIII | Pass | Oracle cases are ported by file (research R6, R12), and each case that doesn't apply has its reason. |
| IX | Pass | Tests use the real store, validator and validate. No mock of a neighbour, and no FreeCAD. |
| X | Pass | No test-project data. SPDX headers go on every new file. |
| Constraints | Pass | Ruff limits are kept by one function per conflict kind and per check. pyright. No flag. |

## Questions for the owner

All four are settled: Q1 to Q3 by the lead (ledger, 005-Q1 to 005-Q3) and Q4 by the owner (Inbox, 2026-11-28).
Each took option (a). The options are kept for the record.

1. **Q1, the profile tools' descriptors (M1).**
   - (a) This spec declares them in a Phase 3 block, B11, as spec 011's plan says.
   - (b) Spec 24 declares them.
   - (c) Spec 011 declares them, as A-10 says now.

   **Recommendation: (a).** Spec 011 owns the shape and each owning spec its consts, and the catalogue gives the
   tools to this spec's capability. Spec 007 should then follow the same rule.
2. **Q2, the breaking check and the move (research R7).**
   - (a) The check learns one provable rule: a definition replaced by a bare `$ref` to an equal definition is
     unchanged.
   - (b) Rely on today's skip, since no release tag is reachable, and argue the change in review.
   - (c) Bump `record/common` to `2.0.0`.

   **Recommendation: (a).** It keeps SC-010 measurable with `--base main` and against the first release tag, and
   (c) contradicts FR-044.
3. **Q3, fields whose dimension isn't fixed (research R4).**
   - (a) `x-dimension` takes one dimension, a list, or `any`.
   - (b) One dimension only, with a field split wherever two are possible today.

   **Recommendation: (a).** A load's magnitude is already a force or a torque. A record finding's `measured` and a
   calibration's `limits` have no fixed dimension. (b) would change published shapes.
4. **Q4, where a design parameter's default lives (spec A-14, research R14).**
   - (a) In the record's parameter spec, with spec 29 comparing it with the script's `PARAMS`.
   - (b) Only in `PARAMS`, read by the core with `ast.literal_eval`, never run.

   **Recommendation: (a).** The record is the truth (constitution VI), the range check needs the default, and the
   release's parameters file is then generated from one place. List-valued parameters such as points get no spec in
   this change. Option (b) keeps two sources.

## Extension hooks

`.specify/extensions.yml` registers three `after_plan` hooks, all optional, and none was run:

- `speckit.agent-context.update`: `/speckit.agent-context.update`;
- `speckit.refine.status`: `/speckit.refine.status`;
- `speckit.security-review.plan`: `/speckit.security-review.plan`.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| A validating `x-dimension` keyword, where every other `x-` keyword is an annotation | FR-053 needs a named finding at each field's location, through every `$ref` and `oneOf`, for record documents and tool arguments alike. The validator's walk gives that for free. | A separate walker duplicates reference resolution. One model per dimension multiplies definitions and gives generic schema findings. The breaking check doesn't see the keyword, so each contract that gains it takes a minor bump, and `docs/contract/versioning.md` says so. |
| `fidelity.check` and `check_profile` outside `validate()` | Their findings depend on the stage, which spec 001 owns. `validate()`'s errors block at every stage. | Putting them in `validate()` would block a concept-stage record for a missing dimension source, or else need a stage table here, which checklist item 7 forbids. |
| A journal of earlier bytes for `RecordTransaction`, under the project lock | Security review S2: in-memory rollback can't recover a killed process, and two recordings can race on one decision id (FR-081). | Rollback alone leaves a mixed record after a crash. A git commit per recording would make the store depend on git and on a clean tree. |
