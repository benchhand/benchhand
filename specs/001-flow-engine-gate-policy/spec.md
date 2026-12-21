<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: Flow engine and gate policy

**Feature Branch**: `specs/001-flow-engine-gate-policy`

**Created**: 2026-11-28

**Status**: Draft, amended 2026-11-30 by the hybrid amendment (bead `bhn-db47`), pending the owner's review. See [2026-11-30 hybrid amendment](#2026-11-30-hybrid-amendment).

**Input**: User description: "Platform spec 14 of the owner's list, Flow engine and gate policy. It covers the
`flow-engine`, `gate-policy` and `middleware-chain` capabilities and their tools, and replaces the draft
`docs/specs/flow-engine.md` with its blocks FE-1 to FE-14."

Gates steer the standard design process. They are not a security control (ADR-0003). The engine makes the
process data, refuses an out-of-order step with its reason and the step that comes first, and becomes the
normal writer of the stage. In the prototype the agent wrote the stage and the gate decisions by hand, and
validation caught mistakes only afterwards.

This spec owns the flow's rules: the flow definition, the transitions, the gate modes, the stage check's
decisions and the next actions that follow from the gate state. Spec 011 owns the tool descriptor and the
middleware chain, whose policy step calls the stage check. Spec 008 owns the result envelope and the finding
order. The approvals spec, item 16 of the owner's list, owns decision records, approvals and their scopes.

Actors:

- **The user** approves gates and chooses how each gate asks.
- **The agent** moves the flow through one transition call and follows the refusals and next actions it gets back.
- **The flow author**, a benchhand maintainer, writes the flow definition and its rule lists.
- **A policy-provider author** adds rule lists and gate requirements as data, without code.

## Clarifications

### Session 2026-11-28

- Q: Does this spec own the middleware chain, or only its policy step? → A: Neither. Spec 011 owns the tool descriptor and the whole chain: validation, policy, audit, provenance, cache and telemetry. This spec owns the policy rules that 011's policy step calls: the gate modes, the stage check's decisions and `policy.get`. The flow tools are described as 011 descriptors.
- Q: Which tools does the stage check cover? → A: Only the version seal, the design freeze and release packaging. Every other tool, a tool that writes a sealed check, drawing or render bundle included, runs at any stage.
- Q: How does the agent read and change the gate modes over MCP? → A: It reads them with `policy.get`. They change only through `benchhand policy set`, which the user runs from the command line. No MCP tool changes them.
- Q: Do the approvals blocks AP-1 to AP-9 stay in their own spec? → A: Yes. The approvals spec, item 16 of the owner's list, owns them and depends only on 011's descriptor. This spec specifies no approval, decision record or approval scope, and names item 16 as the boundary.
- Q: Does this spec build the result envelope and order its findings? → A: No. Spec 008 owns the envelope builder and the finding order. This spec keeps only the next actions it derives from the gate state.

### Session 2026-11-30 (hybrid amendment)

- Q: Which phase model does benchhand adopt? → A: The hybrid. The engine keeps the 13 stages, the CEL policies and the single transition writer. It adds findings with dispositions, commitments with basis hashes that go stale, and trials tied to a revision and a specimen. The user sees phases that the server derives and never stores: Brief, Choose a design, Develop and verify, Issue a revision, and an optional Make and test. There is no separate Verify phase. (Owner, 2026-11-30, decision 1.)
- Q: Which steps interrupt the owner by default? → A: Four commitments: the brief, the approach, freeze and issue. The brief binds the obligations that SPECIFY defines. The INTENT route is a separate, earlier choice. (Owner, 2026-11-30.)
- Q: May an unverified result be accepted? → A: Yes, by an explicit owner decision scoped to one requirement, shown as "accepted, not verified". A failed result never can be. (Owner, 2026-11-30, decision 2.)
- Q: How does a stale approval show? → A: As its own state, for example "Approved on v4 · 3 results changed since". Re-confirming is an explicit act in chat, even when no result changed. (Owner, 2026-11-30, decisions 3 and 4.)
- Q: When is a physical trial required? → A: Only when a requirement or the release purpose calls for one. A release that claims trial evidence needs it. (Owner, 2026-11-30.)
- Q: Where does the approach commitment sit? → A: At the `layout_freeze` human step. Its basis holds the chosen variant and the alternatives' scores. The `variant` gate is agent-owned by default: the agent recommends a variant and gives its reason in chat, without asking for approval. (Owner, 2026-11-30, open question 1, answer A.)
- Q: May a policy or profile relax the brief or the approach to `auto`? → A: No. All four commitments, the brief, the approach, freeze and issue, are explicit owner acts in every profile. Profile and policy loading refuse anything that relaxes them. (Owner, 2026-11-30, open question 2.)
- Q: What does the approach bind, how are attempts counted, and which runs does a freeze expect? → A: One basis item per interface, besides the variant and the scores. An attempt counts only when the finding's inputs changed, with K defaulting to 3 and tunable per project. The pinned `checks_by_iteration` list selects the expected checks. (Lead rulings on the review of PR #27, 2026-11-30, open questions 3 to 5.)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - An out-of-order step is refused with the step that comes first (Priority: P1)

The agent asks the flow to move. A plain edge moves at once. A step that skips a gate, or a human gate
without the user's approval, is refused. The refusal says why and names the call that comes first, so the
agent does not have to reread the guide.

**Why this priority**: This is the engine's reason to exist (ADR-0003). Without it the process stays prose,
and the agent can skip steps or approve without asking.

**Independent Test**: On a synthetic record at a known stage, call the transition with a plain edge, a
skipped gate, a human gate without an approval, a human gate with an empty answer and a human gate with a
valid approval. Check the new stage and the decision records after each call.

**Acceptance Scenarios**:

1. **Given** a record at a stage whose next edge has no gate, **When** the agent asks for that edge, **Then** the stage moves and no approval is needed.
2. **Given** a record at `layout`, **When** the agent asks to move past an open gate, **Then** the call is refused with a reason and a next action that names the missing step first, and the stage does not move.
3. **Given** a single human gate under the default mode, **When** the agent asks to pass it without an approval, **Then** the call is refused and the next action is that gate's transition with `needs_user` true.
4. **Given** a human gate, **When** the answer is empty, blank or declined, **Then** the gate stays open and no approval is recorded.
5. **Given** a human gate, **When** the approval names who decided and quotes their words through a human channel, **Then** the gate passes, and the engine records the decision through the approvals spec's decision writer, naming the transition it approves.

---

### User Story 2 - A broken flow definition fails at load with every issue located (Priority: P1)

The flow author edits the flow definition. When it loads, every problem is reported in one pass, each with
its path in the file, its line, its column and a caret, before any flow runs.

**Why this priority**: A typo in a guard otherwise fails in the middle of a flow, possibly after the user
has approved earlier gates. Every other story depends on a flow that loads.

**Independent Test**: Load the prototype fixture flow, which must load clean. Then load copies seeded with
each refusal case, one copy with a guard typo and a non-boolean requirement together, and one copy that isn't
parseable YAML.

**Acceptance Scenarios**:

1. **Given** a flow with a duplicate key, two gates with one id, an edge naming an undeclared gate, or a literal `"none"` in the flow's own fidelity list, **When** it loads, **Then** each case is refused with its location.
2. **Given** a flow with a typo in one guard and a requirement that gives a number, **When** it loads, **Then** both issues are reported together, each with its path, line, column and caret.
3. **Given** the shipped flow, **When** it loads, **Then** it reports no issue, and every edge of the prototype flow at the reference commit is in it.
4. **Given** a flow file that can't be parsed into YAML nodes, **When** it loads, **Then** one structural finding with its line is reported, and nothing else is checked.

---

### User Story 3 - A built version passes a staged gate in three steps, and a VOID reopens what it touched (Priority: P2)

A staged gate (L1 to L4) approves a built version in three steps: provisional after the fast checks, the
full check on the same version, then the user. A change the user names at the human gate, or a failing full
check, voids the provisional approval and reopens that stage and the later stages built on it.

**Why this priority**: The staged gates carry most of the design work. Without them, building on an
unchecked version or approving a version whose full check failed goes unnoticed.

**Independent Test**: On a synthetic record, take one staged gate through provisional, full check and human
approval. Then repeat with a failing full check, and with a VOID the user names, and check which stages
reopen.

**Acceptance Scenarios**:

1. **Given** a version whose fast checks all passed and are current, **When** the agent asks for the provisional step with that version, **Then** the engine records the provisional decision itself and the edge advances.
2. **Given** a fast check that failed or is stale for that version, **When** the agent asks for the provisional step, **Then** the call is refused.
3. **Given** a provisional gate, **When** a full check on another version is offered, **Then** it does not count for the gate.
4. **Given** a failing full check on the provisional version, **When** the next transition call for the project that the reopened state allows processes it, **Then** the engine records one VOID for that gate. The voided stage and the stages the VOID scope selects reopen, earlier stages keep their state, and the stage moves back to the voided stage.
5. **Given** a failing full check that already gave its VOID, **When** it is offered again, **Then** no second VOID is written.
6. **Given** a failing full check whose VOID is still pending, **When** the agent asks for a transition that the reopened state refuses, **Then** the call is refused and makes no write of its own, its first next action is the reopened gate's first step, and the stage check and the gate state already read the gate as void and the stage as the voided stage.
7. *(Added 2026-11-30, H-4.)* **Given** a version whose full check failed, **When** it is rerun to a pass and the fail is waived, **Then** it still can't freeze or issue, and a new candidate whose full check passes can.

---

### User Story 4 - A gate judges each obligation on its assessed evidence (Priority: P2)

A gate judges each obligation from the evidence assessment: approved waivers settle what they cover, an
out-of-scope obligation shows as an information row, and unknown never passes.

**Why this priority**: False fails block a valid prototype (IR-048), and false passes ship an unproved
design (RULE-05). Both make gates noise.

**Independent Test**: Run gate evaluations on synthetic assessments: a fail settled by an approved waiver,
the same fail without it, an out-of-scope fail on a fit-only design, an unknown obligation, and a packet of
passes and not-assessed checks.

**Acceptance Scenarios**:

1. **Given** a process-check fail settled by an approved waiver bound to its bundle, **When** the gate is evaluated, **Then** the fail does not block, and the same fail without the waiver does.
2. **Given** a `fit_assembly` design with unknown strength, **When** it reaches analysis and design freeze, **Then** the out-of-scope obligation shows as an information row that names the rule and the class, and blocks no gate. A production design with the same gap still blocks.
3. **Given** an unknown obligation, **When** the gate is evaluated, **Then** the gate does not pass.
4. **Given** a packet of passes and not-assessed checks, **When** it is aggregated, **Then** the result is not_assessed.

---

### User Story 5 - The user chooses how each gate asks, and key gates always ask (Priority: P2)

The user sets a mode per gate (`ask`, `chat` or `auto`) and the rigor. Every relaxation cites the decision
that records it. Under a key-gates profile, the middle gates close on a passing full check without the user,
and the design-freeze and release gates always need the user.

**Why this priority**: Without modes, every gate asks and a long project stalls (IR-061). Without the
key-gate rule, a project could freeze or release without anyone approving it.

**Independent Test**: Load policies with no file, with `chat` and `auto` on a middle gate, with a relaxation
without its decision, with `auto` on design freeze, and with `default: auto`. Then run the gates under each.

**Acceptance Scenarios**:

1. **Given** no policy file, **When** any gate is reached, **Then** it asks, and the rigor is `standard`.
2. **Given** a mode other than `ask` without the decision that records it, **When** the policy loads, **Then** it is refused.
3. **Given** a policy that sets the design-freeze or release gate to `auto`, **When** it loads, **Then** it is refused.
4. **Given** `default: auto` with its decision, **When** the policy loads and the gates run, **Then** it is accepted, design freeze and release still ask, and every other gate closes under `auto`.
5. **Given** a key-gates policy, **When** the detail gate's full check passes, **Then** the gate closes without the user, and its decision cites the relaxation decision and the full-check packet.
6. **Given** a change made with `benchhand policy set`, **When** it is saved, **Then** a decision record holds it.
7. **Given** any policy, **When** the agent reads it with `policy.get`, **Then** it gets every gate's effective mode and the rigor, and no MCP tool can change them.
8. *(Added 2026-11-30, H-2 and H-6.)* **Given** the hybrid profile, **When** the `detail` gate's full check passes, **Then** the gate closes without the user, because its human step has `asks_user: false`, and the brief, approach, freeze and issue commitments still need the user.
9. *(Added 2026-11-30, H-2 and H-6.)* **Given** a profile that removes one commitment gate from `asks_user`, drops a commitment or moves the approach to `variant`, or a policy that sets `brief`, `layout_freeze`, `design_freeze` or `release` to `auto`, **When** it loads, **Then** it is refused, naming the commitment.
10. *(Added 2026-11-30, H-2.)* **Given** the hybrid profile at `variant`, **When** the concept selection is ready, **Then** the agent recommends a variant with its reason in chat, and the step closes without the user's approval.

