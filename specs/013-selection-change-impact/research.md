<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Selection, change impact and re-checks

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-12-03

Each entry states the decision, the reason and the alternatives considered. All plan decisions were settled on
2026-12-03: D1, D2 and D4 by the lead, and D3 by the owner (plan, Rulings on the plan's decisions).

## R1. Where the code lives

- **Decision**: `benchhand_core.record.selection` and `benchhand_core.record.impact`, beside
  `record.evidence`, and `benchhand_core.recheck` on its own.
- **Rationale**: selection and impact read only the record and spec 007's fingerprints. Putting them in
  `flow/` would make spec 001's package import this spec's code, and the flow only calls the services. The design
  plan's reference map homes the prototype's `cad-recheck` in `benchhand-core/recheck/`
  (`docs/design-plan.md:505`).
- **Alternatives**: `benchhand_core.flow.impact`, after the catalogue's container `flowEngine`. Rejected,
  because the container names the caller, and the module doesn't depend on the engine.

## R2. The selection digest (D4)

- **Decision**: the digest is the sha256 of the canonical JSON of `DIGEST_SCOPE`, the parts of the typed record
  that the assessment reads:
  - the use case, the requirements with their structured acceptance, and the interfaces;
  - the capabilities and materials documents;
  - each part's intent, material and route, and the candidates;
  - the occurrence-to-part bindings the resolver reads for the selection, and the evidence the identity,
    coverage and value rules read (FR-053; added by analyze, C1).

  Colour, `status`, `assessment` and `recommendation` are left out (FR-001), so confirming a choice doesn't change
  the digest. The digest covers what the assessment rules read. The left-out metadata only displays or diagnoses
  the recorded choice, and each layer has its own test (FR-067). The canonical form is spec 007's (D4, lead ruling): `input_digest()` hashes through `digest()` in
  `benchhand_core.record.evidence.fingerprints` (`fingerprints.py:134`), on `main`, and keeps no copy of it.
- **Rationale**: the prototype's tests fix the scope: a colour change keeps a confirmed selection current, and a
  material profile change reopens it (`test_impact.py` class `Selection`). One digest function for the
  selection and the evidence domains keeps the impact comparison's selection side and its `selection` domain in
  step. The scope is written as a list of record paths in one place, and a test asserts that each path in it
  changes the digest and that each excluded field doesn't.
- **Alternatives**: RFC 8785, as `flow/basis.py` uses. It is the better canonical form, but it differs from the
  evidence fingerprints' form, and moving one family alone gives two forms in one comparison.

## R3. The refresh, and how a choice is confirmed again (D3)

- **Decision**: the refresh has two halves. `plan(record)` first compares the digest of the current inputs with
  the recorded one, and runs the assessment only when they differ. It returns one of:
  - `unchanged`: the recorded digest is current; no write;
  - `assessed`: the status is `not_assessed` or `assessed`; the write sets `status: assessed` and a new
    `assessment` with the digest, the method and the date;
  - `reopened`: the status is `confirmed` and the digest differs; no write, and the finding
    `selection.assessment_stale` names the changed inputs (FR-003, FR-005);
  - `absent`: there is no `selection.yaml`; no write, since candidates are authored and a placeholder is never
    written (IR-077).

  `apply(plan)` writes through `record.store` while it holds the project lock (001 FR-061; ADR-0026 replaced the flow lock, "One writer at a
  time"). The engine calls the refresh after the transition's commit is done, so the transition's commit never
  includes it (plan, Refresh cost and the write boundary). The date comes from an injected clock, so the refresh
  tests are deterministic.
- **Confirmation (D3, owner)**: the user confirms in chat, as a design decision before the gate.
  `confirm(decision, reviewed_sha256)` re-runs the assessment under the project lock and refuses when its report
  digest differs from the one the user reviewed, or when the chosen candidate is ineligible (FR-049). Otherwise
  it gives the write of `status: confirmed` with that assessment, its input digest and `assessment.decision`,
  which publishes with the decision in one record transaction, or not at all (FR-051; ADR-0026 replaced the flow commit). The new decision cites the one it
  replaces (ADR-0019 §3). The design-decision tool is task `bhn-qnui` of the typed record operations spec (epic
  `bhn-32ac`), which calls `confirm()` (spec FR-046).
- **Rationale**: clarify Q1 rules out writing the digest alone, and Q5 makes `layout_freeze` require a current
  selection. If the gate itself were the only place to confirm, a stale selection would block the gate that
  confirms it. A design decision before the gate removes the loop and keeps the gate's requirement a plain
  fact. The gate packet still lists the selection as changed since approval, which list item 16 owns.
- **Alternatives**: (b) the requirement accepts an answer that re-approves `variant:chosen`, and the gate's writer
  calls `confirm()` after it. It works, but it puts list item 16's answer shape into a spec 001 requirement.
  Downgrading a stale confirmed choice to `assessed` was rejected: it loses the record of what was confirmed,
  and Q1 says a stale choice is reported, not rewritten.

## R4. The selection assessment

- **Decision**: port the behaviour of the prototype's `selection.py` as rules over the typed record, one module
  per group:
  - hard constraints and requirements (FR-007, FR-009), and result identity (FR-010);
  - proposed candidates (FR-011), optics (FR-012) and coverage (FR-013);
  - value quality (FR-015), bounds and ratios (FR-016), and route families (FR-017).

  The report is the contract `record/selection-assessment`, sorted by decision, candidate and requirement
  (FR-018).
- **Rationale**: the prototype's module is one long file. The rule groups map one to one to the spec's FRs and to
  its test classes, which keeps each function under the ruff limits. The criterion and bound logic reuses
  `record/units.py` and the not-assessed ordering of RULE-34.
- **Alternatives**: one assessor with a rule table. Rejected: the rules read different parts of the record, and
  a table would hide that.

## R5. The occurrence resolver (FR-025, IR-068)

- **Decision**: a thin resolver over spec 006's `Inventory.resolve(ref)` and `Inventory.endpoint(pn, ref)`
  (`record/rules/assembly.py:82` and `:101`). It maps every `@occurrence` reference that selection and impact read
  to its part and occurrence, and gives a named finding for one that doesn't resolve.
- **Rationale**: the inventory already resolves references, and IR-068 asks for one place. The register defers
  IR-068's acceptance to `selection-assessment` (`docs/specs/record-validation.md:173`). This spec's tests cover
  selection and impact; the heat-set check and drawing intent read the same resolver in their own specs.
- **Alternatives**: a resolver in `record.store`. Rejected: it would duplicate the inventory's logic.

## R6. Change impact over spec 007's fingerprints

- **Decision**: `compare(before, after)` composes what `main` has: `subject_fingerprints`, `changed_domains`,
  `stale_obligations`, `evidence_staleness` and `unrecorded_domains` in `record/evidence/fingerprints.py`, and
  the snapshot reader and both geometry readers in `record/evidence/reader.py`. New code covers the carry-forward
  candidates, the selection comparison, additions, and the result contract.
- **The two sides**: a sealed version (`--since-version`), read with `read_snapshot` and `version_geometry` until
  spec 003's snapshot reader replaces them, against the current record with `current_geometry`. The in-process
  form takes two `Record`s, which the refresh and the tests use.
- **Rationale**: FR-019 forbids a second fingerprint set, and spec 007 ported the prototype's. Geometry is the
  digest of each part's `model.py` on both sides, so it is always computed.
- **Alternatives**: comparing against a git ref. Not needed in Phase 2, and it would need a second reader.

## R7. The recheck threshold (D1)

- **Decision**: the proposal is the earliest stage whose table entry names a changed domain, never later than the
  recorded `recheck_from` (FR-026). Spec 001's engine applies it (FR-043). By the lead's ruling on D1, the table
  is a data field on each stage of the new profile revision, `recheck_domains`, which spec 001 adds to
  `FlowStage` and fills from the prototype's table. The legacy `flow.yaml` doesn't change (FR-078). Superseded
  by FR-078 (bead bhn-h0b4.speckit.analyze). History: "a data field on each stage in `flow.yaml`".
- **Rationale**: the stage outputs in `flow.yaml` cover three stages only (ground, specify, layout), so they can't
  give `detail` for an orientation change. The table is part of the stage graph, which constitution IV puts in
  `flow.yaml`. It holds no condition, so ADR-0014's CEL rule doesn't call for a rule list.
- **Alternatives**: a constant in this spec's module, rejected because it puts part of the stage graph outside
  `flow.yaml`.

## R8. The change set for list item 16 (FR-027)

- **Decision**: the change set lists each subject key (a PN, an interface, an operation or a requirement) with
  its changed domains, each new subject as an addition, and each subject only on the earlier side as a removal.
  The keys are `fingerprints.subject_key` values (FR-057). The impact result carries it, and list item 16's
  affected-items rule reads it. This spec doesn't evaluate that rule.
- **Rationale**: clarify Q4, matched by list item 16's own Q4.

## R9. The engineering change after freeze (FR-028)

- **Decision**: after freeze, the affected parts are the changed parts plus every part that a joint, an
  interface or an assembly step links to one of them, closed transitively over the inventory.
- **Rationale**: `record/product`'s `flow.change.affected_parts` holds the list (ADR-0019 §5). The prototype
  gives the rule in prose only, so the dependents are defined here and the tests are new.

## R10. Guideline staleness

- **Decision**: port the 28 cases of `test_guideline_staleness.py` and `test_guideline_material_staleness.py` as
  impact tests, except those `tests/record/evidence/` already guards, such as
  `test_a_changed_guideline_set_makes_the_evidence_stale`. The tasks step lists each case as ported or covered.
- **Rationale**: `docs/testing.md` forbids a second test of the same behaviour.

## R11. The recheck stamp (D2)

- **Decision**: the stamp holds the stage, the gate, the decision id, the version and its manifest digest, a
  manifest of the staged record files, each with its `blob` id and `sha256` (FR-048, FR-079), and spec 007's
  expected-obligation digest (`assess.py:432`). It binds to the
  gate decision and never to a date (RULE-35, IR-087). Verify reads the decision and the profile from the tree
  it judges, the index in staged mode and HEAD in committed mode, and compares the manifest's `blob` values with
  that tree's blob ids (FR-035, FR-079). Superseded by FR-079 (bead bhn-h0b4.speckit.analyze). History: "a
  manifest of the staged record files with its digest (FR-048)" and "compares the stamp's record digest with
  that tree's digest (FR-035)."
- **git**: one snapshot per call, read by object id (FR-060), with the read limits of FR-061, through
  `env.probe.run_probe` as `storage/git.py` does. git missing or failing gives one named finding. Staged capture
  reads HEAD, the index, then HEAD again, and an unborn HEAD has no baseline (FR-073). A committed verify on an
  unborn HEAD refuses with `recheck.no_target` (FR-077). The entry cap holds while
  Git lists (FR-072), and the stamp's assessment reads the pinned blobs (FR-071). Superseded by FR-060 and
  FR-073 (bead bhn-h0b4.speckit.analyze; SEC-001, SEC-003). History: "through `git -C <root>` as
  `record/evidence/path_judge.py:46` does: `git show :<path>` for the index, `git show HEAD:<path>` for HEAD,
  and `git ls-files` for stray files."
- **Place (D2, lead ruling A)**: `.benchhand/recheck.json`, tool state outside the record, with the contract
  `record/recheck-stamp` (spec FR-045). Spec 003 FR-003 makes `.benchhand/` the tool's place for machine data.
  The write takes the project lock (superseded by ADR-0026: it was spec 001's flow lock), goes to a temporary file, and is renamed over `recheck.json` in one step.
  FR-003's list of places doesn't yet name `recheck.json`, and a note on `bhn-zmoz` asks for it.
- **Rationale**: the stamp is written by a tool, and spec 003 FR-001 keeps generated output out of `design/`.
  The prototype's stamp sat in `hw/.cad/`, which ADR-0023 also moves into machine data. Because `.benchhand/`
  is ignored by default (003 FR-027), the stamp isn't in git, so verify binds the stamp to the index or HEAD
  tree by its manifest's blob ids instead of reading the stamp from git (FR-079). Superseded by FR-079 (bead
  bhn-h0b4.speckit.analyze). History: "by its record digest".
- **Alternatives**: `design/recheck.json` (generated output in the record, against 003 FR-001);
  `.benchhand/sealed/` (immutable bundles, and a stamp is replaced at each commit); a git note (not pushed by
  default).

## R12. Tools and payloads

- **Decision**: four descriptors, each a `const` in its input file, as `contracts/env/doctor.tsp` does:
  `selection.assess` (read, sync), `flow.impact` (read, sync), `recheck.stamp` (write, sync) and `recheck.verify`
  (read, sync), all with stage-gate class `none` and phase 3. `recheck.diff` stays dropped, and verify's stale
  finding lists the changed inputs (FR-038).
- **Rationale**: spec 011, FR-001 to FR-010, and the catalogue.

## R13. Limits (ADR-0024)

*Superseded by FR-041 and FR-061 (bead bhn-h0b4.speckit.analyze). Every bound is a fixed constant. No `impact`
table is added, and no 013 key ever shipped, so none is retired. [ADR-0026](../../docs/adr/0026-threat-model.md)
and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md) had already superseded part of
it.* History:

- "The 'project may raise' column is dropped, because precedence is plain. A key that became a fixed constant or
  was removed is retired and gives `settings.retired_key`. The table below stays as history."
- **Decision**: register two limits in an `impact` table: `impact.max_entries`, the longest list in an impact
  result (entries), and `impact.max_changed_inputs`, the longest changed-inputs list in a verify finding
  (entries). Over a limit, the list is cut and the result says how many entries were left out.
- **Rationale**: ADR-0024 §2. The table lands as an additive minor of the config contract, which spec 009 owns.

## R14. Jobs

- **Decision**: every tool is `sync`. The closing test measures the estimates in the plan, and a tool moves to
  `sync-or-job` through spec 004 only if a measurement crosses ADR-0018's 30 s line.

## R15. Flags

- **Decision**: no flag. The services have no edge in Phase 2, and the tools ship with the Phase 3 server, as spec
  001's do.

## R16. Ported oracle cases

| Source in `reference/` | Cases | Block |
| --- | --- | --- |
| `skills/cad-record/tests/test_selection.py` | 37 | B1 (1), B2 (36) |
| `skills/cad-record/tests/test_impact.py` | 61 | B3 (3 of class `Selection`), B4 (most), B5 (1) |
| `skills/cad-record/tests/test_guideline_staleness.py` | 15 | B4, less those covered |
| `skills/cad-record/tests/test_guideline_material_staleness.py` | 13 | B4, less those covered |
| `skills/cad-recheck/tests/test_recheck.py` with `fixtures/verify-project/` | 61 | B6 |

The register entries close with their acceptance tests:

- IR-065, IR-066, IR-067, IR-070 and IR-080 in B2, and IR-068 in B2 and B4;
- IR-077 and IR-083 in B3, with spec 001's end-to-end test;
- IR-087 in B6.

Every case that isn't ported gets its reason in the tasks step (SC-003).
