<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Implementation Plan: Selection, change impact and re-checks

**Branch**: `specs/013-selection-change-impact` | **Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/013-selection-change-impact/spec.md`, item 22 of the owner's list
(phase-2). The owner signed off the clarified spec on 2026-12-03, including dropping `recheck.diff`.

## Summary

The plan builds three read services and two write paths over the record, in this order:

1. **The selection digest and the currency fact.** A pure function gives the digest of the selection inputs,
   and a second one says whether the recorded assessment read them. Spec 001's `SelectionFacts.current` reads
   the second one. This is the piece other specs block on, so it lands first and alone.
2. **The selection assessment**, with the one occurrence resolver that selection and impact share. It ports the
   prototype's 37 selection cases and closes IR-065 to IR-067, IR-070 and IR-080.
3. **The refresh**, which re-runs the assessment at each stage advance and records it with its digest. It
   replaces spec 001's stub hook (bead `bhn-58gb`) and closes IR-077 and IR-083.
4. **Change impact**: the comparison of two record states over spec 007's domain fingerprints, with stale
   evidence, carry-forward candidates and the selection comparison. It also covers guideline staleness.
5. **What a change reopens**: the proposed recheck threshold that spec 001 applies, the change set that list
   item 16 reads, and the engineering change's affected parts after freeze.
6. **The recheck stamp and verify**, bound to the gate decision.
7. **The tool descriptors and their payload contracts**, declared in Phase 2 and bound by the MCP server
   (list item 24) in Phase 3.

Most of the machinery exists on `main`. Spec 007 ported the domain fingerprints, stale obligations, evidence
staleness, guideline digests, the snapshot reader and both geometry readers (`record/evidence/`). Spec 006 ported
the assembly inventory with its occurrence lookup (`record/rules/assembly.py`). Change impact is mostly a
composition over those, and the new code is the selection assessment, the refresh, the impact result and the
recheck stamp. Every plan decision is settled (see [Rulings on the plan's decisions](#rulings-on-the-plans-decisions)).

## Technical Context

**Language/Version**: Python 3.12 and later (`packages/benchhand-core/pyproject.toml`), TypeSpec 1.18.0 for the
contracts (`contracts/package.json`).

**Primary Dependencies**: `benchhand-contracts` (generated pydantic v2 models and the runtime validator), PyYAML,
and `rfc8785` through `middleware.digest`, all already in core. No new dependency. git is read through the
`git -C` subprocess pattern of `record/evidence/path_judge.py` (research R11).

**Storage**: the refresh writes `assessment` and `status` in `manufacturing/selection.yaml` through
`record.store` (FR-004), holding the project lock (`.benchhand/lock`, 003 FR-069; the earlier flow lock `.benchhand/flow/.lock` is superseded by ADR-0026) (see [Refresh cost and the write
boundary](#refresh-cost-and-the-write-boundary)). The recheck stamp is tool state at `.benchhand/recheck.json`,
written under the same project lock, with an atomic write (D2). Nothing goes in
`state.sqlite`, and no cache is added: every result is recomputed from the record (constitution VI).

**Testing**: pytest, with the kinds in `docs/testing.md`:

- service tests in `packages/benchhand-core/tests/record/selection/`, `tests/record/impact/` and
  `tests/recheck/`, each driving the real service over synthetic records on disk;
- the recheck tests run real `git` in a temporary repository, as the prototype's did;
- one flow test, spec 001's `test_end_to_end.py`, with the refresh in place of the stub (SC-001, SC-002);
- contract tests in `tests/` for the new payload contracts' examples.

The prototype cases are ported as behaviour, and research R16 lists them. A case whose behaviour a test on `main`
already guards is cited, not ported again. The prototype's fixtures `reference/skills/cad-record/tests/fixtures/`
(`acceptance.py`, the selection scenarios) and `reference/skills/cad-recheck/tests/fixtures/verify-project/` are
rebuilt as synthetic fixtures under the test folders. `reference/` stays read-only.

**Target Platform**: wherever the core runs. The services are pure Python. The recheck needs `git` on the path,
and reports `recheck.git_unavailable` when it isn't (FR-037).

**Project Type**: library modules in the uv workspace, with new TypeSpec contracts and generated outputs.

**Performance Goals** (no time budgets since 2026-12-20, bhn-92cn8; the work is counted by tests where a test guards it, and the closing phase doc reports the measured times as information):

- the selection digest and the currency fact run no assessment, because the flow reads the fact on every
  activation. They were estimated "under 50 ms on the lamp-arm fixture" (amended 2026-12-20, bhn-92cn8: an
  estimate, not a budget);
- one refresh that runs the assessment. It runs after the transition's commit and only when the selection inputs
  changed, so spec 001's 100 ms transition estimate doesn't include it (see [Refresh cost and the write
  boundary](#refresh-cost-and-the-write-boundary)). It was estimated "under 500 ms" (amended 2026-12-20,
  bhn-92cn8: an estimate, not a budget);
- one impact comparison against a sealed version whose work grows by a fixed number of digests per part, not
  with the square of the parts, and writes the whole assembly once per fingerprint view and not once per part
  (amended 2026-12-20, bhn-i4rs0: counted in digests and assembly writes, no time budget; it was "under 2 s for 50
  parts"). The counts show the work isn't quadratic; they don't decide whether a tool stays `sync`. That is
  ADR-0018's 30 s line, judged on the measured time in the closing phase doc, and FR-040's job path is not needed
  in Phase 2 while that time stays under it.

**Constraints**:

- ruff at zero: `C901` at most 10, `PLR0912` 12, `PLR0915` 50, `PLR0913` 5. The prototype's `selection.py` and
  `impact.py` are long; their logic is split by rule, not ported as is (constitution VIII).
- `just typecheck` with no errors, and `just check` before merge.
- No hand-written shape: every payload is TypeSpec under `contracts/` (ADR-0017).
- Every bound is a fixed constant with one definition (FR-041, FR-061). Superseded by FR-041 (bead
  bhn-h0b4.speckit.analyze; SEC-005; the ADR-0024 amendment of 2026-12-06). History: "Every limit goes through
  spec 009's registry (ADR-0024)."

**Scale/Scope**: a record of up to a few hundred parts and requirements. Five capabilities' worth of behaviour:
about 177 ported cases, 66 FRs and 9 register entries.

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | Four tools as spec 011 descriptors, bound by list item 24 in Phase 3 (FR-039). Descriptions say what each tool does, never when (011 FR-005). No step needs more than tool calls with text results. |
| II. Contracts have one source | Pass | The assessment report, the impact result, the stamp and the tool inputs are new TypeSpec. Changes to 001's contracts are requested from their owner. Spec 009's config contract doesn't change, because every bound is a fixed constant (FR-041). Superseded by FR-041 (bead bhn-h0b4.speckit.analyze). History: "The assessment report, the impact result, the stamp, the tool inputs and the settings table are new TypeSpec. Changes to 001's and 009's contracts are requested from their owners (Contracts, below)." |
| III. Every integration is a provider | Pass | No provider and no kernel. Geometry is the digest of each part's `model.py`, as on `main` (`record/evidence/reader.py:302`). |
| IV. Flow is data, gates guide | Pass | Impact proposes a stage and leaves `flow.stage` and `recheck_from` to spec 001's engine (FR-026, FR-043). The currency fact is a guarded optional fact (FR-044). Whether the domain-to-stage table is flow data or a CEL rule list is D1. |
| V. Results are honest | Pass | A stale selection is never restamped (FR-003). Missing digests read "not compared" (FR-022), and a comparison with an unreadable side is `incomplete` (FR-070). Evidence without metadata is `unrecorded` (FR-020). Malformed input gives one named finding (FR-037). |
| VI. Record is the truth | Pass | Selection and impact are read-only (FR-006, FR-030). The refresh writes only `assessment` and `status`. Nothing is cached. |
| VII. STEP AP242 | Not applicable | No geometry export. |
| VIII. Rewrite to the prototype's behaviour | Pass | No prototype code is ported. The oracle cases are ported as tests (R16). |
| IX. Tests test real behaviour | Pass | Every test drives a service over a record on disk, and the recheck tests run real git. All data is synthetic. |
| X. Public by default | Pass | Findings name subjects by id and project-relative path (spec 008). SPDX headers on new files. |
| Constraints | Pass | No new dependency, ruff limits, pyright, and no flag: the services have no edge until Phase 3 (research R15). |

## Project Structure

### Documentation (this feature)

```text
specs/013-selection-change-impact/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
├── quickstart.md    # Phase 1
└── checklists/requirements.md
```

`contracts/` at the repository root is the only source of shapes (ADR-0017), so this folder has no `contracts/`.

### Source code (repository root)

```text
contracts/
├── record/selection-assessment.tsp   # new: the selection.assess payload (B2)
├── record/change-impact.tsp          # new: the flow.impact payload (B4; no ImpactSettings, FR-041)
├── record/recheck-stamp.tsp          # new: the stamp document at .benchhand/recheck.json (B6; D2)
├── selection/assess.tsp              # new: selection.assess descriptor and input (B7)
├── flow/impact.tsp                   # new, owned here: flow.impact descriptor and input (B7)
└── recheck/{stamp,verify}.tsp        # new: recheck.stamp and recheck.verify (B7)

