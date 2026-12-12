<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Record validation and evidence

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

Each entry states what was decided, why, and the alternatives considered. The Technical Context of the plan has
no open "needs clarification" item. The lead settled the plan questions Q1 to Q5 on 2026-11-28 (cross-spec ledger,
007-Q1 to 007-Q5), each as recommended.

## R1. Where the code goes

**Decision**: no new package. Validate's rules are modules under `benchhand_core.record.rules`, and the evidence
changes are in `benchhand_core.record.evidence`. `record/validate.py` stays the one host that composes the rules.
The service-class table ships as package data of `benchhand_core.record.evidence`.

**Rationale**: the validate host and the assessment are on `main` in `packages/benchhand-core`
(`record/validate.py:47`, `record/evidence/assess.py:387`). Specs 005 and 006 add rules to the same host
(005 plan, "Spec 007 hosts `validate()`"; 006 spec, Dependencies). One module per rule family keeps each function
under the ruff limits and keeps merge conflicts to one line in `validate.py`.

**Alternatives**: a `record/design_rules.py` module as in the prototype. Rejected: it held four rule families in
one file, and the torque walk alone needs several helpers to stay under `C901` 10.

## R2. The form of the service-class table (FR-032)

**Decision**: a new TypeSpec contract, `contracts/record/service-scope.tsp`, defines the table's shape. The table
itself is one YAML file shipped as package data, `benchhand_core/record/evidence/data/service-scope.yaml`. The
loader validates the file against the published schema each time it loads, and a contract test validates it in CI.
The contract starts provisional at `0.1.0`.

**Rationale**:

- IR-049 asks for "one contract-defined table". ADR-0017 allows no hand-written shape, so the shape is TypeSpec.
  The values are data, not a shape.
- Spec 001 ships `flow.yaml` the same way: package data checked against `Flow.Flow` (001 plan, B3). One pattern
  for shipped data is easier to find.
- It is provisional because the prototype's PR #347 changes the service-class scope after the reference commit
  (`docs/phases/prototype-port-331-341.md:192`). The table is expected to change when that PR is ported.

**Alternatives**:

- A TypeSpec `const`, lifted into a generated JSON file, as spec 011 does for descriptors (011 research R2).
  Rejected: the lift exists for `x-tool` on input models. A second lift target means generator work for one table.
- A Python mapping, as in the prototype (`evidence.py:169`). Rejected: IR-049 exists because the prototype kept
  such lists in code, in several copies.
- A section of `record/policy`. Rejected: policy is the project's own file, and a project may only demand more than
  the table, never less (prototype comment at `evidence.py:151`). Project extensions are out of scope.

## R3. The oracle for the scope judgement (FR-033, SC-009)

**Decision**: the values come from the prototype's `SERVICE_POLICY` and `in_release_scope` at the reference commit
(`skills/cad-record/scripts/evidence.py:150-175` and `:518-528`). The equivalence test compares
`scope.in_scope()` with a captured answer file, `service_scope.412b5d9.json`. That file holds the prototype's
answer for each obligation family, evidence level and class, and for no class. A new capture script,
`capture_service_scope_412b5d9.py`, writes it from a prototype checkout, in the form of the existing
`packages/benchhand-core/tests/record/evidence/capture_412b5d9.py`.

The families are those `required_checks` emits, plus the `requirement.` and `policy.` prefixes. The ported oracle
cases, by file:

- `reference/skills/cad-record/tests/test_evidence.py:753`: with no class, every obligation is in scope. Only the
  scope half ports. The `release.service_class` finding belongs to release packaging.
- `test_evidence.py:756`: an appearance release leaves physical and engineering obligations out of scope, and keeps
  an approved requirement's evidence in scope.
- `test_evidence.py:768`: `export.3mf` is in scope for every class.
- `test_evidence.py:782` and `:791`: the table's `trial` and `waiver` values for `fit_assembly`, `production` and
  `safety_critical`. The release findings themselves stay with release packaging.
- `test_evidence.py:795`: the levels each class may claim, checked as table values.

**Rationale**: the prototype source is the behavioural oracle (ADR-0015). The reference tests only cover a few
classes, so a captured table gives the full equivalence that IR-049's acceptance asks for.

**Alternatives**: port only the five reference cases. Rejected: IR-049's acceptance asks for every family, level
and class.

## R4. Reading the verification matrix by header name (FR-001 to FR-003)

**Decision**:

- `formats.py` reads `verification.csv` with `encoding="utf-8-sig"` and a header-keyed reader.
- The known columns are the field names of the generated `VerificationRow` model. The required ones are the
  published schema's `required`, so the reader holds no column list (ADR-0017).
- A missing required column, an unknown column and a column named twice each give one finding that names it.
- With a required column missing, rows are still read. The per-row contract check doesn't repeat that column's
  violation, so the cause is reported once (FR-026).
