<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: Decisions and approvals

**Feature Branch**: `specs/012-decisions-approvals`

**Created**: 2026-12-02

**Status**: Clarified and signed off 2026-12-03; planned, with plan rulings D1 to D5 (lead, 2026-12-03)

**Input**: The owner's spec list, item 16, "Decisions and approvals" (phase-2). It takes up `docs/specs/decisions-approvals.md`
(blocks AP-1 to AP-9, requirements REQ-1 to REQ-22) for the capabilities `decision-records` and `scoped-reapproval`,
and names the boundary with `decision-manifest-hash`. Where this spec and `docs/specs/decisions-approvals.md` differ, this spec
holds the decision and the Clarifications section says why.

## Current state

What `origin/main` has at `824286ce`, the baseline of this spec.

Superseded by analyze 2026-12-10 (critique C7, bead `bhn-px53.speckit.analyze`): B1 bumps from the versions on
`main` at the analyze step, `record/decision` 2.0.0 and `flow/flow` 0.4.0. `record/decision` 2.0.0 already holds spec
005's `approval.manifest_sha256` and spec 001's `migrated_gate` trace (bead `bhn-snsr`), and B1 reuses both.
History: the rest of this section describes `824286ce`, with `record/decision` 1.1.0 and `flow/flow` 0.3.1.

**Decision contract** (`record/decision` 1.1.0, `contracts/record/decision.tsp`). A decision is a `gate_decision` or
a `design_decision`, keyed by `kind`.

- `gate_decision` holds the gate, one stage, an optional version, the evidence files, `supersedes`, an `approval` and
  the `commits` scope of spec 001's hybrid profile. It stores no transition and no evidence digest. Its status is
  `approved`, `provisional` or `void`, and a `void` must not carry an approval (`decision.tsp:57-58`). A provisional
  decision's approval channel is `auto`.
- `design_decision` holds the status, `superseded_by`, the people lists, the `accepts` scope of spec 001 (FR-071) and
  `confirms`, "the migrated decisions the owner confirms by this decision, which lifts their block on freeze and
  issue". Spec 001 added `commits`, `accepts` and `confirms` in 1.1.0. It has no chosen options and no carry-forward
  disposition.
- The approval channel is `app`, `form`, `chat` or `auto`. Every channel but `auto` needs `by` and `quote`.

**Flow contract** (`flow/flow` 0.3.1, provisional). `GateDecisionRequest` still has the old shape:
`{gate, status, version?, channel, by?, quote?, provisional?}`. It refuses `form` and needs `provisional` on a
`void`. `ApprovalScope`, `ApprovedItem`, `ApprovedItemState` and the flow's `reapproval_scope` exist and are marked
`x-status: provisional`. The item kinds are `concept`, `envelope`, `interface`, `joint` and `part`. The example flow
no longer gates on `answer.confirms(i)`, so no gate condition reads the approved-item states yet. The envelope
contract's example still names `flow.record_provisional` (`contracts/envelope/envelope.tsp:123`).

**Catalogue** (`docs/architecture/capabilities.yaml`). `flow.record_decision` and `flow.record_provisional` are listed
under `decision-records` with status `dropped`. `flow.transition` is listed under `flow-engine`, Phase 3, planned,
with its input `not yet defined`.

**Reading and saving decisions.** The record store reads every `hw/decisions/DR-###-<slug>.md` file, checks the
name against the front matter, keeps the ids of files that don't read, and refuses an oversized one with one
`record.too_large` finding (`record/store.py:541`, `:677-679`). `save_decision` checks the file name, front matter
and id, then, under the flow lock, that no other file holds the id, and replaces the file (`record/store.py:1224`). This is the code before ADR-0026, which replaces the flow lock with the project lock.
Nothing numbers a new decision, regenerates `hw/decisions/index.md`, renames a retitled file or rewrites a link.

**Validate's decision rules** (`record/rules/decisions.py`). Validate reports a citation of an unknown decision, a
flow anchor that cites a decision that doesn't approve (a gate not approved, or a design decision not accepted), an
approved gate decision without a person's approval under a gate mode other than `auto`, and a design-freeze or
release gate decision recorded through channel `auto` (`decision.key_gate_auto`). It doesn't check that a decision's
transition is one the flow declares, because the record holds no transition.

**Migrate** (`record/migrate/decisions.py:79`). A prototype decision with a `gate: {from, to}` key stays
`kind: design` with its status, loses the `gate` key, and gets one info finding, `migrate.gate_decision`. Nothing in
the migrated record marks it as a former gate approval. Migrate is deprecated (owner, 003-Q4).

**Evidence fingerprints** (`record/evidence/fingerprints.py:513`). The evidence service fingerprints subjects
(product, parts, interfaces, operations and requirements) per domain, with each relied-on file's SHA-256 under its
path, and reads no modification time. It has no single fingerprint per item, and no subject for a concept, an
envelope or a joint.

**Not built.** No decision writer, no transition request in the new shape, no provisional step, no approval scope on
a decision, no `changed_since_approval` state, no confirmation at the next gate, and no handling of migrated gate
approvals. The flow engine (spec 001) runs on a stub decision writer until this spec's contract feature lands
(lead 001-Q1).

## Clarifications

### Session 2026-12-03

The owner answered the five clarify questions, each with the recommended option A.

- Q: Which field records the migrated decisions a gate approval confirms? → A: `gate_decision` gains `confirms` with
  the name, shape and meaning of `design_decision.confirms`, so one field name covers both kinds and the freeze reads
  `confirms` on any decision (FR-041, FR-046).
- Q: Does a user-named VOID record carry the user's approval? → A: Yes. The record contract allows an approval on a
  `void` gate decision, required when the user named the VOID and absent on the engine's own VOIDs: a minor bump
  (FR-010, FR-047).
- Q: Which items does a human-gate approval cover? → A: Every item of the five `ApprovedItemKind` kinds that exists
  in the record at the approved version; the user approves the gate as a whole. Each item gets one sha256 over its
  per-domain fingerprints. Concept, envelope and joint become new subjects of the evidence service in spec 007, and
  every existing fingerprint stays as it is (FR-024, FR-025, FR-048).
  Superseded by plan ruling D6 (lead, 2026-12-03; FR-058): the approval covers nine kinds, the five above and
  `requirement`, `verification`, `variant` and `scores`. History: the answer above, as the owner gave it.
- Q: How do approval scopes relate to spec 001's hybrid-profile commitments? → A: One mechanism. This spec owns the
  item fingerprint, the item states and the unconfirmed-items service. Spec 001's commitment staleness reads them, and
  under the hybrid profile a commitment's basis is its gate decision's approval scope. Spec 001's re-confirmation act
  stays spec 001's (FR-049).
- Q: Is the decision writer's update exposed as a tool? → A: Not by this spec. A design-decision tool (write and
  update design decisions) is deferred to a Phase 3 typed-record-operations spec. The owner later named that spec:
  list item "Typed record operations (Phase 3)", epic `bhn-32ac`, bead `bhn-qnui`. The catalogue lists the tool as
  `record.write_decision` under `record-ops`, planned for Phase 3 (FR-043, FR-050).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The engine records every gate decision through one request (Priority: P1)

The agent moves the flow with `flow.transition` and never edits `hw/decisions/`. The engine turns the transition
request into a decision file with the next number, records who approved through which channel with their words, and
states the declared transition it approves. A request the flow can't honour is refused before anything is written.

**Why this priority**: Every later block writes through this writer, and spec 001's flow engine runs on a stub until
it lands. RULE-35 and the guidance scope of the design plan (who approved what, through which channel) rest on it.

**Independent Test**: Load a synthetic flow with two human gates, send transition requests, and read
`hw/decisions/` back: each accepted request writes one numbered decision with its transition and approval, and each
refused request leaves the directory byte-identical.

**Acceptance Scenarios**:

1. **Given** an empty decisions folder, **When** the engine records its first decision, **Then** the file is
   `DR-001-<slug>.md`, its front matter `id` is `DR-001`, and the index lists it.
2. **Given** decisions DR-001, DR-002 and DR-005, **When** the engine records a new decision, **Then** it is DR-006.
3. **Given** a human gate under mode `ask`, **When** the request carries `approval {channel: chat, by, quote}`,
   **Then** the decision records that channel, who and the quoted words, and the transition `from` and `to`.
4. **Given** a human gate, **When** the request carries channel `form`, or a quote that is only whitespace, **Then**
   it is refused, the refusal names the field, and no file changes.
5. **Given** a provisional decision, **When** the user names a VOID with `approval {channel: chat, by, quote}`,
   **Then** the `void` decision keeps that approval and cites the provisional; an engine VOID after a failing full
   check carries no approval.
6. **Given** a flow with two edges through one gate, **When** a decision approves one edge, **Then** it doesn't
   authorise the other.
7. **Given** a decision in the record for a backward gate the flow doesn't declare, **When** validate runs, **Then**
   one finding names the decision and its transition; the same decision sent to the writer is refused.
8. **Given** a hand edit of `hw/decisions/index.md`, **When** the next decision is written, **Then** the index is
   regenerated from the decisions.
9. **Given** a frozen version at stage `release`, **When** the user approves the release gate, **Then** the writer
   records a gate decision with no `transition` and validate reports nothing; the same decision without a transition
   for any other gate is refused by the writer and reported by validate (FR-054).

---

### User Story 2 - A provisional step is recorded only on passing, current fast checks (Priority: P1)

A staged gate's provisional step names its version. The engine records the provisional decision itself, with
channel `auto`, citing the evidence, and only when every fast check for that version passed and is current.

**Why this priority**: The design plan's verification list requires that a PROVISIONAL without passing fast checks is
refused (`docs/design-plan.md:621`). Without it the flow can build on unchecked work.

**Independent Test**: With a synthetic built version and its fast-check results, call the provisional step: passing
and current checks give one decision; a failing or stale check gives a refusal that names the check to run.

