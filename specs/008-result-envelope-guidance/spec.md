<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: Result envelope and guidance

**Feature Branch**: `specs/008-result-envelope-guidance`

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "Platform spec 17 of the owner's list, Result envelope and guidance. It covers the
`result-envelope`, `bounded-results` and `guide-service` capabilities, the `flow.guide` tool, the guide content,
the server instructions text and the bootstrap skill."

Every benchhand tool returns one result envelope, and the agent reads it to decide what to do next. The server
also reports where the project is in the process. `flow.guide` returns the stage, its steps and the next action,
and the server instructions and one short skill point the agent at it (ADR-0011). In the prototype, skills held
the whole process in prose, and a short result often hid what to act on, so the agent opened the full JSON
(IR-200).

Actors:

- **The agent** reads results and calls `flow.guide`. It acts on the first finding and the next actions.
- **A subagent** with a role, such as the part designer, asks the guide for its own steps for one unit of work.
- **The guide author**, a benchhand maintainer, writes and reviews the stage guides.
- **The user** answers at gates when the guidance tells the agent to ask.

Boundary:

- **This spec owns:**
  - the envelope's shape and the envelope builder, with the status rules;
  - the finding shape, the order rule for every tool, and the first-actionable rule;
  - the finding for malformed input, such as a YAML error;
  - bounded results: the cut, the estimate, the retrieve handle and its lifetime;
  - the next actions an envelope needs for its status;
  - the guidance text and `flow.guide`;
  - the stage guide content;
  - the text of the server instructions, the bootstrap skill and the agent profile bodies.
- **Spec 001 (flow engine and gate policy) owns** the next actions it derives from the gate state (its FR-038 to
  FR-040, bead `bhn-pfx`) and the transition call. Its FR-037, FR-041 and FR-042 move to this spec (owner,
  2026-11-28).
- **The MCP server spec, list item 24, owns** transport, tool registration, and how the instructions and the
  envelope reach the host.
- **Spec 011 (tool contract and middleware) owns** the descriptor shape, the retrieve call's access, class, mode
  and phase (its FR-058), and the middleware chain: input validation, audit, the stage check and the cut's call
  site. It also owns the provenance stamp and the tool-name scalar, which this spec's envelope references. This
  spec writes the descriptors of `flow.guide` and the retrieve call, and owns what those tools return (lead
  001-Q2 / 008-Q1).

## Clarifications

### Session 2026-11-28

- Q: Who owns the envelope builder, spec 001 or spec 008? → A: Spec 008 owns the envelope builder and the finding order. Spec 001 keeps only the next actions it derives from the gate state. Bead `bhn-9l9` moves here at the tasks step.
- Q: What `warm` does a result report when no provider ran, or when several did? → A: `true`, with the reason "no provider ran", when no provider ran. `false` if any provider started cold, naming it.
- Q: Does this spec take on bounded results? → A: Yes. A result can be cut short, with `truncated`, an estimate of what was left out and a handle to fetch the rest. The spec states how the handle is fetched and how long it stays valid, tied to the session as jobs are. What a truncated result leaves out never counts as pass (RULE-05). IR-204 maps here.
- Q: Should a finding carry the measured value and the limit as structured fields? → A: Yes, as quantities once spec 005 defines a quantity type: a value plus a unit from a fixed list. The message text stays as well. Bead `bhn-yft` maps here. Spec 005 owns the type, `common/quantity` (ledger 005-M2).
- Q: What does `unit` in `flow.guide(role, unit)` mean? → A: One item of the record, such as a part number or a concept variant. The guide narrows its gates, findings and next action to that item.

### Decisions applied at analyze, 2026-11-28

The lead settled these, and the owner answered 008-Q3 (cross-spec ledger):

