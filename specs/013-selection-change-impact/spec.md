<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: Selection, change impact and re-checks

**Feature Branch**: `specs/013-selection-change-impact`

**Created**: 2026-12-03

**Status**: Draft

**Input**: User description: "Platform spec 22 of the owner's list (phase-2), Selection, change impact and
re-checks. It covers the `selection-assessment`, `change-impact` and `design-recheck` capabilities and their
tools `selection.assess`, `flow.impact`, `recheck.stamp` and `recheck.verify`."

A design record changes all the time. Three questions follow each change, and this spec answers them:

- **Is the material, process and architecture choice still sound?** The selection assessment compares each
  part's candidates against the use case and the requirements, and says which may be the final choice. Its
  digest says whether a recorded assessment read the current inputs.
- **What does the change affect?** Change impact compares two states of the record over its dependency domains.
  It says which subjects changed in which domain, which obligations and evidence went stale, which evidence is
  only a carry-forward candidate, whether the selection inputs changed, and which earlier checks must run again.
- **Was the staged design rechecked before it was committed?** A recheck stamp binds the evidence of a staged
  record to the gate transition it was checked at, and verify refuses a commit whose stamp is missing or stale.

In the prototype the agent wrote the selection digest by hand, and a new project needed a placeholder digest
before its first valid run (IR-077, IR-083). Selection matched results on too little identity and counted a
rejected alternative's evidence (IR-065, IR-070). Recheck stamps compared dates (IR-087).

Actors:

- **The user** chooses the material and process, and approves gates.
- **The agent** calls the assessment, impact and recheck services, and follows their findings.
- **The flow engine** (spec 001) calls the selection digest refresh at each stage advance.

## Clarifications

### Session 2026-12-03

- Q: What does the selection digest refresh do at a stage advance? → A: It re-runs the assessment on the
  current record and records the result with the digest it read. A confirmed choice whose inputs changed is
  reported reopened and is never restamped. (FR-002, FR-003)
- Q: Does this spec deliver `design-recheck` (stamp and verify) in Phase 2? → A: Yes. The services land in
  Phase 2 and the tools bind in Phase 3, and this spec resolves the open question `no-phase` for recheck.
  Installing a git hook stays out of scope. (US6, FR-032 to FR-038)
- Q: Who writes the lowered `recheck_from` that impact proposes? → A: Spec 001's flow engine applies the
  proposal at the next transition, lowering only, with a decision record. Impact only proposes. (FR-026,
  FR-043)
- Q: Where is the line between this spec and the approvals spec (list item 16) for the approved items a change
  affects? → A: This spec gives the change set: the changed subjects and domains, and the additions. The
  approvals spec owns the CEL affected-items rule, the item fingerprints and `changed_since_approval`. (FR-027)
- Q: Should the flow read a selection-currency fact before `layout_freeze`? → A: Yes. An optional `current`
  fact on `SelectionFacts`, guarded with `has()` per spec 001 FR-060, which `layout_freeze` requires. Spec 001
  owns the contract change, and this spec produces the fact. (FR-044)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The flow refreshes the selection digest itself (Priority: P1)

The flow engine advances a stage and calls this spec's refresh service. The service assesses the selection on
the current record and records the assessment with the digest of the inputs it read. A new project needs no
placeholder digest, and nobody edits the selection record by hand.

**Why this priority**: Spec 001 runs on a stub hook until this lands (bead `bhn-58gb`, lead 001-Q6). IR-077 and
IR-083 close only with it.

**Independent Test**: Take an empty synthetic project from `intent` to `layout` through the flow services, with
no placeholder selection record or digest. After each advance, the recorded digest equals the digest of the
current selection inputs.

**Acceptance Scenarios**:

1. **Given** a new project with no assessment recorded, **When** the flow advances, **Then** the refresh records
   an assessment whose digest matches the current inputs, and no placeholder is written or read. The project's
   `selection.yaml` holds the candidates the agent authored; with no `selection.yaml` the refresh writes nothing
   (FR-055).
2. **Given** a recorded assessment, **When** only a part's colour changes and the flow advances, **Then** the
   recorded digest is unchanged, because colour is not a selection input.
3. **Given** a confirmed choice whose inputs changed, **When** the flow advances, **Then** the refresh does not
   record the confirmation as current. The choice is reported reopened, and the next human gate confirms it after
   a fresh assessment that the user reviews (FR-069).
4. **Given** a record that fails its schema, **When** the refresh runs, **Then** it gives a named finding, writes
   nothing, and the advance gets the finding. The advance stays committed (FR-055). The currency fact is absent,
   because the digest can't be computed, and `layout_freeze` fails closed (FR-069).
5. **Given** a recorded assessment whose digest differs from the current one, **When** the flow reaches
   `layout_freeze`, **Then** the selection-currency fact is false and the gate does not pass.

---

### User Story 2 - The agent gets an honest selection report (Priority: P1)

The agent asks for the selection assessment. For each decision it gets the candidates, each requirement's result
per candidate (pass, fail, unknown or not applicable), the missing use-case facts that could change the choice,
and the recommendation. A candidate is final only when every mandatory requirement passes on evidence that fits
the candidate's full identity.

**Why this priority**: The concept gate reads the selection, and six register entries are false passes or
crashes in it.

**Independent Test**: Port the prototype's selection cases (`reference/skills/cad-record/tests/test_selection.py`,
37 cases) and the register acceptance tests of IR-065, IR-066, IR-067, IR-070 and IR-080, and run them against the
service on synthetic records.

**Acceptance Scenarios**:

1. **Given** an unassessed use case, **When** the selection is assessed, **Then** the recommendation is
   conditional, and each missing fact that could change the choice or safety names its question.
2. **Given** two shops with the same operation and alloy, **When** one shop's approval is offered for the other,
   **Then** it is refused (IR-065).
3. **Given** a requirement covered only by a rejected alternative, **When** coverage is assessed, **Then** the
   requirement is open (IR-070).
4. **Given** a proposed candidate with no part record yet, **When** it is assessed, **Then** it is judged on its
   own declared evidence and not reported missing (IR-066).
5. **Given** a printed translucent diffuser and a printed see-through window, **When** they are assessed, **Then**
   the diffuser has no `see_through` result, and the window's `see_through` result is not assessed: neither
   candidate is eliminated or held back for it, and the window's reason says the user verifies transparency
   (IR-067, FR-012). Superseded by the owner's decision of 2026-12-20 (bead bhn-h0b4.speckit.implement.3). History:
   "the diffuser stays a candidate and the window does not."
6. **Given** a list-valued primary role, **When** the selection is assessed, **Then** it gives a schema finding
   and no crash (IR-080).
7. **Given** any input, **When** the selection is assessed, **Then** the record on disk is byte-identical
   afterwards.

---

### User Story 3 - The agent gets what a change affects (Priority: P1)

The agent changes the record and asks what the change affects, against a sealed version or against an earlier
state. It gets the changed domains of each subject, the stale obligations and evidence with the domains that
made them stale, the evidence that is only a carry-forward candidate, and whether the selection inputs changed.
Nothing is written to the record.

**Why this priority**: Scoped reapproval (ADR-0019), the recheck threshold and Phase 4 release (IR-053) read
this result.

**Independent Test**: Port the prototype's impact cases (`reference/skills/cad-record/tests/test_impact.py`,
61 cases): sealed grade, route and orientation variants of a synthetic record make exactly the dependent
obligations and evidence stale.

**Acceptance Scenarios**:

1. **Given** a grade change, **When** impact is computed, **Then** the engineering, fit, support and test
   obligations of that part are stale and its geometry read-back is not.
2. **Given** a colour change, **When** impact is computed, **Then** only a check family that declares
   `appearance` goes stale.
3. **Given** evidence whose inputs did not change, **When** impact is computed, **Then** it is listed as a
   carry-forward candidate, with a note that it is a candidate only. Evidence with no dependency metadata is
   stale as `unrecorded`.
