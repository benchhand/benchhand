<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: Tool contract and middleware

**Feature Branch**: `specs/011-tool-contract-middleware`

**Created**: 2026-11-28

**Status**: Draft

**Input**: User description: "Platform spec 47 of the owner's list, Tool contract and middleware, first in
dependency order (owner, 2026-11-28). It owns the tool descriptor that every MCP tool declares, the middleware
chain and its step interface, the validation, audit and provenance steps, and the slots for the policy, cache
and telemetry steps. It covers the `middleware-chain` capability and settles the catalogue's open question
`no-phase` for the chain: Phase 2."

Every benchhand tool call passes through one chain of steps before and after the tool's own work. The chain
turns bad input into a named finding, asks the flow engine whether a seal, freeze or release may run now,
writes an audit entry, and stamps each result with where it came from. Each tool states what the chain needs
to know in one descriptor: its access, its stage-gate class, its contracts, whether it runs as a job and how
the host should treat it. Every spec that owns a tool builds on this one.

Actors:

- **The agent** calls tools and acts on the envelope it gets back, refusals included.
- **The user** reads results and audit entries, and changes the gate policy from the command line.
- **A tool author**, a benchhand maintainer, declares a tool's descriptor and writes its body. The author
  writes no validation, stage check, audit or provenance code of their own.
- **A host** registers the tools it is offered and reads their annotations.

## Current state

On `main` at `bb817137`:

- **Contracts.** `envelope/envelope` (0.1.0, provisional) with `status`, `verdict`, `reason`, `payload`,
  `findings`, `next_actions`, `artifacts`, `guidance` and `job`, and no provenance part. `common/finding`
  (1.0.0), whose `path` is required and names a project file. `jobs/job` with `JobRecord` and `JobHandle`.
  `provider/protocol` (1.1.0), whose `InitializeResult` names the provider and its version, with no code
  digest. No tool descriptor contract and no tool input or payload contract exists.
- **Runtime validator.** `benchhand_contracts` validates an instance against a published schema and reports
  each violation with its JSON Pointer and its schema path, all of them or the first.
- **Core.** `benchhand-core` holds the record service and the job service. It has no middleware, no audit
  and no provenance.
- **CLI.** `benchhand version` and `benchhand record migrate`. No MCP server, no `debug call` and no
  `benchhand policy`.
- **Flags.** The OpenFeature flag definitions, with one flag, `record-migration`.
- **Catalogue.** `docs/architecture/capabilities.yaml` lists 107 tools: 101 live and 6 dropped. Their `access`
  is `read` or `write`. Their `gate` field uses `none`, `records-decision`, `requests-transition`,
  `records-policy-change` and `unspecified`, and 38 writing tools are still `unspecified`. Their `envelope`
  field is `sync`, `sync-or-job` or `job-handle`. One tool names an input contract and six name a payload
  contract. `middleware-chain` has no phase and cites `no-phase`. `policy.set` is listed as a writing MCP tool.
  `just capabilities` checks the catalogue against its schema and its cross references.

## Clarifications

### Session 2026-11-28

- Q: What does access `admin` mean? → A: A command only the user runs from the command line. It is never an
  MCP tool, and it still passes through the same chain. Applied in FR-006, FR-007 and FR-018.
- Q: Do audit, provenance and telemetry also act on a call that validation or policy refused? → A: Yes. They act
  on every result, including calls refused by validation or policy. Applied in FR-021 and FR-043.
- Q: Does the provenance stamp go on every result? → A: Yes, on every result. Applied in FR-048.
- Q: Which stage-gate class does `flow.transition` have? → A: `none`. The flow engine's own transition rules are
  the freeze's stage check. Applied in FR-017.

Decisions recorded in other specs on the same day, applied here:

- Spec 008 owns the envelope builder, bounded results and a read-only retrieve call, and this spec names the
  retrieve call's descriptor. Applied in FR-037 and FR-058.
- Spec 005 owns a quantity type. Applied in FR-003.
- Spec 009: `setup` stays a command-line command, and a `project.*` MCP tool creates a new project's record
  (spec 24 or the GROUND spec). Applied in FR-007, FR-017 and FR-018.
- Spec 010: a provider's command-line subcommands are diagnostics, with access `read` or `admin`, and never
  write the record. The provider host is Phase 4. Applied in FR-007 and FR-019.
- Owner: the seal tool is `version.seal`, a write tool of class `seal`, sync or job, whose behaviour spec 003
  owns. Applied in FR-017 and FR-059.

Lead decisions at the plan step, 2026-11-28:

- Spec 008 adds a finding about a tool argument, with no project file and with the rule's schema path. Applied in
  FR-038.
- `jobs.start` refuses the job kinds of a seal, a freeze or a release, which only their own tools start (spec
  004). Applied in FR-023.
- A call with no project writes its audit entry to `logs/audit/` under the user state directory. Applied in
  FR-045.
- Spec 009 owns `benchhand.toml`, which holds the audit's age limit. Applied in FR-047.
- `version.seal`'s catalogue phase is 3. Applied in FR-017 and FR-059.

### Session 2026-11-28 (analyze)

The owner approved the analysis (`011-analyze.md`, findings C1 to C9 and S1 to S8) on 2026-11-28.

- Q: How is the audit's integrity stated? → A: The audit is best effort and not tamper-evident. It is stated
  plainly, with private file permissions, structured lines, and a finding when an append fails. Applied in FR-068.
  Superseded (ADR-0026): the audit has no private file modes.
- C1: FR-022 gains its enforcement, an import rule and a check for each entry surface. Applied in FR-060.
- C2: the outcome of a step failure is a table by step and pass. Applied in FR-031 to FR-034, FR-061 and
  SC-007.
- C3: one entry point finalises a job's result exactly once, and the job's start, completion, lookup and restart
  each have a defined stamp and audit entry. Applied in FR-023 and FR-062.
- C4: the chain calls spec 008's cut after provenance and before the outbound validation, with room left for
  the chain's own warnings. Applied in FR-037 and FR-063.
- C5: the Phase 2 wiring test, the final-chain acceptance and the record-copy run are separate. Server
  conformance is Phase 3, in spec 24. Applied in FR-056 and SC-001.
- C8: a step sees the raw arguments only in validation. Applied in FR-024.
- C9: the job threshold is ADR-0018's, and a cache hit and a miss differ only in `cached`. Applied in FR-011,
  FR-050 and SC-005.
- S1: dispatch refuses an `admin` descriptor on surfaces `mcp` and `debug`. Applied in FR-064.
- S2: a file is opened only inside the allowed roots. Applied in FR-065.
- S3: each output takes its fields from an allowlist, and arguments are digested, never copied. Applied in
  FR-043, FR-049 and FR-066.
- S4: arguments are JSON in a defined domain, with one validated value through dispatch. Applied in FR-067.
- S6: arguments have a size and depth budget, and a saved result is bound to its project and session. Applied in
  FR-069.
- S7: an inconsistent registry, schema or body refuses startup. Applied in FR-070.
- S8: the audit has a byte budget and rotates. Applied in FR-071 and SC-011. Superseded (ADR-0026): there is
  no byte budget. The audit rotates by day and at `audit.rotate_bytes`, and prunes by `audit.retention_days`.

Cross-spec ledger items applied in the same pass:

- The arguments digest leaves out the idempotency key field (004-M2, 004-Q5). Applied in FR-049.
- The platform's default state folder is named (003-M11). Applied in FR-045.
- Policy contribution files are stamped as providers (001-M10). Applied in FR-049.
- An input file outside the project is stamped by a named root and a path relative to it (009-M2). Applied in
  FR-049 and FR-065.
- The registry's lookup is per surface: `mcp` and `debug` leave out `admin`, and `cli` includes it (009-M7).
  Applied in FR-064.
- FR-037 and FR-038 cite the right spec 008 requirements (008-M6).
- A value outside the JSON domain has a defined finding (008-M7). Applied in FR-067.
- `payload` stays optional in the bundled output schemas (008-M8). Applied in FR-010.

### Session 2026-11-28 (lead amendment for 008, after the approval packet)

Spec 008's analyze (`analyze.md`, For other specs; `analyze-check.md` C1, C2, S4 and C6) found that this spec
promised more than spec 008 can keep. The lead amended it while the owner's approval of the packet was pending:

- S4: a handle returns the saved result while spec 008's store keeps it. Otherwise its outcomes are spec 008's
  `envelope.handle_not_saved`, `envelope.handle_expired` and `envelope.part_unshowable`. Applied in FR-029,
  FR-063 and SC-012.
- C6: findings added after the cut are appended after the part shown, except outbound validation's error, which
  goes first. The command line calls `refresh_guidance()` where MCP cuts. Applied in FR-028 and FR-063.
- C1 and C2: an `error` result whose first finding doesn't fit gets the fallback. The fallback carries `warm`
  and `warm_reason`, a `chain.result.over_bound` finding with `synthetic: true`, and on `pending` the job
  follow-up call. Its byte budget was rechecked (research R17). Applied in FR-063.

### Session 2026-11-28 (second verify fix pass)

The second verification (`ff12064f`) found that the fallback could break the envelope contract. Two
representations were also wrong: the frozen arguments failed the validators, and a FIFO could block the file
open. This pass closes those findings and five smaller ones:

