<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data model: Record validation and evidence

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that
[plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape may be
copied from here into code (ADR-0017). Field names below are the planned TypeSpec names.

## Wire entities, which have contracts

### Service-class table (new)

Source: `contracts/record/service-scope.tsp`, namespace `Records.ServiceScope`, model `ServiceScopeTable`,
provisional `0.1.0`. The one instance is package data, `benchhand_core/record/evidence/data/service-scope.yaml`
(research R2).

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `always_in_scope` | obligation family prefixes that every class must resolve | a list of family prefixes; `requirement.` and `policy.` | FR-032 |
| `classes` | one `ServiceClassPolicy` per service class | keys are exactly `Common.service_class` without `unknown` | FR-032 |

`ServiceClassPolicy`:

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `families` | the obligation family prefixes a release of the class must resolve | a list of prefixes, or the value `all` | FR-032 |
| `levels` | the evidence levels at which `families` count | a non-empty set of `Common.evidence_level` | FR-032 |
| `claims` | the evidence levels the release may claim | a non-empty set of `Common.evidence_level` | FR-032 |
| `trial` | whether a waived physical obligation (an unvalidated trial) is permitted | boolean | FR-032 |
| `waivers` | whether the class accepts a waiver at all | boolean | FR-032 |

**The values**, ported from the prototype's `SERVICE_POLICY` (`evidence.py:150-175` at the reference commit). The
prefix groups are cumulative:

- make: `intent.`, `cad.`, `route.`, `process.`, `purchase.`, `optical.route`, `export.`;
- fit: make, plus `interface.`, `feature.`, `assembly.`, `motion.play`;
- function: fit, plus `engineering.`, `function.`, `contact.`, `motion.`, `optical.`.

The lower levels are `cad_valid`, `geometrically_manufacturable` and `process_planned`.

| Class | `families` | `levels` | `claims` | `trial` | `waivers` |
| --- | --- | --- | --- | --- | --- |
| `appearance_concept` | make | lower | lower | no | yes |
| `fit_assembly` | fit | all | lower and `physically_validated` | yes | yes |
| `functional_demo` | function | all | all | yes | yes |
| `working_prototype` | `all` | all | all | yes | yes |
| `production` | `all` | all | all | no | yes |
| `safety_critical` | `all` | all | all | no | no |

**The scope judgement** (FR-033), `record/evidence/scope.py`:

1. An obligation whose family starts with an `always_in_scope` prefix is in scope.
2. With an unknown or absent class, every obligation is in scope. A trial then counts as `production` does, so it
   is not permitted.
3. A class whose `families` is `all` has every obligation in scope.
4. Otherwise an obligation is in scope when its family starts with one of the class's prefixes and its level is one
   of the class's `levels`.

The loader reports a table that fails its schema, or whose class keys differ from `Common.service_class` without
`unknown`, as a named finding (FR-026).

| Rule | Finding code | FR |
| --- | --- | --- |
| the table doesn't read, breaks its contract or a YAML bound, lacks `requirement.` or `policy.` in `always_in_scope`, or keys other classes; every obligation stays in scope | `evidence.scope_table_refused`, an error | FR-032 |

The finding names the table's package path and has one fixed message that quotes nothing of the table. Its pointer,
when it has one, names only schema-named properties.

### Verification row (changed)

Source: `contracts/record/verification-row.tsp`, namespace `Records.VerificationRow`, model `VerificationRow`.
`1.0.0` to `2.0.0` (lead, 2026-11-28, 007-Q3); see research R6.

| Field | Change | Rule | FR |
| --- | --- | --- | --- |
| `result` | gains `not_applicable` | | FR-005 |
| `reason` | new, optional | non-empty text | FR-005, FR-031 |
| `decision` | new, optional | `Common.decision`, a decision id | FR-005, FR-031 |
| (rule) | a `not_applicable` row has `reason` or `decision` | an `if`/`then` on `result` | FR-005 |
| (rule) | a `waived` row has both `reason` and `decision` | an `if`/`then` on `result` | FR-031 |

The column order stays the property order, with `reason` and `decision` last. The reader doesn't depend on the order
(FR-001). **Migration note** for `docs/contract/versioning.md`: a `waived` row needs a reason and a decision id. A
prototype matrix with a `waived` row fails until both columns are filled. The migrated reference records hold no such
row, so no migrate row is needed (FR-029).

### Assembly torque path (changed)

Source: `contracts/record/assembly.tsp`, namespace `Records.Assembly`, model `torque_path`. A minor bump: `1.0.0` to
`1.1.0`, or the next minor if spec 005's or spec 006's change to `record/assembly` lands first (a spike on
2026-11-28 shows the breaking check accepts it as a minor).

| Field | Change | Rule | FR |
| --- | --- | --- | --- |
| `type` | gains `weld`, `braze` and `solder` | | FR-020 |
| (validate rule) | a `weld`, `braze` or `solder` path has a joining operation | an operation on either joined part's route whose `kind` equals the type | FR-020 |

**Migration note**: none. The change is additive, and no record changes.

### Phase 3 tool contracts (new)

Source: `contracts/validation/tools.tsp`, namespace `Validation.Tools`, provisional `0.1.0` (research R15). The
names are the catalogue's (lead, 2026-11-28, 007-Q4).

| Tool | Input | Payload |
| --- | --- | --- |
| `record.validate` | `Tool.Descriptor.NoArguments` | `Tool.Descriptor.NoPayload`; the findings are the envelope's |
| `evidence.assess` | `EvidenceAssessInput`: optional `version`, a `Common.version` | `Records.EvidenceAssessment.EvidenceAssessment` |
| `evidence.digest` | `EvidenceDigestInput`: optional `version` | `EvidenceDigest`: `evidence_sha256`, a `Common.sha256`, and `inventory`, a map from project path to sha256 |

Without a `version`, both evidence tools resolve the latest sealed version once, before any other work (FR-044). The
descriptor values, titles and descriptions are in [plan.md, Tools](plan.md#tools-phase-3).

| Refusal | Status | Finding | Next action |
| --- | --- | --- | --- |
| no sealed version | `refused` | `evidence.no_version` | seal a version |
| a label with two seals | `refused` | `version.label_collision` (spec 003), naming both | remove the losing claim in git |
| an unknown `version` | `error` | spec 008's argument finding on `version` | name a sealed version |
| a digest that can't form | `error` | `evidence.digest_unavailable`, after the findings that stopped it | fix the named findings |
| on the job path, a cited packet that doesn't resolve before the start; no job starts | `refused` | `evidence.inputs_unresolved`, naming each citation | fix the named citations |

No refusal carries a digest. `evidence.assess` returns `pending` when the version manifest lists over 200 packets or
256 MiB of declared bytes. Before the job starts, the body resolves and reports every file the job will open, reading
only the ledger and the packet manifests (FR-044, FR-045).

## Rules without a contract of their own

These are validate's and the assessment's rules. Each finding uses `Common.Finding` (spec 008), with its code,
severity, document path, pointer and subject.

In `verification.csv`, a pointer reads the matrix as a JSON array of row objects keyed by header name, data rows
counted from 0. A cell finding points at `/<row>/<column>`, such as `/3/criteria`, and a whole-row finding at `/<row>`.
A header finding carries `line` 1 and no pointer.

### Verification matrix (FR-001 to FR-008)

| Rule | Finding code | Subject | FR |
| --- | --- | --- | --- |
| a required column is missing, a column is unknown, or a column is named twice | `record.csv_columns`, one per column | the column | FR-003 |
| a row's criteria don't start with its requirement's criteria | `verification.criteria_drift` | the requirement id; the message names both texts | FR-004 |
| a `not_applicable` row has neither a reason nor a decision | `record.schema` | the row | FR-005 |
| a `waived` row lacks its reason or its decision, or both | `record.schema` | the row | FR-031 |
| a row cites a decision id that names no decision | `verification.unknown_decision` | the decision id | FR-008 |
| a row has fewer or more fields than the header | `record.csv_row_width` | the row number | FR-003 |
| a check can't run because its input is missing or ambiguous | `record.check_skipped`, `info` | the check and the input | FR-003, FR-027 |
| the record YAML doesn't parse | spec 008's read-error finding, with `line` | the document | FR-038 |
| a bound of FR-041 is exhausted | `record.too_large` | the document and the limit | FR-041 |

Only a contract-valid row counts toward coverage or a stated result (FR-003).

Validate's coverage check counts a contract-valid `not_applicable` row as its requirement's row (FR-006). The
assessment's `_verification` accepts it as stated and keeps `evidence.csv_unsupported` for an unsupported `pass`,
`waived` or `not_assessed` (FR-007).

### Evidence cells (FR-010 to FR-013)

| Rule | Finding code | FR |
| --- | --- | --- |
| a filled-in cell ends in a colon | `verification.evidence_form` | FR-010 |
| a cell is only a placeholder: `TBD`, `TODO`, `N/A`, `none` or `-` in any case, or text in angle brackets | `verification.evidence_form` | FR-010 |
| the named file doesn't exist | `verification.evidence_missing` | FR-011 |
| validate can't open a folder on the path, so it can't tell whether the file exists | `verification.evidence_unreadable` | FR-011 |
| a `pass` row's cell is empty | `verification.evidence_empty` | FR-012 |
| the path is outside the project, or in scratch, a temp folder or the home folder | `verification.evidence_location` | FR-013 |
| the path resolves outside its allowed root, or the file isn't regular (superseded by ADR-0026: a link inside the root is no longer refused) | `verification.evidence_not_regular` | FR-039 |

A cell with a form finding gets no existence or location finding (FR-026). Location and the link check come before the
existence test. A finding names a path outside the project as outside and doesn't echo it (FR-040).

### Stage outputs

Validate reads `FlowStage.outputs` from spec 001's flow (FR-014, 001 FR-058), as a named input: a map from record
document to its producing stage, built from the loaded flow definition by one function that the flow engine and
`record.validate` both call: `stage_outputs(flow)` in `record/rules/stage_documents.py`, passed to
`validate(root, stage_outputs=...)`. `shipped_stage_outputs()` in the same module loads the shipped flow through spec
001's loader and returns that function's map; the tool body and the real-record smoke script call it. With no map,
every missing document is reported at every stage, and only the RV-6 fallback test calls validate that way. These
are the values it expects the shipped
`flow.yaml` to hold. Each value comes from the "Design-record output" column of the prototype's
`skills/cad-flow/references/flow.md`, at the reference commit (research R9):

| Stage | Outputs |
| --- | --- |
| `ground` | `product.yaml` (the product use case) |
| `specify` | `requirements.yaml`, `interfaces.yaml` and `verification.csv` (the requirement criteria, the functional interfaces and the evidence plan) |
| `layout` | `assembly.yaml`, `bom.csv` and the part records under `parts/` (the assembly, the preliminary EBOM, and the part-records rule on `main`) |

The other stages produce no record document of their own. A missing document is `record.missing`, at or after its
producing stage only. The part-records case keeps `record.no_parts` (FR-015).

### Completeness (FR-016 to FR-018)

`record/rules/completeness.py` returns two sets, which the build also calls:

- part folders under `parts/` that no occurrence uses: `record.unused_part`, one per folder;
- placed part numbers with no BOM row: `bom.missing_part`, one per part number. A part number is placed through an
  occurrence whose role resolves to `product` or `kit` (spec 006's resolver). Context and tooling occurrences need no
  BOM row.

A subassembly's occurrences count as use of their parts, and so does an occurrence of any role for the first set. The
BOM quantity rule skips a part number that is already in the second set, so the part number is reported once.

Partial records (FR-043): a missing or unreadable `assembly.yaml`, or a resolver refusal (spec 006 FR-055), skips both
sets; a missing or unreadable `bom.csv` skips the second. Each skip is one `record.check_skipped`, and the missing
document keeps its own finding.

### Design rules (FR-019 to FR-023)

| Rule | From stage | Finding code | FR |
| --- | --- | --- | --- |
| a revolute declares `torque` | `parts` | `assembly.torque_undeclared` | FR-019 |
| a fixed joint in a drive train declares `torque` | `parts` | `assembly.torque_undeclared` | FR-019 |
| a fixed joint declared `transmitted` names its `torque_path` | `parts` | `assembly.torque_path_missing` | FR-019 |
| a hardware torque path's `parts` resolve | `parts` | `assembly.torque_path_part` | FR-019 |
| a `weld`, `braze` or `solder` path has its joining operation | `parts` | `assembly.torque_path_joining` | FR-020 |
| a locating fit has an `axial_retainer`; a running fit needs none | `parts` | `interfaces.axial_retainer_missing` | FR-021 |
| a clearance fit isn't held by its own press-fit retainer | `parts` | `interfaces.axial_retainer_self` | FR-021 |
| a hardware retainer's parts resolve | `parts` | `interfaces.axial_retainer_part` | FR-021 |
| a decision cited by a torque path or a retainer exists | `parts` | `decision.reference` | FR-019, FR-021 |
| a margin is a finite number of at least 0 | any | `interfaces.margin_malformed` | FR-022 |
| a visibility binding's window and target parts resolve, are unambiguous and don't overlap | any | `requirements.visibility_binding`, an error | FR-023 |

A drive train starts at a revolute whose `torque` isn't `none`. It follows the fixed joints from the revolute's
child, and a visited set stops a loop of fixed joints. One run reports every undeclared joint. A joint whose parent
or child doesn't resolve already has an `assembly.joint_reference` finding, so the torque rules skip it (FR-026).

The margin resolves as: the interface's `margin_mm`, else the product's `design.clearance_margin_mm`, else 0.1 mm. A
visibility binding's minimum visible fraction defaults to 0.5.

### Sealed and staged check results (FR-034 to FR-037)

| Rule | Finding code | FR |
| --- | --- | --- |
| a ledger citation of a carried check names its sealed path and manifest sha256 | (the reader's existing checks) | FR-034 |
| a citation of a staged result is scratch | `evidence.scratch_path` | FR-035 |
| a changed checker alone leaves a carried check current | (no finding) | FR-036 |
| two different seals of one label | `version.label_collision`, from spec 003 | FR-037 |

### Integrity, limits and the git observation (FR-039 to FR-042)

| Rule | Finding code | FR |
| --- | --- | --- |
| a manifest hash or a payload hash doesn't match the bytes read | `evidence.hash_mismatch` | FR-039 |
| a packet's sealed version or build binding differs from the cited version | `evidence.version_mismatch` | FR-039 |
| a cited path resolves outside its allowed root, or its file isn't regular (superseded by ADR-0026: a link inside the root is no longer refused) | `evidence.not_regular` | FR-039 |
| Superseded by ADR-0026; see FR-039: the file is read once and its bytes are credited and digested as read, so no size, mtime or inode comparison exists and this finding is not raised | `evidence.read_changed` | FR-039 |
| the job would open a file that wasn't reported before the start | `evidence.input_unreported` | FR-044 |
| a manifest or packet is past the text cap (FR-041) | the digest or packet refusal that names it | FR-041 |
| git is missing, times out or fails | the citation is refused as unmanaged, with its reason | FR-042 |

Each is an error and credits nothing. The assessment forms no digest after any of them.

### Acceptance anchor (FR-046)

| Rule | Finding code | FR |
| --- | --- | --- |
| a freeze's `evidence_sha256` isn't the frozen version's acceptance digest now, its inventory can't form (the finding names each missing cited file), or the version isn't built | `record.evidence_anchor`, an error | FR-046 |
| a frozen, anchored record has a document that didn't read or that a bound refuses | `record.evidence_anchor_unassessed`, `info` | FR-046 |

Both findings point at `/flow/frozen/evidence_sha256` in `product.yaml`. The rule lives in
`record/rules/evidence_anchor.py`.

### Service-class downgrade (FR-048)

| Rule | Finding code | FR |
| --- | --- | --- |
| a frozen record's product service class is lower than the frozen version's | `record.service_class_downgrade`, a warning naming both classes, at `/use_case/service_class` in `product.yaml` | FR-048 |
| the frozen version doesn't read | none: no baseline, and the anchor and `version.verify` report why | FR-026, FR-048 |

The rule lives in `record/rules/service_downgrade.py` and the comparison in `record/evidence/service_downgrade.py`,
which change impact (`flow.impact`, spec 013) also calls for its `service_class_downgrade` item.

## State

Validate and the assessment hold no state, apart from the session's fixed `git` path (FR-042). The service-class table
is read once per process and cached in memory.
Nothing is written.