4. **Given** no change, **When** impact is computed, **Then** the result's status is `unchanged` (FR-057).
5. **Given** a materials change since a built version, **When** impact is computed against that version,
   **Then** it reports the material domain, the stale creep obligation and a changed selection. It writes
   nothing to the record.

---

### User Story 4 - A change reopens the right checks and approvals, not the stage (Priority: P2)

After a change, the impact result says from which stage the checks must run again, and gives the change set
that the approvals spec reads to find the approved items it touched. The stage stays where it is. After design
freeze, it names the affected parts and their dependents for the engineering change.

**Why this priority**: ADR-0019 depends on it, but the approvals spec owns the approval state, so this story
delivers the inputs and the proposed recheck threshold, which spec 001's flow engine applies.

**Independent Test**: A change to one of two approved interfaces gives a change set that names only that
interface. An orientation change at `analysis` proposes a recheck from `detail`, and never proposes a later
recheck threshold than the recorded one.

**Acceptance Scenarios**:

1. **Given** a record at `analysis` with `recheck_from: layout`, **When** an orientation changes, **Then** the
   proposed recheck threshold stays `layout` and `flow.stage` is not proposed to move.
2. **Given** a use-case purpose change, **When** impact is computed, **Then** the proposed recheck threshold is
   `intent`, and `flow.stage` is not proposed to move.
3. **Given** a frozen design, **When** a part changes, **Then** impact names that part and every part that
   depends on it as the engineering change's affected parts.
4. **Given** a new part, **When** impact is computed, **Then** it is an addition and no earlier stage's
   approval is reported reopened.

---

### User Story 5 - A changed guideline set stales only the parts it applies to (Priority: P2)

A project or shipped guideline set changes. Only the parts whose capability profile and material the set applies
to get a changed `source` fingerprint, and no other domain changes.

**Why this priority**: A guideline edit is frequent, and staling every part hides the parts that matter.

**Independent Test**: Port `test_guideline_staleness.py` (15 cases) and `test_guideline_material_staleness.py`
(13 cases) as impact cases.

**Acceptance Scenarios**:

1. **Given** a set scoped to material A, **When** it is edited, **Then** a part of A goes stale and a part of B
   stays fresh.
2. **Given** a part with no material, or a material missing from the record, **When** any set of its profile
   changes, **Then** it goes stale.
3. **Given** a set that cannot apply, **When** it is edited, **Then** no fingerprint changes.

---

### User Story 6 - A commit of design changes carries a current recheck stamp (Priority: P3)

Before the user commits design changes past the recheck threshold, the agent stamps the staged record. The stamp
binds the evidence packet of that record to the gate transition the stage was approved by. Verify refuses a
missing, stale or malformed stamp with one named finding, and a stale stamp's finding lists what changed since
the stamp.

**Why this priority**: It guards the commit history, not the flow. It ships in Phase 2 (clarified
2026-12-03), with its tools bound in Phase 3.

**Independent Test**: Port `reference/skills/cad-recheck/tests/test_recheck.py` (61 cases) and its
`verify-project` fixture, with the IR-087 acceptance test.

**Acceptance Scenarios**:

1. **Given** the approving gate decision and the stage advance are staged at 23:59, and a stamp is made then,
   **When** the stamp is verified at 00:01 against the unchanged staged tree, **Then** it passes, because it binds
   to the transition and not to a date (RULE-35, IR-087, FR-047).
2. **Given** a malformed stamp or gate input, **When** verify runs, **Then** it gives one named finding in an
   `error` envelope (FR-037, FR-064).
3. **Given** an edit of a staged record input after the stamp, **When** verify runs, **Then** the stamp is stale.
4. **Given** a packet with a due unknown check or a partial changed-only check, **When** a stamp is requested,
   **Then** it is refused.
5. **Given** a stamp below `recheck_from`, or two stages behind `flow.stage`, **When** verify runs, **Then** it is
   refused.

### Edge Cases

- The record fails its schema or has an unsupported record version: each service gives a named finding, writes
  nothing, and never crashes (RULE-08).
- An occurrence reference names a part by occurrence: selection and impact resolve it to its part through one
  resolver and keep its requirement and fingerprint (IR-068).
- A part loses its last explicit occurrence, or an occurrence moves without a new operation: the purchase-mounting
  evidence of that part goes stale, and an unrelated part keeps its fingerprint.
- The evidence ledger changes: it is never a dependency of any fingerprint.
- Neither side of an impact comparison has a selection record: the selection is reported not compared, never
  unchanged (FR-022).
- A project guideline file is refused: the loaded record carries it as a problem, and the set list stays
  as loaded. Impact reports the comparison `incomplete` (FR-070).
- A recheck folder below the repository root: stamp and verify find the project's record folder and refuse a
  raised threshold there.

## Requirements *(mandatory)*

### Functional Requirements

**Selection digest and refresh (US1)**

- **FR-001**: The selection digest MUST be the SHA-256 of the canonical form of the record inputs the selection
  reads. A part's colour and the confirmation of the choice MUST NOT be selection inputs, and a material profile
  MUST be one. (Source: `test_impact.py` class `Selection`; contract `record/manufacturing-selection`,
  `assessment.input_sha256`.)
- **FR-002**: A refresh service MUST re-run the selection assessment on the current record. It MUST record the
  result with the digest of the inputs it read, so that no placeholder digest or record is ever needed. It MUST
  NOT write the current digest without re-running the assessment. (Source: IR-077, IR-083; spec 001 FR-051;
  owner, 2026-12-03, Q1.)
- **FR-003**: The refresh MUST NOT record a confirmed choice as current when its inputs changed since the
  confirmation, and MUST NOT restamp it. It MUST report the choice reopened, for the next human gate to confirm.
  (Source: `test_impact.py` `a_changed_selection_input_reopens_the_confirmed_choice`; ADR-0019 §2 and §3;
  constitution V; owner, 2026-12-03, Q1.)
- **FR-004**: The refresh MUST be callable by the flow engine at each stage advance through a service
  interface that spec 001's end-to-end test calls in place of its stub (bead `bhn-58gb`). It MUST write through
  the record store and nothing else. (Source: lead 001-Q6; spec 001 FR-051.)
- **FR-005**: A recorded assessment whose digest differs from the current one MUST give
  `selection.assessment_stale`, severity error. Superseded by analyze (bead bhn-h0b4.speckit.analyze): spec 008's
  finding has the severities error, warning and info only, and FR-065 lists each code's severity. History:
  "severity major". (Source: `test_selection.py`
  `a_recorded_assessment_goes_stale_when_its_inputs_change`.)

**Selection assessment (US2)**

- **FR-006**: The selection assessment MUST be read-only: the record MUST be byte-identical after it. (Source:
  `test_selection.py` `the_report_is_read_only`; constitution VI.)
- **FR-007**: For each decision, the assessment MUST give every candidate's result per hard constraint and
  requirement as pass, fail, unknown or not applicable, with the reason for each unknown. Candidates for
  different parts MUST be separate decisions. (Source: `test_selection.py`; constitution V.)
- **FR-008**: An unassessed or incomplete use case MUST allow only a conditional recommendation, and each
  missing fact that could change the choice or safety MUST name its question. (Source: `test_selection.py`
  `an_unassessed_use_case_allows_only_a_conditional_report`.)
- **FR-009**: A candidate MUST be a final primary only when no mandatory requirement fails or is unknown. A score
  MUST NOT compensate a mandatory failure, and a conditional candidate MUST NOT be a final primary. A recorded
  final choice of an eliminated candidate MUST block. (Source: `test_selection.py`; RULE-34.)
- **FR-010**: A result or approval MUST match a candidate on its full identity: provider, operation,
  capability, thickness, dimension state and test conditions. An unknown stock coating MUST stay unknown.
  (Source: IR-065.)
- **FR-011**: A proposed candidate with no part record MUST be judged on its own declared evidence. (Source:
  IR-066.)