- C4: the fallback carries every field its status requires, each with a stated maximum. Applied in FR-063.
- S4: the parser returns plain JSON values, and the body's model is built from the canonical bytes. A probe
  shows the frozen form fails both checks (research R4). Applied in FR-067.
- S2: the file is opened without blocking, its type checked, then switched to blocking reads (research R18).
  Superseded by ADR-0026; see FR-065: the type is checked by `stat` before the open.
- C2: each failure row lists the kinds of call it's reached on, and FR-033 matches the outbound cache row.
  Applied in FR-021, FR-033, FR-061 and SC-007.
- S5: the torn-tail check reads the file under a lock, so it works across processes and restarts. Applied in
  FR-068. Superseded (ADR-0026): the audit has no lock wait.
- S3: an unknown tool name is digested, and the secret test seeds only sources the chain emits from. Applied in
  FR-043, FR-066 and SC-009. Superseded by ADR-0026; see FR-066: an unknown name is recorded as
  `unknown_tool: true`, with no name and no hash, and there is no seeded-secret test.
- C9: the host timeouts are 60 s, and the hit and miss difference is stated. Applied in FR-011, FR-050 and
  SC-005.

A third re-verify (`727103d1`) found two more gaps and one partial fix, closed in the same session:

- C4: the job handle needs a largest serialised form. Applied in FR-063 and plan A8, a change to spec 004's
  job contract that T025 waits on.
- S4: the body's model comes from the whole object, and the digest from the object less the idempotency key.
  Applied in FR-067.
- S3: the secret test also seeds the sources around the metadata the allowlists copy. Applied in FR-066.
  Superseded by ADR-0026; see FR-066: there is no seeded-secret test.

### Session 2026-11-28 (verify fix pass)

The verification of the analysis fixes (`analyze-verify.md`) found eleven findings partly resolved. This pass
closes them:

- C2: the failure table covers every pass, and a body that a refusal or a cache hit skipped. Applied in FR-061
  and SC-007.
- C3: the finaliser implements spec 004's `finalise(finished) -> bytes`, built for each start with the starting
  call's context, digest and tool report. The audit carries the job id on the completion entry too. Applied in
  FR-043 and FR-062.
- C4: the cut's reserve covers every step after it, and the fallback leaves the findings in the saved result.
  Applied in FR-029, FR-048 and FR-063.
- C6: the `benchhand.toml` case is its own task, which waits on spec 009's audit table task.
- C8: the raw arguments reach the validation step alone. Applied in FR-024.
- C9: the threshold is 30 s, measured from the body's start. Applied in FR-011.
- S2: the open walks from the root's folder, and the body reads through the chain's handle. Applied in FR-065.
  Superseded by ADR-0026 in part; see FR-065: the path resolves inside a root and is a regular file, with no
  walk from the root's folder.
- S3: provider fields come from the registered manifest, and the digest's limit is stated. Applied in FR-066.
- S4: the chain owns the one strict parser. Applied in FR-067.
- S5: concurrent and partial appends. Applied in FR-068.
- S6: spec 008 owns the handle's scope and limits. Applied in FR-069.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Every tool declares one descriptor, and the host sees what it says (Priority: P1)

A tool author declares a descriptor for each tool: its name, title and description, its access, its
stage-gate class, its input and payload contracts, its execution mode, its idempotency key, its phase and flag,
and its annotations. The server registers the tool from the descriptor alone. A host sees a read tool marked
read-only, and the tool's input and output schemas generated from the contracts.

**Why this priority**: Every other part of the chain reads the descriptor. Without it, each tool would repeat
its own schema, stage rule and hints, and they would drift as the prototype's did.

**Independent Test**: Declare descriptors for a read tool, a writing tool and a stage-checked tool, and
register them. Try to register a tool without a descriptor, a read tool marked destructive, and a descriptor
whose idempotency key names a field its input contract lacks.

**Acceptance Scenarios**:

1. **Given** a tool with a descriptor, **When** the server starts, **Then** the tool is registered with the
   input schema of its input contract, the output schema of the envelope with its payload contract, and the
   annotations its descriptor gives.
2. **Given** a tool without a descriptor, **When** the server starts, **Then** the start is refused with a
   finding that names the tool.
3. **Given** a read tool whose descriptor marks it destructive or not read-only, **When** the descriptors are
   checked, **Then** the check fails and names the tool and the hint.
4. **Given** a tool behind a flag that is off, **When** the server starts, **Then** the tool is not registered.
5. **Given** a descriptor with access `admin`, **When** the server starts, **Then** it registers no MCP tool for
   it, and the command line runs it.

---

### User Story 2 - Bad input gives a named finding, never a crash (Priority: P1)

The agent sends arguments that break the tool's input contract: a missing field, a wrong type, an unknown
field. It gets back an envelope with status `error` and one finding per violation, each naming where the bad
value is and which rule it broke. The tool's own work never starts. A tool whose own output breaks its contract
returns `error` with a finding too, and never sends the bad output.

**Why this priority**: Malformed input must give a named finding, never a crash (RULE-08, constitution V).
The agent can only repair a call it can read.

**Independent Test**: For each registered tool, send one argument set from each invalid conformance variant of
its input contract. Make a test tool return a payload that breaks its payload contract.

**Acceptance Scenarios**:

1. **Given** arguments with a wrong type and a missing field, **When** the tool is called, **Then** the envelope
   has status `error` and two findings, each with a stable code, the JSON Pointer of the argument and the
   schema path of the rule.
2. **Given** invalid arguments, **When** the tool is called, **Then** the tool's body does not run and the
   record is unchanged.
3. **Given** an argument the contract doesn't name, **When** the tool is called, **Then** it is refused with a
   finding, not dropped silently.
4. **Given** a tool that returns a payload its contract refuses, **When** the call ends, **Then** the envelope
   has status `error`, no payload, and a finding with the pointer and the schema path.

---

### User Story 3 - No tool can skip the chain, and a failing step is named (Priority: P1)

Every call runs through validation, policy, audit, provenance, cache and telemetry, in that order, whether it
comes from an MCP host, `benchhand debug call` or a read-only command. A step that fails does not crash the
server: the agent gets an envelope that names the step.

**Why this priority**: A check that one tool can skip doesn't hold for any tool. The stage check of freeze and
release, and the audit of every call, rely on this.

**Independent Test**: Run every registered tool through the chain with a recording step and check that each of
the six steps acted on each call, in order. Make each step fail in turn.

**Acceptance Scenarios**:

1. **Given** any registered tool, **When** it is called over MCP or through `debug call`, **Then** all six steps
   act on the call in the chain's order.
2. **Given** a validation or policy step that fails unexpectedly, **When** a tool is called, **Then** the
   envelope has status `error` with a finding that names the step, and the tool does not run.
3. **Given** an audit step that fails after a writing tool succeeded, **When** the call ends, **Then** the
   envelope keeps status `ok` and the tool's payload, and adds a warning finding that names the audit step.
4. **Given** a refused call, **When** the call ends, **Then** it has an audit entry and a provenance stamp.

---

### User Story 4 - Seal, freeze and release calls meet the stage check (Priority: P2)

The agent can build and check at any stage. A call to a tool that seals, freezes or releases is checked
against the current stage first, and an out-of-stage call is refused with its reason and the step that comes
first. The flow engine decides. The chain only makes sure the question is asked for every such call.

**Why this priority**: Constitution IV requires the check. The policy slot is where it runs, so no seal,
freeze or release tool can skip it (spec 001, FR-043).

**Independent Test**: Call a build, a check and a release tool at every stage, with the flow engine's stage
check or a stand-in that follows its contract. Start a release as a job.

**Acceptance Scenarios**:

1. **Given** any stage, **When** a tool with stage-gate class `none` is called, **Then** the policy step never
   refuses it for the stage.
2. **Given** a stage before design freeze, **When** a tool of class `release` is called, **Then** the envelope
   has status `refused`, a reason and at least one next action, and the tool does not run.
3. **Given** a release started as a job, **When** the job is started at the wrong stage, **Then** the start is
   refused in the same way and no job runs.
4. **Given** a stage check that can't read the stage, **When** a stage-checked tool is called, **Then** it is
   refused with a finding, never let through.

---

### User Story 5 - Every result says where it came from (Priority: P2)

Each envelope carries a provenance stamp: the tool, the benchhand version, the contract versions, the digest of
the arguments, the digest of each input file the tool read, and each provider the call used. Two calls with the
same arguments on the same inputs and the same provider code carry the same stamp.

**Why this priority**: A reviewer or a later check needs to know which code and which inputs produced a
result. The prototype kept this per producer in its own format (`cadmodel/provenance.py`, `code_shas.py`).

**Independent Test**: Call a tool twice on the same inputs and compare the stamps. Change one input file and one
argument and compare again. Call a tool that uses a provider.

**Acceptance Scenarios**:

1. **Given** two identical calls on unchanged inputs, **When** both end, **Then** their stamps are equal.
2. **Given** an input file changed between two calls, **When** both end, **Then** the stamps differ in that
   file's digest only.
3. **Given** a call that used a provider, **When** it ends, **Then** the stamp names the provider, its version
   and its code digest when the provider reports one.

---

### User Story 6 - Every call leaves an audit entry, and deleting the audit loses no work (Priority: P2)

The user can read what the agent called, when, with what outcome, and why a call was refused. The audit is
machine data: deleting it costs only that history. Approvals, policy changes, seals and releases stay in the
record.