- Spec 008 owns `flow.guide`'s request, payload and descriptor (lead 001-Q2 / 008-Q1).
- Spec 011's chain calls the cut after the outbound provenance step and before the outbound audit, policy and validation steps (lead 008-Q2; spec 011 FR-063).
- The size bound applies to MCP results only, and the command line prints the whole result (owner 008-Q3).
- `Finding.line` and the order rule are Phase 2 (lead 008-Q4).
- The `result_handles` table keeps each cut result's tool and allowed arguments for the re-run call (lead 008-Q5).
- A finding may name only its `subject`, with neither `path` nor `argument`. It gains an optional `host_path`, shown as read (superseded by security cut, owner item 62; bead bhn-9l9; History: "shown with `~`"), and an optional `column` that needs `line` (lead 010-Q3 / 009-M1 / 002-M6).
- A check whose findings are warnings only passes, with the warnings listed (lead, from spec 005's question 7).

The lead settled these at the analyze check, 2026-11-28:

- Spec 011's fallback is the one over-bound shape. FR-053 lists, per status, the ordinary guarantees it overrides. An `error` result always shows at least one finding, and the cut is decided against the chain's budget, not the bound.
- Retrieval is exact for the saved items it shows and says when it is lossy. Stand-in findings carry `synthetic: true`. After a fallback, the leading parts return the saved guidance, reason, next actions, artifacts and stamp, split across parts when they don't fit in one (FR-054).
- A handle whose row names another project gets the refusal of an unknown handle, with no replay data and no tool name.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The first finding is the one to act on, with its subject and location (Priority: P1)

A build, a check or a record read returns findings. The first one is the first that blocks, and it names what is
wrong, where, and by how much: the part and the model file's line for a build error, the two parts and the
overlap volume for an interference, the subject, the measured value and the limit for a measured quantity.

**Why this priority**: The agent reads the top of a result. The prototype's short line said only
`interference`, or gave a message without the part and line, so the agent made one more call per failure
(IR-200, edit-loop design note, gain 4).

**Independent Test**: Build envelopes from a synthetic interference result, a build error with a file and line,
a form check that exceeds a limit, a YAML error, and a result with information, warning and error findings
mixed. Check the order and the first finding's subject, location and values.

**Acceptance Scenarios**:

1. **Given** a result with an information finding, a warning and an error, in that order, **When** the envelope is built, **Then** the error comes first, then the warning, then the information finding. The guidance names the error's subject and `path:line`.
2. **Given** an undeclared overlap between two parts, **When** the check result is built, **Then** the first finding's subject is the first part number. Its message names both part numbers and the overlap volume in mm³.
3. **Given** a build that fails at a line of a part's model file, **When** the result is built, **Then** the first finding has the part number as its subject. Its path is the model file and its line is the 1-based failing line.
4. **Given** a wall thinner than its guideline, **When** the result is built, **Then** the finding's message names the part, the measured thickness and the limit. Once spec 005 defines the quantity type, the finding also carries both as quantities.
5. **Given** a YAML error in a record, **When** it is read, **Then** the result has status `error` and a finding with the file, the line and the offending value.

---

### User Story 2 - Every result has the same honest shape (Priority: P1)

Every tool result says whether it ran warm, gives a verdict no stronger than its weakest part, and names what it
left out. A long call returns a job with the follow-up call already filled in.

**Why this priority**: The agent and the user judge a result by its headline. A check that passes while part of
it is unknown, or a sweep that skips pairs and reports complete, misleads them (IR-078, constitution V).

**Independent Test**: Build envelopes for each status, with a warm provider, a cold one and no provider. Add a
check result with one unknown part, one with passes and a not-assessed part, and a sweep that leaves pairs out.
Check `warm`, the verdict and the findings against the contract.

**Acceptance Scenarios**:

1. **Given** a result from a provider that took the cold path, **When** the envelope is built, **Then** it carries `warm: false` with a reason that names that provider.
2. **Given** a tool whose work ran in no provider, **When** the envelope is built, **Then** it carries `warm: true` with the reason "no provider ran".
3. **Given** a check whose parts are pass and not assessed, **When** the envelope is built, **Then** the verdict is `not_assessed`, never `pass`.
4. **Given** a check with one unknown part and the rest passing, **When** the envelope is built, **Then** the verdict is `unknown`.
5. **Given** a sweep that leaves out the joint pairs, **When** the envelope is built, **Then** a finding names the pairs it left out and why, and the verdict is not `pass`.
6. **Given** a call that returns `pending`, **When** the envelope is built, **Then** its next actions include the job follow-up call with the job id filled in.

---

### User Story 3 - A large result is cut short, with a handle to the rest (Priority: P2)

A result too large for the host comes back cut short. It says so, estimates what it left out, and hands the agent
a call that fetches the rest. The part it shows still starts with the first actionable finding, and its verdict
covers the whole result.

**Why this priority**: Hosts cap tool output, and the prototype's assembly drawing printed about 24 KB of JSON
instead of a short summary (IR-204; design plan §11).

**Independent Test**: Build a check result with more findings than the bound allows, fetch the rest through the
handle, and compare the parts with the whole result. Fetch with a handle from an ended session.

**Acceptance Scenarios**:

1. **Given** a check result whose findings exceed the bound, **When** the envelope is built, **Then** it sets `truncated`, shows the first error first, and estimates the findings it left out by severity. Its next actions list the retrieve call with the handle filled in.
2. **Given** a handle, **When** the agent makes the retrieve call, **Then** it gets the next part of the result in its original order, with another handle if more remains.
3. **Given** a failing result whose shown part leaves out some errors, **When** the envelope is built, **Then** the verdict is `fail`, and the estimate counts the errors left out.
4. **Given** a handle from a session that has ended, **When** the agent makes the retrieve call, **Then** it is refused with a reason and a next action that runs the original call again.
5. **Given** an assembly drawing with a large report, **When** the drawing tool returns, **Then** its result stays under the bound and lists the full report as an artifact.

---

### User Story 4 - `flow.guide` tells the agent where it is and what to do next (Priority: P2)

At any point the agent calls `flow.guide`, with a role and a unit if it is a subagent. The guide returns the stage
and its goal, the steps for that role, the tools that matter now and when to use them, the open gates and what
each needs, and the next action.

**Why this priority**: The guide replaces the prototype's per-skill process prose. With it, a new session or a
subagent starts without reading skills (ADR-0011).

**Independent Test**: For a record at each stage, call the guide as the lead and as each role the flow names.
Check the returned parts, the fragment chosen and the next action against the transition result in the same
state.

**Acceptance Scenarios**:

1. **Given** a record at `parts`, **When** the part designer calls the guide for one part, **Then** it gets the part-unit steps, the tools relevant now, and that part's gates, findings and next action only.
2. **Given** a role that has no fragment at the stage, **When** it calls the guide, **Then** it gets the lead's fragment.
3. **Given** a record with an open human gate, **When** the lead calls the guide, **Then** the gate is listed with what it needs. The next action is the first one a transition result in that state lists.
4. **Given** an approved profile with FEA and stack-up off, **When** the guide lists the tools relevant now, **Then** neither check is in the list or in the next action.
5. **Given** no open project, **When** the agent calls the guide, **Then** it gets the steps to open or start one and the next action to open a project.

---

### User Story 5 - The guide content is reviewed and tested like code (Priority: P2)

The stage guides are the main prose asset (ADR-0011). Each stage and role resolves to a fragment, every embedded
example validates, and register entries that the prototype's prose got wrong have tests.

**Why this priority**: A guide example that the record checks reject, or a question that offers a test print to
pass a gate, sends the agent the wrong way at every run (IR-153, IR-171).

**Independent Test**: Run the guide tests over the shipped guides: fragment resolution, example validation, the
prose lint and the content cases from the register.

**Acceptance Scenarios**:

1. **Given** the shipped flow, **When** the guide test runs, **Then** every stage resolves for the lead and for every role the flow names, and each anchor exists.

   *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour. Test the lead's guide for one stage. Test a role's guide for one stage where it has its own fragment. Test a role at a stage where it has no fragment: it gets the lead's fragment (FR-015). Test a role the flow doesn't name: it is refused. Test a missing fragment file and a missing anchor apart: each is an `error` result with the finding `guide.fragment_invalid`, not a `refused` one. Every stage, every role and every anchor is a full listing, checked once statically over the flow and the fragment files.
2. **Given** an example record in a guide, **When** the guide test runs, **Then** it validates against its contract.
3. **Given** the start questions, **When** the guide test runs, **Then** none of them offers calibration or a test print as a way to pass a gate.
4. **Given** the intent-stage guide, **When** the guide test runs, **Then** it asks two questions and records both answers as requirements. The first asks whether the product targets one model or a class of equipment. The second asks which power and data routes are allowed.

---

### User Story 6 - A new session finds benchhand from one short text (Priority: P3)

The server instructions and the bootstrap skill say the same short thing: this project uses benchhand, call
`flow.guide` first and whenever unsure, follow its next action, and ask the user at gates. Agent profiles keep
only their role. The guide says when to use each tool it lists, so a tool's descriptor needs to say only what
the tool does and what it needs.

**Why this priority**: Hosts cut instructions and defer tool lists. Codex keeps 512 characters of instructions,
and Claude Code and OpenCode load tools on demand (design plan §9).

**Independent Test**: Read the instructions text, the bootstrap skill and a generated agent profile body, and
check their length and message. Check that the guide gives a when-to-use note for every tool it lists.

**Acceptance Scenarios**:

1. **Given** the server instructions, **When** they are cut to their first 512 characters, **Then** the cut text still holds the whole bootstrap message.
2. **Given** the bootstrap skill, **When** it is read, **Then** it is about 20 lines and carries the same message as the instructions.
3. **Given** an agent profile body, **When** it is read, **Then** it states the role and tells the agent to call `flow.guide` with its role and unit, and holds no process steps.

---

### Edge Cases

- A result has warnings and information findings but no error: the first warning comes first.
- Two errors from different producers: they keep the producers' order after the order rule is applied.
- A finding line of 0 or below: the contract refuses it.
- A finding that names both a project file and a tool argument: the contract refuses it. A finding that names neither is valid only when it names its `subject`, such as a doctor check about the machine.
- A finding with a `column` but no `line`: the contract refuses it.
- A check whose findings are warnings only, and whose parts all pass: the verdict is `pass`, and the warnings are listed.
- A check ran in several providers, one warm and one cold: `warm` is false and the reason names the cold provider.
- A result just under the budget that spec 011's chain passes: it is not cut, and it carries no handle. A result over that budget but under the bound is cut, because the chain's later steps can still add findings.
- The retrieve call's own part is over the bound: it is cut again, with a handle to the next part.
- The parts the cut keeps whole don't fit on their own: the result is spec 011's fallback, and everything else, the guidance included, stays in the saved result.
- The first finding doesn't fit beside the parts kept whole. An `ok`, `refused` or `pending` result then shows no findings, its guidance still names the first finding, and the first retrieved part starts with it. An `error` result always shows at least one finding: it becomes spec 011's fallback, whose `chain.result.over_bound` finding points to the saved result.
- The saved result holds an item that no part can show: retrieval is lossy, the part says so, and the command line prints the item whole.
- One finding, one item of a marked list or an unmarked payload is too large for an empty retrieved part: that part shows a stand-in finding that names the item by a JSON Pointer into the saved whole and gives its size, and the next part goes on.
- The same call on the command line: the result is printed whole, with no handle.
- A handle from another project: refused as if it named no saved result, with no re-run call and no tool name, whether its session is live or ended.
- A handle from another session of the same project: refused as an ended session's handle is.
- The session's saved results are full: the oldest are dropped to make room, and their handles are refused with the re-run call.
- A handle that names no saved result: the retrieve call is refused with a reason.
- A client disconnects and reconnects while the server runs: its handles still work.
- `flow.guide` with a role that is not an agent profile the flow knows: refused with a reason, and a next action that calls the guide as the lead.
- `flow.guide` with a unit the record doesn't have: refused with a reason that names the unit, and a next action that calls the guide without it.
- `flow.guide` with a unit that names two items of the record: refused with a reason that names both, and a next action that calls the guide without it.
- `flow.guide` with a unit that no open gate or next action concerns: the guide says nothing is open for it, and lists no next action of another item.
- A guide fragment name that climbs out of the guide folder: the guide refuses it.
- A record value or a parser excerpt that reads like an instruction: the guidance quotes it as data, and it adds no step and no next action.
- A guide fragment names an anchor that the file doesn't have: the guide test fails.
- The guide is called while a job runs: the job and its follow-up call appear in the next actions.
- A host cuts the server instructions to 512 characters: the cut text is still the whole message.

## Requirements *(mandatory)*

### Functional Requirements

**The envelope**

- **FR-001**: The envelope contract MUST stay the one source of the result shape. Each change to it MUST follow the contract versioning rules, with a version bump and a migration note. (Source: ADR-0017; constitution II; `docs/contract/versioning.md`.)
- **FR-002**: Every tool result MUST carry `warm` at the envelope's top level: whether the work ran on a warm path, with a reason that is required when it did not. (Source: owner, 2026-11-27, edit-loop design note Q5 and gain 2.)
- **FR-003**: A result whose work ran in no provider MUST carry `warm: true` with the reason "no provider ran". A result MUST carry `warm: false` if any provider it used started cold, with a reason that names that provider. The reason MUST be at most 200 characters; with several cold providers, it names the first and counts the others, so spec 011's fallback has a fixed maximum. (Source: owner, 2026-11-28, clarify; edit-loop design note, gain 2; analyze check C1.)
- **FR-004**: The verdict MUST be able to say `not_assessed`, and MUST NOT be stronger than the result's weakest assessed part, in the order fail, unknown, not_assessed, pass. A result of passes and not-assessed parts MUST give `not_assessed`. Spec 001 FR-021 applies the same order at the gate. A warning or information finding MUST NOT lower the verdict: a check whose findings are warnings only, and whose parts all pass, gives `pass` and lists the warnings. (Source: RULE-34; IR-078; constitution V; lead, 2026-11-28, from spec 005's question 7.)
- **FR-005**: Some results leave out items they were asked to cover, such as pairs of a sweep or checks of a run. Such a result MUST carry a finding that names what it left out and why, and its verdict MUST NOT be `pass`. (Source: IR-078; RULE-05.)
- **FR-006**: A `pending` result MUST list the job follow-up call, `jobs.status` or `jobs.result`, among its next actions, with the job id filled in and `needs_user` false. (Source: `docs/contract/envelope.md`, "Long calls"; ADR-0018.)

