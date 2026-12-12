<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Record model extensions

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

Each entry states the decision, why, and what else was weighed. Facts carry a pointer. An entry marked
"untested" has not been run here. The Technical Context left no item open; the entries below settle the
choices the spec leaves to the plan. Four of them wait on the owner (plan, Questions for the owner).

## R1. Where the code lives

- **Decision**: every function in package `benchhand-core`, in the record service `benchhand_core.record`:
  - `units.py`, `identity.py`, `fidelity.py` and `calibration.py`;
  - the subpackage `profile/` with `questions.py`, `recorder.py`, `check.py` and `conflicts.py`;
  - new rules in `record/rules/`: `annotations.py` and `parameters.py`, and an extension of `decisions.py`.

  The unit table's loader and the `x-dimension` keyword sit in the hand-written runtime of `benchhand-contracts`,
  in `benchhand_contracts/quantity.py` and `benchhand_contracts/validation.py`.
- **Rationale**:
  - The record store, validate and the decision rules are all in `benchhand_core.record`
    (`packages/benchhand-core/src/benchhand_core/record/validate.py:47`).
  - FR-007 writes the profile through the store.
  - The keyword must run where schema validation runs (`packages/benchhand-contracts/src/benchhand_contracts/validation.py:105`),
    so that a tool argument checked by spec 011's validation step gets the same unit check.
- **Alternatives**: the reference map puts the profile in `benchhand_core/flow/profile.py`
  (`docs/architecture/reference-map.yaml:384`). That was rejected because spec 001 builds `benchhand_core.flow`, and
  the profile reads and writes only the record. B9 moves the map entry to `benchhand_core/record/profile/`.

## R2. The `common/quantity` contract and the aliases in `record/common`

- **Decision**:
  - `contracts/common/quantity.tsp`, namespace `Common.Quantity`, holds `quantity`, `units` and a new closed union
    `dimension`.
  - It starts at `1.0.0`, not provisional, because the moved shape is the published `record/common` one, and stable
    record contracts refer to it.
  - In `record/common`, `quantity` and `units` stay as `$defs` entries. Each holds only a `$ref` to the new contract,
    so every existing `$ref` to `record/common.schema.json#/$defs/quantity` still resolves (FR-061).
  - A spike at the start of B1 settles the TypeSpec spelling. If the JSON Schema emitter can't write a definition that
    is a bare `$ref`, the normaliser rewrites a one-variant union marked `x-alias` into one. That is one small
    rule in `tools/gen/contracts_gen/normalise.py`, with a test in `tests/test_contracts_gen_normalise.py`.
    Untested.
- **Rationale**:
  - A TypeSpec `alias` emits no definition, so `record/common` would lose `$defs/quantity` (`definition-removed`).
  - `model quantity is …` copies the shape into the published schema, which SC-014 forbids.
  - `common/` must not depend on `record/` (FR-061), so the definition moves and `record/` refers to it.
- **Alternatives**: a single-variant `anyOf` was considered. It is valid JSON Schema, but it changes the generated
  Python model into a root model, and the breaking check counts the new `anyOf` as `branches-reduced`.

## R3. One source for the unit table

- **Decision**:
  - The table is data in the contract: an `x-units` extension on the `units` union in `common/quantity`. It maps
    each unit to its `dimension`, its `factor` to the canonical unit and, for `deg_C` only, its `offset`.
  - `dimension` is a closed union of the 22 names in the spec's table. `x-units` also names the canonical unit of
    each dimension.
  - `benchhand_contracts/quantity.py` reads the table from the packaged schema, as `contracts.schema()` reads a
    schema (`packages/benchhand-core/src/benchhand_core/record/contracts.py:27`).
  - The factor is a JSON number. `rad` is 57.29577951308232 (180/π) and `rpm` is 0.016666666666666666.
- **Rationale**:
  - FR-059 wants one table and a failing test when it drifts from the list.
  - With the table in the contract, the TypeScript side can read it too, and no second copy exists in Python.
  - The test checks that the `units` values and the `x-units` keys are equal, and that each entry has a listed
    dimension and a positive factor. It also checks that converting to the canonical unit and back is within 1e-12
    (SC-011).
