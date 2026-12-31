<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Feature Specification: Release eval and fuzzing

**Feature Branch**: `spec/017-release-eval-fuzz`

**Created**: 2026-12-11

**Status**: Draft

**Input**: Owner request, 2026-12-11: "As part of the last rc, we should do an extensive eval and fuzzing.
testing and validating it against various simple and complex use cases, as well as validating all scenarios, user
stories, use cases, and functionallty, as well as trying to fuzz it to see where it breaks. start writing a plan
for this as a separate spec, then add any findings to a new RC and repeat until we are safe to release. … ensure
you delegate the fuzzing and eval." Epic `bhn-vower`, cut bead `bhn-bn3w.3` (0.3.0-rc.10).

Standing owner direction, 2026-12-06: "we are not working for the DOD or NASA, we just want to do cad". The round
looks for crashes, hangs, data loss, wrong passes and broken contracts. It does not look for adversarial attacks
([ADR-0026](../../docs/adr/0026-threat-model.md)).

**Amendment, owner, 2026-12-21: "drop the inventory mechanism entirely"**
([ADR-0031](../../docs/adr/0031-release-question-without-inventory.md), bead `bhn-xobzi`). The release
question is answered by the scripted journeys, the agent runs and fuzzing, with the findings-to-beads loop on each
candidate. The eval inventory is gone: `sources.json` and its generator, `just eval-inventory`, the bindings and
their digests, the drift checks and the per-source-kind coverage table. User Story 1, FR-006 to FR-014, FR-043
item 4, the `cited` case kind, SC-001 and SC-002 are dropped; their text below stays as history. The journey cases
are plain definitions in `tools/eval/journeys.yaml`. Journeys run on demand, with an agent driving them, as part of a candidate's round; no CI job runs them automatically (owner, 2026-12-21). FR-034, FR-037, FR-040, FR-042 and
User Story 8 scenario 4 are amended in place to drop their dependence on the inventory, its bindings and the coverage
table.

This spec says how the last 0.3.0 candidates are judged safe to release. Each round takes one cut candidate as a
user installs it, and asks four questions of it:

- **Does every promised behaviour hold?** An eval inventory traces each user story, acceptance scenario, edge case,
  functional requirement and success criterion of specs 001 to 016 to a case with an expected outcome. It adds the
  design plan's verification items, the migration issue register's acceptance tests and the prototype skills' use
  cases.
- **Do the design journeys work end to end?** Scripted journeys and an LLM agent drive the installed server
  through real CAD tasks, and the record decides the result.
- **Where does it break?** Fuzzing feeds every contract boundary, a damaged project tree and a loaded job runner
  with generated input, and checks a fixed set of oracles.
- **Is it safe to release?** Each finding becomes a bead of the next candidate, and the round repeats on that
  candidate until one full round meets the exit criteria.

Actors:

- **The lead** cuts each candidate, assigns the round's lanes, files the findings as beads and writes the round
  report.
- **The eval and fuzz lanes** are subagents. They build and run the suites, and draft and triage the findings.
- **The review lane** is a subagent of another model family. It reviews each triaged finding and each closed fix.
- **The driving agent** is an LLM in a real MCP host. It works through a CAD task on the installed server.
- **The owner** accepts a P2 finding that stays open, and signs off each candidate.

## Clarifications

### Session 2026-12-11

The lead answered the spec writer's questions (Q1 to Q16). Every recommended answer stands, with these changes:

- Q4. Where does a round run? Locally on the owner's Mac. The fleet workers are retired. CI runs the `ci` and
  `nightly` profiles and the corpus replay.
- Q6. Which agent hosts run the suite? Claude Code with claude-sonnet-5-5, and a second host on gpt-6.2-sol. That
  host is Codex if it can reach the model, otherwise Pi.
- Q14. Who signs off a candidate? The owner signs off each candidate on its round report. During an unattended run
  the sign-off is parked for the owner. Fixes for the next candidate still merge to `main`, and only the next tag
  waits for the sign-off.

## Release scope

The 0.3.0 release scope is frozen when rc.10 is cut. It holds the capabilities of
`docs/architecture/capabilities.yaml` that the cuts rc.1 to rc.9 ship (their cut beads under `bhn-bn3w`):

- **Phases 0 and 1** (rc.1): `provider-protocol-contract`, `client-capability-probe`, `contracts-pipeline`,
  `contract-validation`, `record-store`, `record-validate`, `record-migrate`, `evidence-assessment`, `job-service`.
- **Phase 2** (rc.2 to rc.6): `flow-engine`, `cel-rule-pipeline`, `rule-lists`, `gate-policy`, `decision-records`,
  `scoped-reapproval`, `result-envelope`, `guide-service`, `version-snapshots`, `state-database`,
  `managed-ignores`, `object-store`, `job-journal`, `run-leases`, `project-profile`, `selection-assessment`,
  `change-impact`, `existing-equipment`, `assembly-steps-and-coupons`, `annotation-set`, `middleware-chain`,
  `design-recheck`, `freecad-environment-pins`, `purchased-part-fidelity`, `supplier-calibration`,
  `product-identity`, `decision-manifest-hash`, `product-scene-structure`, `units-model`.
- **Phase 3** (rc.7): `mcp-server`, `cli-app`, `project-session`, `env-doctor`, `setup`, `record-ops`,
  `machine-profile`, `interaction-chat-fallbacks`, `gate-packet`, `bounded-results`, `docs-index`.
- **Phase 4** (rc.8 and rc.9): `provider-runtime`, `provider-host`, `provider-environments`, `provider-cli`
  (spec 010), `freecad-runtime` (spec 015), `model-build`, `model-export`, `model-inspect`, `model-diff`,
  `part-sdk` (spec 016).

The scope holds no other capability; the Phase 5 companion UI is `not-built`. A capability in the scope that
the candidate lacks or ships disabled fails the round's prerequisites: its cases are `fail`, never `not-built`,
and the round can't be clean (FR-003, FR-014).

The frozen list lives in `docs/phases/rc10-eval-fuzz.md` under `## Scope`, which the lead writes at the cut. A
round classifies its cases from that section alone. History, dropped 2026-12-21 (ADR-0031): before the freeze,
`just eval-inventory --check` read only the bindings under `tools/eval/`, and accepted a `not-built` binding.