**Findings**

- **FR-007**: The finding contract MUST carry the optional 1-based `line` that FR-036 needs. (Source: edit-loop design note, gain 4; bead `bhn-4vc`; IR-085.)
- **FR-008**: Every tool MUST order its findings by severity: errors first, then warnings, then information findings. Within a severity the producer's order stays. The first finding is then the first actionable one, as constitution V and FR-036 require. (Source: owner, 2026-11-28; edit-loop design note, gain 4; the prototype's `emit.py` `blocking_of`.)
- **FR-009**: The envelope's reference documentation MUST state the order rule of FR-008. (Source: edit-loop design note, gain 4.)
- **FR-010**: An interference finding MUST set its subject to the first part number, and its message MUST name both part numbers and the overlap volume in mm³. (Source: edit-loop design note, gain 4; IR-200.)
- **FR-011**: A build-error finding MUST set its subject to the part number, its path to the model file and its line to the failing line, when the kernel reports them. (Source: IR-200; edit-loop design note, gain 4.)
- **FR-012**: A finding about a measured quantity MUST name its subject, the measured value with its unit and the limit it was judged against, in its message. Once spec 005 defines the quantity type, the finding contract MUST also be able to carry the measured value and the limit as quantities. A finding that carries them MUST still name both in its message. (Source: owner, 2026-11-28, clarify; bead `bhn-yft`; prototype bead `benchhand-u9o7`.)

**Guidance text in results**

- **FR-013**: When a result's next actions include a call with `needs_user` true, its guidance MUST give the chat steps. The agent presents what the user needs and asks. It then passes the reply to the call, with the user's words quoted and channel `chat`. A richer channel is the interaction layer's choice. (Source: ADR-0018; design plan §11, the human-gate last resort.)

**`flow.guide`**

- **FR-014**: `flow.guide`, with an optional role and an optional unit, MUST return:
  - the current stage and its goal;
  - the steps for that stage and role, from the stage's guide fragment;
  - the tools relevant now, each with a short note on why and when to use it;
  - the open gates and what each one needs;
  - the next action.

  (Source: ADR-0011; design plan §9.)