- **FR-012**: The assessment MUST NOT pass or fail a see-through part on its optics. There is no transparency
  threshold in 0.3.0, and no route, additive (3D-printed) or other, is ruled out for it: the user verifies
  transparency. A part declared transparent MUST get a `see_through` result on every route that is `unknown`, never
  a pass, and not mandatory, so it neither eliminates the candidate nor keeps it conditional. Its reason MUST say
  that see-through is not assessed and the user verifies transparency, and recommend checking the supplier's light
  transmission and haze data or picking a clear grade such as PMMA or PC. A translucent part MUST get no
  `see_through` result. A part that names an optical function and states no transparency MUST stay an unknown that
  keeps the candidate conditional. The purchase constraint of a proposed part MUST NOT ask for an optical grade.
  (Source: owner decision of 2026-12-20, bead bhn-h0b4.speckit.implement.3; IR-067; contract `record/part`,
  transparency.) Superseded by that decision. History: "Only a see-through optical requirement MUST rule out an
  additive route; a translucent one MUST NOT," and a transparent part was passed only on a purchased part or
  identified stock whose sourced light transmission was at least 80 % and haze at most 10 %
  (STUB(bhn-bo0sr-opt)).
- **FR-013**: Coverage MUST count only the chosen alternative's evidence. (Source: IR-070.)
- **FR-014**: The assessment MUST read the typed, validated record, and a value of the wrong shape MUST be a
  schema finding. (Source: IR-080; constitution V.)
- **FR-015**: Typical values and family guidance MUST NOT pass a production requirement. A value measured at
  another temperature MUST NOT pass at the operating temperature. An authored pass MUST NOT override a computed
  failure, a computed unknown or a stricter criterion. (Source: `test_selection.py`; IR-069.)
- **FR-016**: Bounds MUST follow the criterion: the limit itself fails a strict bound and meets a non-strict one,
  and an interval that straddles a strict limit is unknown. A ratio MUST pass as a number or as a percent.
  (Source: `test_selection.py`; IR-074.)
- **FR-017**: When no candidate is feasible, the assessment MUST name the route families not yet considered.
  (Source: `test_selection.py` `no_feasible_candidate_names_the_route_families_not_yet_considered`.)
- **FR-018**: The report MUST be deterministic for the same record. (Source: `test_selection.py`
  `the_report_is_deterministic_and_renders_every_column`.)

**Change impact (US3, US4, US5)**

- **FR-019**: Change impact MUST compare two states of the record, the current one against a sealed version or an
  earlier state, over the dependency domains of the evidence fingerprints. It MUST reuse the domain fingerprints
  of spec 007's evidence assessment and MUST NOT define a second set. (Source: ADR-0019 §1; spec 007;
  constitution II.)
- **FR-020**: The result MUST list these:
  - per subject, the domains that changed;
  - each stale obligation and each stale evidence entry, with the domains that made it stale;
  - evidence with no dependency metadata, as stale with reason `unrecorded`.

  (Source: `test_impact.py` classes `Variants` and `EvidenceAndFlow`.)
- **FR-021**: Evidence whose inputs did not change MUST be listed as a carry-forward candidate, marked as a
  candidate only. Impact MUST NOT accept a carry-forward itself. (Source: `test_impact.py`
  `changed_evidence_is_stale_and_unchanged_evidence_is_only_a_carry_forward_candidate`; IR-053.)
- **FR-022**: The result MUST say whether the selection inputs changed, by the digest of FR-001. Each side's
  digest MUST be `input_digest()` of that side's own inputs, and never the digest its recorded assessment holds,
  so an input edit can't hide behind two equal recorded digests. Impact MUST report "not compared" when either
  side has no `manufacturing/selection.yaml` or its selection inputs can't be read. A side whose selection inputs
  can't be read also leaves the comparison `incomplete` (FR-070). Whether a recorded
  assessment is current stays FR-044's fact, not part of this comparison. Superseded by analyze (C5; bead
  bhn-h0b4.speckit.analyze). History: "MUST report "not compared" when either side has no digest". (Source:
  `test_impact.py` `without_digests_the_selection_is_not_compared`, which passes no digest for either side.)
- **FR-023**: An opt-in domain (`appearance`, `occurrences`) MUST stale only the check families that declare it.
  An entry that declares a domain MUST record it, and a declared domain the subject lacks counts only when the
  entry recorded it. (Source: `test_impact.py` class `OptInDomain`.)
- **FR-024**: Obligations derived from the record MUST be recomputed, never reported stale. The evidence ledger
  MUST NOT be a dependency. (Source: `test_impact.py` `record_derived_obligations_are_recomputed_never_stale`,
  `the_evidence_ledger_is_never_a_dependency`.)
- **FR-025**: An occurrence reference MUST resolve to its part in one resolver that selection and impact both
  read, through spec 006's assembly inventory, so no requirement or fingerprint is dropped. A reference that
  resolves to no occurrence MUST give one `selection.occurrence_unresolved` finding that names it. (Source: IR-068;
  `docs/specs/record-validation.md`, deferred to selection-assessment.)
- **FR-026**: Impact MUST propose the earliest stage whose checks must run again as a recheck threshold. The
  proposal MUST NOT be later than the recorded `recheck_from`. Impact MUST NOT write `recheck_from` and MUST
  NOT propose a change to `flow.stage`; spec 001's flow engine applies the proposal (FR-043). (Source: ADR-0019
  §2; `test_impact.py` `a_reopened_stage_never_raises_the_recheck_threshold`; owner, 2026-12-03, Q3.)
- **FR-027**: Impact MUST give the change set that the approvals spec's affected-items rule reads: the changed
  subjects and domains, and each new subject as an addition. It MUST NOT evaluate the affected-items rule,
  compute approved-item fingerprints or compute `changed_since_approval`; the approvals spec (list item 16)
  owns all three. (Source: ADR-0019 §1, §2, §4; design plan, design changes after an approval; owner,
  2026-12-03, Q4.)
- **FR-028**: After design freeze, impact MUST name the changed parts and every part that depends on them as the
  engineering change's affected parts. (Source: ADR-0019 §5; contract `record/product`, `flow.change`.)
- **FR-029**: A guideline set's edit MUST change the `source` fingerprint of only the parts whose capability
  profile and material the set applies to. A part with no material, a missing material or an unknown component
  material MUST take every set of its profile. A set without a material scope MUST apply to every part on its
  profile. (Source: `test_guideline_staleness.py`; `test_guideline_material_staleness.py`.)
- **FR-030**: Impact MUST be read-only and MUST write nothing to the record. (Source: `test_impact.py`
  `a_material_change_since_a_built_version_is_reported_and_nothing_is_written`; constitution VI.)
- **FR-031**: A broken assembly inventory MUST give a named problem, never an empty result, and MUST NOT
  fingerprint like a valid one. (Source: `test_impact.py` class `PurchaseMountingStaleness`; constitution V.)

**Recheck stamp (US6)**

- **FR-032**: A recheck stamp MUST bind the evidence packet of the staged record to the gate transition that
  approved its stage, as the decision record states it, and MUST NOT bind to a date. (Source: RULE-35; IR-087.)
- **FR-033**: A stamp MUST be refused when its packet has a due unknown check, a partial changed-only check, a
  blocking result, or belongs to another record or stage. (Source: `test_recheck.py`.)
- **FR-034**: Verify MUST refuse a missing stamp at or after the recheck threshold, a stale stamp, a stamp below
  `recheck_from`, a stamp two stages behind `flow.stage`, and, in staged mode, a stray untracked file in the
  record folder (FR-060, FR-063). Superseded by analyze (SEC-006; bead bhn-h0b4.speckit.analyze): committed mode
  reads HEAD only. History: "and a stray untracked file in the record folder", for both modes. (Source:
  `test_recheck.py`.)