- **Alternatives**: a Python table in core with a test against the enum, as the prototype had
  (`reference/skills/cad-record/tests/test_schema_manufacturing.py:227`). Rejected, because the TypeScript side would
  need a third copy.

## R4. How a field declares its expected dimension

- **Decision**:
  - Each property whose type is a quantity, or a fact or interval that holds one, carries
    `@extension("x-dimension", …)`.
  - The value is one dimension name, or a list of them where the contract allows several. For example, a load's
    `magnitude` is a force or a torque (`contracts/record/common.tsp:704`).
  - Where the contract can't fix the dimension, the value is `any`. Examples are the record finding's `measured`
    (`contracts/record/common.tsp:778`) and a calibration's `limits`, whose characteristic is free text.
  - `benchhand_contracts.validation` adds `x-dimension` as a validator keyword beside `pattern`
    (`validation.py:105`). A unit on the list whose dimension isn't allowed fails the keyword. An unlisted unit is
    left to the `enum`, so nothing crashes (FR-054).
  - A contract test in `tests/test_quantity_contract.py` walks the published schemas and fails on any quantity-typed
    property without `x-dimension`.
- **Rationale**:
  - Riding the validator's own walk gives the right JSON Pointer through every `$ref`, `oneOf` and array, with no
    second walker.
  - The list form covers fields that take two dimensions today, with no new field per dimension.
- **Effect on versioning**: `x-*` keywords are annotations to the breaking check (`docs/contract/versioning.md:55`),
  so adding `x-dimension` is not reported. It can still reject a quantity that validates now, but only one whose unit
  has the wrong dimension, which FR-060 allows. Each contract that gains `x-dimension` takes a minor bump (FR-044).
  Complexity Tracking records it.
- **Alternatives**:
  - One quantity model per dimension, with a units `enum` each, as `qty_layer_height` does
    (`contracts/record/manufacturing-capabilities.tsp:286`). That gives a generic schema violation instead of the
    named codes, and multiplies definitions.
  - A separate walker in core. It would duplicate the validator's reference resolution.

## R5. The unit finding codes

- **Decision**:
  - `RecordSchemaError.findings()` (`packages/benchhand-core/src/benchhand_core/record/errors.py:84`) gives a units
    violation its own code. An `enum` violation at a `units` property that refers to `common/quantity#/$defs/units`
    becomes `record.unit_unknown`.
  - An `x-dimension` violation becomes `record.unit_dimension_mismatch`. So does a field-level units `enum` that
    rejects a listed unit, such as `qty_layer_height`'s.
  - One location gives one finding. The unit finding replaces the generic `record.schema` finding at that pointer.
  - The message names the field (its JSON Pointer), the unit and, for a mismatch, the expected dimensions.
- **Rationale**: FR-053 and FR-054 fix the two codes. SC-012 asks for one finding with its own code per location.

## R6. Conversion and comparison

- **Decision**:
  - `benchhand_core.record.units.to_canonical(quantity)` returns the value, or both ends of an interval, in the
    canonical unit of the unit's dimension: `value × factor + offset`. The order of the ends is kept, because every
    factor is positive.
  - `compare(a, b)` returns the ordering in the canonical unit, or UNKNOWN with a finding `record.unit_incomparable`
    when the dimensions differ (FR-056).
  - Nothing writes the converted value back (FR-055).
  - Python floats are used. The 1e-12 relative error of SC-011 holds for every factor in the table. Untested.
- **Oracle cases ported** (into `packages/benchhand-core/tests/record/test_units.py`):
  - `reference/skills/cad-record/tests/test_manufacturing_intent.py:966`, `:1085`, `:1137` and `:1227`;
  - `reference/skills/cad-design/tests/test_process_checks.py:1259`;
  - `reference/skills/cad-record/tests/test_schema_manufacturing.py:126`, the `inch` case.
- **Alternatives**: `decimal.Decimal`. It isn't needed for the stated tolerance, and `rad` has no exact decimal
  factor anyway.