---

### User Story 6 - Every flow result names the next step (Priority: P2)

From the gate state, the engine derives the calls that make sense next: the missing step after a refusal, the
human gate a passing full check leaves open, the provisional step after passing fast checks. Spec 008 builds
the envelope that carries them.

**Why this priority**: The agent follows the next actions instead of rereading the guide (ADR-0011). A wrong
or missing next action sends it to the wrong step.

**Independent Test**: Put a synthetic record in each gate state and ask the engine for its next actions:
after a refused transition, after a passing full check, and after passing fast checks.

**Acceptance Scenarios**:

1. **Given** a transition refused past a missing step, **When** the next actions are derived, **Then** the first one is that step's transition call.
2. **Given** a human gate refused without an approval, **When** the next actions are derived, **Then** they name that gate's transition with `needs_user` true.
3. **Given** a passing full check that leaves a human gate open, **When** the next actions are derived, **Then** they list that gate's transition with `needs_user` true.
4. **Given** passing fast checks on a staged gate, **When** the next actions are derived, **Then** they list the provisional step with its version and `needs_user` false.

---

### User Story 7 - Only a seal, a freeze or a release is checked against the stage (Priority: P2)

The user can explore: build and check at any stage. Spec 011's policy step asks the engine's stage check
about the version seal, the design freeze and release packaging only. A design freeze records the evidence
digest of its assessment, and is refused when the assessment refuses.

**Why this priority**: Stage checks on every tool would stop exploration. No stage check on freeze and
release would let a version be frozen out of order or without its evidence.

**Independent Test**: Ask the stage check about each of the three classes at every stage. Freeze a version
with a passing assessment and with a refusing one.

*Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: ask the stage check about a class `none` tool, and, for each of `seal`, `freeze` and `release`, at one stage that allows it and one that refuses it. For `seal` the pair is the boundary of FR-046: `concept` refuses and `layout`, the first stage that allows it, allows. Which of the 13 stages allows which class is a full listing, checked once statically against FR-046 (`seal` at `layout` and every later stage, `freeze` only at `design_freeze`, `release` only at `release`), not against the shipped rule's own output, and not by asking at every stage. The freeze with a passing assessment and with a refusing one stays.

**Acceptance Scenarios**:

1. **Given** any stage, **When** the stage check is asked about a tool of class `none`, **Then** it has no rule for it, so building and checking run at any stage.
2. **Given** a stage before design freeze, **When** the stage check is asked about a freeze or a release, **Then** it refuses with a reason and a next action.
3. **Given** the design-freeze approval and an assessment that passes, **When** the freeze is recorded, **Then** the frozen marker names the sealed version and carries the evidence digest.
4. **Given** an assessment that refuses, **When** the freeze is asked for, **Then** it is refused, names the refusal, and records no frozen marker.
5. **Given** a record at `release` without the release gate's approval, **When** the stage check is asked about a release, **Then** it refuses, and the first next action is the release gate's transition call (`to: release`, the frozen version, and a decision request for gate `release` with status `approved`) with `needs_user` true. Replayed with the user's approval, that call records the release gate's decision, the stage stays `release`, and the same ask is allowed.
6. *(Added 2026-11-30, H-3.)* **Given** a sealed version whose present runs all pass but which lacks a run the profile expects, **When** the freeze is asked for, **Then** it is refused, naming the missing run.

---

### User Story 8 - Policy providers add rules without code (Priority: P3)

A policy-provider author contributes rule lists and gate requirements. They combine with the flow's own in a
fixed order, and no contribution can waive the flow's rigor requirements.

**Why this priority**: Providers are part of the first release (D6), but a project runs without one.

**Independent Test**: Run the merge on the prototype rule lists with synthetic contributions for each kind and
each reserved no-match value.

**Acceptance Scenarios**:

1. **Given** two contributions and the flow's list of one kind, **When** they are evaluated, **Then** they run in ascending provider name, then the flow's list, and the first value that is not the kind's no-match value is the result.
2. **Given** a contributed rigor list, **When** rigor is evaluated, **Then** the result is the union of every list's messages, and the flow's messages remain.
3. **Given** a contributed requirement for a gate the flow does not declare, **When** the flow loads, **Then** it is refused.

---

### User Story 9 - A project reaches a frozen version with no hand edit (Priority: P3)

A synthetic project moves from the first stage to a frozen version, through a provisional and VOID cycle,
using only the engine's services. Nobody edits the record by hand.

**Why this priority**: It proves the pieces fit. Each piece is tested on its own first.

**Independent Test**: The end-to-end flow test on a synthetic record, from `ground` to `layout` and on to a
frozen version, through the services only.

**Acceptance Scenarios**:

1. **Given** a synthetic record, **When** the flow advances a stage, **Then** its decision record is written and the selection digest refreshed through the services, with no hand edit.
2. **Given** a version that went through a provisional step and a VOID, **When** it is frozen, **Then** only the user's approval freezes it.

---

### User Story 10 - The owner sees a phase, never a stage id (Priority: P2, added 2026-11-30, H-1)

The server derives the phase from the stage and the records: Brief, Choose a design, Develop and verify, Issue
a revision, and Make and test when the project switches it on. Each phase has its own read-only view. The phase
is never written to the record.

**Why this priority**: The owner's complaint was an unreadable blocker, not the graph (memo, "Accepted findings").
A stage id answers none of "what did I last agree to", "what stops this version" and "is this mine or the agent's".

**Independent Test**: Replay the test-project record (`tools/replay`) and check each version's phase. Load a
profile that leaves a stage out of every phase.

**Acceptance Scenarios**:

1. **Given** the test-project record, **When** it is replayed, **Then** v1 to v4 (`layout`) show Choose a design, and v5 to v36 (`parts`, `detail`) show Develop and verify.
2. **Given** a record at `design_freeze` with a current freeze commitment on the version, **When** the phase is derived, **Then** it is Issue a revision, and it falls back to Develop and verify when the freeze goes stale.
3. **Given** a profile whose phases leave a stage out or name it twice, **When** it loads, **Then** it is refused.

---

### User Story 11 - A stale approval shows as stale and is re-confirmed in chat (Priority: P2, added 2026-11-30, H-5)

Each commitment records the hashes of its basis. When the basis changes, the commitment shows as stale, with
what changed, until the owner re-confirms it in chat.

**Why this priority**: Without it, an approval silently covers a design it never saw, or every change reopens a gate.

**Independent Test**: Freeze a synthetic candidate, change one output, and read the commitment state.

**Acceptance Scenarios**:

1. **Given** a freeze on a synthetic candidate, **When** one of its outputs changes, **Then** the freeze reads "approved on v2 · 1 item changed since" and issue is refused.
2. **Given** an invalidated freeze whose bytes are later restored, **When** the owner hasn't re-confirmed it, **Then** it still reads stale, and a new freeze commitment makes it current.
3. **Given** an approach on v1 whose interface IF-002 changes on v3 and is restored on v4, **When** the approach is read on v4, **Then** it is stale with only `interface:IF-002` changed, until the owner re-confirms it.
4. **Given** a later version that adds an interface and changes none, **When** the approach is read, **Then** it is current.
5. **Given** only an approach migrated from a legacy `layout_freeze` approval, **When** the freeze is asked for, **Then** it is refused, naming the unconfirmed approach.

---

### User Story 12 - Findings go to the activity that owns them, and unverified results can be accepted, never fails (Priority: P2, added 2026-11-30, H-7 and H-8)

Each finding carries a disposition and a route. It goes to the activity that owns it, and to the owner in chat
after K attempts in a row. The owner may accept an unverified result on one requirement, which shows as "accepted,
not verified". A fail can never be accepted.

*Amended 2026-12-20 (owner decision, FR-070).* For 0.3.0 an open finding that fails or reads unknown goes to the
owner in chat on the version judged, with no count of attempts. K and the count move to bead `bhn-mol-g7o.25`.

**Why this priority**: DR-038 to DR-063 are about 25 owner decisions made in Develop. The owner needs to see them,
and a fail must never become a pass by decision.

**Independent Test**: On synthetic candidates, accept an unknown on the version, accept one on another version, and
accept a fail.

**Acceptance Scenarios**:

1. **Given** one unknown result and an `accepted_not_verified` disposition whose decision is accepted and scoped to the same requirement, obligation, version and result, **When** the freeze is asked for, **Then** it is allowed, and the result is listed as accepted, not verified.
2. **Given** the same disposition with only its decision's scope changed to another version, another requirement or another result, or with its decision missing, **When** the freeze is asked for, **Then** it is refused, and nothing is listed as accepted.
3. **Given** a failed result and a disposition that accepts it, **When** the freeze is asked for, **Then** it is refused, naming the refused disposition, and the fail is not listed as accepted.
4. **Given** a finding open on three versions in a row, where only the third changed a part it depends on, **When** it is routed, **Then** each version asks the owner, with no count. Amended 2026-12-20 (owner decision): the count of 1, 1 and 2 attempts moves to bead `bhn-mol-g7o.25`.
5. **Given** a fail due at `detail` on a version at `reconcile`, **When** freeze eligibility is read, **Then** the version is failed; **Given** the same fail due at `release`, **Then** it is not.

---

### User Story 13 - A release that claims trial evidence needs a trial (Priority: P3, added 2026-11-30, H-9)

A trial records an observation on a specimen of a revision. Freeze and issue need a trial only when a requirement
or the release purpose calls for one.

**Independent Test**: Issue a frozen synthetic candidate whose release claims trial evidence, without a trial and
then with one.

**Acceptance Scenarios**:

1. **Given** a release that claims trial evidence and no trial of its revision, **When** issue is asked for, **Then** it is refused.
2. **Given** a trial of another revision, a trial without a specimen, or a failed trial, **When** issue is asked for, **Then** it is refused.
3. **Given** a passing trial of that revision on a named specimen, **When** issue is asked for, **Then** it is allowed.

---

### User Story 14 - A project opts into the hybrid profile after a preview (Priority: P3, added 2026-11-30, H-10)

An existing project stays on its pinned legacy profile. The owner sees a read-only preview of the migration and
opts in. The migration never backfills consent.

**Independent Test**: Preview and migrate the test-project record.

**Acceptance Scenarios**:

1. **Given** the test-project record, **When** the migration is previewed, **Then** it writes nothing, shows no brief commitment (DR-001 is the INTENT route), an approach commitment from DR-024 marked unconfirmed, DR-023 and DR-036 as unscoped acceptances that need confirmation, and every failed version still failed.
2. **Given** a migration that already ran, **When** it runs again, **Then** it writes no second decision.

---

### Edge Cases

- A transition names a target the flow does not declare: refused with a reason and the next valid call.
- A provisional step is asked for twice for the same gate and version: the second call changes nothing (idempotent).
- An approval that the transition request's contract refuses, such as one through `form` or with a blank name or quote, never reaches the engine. Spec 011's validation step refuses it, and the approvals spec defines the contract.
- A merged fidelity is outside `F0` to `F3`, or a dispatch handler id names no handler: UNKNOWN with a finding that names the kind, the deciding list and the domain, never the value (FR-064).
- A computed `"none"` from the flow's own fidelity list: UNKNOWN with a finding.
- The policy names a gate the flow does not declare: refused at load.
- The record was edited by hand to advance a stage: not prevented; validation reports it as a finding.
- A gate decision with channel `auto` sits on the design-freeze or release gate: validation reports it, whatever the policy says.
- The state database and caches are deleted mid-flow: the stage, the decisions and the policy survive, because they live in the record.
- The stage check can't evaluate its condition for a seal, a freeze or a release: it refuses, never allows.
- Evidence stamped as a concept overlay is offered to a gate: it never counts as record geometry.
- A fact the shipped flow reads has no producer yet, such as a light review: the requirement that reads it fails, so the gate doesn't pass.
- A flow, policy or contribution file is over a size or depth bound: refused at load, naming the bound.
- A write fails after the decision and before its effect: the decision relaxes nothing, and the next call for the same step completes the effect without a second decision.
- Two calls write the same project at once, such as `benchhand policy set` and an agent's transition: one writes. The other waits for the project lock (003 FR-069), and then refuses with `flow.write.conflict` if a file it read has changed since, or with `storage.busy` if the wait ran out. It changes nothing.
- A cited file changes between the freeze's assessment and its marker: the freeze is refused, and no marker is written.
- *(Added 2026-11-30.)* A version has no runs at all, as v11, v14 and v18 of the test project don't: its phase still derives from the stage, and freeze names every expected check as missing.
- *(Added 2026-11-30.)* A legacy decision accepts a version's unproved results without naming a requirement (DR-023, DR-036): it migrates as an accepted-not-verified item that names no requirement, and freeze doesn't count it until the owner scopes it.
## Requirements *(mandatory)*