**Acceptance Scenarios**:

1. **Given** passing, current fast checks for version v3, **When** the provisional step runs for v3, **Then** one
   provisional decision with channel `auto` cites the evidence.
2. **Given** that decision, **When** the same step runs again for the same gate and version, **Then** nothing is
   written and the existing decision is returned.
3. **Given** a failing fast check, or a passing one whose input fingerprints no longer match, **When** the step runs,
   **Then** it is refused, and `next_actions` names the check to run.
4. **Given** a step without `version`, or one with an `approval`, **When** it is sent, **Then** it is refused.

---

### User Story 3 - An approval names what it covers, and a change reopens only that (Priority: P1)

Each human-gate approval lists the items it approved, each with its fingerprint at approval time, and binds to its
gate, transition, version and evidence digest. A later change to one item marks only that item
`changed_since_approval`. The stage stays where it is, and the other items and their evidence stay valid.

**Why this priority**: It is ADR-0019's core and the plan's Phase 2 verification case (`docs/design-plan.md:620`).
IR-060 is an approval that silently authorises changed evidence.

**Independent Test**: Approve a gate over two interfaces and a part, change one interface's record values, reload
the record from disk, and read the item states: only that interface is `changed_since_approval`, and `flow.stage` is
unchanged.

**Acceptance Scenarios**:

1. **Given** a record whose approved version holds two interfaces and one part, and no item of the other six kinds
   of FR-058, **When** the gate is approved, **Then** the decision lists exactly those three items with their kinds,
   ids and fingerprints; the request names no items.
2. **Given** an approved item, **When** one byte of a file it relies on changes, **Then** its fingerprint changes; a
   touched modification time with the same bytes keeps it.
3. **Given** an approval, **When** an evidence file it relied on changes and the record is reloaded, **Then** the
   approval no longer authorises the advance.
4. **Given** two approved interfaces, **When** one changes, **Then** only that one is `changed_since_approval`, and
   `flow.stage` is unchanged.
5. **Given** an approval, **When** a new part is added, **Then** it is an addition for the current stage's checks
   and the next gate, and no earlier stage reopens.
6. **Given** a `reapproval_scope` in `flow.yaml` that doesn't compile, **When** the flow loads, **Then** loading
   fails with a finding that names the expression.
7. **Given** an approved version with no item of the kinds of FR-058, **When** the gate is approved,
   **Then** the decision records `scope` with an empty `items` list, needs no confirmation, and isn't listed as an
   unscoped decision; a migrated decision with no `scope` key is (FR-057).

---

### User Story 4 - The next human gate confirms each changed item, and a freeze waits for it (Priority: P2)

The user sees each changed item with a diff against what they approved. Approving the gate re-approves those items in
a new decision that cites the original. A freeze is refused while any item is unconfirmed.

**Why this priority**: It closes the loop User Story 3 opens. The release refusal in Phase 4 reads the same list.

**Independent Test**: The flow test of REQ-16: change an approved item, reach the next human gate, read the listed
item and its diff, approve, and freeze.

**Acceptance Scenarios**:

1. **Given** one item `changed_since_approval`, **When** the next human gate is reached, **Then** the gate lists the
   item with a diff against the approved values.
2. **Given** that gate, **When** the user approves it, **Then** the new decision re-approves the item with its new
   fingerprint and cites the original decision.
3. **Given** an unconfirmed item, **When** a freeze is asked for, **Then** it is refused and the refusal names the
   item; after the confirmation the freeze goes through.
4. **Given** the unconfirmed-items service, **When** it is read before and after the confirmation, **Then** it lists
   the item before and nothing after.
5. **Given** an approved part that is deleted, **When** a freeze is asked for, **Then** it is refused naming the
   part as `removed`; after the next gate's approval confirms the removal, the freeze goes through (FR-056).

---

### User Story 5 - Migrated gate approvals are confirmed at the next human gate (Priority: P2)

A migrated record reached its stage through prototype gate approvals that list no items. They cover nothing, the next
human gate lists them, and the user's approval confirms them. Freeze is refused until then, naming them.

**Why this priority**: The owner decided on 2026-11-27 that a migrated decision covers no items, and on 2026-11-28
how it is confirmed and that freeze and release wait for it (ADR-0019 amendments).

**Independent Test**: A synthetic migrated record holding one former gate approval and one ordinary design decision:
after a reload, the next human gate lists only the former, a freeze is refused naming it, and after the approval the
freeze goes through.

**Acceptance Scenarios**:

1. **Given** a migrated record, **When** it is reloaded, **Then** the engine finds the former gate approvals and
   treats each as covering no items.
2. **Given** the next human gate, **When** its gate card is built, **Then** it lists the former gate approvals and
   not the ordinary design decision.
3. **Given** that gate, **When** the user approves it through `flow.transition`, **Then** the decision written
   lists the migrated decisions it confirmed in its `confirms` field.
4. **Given** an unconfirmed migrated decision, **When** a freeze is asked for, **Then** it is refused and the refusal
   names the decision.

---

### User Story 6 - Decisions are retitled, superseded and rewritten without broken citations (Priority: P2)

A decision's title or status changes through the writer. A retitle renames the file and rewrites every link to the
old name. A rewrite keeps the decision's number, so nothing that cites it points at a missing record.

**Why this priority**: IR-214 and IR-240 are test-project failures of the prototype writer: stale titles needed hand
edits, and a rewrite took a new number while notes still cited the old one.

**Independent Test**: Retitle a decision cited from a part note and the index, then supersede it: the file is
renamed, every link points at the new name, `superseded_by` is written, and every decision still reads.

**Acceptance Scenarios**:

1. **Given** a decision cited from another document and from the index, **When** it is retitled, **Then** its file is
   renamed, every link to the old name is rewritten, and the index is regenerated.
2. **Given** a design decision, **When** its status changes to `superseded` with `superseded_by`, **Then** the
   decision is rewritten through the same call and validates.
3. **Given** a superseding decision, **When** it is rewritten in place, **Then** the superseded decision stays valid.
4. **Given** decisions DR-001 to DR-004, **When** DR-002 is rewritten, **Then** it keeps the number DR-002; the next
   new decision is DR-005.

---

### User Story 7 - A design decision holds several chosen options and a carry-forward disposition (Priority: P3)

A design decision can record that more than one option was chosen, and what happens to the work it carries forward.

**Why this priority**: IR-084 (the plan's `c7q.3`). It is a contract addition with no flow behaviour behind it.

**Independent Test**: Write a design decision with two chosen options and a carry-forward disposition, read it back
equal, and run the migrate reference test.

**Acceptance Scenarios**:

1. **Given** a design decision with two chosen options and a carry-forward disposition, **When** it is written and
   read back, **Then** both are kept.
2. **Given** the contract change, **When** the contract check runs, **Then** it records a minor bump, and the
   migrate reference test still passes.

---

### Edge Cases

- A request names a number that is taken: refused, and the directory is unchanged (REQ-1).
- A number above 999: refused (oracle `test_a_number_above_999_is_refused`).
- Two decision files share one number: the reader refuses them, and the writer writes nothing until it is fixed.
- A decision file that doesn't read: the writer still numbers after the highest number in any file name, so it never
  reuses the number of an unreadable file.
- A user-named VOID with no provisional decision for that gate and version: refused.
- A gate whose mode is `auto`: the engine records `channel: auto` and takes no approval; the design-freeze and release
  gates are never `auto` (`docs/contract/flow.md`, decided 2026-11-28).
- Interval acceptance: the engine cites the accepting decision on the decided version, never one on an earlier
  version (REQ-4).
- An approved item that is deleted from the record: it is `removed`, with no current fingerprint, and the next gate
  confirms the removal explicitly (FR-056, assumption A-4).
- A file an item relies on is moved without a change of bytes: the fingerprint changes, and the item asks for
  re-approval (REQ-9).
- An item changes and is changed back before the next gate: its fingerprint matches again and it is `approved`.
- A decision edited by hand in a way the contract refuses: validate reports it; the writer refuses to update it until
  it reads.
- A retitle whose new slug is the old slug: no rename, the title is rewritten.
- A link in a code span or a fenced block: left alone (assumption A-6, research R7).
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, checklist data CHK005). History: "A link in a code block or a fenced example:
  rewritten only where the record's link syntax is used (assumption A-6)."

## Requirements *(mandatory)*

### Functional Requirements

**The transition request (AP-9)**

- **FR-001**: The flow contract MUST publish `TransitionRequest`, `{to?, version?, decision?, approval?,
  listing_sha256?}`, as the request of `flow.transition`, and MUST remove `GateDecisionRequest`. `to` names the stage,
  `version` the built version, `decision` a `void` or spec 001's release marker (FR-062), `approval` the human
  channel, who decided and their words, and
  `listing_sha256` the gate listing the user saw (FR-065). The generated files and the reference pages MUST follow.
  Superseded by FR-062 (bead `bhn-px53.speckit.analyze`, review r2 of PR #330): `decision` also takes spec 001's
  release marker `{gate: release, status: approved}`. History: "`decision` a `void`".
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, security review SEC-001): the request gains `listing_sha256`. History: the
  request was `{to?, version?, decision?, approval?}`.
  The removal is breaking, so the breaking-change check reports it and `docs/contract/versioning.md` announces it
  under the pre-release rule, at the next minor of the provisional `0.x`.
  Source: REQ-20, owner 2026-11-27 (`docs/contract/flow.md#decided-2026-11-27-one-transition-tool`), ADR-0017, lead ruling D2 2026-12-03.
- **FR-002**: The request's approval MUST accept only channel `chat` or `app`. It MUST refuse channel `form` and
  channel `auto`, and a `by` or `quote` that is empty or only `White_Space`. Only the engine records `auto` (FR-009,
  FR-022). The record contract still accepts `form` for existing records. Source: REQ-2, ADR-0018.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C2, checklist API CHK003): the request refuses `auto` too. History:
  "The request MUST refuse channel `form`, and a `by` or `quote` that is empty or only `White_Space`."