**Why this priority**: The user needs a trail of the agent's calls. ADR-0023 puts machine data in
`.benchhand/` and requires that nothing there is the only copy of anything that matters.

**Independent Test**: Run a sequence of calls, including a refused one, a failed one and a `benchhand policy
set`. Read the audit. Delete it and run the same sequence of gate steps again.

**Acceptance Scenarios**:

1. **Given** a sequence of calls, **When** the user reads the audit, **Then** each call has one entry with its
   tool, status, finding codes and arguments digest, and no argument values.
2. **Given** a deleted audit, **When** the flow continues, **Then** every gate, decision and seal behaves as
   before.
3. **Given** a `benchhand policy set` from the command line, **When** it runs, **Then** it has an audit entry
   and its decision record is in the record.

---

### User Story 7 - The cache and telemetry slots wait without changing results (Priority: P3)

Phase 2 ships the chain with its cache and telemetry steps as pass-throughs. The fact cache fills the cache
slot in Phase 4, and the MCP server spec fills the telemetry slot. Neither changes what a call returns.

**Why this priority**: The order and the step interface must be fixed now, so the later steps fit without
changing any tool.

**Independent Test**: Run the conformance suite with the slots empty and again with stand-in steps that record
their calls, and compare the envelopes.

**Acceptance Scenarios**:

1. **Given** empty cache and telemetry slots, **When** any tool is called, **Then** the envelope is the same as
   with stand-in steps that only record.
2. **Given** a call refused by validation or policy, **When** the chain runs, **Then** the cache slot is never
   asked for an answer.

---

### Edge Cases

- A tool with no arguments: its input contract accepts only an empty object, so an unexpected argument is a
  finding.
- Arguments that aren't a JSON object, or that the protocol layer can't parse: the server still returns an
  envelope with a finding where the protocol allows a result, and never crashes.
- A violation inside a large argument: every violation is reported, each with its pointer, and none is dropped.
  Arguments over the budget of FR-069 are refused before validation.
- A refused call: audit and provenance still act; the stamp names no provider and has no arguments digest.
- A job: its start passes the inbound steps with the descriptor of the tool whose work it runs, and its final
  result passes the outbound steps once, through the result finaliser, before `jobs.result` returns it.
- A server that restarts mid-job: the audit holds the start entry and no completion entry, and spec 004 answers
  `interrupted`.
- An admin operation offered over MCP by a misconfigured registration: the server refuses to start. A call that
  names an admin tool over MCP anyway is refused at dispatch.
- An input path that resolves through a link outside every allowed root: a finding, and no digest.
- Arguments with a duplicate key or a NaN: the edge or validation refuses them with a named finding.
- A result that the chain's own warnings would push over spec 008's bound: the cut leaves room for them.
- A read tool that writes machine data such as a cache entry or a log: it stays `read`, because `read` means it
  changes nothing in the record, the sealed output or the flow state.
- Two steps adding findings: the first actionable finding stays first.
- A step adding a finding after the cut: a warning is appended after the part shown, and an outbound validation
  error goes first (FR-028).
- A flag that turns off at the next run: the tool disappears from the list, and a next action that names it is
  not offered.
- An audit file that can't be written, such as a read-only project: the call keeps its outcome and gets a
  warning finding.

## Requirements *(mandatory)*

### Functional Requirements

**The tool descriptor**

- **FR-001**: Every MCP tool MUST declare exactly one tool descriptor, and the server MUST NOT register a tool
  without one. (Source: owner, 2026-11-28; ADR-0017.)
- **FR-002**: A descriptor MUST hold these fields:
  - the tool's name, title and description;
  - its access and its stage-gate class;
  - its input contract and its payload contract;
  - its execution mode and its idempotency key field, if any;
  - its phase and its flag, if any;
  - its MCP annotations.

  (Source: owner, 2026-11-28; design plan §6a and §9.)
- **FR-003**: The descriptor's shape MUST have one source in TypeSpec under `contracts/`, published with the
  other contracts. Each tool's descriptor MUST be declared in that source, with the tool's input and payload
  contracts. No copy of a descriptor or of a tool schema MAY be written by hand. A tool's contracts MUST reuse
  the shared shapes that other contracts own, such as spec 005's quantity type and spec 008's finding, and MUST
  NOT define a copy of them. (Source: ADR-0017; constitution II; specs 005 and 008, 2026-11-28.)
- **FR-004**: A tool's name MUST be unique and MUST match the pattern that a next action uses to name a tool,
  so that a next action can name any tool. (Source: `contracts/envelope/envelope.tsp`, `EnvelopeNextAction`.)
- **FR-005**: A tool's description MUST say what the tool does and its preconditions, and MUST NOT say when to
  use it, which is the guide's job. (Source: design plan §9; ADR-0011.)