- The optional `reason` and `decision` columns are known columns, so they are never "extra".

**Rationale**: the reader on `main` compares the header with the contract's order (`formats.py:138`). A spreadsheet's
byte-order mark makes the first column name differ, so one cause produces many findings.

**Alternatives**: keep the order check and add a re-order step. Rejected: it keeps the generic finding that IR-056
names as the problem.

## R5. Criteria that drift from their requirement (FR-004)

**Decision**: a row is clean when its criteria, stripped of surrounding whitespace, start with its requirement's
current criteria, also stripped. A row whose criteria extend the requirement's is clean. An empty requirement
criteria is a prefix of anything, so its rows are clean. The finding is `verification.criteria_drift`, and it names
both texts.

**Rationale**: the rule's text in the spec and prototype bead `benchhand-q6w2`. Stripping keeps a trailing
newline in a spreadsheet cell from producing a finding.

**Alternatives**: case-insensitive or whitespace-collapsing comparison. Rejected: a change in case or spacing can
change a criterion's meaning, such as a unit or a code.

## R6. The verification-row contract change and the breaking check (FR-005, FR-031, SC-005)

**Finding** (a spike on 2026-11-28, against `tools/gen/contracts_gen/breaking.py` on `main`): the check rejects
both planned changes as minor bumps.

- The `not_applicable` rule needs an `if`/`then` in a new `allOf`. The check reports `/allOf/0`
  `schema-constrained`, even though no 1.0.0 instance can have `result: not_applicable`.
- The `waived` rule rejects a 1.0.0 row with `waived` and no reason. By `docs/contract/versioning.md:101` that is
  breaking, and it needs a major version.
- The `record/assembly` change (three new `torque_path.type` values) passes as a minor bump.

**Decision**: `record/verification-row` `2.0.0`, with a migration note (lead, 2026-11-28, 007-Q3), as spec 001 did for `record/policy` (001 plan, Complexity Tracking). A major bump passes the check
whatever else changed, so the `not_applicable` rule needs no change to the check either. No migrate row is needed:
the migrated reference records hold no `waived` or `not_applicable` row (spec FR-029, FR-031).

**Alternatives**:

- Keep a minor bump and move the `waived` rule out of the contract into a validate finding shared with the
  assessment. This keeps the owner's minor bump. A row would then pass its contract and fail validate, so an editor
  that checks only the schema passes it. It also still needs the check to accept the `not_applicable` `if`.
- Keep a minor bump and teach the check that an `if` keyed on a `const` outside the old enum can't reject an old
  instance, as the lead decided for a similar case (ledger 005-Q2). That fixes only `not_applicable`. The `waived`
  rule stays breaking.
- An exemption list in the breaking check. Rejected: the check has none (`breaking.py:88`), and one would weaken it
  for every contract.

## R7. The shared decision-reference rule (FR-008)

**Decision**: one function in `record/rules/decisions.py` returns the finding for a decision id that names no
decision in the record. Validate's verification rule and the assessment's `_verification` (`assess.py:353`) both
call it. The code is `verification.unknown_decision`.

**Rationale**: the owner asked for one shared rule. `decisions.py` already reads the record's decisions
(`rules/decisions.py:132`).

## R8. Evidence cells and the path rules (FR-010 to FR-013)

**Decision**:

- A new `record/rules/evidence_cells.py` checks the form of each cell: a trailing colon, the placeholder markers
  of FR-010, and an empty cell on a `pass` row. Existence is checked against the project root.
- The location rules come from `record/evidence/paths.py` through one function. It decides whether a path is
  inside the project and outside scratch, temp and home. `path_judge.PathJudge` calls the same function before its
  git step, so validate and the assessment share it, and validate never calls git.
- The placeholder markers are matched case-insensitively after stripping, and the angle-bracket form is any cell
  that starts with `<` and ends with `>`.

**Rationale**: `paths.py` already holds `SCRATCH_PREFIXES` (`paths.py:27`). The tracked-file judgement needs git
(`path_judge.py:40`), which validate doesn't use (owner, 2026-11-28).

**Merge order**: spec 003's B9 changes `reader.py`, `paths.py`, `path_judge.py` and `digest.py` for sealed paths and
`.benchhand/` scratch (003 plan, M8). B9 owns the path rules. This spec's evidence-cell block lands after it and
only extracts the shared function.

## R9. Stage documents from the flow (FR-014)

**Decision**: a new `record/rules/stage_documents.py` takes a mapping from record document to its producing stage.
The mapping is built from `FlowStage.outputs` of the flow the engine loaded (spec 001, B1 and B3). It reports a
missing document only at or after its producing stage. The part-records rule (`validate.py:28`) becomes one entry
of the same mapping, with the same behaviour (FR-015).