- **Analyze (2026-11-28)**: the comparison outcomes, the overflow finding and the combined tolerance are in
  data-model.md, Conversion and comparison (critique C4).

## R7. The breaking check and the move

- **Fact**: `python -m contracts_gen breaking` finds no `v*` tag reachable from HEAD and skips
  (`tools/gen/contracts_gen/__main__.py:37`; run on this branch, 2026-11-28). The tags `v0.1.0` and `v0.1.1` exist,
  but not on this line, and they predate the published contracts.
- **Effect**: today SC-010 holds trivially. Run with `--base main`, the move reports `ref-changed` and
  `property-removed` at `record/common.schema.json#/$defs/quantity` and `#/$defs/units`, because the check doesn't
  follow a `$ref` (`docs/contract/versioning.md:85`).
- **Proposal**: the check learns one provable rule. A definition replaced by a bare `$ref`, whose target equals the
  old definition apart from annotations, is unchanged. It lands in B1 with a test in
  `tests/test_contracts_gen_breaking.py`, and `docs/contract/versioning.md` states it. The owner decides (Q2).

## R8. The bought-part facts and the fidelity basis

- **Decision**:
  - `record/part` gains an optional `bought_geometry`, allowed only when `make_buy` is `buy`. It holds an optional
    `dimension_source` and an optional `step`.
  - No level is stored (FR-016). `benchhand_core.record.fidelity.basis(part)` derives `F3-as-bought` when `step` is
    present, `F3-envelope` when only `dimension_source` is, and "not cleared" otherwise.
  - `fidelity.check(read)` gives:
    - `part.fidelity_envelope` (warning) for each envelope part, naming the part and its source;
    - `part.dimension_source_missing` (error) for a bought part with neither;
    - `part.step_changed` (error) when the named `artifact` exists and its bytes don't match the sha256 (the edge
      case in the spec).
  - `fidelity.check` is not part of `validate()`. Its consumer is the F3 fidelity reading (spec 001's rule lists and
    the Phase 4 detail gate). It isn't part of validate because an error from validate blocks at every stage
    (`validate.py:47`), and a missing dimension source isn't wrong at the concept stage.
  - `record/finding.py` gains a `warning()` helper beside `error()` and `info()`.
  - A STEP named by sha256 and url without `artifact` names no file, so the evidence digest's artifact walk
    (`packages/benchhand-core/src/benchhand_core/record/evidence/fingerprints.py:152`) doesn't look for bytes
    (FR-015).
- **Rationale**:
  - `Common.source` can't hold a sha256 without an artifact (`contracts/record/common.tsp:205`).
  - Changing `source` would touch every citation in the record. A part-level group is local to the parts that need
    it.
- **Alternatives**:
  - Widening `Common.source`.
  - A `fidelity` field holding the level, which the owner ruled out (clarification Q3).
- **Analyze (2026-11-28)**: the basis above needed only one fact. The decision table replaces it, and is normative
  in the spec after FR-017. The envelope (`model.py`) and the source are both needed. A STEP counts only when its
  artifact is absent or matches. A part counts as a pass only with a cleared basis and no error (critique C2,
  FR-085).

## R9. Supplier calibration and its precedence

- **Decision**:
  - In `record/manufacturing-capabilities`, a calibration's `samples` leaves `required`. An `allOf` branch requires
    it unless `source.kind` is `supplier`.
  - A calibration with no `samples` must name `source.revision`. The existing source rule already asks a supplier
    source for a url or an artifact (`contracts/record/common.tsp:222`), and `date` is already required.
  - So a supplier calibration written today, with samples and no revision, stays valid (FR-046).
  - `benchhand_core.record.calibration.select` returns the winning calibration and its basis (superseded signature:
    see "Review (bhn-e8he)" below; history: `select(profile, characteristic, scope)`): a measured calibration (any source kind other than `supplier`), then a supplier one, then the shipped
    guideline.
  - The basis travels with the figure, so a result built on it can say "supplier data" (FR-020).
  - The process checks that consume it are Phase 4 (`checks-process`). Phase 2 proves FR-019 through `select` and
    `units.compare` on a synthetic characteristic.