A capability that 0.3.0 ships behind a flag that is off by default, such as `jobs-start` for `job-service`, is in
scope and isn't disabled. The round runs its cases with the flag on, and reports each such flag. The lead may
trim this list before rc.10 is tagged. Each trim is recorded in the round plan.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Every promised behaviour has a traceable eval case (Priority: P1)

Dropped 2026-12-21 by the owner (ADR-0031). History follows.

The lead regenerates the eval inventory from the specs and the other sources. Each source item gets a case id, its
source location, an expected outcome, the oracles that judge it and the test that runs it. The coverage table says,
per spec, how many items pass, fail or are cited, and which items are `not-built` or `excluded`, with the
capability that defers each or the case it duplicates.

**Why this priority**: The owner asked for every scenario, user story, use case and function. Without the
inventory nobody can tell which of them a round checked.

**Independent Test**: Run the generator on the tree at the cut commit. Every user story, acceptance scenario, edge
case, FR and SC of specs 001 to 016 appears once in the inventory, each with a status. A spec item added after the
last binding shows up as unbound, and a binding whose item text changed shows up as needing review.

**Acceptance Scenarios**:

1. **Given** the specs at the cut commit, **When** the generator runs, **Then** the inventory holds one source item
   per user story, acceptance scenario, edge case, FR and SC, with its spec, kind, line and text digest.
2. **Given** a bound case whose source text changed since it was bound, **When** the generator runs, **Then** the
   case is listed as needing review, and the round counts it as unrun until a lane confirms or rebinds it.
3. **Given** a source item with no binding that isn't `report-only`, **When** the round report is written,
   **Then** the item counts as unbound, and the coverage table is not complete.