- **FR-003**: The envelope contract's example that names `flow.record_provisional` MUST name `flow.transition`, and
  the catalogue's `flow.transition` entry MUST name FR-001's request as its input. `flow.record_decision` and
  `flow.record_provisional` MUST stay dropped. Source: `docs/specs/decisions-approvals.md`
  Interfaces, owner 2026-11-27.
- **FR-004**: The request MUST have no field for the decision that accepts unproved between-sample intervals.
  Source: REQ-4, owner 2026-11-27.

**The decision writer (AP-1)**

- **FR-005**: One decision writer MUST write every decision as `hw/decisions/DR-###-<slug>.md` in the record version
  3 shape, with front matter `id` matching the file name, `title`, `date` and `kind`. It MUST reuse the record store's
  decision checks and rendering (the file name, front matter and id checks behind `render_new_decision`), and MUST NOT
  call `save_decision` or take any lock itself. The renderer is lock-free. `decisions/` has one lock, the project lock
  on `.benchhand/lock` (spec 003 FR-069; spec 001 FR-061). Each caller publishes through its own single transaction under
  it, with no nested lock. The callers are spec 001's write boundary, for the flow engine's gate decisions, its own VOIDs and
  provisional decisions and spec 001's policy service (plan D1, research R1); and spec 005's `RecordTransaction`,
  for the profile recorder's decision with its profile, which takes that same lock whenever it writes `decisions/`
  (spec 005 task `bhn-6rao`). A contention test MUST run the profile-recorder path and a spec 001 boundary
  gate-decision write together and show no duplicate and no skipped decision id. Source: REQ-1,
  `docs/design-plan.md` D3 and line 38, spec 001 FR-018, FR-030 and FR-061, spec 005 FR-081, review rounds 1 to 3,
  lead ruling 2026-12-03 (option A).
- **FR-006**: A new decision MUST take the number after the highest number of any decision file name, starting at
  DR-001, and the writer's documentation and result MUST state that rule. An explicit number that is taken MUST be
  refused, and a number above 999 MUST be refused. Source: REQ-1, REQ-22, IR-240,
  `reference/skills/cad-record/tests/test_decision_records.py:83-124`, `:343`.
- **FR-007**: A refused write MUST leave `hw/decisions/` byte-identical, and MUST name the refused field or rule in a
  finding. Source: REQ-1, RULE-05, oracle `test_invalid_input_is_refused_before_anything_is_written`.
- **FR-008**: Every write MUST regenerate `hw/decisions/index.md` from the decisions in number order, overwriting a
  hand edit. The index MUST NOT be read as a decision. Source: oracle `test_decision_records.py:411-440`, `:216`.
- **FR-009**: A human gate's decision MUST carry the request's approval: channel `chat` or `app`, `by` and `quote`,
  unless the flow engine's resolved approval requirement for the step says none is needed. That requirement is
  spec 001's: the profile's `asks_user`, the gate's mode, and any project-policy override, such as a policy that sets
  an agent-owned step back to `ask` (spec 001 FR-011, FR-032 and FR-074). When none is needed, the engine records
  `channel: auto`, takes no approval, and cites the profile or the mode. The writer MUST consume that resolved
  requirement from spec 001's engine, never compute it from the profile alone and never take it from the request.
  A test MUST show that a default hybrid step with `asks_user: false`, such as the `detail` gate's, is written with
  `channel: auto` and no approval, and that a commitment step without an approval is refused. A test MUST show that
  a project policy setting the `detail` step to `ask` refuses a request without an approval. A human gate
  without an approval MUST be refused, and the refusal MUST name the missing approval in `next_actions`. Source:
  REQ-2, REQ-3, `docs/contract/flow.md#decided-2026-11-27-one-transition-tool`, spec 001 FR-011, FR-032 and FR-074, review rounds 2 and 3.
- **FR-010**: A `void` the user names MUST carry an approval and MUST cite the provisional decision it withdraws, which
  the engine finds by gate and version. The written `void` decision MUST keep that approval (FR-047). A `void` with no
  such provisional MUST be refused. The engine's own VOIDs, after a failing full check or a MAJOR light-review
  finding, carry no approval. Source: REQ-2, REQ-3, `docs/contract/flow.md#gate-decisions`, `docs/contract/flow.md#decided-2026-11-27-one-transition-tool`, owner 2026-12-03 (Q2).
- **FR-011**: When a gate decision needs the citation of the decision that accepts unproved between-sample
  intervals, the engine MUST supply the accepting decision on the same version from the record, and MUST NOT cite
  one on an earlier version. Source: REQ-4, `docs/phases/phase-0-1.md:132`.
- **FR-012**: A written decision MUST read back equal to what the writer was given. Source: oracle
  `test_a_written_record_reads_back_equal_to_its_input`; constitution VI.
- **FR-013**: The writer MUST update an existing decision in the same call for a retitle and a status change. A
  retitle whose slug changes MUST rename the file and rewrite every inline and reference link to the old file name,
  skipping fenced and inline code, in the record and the index (amended 2026-12-21, owner: no further CommonMark scope). A status change to `superseded` MUST write `superseded_by`, whose entries name other existing decisions. A
  superseding decision rewritten in place MUST leave the decisions it supersedes valid. Source: REQ-21, IR-214,
  bead `bhn-uoi`.
- **FR-014**: A rewrite of a decision MUST go through FR-013's update, keep its number, and keep every citation of it
  resolving. Nothing is deleted to rewrite a decision. Source: REQ-22, IR-240, bead `bhn-pl62`.

**Decisions for undeclared transitions (AP-2)**

- **FR-015**: `gate_decision` MUST gain `transition`, the `from` and `to` stages of the declared edge it approves. It
  MUST be optional in the contract, so a migrated record stays valid, and the writer MUST fill it on every gate
  decision for a gate on an edge. The edgeless release gate is the exception of FR-054: a minor bump. Source:
  REQ-19, RULE-35, owner 2026-11-28.
- **FR-016**: The writer MUST refuse a gate decision whose transition the loaded flow doesn't declare, such as a
  backward gate, naming the gate and the transition. It MUST also refuse a gate decision without a transition for any
  gate other than the edgeless release gate (FR-054). Source: REQ-5, IR-081.
- **FR-017**: Validate MUST report, as one error finding, a gate decision in the record whose transition the flow
  doesn't declare. It MUST report a gate decision without a transition for a gate on an edge as FR-063 says. A
  decision for one edge through a gate MUST NOT authorise another edge through it. Source: REQ-5, RULE-35, IR-081.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C3): a missing transition is FR-063's warning, not an error. History:
  "Validate MUST report, as one error finding, a gate decision in the record whose transition the flow doesn't
  declare, or a gate decision without a transition for a gate on an edge."

**Several chosen options and a carry-forward disposition (AP-3)**

- **FR-018**: `design_decision` MUST gain two optional fields, a minor bump. `chosen_options` lists the options the
  decision chose, each a non-blank name, at least one and each once. `carry_forward` is the carry-forward
  disposition, `{version, evidence}`: the version the decision carries evidence onto and the evidence ids it
  carries, at least one and each once. Evidence the decision doesn't list isn't carried. Release packaging reads
  it in Phase 4 (IR-053), and spec 013's carry-forward candidates are what a user picks from. Source: REQ-6,
  IR-084, owner 2026-11-28.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C7, checklist API CHK004): the names and the disposition's content are
  set here. History: "`design_decision` MUST hold several chosen options and a carry-forward disposition, with field
  names this spec's plan picks, as optional fields: a minor bump."
- **FR-019**: The writer and the reader MUST keep both through a write and a read, and the migrate reference test
  MUST still pass. Source: REQ-6, IR-084.

**Recording a provisional approval (AP-4)**

- **FR-020**: The provisional step of a staged gate MUST be `flow.transition` with a `version` and no `approval`. It
  MUST be refused without `version` and refused with an `approval`. Source: REQ-7, spec 001 FR-014.
- **FR-021**: The step MUST be refused unless every fast check for that version passed and is current, their input
  fingerprints matching. The refusal MUST name the check to run in `next_actions`. FR-070 defines the set of checks,
  its empty case and a missing result. Source: REQ-7, `docs/design-plan.md:621`, RULE-05.
- **FR-022**: On success the engine MUST write one provisional decision with `channel: auto` that cites the evidence
  it relied on. Source: REQ-7, `docs/contract/flow.md#decided-2026-11-27-one-transition-tool`.
- **FR-023**: The step MUST be idempotent per gate and version: a repeat writes nothing and returns the existing
  decision while FR-070 still allows it. Source: REQ-7.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, security review SEC-004): a repeat returns the existing decision only under
  FR-070. History: "a repeat writes nothing and returns the existing decision."

**The approval scope (AP-5)**