### Functional Requirements

**The flow definition and its loading**

- **FR-001**: The flow definition MUST hold:
  - every stage of the record's stage list, with a guide fragment per role;
  - the gates, with their kind and requirements;
  - the edges, with their gate and guard;
  - the VOID scope and the rule lists.

  It MUST validate against the flow contract. (Source: ADR-0014; constitution IV; `docs/contract/flow.md`, "Stages, gates and edges".)
- **FR-002**: The shipped flow MUST reproduce the prototype's graph at the reference commit: every stage, the four single human gates (`intent`, `variant`, `design_freeze`, `release`), the staged gates at L1 to L4 (`layout_freeze`, `parts`, `detail`, `analysis`), every edge and the VOID scope. Its human requirements MUST read the gate's mode. (Source: ADR-0012; constitution VIII; the prototype fixture at `412b5d9`.)

  *Amended 2026-11-30 (H-10).* That graph is the pinned legacy profile and stays loadable unchanged. The shipped hybrid profile keeps the same stages, gates, edges and VOID scope, and adds the phases, the commitments, the expected checks and each human step's `asks_user` (FR-066 to FR-075).
- **FR-003**: Loading MUST refuse:
  - a duplicate YAML key;
  - two gates with one id;
  - an edge that names an undeclared gate;
  - a standalone expression that does not compile or type-check;
  - an output of the flow's own fidelity list that is the literal `"none"`.

  (Source: `docs/contract/flow.md`, "Stages, gates and edges" and "Reserved values".)
- **FR-004**: Loading MUST check every standalone expression (gate requirements, edge guards, the VOID scope, the stage-check conditions of FR-045 and the approval-scope selector) once, against its scope. Requirements, guards and stage-check conditions MUST give a boolean. The approval-scope selector's scope is the approvals spec's (ledger 002-M11); until it exists, a flow that sets the selector MUST be refused. A file that can't be parsed into YAML nodes MUST give one structural finding with its line, and loading MUST stop there. Over a parseable file, loading MUST report every independent issue in one pass, up to the cap of FR-063 (default 100 issues, registry entry `flow.max_issues`, then one finding with the count of the rest): each refusal of FR-003 and FR-006 and each expression issue, each with the expression's path in the file, its line, its column and a caret. The flow contract has no `when` field, so there is no `when` slot (ledger 001-M4). (Source: ADR-0020, "Standalone expressions"; design plan §5; critique C5.)
- **FR-005**: The engine MUST evaluate rule lists only from the rules bundle that the CEL pipeline verified, and MUST NOT run a list the pipeline refused. (Source: ADR-0020, "Compilation and the rules bundle".)
- **FR-006**: Loading MUST refuse a contributed rule list whose last choice is not its kind's no-match value, and a contributed requirement for a gate the flow does not declare or a step that gate does not have. (Source: ADR-0020, "Open items", decided 2026-11-27; `docs/contract/policy.md`, "Provider contributions".)

**Records and transitions**

- **FR-007**: Every record file the engine reads MUST be validated against its schema, through the record store's contract read (`record/store.py`, `read_record`), before the engine builds an activation from it. A malformed record MUST give findings, never a crash. Spec 002's `eval` validates each activation against its scope's schema (002, FR-027). Spec 008 defines how a result carries the findings. (Source: design plan §5; ADR-0020, "Presence semantics"; RULE-08; ledger 002-M4.)
- **FR-008**: One transition call, with an optional target, version, decision and approval, MUST be the only way the flow moves. It replaces the dropped `flow.advance`, `flow.record_decision` and `flow.record_provisional`. (Source: owner, 2026-11-27, `docs/contract/flow.md`, "Decided 2026-11-27: one transition tool".)
- **FR-009**: Which steps need an approval MUST come from the gate's kind in the flow and its mode in the policy. A plain edge MUST need no approval. (Source: owner, 2026-11-27.)

  *Amended 2026-11-30 (H-2).* A human step needs the user only when its `asks_user` is true in the active profile (FR-074). The mode then sets how it asks.
- **FR-010**: An out-of-order transition MUST be refused with status `refused`, a reason and at least one next action that names the missing step or approval. The stage MUST NOT move. (Source: ADR-0003; `docs/contract/envelope.md`; design plan, Verification.)
- **FR-011**: A human gate MUST be refused without an approval, unless its mode is `auto`, when the engine records the decision with channel `auto`. What an approval holds, its channels, who decided and the quote, is the transition request of the approvals spec (item 16, AP-9). (Source: owner, 2026-11-27; `docs/contract/flow.md`, "Gate decisions".)

  *Amended 2026-11-30 (H-2, H-6).* A human step whose `asks_user` is false is agent-owned: the engine records its decision with channel `auto` once the step's requirements hold, citing the profile, as it does under mode `auto`.
- **FR-012**: An empty, blank or declined answer MUST leave the gate open and record no approval. (Source: design plan §11; `docs/contract/flow.md`, "Gate decisions".)
- **FR-013**: A single human gate MUST advance on the user's approval. (Source: `docs/contract/flow.md`, "Stages, gates and edges".)

  *Amended 2026-11-30 (H-2, H-6).* This holds under the legacy profile, where every human step asks. Under the hybrid profile, a single human gate whose `asks_user` is false is agent-owned, and advances once its requirements hold (FR-011, FR-074).
- **FR-014**: The provisional step of a staged gate MUST name its version and MUST be refused unless every fast check for that version passed and is current, its fingerprints matching. The engine MUST record the provisional decision itself with channel `auto`, through the approvals spec's decision writer. The step MUST be idempotent per gate and version, MUST never take an approval, and the edge MUST advance there. (Source: owner, 2026-11-27.)
- **FR-015**: The full check of a staged gate MUST run on the provisional version, and a full check on another version MUST NOT count for the gate. The human step MUST open only after the full check passes. (Source: `docs/contract/flow.md`, "Stages, gates and edges".)
- **FR-016**: A staged gate's human step MUST require that the full sweep left no unproved between-sample intervals, or that a decision on the same version accepts them. What the human decision cites is the approvals spec's. (Source: owner, 2026-11-27, `docs/contract/flow.md`, "Gate decisions" and "The prototype fixture".)
- **FR-017**: A VOID MUST reopen the voided stage and every later stage the VOID scope selects, and MUST leave earlier stages as they are. When `flow.stage` is later than the voided stage, the VOID MUST move it back to the voided stage, and the first next action MUST be the reopened gate's first step. A VOID the user names MUST come as a transition with decision `void` and an approval. A failing full check or a MAJOR light-review finding on a gate's provisional version MUST give one VOID that the engine records itself. Until the engine records it, the VOID is pending. A pending VOID takes effect for every reader as soon as the result exists, so gate-state derivation, the stage check, next actions and the guide read the gate as `void` and the stage as the voided stage. The transition service, the one writer, records it at the next transition call for the project that the reopened state allows. It writes through the write boundary of FR-061, before that call's own step. A call that the reopened state refuses MUST make no write of its own, the pending VOID included. Settling legacy flow state is recovery (FR-061), which runs before the call validates its step and is reported apart in its result. The refused call MUST return the refusal of FR-010 with the reopened gate's first step as its first next action. The check that produced the result writes nothing. Offering the same result again MUST write no second VOID. What a VOID decision cites is the approvals spec's. (Source: `docs/contract/flow.md`; ADR-0019, decision 5; design plan, Verification; critique C6 and analyze check C6.)

  *Amended 2026-11-30 (H-4).* The failing full check writes its result and nothing more: the result is the record of the failure. The engine derives from the version's own results that the version is ineligible for freeze and issue for good (FR-072). A rerun publishes beside the failed result and never removes it, so no later rerun, disposition or profile change undoes the ineligibility.
- **FR-018**: The engine MUST be the normal writer of the stage and the gate decisions, and MUST write decisions through the approvals spec's decision writer (item 16, AP-1), inside the write boundary of FR-061. A stage advance MUST be approved only by its gate's decision record, which names the transition it approves. A direct edit of the record MUST NOT be prevented; validation reports it. (Source: RULE-35; ADR-0003; design plan §5.)

**Gate obligations**

- **FR-019**: A gate MUST judge each obligation from the evidence assessment, which applies approved and scoped dispositions, and never from the raw packet outcomes. (Source: IR-001.)

  *Amended 2026-11-30 (H-7).* The dispositions are `waived`, which settles a process-check fail as before, and `accepted_not_verified` (FR-071). No disposition turns a fail into a pass for freeze or issue (FR-072).
- **FR-020**: The gates MUST apply the service-class scope at every stage, through spec 007's `scope.in_scope()` over its one service-class table (007, FR-032 and FR-033), and MUST keep no class list of their own. An unknown or absent class MUST keep every obligation in scope. An out-of-scope obligation MUST show as an information finding that names the rule and the class. Its result MUST NOT be rewritten, and a known fail out of scope MUST block no gate. (Source: IR-048, IR-049, RULE-27; lead 001-Q4; ledger 007-M6.)
- **FR-021**: Unknown MUST never count as pass, and a gate MUST NOT drop an obligation without a finding. An aggregate of passes and not-assessed checks MUST report not_assessed. Results MUST order fail, unknown, not_assessed, pass. (Source: RULE-05; RULE-34; constitution V.)

  *Amended 2026-11-30 (H-7).* An unknown accepted by an `accepted_not_verified` disposition still reads unknown, and shows as "accepted, not verified", never as pass.
- **FR-022**: A merged fidelity outside `F0` to `F3`, a dispatch handler id that no handler has, or a computed `"none"` from the flow's own fidelity list MUST give UNKNOWN with a finding that names the kind, the deciding list and the domain; never a computed or literal value (FR-064). It is never a pass. (Source: `docs/contract/flow.md`, "Rule lists"; RULE-05.)
- **FR-023**: Evidence stamped as a concept overlay MUST never count as record geometry toward a gate obligation. (Source: RULE-47.)
- **FR-024**: Removed at clarification. Refusing freeze and release while an approved item is changed since its approval, or a migrated decision is unconfirmed, is the approvals spec's (item 16, AP-7). (Source: owner, 2026-11-28.)

**Gate policy**

- **FR-025**: The project's policy MUST set each gate's mode, `ask`, `chat` or `auto`, a default for gates without their own entry, and the rigor, `standard` or `regulated`. Without a policy file, every gate MUST ask and the rigor MUST be `standard`. (Source: ADR-0003; `docs/contract/policy.md`.)

  *Amended 2026-11-30 (H-2).* "Every gate MUST ask" holds under the legacy profile. Under the hybrid profile without a policy file, a human step asks as its `asks_user` says (FR-074), and an agent-owned step delegates. The mode then sets how a step that asks does so.
- **FR-026**: Every mode other than `ask`, the default included, MUST cite the decision that records the relaxation, and a policy without that citation MUST be refused at load. (Source: ADR-0003; design plan D3; the policy contract.)
- **FR-027**: The design-freeze and release gates MUST always need the user's explicit approval. A policy that sets either gate to `auto` MUST be refused at load, and `default: auto` MUST leave both at `ask`. Any other gate MAY be `auto` when the policy cites the decision that set it. (Source: owner, 2026-11-28; constitution IV.)

  *Amended 2026-11-30 (H-2, H-6).* The rule covers all four commitments of FR-068 in every profile: the brief, the approach (the `layout_freeze` human step), freeze and issue. Each is an explicit owner act. Loading MUST refuse a profile that drops a commitment, moves it to another gate or sets its `asks_user` to false, and a policy that sets a commitment gate to `auto`. `default: auto` MUST leave every commitment gate at `ask`. (Source: owner, 2026-11-30, open question 2.)