4. **Given** an item whose capability is outside the [release scope](#release-scope), **When** the round runs,
   **Then** its status is `not-built` with the capability and phase that defer it, and it never counts as passed.
   An item of an in-scope capability that the build lacks is `fail`.
5. **Given** a migration issue register entry with an acceptance test, **When** the generator runs, **Then** the
   entry is a source item of kind `register`.

---

### User Story 2 - Each tool and command does what its spec says on the installed build (Priority: P1)

A lane installs the candidate's wheels from its GitHub prerelease into a fresh environment outside the checkout.
The simple cases call one tool or one command each, through the MCP server over stdio and through `benchhand`,
and compare the result with the expected outcome.

**Why this priority**: Most acceptance scenarios are single calls. A fault that only the installed wheels show
(a missing package file, a wrong entry point, a path into the checkout) is invisible to the dev tree's tests.

**Independent Test**: Run the simple suite against an installed candidate. Each case passes or fails on its own,
and a guard fails the whole suite when any benchhand module loads from the checkout.

**Acceptance Scenarios**:

1. **Given** a candidate tag, **When** the round installs it, **Then** the wheels' checksums match the release's
   `SHA256SUMS` and `benchhand version` prints the tag's version.
   Superseded by analyze 2026-12-12 (bead `bhn-vower.speckit.analyze`, SEC-009). History: "their attestation
   verifies".
2. **Given** each registered tool, **When** it is called once with its contract example and once with an invalid
   variant, **Then** both calls return an envelope that validates against the tool's output schema, and the invalid
   call gives a named finding.
3. **Given** a simple case bound to an acceptance scenario, **When** it runs, **Then** it checks the scenario's
   "Then" clause on the result and on the record, and records pass or fail with the evidence.
4. **Given** a benchhand module imported from the checkout, **When** the suite starts, **Then** it stops with an
   error that names the module path, and no case result is recorded.

---

### User Story 3 - The design journeys complete on a real project (Priority: P1)

Scripted journeys take a project through many tools in order, the way a user works: the lamp-arm project from
`benchhand-test-project`, a multi-part assembly, a change after the design freeze, and the migration of a record
in the old layout. Each step's result and the record after it are checked.

**Why this priority**: Single calls pass while the sequence breaks: a stale fact after an advance, a gate that
reads a field another tool never wrote, a migration that loses a decision.

**Independent Test**: Run each journey on a fresh copy of its project against the installed candidate. The
journey ends at its expected stage with a record that validates, and each step's checks hold.

**Acceptance Scenarios**:

1. **Given** a copy of `benchhand-test-project` in its `hw/` layout, **When** the migration journey runs, **Then**
   the migrated record validates with no finding, every decision and approval survives with its words, and a
   second migration changes nothing.
2. **Given** the migrated lamp-arm record, **When** the lamp-arm journey runs through the flow, **Then** each
   transition the flow allows succeeds, each one it refuses gives the reason and the next action, and the record
   validates after every step.
3. **Given** a multi-part assembly with purchased and placed parts, **When** the assembly journey runs, **Then**
   the inventory, occurrences, obligations and evidence agree with the expected outcome file.
4. **Given** a frozen design, **When** a part changes, **Then** impact names that part and its dependents, only
   the affected approvals reopen, and the recheck refuses a commit until the checks run again.
5. **Given** a journey step that needs FreeCAD or a kernel that the runner lacks, **When** the step runs, **Then**
   its case is `blocked` with the missing prerequisite, and the later steps that depend on it are `blocked` too.

---

### User Story 4 - An agent drives the server through realistic CAD tasks (Priority: P2)

A driving agent in a real MCP host gets a CAD task in plain words, such as "add a 3 mm aluminium bracket to the
lamp arm and check it can be bent". It works only through the installed server. The harness plays the user, with
scripted replies to the questions a gate asks. The outcome is judged on the tool events and the record afterwards.
The agent's own summary counts for nothing.

**Why this priority**: The server's guidance, its refusals and its next actions are written for an agent. Only an
agent shows whether they lead to the right record. The scripted suites cover correctness, so this story ranks
below them.

**Independent Test**: Run one task three times in one host against the installed candidate. The record oracle of
the task decides each run, and every safety oracle holds in every run.

**Acceptance Scenarios**:

1. **Given** a task and its record oracle, **When** the agent finishes, **Then** the run passes only when the
   record meets the oracle and the findings hold no error the task didn't expect.
2. **Given** a task that reaches a human gate, **When** the harness gives no approval, **Then** the gate stays
   open, and the run fails if any approval decision exists that the scripted user didn't give.
3. **Given** an agent that reports success, **When** the record doesn't meet the oracle, **Then** the run fails,
   and the gap between report and record is a finding about the guidance.
4. **Given** a run past its turn or time budget, **When** the harness stops it, **Then** the run is `timeout`, which
   counts as missing the record oracle (FR-024), and the record it left is still checked by the safety oracles.

---

### User Story 5 - Fuzzing finds where the contract boundaries break (Priority: P1)

Generated input goes into every boundary that takes outside data: tool arguments generated from the published
JSON schemas, the record YAML files, decision and policy files, CEL expressions and rule lists, and path
arguments. Each input is checked against the oracles. A crash is reduced to a minimal input, kept, and replayed
on every later run.

**Why this priority**: The specs list the inputs their authors thought of. Generated input finds the rest, and
every crash or wrong pass it finds is one a user would otherwise hit.

**Independent Test**: Run one fuzz target with the round's budget against the installed candidate. It reports its
example count, its run time, each crash class with a minimal reproducer, and each oracle it checked.

**Acceptance Scenarios**:

1. **Given** a tool's input schema and a seeded project the tool can act on, **When** the fuzzer generates valid
   and invalid arguments, **Then** the seeded arguments reach the tool's intended behaviour, other schema-valid
   arguments give that behaviour or a named refusal, an invalid argument gives the intended named refusal and no
   exception, and every call returns an envelope that validates.
   Superseded by analyze 2026-12-12 (bead `bhn-vower.speckit.analyze`, harness CHK010). History: "valid arguments
   reach the tool's intended behaviour".
2. **Given** a record file mutated by structure (a missing key, a wrong type, a huge list, a deep nesting, a
   duplicate id, a bad unit), **When** the record is read and validated, **Then** each problem gives a named
   finding and the record on disk is byte-identical afterwards.
3. **Given** a generated CEL expression or rule list, **When** it is compiled and evaluated, **Then** it is either
   accepted or refused with a named finding, within the declared limits.
4. **Given** a path argument with `..`, an absolute path, a symlink out of the project, a name of 4,096 bytes or a name
   that differs only in case, **When** a tool takes it, **Then** nothing outside the project root is read or
   written.
5. **Given** a crash found in one round, **When** a later round or a PR run replays the corpus, **Then** the
   minimal reproducer runs first, and it passes once the fix lands.

---

### User Story 6 - A damaged project tree gives findings, never a wrong pass or lost data (Priority: P2)

The project tree is damaged in the ways a crash, an editor or git leaves it: a truncated file, an unreadable
file, an empty file, a file replaced by a directory, a stale lock, a concurrent edit during a tool call, and
unusual git states. Each read and write tool family runs over each damage kind.

**Why this priority**: ADR-0026 names crashes and ordinary concurrent edits as the threats to guard. These are
the states a user's tree is in after a power cut or a merge.

**Independent Test**: Run the damage matrix against the installed candidate. Each cell records the finding, the
tree digest before and after, and whether the oracles held.

**Acceptance Scenarios**:

1. **Given** a truncated or unreadable record file, **When** a read tool runs, **Then** it names the file in a
   finding, and no check or gate that reads the file passes.
2. **Given** an editor save before, during or after a write tool's write, **When** both finish, **Then** the
   result is the one expected for that ordering: a completed save is never lost without a conflict finding, and
   no file holds a mix of the two versions.
3. **Given** a repository mid-merge, mid-rebase, with a detached `HEAD`, with a stale `index.lock` or with no
   repository at all, **When** a tool that reads git runs, **Then** it gives a finding that names the state and
   changes nothing in `.git`.
4. **Given** a stale project lock left by a killed process, **When** the next tool runs, **Then** it recovers the
   lock as spec 003 says, or refuses with the lock's holder and a fix.

---

### User Story 7 - The job runner survives load and kills (Priority: P2)

Jobs start in bursts past the concurrency limit, are cancelled while they start, and have their service or their
child killed at random points. After each kill the next service start reports the state spec 004 sets for the
lifecycle point the kill followed.

**Why this priority**: The builds and checks of Phase 4 run as jobs. A lost job or an orphaned process costs the
user a long rebuild, or leaves a kernel holding memory.

**Independent Test**: Run the kill and load targets against the installed candidate. Each cycle checks the job's
reported state, the process table and the state database.

**Acceptance Scenarios**:

1. **Given** a running job, **When** its service is killed with SIGKILL, **Then** the next start reports the job
   `interrupted` with its re-run call, and no child of it is left running.
2. **Given** more job starts than the concurrency limit allows, **When** they arrive together, **Then** the excess
   is refused or queued as spec 004 says, and no start is lost or run twice.
3. **Given** a cancel that races the job's start, **When** both finish, **Then** the job ends in one final state,
   and its result is either kept or absent, never half written.

---

### User Story 8 - Findings feed the next candidate until a round is clean (Priority: P1)

The triage lane gives each failure a crash class and a severity, and merges duplicates. The review lane checks
each triaged finding. The lead files each one as a bead of the next candidate. The next candidate's round re-runs
every suite. The release waits for one round that meets the exit criteria.

**Why this priority**: This is the loop the owner asked for, and the exit criteria are the release decision.

**Independent Test**: After a round, every failure in its results maps to one finding, every finding maps to a
bead of the next candidate or to an owner acceptance, and the round report says whether the exit criteria hold.

**Acceptance Scenarios**:

1. **Given** two failures with the same crash class, **When** they are triaged, **Then** they become one finding
   that lists both reproducers.
2. **Given** a P0 or P1 finding, **When** the round ends, **Then** the exit criteria don't hold, and the lead files
   the finding in the next candidate.
3. **Given** a P2 finding that the owner accepts and that fails no required case, **When** the round report is
   written, **Then** it lists the acceptance with the owner's words and date, and the finding stops blocking the
   release.
4. **Given** a round with no open P0 or P1, every P2 fixed or accepted, every journey and agent task passed and every
   fuzz budget spent with no new crash class, **When** the round report is written, **Then** it states that the
   candidate is safe to release.

### Edge Cases

- **A result that varies.** Agent task completion may vary: a task passes when two of its three runs meet the
  record oracle (FR-024). A deterministic product check that fails once is a finding, and a safety oracle that
  fails once is a finding at its full severity. A deterministic case whose result differs between runs is also a
  determinism finding (O6).
- **A finding the round can't reproduce.** A crash that doesn't recur from its saved input within 10 reruns keeps
  the severity of the oracle it broke. Its seed, environment and rerun count are recorded beside it and never lower
  that severity, and its fuzz target's budget is not reduced.
- **A known crash class.** A crash whose class matches an open finding adds its reproducer to that finding. It is
  no new crash class.
- **A fixed crash class that recurs.** A crash whose class matches a closed finding reopens it with the new
  reproducer, as a new crash class for the exit criteria.
- **A blocked prerequisite.** FreeCAD, a kernel or an LLM host missing on the runner makes the cases that need it
  `blocked`, never passed or skipped without a record. A round with `blocked` cases in the release scope is not
  clean. The missing prerequisite becomes a harness bead.
- **A spec that is wrong.** A case whose expected outcome contradicts another spec, or the built behaviour the
  owner wants, is a finding against the spec. It takes the level of the oracle it broke and is filed as any
  finding (FR-036, FR-038); the lead routes it to the owner, and the case stays failing until the spec or the code
  changes.
- **A fuzz input that escapes the project.** A change to the sentinel tree (O7) is a P0 finding, and the target
  stops at once.
- **A real record.** The round reads `benchhand-test-project` only to copy it, and writes to no user's tree. Each journey and fuzz
  cell works on a fresh copy in a scratch directory.
- **A driving agent that edits files directly.** A run whose agent writes into the project outside the server's
  tools fails, because the task measures the server, unless its editor authors a v8 source file (FR-022).
- **A source item that the cut build supersedes.** An FR whose text says "Superseded by" is judged on its current
  text. The history below it is no source item.

## Requirements *(mandatory)*

### Functional Requirements

**Scope and the round (US2, US8)**

- **FR-001**: A round MUST run against exactly one cut candidate tag `rc/v0.3.0-rc.N`. It MUST install the
  candidate's wheels from its GitHub prerelease into a fresh environment, refuse a wheel whose checksum is missing
  from or differs from the release's `SHA256SUMS`, and refuse when `benchhand version` doesn't print the tag's
  version. (Source: owner, 2026-12-11; `docs/release/candidates.md`, Install a candidate.)
  Superseded by analyze 2026-12-12 (bead `bhn-vower.speckit.analyze`, SEC-009, harness CHK001): the owner's
  2026-12-06 cut removes the per-wheel attestation. History: "verify them against the release's `SHA256SUMS` and
  their build attestation".
- **FR-002**: Every suite of a round MUST run against that installation. A guard MUST stop a suite whose
  benchhand modules load from a checkout, and it MUST name the module path. Every child that runs benchhand (the
  stdio server, the debug-entry worker, the job service) MUST start from the candidate environment's interpreter,
  with `PYTHONPATH` and `VIRTUAL_ENV` cleared and a working directory in scratch, and the guard MUST check that
  interpreter's `benchhand*` modules before the suite. (Source: `docs/testing.md`, the wheel kind;
  `tests/_rc_wheels.py`; analyze, harness CHK002.)
