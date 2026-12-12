<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Analyze: Decisions and approvals

The analyze pass ran on 2026-12-10. It disposes of the plan critique (C), the plan and tasks security review (S), the
three requirement checklists (CHK), and the four `needs-analyze` items the tasks step left (T). The run has
`human_approvals=no`. The lead decided each open point and recorded it on the analyze bead
`bhn-px53.speckit.analyze`, and [Decisions taken here](#decisions-taken-here) lists them.

The low bead is `bhn-px53.1` ("012 lows"). It holds C8, the only P3, which was fixed anyway. Every P2 was fixed, so
none is deferred.

## Findings

| Source | Severity | Disposition |
| --- | --- | --- |
| C1 | P1 | Fixed: spec.md FR-056, FR-061 and FR-036 superseded, new FR-064. Every human gate lists every unconfirmed entry, and a person's approval confirms all of them. The freeze decision confirms everything it listed: changed items, removals, migrated decisions and evidence blockers. So a freeze that is the next human gate can pass. Tests: `bhn-3jc`, `bhn-gtik9`, `bhn-h9tl1` |
| C2 | P1 | Fixed: FR-002 superseded, new FR-062; data-model `TransitionRequest`. `to` may be omitted only when one declared edge leaves the current stage, and otherwise `decision.target_ambiguous`. The request takes channel `chat` or `app`, and `auto` is the engine's. Tests: `bhn-e8i` (contract), `bhn-pah5n` |
| C3 | P1 | Fixed: FR-017 superseded, new FR-063; data-model `transition`. A 2.0.0-shape on-edge gate decision without `transition` loads and gives the warning `decision.transition_missing`. It authorises no transition, and new writes stay strict. Test: `bhn-ej4` |
| C4 | P2 | Fixed: new FR-067; plan contract deltas and B1 row list the selector's activation model; data-model, research R6. `bhn-8pg19` no longer waits on its consumer. `bhn-cy7` type-checks the example once `bhn-efb0` lands, and its notes carry the `external_dependency` |
| C5 | P2 | Fixed: FR-035 and FR-059 superseded, new FR-066; research R5. The baseline is the latest effective person-approved decision that lists the item, and `ApprovedItem.reapproves` cites it per item. Tests: `bhn-cy7` (second change), `bhn-3jc` (mixed-source card) |
| C6 | P2 | Fixed: FR-031 superseded (additions over the nine kinds); research R4; US3 scenario 1; data-model state diagram. Tests: `bhn-0mn` (fixture excludes the other six kinds), `bhn-cy7` (a new requirement is an addition) |
| C7 | P2 | Fixed: spec.md Current state and plan sequencing name the 2.0.0 and 0.4.0 baselines, and FR-018 names `chosen_options` and `carry_forward {version, evidence}`. Tests: `bhn-3go9c`, `bhn-e8i` |
| C8 | P3 | Fixed with CHK018 (data): US1 scenarios renumbered 1 to 9. Recorded in low bead `bhn-px53.1` |
| SEC-001 | P1 | Fixed: FR-001 superseded, new FR-065. The listing carries `listing_sha256`, and the approving request carries it back. The engine rebuilds the listing inside the write boundary's lock span, and a missing or stale digest gives `approval.view_stale` with the rebuilt listing. Tests: `bhn-3jc` (edit after the listing), `bhn-gtik9` (a newly removed item), `bhn-h9tl1` (a newly listed migrated decision), `bhn-e8i` (field) |
| SEC-002 | P1 | Fixed: FR-033 superseded, new FR-067 and FR-068. The item's own fingerprint governs its state, the selector only adds, and an evaluation error marks the item changed. A digest-only change is an evidence blocker naming the decision, with no item marked. Tests: `bhn-cy7`, `bhn-s500q`, `bhn-570ki` |
| SEC-003 | P1 | Fixed: FR-059 superseded, new FR-069; plan Constitution V. A new status, `unreadable`, has no fingerprint. A fresh approval with such an item is refused with `approval.scope_incomplete` and recovers once the file reads. Tests: `bhn-0mn`, `bhn-cy7`, `bhn-e8i` |
| SEC-004 | P1 | Fixed: FR-021 and FR-023, new FR-070. The required set is `version.provisional_checks`; not derived refuses, empty needs no check, and a missing result refuses. A retry is rechecked, and one after a VOID is refused. Test: `bhn-xuc` |
| SEC-005 | P1 | Fixed: new FR-066. Only an effective decision with a person's approval confirms, and a `removes` entry counts only when it is later than the item's baseline. Tests: `bhn-570ki`, `bhn-h9tl1` |
| SEC-006 | P2 | Fixed: new FR-071. Test: `bhn-pl62` (interrupted publish, an edit of a linked note, a refused retitle), on the existing transaction and recovery |
| SEC-007 | P2 | Fixed: FR-053 superseded; plan D5; data-model. A write that adds, changes or removes the trace is refused, and one that keeps it, such as a retitle, succeeds. Tests: `bhn-tac25`, `bhn-pl62` |
| CHK002, CHK003 (API) | Fail | Fixed by FR-062 and FR-002 (C2) |
| CHK004 (API) | Fail | Fixed by FR-018 and FR-053 (C7, SEC-007) |
| CHK005 (API) | Fail | Fixed by FR-067 (C4) |
| CHK006 (API) | Fail | Fixed: new FR-072 names every new code; FR-044 points to it. Codes pinned in `bhn-pah5n`, `bhn-mmr4h`, `bhn-ej4`, `bhn-xuc`, `bhn-0mn`, `bhn-tac25` and the B7 to B10 tasks |
| CHK008 (API) | Fail | Fixed: data-model gate-decision table lists `removes` |
| CHK001 (approvals) | Fail | Fixed by research R4, US3 scenario 1 and the Q3 superseded note (C6) |
| CHK003 (approvals) | Fail | Fixed by FR-069 (SEC-003) |
| CHK006, CHK008 (approvals) | Fail | Fixed by FR-067 and FR-068 (SEC-002) |
| CHK007 (approvals) | Fail | Fixed by FR-031 (C6) |
| CHK010 (approvals) | Fail | Fixed: data-model state diagram, freeze line, unconfirmed items and gate listing; Key Entities |
| CHK012 (approvals) | Fail | Fixed by FR-035 and FR-066 (C5) |
| CHK013, CHK014 (approvals) | Fail | Fixed by FR-056, FR-061 and FR-064 (C1) |
| CHK018 (approvals) | Fail | Fixed by FR-070 (SEC-004) |
| CHK005 (data) | Fail | Fixed: the code-block edge case now agrees with A-6 and research R7 (left alone) |
| CHK006 (data) | Fail | Fixed by FR-053 (SEC-007) |
| CHK008 (data) | Fail | Fixed by FR-071 (SEC-006) |
| CHK014 (data) | Fail | Fixed: research R2 states the file-name rule under the store's `next_decision_id` |
| CHK018 (data) | Fail | Fixed: US1 scenarios renumbered (C8) |
| T1, `bhn-8pg19` selector model (ruling 002-M11) | needs-analyze | Fixed: plan contract deltas and B1 row, FR-067 (C4) |
| T2, `bhn-3jc` `approvals.all` clause | needs-analyze | Decided: not restored. The engine confirms the listed entries (FR-064), so the gate activation gets no `approvals` or `answer.confirms`. `bhn-3jc`'s acceptance supersedes the restore, and `bhn-efb0` has a note |
| T3, the B8/B10 split | needs-analyze | Accepted: plan B8 and B10 rows. B8 (`bhn-570ki`) finds migrated decisions by their trace and lists them (FR-042, list part), and B10 (`bhn-4ic`, `bhn-h9tl1`) builds the gate card and the refusal on it |
| T4, "five kinds" and the stale state diagram | needs-analyze | Fixed: research R4, clarification Q3 superseded note, data-model diagram and unconfirmed list (C6, CHK010) |

Counts: 7 critique findings fixed (C1 to C7), 1 P3 fixed and recorded in the low bead (C8), 7 security findings fixed
(SEC-001 to SEC-007), 21 failed checklist items fixed and re-marked pass, and 4 `needs-analyze` items disposed of (3
fixed, 1 decided). None are deferred or rejected.

## New FRs

FR-062 (request target and channel), FR-063 (legacy gate decisions without a transition), FR-064 (every human gate
lists and confirms), FR-065 (the listing digest), FR-066 (effective decisions, the baseline and `reapproves`), FR-067
(the selector's activation model and its rule), FR-068 (the evidence blocker), FR-069 (`unreadable` items), FR-070
(the provisional step's required set), FR-071 (retitle across documents) and FR-072 (finding codes).

Superseded in place, with their old wording under History: FR-001, FR-002, FR-017, FR-018, FR-023, FR-031, FR-033,
FR-035, FR-036, FR-053, FR-056, FR-059 and FR-061. FR-021, FR-028 and FR-044 gained pointers to the new FRs.

## Task beads changed

Acceptance extended, each with an "Analyze 2026-12-10" paragraph that names its FRs: `bhn-e8i`, `bhn-3go9c`,
`bhn-8pg19`, `bhn-tac25`, `bhn-pah5n`, `bhn-mmr4h`, `bhn-pl62`, `bhn-ej4`, `bhn-xuc`, `bhn-0mn`, `bhn-cy7` (with
an `external_dependency` note on `bhn-efb0`), `bhn-s500q`, `bhn-570ki`, `bhn-3jc`, `bhn-gtik9` and `bhn-h9tl1`. No
task or edge was added: every fix has an owning task.

## Decisions taken here

The analyze bead's note records each one.

- **C1.** An ordinary human gate confirms every entry it listed and never refuses for an unconfirmed one. A freeze
  confirms what it listed, then checks what remains. A separate confirmation step before the freeze was not chosen.
- **C2.** An omitted `to` is valid only with one candidate edge. The request refuses `auto`.
- **C3.** A gate decision in the 2.0.0 shape without a transition gives a warning, not an error, and authorises no
  transition.
- **SEC-001.** The request gains `listing_sha256`. The decision doesn't store it.
- **SEC-002.** The selector can only add changed items. An evaluation error marks the item changed. Only the latest
  person-approved decision's digest is checked, so earlier approvals don't pile up blockers.
- **SEC-003.** `unreadable` is its own status. Before `bhn-og48l`, concept, envelope and joint items are
  `unreadable`, so a record holding one can't get a gate approval until spec 007's subjects land. `bhn-6m8f0`, the
  real-record run, already waits on `bhn-og48l`.
- **SEC-004.** An empty required set needs no check. A retry after a VOID on the same version is refused, not
  re-provisioned.
- **SEC-005.** A superseded design decision confirms nothing. The superseding decision has to repeat its
  confirmations.
- **C7.** `carry_forward` is `{version, evidence}`, the evidence ids a decision carries onto a version. Spec 013's
  candidates are the input, and release packaging reads it in Phase 4.
- **T2.** The `approvals.all(... answer.confirms(i))` example clause stays out.

## Review r1 (PR #330)

An independent review of the analyze, on 2026-12-10 at `f6059a61`, returned BLOCK with 10 P1 and 3 P2 findings. The
lead ruled each one, and the fixes follow those rulings. The owner cut security to resilience, so each fix guards
against a crash, bad input or an ordinary concurrent edit, and none adds tamper-proofing.

| Finding | Ruling | FR or row changed |
| --- | --- | --- |
| P1, FR-062 rejects spec 001's `to: release` | `to: release` stays, as the one edgeless target and the one exception to edge selection. Spec 001's caller and replay contract (001 `spec.md:215`, its FR-057) stays unchanged | FR-062 step 1; data-model `to`; `bhn-pah5n` |
| P1, current-stage edge selection breaks a staged gate's continuation | An approval, a provisional repeat or a user VOID whose gate's provisional step already advanced the stage resolves against the recorded gate, edge and version first. Only a request with no recorded step falls through to edge selection | FR-062 steps 2 and 3; plan B2, B5 and B9 rows. Tests on the hybrid `layout_freeze` (`layout → parts`): the approval in `bhn-3jc`, the repeat in `bhn-xuc`, the VOID in `bhn-pah5n` |
| P1, the digest doesn't bind the whole view (SEC-001) | `listing_sha256` is `digest()` over the canonical view: gate, resolved edge, version, each entry with its baseline id and diff identity, the incomplete scope and the evidence digest. An entry with no fingerprint is encoded by its status | FR-065; data-model `GateView`. Tests in `bhn-3jc`: another edge through the same gate, a changed baseline with the same current fingerprint |
| P1, the digest has no caller contract | The view is a `GateView` in `flow/flow`. Spec 001's human-gate next action carries `listing_sha256` in `arguments`, and `TransitionPayload.gate_view` carries the view, also the fresh one on `approval.view_stale`. `common/finding` doesn't change. An approval-only caller now needs one replay, a 0.x break | New FR-073, and FR-065. Plan contract deltas (`GateView`, `TransitionPayload.gate_view`, owner B1), B1 and B9 rows. Data-model and quickstart section 6. The end-to-end test is in `bhn-3jc` and the contract tests in `bhn-e8i`. Spec 001 follow-up below |
| P1, C1 still conflicts (D7, FR-040, FR-061) | D7's bullet superseded. FR-040's "only those" is the card's migrated decisions section, and FR-064 governs the rest. FR-061's "MAY" is a MUST, and the freeze applies the draft approval's confirmations before it checks what remains | Plan D7, FR-040, FR-061 and FR-064. Checklist approvals CHK015 and CHK016. One combined test in `bhn-gtik9` |
| P1, the selector's state and evaluation rules conflict (SEC-002) | The selector runs once per approval and once per view, over every item in scope, also when `change.items` is empty. The fingerprint-only and exactly-one guarantees hold only when the selector added nothing | FR-067; FR-028, FR-029 and SC-005 superseded; research R6 superseded; data-model selector. Restore and evaluation-error tests in `bhn-cy7` |
| P1, no outcome when the assessment gives no digest | No current digest is the refusal `approval.evidence_unavailable`, with no write. A legacy decision with no stored digest is accepted with FR-063's warning, apart from a digest that was checked and matched | FR-068; FR-072; data-model `GateView`. Tests in `bhn-s500q` |
| P1, a never-approved unreadable item needs a made-up baseline | It goes in the view's separate `incomplete_scope` list, never in `ApprovedItemState`, and the approval is refused while that list isn't empty | FR-069 and FR-064. Plan contract deltas: `GateView.incomplete_scope`, and `ApprovedItemState.decision` stays required. Plan B6 row and Key Entities. Tests in `bhn-0mn` |
| P1, retitle recovery omits the conflict outcome (SEC-006) | A third outcome: a linked document edited after a partial publish leaves the journal and every file untouched, refused with `record.recovery_conflict` (005 `spec.md:813-818`). `flow.write.conflict` stays for an edit caught before publication | FR-071; FR-072. Test in `bhn-pl62` |
| P1, FR-072's request codes can't be delivered | Spec 011's validation catches the shape errors with `chain.validation.argument_invalid` and the argument's pointer. FR-072 lists only the writer's, validate's and the engine steps' codes | FR-072 (`decision.request_channel` and `decision.request_blank` dropped); plan B1 row; quickstart section 1. Tool-boundary test in `bhn-e8i`; `bhn-pah5n` superseded |
| P2, obsolete sequencing reads as current | Moved under History, and the one-bump rule kept | plan "Sequencing `record/decision`"; research R8 |
| P2, the legacy read still reads as release-only | FR-054 and CHK010 state FR-063's split: a new write is refused, and a legacy decision loads with a warning and authorises no edge | FR-054; checklist API CHK010; checklists approvals CHK015, CHK016 |
| P2, the supersession markers omit the bead | Every analyze marker names bead `bhn-px53.speckit.analyze`, and the r1 markers take the form `Superseded by FR-0xx (bead …)` | every marker in `spec.md`, `plan.md`, `research.md`, `data-model.md` and the checklists |

New FR: FR-073 (the gate view's contract surfaces and the caller). Changed in place: FR-062, FR-064, FR-065, FR-067,
FR-068, FR-069, FR-071 and FR-072, all new in this PR. Superseded, with the old text under History: FR-028, FR-029,
FR-040, FR-054, SC-005, plan D7, research R6, research R8, the plan's sequencing rules, checklist API CHK010 and
checklist approvals CHK015 and CHK016. FR-061's live text took "MUST" in place of "MAY".

Task beads changed, each with an "Analyze r1 2026-12-10" paragraph after the old text: `bhn-e8i`, `bhn-pah5n`,
`bhn-xuc`, `bhn-3jc`, `bhn-gtik9`, `bhn-cy7`, `bhn-s500q`, `bhn-0mn` and `bhn-pl62`. No task or edge was added.

## Review r2 (PR #330)

A second independent review, on 2026-12-10 at `947718b0`, returned BLOCK with 5 P1 findings and closed eight of the
13 r1 findings. The lead ruled each one, and the fixes follow those rulings, under the same resilience-only rule as
r1.

| Finding | Ruling | FR or row changed |
| --- | --- | --- |
| P1, spec 001's release action fails request validation before it can be refused | The request accepts spec 001's release marker `decision: {gate: release, status: approved}` (001 `spec.md:519`). FR-062 keeps the release target, but the approval still needs `listing_sha256`. A release approval without it is refused with `approval.view_stale` and the fresh `gate_view`, so one replay follows, the 0.x break FR-073 states | FR-062 step 1, FR-001 superseded, FR-073; data-model `decision`; plan contract deltas and B1 and B9 rows; quickstart sections 1 and 6. Tests: the exact action passes request validation in `bhn-e8i`, and its refusal and replay in `bhn-3jc` |
| P1, recorded-step priority can't tell a retry from the next gate's first call | A provisional request without `to` is ambiguous when it can be a retry of a step recorded on this version or the first call for another outgoing gate. It must carry `to`, and without it is refused with `flow.transition.target_ambiguous`, naming both candidate edges and writing nothing. With `to`, recorded-step priority applies as r1 ruled | FR-062 step 2 (a `to` for another stage now goes to step 3), FR-072; data-model `to`; plan B5 row; quickstart section 4. Test in `bhn-xuc`: after `layout → parts`, `to: parts` returns the old decision, `to: detail` starts the new step, and no `to` is refused |
| P1, `GateView` can't represent the whole card | Four typed sections that match the card: `items` (status `changed`, `added`, `removed` or `unreadable`, no `baseline` on `added`, the rendered diff inline under a per-item cap with `truncated`), `migrated_decisions`, `evidence_blockers` and `incomplete_scope`. `listing_sha256` is the sha256 of the canonical JSON of the whole view | FR-065 and FR-073; data-model `GateView` and gate listing; plan `GateView` delta and B1 and B9 rows. Tests: the shape in `bhn-e8i`; an added item hashing with no baseline and a change to the migrated decisions alone changing the digest in `bhn-3jc` |
| P1, the evidence and selector rules conflict on one reread | The evidence-digest mismatch itself changes no item's state. FR-067 still decides the selector's additions, and both can come from the same reread | FR-068; plan B7 row; quickstart section 5. Test of both on one reread in `bhn-s500q` |
| P1, the tool-boundary tests are assigned before the tool exists | The request, `GateView` and service tests stay in B1 and B9. Publishing `TransitionPayload.gate_view` and the real chain tests are spec 001 B11's, in bead `bhn-mol-g7o.16`, which the lead filed. The lead also moved r1's four `flow.transition` shape-error cases there, and B1 keeps them as a request-contract test | FR-072, FR-073; plan `TransitionPayload` delta owner and B1 and B9 rows; quickstart sections 1 and 6; For other specs. `bhn-e8i` and `bhn-3jc` drop the chain tests, and `bhn-mol-g7o.16` gains the four shape-error cases |

Changed in place, all new in this PR: FR-062, FR-065, FR-068, FR-072 and FR-073. Superseded, with the old text under
History: FR-001's `decision`. No new FR.

Task beads changed, each with an "Analyze r2 2026-12-10" paragraph after the old text: `bhn-e8i`, `bhn-xuc`,
`bhn-3jc` and `bhn-s500q`, and spec 001's `bhn-mol-g7o.16`. No task or edge was added.

## Review r3 (PR #330)

A third review, on 2026-12-10 at `b556407a`, closed the five r2 findings and returned BLOCK with 2 new P1 findings.
The lead fixed both directly.

| Finding | Ruling | FR or row changed |
| --- | --- | --- |
| P1, FR-062 assumes at most one recorded candidate, but a version that moved through two staged edges has two | A provisional request without `to` is ambiguous whenever more than one recorded or outgoing candidate matches. It is refused with `flow.transition.target_ambiguous`, naming every candidate. The explicit `to` keeps recorded-step priority | FR-062 step 2; plan B5 row. Test in `bhn-xuc`: after `layout → parts` and `parts → detail` on `v3`, no `to` is refused naming three edges, `to: detail` returns the recorded decision and `to: bom` starts the `detail` gate's step |
| P1, a `GateView` larger than spec 008's result bound can be cut while its replay action survives | The four sections are marked for bounded retrieval under spec 008, and each item keeps its inline `diff`. The caller assembles the whole view before asking for approval and never offers the replay from a partial view. The digest binds the whole view, so a partial one can't be approved | FR-073. The chain case of a view too large for one result is in `bhn-mol-g7o.16` |

A delta check of the fix found two wording contradictions, both fixed directly. Step 2's ambiguity rule now applies only when a recorded step matches, so a choice between outgoing edges alone keeps step 3's `decision.target_ambiguous`. FR-073 no longer claims the engine can detect a partial display; it refuses a missing or mismatched digest, and the no-replay rule binds the caller. A second delta check corrected two more phrases. FR-073 now gives `approval.view_stale` for a missing or mismatched digest without excluding FR-069's refusals, and it places spec 008's `envelope.part_unshowable` in a retrieved part, apart from the ordinary cut.

Changed in place: FR-062 and FR-073. No new FR, and no FR superseded.

## Checklists

| | Before | After |
| --- | --- | --- |
| Pass | 32 | 53 |
| Fail | 21 | 0 |

`api.md` went from 9 pass and 6 fail to 15 pass, `approvals.md` from 10 and 10 to 20, and `data.md` from 13 and 5 to
18. `requirements.md` stays all pass.

## For other specs

- **Spec 002, `bhn-efb0`**: the selector scope reads `item` and `change` from `bhn-8pg19`'s model (FR-067). The
  `approvals.all(... answer.confirms(i))` example clause won't be restored. A note on the bead records this.
- **Spec 001, `bhn-bdbzh`** (fills `UnconfirmedDecisions` from `bhn-570ki`): the service now also lists evidence
  blockers and `unreadable` items (FR-068, FR-069). Whether the activation's `unconfirmed_decisions` carries an
  evidence blocker's decision id is spec 001's call. The freeze check of FR-036 refuses on it either way.
- **Spec 001, FE-4 (`bhn-fcc`)**: `flow.transition` resolves its target by FR-062: `to: release` first, then a
  staged gate's recorded step, then the edges that leave the current stage. On an approving request, the
  interpreter's write boundary calls this spec's view rebuild inside its lock span (FR-065). Callers change: an
  approval that omits `listing_sha256` is refused with `approval.view_stale`, and the refusal gives the digest. So
  the existing approval-only caller, the release next action of the stage check included, needs one replay. This is
  a 0.x break of the provisional request (FR-073). The request accepts the release action's `decision: {gate:
  release, status: approved}` unchanged, and an ambiguous provisional request without `to` is refused with
  `flow.transition.target_ambiguous` (FR-062, review r2).
- **Spec 001, `bhn-mol-g7o.16`** (filed by the lead, review r2, under spec 001's B11): spec 001's `flow/transition`
  `TransitionPayload` gains an optional `gate_view`, a `GateView` from `flow/flow` (B1), and its human-gate next
  action carries `listing_sha256` in `arguments`. The `approval.view_stale` refusal carries the fresh view in
  `gate_view` and a replay next action with the fresh digest (FR-073). The bead owns the chain tests through the real
  `flow.transition` tool: the view, a stale edit, the refusal and the replay, and spec 011's
  `chain.validation.argument_invalid` for channel `form`, channel `auto`, a blank `by` and a blank `quote` (FR-072).
  The plan's contract deltas name it as the field's owner.
- **Spec 007**: until it files the concept, envelope and joint subjects task that `bhn-og48l` waits on, records
  holding those kinds can't get a human-gate approval (FR-069). The lead still has to file that task, as the tasks
  step reported.