- **FR-024**: Each human-gate approval MUST record the items it approved, each with its kind, id and fingerprint at
  approval time, and `gate_decision` MUST refer to `ApprovalScope` for it: a minor bump. The approval MUST cover every
  item of the kinds `concept`, `envelope`, `interface`, `joint`, `part`, `requirement`, `verification`, `variant` and
  `scores` (FR-058) that exists in the record at the approved version; the request names no items, and the user approves the gate as a whole. When no such item exists, the
  approval MUST record an explicit empty scope (FR-057). An approval whose record differs from the named version's
  sealed snapshot in a file its scope relies on MUST be refused with `approval.scope_version_mismatch`, naming each
  differing path and writing nothing. Those files are product.yaml's use case without its status and decision (the
  values the fingerprints read), requirements.yaml, interfaces.yaml, assembly.yaml, each part.yaml and the
  capabilities, materials and selection documents, compared by value; each part's model source; each project
  guideline file (a `*.yaml` file guideline discovery reads); and each file a record document cites. A cited file
  the snapshot doesn't hold differs while it exists now. A version the prototype sealed under hw/ holds no cited
  file, so each one it doesn't hold differs, and its finding says the record needs a new version. The decisions, the
  ledgers and the rest of product.yaml are not among them, so an approval's own decision and stage move never
  refuse a second approval on the same version. An approval whose scope is also incomplete is refused with
  `approval.scope_incomplete` first (FR-069), and these findings follow its own. Source: REQ-8, ADR-0019 §1,
  `docs/contract/flow.md#decided-2026-11-27-one-transition-tool`, `docs/contract/flow.md#decided-2026-11-28-stages-key-gates-and-the-freeze-digest`, owner 2026-12-03 (Q3),
  review r1 of PR #442 and review r1 of PR #783 (bead `bhn-3jiwa`), owner 2026-12-16 (legacy hw/ is not migrated).
  *Amended 2026-12-21 (owner, bead `bhn-g4zs0`).* A version the prototype sealed, a snapshot at record_version 1 or 2 under `hw/versions/` or elsewhere, is no longer upgraded in memory to bind an approval. The approval is refused with `approval.evidence_unavailable`, followed by the `evidence.prototype_sealed` finding that names the snapshot's `product.yaml`, and nothing is written. The upgrade rules (`benchhand_core.record.migrate.sealed`) are kept and unreferenced from the shipped path; the sentence above on a prototype version's cited files is historical.
- **FR-025**: An item's fingerprint MUST be computed by the one shared function `digest()` in
  `benchhand_core.record.evidence.fingerprints` (plan D6). For a concept, envelope, interface, joint or part it is
  `digest()` over the evidence service's per-domain fingerprints of that item, taken unchanged: the record's values per domain, with each relied-on file's SHA-256 under its path, and no
  modification time. Changed bytes and a moved file each change it. Source: REQ-9,
  `record/evidence/fingerprints.py:223-228`, `:513`, owner 2026-12-03 (Q3).
- **FR-026**: Making the fingerprint also cover the digest of the code that computed the evidence is NOT this spec's.
  It goes to `evidence-assessment` with a compatibility review. Source: REQ-9, owner 2026-11-28.
- **FR-027**: An approval's optional `manifest_sha256` sits beside the approval scope and is spec 005's (FR-027 to
  FR-030, capability `decision-manifest-hash`). This spec MUST keep the approval-scope contract open to it and MUST
  NOT define it. Source: D-31, `docs/design-plan.md:689`, spec 005.

**Changed since approval (AP-6)**

- **FR-028**: The engine MUST compute each approved item's `ApprovedItemState` from the record as read from disk:
  `approved` while its fingerprint matches the one recorded at approval, `changed_since_approval` otherwise, and
  `removed` when the item is no longer in the record (FR-056). A restored fingerprint returns an approval item to
  `approved`; that holds for approval scopes only, and spec 001's commitments keep their own sticky invalidation
  (FR-055). The fingerprint recorded at approval is the one in the item's baseline (FR-066), and an item that can't
  be fingerprinted is `unreadable` (FR-069). Source: REQ-10, ADR-0019 §2, `docs/contract/flow.md#approval-scope`, review round 1.
  Superseded by FR-067 (bead `bhn-px53.speckit.analyze`, review r1 of PR #330): `approved` while the fingerprint
  matches holds only when the selector adds nothing; an item the selector picks is `changed_since_approval`. History:
  the state followed the item's own fingerprint alone.
- **FR-029**: A change MUST NOT move the stage or `flow.stage`, and MUST NOT change the state of the other approved
  items or the validity of their evidence. Source: REQ-10, ADR-0019 §2.
  Superseded by FR-067 (bead `bhn-px53.speckit.analyze`, review r1 of PR #330): the other items keep their state
  only when the selector added none of them. History: "MUST NOT change the state of the other approved items" held
  without that condition.
- **FR-030**: `reapproval_scope`, a CEL expression in `flow.yaml`, MUST select the approved items a change affects,
  and the flow loader MUST check it at start. Source: REQ-11, ADR-0014, ADR-0019, D14.
- **FR-031**: An item of any of the nine kinds of FR-058 that the record holds now and its baseline's scope doesn't
  list, such as a new requirement or a first chosen `variant`, MUST NOT be a change to an approval. It MUST go
  through the current stage's checks and show at the next gate as an addition, and no earlier stage reopens. No kind
  is an exception. Source: REQ-12, ADR-0019 §4.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C6, checklist approvals CHK007): additions cover all nine kinds.
  History: "A new part, joint or interface MUST NOT be a change to an approval."
- **FR-032**: `gate_decision` MUST gain `evidence_sha256`, the evidence assessment's canonical digest at the
  decision, optional in the contract and always filled by the writer: a minor bump. Source: REQ-19, owner 2026-11-28.
- **FR-033**: An approval MUST bind to its gate, transition, version and `evidence_sha256`. An approval whose evidence
  digest no longer matches, after a reread from disk, MUST NOT authorise the advance, and FR-068 says what the
  unconfirmed list and the items show. Source: REQ-13, IR-060.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, security review SEC-002, checklist approvals CHK008): the digest governs the
  advance and the fingerprints govern the item states. History: "and the affected items MUST show as changed since
  approval."

**Confirmation at the next human gate (AP-7)**

- **FR-034**: The next human gate MUST list each `changed_since_approval` item with a diff of its values against the
  approved ones, and each addition (FR-031). The gate packet's "changed since approval" section on screen is the
  `gate-packet` capability's; this spec supplies the items and the diffs. Source: REQ-14, ADR-0019 §3,
  `docs/design-plan.md:563`.
- **FR-035**: Approving that gate MUST re-approve the listed items with their current fingerprints in the new
  decision, and each re-approved item MUST name its baseline decision in `reapproves` (FR-066). Source: REQ-14,
  ADR-0019 §3.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C5, checklist approvals CHK012): the citation is per item, of its
  baseline. History: "in the new decision, which MUST cite the decision that first approved them."