- **FR-035**: Verify MUST read the decision and the profile from the same tree it judges: the index for a staged
  check, and HEAD for a committed check. A decision only in the working tree MUST NOT count. Verify MUST compare
  the stamp manifest's `blob` values with the blob ids of that same tree (FR-079). Superseded by FR-079 (bead
  bhn-h0b4.speckit.analyze). History: "Verify MUST compare the stamp's record digest with the digest of that
  same tree (FR-045)." (Source: `test_recheck.py`; lead,
  2026-12-03, D2.)
- **FR-036**: The recheck threshold MAY move earlier and MUST NOT move later than the baseline of FR-063. (Source: `test_recheck.py`
  `the_recheck_threshold_may_move_earlier_but_never_later`.)
- **FR-037**: Malformed stamp, decision or gate input MUST give one named finding on every path, in an
  envelope with `status: error`, as spec 008 FR-035 requires of malformed input (FR-064). Superseded by analyze (C7; bead bhn-h0b4.speckit.analyze): this
  spec defines no command line, so it names no exit code; a command that calls the service maps the envelope
  through spec 009's exit table. History: "one named finding with exit 1 on every path". (Source: IR-087;
  RULE-08.)
- **FR-038**: When verify finds a stale stamp, its finding MUST list the record inputs that changed since the
  stamp. The catalogue drops a separate `recheck.diff` tool, because the prototype's `stamp.py`
  has no diff mode. (Source: capability `design-recheck`; catalogue, `recheck.diff` dropped.)

**Tools and shared rules**

- **FR-039**: `selection.assess`, `flow.impact` and `recheck.verify` MUST be read tools, and `recheck.stamp` a
  write tool, each with stage-gate class `none`, described as spec 011 tool descriptors and bound in Phase 3.
  This spec MUST NOT specify their validation, policy check, audit, provenance, caching or telemetry. (Source:
  spec 011 FR-001, FR-006, FR-008; owner, 2026-11-28; owner, 2026-12-03, Q2.)
- **FR-040**: A service whose work exceeds the synchronous budget MUST return a job through spec 004. (Source:
  ADR-0018; spec 004.)
- **FR-041**: Every bound this spec needs MUST be a fixed, named constant with one definition, listed in
  FR-061. None is a setting or a limit-registry entry, and no `impact` table is added to
  `contracts/config/benchhand.tsp`. No key of this spec ever shipped, so none is retired. Superseded by the
  ADR-0024 amendment of 2026-12-06 and ADR-0026 decision 3 (analyze; bead bhn-h0b4.speckit.analyze). History:
  "Every bound this spec needs, such as the size of an impact result or a changed-inputs list, MUST be a named
  limit in the registry of ADR-0024, never a hard-coded value." (Source: ADR-0024 §2.)
- **FR-042**: Every finding MUST carry spec 008's finding shape, and every result MUST be spec 008's envelope.
  (Source: spec 008; constitution V.)

**Clarified 2026-12-03**

- **FR-043**: The proposed recheck threshold of FR-026 MUST be in the form spec 001's flow engine reads at the
  next transition. The engine applies it only when it lowers `recheck_from`, and writes a decision record when
  it does. This spec MUST NOT provide a writer of `recheck_from`. (Source: owner, 2026-12-03, Q3; spec 001, the
  flow engine as the only writer of the flow state; IR-083.)
- **FR-044**: This spec MUST produce the selection-currency fact: `current` is true when the recorded
  assessment's digest equals the digest of the current selection inputs. It is absent when no assessment is
  recorded, or when the current digest can't be computed (FR-069). The fact fills the optional `current` field of `SelectionFacts` that spec 001 adds, and
  `layout_freeze` requires it under a `has()` guard, so a missing fact fails the gate and never passes it.
  Superseded by FR-069 (bead bhn-h0b4.speckit.analyze). History: "and absent when no assessment is recorded."
  (Source: owner, 2026-12-03, Q5; spec 001 FR-060; constitution V.)

**Clarified 2026-12-03, plan rulings**

- **FR-045**: The recheck stamp MUST be tool state outside the record, at `.benchhand/recheck.json`. It MUST NOT
  be written under `design/`. It MUST be written only while holding the project lock (spec 003 FR-069). A new stamp MUST
  replace the current one atomically at that same path: the new bytes go to a temporary file in `.benchhand/`
  under a fresh name, which is then renamed over `recheck.json` in one step. A reader MUST see either the old
  stamp whole or the new one whole. (Source: lead, 2026-12-03, D2; spec 003 FR-003; spec 001 FR-061; review
  round 1.)
- **FR-046**: A reopened selection MUST be confirmed again by a design decision the user makes in chat before
  the gate. The user first reviews a fresh assessment report (FR-069). The design-decision tool records it by calling this spec's confirmation (FR-049). Once it is
  recorded, the currency fact is true and `layout_freeze` is not blocked by the selection. (Source: owner,
  2026-12-03, D3; ADR-0019 §3.)

**Review round 1, 2026-12-03**

- **FR-047**: A stamp MUST be refused with `recheck.decision_not_staged` until the gate decision that approves
  the stage, and the stage advance it approves, are both in the index. The stamp MUST bind that staged decision
  (FR-032). (Source: RULE-35; IR-087; review round 1.)
- **FR-048**: A stamp MUST hold a manifest that maps each record file of the tree it stamped, by
  project-relative path, to its Git blob id (`blob`) and the SHA-256 of its bytes (`sha256`), as FR-079 says.
  When a path's `blob` differs, or a path is added or deleted, verify MUST list each added, edited and deleted
  path (FR-038), cut as FR-052 says. Superseded by FR-079 (bead bhn-h0b4.speckit.analyze). History: "to the
  SHA-256 of its bytes. Its record digest MUST be the digest of that manifest. When the digest differs, verify
  MUST list each added, edited and deleted path (FR-038), cut as FR-052 says."
  The manifest's entry count MUST be bounded by the fixed constant `RECHECK_MAX_MANIFEST_ENTRIES` (FR-061),
  and a tree past it MUST be refused, never stamped with a partial manifest. Superseded by analyze (SEC-003,
  SEC-005; bead bhn-h0b4.speckit.analyze). History: "The manifest's entry count MUST be bounded by a
  limit-registry entry, an estimate (ADR-0024)." (Source:
  FR-038; lead, review round 1.)
- **FR-049**: The confirmation MUST take the digest of the selection assessment report the user reviewed.
  Holding the project lock (spec 003 FR-069), it MUST re-run the assessment on the current record. It MUST refuse, writing
  nothing, with `selection.confirm_stale` when the new report's digest differs from the reviewed one, and with
  `selection.confirm_ineligible` when the chosen candidate is ineligible in the new report. Otherwise it MUST
  give the write of that assessment with its input digest, `status: confirmed` and the decision, published as
  FR-051 says. (Source: FR-002; FR-018; owner, 2026-12-03, D3; lead, review round 1.)

**Review round 2, 2026-12-03**

- **FR-050**: `report_sha256` MUST be the digest, through spec 007's `fingerprints.digest`, of the report payload
  with the `report_sha256` field left out. It is attached after hashing, so `selection.assess` and the
  confirmation compute it the same way. (Source: FR-018; FR-049; review round 2.)
- **FR-051**: The confirmation MUST validate the reviewed digest and the candidate under the project lock (spec 003 FR-069)
  before either write is published. The design decision and the selection write MUST be written together as
  one record transaction through spec 001's write boundary (its FR-061), or not at all. A refusal MUST leave neither the decision nor the
  selection write behind. (Source: spec 001 FR-061; owner, 2026-12-03, D3; review round 2.)
- **FR-052**: When verify's changed paths exceed the fixed constant `RECHECK_MAX_CHANGED_INPUTS` (FR-061), it
  MUST keep the first paths in sorted order by project-relative path, and MUST report the count of the paths it
  left out. The cut applies to the finding only: the comparison runs on the whole manifest. Superseded by
  analyze (SEC-005; bead bhn-h0b4.speckit.analyze). History: "exceed `impact.max_changed_inputs`". (Source:
  FR-038; FR-048; review round 2.)