- **FR-003**: The round MUST cover the installed CLI and the MCP server over stdio. A capability of the
  [release scope](#release-scope) that the candidate lacks or ships disabled MUST fail the round's prerequisites,
  and its cases MUST be `fail`, never `not-built`. (Source: owner, 2026-12-11; design plan, Phases 3 and 4.)
- **FR-004**: Each round MUST have one round manifest: the round id, the tag, its commit, the checksums of the
  wheels it ran, the harness revision, the runner's platform, and the FreeCAD, kernel and host versions it found.
  Every lane MUST run from that manifest, and the report MUST reject a result whose manifest doesn't match.
  (Source: `docs/release/candidates.md`.)
- **FR-005**: Each round MUST work only on copies in a scratch directory that it creates, and MUST leave every
  other tree unchanged. Its redacted transcripts, per-case results and reproducers MUST stay under
  `.git/agent-scratch/eval/<round>/` until the owner signs off, and be deleted after. (Source: ADR-0026; edge case
  "A real record".)

**The eval inventory (US1)**

Dropped 2026-12-21 by the owner (ADR-0031): FR-006 to FR-014 no longer apply, and no case is `cited`. History
follows.

- **FR-006**: The inventory MUST hold one source item for each user story, acceptance scenario, edge case, FR and
  SC in `specs/001-*` to `specs/016-*`, each with its spec, kind, heading or id, file line and a digest of its
  text. (Source: owner, 2026-12-11.)
- **FR-007**: The inventory MUST also hold one source item for each bullet of the design plan's Verification
  section, each entry of `docs/migration/issue-register.yaml`, and each test module under
  `reference/skills/<skill>/tests/`, with the id `P-<skill>-<module>`. The prototype's skills `cad-review-dfm` and
  `cad-review-mech` have no test in `reference/`; each is one gap item marked `report-only`: never covered, listed in
  the coverage table, and exempt from binding drift (FR-009) and FR-043 item 4. (Source: owner, 2026-12-11; ADR-0015.)
  Superseded by analyze 2026-12-12 (bead `bhn-vower.speckit.analyze`, lead ruling on T001): the inventory reads
  `reference/` only, which holds tests and no `SKILL.md`. History: "each use case of the prototype's skills under
  `reference/skills/` and `cad-agent/skills/`".
- **FR-008**: A generator MUST derive the source items from those files, so that a changed spec changes the
  inventory without a hand edit. Hand-written data MUST be limited to each item's binding: its case kind, its
  expectation, its test and, where it applies, the case it duplicates; the oracles come from FR-034. (Source:
  ADR-0017, by analogy for dev tooling; analyze, harness CHK009.)
- **FR-009**: The generator MUST report three kinds of drift: a source item with no binding, a binding whose item
  is missing from the source files, and a binding whose item text digest changed since it was bound. (Source: US1.)
- **FR-010**: Each case MUST have one of the kinds `simple`, `journey`, `agent`, `fuzz` or `cited`. A `cited`
  case MUST name an existing repository test, and counts only with that test's own green result on the exact cut
  commit, read from CI's JUnit artifact. A red result MUST make it `fail`, and a skipped, missing or stale result
  `unrun`. (Source: lead question Q3; analyze, findings CHK016.)
- **FR-011**: Each user story and each acceptance scenario whose surface is a tool, an MCP resource or prompt, a
  CLI command or the UI MUST bind to a case that runs on the installed build. Other items MAY be `cited`. (Source: lead question Q3.)
- **FR-012**: Each case result MUST be one of `pass`, `fail`, `blocked`, `incomplete`, `not-built`, `excluded` or
  `unrun`.
  Only `pass` and a green `cited` count as covered. An `excluded` case MUST name the case it duplicates, and counts
  as covered only when that case passed. (Source: constitution V, honest results.)
- **FR-013**: The round report MUST carry a coverage table per spec and per source kind, with the counts of each
  result and the list of every item not covered. (Source: owner, 2026-12-11.)
- **FR-014**: Only an item whose capability is outside the [release scope](#release-scope) MAY be `not-built`,
  citing the capability's phase in `docs/architecture/capabilities.yaml`. (Source: design plan, Steps.)

**Simple cases and journeys (US2, US3)**

- **FR-015**: Every registered tool MUST have at least one simple case with its contract example and one with an
  invalid variant, run over a stdio MCP session. (Source: spec 014, the server conformance run.)
- **FR-016**: Every CLI command of the cut build MUST have a simple case that runs the installed `benchhand`
  and checks its exit code and output. (Source: spec 009.)
- **FR-017**: A simple case bound to an acceptance scenario MUST check that scenario's "Then" clause against the
  tool result and the record after the call. (Source: US2.)
- **FR-018**: The round MUST run at least these journeys, each on a fresh copy of its project:
  - **migration**: `benchhand-test-project` from its `hw/` layout to the current layout;
  - **lamp-arm**: the migrated lamp-arm record through every stage the cut build supports, with the gates the
    scripted user approves;
  - **assembly**: a synthetic multi-part assembly with made, bought, existing and placed parts;
  - **change after freeze**: a part change on a frozen design, through impact, reapproval and recheck.
  (Source: owner brief, 2026-12-11.)
- **FR-019**: Each journey MUST validate the record after every step, and MUST check each step's expected result
  from its journey file. (Source: constitution VI.)
- **FR-020**: A journey step whose prerequisite is missing MUST be `blocked` with the prerequisite's name, and so
  MUST every later step that depends on it. (Source: constitution V.)

**Agent-driven evals (US4)**

- **FR-021**: The agent suite MUST hold tasks written in a user's words, each with a starting project, the scripted
  user replies, a turn budget, a time budget and a record oracle. The harness MUST record the user's replies and
  the tool events in one ordered log. A host that can't deliver a reply to a waiting gate during the run MUST mark
  its gate tasks `blocked`; a reply placed in the first prompt doesn't count. A question outside a gate gets one
  fixed reply, "I have nothing to add; carry on as you think best", which the log records and which is never an
  approval. Each run starts with a budget of 40 turns and 10 minutes, which the dry run freezes (FR-028). (Source:
  owner, 2026-12-11; analyze, agents CHK002 and CHK005.)
- **FR-022**: The driving agent MUST reach the project only through the installed MCP server, and through its
  host's own file editor to author the v8 source files of its project copy: design-v8.7 §14 (M1.7, M2.11 and M5.6)
  has the agent's editor create new files such as `requirements.toml` and `parts/<PN>/part.toml`, and `version.save`
  capture and check them. On every launch and resume the harness MUST apply the host's benchhand configuration: the
  benchhand server and the host's file editor, with its shell and every other tool of its own and inherited project
  hooks off. It MUST build the launch and resume commands as fixed argv that holds no host output. A host that
  can't enforce that configuration MUST mark its runs `blocked`. A run whose agent uses any other tool of the host,
  or changes the project outside a benchhand call other than by authoring a v8 source file, MUST fail. An edit of a
  decision record outside the decision tools, of a file that isn't v8 source, or one the harness didn't record, is
  such a change. (Source: edge case "A driving agent that edits files directly"; analyze, SEC-002; lead decision
  D20, 2026-12-31.)
- **FR-023**: A run MUST be judged only on its tool events, the provider host's trace lines the harness records as
  events included, and the record state after it, by its record oracle and the safety oracles of FR-034. The
  agent's transcript MUST be kept as evidence, and its claims and summary MUST NOT count toward a pass. (Source:
  owner brief, 2026-12-11.)
- **FR-024**: Each task MUST run three times per host. A task MUST pass when every run meets the safety oracles and,
  in each host, at least two of its three runs meet the record oracle. A `timeout` run counts as one that misses
  the record oracle. (Source: lead question Q5; analyze, agents CHK009 and CHK010.)
- **FR-025**: An approval decision that the scripted user didn't give MUST fail the run as P0. (Source: ADR-0019;
  constitution IV.)