- **FR-028**: A test MUST set a gate mode through a test-only override that the engine's caller passes in. The policy file MUST have no such field. (Source: owner, 2026-11-28.)
- **FR-029**: A gate's requirements MUST be able to read the gate's mode. (Source: design plan §5; `docs/contract/policy.md`.)
- **FR-030**: Every policy change MUST write a decision record, through one policy service and the approvals spec's decision writer, inside the write boundary of FR-061. The admin tool `policy.set`, which the user runs as `benchhand policy set`, MUST be that service's only caller outside tests, and no MCP tool MAY change the policy. (Source: design plan D3 and Verification; ADR-0003; owner, 2026-11-28; lead 001-Q3.)
- **FR-031**: Under `regulated`, the rigor lists' requirements MUST apply as well as each gate's own. Rigor MUST be the union of every list's messages, each once, in the order first given, and MUST hold only when that union is empty. No list MAY waive a message. (Source: owner, 2026-11-27; `docs/contract/policy.md`.)
- **FR-032**: Under a key-gates policy, a middle gate whose mode is `auto` MUST close without the user when its full check passes, and its decision MUST cite the relaxation decision and the full-check packet. The key gates, `intent`, `variant`, `design_freeze` and `release`, MUST still need the user, and in that profile the variant gate means CONCEPT. (Source: IR-061; RULE-14; owner, 2026-11-28.)

  *Amended 2026-11-30 (H-2).* This holds for the legacy profile. Under the hybrid profile the steps that ask by default are the four commitments of FR-068: the brief, the approach (the `layout_freeze` human step), the design freeze and release. The `intent`, `variant`, `parts`, `detail` and `analysis` human steps are agent-owned (`asks_user: false`), and a policy may set any of them back to ask. At `variant`, the agent recommends a variant and gives its reason in chat, without asking for approval. FR-027, as amended, still holds: the four commitments always need the user.
- **FR-033**: A migrated project MUST ask at every gate until someone adds a policy, and the migration report MUST tell a project that used the prototype's key-gates profile how to set its policy. This is met on `main`. Migrate is deprecated (owner, 003-Q4), so this spec builds nothing for it and keeps a regression case only. (Source: `docs/contract/policy.md`; `docs/contract/record-migration.md`.)

  *Amended 2026-11-30 (H-10).* A project moves to the hybrid profile only through the opt-in migration of FR-075.
- **FR-034**: Validation MUST report a gate decision with channel `auto` on the design-freeze or release gate as a finding, whatever the policy says. (Source: owner, 2026-11-28; ADR-0003.)

  *Amended 2026-11-30 (H-2, H-6).* The rule covers the decision that records each of the four commitments: the human step of `brief`, `layout_freeze`, `design_freeze` and `release`. Validation MUST report as a finding such a commitment decision with channel `auto`, one whose approval isn't the project owner's in chat, and a commitment whose decision isn't scoped to it (FR-069), whatever the policy or profile says. The provisional step of the `layout_freeze` staged gate is not a commitment: under FR-014 the engine records it itself with channel `auto`, and that decision stays automatic and is not reported or refused. (Source: owner, 2026-11-30, open question 2; lead rulings on the round-2 and round-3 reviews.)

**Policy-provider contributions**

- **FR-035**: For each rule-list kind, the engine MUST evaluate the contributed lists in ascending provider name, then the flow's list, whose result is final. For `checks_by_iteration`, `dispatch` and `fidelity`, a list that gives the kind's no-match value (`[]`, `"unknown"`, `"none"`) MUST pass to the next list, and the first other value MUST be the result. (Source: owner, 2026-11-27; ADR-0020, "Open items".)
- **FR-036**: A gate's contributed requirements MUST hold as well as the flow's, checked after the flow's in the same provider order. (Source: `docs/contract/policy.md`, "Provider contributions".)

**Next actions from the gate state**

- **FR-037**: Every flow result MUST be the result envelope of spec 008, built by spec 008's builder. This spec defines no envelope part. (Source: owner, 2026-11-28; ADR-0017.)
- **FR-038**: The engine MUST derive next actions from the gate state, for its own results and for any result that changes what the gate state allows next, such as a check. Each is a call that makes sense next, most useful first, with the arguments the record fills, a reason, and `needs_user` when the call needs the user. The next-action shape is spec 008's. (Source: ADR-0011; design plan §9.)
- **FR-039**: A refused transition MUST name the missing step or approval as a transition call. The call MUST carry the target and the version that the record gives, and `needs_user` true when the step needs an approval. (Source: `docs/contract/flow.md`, "Gate decisions"; owner, 2026-11-27.)
- **FR-040**: A result that leaves a human gate open, such as a passing full check, MUST list that gate's transition call with `needs_user` true. A result with passing fast checks on a staged gate MUST list the provisional step with its version and `needs_user` false. (Source: owner, 2026-11-28.)

  *Amended 2026-11-30 (H-5, H-8).* Under the legacy profile every human step asks, so the first sentence holds as it stands. Under the hybrid profile it applies to a step that asks (FR-074), and an agent-owned step's call is listed with `needs_user` false. A result that leaves a commitment stale MUST list its re-confirmation in chat with `needs_user` true. A finding routed to an activity MUST list that activity's next step, and a finding escalated to chat MUST list the question for the owner with `needs_user` true (FR-070).
- **FR-041**: Spec 008 owns the finding order and the guidance that names the first actionable finding. The engine's findings MUST carry the subject and the `path:line` that the order reads. (Source: owner, 2026-11-28; constitution V.)
- **FR-042**: Spec 008 owns how a YAML error becomes a finding with its file, its line and the offending value (IR-085; 008, FR-035). The loader MUST report its parse errors through it. (Source: owner, 2026-11-28; RULE-08; critique C5.)

**The stage check**

- **FR-043**: The engine MUST give the stage check's decision that spec 011's policy step asks for a tool of class `seal`, `freeze` or `release`: allowed, or refused with a reason and a next action in the shape of FR-010. It MUST hold no stage rule for a tool of class `none`, so building, checking, analysis, drawing, rendering and record operations run at any stage. (Source: owner, 2026-11-28; constitution IV.)
- **FR-044**: Only the version seal, the design freeze and release packaging MUST be stage-checked. A tool that writes a sealed check, drawing, render, capture or docset bundle is building or checking, of class `none`. That includes a check of an already-sealed version, which publishes its own version-bound bundle (spec 003, ledger 003-M2). (Source: owner, 2026-11-28.)
- **FR-045**: The stages at which each of `seal`, `freeze` and `release` may run MUST be data in the flow definition, a condition that loading checks like every standalone expression (FR-004). A condition that can't be evaluated MUST refuse, never allow. (Source: constitution IV; ADR-0014; RULE-05.)
- **FR-046**: The shipped flow MUST allow `freeze` only at `design_freeze`, `release` only at `release` once the release gate's decision approves it (FR-057), and `seal` at `layout` and every later stage. Recording the freeze through the design-freeze gate is a transition, ordered by the gate graph (FR-047), and no catalogue tool has class `freeze` (spec 011, FR-017). The `freeze` rule stays because the class exists. (Source: owner, 2026-11-28; the prototype fixture at `412b5d9`.)

**The design freeze**

- **FR-047**: The design-freeze approval MUST record the frozen marker on a sealed version with the evidence digest of its assessment. A freeze MUST require the evidence digest, and MUST be refused, naming the refusal and recording no frozen marker, when:
  - the evidence assessment refuses;
  - a cited file's bytes are absent, by spec 003's presence check (003, FR-037);
  - the version's label collides, by spec 003's collision check (003, FR-024).

  The digest MUST hash the cited files' bytes, never a fingerprint memo. This spec owns the frozen-marker reader, which returns the frozen version's label, and spec 003's baselines read it (003, FR-021; ledger 003-M1). (Source: owner, 2026-11-28; constitution V; ADR-0023 §5, IR-191.)

  *Amended 2026-11-30 (H-3).* The evidence assessment MUST also refuse unless the invariant of FR-072 holds on the sealed version.
- **FR-048**: Before the design-freeze approval, the frozen marker MUST be unset, and no built version MAY stand in for a freeze. (Source: IR-086.)
- **FR-049**: Only the user's approval MAY freeze a version, including a version that went through a provisional step and a VOID. (Source: constitution IV; prototype `test_validate.py:454`.)

  *Amended 2026-11-30 (H-4).* A version voided by a failing full check, or by a MAJOR light-review finding, is ineligible (FR-072) and can't be frozen even with the user's approval. A version whose VOID the user named, without a fail, can be.

**The flow tools, as spec 011 descriptors**

- **FR-050**: The agent MUST read the gate modes and the rigor with `policy.get`. They MUST change only through the admin tool `policy.set`, which the user runs from the command line as `benchhand policy set`. No MCP tool MAY change them, `policy.set` MUST never be registered on MCP, and its catalogue entry MUST have access `admin` and no MCP entry. `benchhand policy get` MUST run the `policy.get` descriptor. (Source: owner, 2026-11-28; lead 001-Q3; spec 011, FR-007 and FR-018.)
- **FR-051**: A flow test MUST advance a stage, write its decision record and refresh the selection digest through the services, with no hand edit of the record. (Source: IR-083.)
- **FR-052**: Each flow tool MUST declare one spec 011 descriptor with these values:

  | Field | `flow.transition` | `policy.get` | `policy.set` |
  |---|---|---|---|
  | Title | Move the flow | Read the gate policy | Change the gate policy |
  | Description | Moves the flow along one edge or gate step, or records the release gate's approval, and records the decision the step needs. Needs a valid record. A human step needs the user's approval unless the gate's mode is `auto`. A provisional step needs a version whose fast checks passed and are current. | Returns each gate's effective mode, the decision each relaxation cites, and the rigor. Without a policy file, every gate reads `ask` and the rigor `standard`. | Sets one gate's mode, the default or the rigor, and records the decision that holds the change. Refuses `auto` on `design_freeze` and `release`. |
  | Access | `write` | `read` | `admin` |
  | Stage-gate class | `none` | `none` | `none` |
  | Input contract | the transition request in `flow/flow`, which the approvals spec defines (AP-9) | an empty object | a policy-change request |
  | Payload contract | a transition payload: the stage after the call, the gate state and the decisions written | the effective policy | the effective policy and the decision written |
  | Execution mode | `sync` | `sync` | `sync` |
  | Idempotency key | none | none | none |
  | Phase | 3 | 3 | 3 |
  | Flag | none | none | none |
  | Annotations | not read-only, not destructive, not idempotent, closed world | read-only, not destructive, idempotent, closed world | not read-only, not destructive, not idempotent, closed world |

  `policy.set` is never registered as an MCP tool. Spec 008 owns `flow.guide`: its request, payload and descriptor (lead 001-Q2). In Phase 3 this spec binds each tool's body through spec 011's chain. Spec 009's `benchhand policy` commands and spec 24's MCP registration run those bindings, downstream of them. (Source: owner, 2026-11-28; lead 001-Q2 and 001-Q3; spec 011, FR-002, FR-006 to FR-008 and FR-017; critique C3.)
- **FR-053**: Each flow tool's input and payload contracts MUST have one source in TypeSpec under `contracts/`. This spec adds the transition payload with its gate entry model, the effective policy and the policy-change request. Spec 008's guide payload references that gate entry model for its open gates. The transition request is the approvals spec's. (Source: ADR-0017; constitution II; spec 011, FR-003.)
- **FR-054**: Each flow tool MUST report to spec 011's chain every file it read as an input: each record file, the policy file, and the packaged flow definition and rules bundles it loaded, under the named root `package`. It MUST report each policy-provider contribution it used as a provider, with the provider's name and version and the sha256 of its contribution files. The provenance stamp MUST come from spec 011's provenance step, built from what the tool reported, and a flow tool MUST build no stamp of its own. The flow tools call no provider process. A flow tool MUST refuse by returning an envelope, never by raising an error. (Source: spec 011, FR-026 and FR-051; ledger 001-M10; analyze check T10.)
- **FR-055**: The flow tools MUST specify no argument validation, audit, provenance, caching or telemetry of their own, which spec 011 owns. No engine decision MAY read the audit. (Source: spec 011, FR-046 and FR-057.)
- **FR-056**: The flow tools' catalogue entries MUST use spec 011's vocabularies: `flow.transition`, `policy.get` and `policy.set` have class `none`, and `requests-transition` and `records-policy-change` are retired for them. (Source: spec 011, FR-016 and FR-017.)