- **FR-036**: A freeze MUST be refused while any approved item is `changed_since_approval`, `unreadable` or an
  unconfirmed `removed`, or an evidence blocker (FR-068) is listed, after the entries its own decision confirms (this
  spec's FR-061), and the refusal MUST name each such item with `approval.unconfirmed`. Source: REQ-15, ADR-0019 §3,
  spec 001 FR-024 (removed there, owned here).
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C1, security review SEC-002 and SEC-003): unreadable items and evidence
  blockers refuse too, and the freeze decision confirms more than removals. History: "A freeze MUST be refused while
  any approved item is `changed_since_approval` or an unconfirmed `removed`, after the removals its own decision
  confirms (this spec's FR-061), and the refusal MUST name each such item."
- **FR-037**: A service MUST list the unconfirmed items, so `release-packaging` can refuse a release in Phase 4.
  Source: REQ-15, `docs/specs/decisions-approvals.md` Non-goals.
- **FR-038**: A flow test MUST show that a change to one approved item reopens only that item's approval, and that
  the next gate shows its diff. Source: REQ-16, `docs/design-plan.md:620`.

**Migrated decisions without a scope (AP-8)**

- **FR-039**: After a reload, the engine MUST find the migrated record's former gate approvals from the gate-key
  trace of FR-053, from the record alone, and MUST treat each as covering no items.
  It MUST NOT treat one as covering the whole stage. Source: REQ-17, ADR-0019 amendment 2026-11-27,
  `docs/contract/record-migration.md:137`, owner 003-Q4 (migrate deprecated), lead ruling D5.
  Lead ruling 2026-12-17 (bead `bhn-4no4a`, spec 012 review-gate finding F2): for the stage-order check of
  `flow.transition` only (spec 001 FR-018), a migrated gate approval that the trace finds passes the gate of the edge
  its trace names, so a migrated record past its first gate reaches its next human gate card. It still covers no
  items, stays unconfirmed until the next human gate's approval confirms it (FR-041), and a freeze stays refused
  until then (FR-042). An approval that the trace doesn't find, or a gate whose edge its trace doesn't name, still
  refuses with `flow.stage.unapproved`.
- **FR-040**: The next human gate's gate card MUST list those decisions, and only those, in its "migrated decisions"
  section. FR-064 governs the rest of the card. Source: REQ-17, owner 2026-11-28 (`docs/contract/flow.md#decided-2026-11-28-confirming-migrated-decisions`).
  Superseded by FR-064 (bead `bhn-px53.speckit.analyze`, review r1 of PR #330): "only those" covers the migrated
  decisions section, not the whole card. History: "The next human gate's gate card MUST list those decisions, and
  only those."
- **FR-041**: The user's approval at that gate through `flow.transition` MUST confirm them, and the decision it writes
  MUST list the migrated decisions it confirmed in its `confirms` field (FR-046). Source: REQ-17, owner 2026-11-28,
  owner 2026-12-03 (Q1).
- **FR-042**: A freeze MUST be refused while any migrated decision is unconfirmed, and the refusal MUST name each one.
  The unconfirmed-items service (FR-037) MUST list them too. Source: REQ-18, owner 2026-11-28
  (`docs/contract/flow.md#decided-2026-11-28-confirming-migrated-decisions`).

**Surfaces and boundaries**

- **FR-043**: This spec MUST define no MCP tool and no CLI command of its own. `flow.transition` is spec 001's tool,
  declared as a spec 011 descriptor whose input contract is FR-001's request. Its input validation, policy check,
  audit, provenance, cache and telemetry are spec 011's. FR-013's update is a library service of the writer. Source:
  spec 001 FR-052, spec 011, brief (owner 2026-11-28), owner 2026-12-03 (Q5).
- **FR-044**: Every refusal of the writer and the engine steps in this spec MUST be a finding with a stable code, the
  path and field it concerns, and a `next_actions` entry where a step can fix it, in spec 008's envelope. FR-072
  names the codes. Source: RULE-05, constitution I and V, spec 008.
- **FR-045**: The engine MUST NOT sign decisions or prevent a direct edit of `hw/decisions/`; validate reports a hand
  edit the contract or these rules refuse. Source: `docs/design-plan.md:176` (guidance, not security), D3, spec 001
  FR-018.

**Clarified 2026-12-03**

- **FR-046**: `gate_decision` MUST gain an optional `confirms`, with the name, shape and meaning of
  `design_decision.confirms`: the migrated decisions the approval confirms. It is a minor bump. The freeze check
  (FR-042) and the unconfirmed-items service (FR-037) MUST read `confirms` on a decision of either kind. Source: REQ-17,
  owner 2026-12-03 (Q1).
- **FR-047**: The record contract MUST allow an `approval` on a `void` gate decision, a loosening and a minor bump.
  Validate MUST report a `void` with an approval through channel `auto`. The writer MUST fill the approval on a VOID the
  user named and MUST leave it out on the engine's own VOIDs. Source: REQ-2, REQ-3, `docs/design-plan.md:176`, owner
  2026-12-03 (Q2).
- **FR-048**: The evidence service MUST gain `concept`, `envelope` and `joint` subjects, so every `ApprovedItemKind`
  has fingerprints. This is spec 007's work. Every existing subject's fingerprint MUST stay byte-identical, so REQ-9's
  compatibility review isn't triggered. AP-5's fingerprint work for those three kinds waits on spec 007's subject
  work. Source: ADR-0019 §1, REQ-9, owner 2026-12-03 (Q3).
- **FR-049**: The item fingerprint (FR-025) MUST be one shared computation that this spec's approval scopes and
  spec 001's commitment bases both use, and the unconfirmed-items service (FR-037) MUST be the one list that spec
  001's freeze reads. The approval scope stays whole, over the widened kinds of FR-058 (plan D6), and each commitment
  derives its named subset from its gate decision's scope (FR-060). Each spec keeps its own staleness rule (FR-055). Spec 001 adopts the shared function and the kinds in
  its task `bhn-o0p6`. Spec 001's re-confirmation act and its commitment records stay spec 001's. Source:
  ADR-0019, spec 001 FR-069 and FR-075, owner 2026-12-03 (Q4), review round 1.
- **FR-050**: A design-decision tool (write and update design decisions) is deferred to the Phase 3 typed record
  operations spec, epic `bhn-32ac`, which owns it as bead `bhn-qnui` (owner, 2026-12-03).
  The catalogue MUST list it as `record.write_decision` under `record-ops`, planned for Phase 3, with that owner. It
  will wrap FR-005's writer and FR-013's update. Source: IR-214, owner 2026-12-03 (Q5, and the record-ops ruling).

**Plan rulings 2026-12-03 (lead, D1 to D5)**

- **FR-051**: `gate_decision` MUST gain two optional decision ids that the engine fills: `relaxation`, the decision
  that set a gate's mode other than `ask` under a key-gates policy, and `accepts_intervals`, the decision that
  accepts the unproved between-sample intervals of FR-011. The full-check packet MUST stay in `evidence`. Validate
  MUST report a citation that names no decision, a decision that doesn't approve, or, for `accepts_intervals`, one
  on another version. It is a minor bump. Source: spec 001 FR-016 and FR-032, REQ-4, lead ruling D3.
- **FR-052**: A policy change MUST be recorded as a `design_decision` with a new optional `policy` scope: the
  policy file's sha256 before and after the change. It follows the pattern of `commits` and `accepts`: only a
  decision with this scope authorises a policy change, and only the one it names. It is a minor bump. Source:
  spec 001 FR-030, lead ruling D4.
- **FR-053**: `design_decision` MUST gain an optional trace of the prototype gate key, `migrated_gate {from, to}`,
  which keeps a migrated gate approval findable after a reload (FR-039). Only `record migrate` writes it, an
  exception to spec 001 FR-018 and FR-061 (the engine as the normal writer, through the write boundary) that
  `docs/contract/record-migration.md` documents. The engine only reads it. Any other write that adds, changes or
  removes the trace MUST be refused: a new decision or an update through the boundary with `flow.write.migrated_gate`,
  and a record-store save with `decision.migrated_gate`. A write that keeps the trace unchanged, such as a retitle,
  MUST succeed, and the decision stays unconfirmed until a decision confirms it (FR-041). It is a minor bump. Source:
  REQ-17, ADR-0019 amendment 2026-11-27, lead ruling D5, lead ruling on `bhn-snsr` Q4 (2026-12-03).
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, security review SEC-007, checklist data CHK006): an update that keeps the trace
  is allowed. History: "The engine only reads it, and the writer refuses it on any other write."
  *Amended 2026-12-21 (owner, bead `bhn-g4zs0`).* `record migrate` is removed from the CLI, so no shipped path writes `migrated_gate` any more. The field, the refusals above and the reads of a record that holds one stay as they are, for a record migrated before or by a future use of the kept migrate code (`benchhand_core.record.migrate`).

**Review round 1 (2026-12-03)**

- **FR-054**: The release gate, which sits on no edge (spec 001 FR-057), MUST be recorded as a gate decision with
  `gate: release`, `stage: release` and no `transition`. The writer MUST accept a new gate decision without a
  transition only for that gate, and refuses one for any other gate (FR-016). Validate MUST accept the release
  decision. A stored gate decision without a transition for another gate, a legacy one in the 2.0.0 shape, loads with
  FR-063's warning and never authorises an edge. Source: spec 001 FR-057, RULE-35, review round 1.
  Superseded by FR-063 (bead `bhn-px53.speckit.analyze`, review r1 of PR #330): validate warns on a legacy decision
  without a transition, and only new writes are refused. History: "The writer MUST accept it, and validate MUST
  accept it, only for that gate; a gate decision without a transition for any other gate is refused by the writer
  (FR-016) and reported by validate (FR-017)."
- **FR-055**: Each spec MUST keep its own staleness rule. An approval item returns to `approved` when its
  fingerprint matches again (FR-028). A spec 001 commitment stays invalidated after a byte restore until the owner
  re-confirms (spec 001 FR-069), which is deliberate. This spec MUST NOT change that rule. Until spec 001's task
  `bhn-o0p6` lands, its commitments keep their current basis items and hashes. Source: spec 001 FR-069,
  ADR-0019, review round 1, lead ruling D6.
- **FR-056**: An approved item that is no longer in the record MUST have state `removed`, with no current
  fingerprint. It MUST count as unconfirmed (FR-037) and block a freeze (FR-036). The next human gate MUST list it as
  a removal, and approving that gate MUST confirm the removal explicitly in the new decision, which cites the original.
  The confirmed removal MUST clear the freeze blocker. A removal that no effective decision later than the item's
  baseline lists in `removes` (FR-059, FR-066) is unconfirmed, and the next human gate lists it and confirms it
  (FR-064). When that next human gate is a freeze, this spec's FR-061 orders it. Migration never produces `removed`.
  Source: ADR-0019 §2 and §3, REQ-15, review round 1, lead ruling D7.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C1, checklist approvals CHK013): an ordinary gate lists and confirms,
  and doesn't refuse. History: "A removal that no approving decision lists in `removes` (FR-059) is unconfirmed, and
  the next gate's step is refused like any unconfirmed item."
- **FR-057**: `ApprovalScope.items` MUST accept an empty list, which loosens `@minItems(1)`
  (`contracts/flow/flow.tsp:314`): a minor bump of `flow/flow`. A human-gate approval whose approved version holds no
  item of the kinds of FR-058 MUST record `scope` with an empty `items` list. A decision with an empty scope covers no items
  and needs no confirmation. A decision with no `scope` key is unscoped, a migrated or legacy decision (FR-039), and
  MUST stay distinguishable from it in validate, the item states and the unconfirmed list. Source: REQ-8, ADR-0019,
  review round 1.

**Plan rulings 2026-12-03 (lead, D6 and D7)**

- **FR-058**: `ApprovedItemKind` MUST gain `requirement`, `verification`, `variant` and `scores` beside `concept`,
  `envelope`, `interface`, `joint` and `part`. The ids follow spec 001's basis items: a requirement id for
  `requirement` and `verification`, `chosen` for `variant`, and a candidate id for `scores`. Their fingerprint is
  `digest()` over the item's value as spec 001's basis gives it. The change rides B1's single bump; there is no
  second bump. Source: owner 2026-12-03 (Q4), spec 001 FR-068 and FR-069, lead ruling D6.
- **FR-059**: `ApprovedItemStatus` MUST gain `removed` and `unreadable` (FR-069), and `ApprovedItemState.fingerprint`
  MUST be required except when the status is `removed` or `unreadable`, which have none. `ApprovedItem` MUST gain an
  optional `reapproves`, its baseline decision (FR-066). `gate_decision` MUST gain an optional `removes`, the
  `{kind, id}` of each removal the approval confirms. All ride B1's single bump of their file. Source: FR-056,
  lead ruling D7.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, security review SEC-003, critique C5): `unreadable` and `reapproves` added.
  History: "`ApprovedItemStatus` MUST gain `removed`, and `ApprovedItemState.fingerprint` MUST be required except
  when the status is `removed`, which has none."

**Review round 2 (2026-12-03)**

- **FR-060**: A commitment's basis MUST be the named subset of its gate decision's approval scope that spec 001
  FR-068 gives it, with each item's fingerprint taken from the scope: the brief, its `requirement` and
  `verification` items; the approach, `variant`, `scores` and `interface` items. A change to an item outside a
  commitment's subset, such as an interface edit, MUST NOT invalidate it; it still changes that item's state in
  the scope (FR-028). Freeze and issue keep their sealed-file bindings (spec 001 FR-069), which the scope doesn't
  replace. Source: spec 001 FR-068 and FR-069, lead ruling D6, review round 2.