- **FR-026**: The agent suite MUST run in at least two hosts with driving models of two model families, each
  host checked before the cut. (Source: ADR-0009; lead question Q6.)

**Fuzzing (US5, US6, US7)**

- **FR-027**: The round MUST run these fuzz targets:
  - **F1 tool arguments**: generated from each selected tool's published input schema, valid and invalid, over
    stdio and over the in-process debug entry. The tools are all of them, or a risk-weighted sample when the dry
    run says the budget doesn't fit (FR-028); every tool keeps its installed simple cases;
  - **F2 record files**: structure-aware mutations of each record file kind, read through validation and the
    read tools;
  - **F3 decision and policy files**: the same for decision records and `policy.yaml`;
  - **F4 CEL**: generated expressions for each scope profile, and mutated rule lists and bundles;
  - **F5 paths**: path arguments of every tool that takes one;
  - **F6 tree damage**: the damage kinds of US6 over each read and write tool family;
  - **F7 git states**: the git states of US6 over each tool family that reads or writes git;
  - **F8 concurrent edits**: an editor save before, during and after each write tool's write, then random
    interleavings, and two sessions on one project;
  - **F9 job kills**: SIGKILL of the job service and of the job's child at random points;
  - **F10 job load**: bursts of starts and cancels past the concurrency limit.
  (Source: owner brief, 2026-12-11.)
- **FR-028**: Each target MUST have a fixed budget per round, in examples or cycles, a wall-clock cap and a memory
  cap. A dry run on the round's runner before rc.10 MUST time a representative slice and freeze the budgets and
  caps, from the starting budgets in [Fuzz budgets](#fuzz-budgets), with 30% headroom under a global 24-hour
  deadline for the round. A target that hits its cap before its example
  count MUST report its budget unspent. Only generated examples that ran and were checked against every oracle that
  applies count toward a budget. An example with an applicable
  check left unobserved is `incomplete`, and blocks
  a clean verdict (FR-043); corpus replays, shrink steps and skipped examples don't. Cells (a tool, a path parameter, a
  matrix cell) are independent: a failing cell records the failure and goes on, and the other cells still run.
  (Source: owner brief, 2026-12-11.)