- **FR-015**: A role with no fragment at the current stage MUST get the lead's fragment. A role that the flow doesn't name MUST be refused, with a reason and a next action that calls the guide as the lead. (Source: `docs/contract/flow.md`, `FlowGuides`; `docs/contract/envelope.md`, the `refused` status.)
- **FR-016**: A unit MUST name one item of the record, such as a part number or a concept variant. The guide MUST then narrow its open gates, findings and next action to that item. Which gates and next actions concern the item MUST come from the flow engine's state, not from an argument value that happens to equal the unit. A unit that the record doesn't hold MUST be refused, with a reason that names it and a next action that calls the guide without it. A unit that names two items of the record MUST be refused the same way, with a reason that names both. When no open gate or next action concerns the unit, the guide MUST say so and MUST NOT list another item's next action. (Source: owner, 2026-11-28, clarify; design plan §9, `flow.guide(role?, unit?)`; critique C5.)
- **FR-017**: The guide's open gates and next action MUST come from the flow engine's state and next actions, the same ones a transition result in that state would carry (spec 001 FR-038 to FR-040). The guide MUST read gate state through spec 001's gate-state reader, which ignores pending decisions and applies pending VOIDs (spec 001 FR-017, FR-061). The guide MUST NOT derive them a second way. A call without a unit MUST give the transition result's first next action. A call with a unit MUST give the engine's first next action for that unit. (Source: ADR-0011; design plan §9; critique C5; spec 001 analyze, For other specs.)
- **FR-018**: The tools relevant now MUST leave out any check that the approved profile or the policy turns off. The checks listed MUST come from the flow's checks-by-iteration rule list, not from the guide prose. (Source: IR-166; ADR-0014.)
- **FR-019**: `flow.guide` MUST NOT write the record or move the stage, and it MUST return synchronously within the host's call budget. This spec writes its descriptor in spec 011's shape, with access `read`, class `none` and mode `sync`. (Source: capability catalogue, `flow.guide` `access: read`, `envelope: sync`; constitution IV; ADR-0018; lead 001-Q2 / 008-Q1.)
- **FR-020**: With no open project, `flow.guide` MUST return status `ok` with the steps to open or start a project and a next action to open one. (Source: design plan §9, "Call `flow.guide` before starting"; the behaviour is an assumption, see Assumptions.)

**Guide content**

- **FR-021**: Each stage of the shipped flow MUST resolve to an existing guide fragment and anchor for the lead and for every role the flow names there, and a test MUST check it. (Source: design plan, Verification, "`flow.guide` covers every stage and role"; `docs/contract/flow.md`.)

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour, as in the guide test's first scenario, including the role fallback to the lead's fragment and the two `guide.fragment_invalid` paths: the full listing of stages, roles, fragments and anchors is checked once statically, not by a case for each.
- **FR-022**: The guide content MUST be cut per stage from the prototype's skill and flow prose and keep its behaviour, except where a register entry changes it. (Source: design plan §9; constitution VIII.)
- **FR-023**: Every example a guide embeds MUST validate against its contract in a test. (Source: IR-153.)
- **FR-024**: No guidance, in a result or in a guide, may offer calibration or a test print as a way to pass a gate. A test MUST check the start questions and the builder's guidance texts for it. (Source: IR-171; RULE-03; task review T10.)
- **FR-025**: The intent-stage guide MUST ask whether the product targets one model or a class of equipment, and which power and data routes are allowed, and MUST record both answers as requirements. The guide's example of the recorded answers MUST hold both as requirements and validate. (Source: IR-175; task review T10.)
- **FR-026**: The guides MUST state that each product variant or size class is its own project, and that assembly configurations exist only for operating envelopes. (Source: RULE-06.)
- **FR-027**: The guide prose MUST pass the prose lint, and a change to it MUST be reviewed like a code change. (Source: ADR-0011, Consequences; constitution, Development Workflow, "Docs".)
- **FR-028**: The guide content MUST have one source. `flow.guide`, the stage prompts, the guide resources and Skills over MCP MUST publish that source and nothing else. This spec owns the content and its rendering. The MCP server spec delivers the prompts and resources, and Phase 6 delivers Skills over MCP. (Source: design plan §9; capabilities `guide-service` and `skills-over-mcp`.)

**Bootstrap text**

- **FR-029**: The server instructions MUST say: "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; ask the user at gates as instructed." Their first 512 characters MUST hold that whole message. (Source: design plan §9.)
- **FR-030**: The bootstrap skill MUST be about 20 lines, MUST carry the same message as the server instructions, and MUST hold no process steps. A test MUST check that both texts carry the message. (Source: design plan §9; ADR-0011.)
- **FR-031**: Each agent profile body MUST state only its role and tell the agent to call `flow.guide` with its role and unit. (Source: design plan §9; ADR-0011.)
- **FR-032**: Every tool the guide lists MUST carry the guide's note on when to use it. A tool's descriptor, in spec 011's shape, then needs to say only what the tool does and its preconditions. (Source: design plan §9; owner, 2026-11-28, spec 011 owns the tool descriptors.)
- **FR-033**: Every guidance path MUST work on the baseline host, which has plain tool calls and text results only. No guidance may depend on prompts, resources or Apps reaching the model. (Source: ADR-0018; constitution I.)

**The envelope builder**

- **FR-034**: One envelope builder MUST make every tool's result. Each result MUST have status `ok`, `refused`, `pending` or `error`, with the parts each status requires. A verdict MUST be set only by a check, and only on an `ok` result. (Source: owner, 2026-11-28, clarify; spec 001 FR-037; ADR-0011; `docs/contract/envelope.md`.)
- **FR-035**: Malformed input MUST give status `error` with findings, never a crash. A YAML error MUST be a finding with its file and its location, the line and the column when the parser gives them. It MAY quote the offending value only when that value is a scalar, as one line, as written, cut to the quote bound of 005 FR-082. It MUST NOT quote a whole object or array. It isn't masked or replaced. The offending value and the parser's raw text MUST NOT reach a log. (Source: owner, 2026-11-28, clarify, spec 001 FR-042 and FR-064, IR-085, RULE-08; ADR-0026, cut 10.)
- **FR-036**: A result's first finding MUST be its first actionable one, and its guidance MUST name that finding with its subject and its location. The location shown depends on what the finding names: `path:line` (with `:column` when it has one), `path`, the argument's pointer, the `host_path`, or the subject alone. Examples are a build error's part number and file line, or a blocking pair and its overlap volume. When no finding is an error, the guidance MUST say that nothing blocks, and still name the first warning. The order and this guidance MUST follow the findings present when the cut runs, so findings that spec 011's steps add before the cut count. `bound()` MUST re-derive them first, through the builder's `refresh_guidance()`, on every MCP result, cut or not. On the command line, where nothing is cut, spec 011's chain MUST call `refresh_guidance()` at the same point, after its outbound provenance step. Findings that spec 011's outbound audit, policy and validation steps or its commit add after the cut, or after `refresh_guidance()` on the command line, carry `after_cut: true` and are appended after the part shown in step order, so they don't change its order or its guidance (spec 011 FR-028; analyze.md, owner question 3). The one exception is outbound validation's error, which goes first because it reports on the result as sent. Findings added after the cut aren't in the saved result. Spec 011's fallback (its FR-063) keeps the guidance in the saved result, and is the one case where the part shown doesn't name the first finding. (Source: owner, 2026-11-28, clarify, spec 001 FR-041, constitution V, edit-loop design note gain 4, critique C6.)