**Added at analyze**

- **FR-057**: The release gate, which sits on no edge, MUST be approved by a `flow.transition` step at stage `release` that records the release gate's human decision and leaves the stage at `release`. The shipped `release` stage-check condition MUST hold only at stage `release` with that decision approved. Without it, the stage check MUST refuse a `release` ask with the release gate's transition call, `needs_user` true, as the first next action. That call MUST carry `to: release`, the frozen version from `flow.frozen.version` as `version`, and a decision request for gate `release` with status `approved`, and the user supplies the approval. The transition service MUST run it as the release step, never through edge resolution. The step moves no stage and records exactly one release gate decision on that version. Without a frozen version, the call MUST be refused with the design-freeze gate's step as its next action. `auto` MUST never apply to the release gate (FR-027). The packaging tool stays with its own spec. (Source: critique C1; analyze check C1; constitution IV.)

  *Amended 2026-11-30 (H-3, H-9).* The release step is the issue commitment. It MUST also be refused unless the invariant of FR-072 still holds on the frozen version, the freeze commitment is current (FR-069), and, when the release claims trial evidence, a trial of the revision names a specimen (FR-073). The engine MUST check the invariant against the frozen identity, the sealed version manifest's sha256 and the evidence digest the freeze recorded (FR-065), twice: when the release step is approved, and again when the stage check allows a `release` ask for packaging. An approved release decision MUST NOT stand in for the second check: evidence that changed between approval and packaging refuses the packaging.
- **FR-058**: A stage of the flow definition MAY list the record documents it produces, which spec 007's validation reads (007, FR-014). The shipped flow MUST list `product.yaml` for `ground`; `requirements.yaml`, `interfaces.yaml` and `verification.csv` for `specify`; and `assembly.yaml`, `bom.csv` and `parts/` for `layout`. (Source: lead 001-Q5; ledger 007-M3; spec 007 data model, "Stage outputs".)
- **FR-059**: The shipped flow MUST place spec 005's profile-check findings at a stage: an open profile finding MUST block the edge out of `specify` and every gate after it, and MUST block nothing earlier. The profile that stage guidance reads (IR-166) is spec 008's. (Source: ledger 005-M10 and 001-M12; spec 005, FR-008, "from specify on".)
- **FR-060**: A fact that the shipped flow reads and whose producer lands after Phase 2 MUST be an optional field of its activation model, and the shipped requirement that reads it MUST guard it with `has()`, so an absent fact fails the requirement and never passes it. The engine MUST read each such fact through one named read interface: the concept handoff, the light reviews of a version, and the critique verdicts. The concept selection's decision MUST be read from the manufacturing-selection record on `main`. (Source: ledger 002-M3; critique C7; RULE-05.)
- **FR-061**: Every engine write that pairs a decision with its effect (a stage move, a policy change or a frozen marker) MUST go through one record transaction (005 FR-081) under the project lock (003 FR-069). Before it writes, the engine MUST re-check that each file it read is unchanged, and a change MUST refuse with `flow.write.conflict` and write nothing (the guard against an editor that saved meanwhile). After a crash, either every file of the one record transaction (the decision, its effect and, for a decision write, the index, a rename and the link rewrites) is in place, or none is. Recovery never overwrites a later edit. Every other flow read takes no lock: a policy snapshot, or any read that spans several record files, MUST read the record transaction generation before and after (005 FR-081) and read again once when it changed. A second change MUST refuse with `record.read_inconsistent`. The decision id still comes from the project's one allocator, `record.store.next_decision_id`, which the transaction calls under the lock. The record files a flow write may change as an effect are `product.yaml`, `policy.yaml`, `trials.yaml` and `manufacturing/selection.yaml`. A record tool that writes one of them, such as spec 013's selection refresh, MUST hold the project lock from its read of the file through its write, and the boundary writes `manufacturing/selection.yaml` as an effect (spec 013 FR-051) only inside its transaction. (Source: lead ruling 2026-12-03, bead bhn-zu8y; ADR-0026, cuts 3 to 5; 005 FR-081; 003 FR-069. The earlier commit, swap and flow-lock design is superseded; research R17 keeps it as history.)
  The write boundary MUST also do these four things for decision files (bead bhn-mol-g7o.7) inside that transaction, under the same project lock, with the same re-check of the files the call read and the same publish and recovery, and MUST NOT leave them to a second writer (spec 012, plan ruling D1):
  1. Regenerate the decision index `design/decisions/index.md` on every decision write, a new decision and an update alike, from the decision files in number order, overwriting a hand edit (spec 012, FR-008). The index is no decision, and the same decisions MUST give the same bytes.
  2. Update an existing decision under its own id (a retitle, a status change, a supersede; spec 012, FR-013, FR-014). The decision keeps its number, and the boundary alone numbers a new decision.
  3. Rename the decision file when a retitle changes its slug: the new name is created without replacing a file and the old name is removed, in the same transaction.
  4. Rewrite each Markdown link to the old file name, in the record documents the call read and in the index (spec 012, FR-013).

  After a crash, the decision file (or its rename), every effect, every link rewrite and the index are all in place, or none is: never a renamed file with a stale link. An update, rename or rewrite of a file the call did not read is refused and writes nothing. A file changed since the call read it, a decision file the index was made from that changed, appeared or vanished since, a link at the old name and a file at the new name MUST refuse with `flow.write.conflict` and write nothing; so MUST a link at the index. A decision file that does not read MUST refuse with `record.unreadable`, and two decision files with one id with `decision.duplicate`. The `DecisionWriter` seam renders one decision file; numbering and these four duties stay the boundary's. (Source: bead bhn-mol-g7o.7; spec 012, FR-008, FR-013, FR-014.)

  Superseded by the boundary duties of decision files (bead bhn-mol-g7o.7): the crash sentence above now covers every file of the one record transaction.
  History: After a crash, either both the decision and its effect are in place, or neither is.
  Superseded by security cut S26 (bead bhn-5wqf.26): the legacy settler is deleted, so the engine no longer settles `.benchhand/flow/commits/`, and `flow.legacy_state_unresolved`, `flow.legacy_settled.set_aside` and `flow.legacy_settled.kept_save` are gone. No flow step takes the project lock for a read.
  History: In a project that still holds `.benchhand/flow/commits/`, the engine MUST settle that state once before any flow read or write. The settler alone also takes the old `.benchhand/flow/.lock` exclusively and without waiting: while an old process holds it, the engine MUST refuse with `storage.busy`, whose fix is to retry once the old process has stopped. When the settler can't decide a commit (a damaged manifest, a missing set-aside for a pending commit or a conflicted commit), the engine MUST change nothing and refuse both flow reads and flow writes with `flow.legacy_state_unresolved`, and that refusal names the commit, the paths and a manual fix. The run that settles MUST report each file it leaves once, as an info with fixed text by its code. A set-aside file gives `flow.legacy_settled.set_aside`, and a decision file kept as a save gives `flow.legacy_settled.kept_save`. The info names only the project-relative path (security cut S13). That settlement is the one flow step that takes the project lock for a read.
- **FR-062**: The engine MUST open a project file only when it resolves inside the project folder, and a contribution file only inside its provider's package. It MUST read only a regular file, up to the fixed text cap. A path that resolves outside its root MUST be refused before it is read, with `flow.file.outside_root`. A file that isn't a regular file MUST be refused with `flow.file.not_regular`. The roots are spec 011's (011, FR-065). (Source: ADR-0026; security review S2, as history.)
- **FR-063**: Loading MUST refuse, with `flow.load.limit_exceeded` naming the bound, a flow, policy or contribution file over the fixed text-read cap of 4 MiB, which also serves record and CEL source reads (ADR-0026, cut 8). It MUST refuse the same way one nested deeper than the fixed YAML depth of 64 levels. These two are constants, not settings, and their keys `flow.max_file_bytes` and `flow.max_depth` are retired. One load MUST report at most its issue bound, default 100 issues (registry entry `flow.max_issues`; ceiling 1,600), then one finding with the count of the rest. There is no bound on the size of a list the engine puts into an activation: `flow.max_activation_entries` is retired and `flow.eval.limit_exceeded` is removed (ADR-0026). The shipped flow MUST fit every bound. A CEL evaluation cost budget is deferred, as spec 002 defers it (002, FR-048): the spec that first lets a less-trusted party supply a rule list or an activation MUST add it first, under the open question `cel-evaluation-cost`. (Source: security review S3 and analyze check S3, as history; ADR-0024, amendment; ADR-0026.) The registry entries left here follow plain precedence within their ceilings (009 FR-071, FR-072, FR-074; ADR-0024). Research R19 lists the entries.
- **FR-064**: A finding the engine returns MUST name a file by its project-relative path when it is inside the project, else by its absolute path. Its excerpt MUST be the one source line of the expression it locates, cut to the excerpt bound, default 200 characters (registry entry `flow.excerpt_max_chars`; ceiling 3,200), around the column, with the caret. A finding MUST NOT carry the value of a field that is not a standalone expression, or an approval's quote. Raw parser exceptions MUST NOT reach a log. A read error goes through spec 008's finding (FR-042). (Source: ADR-0026; security review S4, as history; ledger 009-M2, 010-Q3.)
- **FR-065**: The freeze MUST bind its assessment, the sealed version's manifest sha256 and the evidence digest to one snapshot: the digest MUST hash the same bytes the assessment judged, and the record transaction of FR-061 MUST write the decision and the marker with that digest, in one step. The freeze reads the manifest and each cited file once and makes no second evidence pass before it writes. It keeps FR-061's check that no record file it read was edited meanwhile. *Superseded by ADR-0026 (cut-plan §1, 007 FR-039): the earlier second verification and the `flow.freeze.changed` refusal.* Once the transaction commits, the marker keeps the snapshot's digest, so every later check of the freeze sees a later change to the cited bytes as a digest mismatch. (Source: security review S5; analyze check S5; spec 003, FR-009.)