**Analyze, 2026-12-10**

- **FR-053**: The selection digest's scope MUST be the one FR-067 defines. That includes the
  occurrence-to-part bindings the resolver of FR-025 reads for the selection, and the evidence the rules of
  FR-010, FR-013 and FR-015 read. FR-067 gives the test of each layer. A second test MUST show that changing
  only an occurrence binding changes the digest and makes the old assessment not current. Superseded by FR-067
  (bead bhn-h0b4.speckit.analyze). History: "The selection digest's scope MUST hold every record value the
  assessment reads." and "A test MUST show that changing any field outside `DIGEST_SCOPE` leaves the assessment
  report unchanged, apart from `recorded` and `report_sha256`." (Source: critique C1; FR-001; FR-044.)
- **FR-054**: The confirmation's decision MUST name one part's decision and one candidate in it. The candidate
  is eligible only when the recomputed report lists it under that part's decision with status `final`, and
  FR-068 holds for that decision. Superseded by FR-068 (bead bhn-h0b4.speckit.analyze). History: "The
  candidate is eligible only when the recomputed report lists it under that part's decision with status
  `final`." Each of these MUST give `selection.confirm_ineligible`, with neither write published (FR-051):
  - a conditional or an eliminated candidate;
  - a candidate the report doesn't list;
  - a candidate listed under another part.

  A recorded final choice whose candidate is `eliminated` in the current report MUST give
  `selection.choice_eliminated` in the report, so `selection.assess`, the refresh and the confirmation all carry
  it. That finding is the block of FR-009. (Source: critique C2; checklist rules CHK003, CHK004; FR-009;
  FR-049.)
- **FR-055**: The refresh MUST hold the project lock from its read of `selection.yaml` through its write (spec
  003 FR-069). It runs after the advance's record transaction is done, so the advance MUST stay committed whatever the refresh's outcome.
  It returns its plan (`unchanged`, `assessed`, `reopened` or `absent`) with its findings, and spec 001's engine
  adds them to the result of the committed advance. A refused refresh writes nothing and leaves the record as it
  was, and the currency fact follows FR-069. Superseded by FR-069 (bead bhn-h0b4.speckit.analyze). History: "A
  refused refresh writes nothing and leaves the recorded assessment as it was, so the currency fact fails closed
  at `layout_freeze` (FR-044)." The next advance runs
  the refresh again, and a confirmation (FR-049) re-runs the assessment. With no `manufacturing/selection.yaml`
  the refresh MUST give `absent`, write nothing and never write a placeholder, and the currency fact stays
  absent. (Source: critique C4; checklist data CHK004 to CHK006; research R3.)
- **FR-056**: Impact MUST compute the change set, the stale lists, the proposed recheck threshold and the
  affected parts from the whole comparison, before any cut. The in-process `ChangeImpact`, which list item
  16's affected-items rule and spec 001's engine read, MUST never be cut. Only the `flow.impact` payload is
  cut. Each list and map in it is sorted by its key (subject key, obligation id, evidence id or PN) and keeps
  its first `IMPACT_MAX_ENTRIES` entries (FR-061). `truncated` names each cut list with the count left out. A
  reader of the payload MUST treat a non-empty `truncated` as an incomplete result, never as proof that an
  omitted item is unaffected. (Source: critique C3; checklist rules CHK015; FR-027; FR-028.)
- **FR-057**: A change set key MUST be a subject key of spec 007's `fingerprints.subject_key`: a PN, an
  interface id, `op:<assembly operation id>`, a requirement id, or `product`. A subject only on the later side
  is an addition (FR-027). A subject only on the earlier side MUST be listed as a removal. A removal counts
  toward `status` and toward the threshold of FR-058 with every domain the earlier side recorded for it. An
  addition counts toward `status` only. `unchanged` is the one name for a comparison that reads both sides in full
  and finds no changed domain, no addition, no removal and no changed selection input. When it can't read a
  side, the comparison is `incomplete` (FR-070). Superseded by FR-070 (bead bhn-h0b4.speckit.analyze). History:
  "`unchanged` is the one name for a comparison that finds no changed domain, no addition, no removal and no
  changed selection input." (Source: checklist api CHK010, CHK014, rules
  CHK014; `fingerprints.py` `subject_key`.)
- **FR-058**: The proposed recheck threshold MUST be the earlier of the recorded `recheck_from` and the earliest
  reopened stage at or before `flow.stage`. A stage reopens when its `recheck_domains` names a domain that
  changed on a subject of both sides or on a removal. A stage later than `flow.stage` reopens nothing, because
  its checks haven't run, and an addition reopens no stage. `proposed_recheck_from` MUST be absent when no
  domain changed, or when no `recheck_from` is recorded and no stage at or before `flow.stage` reopens. (Source:
  checklist rules CHK016; FR-026; R7.)
- **FR-059**: When a project guideline file is refused on either side, impact MUST carry the loader's finding and
  report the comparison as FR-070 says. Superseded by FR-070 (bead bhn-h0b4.speckit.analyze). History: "The
  refused file's scope is unknown, so impact MUST report the `source` domain changed for every part whose
  `source` domain holds a guideline set, and none of those parts' evidence is a carry-forward candidate."
  (Source: checklist rules CHK019; Edge Cases; constitution V.)
- **FR-060**: Stamp and verify MUST each read one Git snapshot. Both first resolve HEAD to one commit, which
  FR-063's baseline uses, and staged mode checks that HEAD didn't move as FR-073 says. Staged mode then takes the index as one tree with `git write-tree`, which adds tree
  objects to the object store and changes nothing else. Committed mode takes that commit's tree. Every path list
  and file MUST come from that tree by object id, never from the moving names `:<path>` or `HEAD:<path>`. An
  index with unmerged entries, or a ref that exists but doesn't resolve, MUST give
  `recheck.snapshot_unavailable`. An unborn HEAD is not an error (FR-073). Superseded by FR-073 (bead
  bhn-h0b4.speckit.analyze). History: "or a HEAD that doesn't resolve, MUST give
  `recheck.snapshot_unavailable`."
  - The record files are the tracked files under the project's record folder in that tree. `.benchhand/` is
    outside the folder, and a file Git ignores is never listed and never stray.
  - The stray-file check of FR-034 MUST run in staged mode only, over the untracked files Git doesn't ignore
    under the record folder.
  - Committed mode MUST NOT read the working tree, so a working-tree edit never changes its verdict.

  (Source: security review SEC-001, SEC-006; checklist data CHK013; FR-034; FR-035.)
- **FR-061**: Each bound is a fixed constant with one definition. The values are estimates, and the review gate
  measures them:
  - `IMPACT_MAX_ENTRIES`, 1,000 entries per list of the `flow.impact` payload (FR-056), in
    `benchhand_core.record.impact.limits`;
  - `RECHECK_MAX_CHANGED_INPUTS`, 100 paths in verify's stale finding (FR-052);
  - `RECHECK_MAX_MANIFEST_ENTRIES`, 20,000 record files in one snapshot (FR-048);
  - `RECHECK_MAX_FILE_BYTES`, 64 MiB for one record file, and `RECHECK_MAX_READ_BYTES`, 1 GiB for every file
    of one snapshot;
  - `RECHECK_DEADLINE_S`, 30 s for all Git calls of one stamp or verify. The project lock keeps its own
    bounded wait (ADR-0026).

  The five recheck constants are in `benchhand_core.recheck.limits`. Stamp and verify MUST hold the path count
  while Git lists the tree and check the file sizes Git lists before they read any file (FR-072). They read each
  file through `env.probe.run_probe`, with output capped at the listed size and the time left of the deadline,
  and a blob of size 0 isn't read (FR-072). Past a work bound or the deadline, the Git child is ended and the
  call gives `recheck.read_limit` naming the bound. No manifest, no verdict and no stamp is produced. The
  display cap `RECHECK_MAX_CHANGED_INPUTS` is not a work bound (FR-052, FR-072). Superseded by FR-072 (bead
  bhn-h0b4.speckit.analyze). History: "Stamp and verify MUST check the path count and the file sizes that Git
  lists for the tree before they read any file." and "Past any bound or the deadline, the Git child is ended
  and the call gives `recheck.read_limit` naming the bound." (Source: security review SEC-003, SEC-005; checklist data CHK015,
  CHK017; ADR-0024 amendment of 2026-12-06.)