- **Rationale**: before this change every calibration needed `samples` of at least 1
  (`manufacturing-capabilities.tsp:1477`), so every existing calibration counts as measured. FR-022 fixes the order.
  The contract already ranks a calibration above the guideline sets (`manufacturing-capabilities.tsp:208`).
- **Analyze (2026-11-28)**: "any source kind other than `supplier`" is narrowed. `estimate` and `calculation` aren't
  measured, `guideline` ranks as guideline, and the later date wins within a tier (critique C3, FR-022).
- **Review (bhn-e8he)**: the signature is `select(profile, characteristic, scope, guideline=None, *, on)`. `on` is the
  assessment date, which the caller passes and `select` never reads from the clock. A calibration whose `valid_until`
  is before `on` is not a candidate. The `guideline` limit is already resolved and applicable (`applies_to` and
  relative values are the Phase 4 caller's). A scope quantity that `units.compare` can't order gives UNKNOWN with the
  unit's finding code when the calibration's tier is not below the best matching tier (FR-056).

## R10. The approval manifest hash

- **Decision**:
  - `record/decision`'s `approval` model gains an optional `manifest_sha256` (`Common.sha256`).
  - A `gate_decision` whose `approval` carries it must have `version`, through an `if` on
    `approval.manifest_sha256` that requires `version` (FR-028).
  - `record/rules/decisions.py` adds the comparison through a `SealedManifests` protocol: given a version, it
    returns the sealed manifest's sha256 or "unavailable".
  - A mismatch gives `decision.manifest_mismatch` (error) with both hashes. Unavailable gives
    `decision.manifest_unverified` (warning).
  - The stub returns "unavailable" for every version. **Swap**: spec 003's version-snapshot reader, once
    `version.seal` and verify land (spec 003, FR-015).
  - The hash is the sha256 of the sealed version manifest file's bytes, the same value a freeze records
    (`contracts/record/product.tsp:326`). Spec 003 has to confirm that its version manifest is a file whose byte
    hash is stable. See mismatch M4.
- **Rationale**: the field goes on `approval` because D-31 puts it beside the approval scope, and AP-5 adds the scope
  to the same place (bead `bhn-0mn`). Neither needs the other to land first.
- **Analyze (2026-11-28)**: "unavailable" splits into `absent` and `verification_failed`, and only a verified match
  counts as approval evidence (security review S1, FR-079).

## R11. FreeCAD addon pins and the Python lock

- **Decision**: the `freecad` branch of `provider/manifest`'s `environment` gains:
  - `addons`: optional, at least one, unique, each with `url` (https) and `commit` (`^[0-9a-f]{40}$`);
  - `lock`: optional, with `path` (relative, no `..`, no leading `/`, within the provider package) and `sha256`
    (`Provider.Protocol.Sha256`), both required.

  The https pattern reuses `Records.Common.url`'s pattern as a new `Provider.Manifest.HttpsUrl` scalar, because
  provider contracts don't import record ones. Phase 2 checks the shape only. The environment builder (spec 010 and
  item 28, Phase 4) checks the lock's bytes against its sha256 (FR-032).
- **Rationale**: the `environment` branches differ by a `kind` const, so they are disjoint, and a new optional
  property in one branch is additive under the breaking check (`docs/contract/versioning.md:81`).
- **Coordination**: spec 010, FR-071 also changes `provider/manifest`, with a list of pinned upstream files. The
  second change to land takes the next minor. See M6.

## R12. The project profile: questions, recording and the check