**Bounded results**

- **FR-037**: Every tool result on the MCP surface MUST stay under one size bound, the same for every tool: default 20,000 bytes (registry entry `envelope.result_bound_bytes`; minimum 16,384, ceiling 320,000). The command line and `debug call` print the whole result and never cut it. A result over the bound MUST be cut short and set `truncated`. The cut MUST fit the budget that spec 011's chain passes, which is the bound less the chain's reserve (spec 011 FR-063). Whether a result is cut MUST be decided against that budget, not the bound. A result that fits the budget MUST NOT be cut. One over it MUST be cut even when it is under the bound, because the later steps can add up to the reserve. The final wire size MUST then be at most the bound, whatever the later steps add. The cut MUST keep these parts whole: status, verdict, `warm`, reason, guidance, next actions, job, artifacts and provenance. It MUST shorten only the findings and the payload lists that the payload contract marks. A marked list MUST be one whose every prefix validates against the tool's resolved payload contract, so a cut payload validates, and so does each part the retrieve call returns. Spec 011's outbound validation (its FR-037) then passes on a cut result. The result MUST be spec 011's fallback (its FR-063) in two cases: the parts kept whole don't fit the budget on their own, or an `error` result's first finding doesn't fit beside them. FR-053 gives its fields and overrides. That fallback is the one over-bound shape. The parts it leaves out stay in the saved result, which the handle returns whole (FR-039). (Source: owner clarify and 008-Q3, 2026-11-28, capability `bounded-results`, lead with spec 011 plan M3 and A6, spec 011 FR-063, critique C1 and C2, IR-204, design plan §11 on client output limits.)
- **FR-038**: A truncated result MUST carry an estimate of what it left out: the number of findings left out at each severity, and the size of the payload left out. (Source: owner, 2026-11-28, clarify.)
- **FR-039**: A truncated result MUST carry a retrieve handle. Its next actions MUST list the retrieve call with the handle filled in and `needs_user` false. The handle MUST be opaque: a random token that holds no project path, session id or count. The retrieve call MUST only read, and MUST never run the original call. It MUST return the next part of the saved result, in its original order, as an `ok` envelope under the same bound, whose payload names the whole result's status and verdict. When more remains, that envelope MUST be truncated again, with a handle to the next part. Retrieval MUST be exact for every saved item a part shows. The whole result's findings MUST equal the findings shown followed by each part's findings, leaving out every finding with `synthetic: true` (a stand-in, FR-049, or spec 011's `chain.result.over_bound`) and every finding with `after_cut: true` (spec 011 FR-028). A saved finding never carries `after_cut`. Each marked list MUST equal its slices joined in the same order, and each unmarked payload field MUST equal the whole's. The leading parts retrieved after a fallback (FR-053) MUST also carry the saved whole's guidance, reason, next actions, artifacts and stamp, as FR-054 sets out. An item that no part can show makes the retrieval lossy, and its part MUST say so (FR-049). The join then equals the whole less the items the stand-ins name, and the command line prints those items whole. This spec writes the retrieve call's descriptor with the values of spec 011's FR-058. (Source: owner, 2026-11-28, clarify; ADR-0018, readable content through a tool; critique C2; security review S1 and S5.)
- **FR-040**: A retrieve handle MUST be bound to the project and the session of the call that made it. Spec 011's chain passes both from the call context (its FR-069). It MUST stay valid until the session ends, as a job does (spec 004 FR-001). A client that disconnects while the server still runs MUST still be able to fetch with it. A handle whose saved row names another project MUST get the same refusal as a handle that names no saved result, whether its session is live or ended. Both get the same code, reason and next action, `flow.guide`, with no re-run call and no tool name. A handle from another session of the same project MUST be refused as an ended session's handle is. After the session ends, the retrieve call MUST be refused with a reason. Its next action runs the original call again with its arguments only when all of these hold:
  - the tool is still registered for the call's surface, with access `read`;
  - the saved arguments validate against the tool's current input contract.

  Otherwise the next action is `flow.guide`, and the reason names the original tool, so the agent can call it again after checking. The saved row MUST hold only the tool name and, for a `read` tool, its arguments. The arguments aren't scanned for values. The rows MUST be removed after the configured handle retention (registry entry `envelope.handle_retention_days`, default 14 days) or past the configured newest rows (`envelope.handle_max_rows`, default 1,000), each with plain precedence within its ceiling (ADR-0024, amendment). The lookup MUST apply that retention itself: a row past it counts as no row, even when no write has removed it yet. When no row exists, because no project was open, the table was deleted, the row is past the retention or the state database is unavailable, the next action is `flow.guide`. (Source: owner clarify, 2026-11-28, lead 008-Q5 and spec 011 plan A7, spec 011 FR-069, edit-loop design note Q2, critique C4, security review S1, S2 and S5.)
- **FR-041**: The cut MUST NOT change the status or the verdict. Both MUST come from the whole result, never from the part shown, and a truncated result MUST NOT report pass for what it left out. The findings MUST be cut after FR-008 orders them, so the part shown starts with the first actionable finding. When the first finding doesn't fit beside the parts kept whole, an `ok`, `refused` or `pending` result MUST show no findings. Its guidance MUST still name the first finding, and the first retrieved part MUST start with it. An `error` result MUST show at least one finding: it becomes spec 011's fallback, whose one `chain.result.over_bound` finding points to the saved result (FR-053). When the cut leaves out errors, the guidance MUST say how many. (Source: owner, 2026-11-28, clarify; RULE-05; constitution V; critique C1.)
- **FR-042**: When a tool writes its full report as a file, such as the assembly drawing's report, its result MUST list that file as an artifact by absolute path, in the part shown. (Source: IR-204; `docs/contract/envelope.md`, artifacts.)

**Tool arguments and the tool contract**