- **FR-062**: The stamp MUST assess the bytes it stamps: its evidence assessment reads the blobs of the pinned
  index snapshot, never the working tree (FR-071). Verify compares manifests by blob object id and never
  parses a guideline. A refused guideline file is judged by its blob like any other file, so verify has no
  `incomplete` status (FR-070). A blob verify can't read gets the read refusal of FR-061. Superseded by FR-071
  (bead bhn-h0b4.speckit.analyze). History: "Spec 007's evidence assessment reads the working tree, so the
  stamp MUST refuse with `recheck.unstaged_changes` when a tracked record file in the working tree differs
  from the index snapshot, or when a stray file exists (FR-060). After the assessment it MUST take the
  snapshot again, and refuse with `recheck.snapshot_changed` when the index tree or a record file in the
  working tree changed." The packet MUST be spec 007's `EvidenceAssessment` of the version the staged record names: its
  `version` and `manifest_sha256` match, and its `build_staleness` is `computed`. FR-033's terms are defined
  over that assessment:
  - an obligation is due when its `stage` is at or before the stamped stage in the flow's stage order;
  - a due unknown check is a due obligation whose result is `unknown`, `not_assessed`, `planned` or `stale`;
  - a partial changed-only check is an assessment with `complete: false`;
  - a blocking result is a due obligation whose result is `fail`, or any entry in `critical`.

  Each gives `recheck.packet_refused`, naming the obligation or the field, and no stamp is written. (Source:
  security review SEC-002; checklist rules CHK022; contract `record/evidence-assessment`.)
- **FR-063**: The baseline threshold MUST be the `flow.recheck_from` of the baseline commit. That is HEAD in
  staged mode and HEAD's first parent in committed mode, each resolved once (FR-060).
  - With no baseline commit, or no product record in it, there is no baseline and no raise to check. A first
    commit in committed mode, which has a judged tree and no parent, and an unborn HEAD in staged mode are
    this case. A committed verify on an unborn HEAD has no tree to judge and refuses with `recheck.no_target`
    (FR-077). Superseded by FR-077 (bead bhn-h0b4.speckit.analyze). History: "An unborn HEAD and a first
    commit are this case (FR-073)."
  - A baseline product record that can't be read, or lacks a known `recheck_from`, MUST give
    `recheck.baseline_unreadable`.
  - Verify MUST check for a raise before it decides whether a stamp is needed. A judged `recheck_from` later
    than the baseline's gives `recheck.threshold_raised`. The earlier of the two decides whether the stage is
    at or after the threshold.
  - A judged product record without a known `recheck_from` gives `recheck.threshold_missing`.
  - A stamp passes the stage check when its stage equals `flow.stage`, or is the stage just before it in the
    flow's stage order, the gate just passed. An earlier stage, a later one, or a stage below `recheck_from`
    gives `recheck.stamp_stage`.

  (Source: security review SEC-004; checklist rules CHK023, CHK024; `test_recheck.py`.)
- **FR-064**: Each service MUST return spec 008's envelope as follows. A malformed input is `status: error`
  (spec 008 FR-035).
  - `selection.assess`: `status: ok` with the `record/selection-assessment` payload. A record that fails its
    schema or has an unsupported version gives `status: error` with the loader's finding.
  - `flow.impact`: `status: ok` with the `record/change-impact` payload, also when its `status` is `incomplete`
    (FR-070). A `since_version` that names no sealed
    version, as in every call in a project with none, gives `status: refused` with `impact.version_unknown`.
  - `recheck.stamp`: `status: ok` with the written `record/recheck-stamp` as its payload. A refusal of FR-033,
    FR-047, FR-071 or FR-073 gives `status: refused` with one finding and writes nothing. Superseded by FR-071
    and FR-073 (bead bhn-h0b4.speckit.analyze). History: "A refusal of FR-033, FR-047 or FR-062".
  - `recheck.verify`: `status: ok` with the `recheck/verify` payload. Its verdict is `pass` when the payload's
    status is `pass` or `not_required`, and `fail`, with the finding, when it is `fail`. A HEAD that moves during
    capture gives `status: refused` with `recheck.snapshot_moved` (FR-073). A committed verify on an unborn
    HEAD gives `status: refused` with `recheck.no_target` and no verdict (FR-077).
  - For stamp and verify, malformed input, a read limit or an unavailable snapshot gives `status: error` with
    one finding and no payload, as does git missing, with `recheck.git_unavailable`.

  Each tool's contract MUST carry an example of a success and one of a refusal or an error. (Source: critique
  C7; checklist api CHK003, CHK004, CHK006; spec 008 FR-034, FR-035.)
- **FR-065**: This spec's own finding codes MUST be these, each with severity `error`. A record, inventory or
  guideline problem keeps the code of the spec that owns its loader (specs 005, 006 and 007).
  - Selection: `selection.assessment_stale`, `selection.choice_eliminated`, `selection.confirm_stale`,
    `selection.confirm_ineligible` and `selection.occurrence_unresolved` (FR-025; IR-068).
  - Impact: `impact.version_unknown`.
  - Recheck: `recheck.git_unavailable`, `recheck.snapshot_unavailable`, `recheck.snapshot_moved`,
    `recheck.comparison_incomplete`, `recheck.read_limit`, `recheck.decision_not_staged`, `recheck.packet_refused`,
    `recheck.stamp_missing`, `recheck.stamp_stale`, `recheck.stamp_stage`, `recheck.threshold_missing`,
    `recheck.threshold_raised`, `recheck.baseline_unreadable`, `recheck.stray_file`, `recheck.no_target` and
    `recheck.malformed`.

  Superseded by FR-070, FR-071 and FR-073 (bead bhn-h0b4.speckit.analyze). History: the recheck list held
  `recheck.snapshot_changed` and `recheck.unstaged_changes`, and neither `recheck.snapshot_moved` nor
  `recheck.comparison_incomplete`. Superseded by FR-077 (bead bhn-h0b4.speckit.analyze). History: the recheck
  list had no `recheck.no_target`. Superseded by bhn-q7vxx (review r1). History: the Selection list had no
  `selection.occurrence_unresolved`.

  (Source: checklist api CHK005; spec 008.)
- **FR-066**: A missing use-case fact could change the choice or safety when its open question has
  `material_to_choice` or `safety_relevant` set (contract `record/requirements`), as spec 007's use-case
  assessment reads them. Each such question MUST keep the recommendation conditional (FR-008). The route
  families of FR-017 MUST be the closed list `additive`, `hybrid`, `machined`, `purchased` and `sheet`, one
  constant in the rules module. Each route kind maps to a family as the ported `test_selection.py` cases fix
  it. (Source: checklist rules CHK007, CHK008; `test_selection.py`.)