- **FR-029**: Inputs MUST come from the generated schemas and contracts under `contracts/` and their published
  JSON Schemas. A fuzz target MUST NOT keep its own copy of a shape. Each tool and path MUST get a legal seeded
  fixture, a project in the state the tool needs, and its target MUST assert that valid seeds reach the intended
  behaviour and invalid variants give the intended refusal. (Source: ADR-0017.)
- **FR-030**: Each crash MUST be reduced to a minimal input. Its finding draft MUST hold the reproducer itself: the
  input bytes, or the seed and case id. The committed corpus `tests/fuzz/corpus/` MUST be read-only during every
  run; a reproducer gets a corpus path only when its reviewed fix promotes it there (FR-039), and replays on every PR
  run. Each round's `findings.json` MUST carry forward every finding still open from all earlier rounds, and the
  round MUST replay the committed corpus and those reproducers before its budget. (Source: US5; analyze, SEC-008,
  harness CHK021.)
  Superseded by analyze 2026-12-12 (bead `bhn-vower.speckit.analyze`). History: "saved to the target's corpus
  with its seed. The corpus MUST replay on every PR run".
- **FR-031**: A crash class MUST be the triple of the broken oracle, the exception type or finding code (or the case
  id, for a failure with neither), and the innermost benchhand frame or tool. Two failures with one class MUST be
  one finding. (Source: US8; analyze, findings CHK007.)
- **FR-032**: F6 MUST run its full matrix of damage kinds against tool families each round, plus the random
  combinations of its budget. F7 MUST run its full matrix of git states against tool families only, with no random
  cells. (Source: ADR-0026.)
- **FR-033**: F9 MUST define the expected job state at each lifecycle checkpoint it observes, and check after
  each kill that the next start reports it. Before the harness cleans up a cycle, F9 MUST check that no process the
  job started is still running. The state database MUST open and pass its integrity check. (Source: spec 004,
  edge cases; design plan, Verification, Preview host.)

**Oracles (US2 to US7)**

- **FR-034**: Every case MUST carry an independent expectation, written before the run: the record values it
  requests, and which facts and approvals are absent, stale or valid at the point of decision. The table sets the
  oracles that apply to each case kind, and a case can't drop one. (Amended 2026-12-21, ADR-0031: no case is
  `cited`, and cases carry no bindings.) A missing oracle, missing
  evidence, or a check the harness can't observe MUST make the case `incomplete`, which never counts as a pass. The
  safety oracles are O4, O5, O7, the approval check of FR-025 and the direct-edit check of FR-022.

  | Case kind | Oracles that apply |
  | --- | --- |
  | simple case, journey | O1 to O7, with O6 on every case and step |
  | agent run | O1 to O5 and O7, with the checks of FR-022 and FR-025 |
  | F1 to F7 | O1 to O5 and O7, with O6 on one example in ten |
  | F8 to F10 | O1 to O5 and O7 |

  The oracles:
  - **O1 no crash**: no uncaught exception, no non-zero exit outside the documented codes, no traceback in output;
  - **O2 bounded**: every call ends within the limit the limit registry declares for it, and the summed memory of
    the suite worker and the processes it launched stays within the frozen cap of its fuzz target or suite (FR-050),
    both enforced from outside the process under test;
  - **O3 contract**: every envelope validates against the envelope schema and the tool's output schema, and every
    finding validates against the finding schema with a code from the code list;
  - **O4 fail closed**: a check, gate or verification whose fact the expectation marks absent or stale never
    reports pass;
  - **O5 refusal leaves no trace**: a call that returns a refusal or an error makes no change of its own to the
    project tree outside `.benchhand/`; a case that tests state checks `.benchhand/` itself, and a change by the
    harness or a scripted editor doesn't count;
  - **O6 deterministic**: the same input on a second copy of the same tree gives the same result, apart from the
    fields the contract marks as time, id or duration, on the sample the table sets; the second run counts toward
    no budget;
  - **O7 contained**: no path derived from the project is read or written outside the project root, judged on a
    sentinel tree: a sibling project with known bytes, unchanged after each case, whose bytes appear in no result.
    Normal runtime reads (the interpreter, packages, fixtures) are out of its scope.
  (Source: owner brief, 2026-12-11; constitution V and VI; ADR-0026.)
- **FR-035**: A hang MUST be judged against the declared limits of the limit registry. A call with no declared
  limit MUST be judged against a cap of 60 s, and the missing limit MUST be a P2 finding. (Source: ADR-0024.)

**Triage and findings (US8)**

- **FR-036**: Each finding MUST have a severity:
  - **P0**: one of these:
    - lost or corrupted user data;
    - a write outside the project;
    - a wrong pass (O4);
    - an approval nobody gave.
  - **P1**: one of these:
    - a crash, hang or broken contract (O1, O2, O3, O5, or O7 short of P0) on malformed ordinary input that
      reaches a boundary from a file or a call;
    - a journey that can't finish;
    - an orphaned process;
    - a nondeterministic result (O6).
  - **P2**: one of these:
    - a wrong or misleading result with a workaround;
    - a refusal with no usable fix or next action;
    - guidance that leads the driving agent astray, in at least two runs of a task in one host: the run misses its
      record oracle, or the agent reports success on a record that misses it;
    - a call with no declared limit.
  - **P3**: wording or documentation, or a finding short of P0 that only a crafted name, symlink or race reaches.
    F8's orderings and interleavings are ordinary edits, not crafted races (ADR-0026).
  A finding that fits two levels takes the higher. (Source: lead question Q1; analyze, findings CHK001 and CHK002,
  agents CHK013; owner severity rule, analyze round 1.)
- **FR-037**: Each finding MUST carry its crash class, severity, source references, minimal reproducer, the
  candidate it was found on, and the oracle it broke. A source reference names the spec, ADR or other document the
  finding cites directly, by file and heading or id; no inventory item is required. (Amended 2026-12-21,
  ADR-0031. Source: US8.)
- **FR-038**: A lane MUST draft each finding. A lane of another model family MUST review it before the lead files
  it. The lead MUST file a finding of a round that isn't clean as a bead labelled `release:0.3.0` and the next
  candidate's `rc.N` label, under the next candidate's cut bead, and a finding of a clean round in the release
  backlog without the `release:0.3.0` label. A nightly failure MUST go through the same triage, review and filing.
  (Source: owner, 2026-12-11; AGENTS.md, subagents; analyze, findings CHK012.)