- **FR-061**: A freeze step MUST list every unconfirmed entry of FR-064, and the approving freeze decision MUST
  confirm every entry it listed, as FR-064 requires, in the same transaction as the freeze: changed items
  re-approved in its `scope`, removals in its `removes`, migrated decisions in its `confirms`, and an evidence
  blocker by its own `evidence_sha256`. Before the freeze check looks at what remains unconfirmed, it MUST apply the
  confirmations of the draft approval, the decision the step is about to write. It then checks what remains: any
  entry the decision doesn't confirm, and any `unreadable` item, still refuses it (FR-036, FR-042, FR-069). An entry
  the owner wasn't shown MUST NOT be confirmed (FR-065). One test MUST cover the order: an item approved at analysis
  and deleted before design freeze, a second, changed item, and a migrated decision are all confirmed by the same
  freeze decision, and the freeze goes through, with no human gate between. An entry that appeared after the listing
  refuses it with `approval.view_stale`. Source: ADR-0019 §3, REQ-15, review round 2, review r1 of PR #330.
  Superseded by analyze 2026-12-10 (bead `bhn-px53.speckit.analyze`, critique C1, checklist approvals CHK014): the freeze confirms what it listed,
  not only removals, so a freeze that is the next human gate can pass. Review r1 of PR #330 made its "MAY confirm" a
  MUST, matching FR-064, and put the three entries in one test. History: "A freeze step MUST list every
  unconfirmed item, removals included, and the approving freeze decision MAY confirm the removals it listed, in its
  `removes`, in the same transaction as the freeze. The freeze check MUST run after those confirmations, on what
  remains: a confirmed removal no longer blocks it, and any other change, any removal the decision doesn't list and
  any unconfirmed migrated decision still refuses it (FR-036, FR-042). A removal the owner wasn't shown MUST NOT be
  confirmed. A test MUST cover the order: an item approved at analysis and deleted before design freeze is confirmed
  by the freeze decision and the freeze goes through, while a second, changed item still refuses it."

**Analyze 2026-12-10**

- **FR-062**: The engine MUST resolve a request's target in this order. Source: critique C2, checklist API CHK002,
  reviews r1 and r2 of PR #330.
  1. **The release gate.** The edgeless release gate (FR-054) is the one target that sits on no edge, and the one
     exception to edge selection. A request with `to: release` at stage `release` MUST run as spec 001's release step
     (spec 001 FR-057) and never go through edge selection. The request MUST accept spec 001's release marker,
     `decision: {gate: release, status: approved}`, the one `decision` value besides `void`, so spec 001's release
     next action passes request validation unchanged (`specs/001-flow-engine-gate-policy/spec.md:215`, `:519`).
     FR-062 keeps the release target, not the old one-call approval: the release approval needs `listing_sha256`
     like every human-gate approval (FR-065). A release approval without it MUST be refused with
     `approval.view_stale` and the fresh `gate_view`, so the caller replays once (FR-073). A test MUST send the exact
     action of spec 001: it passes request validation, is refused with the fresh view, and its replay with the fresh
     digest passes.
  2. **A recorded step.** An approval of a staged gate's human step, a repeat of its provisional step (FR-023) and
     a user-named VOID (FR-010) MUST resolve against the recorded gate, transition and version first, when the gate's
     provisional decision on the request's `version` is recorded and has already advanced the stage. A request whose
     `to` equals the recorded transition's `to` resolves to that step. A request whose `to` names another stage has
     no recorded step and goes to step 3. In the hybrid fixture, once `layout_freeze`'s provisional step has moved
     `layout → parts`, its approval, its repeat and its VOID resolve to `layout_freeze` and `layout → parts`, not to
     the edge that leaves `parts`, which belongs to another gate.

     A provisional request without `to` is ambiguous when at least one recorded step matches it and more than one
     candidate matches in all. A candidate is either a
     repeat of a step already recorded on this version, or the first call for a gate on an edge that leaves the
     current stage, and a version that has advanced through several staged edges has one recorded candidate per
     step. An ambiguous request MUST carry `to`. Without it, the request MUST be refused with
     `flow.transition.target_ambiguous`, naming every candidate edge and writing nothing. A request that matches no
     recorded step is not covered here: step 3 selects among outgoing edges and gives its own refusal. Once `to` is given, the
     recorded step comes first as above. In the hybrid fixture, after `layout → parts` on version `v3`, a provisional
     request for `v3` with `to: parts` returns the existing `layout_freeze` decision and writes nothing. One with
     `to: detail` starts the `parts` gate's step on `parts → detail`, and one without `to` is refused. After `v3` has
     also moved `parts → detail`, a provisional request for `v3` without `to` is refused naming `layout → parts`,
     `parts → detail` and `detail → bom`. With `to: detail` it returns the recorded `parts → detail` decision, and
     with `to: bom` it starts the `detail` gate's step. B5 tests these requests.
  3. **Outgoing-edge selection**, only for a request with no recorded step. The candidates are the flow's declared
     edges that leave the current stage. With one candidate, `to` MAY be omitted and selects it. With two or more,
     `to` MUST name one, and a request without it MUST be refused with `decision.target_ambiguous`, writing nothing,
     with one `next_actions` entry per candidate stage. A `to` that names neither the recorded step nor a candidate
     MUST be refused with `decision.transition_undeclared` (FR-016).

  A test MUST cover each recorded-step call after the stage advanced, on the hybrid fixture's `layout_freeze`: the
  approval (B9), the repeat (B5) and the VOID (B2).
- **FR-063**: A gate decision for a gate on an edge that has no `transition`, as every gate decision written in the
  `record/decision` 2.0.0 shape has, MUST still load. Validate MUST report it as one warning,
  `decision.transition_missing`, naming the decision and its gate. It keeps its status in the gate's history and
  MUST authorise no transition: the engine MUST NOT infer its edge from its gate name, and an advance that needs that
  gate's approval needs a new decision with its transition. The writer still refuses a new gate decision without a
  transition (FR-016). Source: critique C3.
- **FR-064**: Every human gate MUST list every unconfirmed entry of FR-037: each `changed_since_approval` and
  `unreadable` item, each unconfirmed removal, each unconfirmed migrated decision and each evidence blocker
  (FR-068). A person's approval of that gate MUST confirm every entry it listed in its own decision: changed items
  re-approved in `scope` (FR-035), removals in `removes`, migrated decisions in `confirms`, and an evidence blocker
  by its own `evidence_sha256`. A human gate MUST NOT refuse because an entry is unconfirmed, except that a freeze
  checks what remains (FR-061), the release refusal reads the list (FR-037), and an `unreadable` item or an
  `incomplete_scope` entry refuses an approval (FR-069). It refuses a stale view (FR-065) and a missing evidence digest
  (FR-068). The gate card's "migrated decisions" section holds the migrated decisions alone (FR-040). A decision
  through channel `auto` confirms nothing, and every entry stays listed for the next gate with a person's approval. Source: critique C1, checklist approvals CHK013
  and CHK014.
- **FR-065**: The gate listing of FR-034, published as a `GateView` (FR-073), MUST carry `listing_sha256`, the
  sha256 of the canonical JSON (FR-025's `digest()`) of the whole view the user sees, every section included, with
  only `listing_sha256` itself left out. The view holds the gate id, the resolved transition `{from, to}` (none on
  the edgeless release gate), the version, the evidence digest (FR-068) and four typed sections that match the card:
  - `items`: each item `{kind, id, status, baseline?, fingerprint?, diff, truncated}`, with status `changed`,
    `added`, `removed` or `unreadable`. `baseline` is `{decision, version, fingerprint}`, the item's baseline
    decision (FR-066) with its version and fingerprint. It is present on a `changed`, `removed` and `unreadable`
    item and absent on an `added` one, which has no baseline, and no value is ever made up for it. `fingerprint` is
    the current fingerprint, absent on a `removed` or `unreadable` item. `diff` is the item's rendered diff as text,
    inline, so the caller needs no other source: baseline values against current values, an added or removed item
    against nothing, and for an `unreadable` item the file that doesn't read. Each `diff` is cut at a per-item cap
    that is a constant, so one record gives one view and one digest, and `truncated` is true when it was cut.
  - `migrated_decisions`: each unconfirmed migrated decision (FR-040, FR-042), by its id and its gate-key trace.
  - `evidence_blockers`: each evidence blocker (FR-068), by the decision it names and that decision's stored
    `evidence_sha256`.
  - `incomplete_scope`: each never-approved item that can't be fingerprinted (FR-069).

  A request that approves a human gate MUST carry the `listing_sha256` of the
  view the user saw. Inside the write boundary's lock span the engine MUST rebuild the view from the record as read
  there and compare the two digests. A request without it, or with one that differs, MUST be refused with
  `approval.view_stale`, writing nothing, and the refusal carries the fresh view and its digest (FR-073). Tests MUST
  cover an edit of an approved item after the view and before the request, a newly removed item, a newly listed
  migrated decision, a request for another edge through the same gate, a baseline that changed while the item's
  current fingerprint stayed the same, an `added` item that hashes with no baseline, and a change to the
  `migrated_decisions` list alone that changes the digest. Source: security review SEC-001, reviews r1 and r2 of
  PR #330.
- **FR-066**: An effective decision is a gate decision with status `approved` that no `void` withdraws, or a design
  decision with status `accepted`. Only an effective gate decision with a person's approval (channel `chat` or
  `app`), or an accepted design decision, confirms anything. Its `scope`, `removes` and `confirms` count. Those of a
  provisional, void, rejected, superseded or `auto` decision don't. An approved item's baseline is the
  highest-numbered such decision whose scope lists it: its state (FR-028) compares with that scope's fingerprint,
  and its diff (FR-034) with that decision's version. Each item a decision re-approves MUST name its baseline in
  `reapproves`, and an item approved for the first time has none. A `removes` entry confirms a removal only when its
  decision is later than the item's baseline, so an item that came back and was re-approved needs its next removal
  confirmed again. Source: critique C5, security review SEC-005, checklist approvals CHK012.