**Analyze review r1 (PR #332), 2026-12-10**

- **FR-067**: The selection digest MUST cover every record value that the assessment rules (FR-007 to FR-017,
  FR-066) read. Metadata that only displays or diagnoses the recorded choice MUST be left out by name: the
  confirmation and the recorded choice (`status` and `recommendation`) and the recorded assessment metadata
  (`assessment`). The report's `recorded` field and FR-054's `selection.choice_eliminated` finding read that
  metadata. Each layer has its own test:
  - the rules layer: changing any field outside `DIGEST_SCOPE` leaves `input_sha256` and every rule output
    (`use_case`, `decisions` and each `recommendation`) unchanged;
  - the display layer: changing only the named metadata leaves `input_sha256` unchanged and changes no field
    of the report other than `recorded`, the `selection.choice_eliminated` finding, the
    `selection.assessment_stale` finding and `report_sha256` (FR-075). Superseded by FR-075 (bead
    bhn-h0b4.speckit.analyze). History: "changes no field of the report other than `recorded`, the
    `selection.choice_eliminated` finding and `report_sha256`."

  (Source: review r1 of PR #332, finding 1; FR-001; FR-053; FR-054.)
- **FR-068**: The confirmation MUST write only when the chosen candidate is `final` in the recomputed report
  (FR-054) and the recommendation of its decision isn't conditional. A decision-level condition, such as an
  unassessed or incomplete use case (FR-008) or an open question with `material_to_choice` or
  `safety_relevant` set (FR-066), MUST give `selection.confirm_ineligible` with neither write published, even
  when the reviewed digest matches. A confirmation test MUST port the oracle case
  `an_unassessed_use_case_allows_only_a_conditional_report` (`test_selection.py` lines 126 to 139). Its feasible candidate
  under an unassessed use case gets no write when the reviewed digest matches. (Source: review r1, finding 2;
  FR-008, FR-049, FR-054 and FR-066.)
- **FR-069**: A refused refresh MUST write nothing and leave the record as it was. The currency fact is then
  computed as usual (FR-044): true when the recorded assessment's digest still equals the digest of the current
  inputs, and false when it doesn't. Apart from FR-044's case of no recorded assessment, the fact MUST be absent
  only when the failure means the current digest can't be computed, such as a record that fails its schema. An absent fact fails `layout_freeze` closed. A
  reopened selection MUST be confirmed only after a fresh `selection.assess` and the user's review of that
  report. A confirmation that cites a digest reviewed before the inputs changed gets `selection.confirm_stale`
  (FR-049, FR-050). (Source: review r1, finding 3; FR-044; FR-046; FR-055.)
- **FR-070**: When impact can't read a side, it MUST report `status: incomplete`. That is the case when a project
  guideline file is refused on either side, or when a selection side's inputs can't be read (FR-022). Impact
  MUST NOT report a domain change it hasn't proved, and MUST NOT report `unchanged`. `incomplete` lists each
  unread input by project-relative path, with the subjects it might affect:
  - a guideline file: every part whose route resolves to the profile of that file, whether or not the part's
    current `source` already holds a guideline set. None of those parts' evidence is a carry-forward
    candidate;
  - a selection input: every part that has a decision on either side. Carry-forward stays as computed,
    because no fingerprint domain reads the selection.

  The result's `recheck` is `incomplete` for a window of stages: each stage at or before `flow.stage` whose
  `recheck_domains` names a domain that an unread input feeds, `source` for a guideline file. The result
  carries `recheck.comparison_incomplete`, which names the subjects it couldn't read. `proposed_recheck_from`
  still comes only from proved changes (FR-058), and impact invents no `source` change. A gate or reader that
  needs a recheck verdict MUST treat a stage in the window as not passed, never as needing no recheck, and
  MUST NOT take `incomplete` as proof that a listed subject is unaffected. The next comparison, with every
  input readable, decides as usual. A selection side that can't be read opens the window of FR-076. Superseded
  by FR-076 (bead bhn-h0b4.speckit.analyze). History: "A selection input alone opens no window, because its
  currency fact is already absent (FR-069)." A test MUST show that an unreadable guideline gives an incomplete
  verdict with its window. A gate over that window MUST NOT pass. (Source: review r1, finding 4, and the lead's rulings on it;
  FR-022; FR-056 to FR-059.)
- **FR-071**: The stamp's evidence assessment MUST read its inputs as blobs of the pinned index snapshot
  (FR-060), by object id, and never the working tree. An unstaged edit, or an edit made and undone during the
  assessment, then can't change the result, so the stamp takes no second snapshot and compares nothing with
  the working tree. A stray file still refuses the stamp, with `recheck.stray_file` (FR-060). A test MUST show
  that an edit made and undone during the assessment doesn't change the result. (Source: review r1, finding 5;
  security review SEC-002; FR-062.)
- **FR-072**: Each work bound of FR-061 MUST hold while Git lists the tree, not only after the list is read:
  - the snapshot's listing and the staged stray-file scan each stop after `RECHECK_MAX_MANIFEST_ENTRIES` + 1
    entries, and reaching that last entry gives `recheck.read_limit`;
  - a blob that Git lists with size 0 is taken as empty without a read, so no read has an output budget of 0.

  "No manifest, no verdict and no stamp" applies past a work bound only: the manifest entries, the bytes of
  one file and of the snapshot, and the deadline. The display cap `RECHECK_MAX_CHANGED_INPUTS` shortens
  verify's stale finding, and verify still returns its verdict (FR-052). (Source: review r1, finding 6;
  security review SEC-003; FR-052; FR-061.)
- **FR-073**: Staged capture MUST read HEAD, then take the index tree, then read HEAD again. When the second
  read differs from the first, as in a branch switch during capture, the call MUST refuse with
  `recheck.snapshot_moved` and write nothing.
  - An unborn HEAD, on a branch with no commit yet, is not an error. In staged mode it means there is no
    baseline, so FR-063's no-baseline path applies. In committed mode there is no tree to judge, so verify
    refuses with `recheck.no_target` (FR-077). Superseded by FR-077 (bead bhn-h0b4.speckit.analyze). History:
    "It means there is no baseline, so FR-063's no-baseline path applies in both staged and committed mode."
  - A ref that exists but doesn't resolve MUST give `recheck.snapshot_unavailable` (FR-060).

  Tests MUST cover a branch switch during capture, a first commit in staged mode, a first commit in committed
  mode, and a broken ref. (Source: review r1, finding 7; security review SEC-001, SEC-004; FR-060; FR-063.)
- **FR-074**: The handoff to spec 001 MUST be as follows:
  - `SelectionFacts.current` is an optional boolean, not `Presence`. An absent fact is unavailable, and
    `layout_freeze` fails closed (FR-044, FR-069);
  - the `layout_freeze` guard ships in a new profile revision, and the pinned legacy profile doesn't change
    (spec 001 FR-002, FR-075);
  - `FlowStage.recheck_domains` (bead `bhn-mol-g7o.14`) is a prerequisite, and the engine's side is bead
    `bhn-mol-g7o.15`. Each stage's `recheck_domains` data ships in the new profile revision too (FR-078).

  (Source: review r1, finding 8; FR-043; FR-044; FR-058.)

**Analyze review r2 (PR #332), 2026-12-10**

- **FR-075**: FR-067's display-layer test MUST allow `selection.assessment_stale`. When only the recorded
  digest changes from matching to mismatching, the report gains that finding (FR-005), and the input digest
  still leaves the recorded metadata out. The case comes from `test_selection.py` lines 282 to 294,
  `a_recorded_assessment_goes_stale_when_its_inputs_change`. The test MUST check that `input_sha256` is
  unchanged and that `selection.assessment_stale` is present. (Source: review r2 of PR #332, finding 1,
  with FR-005 and FR-067.)
- **FR-076**: When either selection side can't be read (FR-022), the comparison MUST fail closed. The result's
  `recheck` is `incomplete`, and its window covers every stage whose gate reads the selection: in the hybrid
  fixture, the stage that `layout_freeze` gates. The result carries `recheck.comparison_incomplete`, which
  names the selection input. With the earlier side unread, the current digest can still match and the
  currency fact can still be true (FR-044), so only the window stops the gate. Carry-forward stays as FR-070
  computes it, and impact invents no `source` change. Tests MUST cover each side: an unreadable earlier side
  with a matching current digest, and an unreadable current side. In each, the result is `incomplete` with the
  window, and the gate over it doesn't pass. (Source: review r2, finding 4, and the lead's rulings on it,
  with FR-022, FR-044, FR-069 and FR-070.)