**Added by the 2026-11-30 hybrid amendment** (each maps to the memo in [the amendment](#2026-11-30-hybrid-amendment))

- **FR-066** (H-1): The engine MUST derive the phase from the stage, the commitments and the profile on every read, and MUST NOT write it to the record. The profile MUST put every stage of the flow in exactly one phase, and loading MUST refuse a profile that leaves a stage out or names it twice. The shipped hybrid profile MUST map `ground`, `intent` and `specify` to Brief; `concept` and `layout` to Choose a design; `parts` to `design_freeze` to Develop and verify; and `release` to Issue a revision. A record at `design_freeze` MUST show Issue a revision only while a current freeze commitment on its version exists. Make and test MUST show only when the project switches it on and a current issue commitment exists. (Source: memo, "Recommendation"; owner, 2026-11-30; `4-phases-challenge.md` §6.)
- **FR-067** (H-1): Each phase of the profile MUST name its read-only view and the record data the view reads:
  - Brief: the obligations, with their verification method;
  - Choose a design: the risks and the options;
  - Develop and verify: the iterations, the coverage, and "your decisions on this version";
  - Issue a revision: the packets and their entry criteria;
  - Make and test: the trials.
  *Amended 2026-12-21 (owner, bead `bhn-g4zs0`).* A packet at the prototype's record_version is no longer upgraded in memory: the reader refuses it as `packet.unupgradable`, so the phrase "upgraded in memory when it is the prototype's" no longer holds, and such a packet is never in the view. Prototype-sealed snapshots are refused too (`evidence.prototype_sealed`; spec 012, FR-024, amended the same day).

  The engine MUST give each view's data from one server-side assessment, so the page and the agent read the same blockers. The page MUST ask nothing. (Source: memo, "Recommendation" and "Accepted findings"; owner notes on `bhn-db47`.)

  *Amended 2026-12-03 (bead `bhn-1w2n`, lead ruling).* Two views read these sources:
  - Develop and verify: the iterations are the version's expected checks, by iteration (`flow/activation` `ExpectedCheckFacts`). The coverage is the results of those checks (`flow/activation` `ResultFacts`).
  - Issue a revision: the packets are the version's validated manufacturing-check packets (`record/manufacturing-check-result`). Each is a `result.json` that spec 007's evidence reader collects from a sealed result bundle bound to the version, and that meets the contract, upgraded in memory when it is the prototype's. A packet the reader refuses is never in the view. It stays its `packet.invalid` or `packet.unupgradable` finding, in the result envelope's findings (FR-037). Their entry criteria are the facts that FR-072 reads for an issue: the expected checks at the `release` iteration, their results, the failed checks and the applicable outputs (`flow/activation` `ExpectedCheckFacts`, `ResultFacts`, `CheckId` and `OutputFacts`).

  The issue view MUST hold at most its packet bound, default 200 packets (registry entry `flow.max_view_packets`; ceiling 3,200), as a bound of the same kind as FR-063's issue bound. The bound counts the validated packets. A version with more MUST refuse the view and name the bound. The view MUST NOT drop packets to fit.
- **FR-068** (H-2): The shipped hybrid profile MUST define four commitments, each a human step that asks the user, which no profile or policy may relax (FR-027):
  - **the brief**, a new human step on the edge out of `specify`, whose basis items are each requirement and each requirement's verification plan, never the INTENT route;
  - **the approach**, the `layout_freeze` human step, whose basis items are `variant:chosen`, each candidate's scores in the concept selection, and each interface, one item per interface id. `variant:chosen` holds the chosen candidate and its decision as the version's own concept selection records them. The engine MUST read it from that selection under that stable key, never from the latest variant decision. The `variant` gate before it is agent-owned (FR-032);
  - **freeze**, the `design_freeze` human step;
  - **issue**, the release step of FR-057.

  (Source: memo, "Rejected from A"; owner, 2026-11-30.)
- **FR-069** (H-5): A commitment MUST record the sha256 of each named item of its basis, as ADR-0019 binds approved items. A brief or approach MUST be judged on every version since it was made, so a change on any of its items invalidates it. A new item, such as an added interface, is no change. A freeze or issue binds the sealed bytes of its version and of the evidence it judged, and the engine MUST record an invalidation when it sees them change. Once invalidated, a commitment MUST stay invalidated until the owner re-confirms it in chat by an explicit act, which records a new commitment, also when the bytes are restored. A reader MUST show a commitment that is invalidated as stale, with the count and list of the changed items ("Approved on v4 · 3 items changed since"). A stale commitment MUST NOT count for any later step, and a stale freeze MUST refuse issue. A commitment MUST count only under an explicit owner decision whose scope names the commitment's kind, its version and the sha256 of its basis. The decision MUST record its approval as the transition request's approval: channel `chat`, `by` naming the project owner, and the owner's quoted words. A decision with channel `auto`, or approved by anyone but the owner, authorizes no commitment. An accepted decision with another scope, or with none, authorizes no commitment either. A commitment migrated from a legacy approval, or whose decision isn't such a scoped owner decision, is unconfirmed, and MUST block freeze and issue until the owner confirms it (ADR-0019, amendment 2026-11-28). (Source: owner, 2026-11-30, decisions 3 and 4, and open question 2; ADR-0019; lead rulings on review F6 and the round-2 review.)

  Superseded by spec 012 plan ruling D6 (bead bhn-o0p6, with spec 012 FR-025, FR-058 and FR-060): a brief's or approach's basis is the named subset of its gate decision's approval scope. For the brief that subset is the `requirement` and `verification` items, and for the approach the `variant`, `scores` and `interface` items. Each basis item is `<kind>:<id>` and carries the scope item's fingerprint. That fingerprint is the shared `digest()` of `benchhand_core.record.evidence.fingerprints` over the item's value. An interface still hashes its own entry, and spec 012's plan block B6 owns its per-domain fingerprint. `digest()` writes a float the way Python's JSON does, so a value such as `8.0` hashes differently from the earlier RFC 8785 hash. No stored basis used the earlier hash. The staleness rule above is unchanged. A byte restore leaves a commitment invalidated, while a spec 012 approval item returns to `approved` (spec 012 FR-055).
  History: A commitment MUST record the sha256 of each named item of its basis, as ADR-0019 binds approved items.
- **FR-070** (H-8): Every finding a run gives MUST be recorded against its version, with its disposition and the activity that owns it, which the profile's route table sets. A finding MUST go to chat for the owner after K attempts in a row. An attempt counts only when the inputs the finding depends on changed since the last attempt: the geometry and parameters of its subject, and its run's own inputs. A rerun on unchanged inputs isn't an attempt. K defaults to 3 (registry entry `flow.escalate_after_attempts`), and a project may set its own value (ADR-0024). The findings MUST be append-only: a rerun adds findings and never removes a fail. (Source: memo, "These come from B", items 2 and 4; lead ruling on open question 4.)
  *Amended 2026-12-20 (owner decision; bead `bhn-mol-g7o.23`).* For 0.3.0, every open finding that fails or reads unknown on the version being judged MUST go to chat for the owner, once per distinct finding: its id and code in its producer bundle and that bundle's manifest, so two bundles that give the same id are two findings and two questions. A finding that passes, or one a disposition closes, asks nothing. 0.3.0 has no K and counts no attempt across versions: no finding carries `attempts`, and `flow.escalate_after_attempts` stays a valid key of `benchhand.toml` that 0.3.0 reads nowhere. Counting attempts, with the digest of each finding's inputs, is deferred to bead `bhn-mol-g7o.25`. An unknown is never a pass, never credit and never counted. A version with a stale check bundle keeps its findings out of the CEL facts, and the findings of its verified packets still ask the owner.
  History: The lead's rulings on PR #782 of 2026-12-20 set how a count across versions treats an unknown digest, a streak's check, a partial run and a version that doesn't read. They never shipped, and move with the count to bead `bhn-mol-g7o.25`.
- **FR-071** (H-7): An `accepted_not_verified` disposition MUST name one requirement, one version, one result bundle and one obligation in it, and the owner's decision. It MUST count only when that decision exists in the record, is accepted, and its scope names the same requirement, obligation, version and bundle, and the identity of that bundle's current result. It MUST apply to that one row, and only while the row's outcome is unknown. The same obligation reported by another bundle stays unverified. A result it covers MUST still read unknown. A disposition that names a pass or a fail MUST be refused, naming it, and MUST NOT count or show as accepted, not verified. A legacy decision that accepts results without naming a requirement, such as DR-023 and DR-036, MUST import as an unscoped acceptance: it counts for no result, the engine MUST NOT infer its scope, and it MUST block freeze and issue until the owner confirms or scopes it. (Source: owner, 2026-11-30, decision 2; DR-023 and DR-036; lead ruling on review F5.)
- **FR-072** (H-3, H-4): Freeze and issue MUST be refused unless the exact sealed version has a complete, current full check:
  - every check that the pinned check list (`checks_by_iteration`) selects for the version's facts is present: the `full` iteration at its stage, the `design_freeze` iteration for a freeze, and the `release` iteration for an issue, which keeps the freeze's checks. The check's identity decides what counts, so a smoke or changed-only sweep never stands in for a full one;
  - every bundle is bound to the version's manifest, its seal verifies over every file it lists, drawing sheets included, and it is complete, with an outcome for every expected obligation;
  - every applicable result is a pass, or an unknown that FR-071 accepts. A missing result reads missing, and an unknown status or `not_assessed` reads unknown, never pass;
  - every applicable output is sealed in the version, such as each made part's manufacturing outputs and drawing.

  A result is applicable only when both scope predicates hold: its obligation is due at or before the version's stage, and it is in scope for the version's service class by spec 007's `scope.in_scope()` (FR-020). The engine MUST apply both, to the expected checks, to the results and to the failed-version rule. A version with a failed applicable result of an expected check MUST stay ineligible for good. No rerun, waiver or profile change makes it eligible, and only a new candidate can qualify. A known fail outside either scope, or of a diagnostic that no check expects, blocks nothing. Diagnostics on a failed version MAY still run. The invariant MUST hold against the sealed identity both when the design-freeze step is approved and when the release is packaged (FR-057). (Source: memo, "The invariant"; owner, 2026-11-30; lead rulings on review F2, F3, F7 and F8.)
- **FR-073** (H-9): A trial MUST record the revision, the specimen, the requirement, the conditions and the observed result. Which trials are due MUST be read from the candidate version's sealed requirements, never from the live ones, so an edit of the live requirements can't remove a sealed candidate's trial obligation. Freeze MUST need a passing trial for each requirement whose sealed verification says a trial is due before freeze. Issue MUST need one for each requirement whose trial is due before issue, and, when the release claims trial evidence, a passing trial on the version. A trial MUST count only when it passed, is on the candidate version, and names a specimen and a revision. A trial due before issue, because of a requirement or because the release claims trial evidence, MUST name the exact revision being issued. A trial of another revision, or without a revision or a specimen, MUST NOT count. (Source: owner, 2026-11-30; DR-016; lead rulings on the round-2 and round-3 reviews.)
- **FR-074** (H-2, H-6): Every human step in the flow definition MUST carry `asks_user`, a boolean. A step with `asks_user: false` is agent-owned (FR-011). The four commitment steps (`brief`, `layout_freeze`, `design_freeze` and `release`) MUST have `asks_user: true`, and loading MUST refuse a profile that sets any of them to false (FR-027). A policy MAY set an agent-owned step to ask, which needs no citation, since it adds assurance. (Source: bead `bhn-db47`, acceptance 3; FR-027.)
- **FR-075** (H-10): The legacy profile MUST stay pinned for every existing project. The record MUST name the profile it runs under and its revision. A project MUST move to the hybrid profile only after a read-only preview, which shows the phase, the commitments it would migrate, each one's state, the failed versions and the newly expected checks. The migration MUST NOT backfill consent: INTENT never becomes the brief, a migrated approval becomes an unconfirmed commitment, an unscoped legacy acceptance imports unscoped (FR-071), a failed version stays failed, and running it twice writes no second decision. (Source: `4-phases-challenge.md` §6; bead `bhn-db47`, acceptance 3.)

### Key Entities

- **Flow definition**: the stage and gate graph as data. It holds the stages, the gates, the edges, the VOID scope and references to one rule list of each kind.
- **Stage**: a step of the process, from `ground` to `release`, with the record documents it produces. The record holds the current stage.
- **Gate**: a checkpoint between stages, with a kind (`single-human` or `provisional+full+human`) that sets its steps, and requirements for each step.
- **Edge**: a transition between two stages, optionally through a gate, with a guard that must hold.
- **VOID scope**: the rule that selects which later stages a VOID reopens.
- **Rule list**: an ordered first-match list of one kind (`checks_by_iteration`, `dispatch`, `fidelity`, `rigor`), whose kind fixes its output type and, except for rigor, its no-match value.
- **Policy**: the project's per-gate modes, its default mode, its rigor, and the decisions that record each relaxation.
- **Policy contribution**: a provider's rule lists by kind and its requirements by gate and step.
- **Transition request** (approvals spec): the one call that moves the flow, with an optional target, version, decision and approval.
- **Approval** (approvals spec): who decided, through which channel, and their quoted words. Channel `auto` quotes nobody.
- **Gate decision** (approvals spec): the record of a gate state (provisional, approved or void) on a version, which names the transition it approves.
- **Obligation outcome**: the evidence assessment's judgement of one obligation, after dispositions and service-class scope.
- **Stage-check rule**: the flow definition's condition for the stages at which a tool of class `seal`, `freeze` or `release` may run.
- **Tool descriptor** (spec 011): what a tool declares to the chain: its access, its stage-gate class, its contracts, its execution mode, its phase, its flag and its annotations.
- **Result envelope** (spec 008): the one shape every tool returns.
- **Next action**: a tool call that makes sense next, with the arguments the record fills, a reason and whether it needs the user.
- **Frozen marker**: the record's statement that a sealed version is frozen, with its manifest digest, its decision and its evidence digest. This spec writes it and owns its reader.
- **Write boundary**: the one path by which the engine writes a decision and its effect, as one record transaction under the project lock (FR-061).
- **Commit**: Removed (ADR-0026). A flow commit folder under `.benchhand/flow/commits/` exists only in a project written by the earlier release. Superseded by security cut S26 (bead bhn-5wqf.26): the engine no longer settles it.
  History: The engine settles it once, before any flow read or write (FR-061).
- **Pending VOID**: a VOID that a failing full check or a MAJOR light-review finding gives, in force for readers before the transition service records it (FR-017).
- **Late fact**: a fact the shipped flow reads whose producer lands after Phase 2, read through one named interface and absent until then (FR-060).
- **Phase** (added 2026-11-30): Brief, Choose a design, Develop and verify, Issue a revision or Make and test, derived from the stage and the commitments and never stored (FR-066).
- **Commitment** (added 2026-11-30): an owner approval of the brief, the approach, a freeze or an issue, with the sha256 of each item of its basis. It is current or stale (FR-068, FR-069).
- **Finding with disposition** (added 2026-11-30): one result of a run on a version, with its disposition (`open`, `waived` or `accepted_not_verified`), its route and its attempt count, which 0.3.0 leaves absent (FR-070, amended 2026-12-20). Append-only (FR-070, FR-071).
- **Trial** (added 2026-11-30): an observation on a specimen of a revision, against a requirement (FR-073).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Across the flow tests, 100% of out-of-order transitions are refused with a reason and at least one next action, and none of them moves the stage.
- **SC-002**: The shipped flow loads with 0 issues, and 100% of the prototype flow's edges at the reference commit are present in it.
- **SC-003**: A parseable flow file seeded with several independent errors reports every one of them in a single load, up to 100, each with its location. A file with more than 100 gives 100 of them and one finding with the count of the rest. A file that can't be parsed gives exactly one structural finding.
- **SC-004**: Across the gate tests, 0 gates pass on an unknown obligation, and 100% of aggregates of passes and not-assessed checks report not_assessed.

  *Amended 2026-11-30 (H-7).* Under the legacy profile this holds as it stands. Under the hybrid profile, the one exception is an unknown that a scoped owner acceptance covers (FR-071): it lets a gate pass and still reads unknown. Across the gate tests, 0 gates pass on an unknown without one, and 0 pass on an acceptance that is unscoped, on another version or requirement, or names another result.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour, not a sweep: a gate with an unknown obligation, an aggregate of passes and not-assessed checks, and (hybrid) a scoped acceptance and each way it fails to scope. The 100% reading holds by the engine's one aggregation rule, which the full listing of gate states doesn't re-prove.
- **SC-005**: 0 policies that set the design-freeze or release gate to `auto` in their own entry load. A policy with a cited `default: auto` loads, and under it both gates need the user's approval in 100% of the gate tests. *Amended 2026-11-30 (H-6):* 0 profiles that drop, move or set `asks_user: false` on any of the four commitment gates load, and 0 policies that set any of them to `auto` load. Under a cited `default: auto`, all four need the user's approval in 100% of the gate tests.
- **SC-006**: A synthetic project goes from `ground` to a frozen version with 0 hand edits of the record, under the shipped rules on spec 002's adapter, with each late fact fed through its read interface. *Amended 2026-11-30 (H-2):* under the hybrid profile, the owner is asked exactly 3 times on the way: the brief, the approach and the freeze.
- **SC-007**: In every flow test that leaves a step open, the first next action is that step's call, with `needs_user` true exactly when the step needs the user.

  *Amended 2026-12-20.* The proof is a table of distinct guidance and refusal cases, not every gate state at 100%: the 18 literal guidance rows, and a literal row for each distinct refusal (a missing step, a missing approval or stale view, an open failing finding that asks the owner (FR-070), the human step after a full pass, a provisional or absent full check on the other version, a pending VOID on the old and the new version, a VOID the user asks for, and the holds and the hand edit that offer no step). Each row pins the refusal's findings and the action's tool, arguments and `needs_user`, and every emitted transition is replayed once on a fresh copy. The sweep of every target and request shape in each gate state is dropped.
- **SC-008**: Across all 13 stages, with the release gate approved, the stage check allows `seal`, `freeze` and `release` only at the stages the flow allows, refuses 100% of the other asks, and holds 0 rules for class `none`. At `release` without the release gate's approval, it refuses every `release` ask.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: for each of `seal`, `freeze` and `release`, one stage that allows it and one that refuses it, the `seal` pair being `concept` (refused) and `layout` (allowed) at the FR-046 boundary; a class `none` ask; and the `release` ask with and without the release gate's approval. The full listing of which of the 13 stages allows which ask is checked once statically against FR-046, not against the shipped rule's own output. The stage check isn't asked at every stage.
- **SC-009**: After the state database and every cache are deleted, the stage, every gate decision and the policy read back unchanged.
- **SC-010**: Every flow tool's descriptor passes spec 011's descriptor check, and 0 MCP tools change the gate policy.
- **SC-011**: The acceptance test of each register entry this spec closes (IR-001, IR-048, IR-061, IR-083) passes.
- **SC-012**: Across the write-boundary tests, a failure is injected at each point of a record transaction. After each, a fresh read shows the whole write in force or none of it: 0 failures leave a relaxation, a stage move, a gate approval or a frozen marker in force without its decision. Of two or more calls that read the same state, 0 cases write more than one, and 0 recoveries overwrite a file that changed after the caller read it.
- **SC-013** (added 2026-11-30): Replayed under both profiles, 0 of the test project's 36 versions can freeze or issue, and v36 is refused under each.
- **SC-014** (added 2026-11-30): 0 failed versions become eligible after a rerun, a waiver or a profile change, and 0 dispositions turn a fail into an accepted result.
- **SC-015** (added 2026-11-30): 100% of freezes that miss a check the pinned check list expects are refused, naming the check, and 0 freezes count a smoke sweep as the full sweep.
- **SC-016** (added 2026-11-30): 0 record writes hold a phase, and 100% of stale commitments read as stale, with their changed items, until the owner re-confirms them.

## Assumptions

- **The record folder.** The spec says "the record" and "the policy". ADR-0023 renames the authored folder from `hw/` to `design/`. Until bead `bhn-aef` lands, the code writes `hw/`.
- **Phases.** Phase 2 builds the services: loader, interpreter, policy, merge, next actions and the stage check. Phase 3 binds the flow tools through spec 011's chain. Phase 4 swaps in the producers of the late facts (FR-060) when check orchestration and the concept and critique work land.
- **The seal stages.** FR-046 lets a version be sealed from `layout` on, the first stage whose gate approves a built version. The version-snapshots spec may narrow it.
- **No flag.** The flow tools ship with the Phase 3 server and carry no flag of their own.
- **`flow.transition` annotations.** A transition appends decisions and moves the stage, and removes no history, so it is marked not destructive.
- **Other `flow.*` tools.** `flow.gate_packet` and `flow.impact` belong to the `gate-packet` and `change-impact` capabilities, and their specs describe them.
- **Gate channels.** The interaction layer picks how a gate asks: `ask` uses the richest channel the host offers, and `chat` the conversation (ADR-0008). The engine accepts any human channel the transition request allows.
- **Transitions are synchronous.** A transition returns within the host's synchronous budget and never returns a job.

Other specs own these, and this spec depends on them:

- **Spec 011, tool contract and middleware**: the tool descriptor, the chain and its validation, policy, audit, provenance, cache and telemetry steps, and the allowed file roots (011, FR-065). Its policy step calls this spec's stage check (FR-043 to FR-046).
- **Spec 008, result envelope**: the envelope builder, the finding order, the next-action shape, a finding's line and the read-error finding (bead `bhn-9l9`, FR-037, FR-041 and FR-042). Spec 008 also owns `flow.guide`, its request, payload and descriptor, and the stage guides (IR-166, IR-175). This spec publishes the guide fragment names and the gate entry model that the guide reads.
- **The approvals spec, item 16 of the owner's list**: decision records, the transition request, provisional recording, approval scopes, changed since approval and confirmation of migrated decisions (AP-1 to AP-9). Its contract feature lands first, and this spec runs on a stub writer until then (lead 001-Q1).
- **Spec 002, the CEL pipeline** (scopes, descriptor sets, the pinned compiler, the rules bundle and the host adapter with `check` and `eval`). Its B8 writes the four shipped rule lists and their bundles at this spec's `flow/data/` path (ledger 002-M1).
- **Spec 007, the evidence assessment**, its one service-class table and `scope.in_scope()` (IR-049; lead 001-Q4). It reads this spec's stage outputs (FR-058).
- **Spec 005, the project profile check**, whose findings this spec's shipped flow places at a stage (FR-059).
- **Spec 003, version snapshots**: the sealed version and its manifest, the presence check (003, FR-037) and the collision check (003, FR-024), and the tool of class `seal`. Its baselines read this spec's frozen-marker reader. The write boundary builds on 003's project lock (FR-069) and 005's record transaction (FR-081). `.benchhand/flow/commits/` exists only in a project written by the earlier release, and the engine settles it once (FR-061).
- **The selection digest** (spec 22, `selection-assessment`), whose refresh FR-051 calls. Spec 22 delivers it as an early feature (lead 001-Q6).
- **Check orchestration** (running the checks a gate reads; Phase 4), which produces the light reviews and the full checks.

Out of scope:

- The envelope, the bounded envelope (open question `bounded-results`) and SARIF export.
- Signing decisions or preventing direct edits of the record (ADR-0003).
- The catalogue's stage classification of the other writing tools (spec 011, bead `bhn-9rf`).
- IR-081 (an undeclared backward gate), IR-173 (use-case questions) and IR-172 (the concept handoff), which their owning specs keep.

## Current state

On `main` at `bb817137`:

- **Contracts.** `flow/flow` and `flow/rules` (0.1.0, provisional), `common/cel`, `record/policy` (1.1.0), `policy/contribution` (0.1.0, provisional), `envelope/envelope` (0.1.0, provisional) and `record/decision`, with gate decisions and approval channels. Their Python models and TypeScript types are generated. The policy contract still accepts `auto` on every gate, and the flow contract still has the gate-decision request in place of the transition request.
- **Fixture.** The prototype's flow at `412b5d9`, with its four rule lists.
- **Contract tests.** The flow, policy and envelope contract tests. The policy tests run the merge on a test stand-in that evaluates the lists with every variable untyped, not on a compiled bundle.
- **Record service.** Read, write, validate, migrate and the evidence assessment, which applies dispositions and refuses with its reasons. Validation checks that an approved gate records its approval unless the policy sets that gate to `auto`, with no exception for design freeze or release. Migration removes the prototype's approval profile, writes no policy file, and reports that every gate now asks, with an action to add a policy. FR-033 is met on `main`.
- **Catalogue.** `flow.transition` is planned. `policy.get` and `policy.set` are proposed. `flow.advance`, `flow.record_decision` and `flow.record_provisional` are dropped. 38 writing tools have no stage classification yet.
- **Not built.** The shipped flow definition, the loader, the interpreter, the policy service, the merge in the engine, the CEL host adapter and rules bundle, next actions, the stage check, the flow tools' descriptors and contracts, and the `benchhand policy` commands.

## Traceability to the earlier blocks

Each FR against the block of `docs/specs/flow-engine.md` it came from. "New" marks an FR with no earlier block.

| FR | Earlier block | Earlier requirement |
|---|---|---|
| FR-001 | FE-2 | REQ-1 |
| FR-002 | FE-2 | REQ-1 |
| FR-003 | FE-1 | REQ-2 |
| FR-004 | FE-1 | REQ-3 |
| FR-005 | FE-1 (after CP-9) | new |
| FR-006 | FE-8 | REQ-15, REQ-16 |
| FR-007 | FE-4, FE-3 | REQ-4, REQ-21 |
| FR-008 | FE-4 | REQ-26 |
| FR-009 | FE-4 | REQ-26 |
| FR-010 | FE-4 | REQ-5 |
| FR-011 | FE-4 | REQ-26 |
| FR-012 | FE-4 | REQ-7 |
| FR-013 | FE-4 | REQ-6 |
| FR-014 | FE-4 | REQ-6 |
| FR-015 | FE-4 | REQ-6 |
| FR-016 | FE-4 | new, from `docs/contract/flow.md` |
| FR-017 | FE-6 | REQ-8 |
| FR-018 | FE-4 | REQ-9 |
| FR-019 | FE-5 | REQ-10 |
| FR-020 | FE-5 | REQ-11 |
| FR-021 | FE-5 | REQ-11 |
| FR-022 | FE-8 | REQ-17 |
| FR-023 | FE-5 | new, RULE-47 |
| FR-024 | none (AP-7 of the approvals spec) | removed: the approvals spec owns it |
| FR-025 | FE-7 | REQ-12 |
| FR-026 | FE-7 | REQ-12 |
| FR-027 | FE-9 | REQ-27 |
| FR-028 | FE-9 | REQ-27 |
| FR-029 | FE-7 | REQ-12 |
| FR-030 | FE-7 | REQ-13 |
| FR-031 | FE-7, FE-8 | REQ-14, REQ-15 |
| FR-032 | FE-9 | REQ-18 |
| FR-033 | FE-9 | REQ-18 |
| FR-034 | FE-9 | new, owner 2026-11-28 |
| FR-035 | FE-8 | REQ-15 |
| FR-036 | FE-8 | REQ-16 |
| FR-037 | FE-3 | REQ-19, now a reference to spec 008 |
| FR-038 | FE-10 | REQ-20 |
| FR-039 | FE-10 | REQ-20 |
| FR-040 | FE-10 | REQ-20 |
| FR-041 | FE-3 | REQ-22, now a reference to spec 008 |
| FR-042 | FE-3 | REQ-21, now a reference to spec 008 |
| FR-043 | FE-11 | REQ-23 |
| FR-044 | FE-11 | REQ-23, owner 2026-11-28 |
| FR-045 | FE-11 | new: the stage rules as flow data |
| FR-046 | FE-11 | new: the shipped stage rules |
| FR-047 | FE-12 | REQ-24 |
| FR-048 | FE-12 | REQ-24, IR-086 |
| FR-049 | FE-14 | REQ-6, REQ-8, REQ-24 |
| FR-050 | none (Phase 3 tools) | new, owner 2026-11-28 |
| FR-051 | FE-13 | REQ-25 |
| FR-052 | none (Phase 3 tools) | new, spec 011 descriptors |
| FR-053 | none (Phase 3 tools) | new, spec 011 descriptors |
| FR-054 | none (Phase 3 tools) | new, spec 011 descriptors |
| FR-055 | none (Phase 3 tools) | new, spec 011 descriptors |
| FR-056 | none (Phase 3 tools) | new, spec 011 descriptors |
| FR-057 | FE-11 | new, analyze (critique C1) |
| FR-058 | none | new, analyze (lead 001-Q5) |
| FR-059 | none | new, analyze (ledger 005-M10) |
| FR-060 | none | new, analyze (critique C7, ledger 002-M3) |
| FR-061 | FE-4, FE-7, FE-12 | new, analyze (security review S1), amended (shared decision-id allocator), amended (decision index, update, rename and link rewrites: bead bhn-mol-g7o.7) |
| FR-062 | none | new, analyze (security review S2) |
| FR-063 | FE-1 | new, analyze (security review S3) |
| FR-064 | FE-1, FE-3 | new, analyze (security review S4) |
| FR-065 | FE-12 | new, analyze (security review S5) |
| FR-066 to FR-075 | none | new, the 2026-11-30 hybrid amendment |

## 2026-11-30 hybrid amendment

The owner adopted the hybrid phase model on 2026-11-30, after a `/council-product` review. Its memo is
`.git/agent-scratch/phases-council/MEMO.md`, and the owner's decisions are on bead `bhn-db47`. The replay that this
amendment rests on is [docs/phases/phase-hybrid-replay.md](../../docs/phases/phase-hybrid-replay.md), and the
contract changes it needs are proposed in
[docs/contract/flow-hybrid-delta.md](../../docs/contract/flow-hybrid-delta.md). No contract or engine code changes
before the owner approves both.

### Changes and where the memo decides them

| Id | Change | Memo section or owner decision | FRs | Stories and criteria |
|---|---|---|---|---|
| H-1 | Phases are derived on the server and never stored. There are five, with Make and test opt-in, and each has its own view. No Verify phase. | "Recommendation"; "Rejected from B", first two items; owner decision 1 | FR-066, FR-067 (added) | US10, SC-016 (added) |
| H-2 | Four commitments ask the owner: the brief (after SPECIFY), the approach (`layout_freeze`, binding the chosen variant and the alternatives' scores), freeze and issue. No profile or policy may relax any of them. Every other human step is agent-owned by default, and at `variant` the agent recommends in chat. | "Rejected from A", first item; bead `bhn-db47`; owner, open questions 1 (A) and 2 (no) | FR-009, FR-011, FR-013, FR-025, FR-027, FR-032 (changed); FR-068, FR-074 (added) | US5 scenario 8, SC-006 (changed) |
| H-3 | The invariant: freeze and issue need every expected check present and passing on the exact sealed version, and every applicable output. | "The invariant, stated precisely" | FR-047, FR-057 (changed); FR-072 (added) | US7 scenario 6, SC-015 (added) |
| H-4 | A failed version stays ineligible for good. Only a new candidate qualifies. | "The invariant", second paragraph | FR-017, FR-049 (changed); FR-072 (added) | US3 scenario 7, SC-014 (added) |
| H-5 | A commitment carries basis hashes and goes stale when its basis changes. Stale is its own state, and re-confirming is an explicit act in chat. | "These come from B", item 3; owner decisions 3 and 4 | FR-040 (changed); FR-069 (added) | US11 (added) |
| H-6 | `asks_user` per human step. No commitment step can be agent-owned, and only an owner decision scoped to the commitment's kind, version and basis satisfies it. | bead `bhn-db47`, acceptance 3; FR-027; owner, open question 2 | FR-011, FR-027, FR-034 (changed); FR-069, FR-074 (added) | SC-005 (changed) |
| H-7 | An unknown result may be accepted, scoped to one requirement and one row of one bundle, as "accepted, not verified". A pass or a fail never can be. | owner decision 2; "The invariant" ("scoped dispositions never turn a fail into a pass") | FR-019, FR-021 (changed); FR-071 (added) | US12, SC-004 (changed), SC-014 (added) |
| H-8 | Findings with dispositions, routed to the owning activity, with escalation to chat after K attempts. | "These come from B", items 2 and 4 | FR-040 (changed); FR-070 (added) | US12 (added) |
| H-9 | Trials are tied to a revision and a specimen. They are required only when a requirement or the release purpose calls for them, and a release that claims trial evidence needs one. | "The invariant", last paragraph; bead `bhn-db47` | FR-057 (changed); FR-073 (added) | US13 (added) |
| H-10 | The legacy profile stays pinned. Opt-in migration with a preview, which never backfills consent. | "Rejected from B", fourth item (no rewrite); bead `bhn-db47`, acceptance 3 | FR-002, FR-033 (changed); FR-075 (added) | US14, SC-013 (added) |

Count: 16 FRs changed (FR-002, FR-009, FR-011, FR-013, FR-017, FR-019, FR-021, FR-025, FR-027, FR-032, FR-033,
FR-034, FR-040, FR-047, FR-049 and FR-057), 10 added (FR-066 to FR-075) and 0 removed. 3 user stories changed (US3, US5, US7), and 5 added (US10 to
US14). 3 success criteria changed (SC-004, SC-005, SC-006), and 4 added (SC-013 to SC-016). Two edge cases are added. Old
ids are kept. A changed FR keeps its text and carries an *Amended 2026-11-30* note.

### Effect on the spec 001 task beads

Read from `bd list --spec 001-flow-engine-gate-policy` on 2026-11-30: 43 task beads, not counting the epic
`bhn-k8ci`, the molecule `bhn-mol-s7y` and `bhn-db47` itself. The beads aren't edited here. Retargeting them waits
for the owner's approval.

**Unchanged (22).** The amendment doesn't touch their scope.

- `bhn-3srt`, `bhn-0yrk`, `bhn-3ki5`, `bhn-dgln`, `bhn-ftjx`, `bhn-gxp0`, `bhn-jg26`, `bhn-zmw6`.
- `bhn-ixp` (FE-11), because the stage check stays, and `bhn-crd` (FE-8).
- `bhn-1mgn` and `bhn-atn9`, the Phase 3 and 4 review gates.
- `bhn-oqqy`, `bhn-e3aj`, `bhn-2pbd`, `bhn-51k4`, `bhn-58gb`, `bhn-6en6`, `bhn-8y9r`, `bhn-bnny`, `bhn-bwew` and `bhn-fl87`.

**Retargeted (21).** The same work, with a wider target.

| Bead | Retarget |
|---|---|
| `bhn-4hxg` policy 2.0.0 | refuse `auto` on every commitment gate, `brief` and `layout_freeze` as well as freeze and release; `default: auto` leaves all four at `ask` (FR-027) |
| `bhn-5xx` FE-1 loader | load the hybrid profile's phases, commitments and `asks_user`; refuse a stage in no phase or two (FR-066), and a commitment dropped, moved or set to `asks_user: false` (FR-027, FR-074) |
| `bhn-cqv` FE-2 shipped flow | ship the hybrid profile beside the pinned legacy one (FR-002, FR-075) |
| `bhn-fcc` FE-4 interpreter | read `asks_user`; record agent-owned steps (FR-011) |
| `bhn-5yn` FE-5 obligations | add `accepted_not_verified` and refuse it on a fail (FR-019, FR-021, FR-071) |
| `bhn-bq8` FE-6 VOID | a failing full check's result makes the version failed for good; no separate failure write (FR-017, FR-072) |
| `bhn-et3` FE-7 modes | modes apply only to steps that ask; a policy may make an agent-owned step ask (FR-074) |
| `bhn-ice` FE-9 key gates | the defaults become the four commitments (FR-032, FR-068) |
| `bhn-pfx` FE-10 next actions | re-confirm a stale commitment; finding routes and escalation (FR-040) |
| `bhn-u6w` FE-12 design freeze | the invariant: expected checks from the pinned list, seals, outputs, never failed (FR-047, FR-072) |
| `bhn-lnu` FE-13 end to end | the synthetic project passes the brief and approach commitments (SC-006) |
| `bhn-g9x` FE-14 freeze after VOID | a VOID from a fail blocks the freeze for good; a VOID the user names doesn't (FR-049) |
| `bhn-bmzl` gate state and activations | add the commitment state, findings and expected checks to the activation; derive the phase (FR-066) |
| `bhn-glzn` staged gates | agent-owned human steps; a failed version can't reach them again (FR-011, FR-072) |
| `bhn-9fbb` release step | the issue commitment: invariant, current freeze, trial evidence (FR-057, FR-073) |
| `bhn-sock` flow/activation | the new variables: commitments, findings, trials and expected checks |
| `bhn-p7y1` transition and policy contracts | the transition payload carries the phase, the commitment states and the blockers |
| `bhn-sbmn` write boundary | commitments, findings and trials are effect targets |
| `bhn-v4jn` write-boundary consumers | the same, for the new writes |
| `bhn-qgpq` transition integration | the next actions and obligations above, through the public transition |
| `bhn-ur0w` Phase 2 review gate | the real-record run includes the replay's assertions (SC-013) |

**New (7)**, proposed and not created:

1. Contract: the finding-with-disposition record (FR-070, FR-071).
2. Contract: the commitment record, with basis hashes and the stale state (FR-068, FR-069).
3. Contract: the trial record and the release purpose (FR-073).
4. The phase projection and the per-phase view data, from one server assessment (FR-066, FR-067).
5. The invariant's expected-check completeness, derived from the pinned check list, and the engine-side invariant over typed exact-version facts (FR-072).
6. Finding routing and bounded escalation, with the registry entry `flow.escalate_after_attempts` (FR-070).
7. The opt-in migration to the hybrid profile, with its preview (FR-075).

**Dropped (0).**

### Engine regressions carried from the replay review

The round-2 review of PR #27 found cases where a tampered or inconsistent record could pass the replay. The replay
is design evidence for the owner gate. It models evidence eligibility over a well-formed record and
doesn't validate a tampered one, so these cases are left to the engine's evidence reader (lead ruling, 2026-11-30).
Each line is an acceptance line for the bead that must own it. The beads aren't edited here.

| Case | Owning bead | Acceptance line |
|---|---|---|
| Aggregate status contradicts the rows | `bhn-5yn` FE-5 obligations | A bundle whose status says fail while its rows pass, or the reverse, is refused as inconsistent. Its fail still makes the version failed for good after a rerun replaces it. A test covers both directions. |
| `result.json` outside the seal inventory | `bhn-u6w` FE-12 design freeze | A result file that its bundle's manifest doesn't list with its sha256 never counts as evidence. A test edits an unlisted result and sees the freeze refused. |
| A profile redefines a check's bundles | new bead 5 (expected-check completeness), with `bhn-5xx` FE-1 loader | The identity of each expected check's bundles is pinned with the check list, and loading refuses a profile that remaps it. A test changes a selector, for example a full sweep matched as `motion.default_render`, and sees the retained failure still counted. |
| One analysis bundle stands in for every FEA case | new bead 5 (expected-check completeness) | `fea.all_cases` and `fea.stale_cases` enumerate the applicable analysis cases, and each case is matched by its identity. A test with one case present and one absent sees the absent case named as missing. |
| Trial identity beyond revision and specimen | new bead 3 (trial record contract), with `bhn-9fbb` release step | A trial binds the identity of its specimen and its revision to records the engine verifies, beyond the names FR-073 requires. A test with a trial naming an unknown specimen or revision sees it refused. |
