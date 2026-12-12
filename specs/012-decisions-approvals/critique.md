<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Critique: Decisions and approvals

**Verdict: Proceed with updates before implementation.** Keeping the stage in place when one item changes solves IR-060 without discarding valid approvals. The next gate needs a way to finish confirmation, and analyze needs to settle which request and record bind that confirmation.

Reviewed 2026-12-10: the [spec](spec.md), [plan](plan.md), [data model](data-model.md), [research](research.md), [quickstart](quickstart.md), requirement checklists and live spec task beads. This is a design and task review, not verification of the feature.

## Findings

### C1 (P1, product and engineering): The next human gate can be a freeze with no path to approval

FR-034, FR-035 and FR-040 to FR-041 put confirmation at the next human gate. FR-061 lets freeze confirm only removals and still refuses a changed item or unconfirmed migrated approval. `bhn-gtik9` tests the refusal, and `bhn-h9tl1` assumes a separate human gate. Neither defines how the user gets past the refusal when freeze is next. FR-056 also leaves it unclear which ordinary gates refuse rather than confirm.

Specify the preceding confirmation step or explicitly broaden what a freeze may confirm. Give the refusal a callable next action and test both a changed item and a migrated approval with no intervening human gate. Keep the requirement that the user sees each item before confirming it.

### C2 (P1, product and engineering): The request does not select a unique step

FR-001 makes `to` optional. FR-017 says approving one edge through a shared gate cannot approve another, and `data-model.md:17` describes an omitted `to` as a step on the current gate. Those rules don't say when the caller has to name the target or how an omitted target selects a step. `bhn-e8i` and `checklists/api.md:25` do not settle it.

Define the target rule for ordinary edges, gates with multiple edges and edgeless steps. Refuse ambiguous requests without writing a decision and name the missing target in `next_actions`. Pin request channels to `chat` and `app` in the generated request; reserve `auto` for the engine (FR-002, FR-009).

### C3 (P1, engineering): An additive contract change can invalidate existing gate records

FR-015 leaves `transition` optional for compatibility, but FR-017 and FR-054 reject its absence from every on-edge gate decision. The pre-012 contract has no `transition`; FR-039 and FR-053 address prototype gate approvals converted to design decisions, not existing on-edge `kind: gate` records. SC-010 tests the migrated reference record only.

Specify an upgrade or legacy-read path for existing on-edge gate decisions. Test a record written using the current contract, distinguish load and historical display from permission to advance, and keep new writes strict. Don't infer an edge merely from a shared gate name.

### C4 (P2, engineering): B1 and the selector swap describe different contract deliveries

`plan.md:136` omits the `contracts/flow/activation.tsp` model that the 002-M11 ruling puts in B1 (`bhn-8pg19`). `bhn-efb0` consumes that model, but `bhn-cy7` waits on the already-closed loader task and only mentions the outstanding swap in its acceptance. Its behavior and `bhn-3jc`'s restored gate example are stronger than compiling the selector activation alone.

List the activation model in B1, with distinct acceptance for the selector activation and the gate condition's `approvals` and `answer.confirms` bindings. Record the swap as a prerequisite using the existing cross-spec dependency convention. Identify which bead must pass the restored example against the shipped scopes without making B1 wait on its own consumer.

### C5 (P2, product and engineering): The listing does not trace repeated or mixed-source approvals

FR-024 records a whole gate scope; FR-035 says to cite the decision that first approved each changed item. FR-034 compares against approved values, but neither it nor `bhn-3jc` identifies which approval supplies the baseline once an item has been re-approved, or how a card with items from different approvals records their sources.

Separate the current fingerprint and diff baseline from any first-approval citation. Name the citation field in the plan, and test a second change after re-approval plus a single card with two different source decisions. Keep the fallback for a missing sealed baseline in research R5.

### C6 (P2, engineering): Addition and removal coverage did not follow the widened scope

FR-024 and FR-058 cover nine kinds, but FR-031 and `bhn-cy7` only define additions for parts, joints and interfaces. `research.md:61` still says five kinds, and `data-model.md:75` routes a deleted item to `changed_since_approval` rather than `removed`.

State how additions work for each of the nine kinds, including an explicit exception if one isn't an addition. Align the research and state diagram with D6 and D7. Make the scope fixture exclude all other kinds when it expects exactly three items, and test an addition outside the original five kinds.

### C7 (P2, engineering): The contract cutover references an obsolete baseline

`spec.md:20` identifies its baseline as `824286ce`; `plan.md:155` describes ordering a parallel 005 manifest change, but the current decision contract already includes `manifest_sha256` and is at `2.0.0` (`contracts/record/decision.tsp:16`, `:51`). The flow contract is at `0.4.0` (`contracts/flow/flow.tsp:24`). FR-018 still leaves the chosen-option and disposition names until B1, and doesn't say what a disposition may contain.

Use the current merged contract baseline when checking the deltas. Keep one bump per affected file under the current versioning rules, preserve the merged manifest behavior, and name the new fields and disposition semantics before generating the contract.

### C8 (P3, product): Two scenarios use the same identifier

The user-named VOID and shared-gate edge cases are both scenario 5 in User Story 1 (`spec.md:121`). Renumber the scenarios before tests cite them.

## Cross-lens assessment

Keep TypeSpec as the only wire shape and keep item states derived from decisions and current record values (constitution II and VI). The writer and unconfirmed-items service have different consumers and can be delivered separately. A confirmation path users can actually complete, an unambiguous transition request, and a legacy-read rule that doesn't turn an old approval into permission to advance are prerequisites for that delivery.