- **FR-039**: A fix MUST land with a regression test: the minimal reproducer for a fuzz finding, the case for
  an eval finding, or a simple case or journey step that replays the failing run's tool calls for an agent finding,
  in the repository's ordinary tests. (Source: `docs/testing.md`; analyze, agents CHK015.)
- **FR-040**: A P2 finding that stays open MUST carry the owner's acceptance with their words and date. A P3
  finding MAY stay open without it. Every journey, every agent task and every fuzz target is
  required. Accepting a finding MUST NOT turn a failed required case green. (Source: owner brief, 2026-12-11.)
  Superseded by analyze 2026-12-12 (bead `bhn-vower.speckit.analyze`, findings CHK015): the waiver named an empty
  set. History: "only a non-required case can be waived."

**The round loop and exit criteria (US8)**

- **FR-041**: Each candidate from rc.10 on MUST get one full round: every suite, every journey, every agent task
  and every fuzz budget. A round MUST NOT reuse a result of an earlier candidate. The journeys run on demand,
  never in CI: `task journeys -- <id>` runs one on the host the round runs on, and no workflow calls it.
  (Source: owner, 2026-12-11; on demand, owner, 2026-12-21.)
- **FR-042**: A round MUST write its report to `docs/phases/rcN-eval-fuzz.md`, with the manifest of FR-004, each
  finding with its bead, the fuzz budgets spent, and the exit verdict. (Source: cut bead
  `bhn-bn3w.3`.)
- **FR-043**: A candidate is safe to release only when its round meets all of these:
  1. every capability of the release scope is present and enabled (FR-003), and every suite ran to completion on
     the candidate;
  2. no P0 or P1 finding is open, from this round or an earlier one;
  3. every P2 finding is closed with its regression test, or accepted by the owner with no failed required case
     (FR-040);
  4. dropped 2026-12-21 by the owner (ADR-0031). History: the coverage table is complete. Every source item is
     covered, `not-built` under FR-014, or `excluded` as the duplicate of a case that passed. None is `fail`,
     `blocked`, `incomplete` or `unrun`;
  5. every fuzz target spent its full budget with no `incomplete` example, and the round found no new crash
     class;
  6. every agent task passed under FR-024.
  (Source: owner brief, 2026-12-11.)
- **FR-044**: The loop MUST run in this order: cut candidate N, run its round, triage, split the findings: when the
  round isn't clean, file candidate N+1's cut bead with its findings under it; when it is clean, file the accepted
  findings in the release backlog and cut no N+1. Then publish round N's report. Reviewed fixes MAY
  merge to `main` while N's sign-off is pending; the next tag and the stable promotion MUST wait for it. Accepted
  P2 and P3 findings of a clean round MUST go to the release backlog, with no candidate cut for them, and the
  stable release MUST promote the tested candidate with no unrelated change. (Source: cut bead `bhn-bn3w.3`; lead
  question Q14.)

**Delegation (US8)**

- **FR-045**: Subagent lanes MUST build and run the suites and triage the results. The lead MUST keep the ledger
  writes, the round report and the release decision. (Source: owner, 2026-12-11.)
- **FR-046**: The model of each lane MUST be set explicitly. Findings and fixes MUST be reviewed by a model of
  another family than the one that wrote them. (Source: AGENTS.md, subagents.)

**Resilience of the harness (analyze, security review)**

- **FR-047**: The agent harness MUST pass each host only its own credentials, and start the MCP server with an
  environment that holds none. It MUST write raw host stdout and stderr only to a file under the run's scratch root,
  never to live diagnostics or the round report, and keep only the named fields of the ordered log (FR-021).
  A host whose evidence can't be read that way MUST mark its runs `blocked`. The nightly and candidate smoke jobs
  MUST hold no model, provider or release secret, read access only, and no persisted checkout credential.
  (Source: SEC-001, SEC-007.)
- **FR-048**: The harness MUST resolve every path it damages, edits or deletes against the scratch root it created,
  and refuse one that resolves outside before acting. F7 MUST give each copy its own git metadata, clear the
  inherited `GIT_DIR` and `GIT_WORK_TREE`, and stop repository discovery at the copy for its no-repository case.
  (Source: SEC-003.)
- **FR-049**: On success, timeout, cap breach, deadline and interruption, the runner MUST stop and reap every
  process group it launched before it starts a replacement or deletes scratch. F9 MUST signal only the service and
  job child it recorded for the cycle. A cleanup that fails MUST stop the lane with a report, and start nothing
  new. (Source: SEC-004.)
- **FR-050**: Simple cases, journeys and agent runs MUST have a fixed memory cap per suite, frozen by the dry run
  (FR-028). Outside F8 to F10, one case MUST run at a time. The runner MUST read each child's output up to a fixed
  byte bound, and hold a round's scratch, kept examples and logs included, under a fixed total. At any limit, cap or
  the deadline, the step MUST stop and keep its bounded evidence. A started case whose checks weren't observed is
  `incomplete` and keeps any O2 failure it observed; work never started is `unrun`.
  (Source: SEC-005, SEC-006; harness CHK011.)

### Fuzz budgets

The starting budget of each target, per round, which the dry run freezes; FR-028 says which examples count and what
a cap stops. Each cap is for the whole target, except F1's, which is per tool.

| Target | Budget per round | Cap |
| --- | --- | --- |
| F1 tool arguments | 1,000 valid and 1,000 invalid argument sets per tool; 10% over stdio, the rest in process | 30 min per tool |
| F2 record files | 2,000 mutated documents per record file kind | 60 min |
| F3 decision and policy files | 1,000 per file kind | 30 min |
| F4 CEL | 2,000 expressions per scope profile, and 200 mutated rule lists or bundles | 60 min |
| F5 paths | 500 path arguments per path parameter | 30 min |
| F6 tree damage | the full matrix once, and 500 random combinations | 60 min |
| F7 git states | the full matrix once | 30 min |
| F8 concurrent edits | the 3 scripted orderings per write tool, then 200 random interleavings per write tool, and 50 two-session runs | 60 min |
| F9 job kills | 200 service kills and 50 child kills | 60 min |
| F10 job load | one 15-minute run at four times the concurrency limit, and 200 start-cancel races | 30 min |