- **FR-043**: A finding about a tool argument MUST be able to name the argument without a project file. It MUST carry the JSON Pointer of the argument in the call's arguments and the schema path of the rule that failed. A finding MUST NOT name both a project file and a tool argument. A finding that names neither MUST name its `subject`, such as a doctor check about the machine or a provider's host diagnostic. Refusal findings of other specs' tools, such as spec 004's, use this argument finding. This change to the finding contract is a minor version, and it MUST land before spec 011's validation step is built, which blocks on it. (Source: lead with spec 011 plan M1, lead decision 010-Q3 / 009-M1 / 002-M6, ledger 004-M9, spec 011 FR-035 and FR-038, RULE-08.)
- **FR-044**: The project-relative path rule of `Finding.path` MUST be one named path scalar in the finding contract. `Finding.path` and the provenance stamp's input paths MUST both reference it. The change accepts the same instances as before, so it is a patch version. (Source: lead, 2026-11-28, spec 011 plan, M1; spec 011 FR-049.)
- **FR-045**: The envelope MUST be able to carry an optional `provenance` part, whose shape is spec 011's provenance stamp. This spec places the part, and spec 011 defines the stamp and fills it (its FR-048 to FR-052). It is optional because a failed provenance step gives a warning finding instead. The change is a minor version. (Source: lead, 2026-11-28, spec 011 plan, M2; ADR-0017.)
- **FR-046**: A next action's tool name MUST reference spec 011's tool-name scalar instead of a pattern of its own. The pattern stays the same, so the change is a patch version. (Source: lead, 2026-11-28, spec 011 plan, M2; ADR-0017, one source per shape.)

**Added at analyze**

- **FR-047**: A finding MUST be able to carry an optional `host_path` for a file outside the project, such as a file in the user's configuration or a provider's package, shown as the path the service read, with no rewriting. Superseded by security cut (owner item 62; bead bhn-9l9): the path was shown with `~` for the home folder. History: "shown with `~` for the home folder". It MUST be able to carry an optional 1-based `column`, which needs `line`. Both land with FR-043's minor version. (Source: lead decision 010-Q3 / 009-M1 / 002-M6; spec 009 FR-043 and FR-063; spec 002 FR-026.)
- **FR-048**: The saved results MUST have limits: a byte limit for one result, and a byte limit and a count limit for one session. When a new cut result would pass a session limit, the oldest saved results MUST be dropped first. A dropped result's handle MUST be refused as an ended session's handle is (FR-040), and every other issued handle MUST keep working. A result over the one-result limit, or one whose save fails, MUST leave nothing saved, and its handle MUST be refused with a reason that says the result wasn't kept and that the command line prints it whole. To give that refusal, the store MUST keep a marker that holds only the handle, the project and the session. A marker counts toward both session limits at a fixed size and is dropped oldest first like a saved result. Once dropped, its handle is refused as a dropped result's is. A handle is usable while the store keeps its result; these refusals are its defined outcome otherwise (analyze.md, owner question 4). (Source: lead, 2026-11-28, spec 011 plan, A7; spec 011 FR-069; security review S4.) Each number here is a default, held in spec 009's limit registry with its ceiling, the non-tunable maximum. Every layer follows plain precedence within the ceiling (009 FR-071, FR-072, FR-074; ADR-0024, amendment). Research R19 lists the entries.
- **FR-049**: A finding, an item of a marked list or an unmarked payload that can't fit in an empty retrieved part MUST NOT stop the retrieval. That part MUST show one stand-in finding, `envelope.part_unshowable`, in its place, with `synthetic: true`. Its `subject` MUST name the item by an RFC 6901 JSON Pointer into the saved whole: `/findings/<index>`, `/payload/<pointer>/<index>` for a marked list item, `/payload/<field>` for an unmarked field, or `/next_actions/<index>` and `/artifacts/<index>` for a metadata item, or `/stamp` for the saved stamp (FR-054). Its message MUST give the item's size in RFC 8785 bytes and say that the command line prints it whole. The recovery for every such item is to run the original call again on the command line, where nothing is cut. For `/stamp`, that run prints its own stamp, not the saved one, so the stand-in's message also gives the saved stamp's sha256 over its RFC 8785 form, to compare with the new run's. The part MUST set `lossy: true`. The stand-in is an error, except for a finding below error, whose stand-in has that finding's severity. A payload item, a next action, an artifact and the stamp have no severity, so their stand-ins are errors: for `/stamp` the part is lossy and the user can't see the saved provenance, so the result is not a plain pass, even when the result itself is fine. Every part MUST either advance by at least one item or be the last. (Source: critique C1; task review T1.)
- **FR-050**: The guide MUST look up a fragment or the tool notes by name in the shipped guide resources, after the existing relative-name check. It MUST resolve the file and the heading separately. An unknown name, or a heading that the file doesn't hold, MUST give status `error` with a coded finding, and the guide MUST read only what a name inside the shipped guide resources names. The written name is checked before lookup. A link to a regular file is followed. A file that is not regular, or that is over the fixed text cap, MUST be refused without blocking. (Source: ADR-0026; security review S3, as history.)
- **FR-051**: Record values, provider text and parser excerpts MUST appear in guidance only as quoted data, each cut to one line of at most the quote bound. The bound is a fixed constant of 200 characters, with no registry entry. Superseded by security cut (owner item 62; bead bhn-9l9; security cut S23 retired settings-tunable limits): the bound was a registered setting, registry entry `envelope.quote_max_chars`. History: "The bound is a registered setting (registry entry `envelope.quote_max_chars`) with plain precedence within its ceiling of 3,200 characters (ADR-0024, amendment). Its default is 200 characters." The quote of a YAML error's scalar value in FR-035 uses the bound of 005 FR-082, not this one. The steps MUST come only from the guide fragments, and the next actions only from the flow engine or the tool registry. No such value may add a step or a next action, or stand in for the user's answer at a gate. (Source: security review S6.)
- **FR-052**: `flow.guide` MUST report every file it reads through spec 011's input reporting: the record files and policy contribution files through the record service, and the shipped flow, the fragment and the tool notes under the named root `package`. (Source: critique C7; spec 011 FR-051; ledger 009-M2.)
- **FR-053**: Spec 011's fallback (its FR-063 at `9fee8f37`) is the one over-bound shape. It MUST be sent when the parts kept whole don't fit the budget, and when an `error` result's first finding doesn't fit beside them. Every fallback carries:

  - the status, and the verdict when the status is `ok`;
  - `warm` and `warm_reason`;
  - `truncated`, with its left-out counts and payload size (FR-038);
  - the retrieve handle and its next action;
  - one `chain.result.over_bound` finding with `synthetic: true`, whose action names the retrieve call. That finding is an error when a left-out finding is one;
  - the stamp when it fits. Otherwise the stamp stays in the saved result, and the warning `chain.provenance.stamp_saved` takes its place (spec 011 FR-048).

  Each status overrides these ordinary guarantees, and the leading parts retrieved return what the fallback leaves out (FR-039, FR-054):

  | Status | Also carries | Overrides |
  | --- | --- | --- |
  | `ok` | the whole result's verdict | FR-036 and FR-041: the guidance and the first actionable finding move to the saved result. FR-042: the artifacts move there too, the drawing report's included. The payload and the other next actions move there. |
  | `refused` | the tool's reason when it fits `FALLBACK_REASON_BYTES`, and otherwise a fixed reason that points to the retrieve action; the retrieve action as its required next action | the same as `ok`. A longer reason moves to the saved result. |
  | `pending` | the job handle, kept whole, and the job follow-up call among the next actions (FR-006; spec 011 FR-063) | the same as `ok`, except that the job follow-up call stays. |
  | `error` | the `chain.result.over_bound` finding as its required finding, so it never shows zero findings | the same as `ok`. |

  FR-002, FR-004, FR-038, FR-039 and FR-041's rule that the status and verdict come from the whole hold in every row. (Source: lead, analyze check C1 and T1, 2026-11-28; spec 011 FR-048 and FR-063.)