- **FR-006**: Access MUST be one of:
  - `read`: changes nothing in the record, the sealed output or the flow state;
  - `write`: changes the record, the sealed output, the releases or the flow state;
  - `admin`: a command only the user runs, from the command line, such as changing the gate policy, setup or
    the installation. It is never an MCP tool.

  (Source: owner, 2026-11-28, clarify; the catalogue's access and CLI role definitions; ADR-0001.)
- **FR-007**: The server MUST NOT register a descriptor with access `admin` as an MCP tool. An admin command
  MUST run only from the command line, and MUST pass through the same chain as an MCP tool. These MUST be admin
  commands:
  - `benchhand policy set`, which changes the gate modes; the agent reads them through `policy.get`, a read
    tool;
  - `benchhand setup`.

  A provider's command-line subcommand MUST be a diagnostic with access `read` or `admin`, and MUST NOT
  write the record. Each provider subcommand MUST declare its access, and the `benchhand <provider> <cmd>`
  mount MUST have one descriptor per access. (Source: owner, 2026-11-28, clarify; constitution I; specs 001,
  009 and 010.)
- **FR-008**: The stage-gate class MUST be one of `none`, `seal`, `freeze` or `release`. Only `seal`, `freeze`
  and `release` are checked against the stage. Building and checking tools MUST be `none`, and a read tool
  MUST be `none`. (Source: owner, 2026-11-28; constitution IV.)
- **FR-009**: The input contract MUST be a published contract, or a definition in one, that validates the whole
  arguments object. A tool without arguments MUST reference a contract that accepts only an empty object.
  (Source: ADR-0017; RULE-08.)
- **FR-010**: Every tool's result MUST be the result envelope. The descriptor MUST name only the payload
  contract that narrows the envelope's payload, and MUST NOT name another kind of output. The registered output
  schema MUST be generated from the envelope with that payload, and MUST keep `payload` optional, because a
  refused or failed result carries none. (Source: design plan §6a; `docs/contract/envelope.md`; ledger
  008-M8.)
- **FR-011**: The execution mode MUST be one of:
  - `sync`: the result comes back in the call and is never `pending`;
  - `sync-or-job`: the result comes back in the call, or as `pending` with a job handle when the work would
    pass the long-call threshold;
  - `job`: the result is always `pending` with a job handle.

  The threshold is 30 s of wall time, measured from the start of the tool's body to the end of its work. That is
  ADR-0018's figure, which design plan §11 restates. It leaves a margin under the 60 s host timeouts that §11
  names, Codex `tool_timeout_sec` and Pi's timeout. A
  `sync-or-job` tool MUST decide before it starts the work, from its own estimate of that work: over 30 s, it
  returns `pending`, and otherwise the result comes back in the call. A `sync` tool's work MUST stay under 30 s.
  The chain doesn't time a call or turn it into a job.
  (Source: ADR-0018; `docs/contract/envelope.md`; the catalogue's `envelope` field and its doc correction.)
- **FR-012**: The idempotency key MUST name the input field that carries the key, or be absent. The field MUST
  exist in the tool's input contract. The replay and conflict rules of a key are spec 004's. (Source: spec 004,
  FR-019 to FR-028; edit-loop gain 5.)
- **FR-013**: The phase MUST be the design plan phase that delivers the tool. A flag, if given, MUST name a flag
  in the feature flag definitions. The server MUST evaluate the flag once at start and MUST NOT register a tool
  whose flag is off. (Source: constitution, "Feature flags".)
- **FR-014**: The annotations MUST be generated from the descriptor: the title, read-only, destructive,
  idempotent and open-world hints. A `read` tool MUST be read-only, not destructive and idempotent. A `write`
  tool MUST NOT be read-only. A tool MUST be open-world only when it reaches beyond the project and the local
  machine. A descriptor whose declared hints contradict its access MUST fail the descriptor check. The hints
  guide the host and are not a security control. (Source: MCP tool annotations; ADR-0003; ADR-0018.)

**The catalogue**

- **FR-015**: For a built tool, the descriptor MUST be the source, and the catalogue MUST be checked against it,
  not generated from it. `just capabilities` MUST fail when a catalogue tool with status `built` has no
  descriptor, when a descriptor has no catalogue entry, or when they disagree on the access, the stage-gate
  class, the execution mode, the phase or the flag. (Source: ADR-0017; constitution II; the catalogue's
  conventions.)
- **FR-016**: For tools not yet built, the catalogue MUST use the descriptor's vocabularies: access adds
  `admin`; the `gate` field becomes the stage-gate class, and `records-decision`, `requests-transition`,
  `records-policy-change` and `unspecified` are retired; `job-handle` becomes `job`. (Source: bead `bhn-9rf`;
  owner, 2026-11-28.)
- **FR-017**: Every writing tool in the catalogue MUST have a stage-gate class. By the owner's rule, the catalogue entries at
  `bb817137` classify as:
  - `release.package`: `release`;
  - every other writing tool, building, checking, analysis, drawing, rendering, record operations, work units
    and `jobs.start` included: `none`;
  - `flow.transition`: `none`. The flow engine's own transition rules are the freeze's stage check (spec 001,
    FR-008, FR-010 and FR-047);
  - the `project.*` tool that creates a new project's record: `write` and `none`, once spec 24 or the GROUND
    spec names it;
  - `version.seal`: access `write`, class `seal`, execution mode `sync-or-job`, phase 3. It snapshots the record and the
    latest build outputs into `.benchhand/sealed/versions/<V>/`. Spec 003 owns its behaviour. A build writes
    only to staging and stays `none`. A check before a seal cites the staged build.

  No catalogue tool at `bb817137` has class `freeze`, because a freeze is recorded through `flow.transition`.
  (Source: owner, 2026-11-28, clarify; owner, 2026-11-28, `version.seal`; bead `bhn-9rf`; specs 001, 003
  and 009.)
- **FR-018**: The catalogue MUST list no MCP tool for an admin command: none that writes the gate policy and
  none that runs setup. The gate policy MUST change through `benchhand policy set` and through no MCP tool.
  (Source: owner, 2026-11-28, clarify; spec 009.)
- **FR-019**: The catalogue MUST give the `middleware-chain` capability phase 2, and the provider host phase 4.
  The open question `no-phase` MUST no longer cover either, and MUST keep `policy-default` and the recheck and
  work modules. The CLI entry `benchhand <provider> <cmd>` MUST move from access `write` to `read` and
  `admin`. (Source: owner, 2026-11-28, through this spec; spec 010, FR-068.)

**The chain**

- **FR-020**: Every tool call MUST pass through one chain of six steps in this order: validation, policy, audit,
  provenance, cache, telemetry. (Source: design plan §1.)
- **FR-021**: Before the tool runs, the steps MUST act in the chain's order. After the tool runs, they MUST act
  in reverse order. A step that refuses MUST end the inbound pass: the later inbound steps and the tool MUST NOT
  run. A cache answer also ends the inbound pass: the body and the later inbound steps MUST NOT run. The outbound
  pass MUST run every step in reverse on every envelope: a body's, a refusal's and a cache answer's. Audit,
  provenance and telemetry MUST act on every result: a call that validation or policy refused, a failed call
  and an admin command included. (Source: owner, 2026-11-28, clarify; design plan §1;
  constitution V.)
- **FR-022**: The chain MUST be the only path by which a tool runs: from an MCP host, from `benchhand debug
  call`, and from a read-only or admin command. No registration or call path MAY reach a tool's body outside
  it. FR-060 states how this is checked. (Source: design plan §7; constitution I.)
- **FR-023**: A job's start MUST pass the inbound steps with the descriptor of the tool whose work the job runs,
  so that starting a seal, freeze or release as a job meets the same stage check. `jobs.start` MUST refuse the
  job kinds of a seal, a freeze or a release: only the tool of that class starts such a job, from its own body. A
  job's final envelope MUST pass the outbound steps before it is returned as the job's result, through the entry
  point of FR-062. (Source: ADR-0018; spec 004, FR-046; lead, 2026-11-28.)
- **FR-024**: A step MUST see the descriptor, the call context (the project, the session, a call id, the
  benchhand version and the surface) and, after the tool runs, the envelope. Only the validation step MUST see
  the raw arguments. Every later step and the tool body MUST see only the validated arguments. On a call that
  validation refused, the later steps MUST see no arguments, only refusal data: the finding codes and the JSON
  Pointers, never a value. The chain MUST hand the raw arguments to the validation step alone, and the state the
  other steps get MUST NOT hold them. (Source: owner, 2026-11-28; analyze C8.)
- **FR-025**: No step's outcome MAY depend on the client declaring more than tool calls with text results.
  (Source: ADR-0018; ADR-0008.)
- **FR-026**: A step MUST refuse by returning an envelope: status `error` with findings for bad input, or status
  `refused` with a reason and at least one next action for an out-of-order call. A step MUST NOT refuse by
  raising an error to the transport. (Source: `docs/contract/envelope.md`; ADR-0011; RULE-08.)
- **FR-027**: A step MUST add to the envelope only through the chain: findings, the provenance stamp and the
  other parts the envelope defines for the chain. A step MUST NOT change the tool's payload, status or verdict,
  except as FR-037 allows. (Source: constitution V.)
- **FR-028**: After every step has added its findings, the envelope's first finding MUST still be its first
  actionable one. A warning a step adds MUST NOT come before a blocking finding. Findings that a step adds after
  spec 008's cut (FR-063), or on the command line after `refresh_guidance()`, MUST be appended after the part
  shown in step order, and MUST NOT reorder it. The one exception is outbound validation's error (FR-037,
  FR-061), which goes first, because it reports on the result as sent. The invariant is that no finding added
  after the cut comes before a more severe one. When the part shows no findings (spec 008 FR-041), a later
  warning can be the first finding shown, and the guidance still names the saved result's first finding (spec
  008 FR-036). Findings added after the cut aren't in the saved result. Each carries `after_cut: true`, so a
  client can tell it from the saved findings, and a saved finding never carries it (plan, A9). Only the `cli`
  surface calls `refresh_guidance()`. The `debug` surface prints the whole result with no cut and no refresh
  (spec 008 FR-037), so its findings follow the ordinary order. (Source: constitution V; spec 001
  FR-041, bead `bhn-4vc` and spec 008 FR-036; lead amendment for 008, after the approval packet.)
- **FR-029**: A step MUST NOT drop a finding that the tool or an earlier step added. A finding that spec 008's
  cut leaves out of the part shown (FR-063) isn't dropped: it stays in the saved result, in its order, and the
  retrieve handle returns it while spec 008's store keeps that result. Spec 008's outcomes define the handle in
  every other case, and the command line prints the whole result in each (spec 008 FR-048, FR-049):
  - `envelope.handle_not_saved`: the save failed or the result was over the one-result limit, and the store
    keeps the handle's marker;
  - `envelope.handle_expired`: the session ended, or the result or its marker was dropped at the session
    limits;
  - `envelope.part_unshowable`: an item too large for any retrieved part. Its stand-in finding has `synthetic:
    true` and names the item by a JSON Pointer into the saved whole (`/findings/<index>`,
    `/payload/<pointer>/<index>`, `/payload/<field>`, `/next_actions/<index>`, `/artifacts/<index>`, or `/stamp`
    for an oversized saved stamp, per spec 008 FR-049 at `3d23f5df`) and its RFC 8785 size, and the part sets
    `lossy`. The item can't be retrieved through MCP.

  (Source: RULE-05; spec 008, FR-039, FR-048 and FR-049; lead amendment for 008, after the approval packet.)
- **FR-030**: The step list MUST be fixed. A tool MUST NOT add, remove or reorder steps for itself. A slot whose
  step isn't built MUST pass the call through and add nothing. (Source: owner, 2026-11-28.)

**When a step fails**

- **FR-031**: A step that fails unexpectedly MUST NOT crash the server or return a protocol error. Its outcome
  MUST follow the table of FR-061, and each finding's stable code MUST name the step. Exit code 2 MUST stay
  reserved for usage and infrastructure errors. (Source: RULE-08; constitution V; analyze C2.)
- **FR-032**: A failure of the validation or the policy step on the way in MUST stop the call before the tool
  runs. A stage check that can't reach its answer MUST refuse, never let the call through. (Source: constitution
  V, "unknown never counts as pass".)
- **FR-033**: A failure of the cache step on the way in MUST lead to running the tool as a cache miss, with a
  warning that names the step, because a cache costs only time. A failure on the way out MUST keep the outcome
  and store nothing, with the same warning. (Source: constitution VI; analyze C2; verify 2026-11-28.)
- **FR-034**: A failure of the audit or the provenance step MUST keep the tool's status, payload and findings,
  and MUST add a warning finding that names the step. A failure of the telemetry step MUST leave the envelope
  unchanged, and MUST write a line that names the step to the chain log in the logs zone. A write that succeeded
  MUST NOT be reported as failed because a later step of the chain failed. A tool result that its own contract
  refuses (FR-037) is the tool's failure, not a later step's. (Source: ADR-0023 §5; constitution V; analyze
  C2.)

**The validation step**

- **FR-035**: The validation step MUST validate the arguments against the descriptor's input contract before
  any other step reads them. Each violation MUST be one finding with a stable code, severity `error`, the JSON
  Pointer of the argument, the schema path of the rule and a message that names the rule. Every violation MUST
  be reported, not only the first. (Source: RULE-08; `docs/contract/versioning.md`, the runtime validator.)
- **FR-036**: Validation MUST NOT coerce, default or drop an argument. The server MUST NOT rely on the host or
  on the protocol library to validate arguments, and MUST report an argument violation as an envelope. (Source:
  design plan §6a, "never a silent coercion"; RULE-08.)