- **Decision**:
  - **Questions**: a table in `profile/questions.py`. Each entry has the prototype's wording, the profile field it
    fills and its applicability rule. A default is read from the product schema's `default` keyword, never restated
    (`contracts/record/product.tsp:215`), so the contract stays the one source of defaults.
  - **Applicability**: `applicable(product, parts)` is the one function that recording and the check both call
    (FR-004).
  - **Recording**: the recorder edits `product.yaml` as text with `record/migrate/yaml_edit.Document`, which keeps
    comments, key order, quoting and flow style (`packages/benchhand-core/src/benchhand_core/record/migrate/yaml_edit.py:5`).
    It validates the new text through the store before anything is written.
  - **Store additions**:
    - `save_document_text(root, spec, text)`, which checks text against its contract and writes it;
    - a `RecordTransaction` that writes several files and restores every earlier byte if one write fails (FR-006).

    Today `save_record` checks everything first but can leave earlier files replaced when a later replace fails
    (`store.py:461`).
  - **Decision**: written with the store's `save_decision` (`store.py:454`). **Swap**: the approvals spec's
    decision writer (AP-1, bead `bhn-pu2`) once it lands. v3 keeps no decisions `index.md`, so the oracle's index
    case (`reference/skills/cad-flow/tests/test_flow_profile.py:252`) is recorded as not applicable, with that
    reason.
  - **Check**: `check_profile(root)` returns findings only:
    - `profile.missing`, `profile.decision_missing`, `profile.not_asked` and `profile.default_changed`;
    - `decision.not_approving`, reused from `record/rules/decisions.py:93`;
    - `profile.conflict` for each item of FR-009.

    It holds no stage table. From which stage a finding blocks comes from spec 001's rules (FR-008). It isn't part
    of `validate()`.