- **FR-054**: After a fallback, the retrieve call MUST return the saved metadata before any finding or payload slice. The metadata is the guidance, the reason, the next actions, the artifacts and the stamp, in that fixed order, each field the saved whole's. Each part MUST hold as much of it as fits the part's budget:
  - the guidance and the reason are split into consecutive pieces at character boundaries, and the join concatenates them;
  - the next actions and the artifacts are split between items, and the join concatenates the slices;
  - the stamp is kept whole, or, when it can't fit in an empty part, gets FR-049's stand-in with the pointer `/stamp`;
  - a next action or an artifact too large for an empty part gets FR-049's stand-in.

  Every part that ends before the metadata does MUST carry `metadata_continues: true`, and the part that ends the metadata MUST NOT carry it. The findings and payload slices start in the part that ends the metadata, after it. Each part still advances by at least one piece or item, a stand-in included, so retrieval always makes progress (FR-049). (Source: lead, re-check of the analyze fix pass 2, 2026-11-28.)

### Key Entities

- **Result envelope**: the one shape every tool returns: status, verdict, `warm`, findings, payload, artifacts, guidance, next actions, the truncation parts, an optional provenance stamp and, for a pending result, the job.
- **Warm report**: whether a result's work ran on a warm path, with the reason when it did not.
- **Finding**: one problem with a stable code, a severity, a subject, a message and an action. Its target is a project file, with an optional pointer, line and column; a tool argument, with the argument's pointer and the failing rule's schema path; or its subject alone, with an optional `host_path` for a file outside the project. Once spec 005 defines the quantity type, it can also carry the measured value and the limit as quantities.
- **Quantity**: a value plus a unit from a fixed list, which spec 005 defines.
- **Truncation**: the `truncated` mark, the estimate of what was left out, and the retrieve handle.
- **Retrieve handle**: an opaque token for one part of a saved result, bound to the project and the session of the call that made it, which the retrieve call reads one part at a time.
- **Saved results**: the session's whole results behind their handles, with byte and count limits, and a row per result that keeps the tool and its allowed arguments for the re-run call.
- **Next action**: a tool call that makes sense next, named by spec 011's tool-name scalar, with the arguments the server can fill, a reason and whether it needs the user. Spec 001 derives the flow's next actions.
- **Guide**: what `flow.guide` returns for a stage, a role and a unit.
- **Unit**: one item of the record, such as a part number or a concept variant, that narrows the guide.
- **Guide fragment**: a Markdown file, or a heading inside one, that holds a stage's steps for one role.
- **Bootstrap text**: the server instructions and the bootstrap skill, which carry one message.
- **Agent profile body**: a subagent's role and its call to `flow.guide`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In the envelope tests, 100% of results that hold an error finding list an error first, and 100% of results that hold only warnings and information findings list a warning first.
- **SC-002**: For the interference and build-error fixtures, the first finding alone names the pair and the overlap volume, or the part number with the file and line. The agent needs no second read of the result to know what to fix.
- **SC-003**: 100% of envelopes in the contract tests carry `warm`, and every `warm: false` has a reason.
- **SC-004**: 0 check results in the tests that hold an unknown or not-assessed part, or leave items out, report `pass`.
- **SC-005**: `flow.guide` resolves for all 13 stages and every role the shipped flow names. Each call returns the stage, the goal, the steps, the tools relevant now, the open gates and the next action.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: one call that returns the stage, the goal, the steps, the tools relevant now, the open gates and the next action. That all 13 stages and every role resolve is the static listing check of FR-021, and the role fallback to the lead is its own case there.
- **SC-006**: In every state of the flow tests, a guide call without a unit gives the first next action that a transition result in that state lists, and a call with a unit gives the engine's first next action for that unit.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: a guide call without a unit and a call with a unit, in each kind of state that gives a different first next action (an open step, an open gate, a refusal), and a call with a valid unit that has no applicable action, which says so and lists no other item's next action (FR-016). It isn't run in every state of every flow test.
- **SC-007**: With FEA and stack-up off in the approved profile, 0 guide outputs and 0 next actions ask for either check.
- **SC-008**: The first 512 characters of the server instructions hold the whole bootstrap message, and the bootstrap skill is at most 25 lines.
- **SC-009**: Every example in the shipped guides validates, and the prose lint passes on every guide.
- **SC-010**: On the chat-only profile, the golden end-to-end run reaches release with guidance from `flow.guide`, next actions, tool descriptions and the bootstrap text only.
- **SC-011**: The acceptance tests of the register entries this spec closes pass: IR-078, IR-085 (its envelope part), IR-153, IR-171, IR-175, IR-204, the guide part of IR-166, and the envelope part of IR-200.
- **SC-012**: 100% of MCP tool results in the tests stay under the bound after every later step of spec 011's chain adds its largest finding, and 0 command-line results are cut. For every truncated result, the retrieve calls return the rest in order. With no lossy part, the findings and payload joined by FR-039's rule equal the whole result's, including for a whole result that was `refused` or `error`. With a lossy part, they equal the whole less the items its stand-ins name. After a fallback, the leading parts return the saved guidance, reason, next actions, artifacts and stamp, also when they are larger than one part (FR-054).
- **SC-013**: 0 truncated results in the tests have a status or a verdict that differs from the whole result's, and 100% of cut results, fallbacks and retrieved parts validate against their tool's output contract. 0 `error` results show zero findings. Every retrieval sequence in the tests ends, with each part advancing by at least one item.
- **SC-014**: An argument finding with no project file, a subject-only finding, a finding with a `host_path`, an envelope with a provenance stamp, and a next action named by the tool-name scalar each validate against their contracts.
- **SC-015**: In the tests, no handle from another project returns a saved result, a re-run call or the original tool's name.

## Assumptions