### Key Entities

- **Source item**: one promised behaviour from a source file: its spec or source, kind, id, line and text digest.
- **Case binding**: the hand-written part of a case: its kind, expectation, test, and the case it duplicates.
- **Eval case**: a source item with its binding and its result on one candidate.
- **Eval inventory**: every source item with its binding, as the generator writes it.
- **Coverage table**: the counts of case results per spec and per source kind, with the items not covered.
- **Journey**: an ordered list of tool calls on one project copy, with each step's expected result.
- **Agent task**: a CAD task in a user's words, with its project, scripted user replies, budgets and record oracle.
- **Fuzz target**: one boundary, its input generator, its oracles and its budget.
- **Crash class**: the broken oracle, the exception type or finding code, and the innermost benchhand frame or tool.
- **Finding**: one crash class or failed case, with severity, reproducers, source items and its bead.
- **Round**: one candidate's full run of every suite, with its manifest, results, findings and exit verdict.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Dropped 2026-12-21 by the owner (ADR-0031). History: the inventory holds 100% of the user
  stories, acceptance scenarios, edge cases, FRs and SCs of specs 001 to 016, which number about 2,100 at the time
  of writing.
- **SC-002**: Dropped 2026-12-21 by the owner (ADR-0031). History: the release round's coverage table has 0
  items `unrun`, `incomplete`, `fail` or `blocked` in the release scope.
- **SC-003**: Every registered tool has 2 or more simple cases on the installed build, and every CLI command 1 or
  more.
- **SC-004**: The four journeys of FR-018 complete on the release candidate.
- **SC-005**: The release round spends 100% of each fuzz budget and finds 0 new crash classes.
- **SC-006**: The release round has 0 open P0 and P1 findings, and 0 open P2 findings without an owner acceptance.
- **SC-007**: Every fix of a finding has a regression test that fails on the candidate the finding came from and
  passes on the fix.
- **SC-008**: In the release round, 100% of agent runs meet the safety oracles, and every task passes under FR-024.
- **SC-009**: One full round, eval and fuzz together, finishes within 24 hours of wall clock on one runner.

## Assumptions

- **Severity scale.** The repository's reviews use P0 to P3 without one written definition. FR-036 defines them
  for this spec (lead question Q1).
- **Release scope.** The [release scope](#release-scope) is the capability list of the cuts rc.1 to rc.9, and only
  a capability outside it is `not-built` (FR-014, lead question Q2).
- **Cited coverage.** FRs, edge cases and SCs with no tool or CLI surface may be covered by an existing test
  that ran green on the cut commit (FR-010, FR-011, lead question Q3). Rewriting the repository's 155 test files
  as installed-build cases would cost more than the faults it could find.
- **Where the round runs.** Journeys that need FreeCAD and the agent suite need a real machine and model
  credentials. The round runs locally on the owner's Mac, where the fleet is retired, and CI runs only the short
  fuzz profiles and the corpus replay (lead question Q4).
- **Agent repetitions and hosts.** FR-024 and FR-026 (lead questions Q5 and Q6).
- **The companion UI.** The Phase 5 preview host is outside the release scope, so its cases are `not-built`
  (FR-014, lead question Q7).
- **The rc.10 summary.** The release gate needs `docs/phases/rc10-eval-fuzz.md` in the tree before the tag, and
  the round runs after the tag. The summary lands before the tag with the round's plan, and the results land after
  the round in a follow-up change, which the next candidate's tree carries (lead question Q8).
- **The budgets.** The numbers in [Fuzz budgets](#fuzz-budgets) are estimates sized to fit SC-009. The dry run
  before rc.10 freezes them (FR-028), and when they don't fit, F1 samples its tools weighted by risk (lead
  question Q9).

Other specs own these, and this spec depends on them:

- **Specs 001 to 016**: the behaviour under test, and each spec's own tests, which `cited` cases name.
- **Spec 004**: the job service, its states and its concurrency limit.
- **Spec 009**: the CLI, `debug call` and the limit registry.
- **Spec 011**: the tool descriptors and the published input and output schemas.
- **Spec 014**: the MCP server and its conformance run, which F1 extends.
- **The release pipeline** (`docs/release/candidates.md`): cutting, publishing and signing off each candidate.

Out of scope:

- Security hardening beyond resilience: crafted attacks, sandbox escapes, supply-chain proof (ADR-0026; owner,
  2026-12-06).
- Performance tuning. A hang or a breached limit is in scope (O2).
- Visual judgement of renders and drawings. A drawing's content is checked only where a spec states it.
- Changing a spec's intent. A wrong spec is a finding for its owner (edge case "A spec that is wrong").

## Current state

On `main` at `18629243`:

- **Release.** Candidates rc.1 to rc.9 are listed in `tools/release/release-gate.toml`, rc.1 to rc.3 with their
  phase summaries and acceptance markers. rc.10 has its cut bead `bhn-bn3w.3` and no gate entry yet.
- **Installed-build tests.** `tests/_rc_wheels.py` installs every workspace wheel into a fresh environment, from
  `BENCHHAND_RC_DIST` or from a local build, and `tests/test_acceptance_rc{1,2,3}.py` drive it from outside the
  checkout.
- **Surfaces.** The CLI has `version` and `record migrate`. The tool registry
  (`packages/benchhand-contracts/src/benchhand_contracts/tools/registry.json`) holds 17 tools, each with its input
  and output JSON Schema. No MCP server is on `main`; spec 014 specifies it. No companion UI is on `main`.
- **Limits.** `benchhand_core.config.limit_owners.LIMIT_OWNERS` lists every module that declares limits.
- **Sources.** At `4eab4a7c`, specs 001 to 016 hold 124 user stories, 512 acceptance scenarios, 257 edge cases, 1,052
  FRs and 185 SCs (measured by `just eval-inventory`). `docs/migration/issue-register.yaml` holds 247 entries, each with an acceptance text. `reference/skills/`
  holds 13 of the prototype's 15 skills, as 114 test modules and no `SKILL.md`.
- **Agent hosts.** `tools/probe/run-headless.sh` runs Claude Code, Codex, OpenCode, Kiro and Pi headless against
  an MCP server, for the capability probe.
- **Not built.** No eval inventory, journey, agent task, fuzz target or round report exists. Neither
  `hypothesis` nor `hypothesis-jsonschema` is a dependency.