- **FR-067**: `reapproval_scope` MUST be checked and evaluated over the activation model that B1 adds to
  `contracts/flow/activation.tsp` (lead ruling 002-M11, bead `bhn-8pg19`). It has two variables: `item`, one
  approved item `{kind, id, fingerprint}` of the nine kinds, and `change`, a message whose `items` holds the
  `{kind, id}` of each item whose fingerprint differs from its baseline. It gives a `bool`, true when the change
  affects the item. An item's own fingerprint governs its state: an item whose fingerprint differs is
  `changed_since_approval` whatever the selector gives. The selector only adds: an item whose fingerprint matches is
  `changed_since_approval` when the selector gives true for it. An evaluation error for an item MUST make that item
  `changed_since_approval`, with the finding `approval.selector_failed` naming the expression and the item. Without
  a `reapproval_scope`, only the item's own fingerprint counts. The selector MUST run once per approval and once per
  gate view, over every approved item in scope, also when `change.items` is empty. An item it picked returns to
  `approved` once it gives false for the item and the item's fingerprint matches, as when the change that set it is
  undone. FR-028's fingerprint-only state, FR-029's "the other approved items keep their state" and SC-005's "exactly
  1 item" hold only when the selector added no item. Tests MUST cover that restore and an evaluation error with an
  empty `change.items`. Source: critique C4, security review SEC-002, checklists API CHK005 and approvals CHK006,
  review r1 of PR #330.
- **FR-068**: The evidence digest governs the advance and the item fingerprints govern the item states. When the
  `evidence_sha256` of the highest-numbered effective decision with a person's approval no longer matches the
  assessment's canonical digest after a reread, FR-033 applies, and the unconfirmed-items service MUST list an
  evidence blocker, `approval.evidence_changed`, naming the decision, whether or not an item's fingerprint changed.
  Items whose fingerprints changed are `changed_since_approval` by FR-028, and the stage stays (FR-029). The evidence
  mismatch itself changes no item's state. FR-067 still governs the selector's additions, and both can come from the
  same reread: an item the selector picks on that reread is `changed_since_approval` by FR-067, and the blocker is
  listed by this FR. A test MUST cover both on one reread. A freeze and the release refusal MUST refuse while the
  blocker is listed. The next human gate lists
  it, and that gate's approval, which records the current digest, clears it (FR-064). When spec 007 gives no current
  digest, as for a failed read (spec 007 FR-041 and FR-044: no partial digest), an approval MUST be refused with
  `approval.evidence_unavailable`, writing nothing, and the gate view has no `evidence_sha256`. Two cases stay apart:
  a decision with no stored `evidence_sha256`, a legacy one in the 2.0.0 shape, is accepted with FR-063's warning and
  gives no blocker; a decision whose stored digest was checked and matched gives no blocker and no warning. Source:
  security review SEC-002, checklist approvals CHK008, reviews r1 and r2 of PR #330.
- **FR-069**: An item the record holds whose fingerprint can't be computed, because a file it relies on doesn't
  read or its kind has no evidence subject yet (FR-048, bead `bhn-og48l`), MUST NOT be left out, or read as
  `approved` or as `removed`, and it gets the finding `approval.item_unreadable` naming the item and the path. An
  item with a baseline (FR-066) has state `unreadable`, with no fingerprint, and counts as unconfirmed (FR-037). An
  item that was never approved has no baseline, so it MUST NOT appear in `ApprovedItemState` with a made-up one. It
  goes in the gate view's separate `incomplete_scope` list, `{kind, id, path?}`. A human-gate approval MUST be
  refused with `approval.scope_incomplete`, naming each item and writing nothing, while an approved item is
  `unreadable` or `incomplete_scope` isn't empty. Once the file reads again, or its producer is available, the item's
  state follows FR-028 or it becomes an addition (FR-031), and the approval can be written. Tests MUST cover a
  refused first approval with an item in `incomplete_scope`, and its recovery once the producer is available. Source:
  security review SEC-003, checklist approvals CHK003, review r1 of PR #330.
- **FR-070**: The fast checks of FR-021 are the set `version.provisional_checks` of spec 001's activation (spec 001
  FR-014): the checks the pinned `checks_by_iteration` list selects for the staged gate. While that set isn't
  derived, the step MUST be refused with `approval.provisional_checks_unknown`. An empty set requires no check. Each
  check of the set MUST have a result in `version.fast_checks` that passed and is current. A check with no result,
  a failed one or a stale one MUST be refused with `approval.provisional_check`, naming it in `next_actions`. A
  repeat returns the existing provisional decision only while no `void` withdraws it and its set still passes and
  is current. A repeat after an input changed is refused as above. A repeat after a `void` on the same gate and
  version MUST be refused with `approval.provisional_voided`, naming the VOID. Source: security review SEC-004,
  checklist approvals CHK018.
- **FR-071**: A retitle's link rewrites outside `hw/decisions/` MUST publish in the decision's record transaction
  (plan D1). A refused retitle MUST leave every document it would rewrite byte-identical. After an interrupted
  publish, the transaction's recovery MUST give one of three outcomes. It gives matching file names, links and index,
  with the whole retitle or none of it. If a linked document was edited after the partial publish,
  recovery MUST instead leave the journal and every file untouched and refuse writes with `record.recovery_conflict`,
  naming the paths (spec 005 FR-081, `specs/005-record-model-extensions/spec.md:813-818`). A linked document
  edited after the retitle read it, and caught before publication, MUST give `flow.write.conflict` and keep the
  editor's change. No second journal or lock is added. Source: security review SEC-006, checklist data CHK008,
  review r1 of PR #330.