- **FR-037**: The validation step MUST validate the tool's envelope against the envelope contract with the
  tool's payload contract before it leaves, after spec 008's cut (FR-063). An invalid tool result MUST become
  status `error` with a finding that gives the pointer and the schema path and says that the body ran, and MUST
  NOT carry the invalid payload. A part the chain added that breaks the contract MUST be dropped with a warning
  that names its step, and the tool's own status and payload MUST stay. (Source: design plan §6a, "the MCP
  server validates tool inputs and its own outputs"; spec 008, FR-037 and FR-041; analyze C2; ledger 008-M6.)
- **FR-038**: A finding about a tool argument MUST be able to name the argument without a project file. Spec
  008 owns the finding and envelope shapes, and this spec depends on it for that change. (Source: RULE-08;
  `contracts/common/finding.tsp`, whose `path` is required; spec 008, FR-043.)

**The policy step**

- **FR-039**: The policy step MUST run after validation and before the tool. It MUST take its decision from the
  flow engine, and MUST hold no stage, gate or mode rule of its own. (Source: spec 001, FR-043; constitution
  IV.)
- **FR-040**: For a tool of class `none`, the policy step MUST never refuse for the stage. For a tool of class
  `seal`, `freeze` or `release`, it MUST apply the flow engine's stage check, and an out-of-stage call MUST be
  refused in the shape of spec 001, FR-010. (Source: spec 001, FR-043, FR-044 and FR-046; bead `bhn-ixp`.)
- **FR-041**: The policy step MUST guide, not secure: it MUST check no token, signature or caller identity.
  (Source: ADR-0003.)
- **FR-042**: `benchhand policy set` MUST pass the chain like any other operation, and MUST write its decision
  record through the flow engine's policy service. (Source: spec 001, FR-030; owner, 2026-11-28.)

**The audit step**

- **FR-043**: The audit step MUST write one entry for every call, calls that dispatch, validation or policy
  refused, failed calls and admin commands included. An entry MUST hold the time, the call id, the tool name, its
  access and stage-gate class, the arguments digest, the status, the reason code of a refusal, the finding codes,
  the duration, the job id and the provenance stamp. The job id is on the entry of a `pending` start and on the
  entry that finalising the job writes (FR-062), and on no other entry. The reason code is the refusal's first
  finding code. The free-text reason MUST NOT be written. A dispatch refusal (FR-064) has no access or class. For an
  unknown tool name, the entry and the stamp MUST NOT copy the name the caller sent: they carry `unknown_tool: true`
  in its place, with no name and no hash (FR-066). The telemetry record leaves the tool out (FR-066). (Source: owner, 2026-11-28, clarify; ADR-0003;
  analyze S3.)