Until spec 001 ships a flow with `outputs`, validate keeps the behaviour on `main`: every missing document is a finding at
every stage. That can fail a valid early record but never passes a wrong one. The tests build a flow with 001's
`Flow` model and an `outputs` field.

The values this spec expects in the shipped flow are in [data-model.md](data-model.md#stage-outputs). They are taken
from the "Design-record output" column of the prototype's `skills/cad-flow/references/flow.md` at the reference
commit. Spec 001 writes them into the shipped `flow.yaml` (mismatch M3).

**Alternatives**: a table in validate. Rejected: the owner put the mapping in `flow.yaml` (clarify, 2026-11-28).

## R10. The completeness rule shared with the build (FR-016 to FR-018)

**Decision**: `record/rules/completeness.py` holds one public function over the read record and the placement
inventory. It returns the unused part folders and the placed part numbers with no BOM row. Validate turns them into
`record.unused_part` and `bom.missing_part` findings. The BOM quantity rule (`rules/bom.py:311`) skips a part number
that the completeness rule already reports, so it isn't reported twice. The build calls the same function, and that
call belongs to `model-build`.

**Rationale**: one predicate gives one verdict (bead `bhn-b8i`, RULE-08).

## R11. Design rules ported from the prototype (FR-019 to FR-023)

**Decision**: four modules, `rules/torque.py`, `rules/retention.py`, `rules/margins.py` and `rules/visibility.py`,
port the behaviour the oracle tests in `reference/skills/cad-record/tests/test_design_rules.py` fix. Where the
prototype raised an error, this spec asks for a finding instead:

- `test_design_rules.py:288` expects a malformed margin to raise. FR-022 and RULE-08 ask for a named finding and no
  exception. The ported test checks the finding.

The `weld`, `braze` and `solder` torque paths need an operation, on the route of either joined part, whose kind
equals the path type (FR-020). Route kinds are open semantic ids (`contracts/record/common.tsp:575`), so `weld`
needs no route-kind change.

## R12. The acceptance digest's canonical JSON (ledger item [004])

**Decision** (superseded by bhn-aebo): `record/evidence/digest.py` has no canonical JSON of its own. Its
`acceptance_digest` and `expected_digest` call `fingerprints.digest`, the one canonical JSON helper of record
evidence: sorted keys, no whitespace, UTF-8, and a `ValueError` for NaN and Infinity. The helper doesn't move to
spec 011's RFC 8785 `digest.py`. On every input the old `canonical_sha` accepted, the two gave the same hex, so
no stored digest changed.

History: `record/evidence/digest.py` keeps its `canonical_sha`, which uses sorted keys, no whitespace, UTF-8
and no NaN (`digest.py:33`). It doesn't move to spec 011's RFC 8785 `digest.py`.

**Rationale**: `evidence_sha256` must reproduce the prototype's digest, so that a prototype freeze still verifies
(spec 003, FR-013). RFC 8785 writes floats differently (`1.0` as `1`, `1e-07` as `1e-7`), and it orders keys by
UTF-16 code units instead of code points. So the two digests can differ for one inventory. The acceptance digest
also has a different job from the arguments digest: it binds file bytes for a freeze, while spec 011's digest
identifies a tool call.

**Alternatives**: move to RFC 8785 and accept that prototype digests no longer match. Rejected: FR-013 of spec 003.

## R13. Sealed and staged check results (FR-034 to FR-036)

**Decision**:

- The ledger cites a carried check like any sealed bundle: its sealed path under `.benchhand/sealed/` and its
  manifest's sha256. The reader accepts that path once spec 003's B9 lands.
- A staged result is scratch: `evidence.scratch_path`, never credited. This is plan Q1's recommended answer.
- A carried check's staleness comes only from the record's input fingerprints (`fingerprints.py`), which don't
  include checker code. This is plan Q2's recommended answer.

**Rationale**:

- Staged results: crediting them would let a gate pass on a result whose inputs no seal has fixed (constitution
  V). Spec 003 recommends it (003 plan, M7).
- Checker code: the prototype's staleness has no checker domain (`fingerprints.py:28`, a port of `impact.py`).
  Checker code digests arrive with the provider host in Phase 4 (spec 010, FR-029), so nothing in Phase 2 could
  compare them.

**Alternatives**:

- For Q1, let a gate before the first seal read staged results. The flow would pass gates without a seal. A gate
  would then read results that the seal can still refuse to carry.
- For Q2, a changed checker code digest makes the carried check stale. That can't be built before Phase 4, and it
  makes a checker upgrade invalidate every result.

## R14. The label collision (FR-037)

**Decision**: validate calls spec 003's collision check (`storage/labels.py`, 003 B7) and passes on its
`version.label_collision` finding. It holds no rule of its own. How a collision is resolved is spec 003's question
Q1, which waits on the owner.

## R15. The tool descriptors (FR-028)

**Decision**: in Phase 3 one contract file, `contracts/validation/tools.tsp`, holds the three tools' input and
payload models and their descriptors as `const`s typed by `Tool.Descriptor.ToolDescriptor`. The values come from
the catalogue (`docs/architecture/capabilities.yaml:3493`, `:3639`, `:3653`). The names are the catalogue's (lead,
2026-11-28, 007-Q4).