- **FR-077**: Verify MUST tell an unborn branch apart from a first commit:
  - in committed mode, an unborn HEAD has no committed snapshot to judge. Verify MUST refuse with
    `recheck.no_target`, as `status: refused` with no verdict, so the result never counts as passing;
  - in committed mode, a first commit has a judged tree and no parent, so FR-063's no-baseline path applies;
  - in staged mode, an unborn HEAD takes FR-063's no-baseline path, as before.

  Tests MUST show that a committed verify on an unborn HEAD refuses with `recheck.no_target` and gives no
  verdict, and that verify of a first commit judges its tree with no raise check. (Source: review r2,
  finding 7, with FR-060, FR-063, FR-064 and FR-073.)
- **FR-078**: Each stage's `recheck_domains` data, and B5's swap from the test flow to it, MUST go in the new
  profile revision of FR-074. The shipped legacy `flow.yaml` stays pinned and unchanged (spec 001 FR-002,
  FR-075), because domains added to it would change which edits reopen checks in existing projects. (Source:
  review r2, finding 8, with FR-074 and D1.)
- **FR-079**: Each stamp manifest entry MUST hold two fields:
  - `blob`: the Git object id of the file's blob, as Git reports it, in the repository's own hash algorithm;
  - `sha256`: the SHA-256 of the file's raw bytes, kept for evidence and display.

  `recheck.verify` MUST compare `blob` values only, path by path, and never `sha256`. Verify keeps its
  statuses `pass`, `not_required` and `fail`, and gains no `incomplete`. The stamp holds no `record_sha256`.
  Tests MUST stamp and verify in a SHA-1 repository and in a SHA-256 repository made with
  `git init --object-format=sha256`. The SHA-256 case is skipped when the installed Git doesn't support that
  format. (Source: review r2's new contradiction and the lead's ruling on it, with FR-035, FR-048 and FR-062.)

### Key Entities

- **Selection assessment**: the read-only report of a record's decisions, candidates, per-requirement results,
  missing use-case facts and recommendation.
- **Selection digest**: the SHA-256 of the selection inputs; the recorded one says which inputs an assessment read.
- **Recorded assessment**: `assessment` in the manufacturing-selection record, with its digest, method, date and
  decision (spec 005 owns the shape).
- **Change set**: per subject key, the dependency domains that changed between two record states, with the
  additions and the removals (FR-057).
- **Impact result**: the change set, stale obligations and evidence with their domains, carry-forward candidates,
  the selection comparison, the proposed recheck threshold and, after freeze, the affected parts.
- **Selection-currency fact**: the `current` field of the flow's `SelectionFacts`. It says whether the recorded
  assessment read the current inputs, and `layout_freeze` requires it (spec 001 owns the field).
- **Recheck stamp**: the evidence packet of a staged record, bound to the gate transition, with a manifest of
  each record file's `blob` and `sha256` and the expected-obligation digest (FR-079). It is tool state at
  `.benchhand/recheck.json`, outside the record. Superseded by FR-079 (bead bhn-h0b4.speckit.analyze).
  History: "with the record and expected-obligation digests."

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Spec 001's end-to-end test runs with this spec's refresh in place of its stub, and
  `git grep 'STUB(bhn-58gb)'` returns nothing.
- **SC-002**: An empty synthetic project goes from `intent` to `layout` with 0 placeholder records or digests
  (IR-077).
- **SC-003**: Every ported case passes: 37 selection, 61 impact, 28 guideline staleness and 61 recheck cases, or
  each one not ported is listed with its reason.
- **SC-004**: The acceptance test of each register entry this spec closes (IR-065, IR-066, IR-067, IR-068,
  IR-070, IR-077, IR-080, IR-083, IR-087) passes. IR-083's runs in spec 001's end-to-end test through the swap
  `bhn-58gb`.
- **SC-005**: In 100% of the read-only cases, the record tree's digest is unchanged after `selection.assess` or
  `flow.impact`.
- **SC-006**: 0 crashes on the malformed-input cases: each gives one named finding.

## Assumptions

- **Owner's list.** This is item 22, phase-2. The services land in Phase 2, and the tools bind in Phase 3 with
  spec 011's chain, as in spec 001.
- **Recheck phase.** The recheck services land in Phase 2 and their tools bind in Phase 3 (owner,
  2026-12-03). This resolves the open question `no-phase` for `design-recheck` only; the middleware chain, the
  provider host, `policy-default` and the work module keep it open.
- **Record folder.** The spec says "the record". ADR-0023 renames `hw/` to `design/`; the code follows bead
  `bhn-aef`.
- **Carry-forward acceptance.** Accepting a carry-forward is a decision, which the approvals spec records (bead
  `bhn-ntv`). Release use of it is Phase 4 (IR-053).
- **Hazards.** ADR-0022's hazards contract lands after Phase 4, so no hazards domain is fingerprinted here.

Other specs own these, and this spec depends on them:

- **Spec 011**: tool descriptors and the middleware chain.
- **Spec 001**: the flow engine, which calls the refresh at each advance, `flow.yaml` and the activation facts.
  Two answers of 2026-12-03 put work in spec 001:
  - the flow engine applies the lowered `recheck_from` that impact proposes (FR-043);
  - spec 001 owns the contract change that adds an optional `current` fact to `SelectionFacts`, and
    `layout_freeze` requires it (FR-044). The work splits in three at the tasks step. This spec's B1, the digest
    and the currency service, lands on its own. Spec 001's contract task generates the `current` field. Spec
    001's activation wiring, which fills the field from B1 and adds the requirement, waits on both.
- **The approvals spec, list item 16**: decision records, the approval scope, `changed_since_approval`, the item
  fingerprints and the affected-items rule that reads FR-027's change set. Its own clarify answers on this
  boundary (its Q4) were also A, so the two specs agree on the line.
- **Spec 002**: the CEL pipeline that compiles that rule.
- **Spec 003**: version snapshots, the `--since-version` baseline and the storage paths.
- **Spec 004**: jobs.
- **Spec 005**: the record shapes, including the manufacturing-selection record.
- **Spec 006**: the assembly inventory that FR-025 resolves through.
- **Spec 007**: the evidence assessment, its domain fingerprints and the evidence packet.
- **Spec 008**: the envelope and the finding.

Out of scope:

- Writing `changed_since_approval`, re-approval and the gate packet's changed section (approvals spec; spec 001).
- Feature-reference resolution against a built model (IR-041, Phase 4) and per-check-scope result storage
  (IR-121, Phase 4).
- Installing a git hook that calls verify.

## Current state

On `main` at `36ead471`:

- **Contracts.** `record/manufacturing-selection` is generated
  (`packages/benchhand-contracts/src/benchhand_contracts/models/record/manufacturing_selection_schema.py`),
  with `assessment.input_sha256`. `record/product` has `flow.recheck_from` and `flow.change` with
  `affected_parts`. `record/manufacturing-evidence` has per-domain dependency fingerprints. The flow
  activation's `SelectionFacts` has only `decision` presence (`contracts/flow/activation.tsp`).
- **Evidence.** Spec 007's evidence assessment has the domain fingerprints, the opt-in domains, stale
  obligations and evidence staleness (`record/evidence/fingerprints.py`), guideline digests by profile and
  material (`record/evidence/guidelines.py`), and the use-case assessment (`record/evidence/use_case.py`).
  Main's tests cover a changed guideline set making evidence stale; the per-material narrowing cases of
  US5 are not ported.
- **Not built.** No selection assessment, digest refresh, impact comparison, occurrence resolver or recheck
  service exists in `benchhand-core`. The tool registry
  (`packages/benchhand-contracts/src/benchhand_contracts/tools/registry.json`) holds three tools, none of this
  spec's, and the catalogue check compares it with the catalogue. There, `selection.assess`, `flow.impact`,
  `recheck.stamp` and `recheck.verify` are `proposed` and `recheck.diff` is `dropped`.
- **Flow.** Spec 001's end-to-end test (bead `bhn-lnu`) is not on `main` yet. Its bead says it calls a stub
  selection-digest hook marked for bead `bhn-58gb`, which this spec's refresh replaces.