- **Phases.**
  - Phase 2 cuts the guides and builds the guide service and the envelope builder. `Finding.line`, `column`, `host_path` and the order rule are Phase 2 too (lead 008-Q4), because spec 001 needs `path:line` and spec 011's chain calls the order function in Phase 2.
  - Phase 3 exposes `flow.guide` and the retrieve call, adds bounded results, and writes the server instructions with the MCP server.
  - The `warm` field enters the contract with this spec. Real values come in Phase 4, with the resident kernel providers.
  - The argument finding and the named path scalar (FR-043, FR-044) are the first contract change, because spec 011's validation step blocks on them. The `provenance` part and the tool-name reference (FR-045, FR-046) follow once spec 011's tool contracts exist.
  - The quantity fields on a finding come after spec 005 defines the quantity type.
  - The bootstrap skill and the agent profile bodies ship with the Phase 6 harness install.
- **The bound.** The plan sets the bound's value. It sits below the smallest client output limit the design plan names, Claude Code's 25k-token default. It applies to MCP results only (owner 008-Q3).
- **The retrieve call's name.** Spec 011 names it `result.retrieve` and fixes its access, class, mode and phase (its FR-058). This spec owns its input and payload contracts and writes its descriptor.
- **The guide with no project.** FR-020 follows from the bootstrap text, which tells the agent to call the guide before starting.
- **Verdict values.** FR-004 adds `not_assessed` to the verdict. With only pass, fail and unknown, a result of passes and not-assessed parts would have to report `unknown`, and RULE-34 asks for `not_assessed`.
- **The quantity type's owner.** Spec 005 owns it, in `common/quantity` (ledger 005-M2).

Other specs own these, and this spec depends on them:

- **Spec 001, flow engine and gate policy**:
  - the next actions from the gate state (FR-038 to FR-040);
  - the gate-state reader and its `GateState` model (FR-017, FR-061 and FR-053), and which gates and next actions concern a record item;
  - the transition call;
  - the evaluation of the checks-by-iteration rule list.

  Its FR-037, FR-041 and FR-042 move here as FR-034, FR-036 and FR-035.
- **Spec 003, project storage**: the state database `.benchhand/state.sqlite`, its table registry, which the `result_handles` table uses (003 FR-040 and FR-043).
- **Spec 004, jobs**: the job handle, `jobs.status`, `jobs.result`, the session lifetime that FR-040 follows (its FR-001 and FR-029), the re-run call of an interrupted job (its FR-012), and idempotency keys on `jobs.start` (its FR-022).
- **Spec 005, record model extensions**: the quantity type that FR-012 uses.
- **Spec 007, record validation and evidence**: the findings the record service reports, with their file and line.
- **The MCP server spec, list item 24**: transport, tool registration, the delivery of the server instructions, and how the envelope and its text reach the host.
- **Spec 011, tool contract and middleware**: the descriptor shape, the retrieve call's FR-058 values, the middleware chain with its input validation, audit and stage check, the provenance stamp and its input reporting, the tool-name scalar, the cut's call site with its budget and fallback (its FR-063), and the project and session it passes to the retrieve call (its FR-069).
- **The resident kernel providers** (bead `bhn-6t0`): the `warm` values from a provider, and the kernel's error location that feeds FR-011 (bead `bhn-4vc`, its Phase 4 part).
- **The drawings provider** (Phase 4): the assembly drawing that IR-204's test runs.
- **The approvals spec** (bead `bhn-e8i`): the envelope example that still names `flow.record_provisional` changes to `flow.transition`.
- **The interaction layer** (`interaction-chat-fallbacks`, design plan §11): which channel a gate uses. This spec writes only the chat baseline's guidance.
- **Harness install, Phase 6**: writing the bootstrap skill and the generated agent profiles into each host.

Out of scope:

- Idempotency keys on `model.build` and `jobs.start`, the other half of the `bounded-results` capability. Spec 004 owns the `jobs.start` keys.
- SARIF export of findings (open question `sarif-export`).
- The kernel's error-location contract (Phase 4).
- The MCP prompts, the `guide://` resources and Skills over MCP as delivery mechanisms.

## Current state

On `main` at `bb817137`:

- **Contracts.**
  - `envelope/envelope` is at 0.1.0, provisional. It has no `warm`, no truncation parts and no provenance, its verdict is `pass`, `fail` or `unknown`, its next-action tool name has a pattern of its own, and one example names the dropped `flow.record_provisional`.
  - `common/finding` is at 1.0.0, with no `line` and no quantities. Its `path` is required, so a finding can't name a tool argument instead of a file.
  - `flow/flow` gives each stage a `FlowGuides` map with a required `lead` fragment and optional role fragments.
  - Their Python models and TypeScript types are generated.
- **Docs.** `docs/contract/envelope.md` describes the parts and the long-call rule. It has no order rule.
- **Tests.** The envelope contract tests cover each status, the verdict on `ok` only, a refusal's reason and next action, the pending job handle, the error finding and absolute artifact paths.
- **Fixture.** The prototype's flow at `412b5d9` names a guide fragment for each of the 13 stages, with role anchors. No guide file exists.
- **Catalogue.**
  - `result-envelope` is partial, Phase 2.
  - `guide-service` is planned, Phase 2.
  - `flow.guide` is planned, Phase 3, with its input and output not yet defined.
  - `bounded-results` is proposed and deferred, with the blocking question `bounded-results`. The owner answered it on 2026-11-28 (Clarifications), and the catalogue doesn't record the answer yet.
- **Not built.** The envelope builder, bounded results, `flow.guide`, the guide files, the server instructions, the bootstrap skill and the agent profile bodies.

## Existing beads

| Bead | What it holds | FRs here | One task? |
|---|---|---|---|
| `bhn-9l9` | FE-3, the envelope builder | FR-034 to FR-036, FR-008 | Yes. It moves here at the tasks step. Its order test overlaps `bhn-4vc`, so one of the two owns the order rule. |
| `bhn-4vc` | The first actionable finding: `Finding.line`, the order rule, the interference convention, and the kernel's error location | FR-007 to FR-011 | No. The envelope part fits one task. The kernel's error location is Phase 4 and belongs with the kernel providers. |
| `bhn-9mh` | Port IR-200, delivered with `bhn-4vc` | FR-008, FR-010, FR-011 | Yes, it closes with the `bhn-4vc` tests. |
| `bhn-yft` | The summary names subject, value and limit | FR-012 | Yes for the message. The quantity fields wait on spec 005. |
| `bhn-1et` | Port IR-204, the drawing under the envelope bound | FR-037, FR-042 | Yes, as a task blocked by the bounded-results task and the drawings provider. |
| `bhn-6t0` | Resident kernels and `warm` in results | FR-002, FR-003 | No. The envelope field fits here. The providers belong with the resident kernel work. |
| `bhn-pfx` | FE-10, next actions from the gate state | none (spec 001 FR-038 to FR-040) | Stays with spec 001. FR-006 and FR-017 depend on it. |
| `bhn-e8i` | AP-9, the transition request, which renames the envelope example | none | Stays with the approvals spec. |

No bead yet covers bounded results (FR-037 to FR-041), the tool-contract changes (FR-043 to FR-046), `flow.guide`, the guide content or the bootstrap text.