packages/benchhand-core/src/benchhand_core/
├── record/selection/
│   ├── digest.py       # B1: DIGEST_SCOPE, input_digest(), is_current()
│   ├── assess.py       # B2: the assessment over the typed record
│   ├── rules/          # B2: one module per rule group (constraints, identity, optics, coverage, quality, bounds, families)
│   ├── occurrences.py  # B2: the shared occurrence resolver over 006's Inventory (FR-025)
│   └── refresh.py      # B3: SelectionRefresh, confirm()
├── record/impact/
│   ├── compare.py      # B4: compare(before, after) over 007's fingerprints
│   ├── sides.py        # B4: the two record states: a sealed version, or a record folder
│   └── reopen.py       # B5: recheck threshold, change set, affected parts
└── recheck/
    ├── git.py          # B6: index and HEAD reads
    ├── stamp.py        # B6
    └── verify.py       # B6

packages/benchhand-core/tests/
├── record/selection/   # B1 to B3
├── record/impact/      # B4, B5
└── recheck/            # B6
```

**Structure decision**: selection and impact are pure functions over the record, beside `record/evidence/`,
whose fingerprints they reuse. The recheck has its own module, as the design plan's reference map puts it
(`docs/design-plan.md:505`). The catalogue's container for `change-impact` is `flowEngine`, because the flow calls
it, but its code doesn't depend on the engine (research R1).

## Contracts (TypeSpec under `contracts/`)

Each new contract starts provisional at `0.1.0`, as spec 011's do, and stays at 0.x while benchhand is pre-release
(ADR-0026, cut 13: a break bumps the minor version). Superseded by ADR-0026, cut 13 (bead
bhn-h0b4.speckit.analyze). History: "the earlier plan promoted it to `1.0.0` when list item 24 bound the tools
in Phase 3." The fields are in [data-model.md](data-model.md).

**New** (this spec):

| File | Root | Block |
| --- | --- | --- |
| `contracts/record/selection-assessment.tsp` | `SelectionAssessment`: decisions, candidates, evaluations, missing facts, recommendation, findings, `input_sha256`, `recorded` | B2 |
| `contracts/record/change-impact.tsp` | `ChangeImpact`: changed domains per subject, additions, removals, stale obligations and evidence, carry-forward candidates, selection comparison, proposed recheck threshold, affected parts, `truncated`, and the `incomplete` list and `recheck` window of FR-070. Superseded by FR-041 (bead bhn-h0b4.speckit.analyze). History: "and `ImpactSettings`" | B4, B5 |
| `contracts/record/recheck-stamp.tsp` | `RecheckStamp`: stage, gate, decision, version, the manifest of `{blob, sha256}` entries and the expected digest, the assessment digest (FR-079). Superseded by FR-079 (bead bhn-h0b4.speckit.analyze). History: "the record and expected digests" | B6 |
| `contracts/selection/assess.tsp` | the `selection.assess` descriptor and `SelectionAssessArguments` | B7 |
| `contracts/flow/impact.tsp` | the `flow.impact` descriptor and `FlowImpactArguments`. The file sits in 001's folder, and this spec owns it | B7 |
| `contracts/recheck/stamp.tsp`, `recheck/verify.tsp` | the two descriptors and their arguments; verify's payload is `RecheckVerdict` | B7 |

**Changed, in contracts other specs own** (requested here, made in the owner's contract task):

| File | Change | Owner | Version |
| --- | --- | --- | --- |
| `contracts/flow/activation.tsp` | optional `current: boolean` on `SelectionFacts`, not `Presence`, read through `FactReader.selection_current()`; absent means unavailable, and `layout_freeze` fails closed (FR-074) | spec 001 | minor, 0.5.1 to 0.6.0 |
| a new profile revision of the flow data under `packages/benchhand-core/src/benchhand_core/flow/data/` | `layout_freeze` requires `has(record.selection.current) && record.selection.current` (flow data, not a contract). The pinned legacy profile doesn't change (FR-074; 001 FR-002, FR-075). Superseded by FR-074 (bead bhn-h0b4.speckit.analyze). History: "`packages/benchhand-core/src/benchhand_core/flow/data/flow.yaml` and `hybrid.yaml`" | spec 001 (`bhn-mol-g7o.15`) | flow data |
| `contracts/config/benchhand.tsp` | none. Superseded by FR-041 (bead bhn-h0b4.speckit.analyze). History: the optional `impact` table, `ImpactSettings` | spec 009 | none |
| `contracts/record/decision.tsp` | the transition a gate decision approves, which the stamp binds to (RULE-35, AP-2) | list item 16 | as its plan says |
| `contracts/flow/flow.tsp` | optional `recheck_domains` on `FlowStage`: the dependency domains whose change reopens the stage's checks (D1) | spec 001 | minor, 0.3.1 to 0.4.0 |
| the new profile revision of FR-074 under `packages/benchhand-core/src/benchhand_core/flow/data/` | each stage's `recheck_domains`, ported from the prototype's table (flow data). The shipped legacy `flow.yaml` stays pinned and unchanged (FR-078). Superseded by FR-078 (bead bhn-h0b4.speckit.analyze). History: "`packages/benchhand-core/src/benchhand_core/flow/data/flow.yaml` and `hybrid.yaml`" | spec 001 | flow data |

`record/manufacturing-selection` doesn't change: `assessment.input_sha256` already holds the digest.

**Catalogue edits**, made in B7: `selection.assess` names its new input and payload in place of
`record/manufacturing-selection.schema.json`, and `flow.impact`, `recheck.stamp` and `recheck.verify` name theirs.

## Build order and phases

At the tasks step each block is a label (`b1` to `b7`) on the task beads under the implement step, and `blocks`
edges between those tasks carry the order. A block that waits on another spec links to that spec's epic as
`related` and names the wait in the task, with a stub swap bead where a stub stands in.

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Selection digest and currency fact** (first deliverable) | 2 | nothing: the canonical form is `fingerprints.digest`, on `main` (D4) | none. B1 lands on its own. Spec 001's contract task generates `SelectionFacts.current`, and 001's activation wiring waits on both B1 and that task (task-edge candidates from clarify Q5). |
| **B2. Selection assessment and the occurrence resolver** | 2 | B1; spec 008's finding (on `main`) | none |
| **B3. The refresh and the confirmation** | 2 | B2; `bhn-zu8y` (001 FR-061's lock span covers `manufacturing/selection.yaml`); `bhn-qnui` (the design-decision tool) for `confirm()`'s caller | Standalone, the refresh writes through `record.store` under the project lock. **Swap**: bead `bhn-58gb` replaces 001's stub hook with this service. `confirm()` is tested directly, and its call from the tool is `STUB(bhn-qnui)` until that task lands. |
| **B4. Change impact** | 2 | B1; spec 003's sealed-version reader | The two sides read the legacy version folder through `read_snapshot` (`record/evidence/reader.py:268`). **Swap**: spec 003's snapshot reader, once it lands. |
| **B5. What a change reopens** | 2 | B4; spec 001's `recheck_domains` field (D1) | B5 reads `recheck_domains` from a test flow until spec 001's contract task ships the field. **Swap**: the new profile revision's `recheck_domains` (FR-078); the legacy `flow.yaml` doesn't change. Superseded by FR-078 (bead bhn-h0b4.speckit.analyze). History: "**Swap**: the shipped `flow.yaml`." List item 16's affected-items rule reads the change set; it needs no stub here. |
| **B6. Recheck stamp and verify** | 2 | B4; list item 16's transition field; spec 003 listing `recheck.json` in FR-003 (requested on `bhn-zmoz`) | Until the transition field lands, the stamp binds to the gate decision's id, gate and stage, which already identify the transition. **Swap**: add the transition when AP-2 lands. |
| **B7. Tool descriptors and payload contracts** | 2, bound in 3 | B2, B4, B6; spec 011's descriptor contract (on `main`) | The MCP server (list item 24) registers them in Phase 3. |

What each block holds:

- **B1**:
  - `DIGEST_SCOPE`, the list of record inputs a selection reads, and `input_digest()` over it (FR-001;
    research R2). It hashes through spec 007's `fingerprints.digest` (D4);
  - `is_current()`, which gives true, false or absent (FR-044), and the finding `selection.assessment_stale`
    (FR-005);
  - ported: the digest cases of `test_impact.py` class `Selection`, and
    `test_selection.py::a_recorded_assessment_goes_stale_when_its_inputs_change`.
- **B2**:
  - the typed-record reader (FR-014) and the shared occurrence resolver over 006's `Inventory.resolve` and
    `endpoint` (FR-025);
  - the rules of FR-007 to FR-017, one module per group;
  - the deterministic report (FR-018);
  - the payload contract `record/selection-assessment`;
  - ported: the other 36 cases of `test_selection.py`, and the acceptance tests of IR-065, IR-066, IR-067, IR-070
    and IR-080.
- **B3**:
  - `SelectionRefresh.plan(record)` gives the new `assessment` and `status`, or nothing. `apply` writes it
    through `record.store`;
  - a confirmed choice whose inputs changed gives `reopened` and no write (FR-002 to FR-004);
  - `confirm(decision, reviewed_sha256)`, which validates a confirmation made in chat as a design decision (D3;
    spec FR-046, FR-049 to FR-051). A matching digest confirms only a `final` candidate whose decision's
    recommendation isn't conditional (FR-068). A changed input gives `selection.confirm_stale`,
    and an ineligible chosen candidate or a conditional recommendation gives `selection.confirm_ineligible`.
    Superseded by FR-068 (bead bhn-h0b4.speckit.analyze). History: "A matching digest confirms." It validates under the project lock
    (passed down when 001's boundary already holds it) and gives the selection write. The decision and that write publish
    in one record transaction of 001's write boundary (001 FR-061; superseded by ADR-0026: the flow lock and the flow commit).
    Tests: a refusal leaves neither the decision nor the selection write behind; `report_sha256` from
    `selection.assess` equals the one `confirm()` recomputes (FR-050);
  - ported: `test_impact.py` `a_changed_selection_input_reopens_the_confirmed_choice`,
    `a_colour_change_keeps_a_confirmed_selection_current` and `confirming_the_choice_is_no_selection_input`.
- **B4**:
  - `compare(before, after)` over `fingerprints.subject_fingerprints`, `changed_domains`, `stale_obligations`
    and `evidence_staleness`;
  - the carry-forward candidates, the selection comparison and the two sides;
  - the payload contract `record/change-impact` (FR-019 to FR-024, FR-029 to FR-031, FR-056);
  - the constant `IMPACT_MAX_ENTRIES` in `record/impact/limits.py` (FR-041, FR-061). Superseded by FR-041 (bead
    bhn-h0b4.speckit.analyze). History: "with `ImpactSettings`, and its limits registered";
  - ported: the 61 cases of `test_impact.py`, less those B3 and B5 own. Also the 28 guideline cases, less those
    `tests/record/evidence/` already guards (research R10).
- **B5**: the proposed recheck threshold (FR-026, FR-043, FR-058), the change set with additions and removals
  (FR-027, FR-057), the `recheck` window of an incomplete comparison (FR-070), and the affected parts after
  freeze (FR-028). Ported: `a_reopened_stage_never_raises_the_recheck_threshold`. New tests for the change set
  and the affected parts, which the prototype lacks, include a removed subject: it is listed under
  `removals`, counts toward `status`, and reopens each stage whose `recheck_domains` names a domain the earlier
  side recorded for it. Superseded by FR-057 (bead bhn-h0b4.speckit.analyze). History: "the change set with
  additions (FR-027)" and "new tests for the change set and the affected parts, which the prototype lacks."
  An unreadable selection side, earlier or current, opens a window over every stage whose gate reads the
  selection, with one test per side (FR-076).
- **B6**: `git.py` reads a file from the index or from HEAD. `stamp()` and `verify(mode)` follow FR-032 to
  FR-038, FR-045 to FR-048 and FR-052. Verify's stale finding carries the changed-inputs list. The 61 cases of
  `test_recheck.py` are ported with the `verify-project` fixture rebuilt. The IR-087 acceptance test is ported
  too. New tests:
  - two successive stamps, where the second replaces the first and verify reads the second (FR-045);
  - a stamp refused with `recheck.decision_not_staged` before the decision and the advance are staged, and a
    stamp at 23:59 that verifies at 00:01 against the unchanged staged tree (FR-047);
  - an added, an edited and a deleted record file, each listed by verify (FR-048), and a list over the bound
    cut in path order with the omitted count (FR-052);
  - the manifest bound is the constant `RECHECK_MAX_MANIFEST_ENTRIES` in `recheck/limits.py`, with the read
    limits of FR-061. Superseded by FR-061 (bead bhn-h0b4.speckit.analyze; SEC-003, SEC-005). History: "the manifest bound is read from the
    limit registry, marked `STUB(bhn-ektj)` until the registry has it."
  - `recheck/git.py` reads one snapshot by object id (FR-060). Staged capture reads HEAD, the index, then HEAD
    again, and refuses a moved HEAD with `recheck.snapshot_moved`. In staged mode an unborn HEAD has no
    baseline. In committed mode an unborn HEAD refuses with `recheck.no_target` and no verdict, and a first
    commit has no baseline (FR-077). Superseded by FR-077 (bead bhn-h0b4.speckit.analyze). History: "an unborn
    HEAD has no baseline (FR-073)." The
    entry cap holds while Git lists, and a size-0 blob isn't read (FR-072). The stamp's assessment reads the
    pinned snapshot's blobs, never the working tree (FR-071). Verify judges the raise against the baseline
    commit (FR-063). Superseded by FR-071, FR-072 and FR-073 (bead bhn-h0b4.speckit.analyze). History: "and
    checks the listed sizes before any read (FR-061). The stamp refuses unstaged record edits and checks the
    snapshot again after the assessment (FR-062)."
  - each manifest entry holds the `blob` id Git reports and the file's `sha256`, and verify compares `blob`
    values only. Tests run in a SHA-1 repository, and in a SHA-256 repository when the installed Git supports
    it (FR-079).
- **B7**: the four descriptors as `const`s, with their arguments and payloads. It also makes the catalogue edits,
  and adds a contract test that each example validates.
- **Closing**: spec 001's end-to-end test runs with the refresh (SC-001, SC-002); the record-copy run of the
  phase gate measures the performance estimates above.

**Later phases, done by other specs over this one**:

- **Phase 3, list item 24** registers the four tools from `registry.json`, gated on the compatible contract version and not on `1.0.0` (ADR-0026, cut 13; the earlier promotion to `1.0.0` is superseded).
- **Phase 3, the typed record operations spec (epic `bhn-32ac`)** owns the design-decision tool, task
  `bhn-qnui`, which calls `confirm()` (D3).
- **Phase 4, release packaging** reads the carry-forward candidates and an approved disposition (IR-053).

## Cross-spec interfaces

| With | Interface | Direction |
| --- | --- | --- |
| Spec 001 | `FactReader.selection_current()` gives `SelectionFacts.current`; `layout_freeze` requires it in a new profile revision (FR-074) | 013 produces, 001 owns the field and the requirement |
| Spec 001 | `SelectionRefresh.plan()` and `apply()`, which the engine calls after the transition's record transaction is done, under the project lock | 001 calls 013 |
| Spec 001 | each stage's `recheck_domains` in the new profile revision (D1, FR-078). Superseded by FR-078 (bead bhn-h0b4.speckit.analyze). History: "in `flow.yaml`" | 013 reads 001 |
| Spec 001 | `ChangeImpact.proposed_recheck_from`, which the engine applies at the next transition, lowering only, with a decision record | 001 reads 013 |
| List item 16 | the change set, with each changed subject's domains, the additions and the removals (FR-057), and the `incomplete` list of FR-070. Superseded by FR-057 (bead bhn-h0b4.speckit.analyze). History: "the change set, with each changed subject's domains and the additions" | 16 reads 013 |
| List item 16 | the transition on a gate decision, which the stamp binds to | 013 reads 16 |
| Spec 003 | the sealed-version reader, `--since-version`, `.benchhand/` as tool-owned (003 FR-003), and `recheck.json` added to its list (requested) | 013 reads 003 |
| Spec 006 | `Inventory.resolve` and `endpoint` | 013 reads 006 |
| Spec 007 | the domain fingerprints and their `digest` helper, the snapshot reader, and the evidence assessment the stamp binds, which reads a pinned blob source rather than `root: Path` (FR-071; bead `bhn-mol-opew.5`). Superseded by analyze r2 (bead bhn-h0b4.speckit.analyze). History: "(FR-071; requested)" | 013 reads 007 |
| Spec 008 | the finding and the envelope | 013 uses 008 |
| Spec 009 | none: the bounds are this spec's constants (FR-041). Superseded by FR-041 (bead bhn-h0b4.speckit.analyze). History: "the limit registry and the `impact` table" | none |
| Spec 011 | the descriptor contract and the chain | 013 declares |

## Refresh cost and the write boundary

The refresh stays out of the transition path. Spec 001 estimates one transition at about 100 ms, and running the
assessment was estimated at about 500 ms (an estimate, not a budget since 2026-12-20, bhn-92cn8), so the assessment doesn't run inside it. Nothing in the sources requires
the digest to be written inside the transition's commit, so the plan keeps the two apart:

- **Currency on read.** The flow never reads the recorded status to decide whether the selection is current. It
  reads `SelectionFacts.current`, which B1 computes on read by comparing the recorded digest with the digest of
  the current inputs (FR-044). That comparison hashes the selection inputs and runs no assessment, so it fits
  inside the transition (it was estimated under 50 ms; no time budget since 2026-12-20, bhn-92cn8). No cache is
  kept: the digest is the currency check.
- **The refresh runs after the commit.** At each stage advance, spec 001's engine calls the refresh once the
  transition's commit is done (001 FR-061, Completion). `plan()` first compares digests. When they match, the
  common case, it writes nothing and runs no assessment. Only when the inputs changed does it run the assessment
  and write the new `assessment` and `status`. The transition's own commit, and its 100 ms estimate, never
  include that work.
- **Measured, not assumed.** Both figures are estimates, and no budgets since 2026-12-20 (bhn-92cn8). The closing test measures the transition with and
  without a changed selection, and the phase doc reports them. If the refresh after a change crosses the host's
  synchronous budget, the plan returns to the owner. It doesn't turn the refresh into a job on its own.
- **Inside the lock span.** The refresh writes only while it holds the project lock (`.benchhand/lock`; superseded by ADR-0026: it was 001's advisory flock on
  `.benchhand/flow/.lock`). It takes the lock for its own read-check-write, from reading `selection.yaml` through
  the write, as 001 FR-061 ("One writer at a time") requires of in-process record tools that write a flow file.
  It never writes while it doesn't hold the lock, and it never writes into another call's commit. FR-061 lists
  `product.yaml`, `policy.yaml` and `decisions/` as the files those tools write. The plan asks spec 001 to add
  `manufacturing/selection.yaml` to that list at its tasks step, as a cross-spec note.

## Constitution Check (after design)

No result changes. Two points were checked again:

- **IV.** The domain-to-stage table is flow data in the new profile revision, each stage's `recheck_domains`
  (D1, FR-078), and holds no condition, so ADR-0014's CEL rule doesn't apply to it. Superseded by FR-078 (bead
  bhn-h0b4.speckit.analyze). History: "flow data in `flow.yaml`".
- **VI.** The refresh writes the record after a stage advance, under the project lock. Its write holds only the
  `assessment` and `status` it computed from the record. It never creates `selection.yaml`.

## Rulings on the plan's decisions

All four were settled on 2026-12-03: D1, D2 and D4 by the lead, and D3 by the owner.

- **D1, the domain-to-stage table: a data field per stage in the flow data.** Spec 001 adds the optional
  `recheck_domains` to `FlowStage` and fills it in the new profile revision, and the legacy `flow.yaml` doesn't
  change (Contracts, above; FR-078). Superseded by FR-078 (bead bhn-h0b4.speckit.analyze). History: "a data
  field per stage in `flow.yaml`" and "fills it in the shipped flows". There is no new
  rule-list kind, so neither spec 002 nor spec 001 adds one.
- **D2, the recheck stamp's place: `.benchhand/recheck.json`, tool state outside the record** (lead ruling A).
  - Spec 003 FR-003 makes `.benchhand/` the tool's: "benchhand MUST write machine data only under
    `.benchhand/`" (`specs/003-project-storage/spec.md:349`). FR-003 lists the places explicitly, and
    `recheck.json` isn't among them. A second cross-epic note on `bhn-zmoz` asks for a `docs(spec):` addition,
    and replaces the earlier `design/` request.
  - The stamp is written under the project lock (`.benchhand/lock`, 001 FR-061; superseded by ADR-0026: it was 001's advisory flock on `.benchhand/flow/.lock`). A new stamp
    goes to a temporary file and is renamed over `recheck.json` in one step (spec FR-045; review round 1).
  - Spec 003 FR-027 ignores everything under `.benchhand/` by default, so the stamp isn't in git. Verify reads
    the decision and the profile from the index or HEAD, and compares the stamp manifest's `blob` values with
    the blob ids of that same tree (spec FR-035, FR-079). Superseded by FR-079 (bead bhn-h0b4.speckit.analyze).
    History: "compares the stamp's `record_sha256` with the digest of that same tree". A fresh clone has no stamp, so verify there reports a missing stamp
    at or after the threshold, which is the honest result. The prototype's tracked stamp isn't kept. The
    `bhn-zmoz` note asks spec 003 whether FR-027 should leave it ignored.
- **D3, re-confirming a reopened selection: in chat, as a design decision before the gate** (owner, Inbox
  msg_01M8XRHT2A8SRRCYAV9NHSZ6HY; the plan's recommendation).
  - The user confirms in chat. The design-decision tool, task `bhn-qnui` under epic `bhn-32ac` (the typed record
    operations spec), passes the reviewed digest to this spec's `confirm()`. `confirm()` validates it under
    the project lock before anything is written. The decision and the selection write then publish together
    through 001's write boundary, or neither does (spec FR-051). A cross-epic note on `bhn-qnui` asks for this.
  - Once confirmed, `SelectionFacts.current` is true, so `layout_freeze` isn't blocked by the selection. The gate
    packet still lists the change, which list item 16 owns.
  - B3's `confirm()` blocks on `bhn-qnui`. Until it lands, B3's tests call `confirm()` directly, and the call
    site in the tool is marked `STUB(bhn-qnui)`. The edge is filed at the tasks step.
- **D4, the digest's canonical form: spec 007's fingerprint form, through one shared helper.** The helper is
  `digest()` in `benchhand_core.record.evidence.fingerprints` (`record/evidence/fingerprints.py:134`), on
  `main`: sorted keys, no whitespace, UTF-8. B1 calls only `fingerprints.digest` and keeps no copy, so B1 blocks
  on nothing. The near copy `canonical_sha` in `record/evidence/digest.py` is merged into it by bead `bhn-aebo`,
  under spec 007's implement step and related to this spec. B1 doesn't wait on that merge.

The lead also filed `bhn-zu8y`, "FR-061 lock span covers manufacturing/selection.yaml (013 refresh)", under spec
001's implement step. B3 blocks on it, because the refresh writes `selection.yaml` under the project lock. The edge
is filed at the tasks step.

## Review round 1

The reviewer's P1 findings became FR-045 (amended) and FR-047 to FR-049. The lead ruled the open points:
`confirm()` fails closed on an ineligible candidate, and the manifest bound is a fixed constant (FR-061).
Superseded by FR-061 (bead bhn-h0b4.speckit.analyze). History: "the manifest bound is a limit-registry entry
under ADR-0024, `STUB(bhn-ektj)` until the registry has it." P2-6, a `docs/specs/` page for this spec, is
deferred to the lead's follow-up bead for Spec Kit specs, with no checker change.

## Extension hooks

`.specify/extensions.yml` registers one `after_plan` hook, `speckit.agent-context.update`, which is optional and
was not run.

## Complexity Tracking

None. No principle is violated.