- **Oracle**: every case of `reference/skills/cad-flow/tests/test_flow_profile.py` and
  `reference/skills/cad-record/tests/test_flow_profile_gate.py`. The cases that test a stage (`Gate`: "from specify
  on", "a build checks at layout") become spec 001 cases and are recorded so here. The `exits_2` case becomes a
  named-finding case (RULE-08). SC-001 counts both.
- **Analyze (2026-11-28)**: `RecordTransaction` gains the journal and recovery of FR-081, under the project lock (003 FR-069; ADR-0026 replaced the writer lock), and the
  storage question asks spec 003's three-value choice (FR-087). A multi-file read checks for an open journal and then a generation counter, which every journal retirement bumps, before
  and after, so it sees one committed state (FR-081; data-model.md, Consistent reads).

## R13. The annotation set

- **Decision**:
  - `contracts/record/annotations.tsp`, namespace `Records.Annotations`, provisional at `0.1.0`, because Phase 4
    builds its consumers. It has two roots:
    - `AnnotationEdits` is the authored document `hw/annotations.yaml` (`design/annotations.yaml` after spec 003's
      rename). It holds only the user's edits, keyed by subject (a PN or an assembly id).
    - `AnnotationSet` is the derived set that Phase 4 tools build and hand to the drawing, render, viewer and
      `.FCStd` consumers. Each entry carries `origin: derived | edited`.
  - The derived set is never stored under the authored record (constitution VI; FR-041).
  - `record/rules/annotations.py` checks the edits document in `validate()`. It gives
    `annotations.dangling_reference` for each reference that doesn't resolve (FR-040), and
    `annotations.material_mismatch` where an edit restates a body's material that differs from the part's
    (FR-037).
  - It checks the same rules on an `AnnotationSet` when one is passed. That is the Phase 4 entry point.
  - The assembly order refers to spec 006's step ids, and the fasteners' torque comes from those steps. A set that
    restates a different torque gets `annotations.torque_mismatch`.
- **Rationale**:
  - FR-041 separates edits from derived content.
  - One file per record, not one per part, lets a callout or step name parts across the assembly with one
    reference check.
- **Alternatives**: a file per part, `parts/<PN>/annotations.yaml`. Rejected, because assembly entries would then
  need a home outside every part.
- **Analyze (2026-11-28)**: each edit gains an `id` and an `op`, with a key per entry kind (critique C7, FR-084).

## R14. Design-parameter specs (owner decision, bead `bhn-hdy4`)

- **Decision**:
  - `record/part` gains an optional `parameters` map, from a parameter name (`Common.semantic_id`, which matches the
    `PARAMS` keys of `reference/examples/lamp-arm/hw/parts/LMP-0003/model.py:35`) to a `parameter_spec`. A spec
    holds `description`, `default`, `min`, `max`, `integer` (default `false`) and `role` (`editable` or
    `derived`).
  - `default`, `min` and `max` are single-value quantities, `x-dimension: any`. The rule checks that the three share
    one dimension.
  - `record/rules/parameters.py` joins `validate()`, because each finding is a fault of the spec itself, whatever the
    stage:
    - `part.parameter_out_of_range`, with the default and the range, compared through `units.compare`;
    - `part.parameter_range_reversed`;
    - `part.parameter_not_integer`;
    - `record.unit_dimension_mismatch`, after which the range check reports UNKNOWN, with no pass (FR-065).
  - `benchhand_core.record.parameters(part)` returns the list of name and spec (FR-068).
  - The default is held in the record (spec A-14). The build kernel (spec 29) compares it with the script's
    `PARAMS`. The core never runs or imports `model.py` (constitution III).
- **Rationale**:
  - The record is the truth (constitution VI), and the range check needs the default.
  - A release's parameters file (spec 36) is then generated from the record.
- **Alternatives**: reading `PARAMS` from `model.py` with `ast.literal_eval` in core. That was set aside for the
  owner (Q4), because it makes the script a second source of the default.

## R15. The profile tools' descriptors

- **Fact**: spec 011's plan gives each owning spec its tools' descriptors in Phase 3 (`specs/011-tool-contract-middleware/plan.md`,
  "Later phases", at `418f1f26`). The catalogue gives `project.questions`, `project.record_profile` and
  `project.check_profile` to capability `project-profile` (`docs/architecture/capabilities.yaml:3434`), which this
  spec covers.
- **Effect**: this spec's A-10 says spec 011 owns those descriptors. If the owner confirms Q1, block B11 declares
  them in `contracts/project/profile.tsp` and A-10 is corrected at analyze. See M1.
- **Analyze (2026-11-28)**: lead decision 005-Q1 chose (a). A-10 is corrected, and FR-077 and FR-078 state the
  payloads and the input reporting.

## R16. Flags

- **Decision**: no flag. Phase 2 adds library functions and contract fields, and no edge evaluates them. Spec 011's
  plan made the same call for its chain (R15 there). B11's tools take a flag only if spec 24 ships them before they
  are ready.

## R17. Contract version sequencing with specs 006, 007 and 010

- **Decision**: specs 006 and 007 also change `record/part` and `record/assembly`, and spec 010 changes
  `provider/manifest`. Whichever change lands second takes the next minor (spec 006, FR-033; spec 007, Dependencies).
  This plan names the target version for its own changes landing first, and each block re-reads the version when
  it lands.

## R18. Tunable limits (ADR-0024)

_Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-083. The file-read bounds are the fixed 4 MiB text cap, YAML depth 64 and 1,000 alias expansions, and the two count bounds are constants. The registry entries, the ceilings and the `project_may_raise` column below are history._

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): each limit below is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `record` table in `benchhand.toml`. Its
  default is unchanged. Its ceiling follows ADR-0024's starting rule, 16 times the default and 256 for a nesting
  depth, unless the table gives another value and its reason. A project's file may lower each one, and may raise
  only the ones the table marks (009 FR-074).

  | Name | Default | Ceiling | Project may raise | Source |
  | --- | --- | --- | --- | --- |
  | `record.max_profile_part_files` | 2,000 (`PROFILE_PART_FILE_LIMIT`) | 32,000 | no | FR-083 |
  | `record.max_annotation_references` | 10,000 (`ANNOTATION_REFERENCE_LIMIT`) | 160,000 | no | FR-083 |
  | `record.yaml_aliases` | 100 | 1,600 | no | FR-083, data model |

- **The shared reader's bounds**: the shared YAML reader takes each bound from its caller. This spec's
  profile check and annotation rules pass `record.yaml_aliases`, 100 as the data model gives, and the
  file bytes and depth of spec 007's `record.max_document_bytes` and `record.max_document_depth` (its
  research R16). Spec 007's validate passes its own alias bound, `evidence.yaml_aliases` (1,000), so each
  approved value stays (lead review ruling, 2026-11-29).
- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values.