- **FR-044**: An entry MUST NOT hold argument values or file contents. (Source: constitution X; ADR-0026.)
- **FR-045**: The audit MUST be disposable machine data, kept as log files in the logs zone of `.benchhand/`. A
  call with no project MUST write its entry to `logs/audit/` under the user state directory:
  `BENCHHAND_STATE_DIR` when set, or else the platform's user state folder for `benchhand`. That folder is
  `$XDG_STATE_HOME/benchhand` on Linux, with `$HOME/.local/state` when `XDG_STATE_HOME` is unset, and
  `$HOME/Library/Application Support/benchhand` on macOS. Spec 003 uses the same folder. The core reads no environment variable (spec 003), so the edge resolves
  `BENCHHAND_STATE_DIR` and passes it to the chain as the call context's state folder. An empty value counts as
  unset. The edge MUST refuse a relative value before any call, with finding `state.dir_not_absolute`
  (provisional), and MUST NOT fall back to the platform folder (lead ruling on bhn-mol-fvtx.4, 2026-12-03). The audit MUST NOT be
  the only copy of anything that matters: approvals, policy changes, seals and releases live in decision records
  and sealed manifests. (Source: ADR-0023 §1, §5 and §6; constitution VI; lead, 2026-11-28 and lead ruling on PR #125, 2026-12-03; ledger 003-M11.)
- **FR-046**: No step, tool, validation rule or gate MAY read the audit to decide anything. (Source: ADR-0023
  §5.)
- **FR-047**: The audit MUST NOT grow without bound. Old audit files MUST be removed by an age limit, default 30
  days (registry entry `audit.retention_days`; ceiling 480), and the daily files and size rotation of FR-071 MUST hold. Spec 009 owns that file.
  (Source: assumption, following spec 004, FR-009; lead, 2026-11-28; analyze S8.)

**The provenance step**

- **FR-048**: Every result MUST carry a provenance stamp: refused and error results, the pending result of a job
  start, a job's final result and each part a retrieve call returns included. When the provenance step fails, or
  the stamp alone doesn't fit the bound (FR-063), the envelope MUST instead carry a warning that names the
  missing stamp: `chain.provenance.not_stamped` or `chain.provenance.stamp_saved`. (Source: owner, 2026-11-28,
  clarify; constitution V.)
- **FR-049**: A stamp MUST hold:
  - the tool name, the benchhand version and the versions of the tool's input and payload contracts. For an
    unknown tool name (FR-064), the stamp carries `unknown_tool: true`, with no name, no hash and no contract
    versions;
  - the arguments digest: the sha256 of the validated arguments in RFC 8785 canonical JSON, leaving out the
    descriptor's idempotency key field, so that a retry under the same key gives the same digest. A call that
    validation refused has no arguments digest;
  - the sha256 of each input file the tool reports it read, by project-relative path, or for a file outside the
    project by its named root and a path relative to that root (FR-065);
  - each state-database row the tool reports it relied on, which is no file, by its table and primary key, with the
    sha256 of the RFC 8785 canonical JSON of the columns it read, such as `version.seal`'s `staged_results` rows
    (spec 003, FR-051). A call that reports no row carries no `state_rows`;
  - each provider the call used, with its name, its version, its code digest when the provider reports one, and
    its runtime report when its process sent one (spec 015, FR-033). A policy provider whose contribution file
    the flow engine applied counts as a provider, not as an input file;
  - whether a result came from the cache.

  (Source: owner, 2026-11-28; design plan §5, the JCS rule; edit-loop gain 1; ledgers 004-Q5 and 001-M10,
  analyze S3.)
- **FR-050**: A stamp MUST be deterministic: two calls with the same arguments, the same input bytes, the same
  provider code and the same runtime report MUST give equal stamps, and a different runtime version or addon
  commit a different one (spec 015, FR-053). Whatever fills the cache MUST store the miss's stamp with its answer,
  because the body doesn't run on a hit and reports no inputs. The cache stores at commit, on the final stamped
  envelope, so the stored envelope keeps that call's chain warnings. A hit's stamp is that stamp with `cached`
  true, so the two stamps differ only in `cached`. Their envelopes may also differ in the warnings the chain added
  on each call (FR-061). Their audit entries differ in time, call id, duration and those warnings' codes. Time and
  call id go in the audit entry, not in the stamp. (Source: provider protocol, "Reproducible"; analyze C9.)
- **FR-051**: A tool MUST report each input file it read, each state-database row it relied on and each provider
  it called through the step interface. The provenance step MUST NOT guess inputs from paths, and MUST hash a file
  only inside the roots of FR-065. For a `seal`, `freeze` or `release` tool, the input digests MUST hash the bytes,
  never a fingerprint memo. (Source: ADR-0023 §5, the fingerprint memo and IR-191; analyze S2; bead `bhn-kg9rd`.)
- **FR-052**: The stamp's shape MUST have one source in `contracts/`. Spec 008 MUST place it in the envelope.
  (Source: ADR-0017; owner, 2026-11-28, "the chain produces the envelope but doesn't define it".)

**The cache and telemetry slots**

- **FR-053**: Until the fact cache lands in Phase 4, the cache step MUST pass every call through. Whatever fills
  it MUST run only after validation and policy, so that a refused call never gets a cached answer, MUST mark a
  cache answer in the stamp, and MUST NOT make any result depend on whether the cache exists. (Source:
  edit-loop gain 1 and Q4; constitution VI.)
- **FR-054**: Until the MCP server spec defines the OpenTelemetry boundary, the telemetry step MUST pass every
  call through. Whatever fills it MUST NOT change an envelope, and MUST carry no argument values, secrets or
  test-project data. (Source: owner, 2026-11-28; constitution X.)

**Phase and conformance**

- **FR-055**: The descriptor, the chain, the validation, audit and provenance steps, and the policy slot MUST
  land in Phase 2, and run without the MCP server. The MCP server hosts the chain in Phase 3. (Source: owner,
  2026-11-28, settling `no-phase` for the chain.)
- **FR-056**: Conformance MUST come in three parts:
  - in Phase 2, a wiring test that runs synthetic tools through the chain with recording steps and shows that
    each step acted on each call, and that loading a body without a descriptor is refused;
  - in Phase 2, a final-chain acceptance test that runs the same tools through the real steps;
  - in Phase 2, a run outside the test suite, against a copy of a real record, for the phase review.

  In Phase 3, spec 24's acceptance MUST run every registered tool through the server, and MUST show that a
  server start with a tool lacking a descriptor is refused. (Source: constitution IX; AGENTS.md, the review gate;
  analyze C5.)
- **FR-057**: A spec that owns a tool MUST describe it as a descriptor, and MUST NOT specify its own validation,
  policy check, audit, provenance, caching or telemetry. (Source: owner, 2026-11-28.)

**Descriptors this spec names**

- **FR-058**: Spec 008's retrieve call MUST be the tool `result.retrieve`, with access `read`, stage-gate class
  `none`, execution mode `sync`, no idempotency key field and phase 3. Spec 008 owns its input contract, which
  holds the retrieve handle, and its payload contract. It passes the chain like every other tool. (Source: spec
  008, FR-039 and FR-040; owner, 2026-11-28.)
- **FR-059**: The catalogue at `bb817137` lists neither `version.seal` nor `result.retrieve`. When this spec
  merges, the catalogue's `tools:` MUST gain both, with the access, stage-gate class, execution mode and phase
  that FR-017 and FR-058 give them, and `just capabilities` MUST pass. (Source: owner, 2026-11-28; FR-015 and
  FR-016.)

**Added at analyze: enforcement and failure outcomes**

- **FR-060**: FR-022 MUST be checked, not only stated:
  - an import rule in `just check` MUST fail when an edge module (the MCP server, the command line or `debug
    call`) imports a tool body directly, rather than through the registry and the chain;
  - the registry MUST hand a body only to the chain;
  - each entry surface MUST have a conformance check that calls a tool through it and finds the chain's audit
    entry and stamp: the chain's own entry point in Phase 2, then MCP (spec 24), `debug call` and the command
    line (spec 009) in Phase 3.

  `record migrate` stays outside the chain until spec 46 declares its descriptor (spec 009, FR-018). It imports no
  tool body and calls no `ToolRegistry.load`, so the import rule has no exception for it. (Source: constitution I;
  analyze C1; lead coverage gap.)
- **FR-061**: A step failure MUST have this outcome, by step and pass. The "Reached on" column lists the kinds
  of call on which that step and pass run (FR-021). Each row is tested on those kinds only.

  | Step | Pass | Reached on | Body | Envelope |
  | --- | --- | --- | --- | --- |
  | validation | inbound | every call | doesn't run | status `error`, `chain.validation.failed` |
  | validation | outbound, the check itself fails | a body that ran, a refused call, a cache answer | already settled | status kept, payload withheld, error finding `chain.validation.failed` that says whether the body ran |
  | policy | inbound | a call that validation passed | doesn't run | status `error`, `chain.policy.failed` |
  | policy | outbound | a body that ran, a refused call, a cache answer | already settled | outcome kept, warning `chain.policy.failed` |
  | audit | inbound | a call that policy passed | runs | outcome kept, warning `chain.audit.not_written` |
  | audit | outbound or commit | a body that ran, a refused call, a cache answer | already settled | outcome kept, warning `chain.audit.not_written` |
  | provenance | inbound | a call that policy passed | runs | outcome kept, no stamp, warning `chain.provenance.not_stamped` |
  | provenance | outbound | a body that ran, a refused call, a cache answer | already settled | outcome kept, no stamp, warning `chain.provenance.not_stamped` |
  | cache | inbound | a call that policy passed | runs, as a miss | outcome kept, warning `chain.cache.failed` |
  | cache | outbound or commit | a body that ran, a refused call, a cache answer | already settled | outcome kept, nothing stored, warning `chain.cache.failed` |
  | telemetry | inbound | a cache miss | runs | unchanged; a `chain.telemetry.failed` line in the chain log |
  | telemetry | outbound or commit | a body that ran, a refused call, a cache answer | already settled | unchanged; a `chain.telemetry.failed` line in the chain log |

  On a refused call, a warning goes after the refusal's findings, and the status stays `refused` or `error`.
  (Source: constitution V; analyze C2; verify 2026-11-28.)

**Added at analyze: jobs and bounded results**

- **FR-062**: The chain MUST implement spec 004's `ResultFinaliser` protocol, `finalise(finished: FinishedJob)
  -> bytes`. `FinishedJob` is spec 004's: the job id, the tool name, the validated call arguments, the final
  status (`succeeded`, `failed` or `cancelled`) and the worker's output, or none. The chain MUST build one
  finaliser for each job start, from the starting call, and the tool body MUST pass it in spec 004's `JobStart`.
  That finaliser holds the starting call's context, its descriptor, its arguments digest and its tool report. So
  the job service passes only `FinishedJob`. `finalise` MUST:
  - refuse a `FinishedJob` whose tool name or arguments digest differ from the ones it holds, with status `error`
    and `chain.job.mismatch`;
  - build the envelope from the worker's output with spec 008's builder; no output, or output that isn't the
    tool's result, gives status `error` with `chain.job.output_invalid`. Output in which any object repeats a
    member name is refused the same way, because a decode that keeps the last one would hide a worker's mistake.
    Output whose arrays and objects nest deeper than 64 levels, the outermost counting as one, is refused the
    same way, before the envelope is built: a fixed cap, so the outbound pass can't exhaust the stack (lead
    decision on bhn-zjg6, 2026-12-08). A body MAY ask its finaliser for a *success report* instead, so a job's
    success keeps the tool's own warnings and infos, such as spec 003's `storage.durability_unconfirmed`: a
    succeeded job's output is then one JSON object holding only `payload`, the tool's payload, an object, and
    optionally `findings`, an array of contract findings, which the `ok` envelope keeps in severity order without
    `after_cut`. Output of such a job that isn't a success report gives `chain.job.output_invalid` (lead
    decision, 2026-12-21, PR #840);
  - give a `failed` or `cancelled` job that has output status `error` with `chain.job.not_succeeded`, whose
    message names the final status, and leave the output unused (lead decision on bhn-zjg6, 2026-11-29). The one
    exception is a *failure report*: output that is one JSON object holding only `findings`, a non-empty array of
    contract findings, and optionally `payload`, an object. A `payload` of `null` is not an object, so it is not
    a failure report, and a report without `payload` is. The envelope then keeps the report's findings and its
    payload. Findings are in severity order, as the builder sorts any envelope, and keep the worker's order
    within a severity. `chain.job.not_succeeded` is an error the finaliser adds after the worker's own, so it
    follows the worker's errors and comes before its warnings and infos. The chain removes `after_cut` from the
    worker's findings, because only the chain sets it (FR-028). The payload is checked against the tool's output
    schema as any payload is. The
    job's status stays `failed` or `cancelled`, so spec 004's keyed retry starts a fresh run (spec 004 FR-024,
    FR-028). Output that is not a failure report is unused, as above (bhn-rv7g0; spec 016 critique C1);
  - run the outbound steps and commit once, with the held context and descriptor, and without spec 008's cut:
    the kept bytes stay whole, and the `jobs.result` call that sends them is cut (lead decision on bhn-zjg6,
    2026-11-29);
  - return the envelope as RFC 8785 canonical JSON, so that spec 004's result digest is the sha256 of the bytes;
  - on a second call for the same job, return the first call's bytes and run no step again;
  - never raise: a failure inside gives the outcome of FR-061.

  A job's inputs are the files the body reported before it started the job. A provider job's providers come
  from spec 010's host. Each moment of a job MUST be defined:
  - **start**: the starting call's `pending` envelope carries that tool's stamp and has its own audit entry with
    the job id;
  - **completion**: the finalised envelope is validated against that tool's output schema, carries that tool's
    stamp, and writes one audit entry with the job id;
  - **lookup**: `jobs.result` is its own call through the chain, with its own descriptor, stamp and audit entry
    for each lookup. Its payload nests the finalised envelope unchanged (spec 004, lead decision 004-Q4). Spec
    004 keeps the bytes, and every lookup returns them unchanged;
  - **restart**: a job that a restart interrupted is never finalised. No completion entry is written for it, and
    `jobs.result` answers as spec 004 says.

  (Source: ADR-0018; spec 004, research R10 and FR-049; analyze C3, ledger 004-M3 and verify 2026-11-28.)
- **FR-063**: On the MCP surface, the chain MUST call spec 008's cut after the outbound provenance step, and
  before the outbound audit, policy and validation steps and the commit. The budget the chain passes MUST be spec
  008's bound less a fixed reserve. The reserve holds the most the later steps can add: one finding from each of
  the outbound audit, policy and validation steps, and the commit's audit and cache warnings. The chain's finding messages
  are fixed strings, so the reserve is a constant. A cut result MUST validate, keep its status and the verdict of
  the whole result, and carry a retrieve handle whose outcomes FR-029 defines. On the command line, where
  nothing is cut, the chain MUST call spec 008's `refresh_guidance()` at the same point, after the outbound
  provenance step (spec 008 FR-036).

  When the parts spec 008 keeps whole don't fit the budget, or an `error` result's first finding doesn't fit
  beside them, the chain MUST send a fallback. It holds the status, the verdict, `warm` and `warm_reason`,
  `truncated`, the retrieve handle and its next action, the stamp, and one `chain.result.over_bound` finding
  that counts the left-out findings by severity. As far as the budget allows, that finding's message also names
  the left-out findings by code, in their order, each with its count and its first three paths, then one path,
  then none, so a fail can still say why (bead bhn-s8kp4). The left-out findings are the saved result's, then the
  findings the steps after the cut added that the fallback doesn't show. The summary in its shortest form takes
  the place of the last such findings shown, which it then names; it is left out when it doesn't fit even with
  none of them shown.
  That finding is an error when a left-out finding is one. It
  carries `synthetic: true`, and its action names the retrieve call, so spec 008's join leaves it out (spec 008
  FR-039). The fallback always carries the handle. When the save failed, the retrieve call answers as FR-029
  says. The rest stays in the saved result that the handle returns, so no finding is dropped (FR-029).

  The fallback MUST also carry every field that the envelope contract requires for its status, so that it always
  validates:
  - `refused`: a reason and at least one next action. The retrieve action is the next action. The tool's reason
    is kept when it fits `FALLBACK_REASON_BYTES`. A longer one stays in the saved result, and the fallback carries
    a fixed reason that points to the retrieve action;
  - `pending`: the job handle, kept whole, and the job follow-up call (`jobs.status` or `jobs.result` with the
    job id, `needs_user` false) among the next actions (spec 008 FR-006). The largest job handle the job
    contract accepts MUST serialise to at most `JOB_HANDLE_MAX_BYTES` in RFC 8785 form, an estimate of 11 KiB.
    That holds only once the contract bounds every string and timestamp in the handle (plan, A8). Its timestamps
    must be UTC, with `Z` and at most three fractional digits, and each string needs a maximum length. Today a
    timestamp accepts any number of fractional digits, so no allowance holds, and the bounded pending fallback
    waits on that contract change;
  - `error`: at least one finding. The `chain.result.over_bound` finding is that finding, so an `error` result
    never shows zero findings.

  When the stamp keeps the fallback over the budget, the stamp also stays in the saved result, and the fallback
  carries the warning `chain.provenance.stamp_saved` in its place (FR-048). The fallback generates that warning
  itself, so it carries `synthetic: true`, and spec 008's exact join leaves it out (spec 008 FR-039). Each part
  the fallback holds is then fixed or has a stated maximum: `warm_reason` is at most 200 characters (spec 008
  FR-003), the retrieve action holds the 32-character handle of FR-058's input contract, and the job follow-up
  action holds the job id of at
  most 64 characters. The reserve counts those maxima, so the fallback always fits (research R17). The command
  line prints the whole result (spec 008, owner 008-Q3). (Source: spec 008, FR-003, FR-006 and FR-037 to
  FR-053; lead decision 008-Q2, analyze C4 and verify 2026-11-28; lead amendment for 008, after the approval
  packet.)

**Added at analyze: security of the call path**

- **FR-064**: Before validation, the chain MUST look up the tool for the call's surface and refuse what that
  surface may not dispatch. Surfaces `mcp` and `debug` leave out `admin` descriptors, and `cli` includes them
  (spec 009, FR-046). The chain MUST refuse:
  - an unknown tool name, with status `error` and `chain.dispatch.unknown_tool`;
  - an `admin` descriptor on surface `mcp` or `debug`, with status `error` and `chain.dispatch.admin_refused`,
    whose action names the command to run. A request that a provider forwards never has surface `cli`.

  The edge code sets the surface in the call context. A client never sets it. A process that runs as the user
  can still run the command line itself, so this guides the agent and proves no human presence (ADR-0003).
  (Source: constitution I; ADR-0003; analyze S1; ledger 009-M7.)
- **FR-065**: A file that a tool or a provider report names MUST resolve inside an allowed root and be a regular file. The allowed roots are the project folder for a call with a project, and the named roots `user-config`, `package` and `provider`, whose folders the edge sets in the call context. The chain:
  1. resolves the path and checks that the result lies inside a root;
  2. checks that the resolved path is a regular file, by `stat`, before it opens the file for reading. An open of a FIFO would block, so the check MUST NOT wait for the opened descriptor.

  A body MUST read a reported input only through the file handle that the step interface returns for it, and the stamp's digest MUST be of the bytes read through that handle. A file under a named root is stamped by that root's name and a path relative to it. A path outside every root, or a file that isn't regular, MUST give a finding `chain.provenance.input_outside_roots` that names the path as given. It MUST NOT produce a digest or an outside path. (Source: analyze S2, ledger 009-M2 and verify 2026-11-28; PR #9 review; ADR-0026.)
- **FR-066**: Each output MUST take its fields from its own allowlist, and copy no other value:
  - the audit entry: the fields of FR-043, codes and digests only, and no free text;
  - the stamp: the fields of FR-049. A provider's name and version come from the manifest that spec 010's host registered, never from the provider's own reply, and its code digest must match the sha256 pattern. Each path is the contained relative path of FR-065. A value that fails its contract pattern or length is left out with the warning `chain.provenance.field_invalid`;
  - telemetry: the tool name, access, class, status, finding codes, duration and `cached`, and no paths or digests.

  An unknown tool name MUST be recorded as `unknown_tool: true`, with no name and no hash. Arguments MUST be digested, never copied. The arguments digest is a plain sha256, so that the audit, the stamp and spec 004's journal agree (ledger 004-Q5). No tool input contract MAY carry a credential: credentials reach providers from the environment. The chain scans, masks and replaces no value. (Source: constitution X; analyze S3; ADR-0026, cut 11.)
- **FR-067**: The chain MUST accept arguments only as a JSON object in the I-JSON domain (RFC 7493): no
  duplicate keys, no NaN or infinity, integers within ±2^53, and valid Unicode strings. The chain MUST provide
  the one strict parser, and every edge MUST use it to parse a request's arguments once. The parser returns
  plain JSON objects and arrays, the form the contract validator checks. The validated arguments are that value.
  The policy step gets that same object, and no step MAY change it after validation. Two serialisations come
  from it:
  - the body's typed model is built in strict JSON mode from the RFC 8785 bytes of the whole object, the
    idempotency key field included, so the model adds, drops and converts no value;
  - the digest is the sha256 of the RFC 8785 bytes of the object less the idempotency key field (FR-049).

  A call with an idempotency key MUST give the body that key. A value
  outside the domain MUST give `chain.validation.argument_not_json`, with the pointer of the value and the input
  contract's `$id` as its schema path. (Source: analyze S4; ledger 008-M7; RFC 8785.)
- **FR-068**: The audit MUST be stated, in the docs and the phase doc, as best-effort local history. Each entry MUST be one line of JSON, one per call, written by the generated model, with control characters escaped. An append that fails or writes part of a line MUST add `chain.audit.not_written`. Two processes that append at once MUST each leave whole lines. Before each append, the step MUST check the file's last byte, from the file and not from its own memory. When the file doesn't end in a newline, a torn tail from any process or an earlier run, the append MUST start with one. The partial line then stays one unreadable line and never joins the next entry. The check and the append MUST happen under one exclusive lock on the file, held for that one write. The step MUST take that lock without waiting: when another process holds it, the step MUST write no entry and add `chain.audit.not_written`, so the best-effort audit never stalls the tool. There is no lock wait setting (`audit.lock_wait_ms` is retired, ADR-0026). (Source: owner, 2026-11-28, analyze S5; ADR-0003; ADR-0026.)
- **FR-069**: The chain MUST refuse arguments over its byte bound, default 1 MiB (registry entry `chain.max_arguments_bytes`; ceiling 16 MiB), or nested
  deeper than its depth bound, default 64 levels (registry entry `chain.max_arguments_depth`; ceiling 256), before validation,
  with `chain.validation.arguments_too_large`. Spec 24 MUST set the request and concurrency budgets, and spec 008
  the saved-result budgets. The chain MUST pass `result.retrieve` the call's project and session from the call
  context, so that spec 008 can refuse a handle from another project or session. Spec 008 owns the handle's
  scope, its limits and the refusals. (Source: analyze S6; CWE-400; CWE-770.) Each number here is a default, held in spec 009's limit registry with its ceiling, the non-tunable maximum. Every layer follows plain precedence within the ceiling (009 FR-071, FR-072, FR-074; ADR-0024, amendment). Research R21 lists the entries.
- **FR-070**: Loading the registry MUST refuse to start the chain when:
  - `registry.json` fails its contract;
  - a bundled schema is missing;
  - a bundled schema's `$id` or version differs from its registry entry;
  - a body is bound to no entry, or an entry has no body.

  A `contracts-check` test MUST prove that each bundled schema has no external `$ref`. A smoke test MUST install the built packages into a clean environment and load the registry there. (Source: analyze S7; ADR-0026.)
- **FR-071**: The audit MUST rotate by UTC day and at its size limit, default 8 MiB (registry entry `audit.rotate_bytes`; ceiling 128 MiB), whichever comes first. It MUST prune files older than the retention, default 30 days (registry entry `audit.retention_days`; ceiling 480), at chain start and at each rotation. A write or prune that fails MUST add `chain.audit.not_written`, and the tool's outcome MUST stay. There is no byte budget (ADR-0024, amendment). (Source: analyze S8; ADR-0026.) Research R21 lists the entries.

### Key Entities

- **Tool descriptor**: what a tool declares once: name, title, description, access, stage-gate class, input
  contract, payload contract, execution mode, idempotency key field, phase, flag and annotations.
- **Access**: `read`, `write` or `admin`, which says what the tool may change and who runs it.
- **Stage-gate class**: `none`, `seal`, `freeze` or `release`, which says whether the call is checked against
  the stage.
- **Execution mode**: `sync`, `sync-or-job` or `job`, which says whether the result can be a job handle.
- **Middleware chain**: the fixed sequence of six steps that every call passes through.
- **Step**: one link of the chain. It sees the descriptor, the arguments, the call context and the envelope, and
  it can refuse, add findings, or add the parts the envelope defines for the chain.
- **Call context**: the project, the session, the call id, the benchhand version and the surface of one call.
  The edge sets the surface, never the client.
- **Result finaliser**: the chain's implementation of spec 004's `ResultFinaliser`, built for one job start. It
  holds the starting call's context, descriptor, arguments digest and tool report, and turns the finished job
  into the finalised envelope once.
- **Provenance stamp**: the deterministic statement of what produced a result: the tool and its contract
  versions, the arguments digest, the input-file digests and the providers.
- **Audit entry**: the disposable log line for one call: its time, tool, outcome, finding codes, duration and
  stamp.
- **Catalogue tool entry**: the planning record of a tool in `docs/architecture/capabilities.yaml`, checked
  against its descriptor once the tool is built.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Loading the registry with a body that lacks a descriptor is refused in 100% of Phase 2 test runs.
  In Phase 3, spec 24 shows the same for a server start.
- **SC-002**: Across the conformance run, one malformed call per registered tool, generated from its input
  contract's invalid variants, gives an envelope with status `error` and at least one named finding, with 0
  crashes and 0 protocol errors.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: the static listing over the registry checks that each tool is bound to its own input contract, so dispatch can't validate a call against another tool's contract, and that each contract has invalid variants. Then one malformed call for each distinct validation path: a value outside the domain, a violation of the schema, and an argument that would reach the tool as a different value from the one sent (`chain.validation.argument_not_json`). A full per-tool run of malformed calls isn't needed.
- **SC-003**: The catalogue check reports 0 disagreements between built tools and their descriptors, and 0
  writing tools without a stage-gate class.
- **SC-004**: Across every stage of the shipped flow, 0 building or checking calls are refused for the stage, and
  100% of out-of-stage seal, freeze and release calls are refused with a reason and a next action, whether
  called directly or started as a job.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour, as in spec 001's SC-008: for `seal` and `release`, one stage that refuses it and one that allows it, called directly and, where the tool's execution mode supports it, started as a job (`version.seal` is `sync-or-job`), and one building or checking call at a stage that allows it. No catalogue tool has class `freeze` (FR-017), so the `freeze` case uses a stand-in tool of that class, called directly; no job is started for it. Which stages allow which class is a full listing, checked once statically against the flow file and FR-046 of spec 001.
- **SC-005**: 100% of envelopes in the conformance run carry a provenance stamp. Every pair of identical calls on
  unchanged inputs carries equal stamps. A cache hit's stamp equals the miss's stamp except for `cached`, and
  the two envelopes differ only there and in the chain's warnings.

  *Amended 2026-12-21 (bead `bhn-ci0qo`, owner decision 2026-12-20).* One case per distinct behaviour: a stamp on a representative result of each path FR-048 names, since stamping is an outbound step and a job's completion enters through a separate finalisation path: an ordinary result, an error and a refusal, a job start's pending result, a job's final result, and a part a retrieve call returns; then equal stamps on a pair of identical calls, and a cache hit against its miss. A test may cover a job's start and finalisation together. A stamp on every envelope isn't checked for each tool.
- **SC-006**: With the audit deleted before a gate sequence, every gate, decision and seal of that sequence
  comes out the same as with the audit present.
- **SC-007**: Each row of FR-061's table, made to fail on each kind of call in its "Reached on" column, gives
  the row's outcome in 100% of cases.
  Each failure but telemetry's is named in the envelope, and telemetry's is named in the chain log. An audit or
  provenance failure after a successful write keeps status `ok`.
- **SC-008**: A tool author adds a new tool by declaring its descriptor and writing its body, with no line of
  validation, stage check, audit or provenance code of their own.
- **SC-009**: Removed (ADR-0026).
- **SC-010**: Removed (ADR-0026).
- **SC-011**: In a long-lived run, audit files older than the retention are pruned, and 100% of tool outcomes are unchanged.
- **SC-012**: In the cut-seam test, 100% of oversized results validate, fit under spec 008's bound after the
  chain's additions, keep the whole result's verdict and return the rest through `result.retrieve`. A handle
  whose save failed answers `envelope.handle_not_saved`, and one dropped at the session limits answers
  `envelope.handle_expired`.

## Assumptions

- **The record folder.** The spec says "the record". ADR-0023 renames `hw/` to `design/`. Until bead `bhn-aef`
  lands, the code writes `hw/`.
- **The description.** The descriptor holds a description as well as a title, because a host registers a tool
  with one, and the design plan says what it contains (§9).
- **Three execution modes.** The catalogue's three values stay. `sync or job` in the owner's list reads as the
  choice between a result in the call and a job handle, which `sync-or-job` combines.
- **The seal tool's phase.** The seal service lands with version snapshots in Phase 2 (design plan, Steps). The
  `version.seal` MCP tool and its catalogue entry are phase 3 (spec 003, FR-050).
- **The audit's form.** ADR-0023 keeps logs as files that stream and can be read with `tail`, so the audit is a
  log file, not a table of the state database.
- **The retrieve call's name.** `result.retrieve` follows the tool-name pattern and the study's "retrieve
  handle". It is singular, like `record.*` and `model.*`, and is kept apart from `jobs.result`, which fetches a
  job's result.
- **Files a call writes.** The stamp goes on the result. A written file is covered by its sha256 in the
  envelope's artifacts and by the sealed manifest that holds it.
- **The arguments digest.** RFC 8785 is the canonical JSON that the design plan already makes normative for the
  CEL profile manifest, so the stamp uses the same.
- **The budgets.** The 1 MiB and 64-level argument budget is an estimate. The phase
  review checks it against the record-copy run. *Superseded by ADR-0026: the earlier 64 MiB audit budget is gone; the audit rotates by day and by `audit.rotate_bytes` only.*
- **No human-only guarantee.** The admin refusal of FR-064 guides the agent. An agent that can run commands as
  the user can run the command line too, and only an OS or harness control could stop that (ADR-0003).

Other specs own these, and this spec depends on them:

- **Spec 001, flow engine and gate policy**: the stage check the policy step applies (FR-043 to FR-046, bead
  `bhn-ixp`), the refusal shape (FR-010) and the policy service behind `benchhand policy set` (FR-030).
- **Spec 008, result envelope and guidance**: the envelope and finding shapes, the envelope builder, bounded
  results and the retrieve call's contracts (FR-058), a finding that names a tool argument without a file
  (FR-038), the envelope part that carries the provenance stamp (FR-052), a cut result that stays valid against
  the tool's contracts (FR-037), and the first-actionable order (bead `bhn-4vc`).
- **Spec 005, record model extensions**: the quantity type that tool contracts reuse (FR-003).
- **Spec 009, CLI, setup and doctor**: `benchhand setup` as an admin command (FR-007), and `benchhand.toml`, which
  holds the audit's age limit (FR-047).
- **Spec 004, jobs**: the job tools, the idempotency rules a descriptor's key refers to, the job result the
  outbound steps act on, the refusal of seal, freeze and release kinds in `jobs.start` (FR-023), and the call to
  the result finaliser from its job lifecycle (FR-062).
- **Spec 003, project storage**: the `.benchhand/` zones and their ignores, where the audit logs live.
- **Spec 010, provider runtime**: the provider's code digest in its `initialize` result, which the stamp names
  when present, and the provider diagnostic subcommands (FR-007).
- **Spec 24, MCP server** (not yet written): the transport, the registration of the tools from their
  descriptors, hosting the chain, `debug call`, and the OpenTelemetry boundary of the telemetry slot. It parses
  arguments in the domain of FR-067, sets the request budgets of FR-069, and runs the server conformance of
  FR-056 and FR-060. Spec 24 or the GROUND spec names the `project.*` tool that creates a new project's record
  (FR-017).
- **The fact cache** (Phase 4, `docs/design/edit-loop-performance.md`, gain 1): what fills the cache slot.
- **Spec 003, project storage**: the behaviour of `version.seal`, its staging and the sealed manifests
  (FR-017).

Out of scope:

- The envelope's shape, bounded results and the retrieve handle (spec 008), and SARIF export.
- The transport, the server instructions and the host install.
- The stage rules themselves, decision records and approvals.
- Job state, the journal and idempotency replay.
- The fact cache's keys and store, and the OpenTelemetry exporter and its settings.
- Any security control: no authentication, tokens or signatures (ADR-0003).

## Existing beads

| Bead | Covers | Fits one task here |
| --- | --- | --- |
| `bhn-9rf`, the stage-gate class of the writing tools | FR-016, FR-017 | Yes. Its acceptance ("no writing tool has gate: unspecified; `just capabilities` passes") is the catalogue half of FR-016 and FR-017. |
| `bhn-ixp`, FE-11, tool calls against the stage | FR-040, as a dependency | No. Spec 001 owns the stage check. This spec's policy slot calls it, and a task here wires the slot to it. |
| `bhn-4vc`, the first actionable finding | FR-028, as a dependency | No. `Finding.line` and the order rule are spec 008's, and the kernel error location is a provider's. This spec only keeps the order when steps add findings. |
| `bhn-9l9`, FE-3, the envelope in core | FR-031, FR-035, as a dependency | No. It builds the envelope; this spec uses it. It moves to spec 008, which owns the envelope builder (spec 008, clarify 2026-11-28). |
| `bhn-55v`, idempotency keys on `jobs.start` | FR-012, as a dependency | No. Spec 004 owns it. |