- `record.validate` takes `Tool.Descriptor.NoArguments` and names `Tool.Descriptor.NoPayload`. Its findings are
  the result, in the envelope's findings.
- `evidence.assess` takes an optional version and returns the existing `Records.EvidenceAssessment` as its payload.
- `evidence.digest` takes an optional version, and returns a new `EvidenceDigest` payload: `evidence_sha256` and
  the inventory it covers.

**Rationale**: spec 005 follows the same form for its tools (005 plan, B11), and spec 011's checklist item 1 asks
for it.

**Alternatives**: a payload for `record.validate` that copies the findings. Rejected: the envelope already carries
the findings, and a copy is a second shape (checklist item 4).

## R16. Tunable limits (ADR-0024)

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md) and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). The "project may raise" column is dropped, because precedence is plain. A key that became a fixed constant or was removed is retired and gives `settings.retired_key`. The table below stays as history.*

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): each limit below is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `record` and `evidence` tables in
  `benchhand.toml`. Its default is unchanged. Its ceiling follows ADR-0024's starting rule, 16 times the default
  and 256 for a nesting depth, unless the table gives another value and its reason. A project's file may lower
  each one, and may raise only the ones the table marks (009 FR-074).

  | Name | Default | Ceiling | Project may raise | Source |
  | --- | --- | --- | --- | --- |
  | `record.max_matrix_bytes` | 4 MiB | 64 MiB | no | FR-041 |
  | `record.max_matrix_rows` | 10,000 | 160,000 | no | FR-041 |
  | `record.max_bom_bytes` | 2 MiB | 32 MiB | no | FR-041 |
  | `record.max_bom_rows` | 5,000 | 80,000 | no | FR-041 |
  | `record.max_document_bytes` | 4 MiB | 64 MiB | no | FR-041 |
  | `record.max_document_depth` | 64 | 256 | no | FR-041 |
  | `evidence.yaml_aliases` | 1,000 | 16,000 | no | FR-041 |
  | `record.max_part_folders` | 5,000 | 80,000 | no | FR-041 |
  | `record.quote_max_chars` | 120 | 1,920 | yes | FR-040 |
  | `evidence.max_files` | 10,000 | 160,000 | no | FR-041 |
  | `evidence.max_hashed_bytes` | 1 GiB | 16 GiB | no | FR-041 |
  | `evidence.job_threshold_packets` | 200 | 3,200 | no | FR-044 |
  | `evidence.job_threshold_bytes` | 256 MiB | 4 GiB | no | FR-044 |

- *Superseded by ADR-0026, cut 8 (007 FR-041): validate and the assessment read text through the fixed 4 MiB text cap and the bounded YAML loader, with no separate BOM byte or row bounds. A `bom.csv` over the cap is refused as a whole. The paragraph below stays as history.*
- **The `bom.csv` bounds** (owner, 2026-12-02, bead `bhn-7cwl`): the BOM is parsed into rows, so it takes a
  byte bound and a row bound, each its own entry. Both are estimates, sized from two real records: the lamp-arm
  record's `bom.csv` is 1,809 bytes and 11 rows, and the test project's is 5,372 bytes and 22 rows. The defaults
  sit about 390 times (bytes) and 227 times (rows) above the larger. 5,000 rows is the part-folder bound's
  number, since the BOM holds one row per part; 2 MiB holds 5,000 rows of about 400 bytes, so the row bound
  binds first on a real BOM. A project may lower each and never raise it.
- *Superseded by ADR-0026, cut 8 (007 FR-041): the YAML depth of 64 and the 1,000 alias expansions are fixed for every caller, and `record.max_document_bytes`, `record.max_document_depth`, `evidence.yaml_aliases` and `record.yaml_aliases` are retired. The paragraph below stays as history.*
- **Shared entries**: the shared YAML reader takes each bound from its caller. `record.max_document_bytes`
  and `record.max_document_depth` are also what spec 005's checks pass. The alias bound is the caller's
  own: validate and the assessment pass `evidence.yaml_aliases` (1,000, FR-041), and spec 005 passes
  `record.yaml_aliases` (100), so each approved value stays (lead review ruling, 2026-11-29). The sealed
  manifest parse and tree walk use spec 003's `storage.*` entries (003 FR-064).
- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values.