- **FR-072**: The new refusals and findings MUST use these codes, and the list holds only the codes the writer, validate
  and the engine steps produce. Input-shape errors are caught before the writer runs: an invalid request channel
  (`form` or `auto`) and a blank `by` or `quote` (FR-002) break the request contract, and spec 011's validation step
  refuses them with `chain.validation.argument_invalid` and the argument's JSON Pointer (spec 011 FR-035). Writer
  and validate: `decision.target_ambiguous` (FR-062), `decision.transition_undeclared` (FR-016, FR-062),
  `decision.transition_missing` (the writer's refusal of FR-016 and validate's warning of FR-063),
  `decision.evidence_digest_missing` (the writer's refusal of a gate decision with no evidence digest, FR-032),
  `decision.void_unmatched` (FR-010), `decision.void_auto` (FR-047), `decision.intervals_version` (FR-051),
  `decision.policy_scope` (FR-052), `decision.migrated_gate` (FR-053) and `flow.write.kind_changed` (an update
  that turns a decision into another kind). The existing `decision.approval_missing`,
  `decision.reference`, `decision.not_approving`, `flow.write.migrated_gate`, `flow.write.conflict` and
  `record.recovery_conflict` (FR-071) keep their meaning. Engine steps: `approval.provisional_version_missing` and
  `approval.provisional_approval_given` (FR-020), `approval.provisional_checks_unknown`,
  `approval.provisional_check` and `approval.provisional_voided` (FR-070), `approval.scope_incomplete` and
  `approval.item_unreadable` (FR-069), `approval.scope_version_mismatch` (FR-024), `approval.view_stale` (FR-065), `approval.unconfirmed` (FR-036, FR-042),
  `approval.evidence_changed` and `approval.evidence_unavailable` (FR-068), `approval.selector_failed` (FR-067) and
  `flow.transition.target_ambiguous` (FR-062, an ambiguous provisional request).
  Each boundary has its test in the row that owns it. B1's request-contract test refuses the four shape errors
  against the `TransitionRequest` schema that spec 011's validation applies. The real `flow.transition` chain test
  of those four cases is spec 001's, in bead `bhn-mol-g7o.16` under spec 001's B11, which creates the tool. Each
  writer, validate or engine code has its test in its own row. Source: checklist API CHK006, reviews r1 and r2 of
  PR #330.
  Superseded by bead `bhn-xuc` (AP-4, lead ruling 2026-12-12): FR-020's two refusals, a provisional step without
  `version` and one with an `approval`, get the codes `approval.provisional_version_missing` and
  `approval.provisional_approval_given`. History: the engine-step list began "`approval.provisional_checks_unknown`,
  `approval.provisional_check` and `approval.provisional_voided` (FR-070)" and named no code for FR-020.
- **FR-073**: The gate view MUST reach the caller through named contract surfaces. B1 adds `GateView` to `flow/flow`,
  `{gate, transition?, version, items, migrated_decisions, evidence_blockers, incomplete_scope, evidence_sha256?,
  listing_sha256}` (FR-065), and spec 001's `TransitionPayload` gains an optional `gate_view`, a `GateView`. That
  field is spec 001's, in bead `bhn-mol-g7o.16`, and `common/finding` doesn't change. Spec 001's human-gate next
  action, the `flow.transition` call with `needs_user` true that already names the transition to replay, MUST carry
  the view's `listing_sha256` in its `arguments`. The `flow.transition` result that offers it MUST carry the view in
  `gate_view`. The `approval.view_stale` refusal MUST carry the fresh view in `gate_view` and a replay next action
  whose `arguments` hold the fresh `listing_sha256`, so a chat caller can show the view again and replay it in one
  more call. This is a 0.x break of the provisional `flow/flow` request, which `docs/contract/versioning.md`
  announces with B1's bump. An approval that omits the digest is refused, and the refusal gives the digest. So a
  caller that sends only the approval, as spec 001's callers do today (spec 001 FR-013, FR-057), needs one replay.
  That includes the release next action of the stage check, which carries no view (FR-062 step 1). B9's service
  test MUST show the view, an edit after it, the refusal with the fresh view, the replay with the fresh digest, and
  the approval passing. The same sequence through the real `flow.transition` tool, with the view in
  `TransitionPayload.gate_view`, is bead `bhn-mol-g7o.16`'s test.

  A `GateView` can outgrow the chat surface even with each `diff` capped. Under spec 008's ordinary cut, next
  actions stay whole and only lists that a contract marks for slicing are cut (spec 008 FR-037, FR-039). On
  retrieval, an item or unmarked field that can't fit even in an empty part is replaced in that retrieved part with
  `envelope.part_unshowable`, and the part is lossy (spec 008 FR-049). So `items`, `migrated_decisions`, `evidence_blockers` and
  `incomplete_scope` MUST be marked for bounded retrieval under spec 008. Each item keeps its inline `diff`. A caller
  MUST assemble the whole view before it asks the user to approve, and MUST NOT offer the approval replay from a
  partial view. When a section can't be retrieved whole, the caller shows what it has and offers no approval. The
  engine can't see what the caller displayed. It returns `approval.view_stale` when the digest is missing or doesn't
  match the view it rebuilds (FR-065), and its other refusals, such as FR-069's, still apply, so the no-replay rule
  binds the caller. The chain case of
  a view that is too large, cut on the first call and then fetched whole before the approval, is bead
  `bhn-mol-g7o.16`'s test. Source: reviews r1, r2 and r3 of PR #330.

### Key Entities

- **Decision record**: one `hw/decisions/DR-###-<slug>.md` file; a gate decision or a design decision. Its number is
  its identity and never changes; its slug follows its title.
- **Decision index**: `hw/decisions/index.md`, derived from the decisions on every write; never read as a decision.
- **Transition request**: what `flow.transition` takes: target stage, version, an optional `void` or spec 001's
  release marker (FR-062), the approval and the listing digest (FR-065).
- **Approval**: channel (`chat`, `app` or `auto`), who decided and the quoted words.
- **Transition**: the `from` and `to` stages of a declared flow edge that a gate decision approves.
- **Approval scope**: the approved items of a human-gate decision, each with kind, id and fingerprint: every item of
  the nine kinds of FR-058 in the record at the approved version. A hybrid-profile commitment's basis is its named
  subset of this scope (FR-060).
- **Approved item state**: an approved item now: `approved`, `changed_since_approval`, `removed` or `unreadable`,
  with its current fingerprint (none when removed or unreadable) and its baseline decision (FR-066).
- **Addition**: an item that didn't exist at the approval; shown at the next gate, not a change.
- **Evidence digest**: `evidence_sha256`, the assessment's canonical digest at the decision.
- **Migrated gate approval**: a prototype gate decision that migrate turned into a design decision; covers no items
  until a later decision lists it in `confirms`.
- **Unconfirmed items**: the changed and unreadable items, the unconfirmed removals, the migrated gate approvals and
  the evidence blockers that no later human gate has confirmed (FR-064).
- **Gate listing**: what a human gate shows, published as a `GateView` with its `listing_sha256`. The human-gate
  next action and the request that approves the gate carry that digest, and a stale one is refused with the fresh
  view (FR-065, FR-073).
- **Incomplete scope**: the never-approved items that can't be fingerprinted, listed in the gate view apart from the
  item states. While it isn't empty, an approval is refused (FR-069).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In the flow end-to-end test, 100% of decision files are written by the writer; 0 are written by hand
  or by the agent.
- **SC-002**: 100% of the ported oracle write, numbering and index cases of `test_decision_records.py` pass against
  the version 3 shape, and every refused write leaves `hw/decisions/` byte-identical.
- **SC-003**: 100% of written gate decisions carry `evidence_sha256`, every one except the edgeless release decision
  (FR-054) carries its transition, and every human-gate approval carries its approval scope.
- **SC-004**: 0 provisional decisions are written for a version with a failing or stale fast check, and a repeated
  step writes 0 files.
- **SC-005**: In the REQ-16 flow test, with no `reapproval_scope` adding items, changing 1 of N approved items marks
  exactly 1 item `changed_since_approval`, and `flow.stage` is unchanged. Superseded by FR-067 (bead
  `bhn-px53.speckit.analyze`, review r1 of PR #330): the count holds only when the selector adds nothing. History:
  the criterion had no selector condition.
- **SC-006**: 0 freezes go through while an item or a migrated gate approval is unconfirmed, and every refusal names
  each unconfirmed item.
- **SC-007**: After a retitle, 0 links in the record or the index point at the old file name, and after a rewrite the
  decision keeps its number.
- **SC-008**: The IR-060, IR-081, IR-084, IR-214 and IR-240 tests named in `docs/specs/decisions-approvals.md` pass.
- **SC-009**: Every contract change is recorded by the contract check with the bump this spec names: minor for
  `record/decision`, and the provisional rule for `flow/flow`.
- **SC-010**: A migrated reference record still validates after every contract change in this spec.

## Dependencies and boundaries

- **Tool contract and middleware (spec 011)**: first in dependency order. It owns the descriptor of `flow.transition`
  and the middleware chain. This spec supplies the request contract only.
- **Flow engine and gate policy (spec 001)**: owns the loader (FE-1), the interpreter and its refusals (FE-4), the
  VOID cascade (FE-6), the freeze (FE-12), the write boundary (FR-061), gate modes and the hybrid profile's
  commitments (FR-068 to FR-075). It calls this spec's writer and reads its item states. Its freeze calls FR-036 and
  FR-042. Under the hybrid profile its commitment staleness reads this spec's item fingerprint, item states and
  unconfirmed-items service, and a commitment's basis is its gate decision's approval scope (FR-049). Task-edge
  candidate: spec 001's commitment-staleness task consumes this spec's unconfirmed-items service task.
- **Record model extensions (spec 005)**: owns `manifest_sha256` (FR-027 there), which sits beside this spec's
  approval scope; its profile recorder writes through this spec's writer.
- **Project storage (spec 003)**: owns the record paths, the `hw/` to `design/` rename (`bhn-aef`) and version
  snapshots, which a diff against an approved version reads.
- **Record validation and evidence (spec 007)**: owns the evidence assessment, its fingerprints and its digest. FR-026
  goes there. It adds the `concept`, `envelope` and `joint` subjects of FR-048, keeping every existing fingerprint.
  Task-edge candidate: this spec's per-item fingerprint task (AP-5) consumes spec 007's new-subjects task.
- **Result envelope and guidance (spec 008)**: owns the envelope, findings and `next_actions` this spec's refusals use.
- **Rules pipeline (spec 002)**: compiles `reapproval_scope` as it compiles the flow's other CEL.
- **Gate packet (Phase 3), change impact, design recheck (IR-087), release packaging (Phase 4)**: read what this spec
  records; not specified here.

## Assumptions

- A-1: The code writes `hw/decisions/` until bead `bhn-aef` renames the folder; nothing here depends on the name.
- A-2: Contract bumps follow `docs/contract/versioning.md`. Every `record/decision` change here is an optional field
  or a loosening: a minor bump, with no migrate row.
- A-3: The prototype oracle under `reference/` defines the writer's behaviour where the version 3 shape allows; MADR
  front-matter names and the `gate: {from, to}` key are replaced by the version 3 shape.
- A-4: A deleted approved item is `removed` (FR-056), never `approved`; the next gate confirms the removal
  explicitly.
- A-5: The diff of FR-034 compares the item's values in the sealed version the approval names with its values now.
- A-6: Link rewriting covers the record's Markdown links and decision citations in record documents and the index;
  text outside them is left alone.
- A-7: Former gate approvals are found from the migrated record alone, through the gate-key trace that `record
  migrate` writes (FR-053). Migrate is deprecated; this is its one change here.
- A-8: Phases: the writer, contracts and item states are Phase 2; `flow.transition` is Phase 3 (spec 001); the
  release refusal is Phase 4.
- A-9: The design-decision tool `record.write_decision` (FR-050) is Phase 3 and belongs to the typed record
  operations spec (epic `bhn-32ac`); until it lands, design decisions are written by the library writer from tests and
  services only.
- A-10: Hybrid-profile commitments (spec 001) take their basis from the approval scope (FR-049); spec 001's commitment
  records keep their own shape.

## Existing beads

| Bead | Covers | Single task? |
|---|---|---|
| `bhn-e8i` AP-9 | FR-001 to FR-004 | Yes (S). The contract feature; lands first. |
| `bhn-pu2` AP-1 | FR-005 to FR-012, FR-047, FR-051, FR-052 | No (M): split numbering and index, request rules and approval, interval citation. |
| `bhn-uoi` update_decision | FR-013 | Yes, under AP-1's feature. |
| `bhn-pl62` rewrite keeps number | FR-006, FR-014 | Yes, under AP-1's feature, after `bhn-uoi`. |
| `bhn-ej4` AP-2 | FR-015 to FR-017 | Yes (S). |
| `bhn-ntv` AP-3 | FR-018, FR-019 | Yes (M, contract and reader). |
| `bhn-xuc` AP-4 | FR-020 to FR-023 | Yes (S). |
| `bhn-0mn` AP-5 | FR-024, FR-025, FR-027 | No (M): split the contract change from the per-item fingerprint; the latter waits on spec 007 (FR-048). |
| `bhn-cy7` AP-6 | FR-028 to FR-033 | No (M): split item states and `reapproval_scope` from the evidence-digest binding. |
| `bhn-3jc` AP-7 | FR-034 to FR-038, FR-049 | No (M): split the gate listing and re-approval from the freeze refusal and service. |
| `bhn-4ic` AP-8 | FR-039 to FR-042, FR-046, FR-053 | No (M): split finding the former approvals from confirmation and the freeze refusal. |

No other open bead without a `spec_id` belongs here. FR-026 has no bead; it is `evidence-assessment`'s. FR-048 is
spec 007's work. FR-050 is bead `bhn-qnui` under the typed record operations epic `bhn-32ac`, not this spec's. FR-043
to FR-045 are cross-cutting and land with the blocks above. Nothing is created or reparented before the tasks step.
