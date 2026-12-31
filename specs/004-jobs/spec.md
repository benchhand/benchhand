<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Feature Specification: Jobs

**Feature Branch**: `specs/004-jobs`

**Created**: 2026-11-28

**Status**: Draft

**Owner's spec list**: item 19, "Jobs"

**Capabilities**: `job-service` (built; this spec changes it) and `job-journal` (planned)

**Input**: User description: "Jobs: in-memory job state with a journal in the state database, idempotency keys on `jobs.start`, `interrupted` after a restart, checkpoints of long jobs, and removal of stale staging folders. Spec 003 owns the state database file and its common rules; this spec owns the `jobs` table and the job lifecycle."

## Current state

The job service is built and merged on `main` (`packages/benchhand-core/src/benchhand_core/jobs/`, catalogue `job-service`, phase 1). This spec keeps what it does and replaces where it keeps its records.

What exists:

- **Running a job.** `JobService.start` takes a kind, a command, a working folder, extra environment and an optional result path. It runs the command under a supervisor in a process group of its own. An anchor process holds the group, so a signal to the group can't reach another process. The group is killed when the command ends, when the owner ends (however abruptly) and after the grace period of a cancel. Each job gets `BENCHHAND_JOB_ID` and `BENCHHAND_JOB_RESULT` in its environment.
- **Asking.** `status`, `list_jobs`, `result`, `report_progress`, `cancel`, `reap` and `close` exist. Status is `queued`, `running`, `succeeded`, `failed` or `cancelled`. Progress is a fraction and a message, as in a provider `$/progress` notification. `cancel` sends TERM to the group, waits the grace period, then sends KILL. Closing the service ends every running job (jobs end with the session).
- **Identity.** A process is named by its pid and a start identity (boot id and start time on Linux, `ps lstart` elsewhere). A recorded pid is never signalled, because it may have been reused. Only a supervisor that the service started and still holds can be signalled. The service judges a leftover record as `owned`, `orphaned`, `stale` or `unverifiable`.
- **Records.** Each job has a JSON file `<project>/.benchhand/runs/<jobId>.json` that holds a `JobRecord`, plus a `.log` and a `.result` file beside it, under a lock file. On construction the service removes the records of jobs whose processes are gone, leaves those whose owner runs, and reports what it can't judge.
- **Contract.** `contracts/jobs/job.tsp` defines `JobRecord` (the run record) and `JobHandle` (what the agent sees), with the generated models and schema. It has no idempotency key, no inputs digest and no `interrupted` status.
- **Tests.** Three test files (about 40 tests) cover the process group, the lifecycle and the recovery of records: `test_job_process.py`, `test_job_service.py` and `test_job_recovery.py`.
- **Platform.** POSIX only. Windows raises `Unsupported`.

What does not exist: the state database, the `jobs` table, idempotency keys, the `interrupted` answer, checkpoints, the collection of stale staging folders, the `jobs.*` MCP tools and a `jobs.cancel` tool.

## Clarifications

### Session 2026-11-28

- Q: Does `jobs.cancel` exist as an MCP tool next to `jobs.start`, `jobs.status` and `jobs.result`? → A: Yes, and this spec specifies it (FR-047). Spec 011 describes it as a descriptor.
- Q: After a restart, where is a finished job's result kept and fetched? → A: It stays the file the job wrote, and the journal holds its path. When the file is gone, the answer names the re-run call (FR-032).
- Q: What does a key do when its job ended `failed`, `cancelled` or `interrupted`? → A: The same key with the same inputs starts a fresh run. Only a running or succeeded job replays (FR-021, FR-028).
- Q: Is the checkpoint interface built in this spec, with the `facts` table coming later? → A: Yes. This spec specifies and tests checkpoints against a stand-in store, and the fact cache stores them in Phase 4 (FR-039 to FR-042).
- Q: What changed under ADR-0026 (2026-12-06)? → A: The staging removal runs under spec 003's project lock and uses `shutil.rmtree` (FR-052). The finalised result is read as a regular file up to the fixed 8 MiB cap (FR-051, FR-055). Job files use default modes, and the host no longer replaces secret values in logs or results (FR-053 removed). The job fence keeps its place (FR-014).
- Q: Who removes stale staging folders, and how are they named? → A: The job service removes them when it starts, except folders marked complete, which spec 003 removes after a seal (owner alignment with spec 003, 2026-11-28). The version store names its staging folders by job id (FR-033, FR-038).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A job leaves a journal entry, and no per-job files (Priority: P1)

A person runs a long build or sweep through the agent. While the server runs, the job's live state is held in memory. Each job also leaves one entry in the `jobs` table of the state database: when it started, which arguments it ran with, and how it ended. No JSON file is written for the job.

**Why this priority**: Every other story reads the journal. This also removes the per-job JSON store, which ADR-0023 replaces.

**Independent Test**: Start a job that succeeds and one that fails. Check that the journal holds one entry for each, with start, finish, outcome and arguments, and that the project's run folder holds no job record files.

**Acceptance Scenarios**:

1. **Given** a running server, **When** a job starts, **Then** the journal has an entry for it before `start` returns, with its kind, arguments, arguments digest, owner identity and start time.
2. **Given** a running job, **When** it exits 0, **Then** its entry records the finish, the exit code and the result location, and `status` answers `succeeded`.
3. **Given** a running job, **When** it exits non-zero, **Then** its entry records the failure and the error text, and `status` answers `failed`.
4. **Given** the state database file is deleted while jobs run, **When** a job is started, asked about or cancelled, **Then** the call still works from memory, and only replay and restart answers are lost.

---

### User Story 2 - A restart tells the agent what was interrupted (Priority: P1)

The server ends while a job runs, for example when the harness session ends or the process is killed. After the next start, the agent asks `jobs.status` for that job. It learns the job was interrupted and gets the exact call that re-runs it.

**Why this priority**: A client that comes back after a restart otherwise sees "unknown job", and can't tell a lost job from a typo. ADR-0023 decides this answer.

**Independent Test**: Start a long job, kill the server process outright, start a new service on the same project and ask for the job.

**Acceptance Scenarios**:

1. **Given** a journal entry that has a start and no finish or failure, and whose owner process is gone, **When** `status` is asked after a restart, **Then** it answers `interrupted` with the re-run call as its next action.
2. **Given** that answer, **When** the agent makes the re-run call, **Then** the job starts again with the same kind and arguments.
3. **Given** two servers on the same project, **When** the second asks about a job the first still runs, **Then** it does not answer `interrupted`.
4. **Given** the owner's pid was reused by another process, **When** the entry is judged, **Then** the service treats the owner as gone, and signals nothing.

---

### User Story 3 - A repeated start replays instead of running twice (Priority: P1)

The agent calls `jobs.start` with an idempotency key. The call is dropped, or the agent retries after a restart. The same key with the same inputs gives back the job that already ran. The same key with different inputs is refused.

**Why this priority**: A build killed with its caller loses its work, and a retry can't tell a replay from a new build (IR-211). This is the only protection against a duplicate build.

**Independent Test**: Start a job with a key twice, and count the processes. Then start with the same key and changed inputs, and read the refusal.

**Acceptance Scenarios**:

1. **Given** a job started with a key that runs or succeeded, **When** `start` is called again with the same key and the same inputs, **Then** it returns the existing job's handle and starts no second process.
2. **Given** that key, **When** `start` is called with the same key and different inputs, **Then** the result is `refused`, with a reason that names the key and a `next_actions` entry.
3. **Given** two concurrent starts with the same key and inputs, **When** both run, **Then** exactly one process starts.
4. **Given** a start whose program can't be launched, **When** it fails, **Then** the key is still free for a later start.
5. **Given** a key whose job ended `failed`, `cancelled` or `interrupted`, **When** `start` is called with the same key and inputs, **Then** a fresh run starts under that key.

---

### User Story 4 - A dropped call or a disconnect does not lose the job (Priority: P2)

The agent's tool call times out or the client disconnects while the server still runs. The job keeps running. A new connection fetches its status and result by job id.

**Why this priority**: The owner decided this on 2026-11-27 (edit-loop Q2). Most of it is built, because jobs already live in the server process. This story pins it with tests.

**Independent Test**: Start a job, drop the call, ask `status`, then disconnect the client, reconnect and fetch the result.

**Acceptance Scenarios**:

1. **Given** a job started by a call that was dropped, **When** `status` is asked by id, **Then** the job is reported.
2. **Given** a job that succeeded while no client was connected, **When** a new connection asks for the result, **Then** it gets the result.
3. **Given** the server ends, **When** the session closes, **Then** no job process survives.
4. **Given** a running job, **When** `jobs.cancel` is called by its id, **Then** the job ends with status `cancelled`, and a second call returns the same status.

---

### User Story 5 - A killed build leaves no staging folder behind (Priority: P2)

A build that stages its version in a folder dies with the server. On the next start, the service finds the folder, sees that it is not marked complete and that its job has ended, and removes it. The folder then can't block the store's garbage collection. A completed staged build stays: spec 003's `version.seal` snapshots it later, and spec 003 removes it after the seal.

**Why this priority**: In the prototype, a leftover `.partial-PID` folder stays for good and blocks garbage collection until someone deletes it by hand (IR-202).

**Independent Test**: Start a staging build, kill it mid-run, start the service and check the folder is gone and the latest sealed version is unchanged. Keep a second staging folder whose job still runs, and a third that is marked complete although its job ended. Check that both stay.

**Acceptance Scenarios**:

1. **Given** a staging folder that is not marked complete and whose job's process is gone, **When** the service starts, **Then** the folder is removed.
2. **Given** a staging folder whose job still runs, **When** the service starts, **Then** the folder stays.
3. **Given** a folder that the service can't judge, **When** it starts, **Then** the folder stays and the start report names it.
4. **Given** the removal, **When** it ends, **Then** every sealed version is unchanged.
5. **Given** a staging folder that is marked complete and whose job has ended, **When** the service starts, **Then** the folder stays for spec 003 to snapshot and remove.

---

### User Story 6 - A long job resumes from its checkpoints (Priority: P3)

A sweep or a solver run records each finished pair, sample or case. After an interruption, the same call re-runs and skips what was done.

**Why this priority**: It makes a re-run cheap, but nothing else depends on it. The job tools of Phase 4 are the first users, so only the interface is needed now.

**Independent Test**: Run a job over ten units, interrupt it after six, re-run with the same inputs and count the units that run again.

**Acceptance Scenarios**:

1. **Given** a job that recorded six of ten units before it was interrupted, **When** the same inputs run again, **Then** only the four missing units run, and the result reports six resumed.
2. **Given** recorded units, **When** the inputs or the producing code differ, **Then** none of them is reused.
3. **Given** the checkpoints are deleted, **When** the job runs again, **Then** every unit runs and the result is the same.

---

### Edge Cases

- The state database is missing, torn or read-only at start. The service runs from memory and reports that the journal is unavailable. A database that another server holds locked past the writer wait at start is a transient failure (FR-007). The journal stays on, and the start report names the start-time work it skipped. The next start runs that work.
- A journal write fails when a job ends. The job's real outcome stays in memory and the service retries the write, as the built service does.
- A keyed start arrives while the journal is unavailable. The service refuses it, because it can't promise there is no duplicate.
- An entry was written by a server on another host (the database sits on a synced or shared folder). The service can't judge it and says so. It answers `unverifiable`, not `interrupted`.
- The server is killed during a start. Before the commit, nothing is journaled and nothing was spawned, so the job is unknown. After the commit and before the spawn, the entry is `queued` with no process, a gone owner and a free fence, so it answers `interrupted` (FR-050). After the spawn, the worker holds the job's fence until its whole group has exited, so no other service judges the job or starts a replacement while any of it runs (FR-014).
- A key is sent again after its entry was pruned for age. It starts a new job.
- Leftover per-job files from a build before this change are in the run folder. The service never reads, judges or deletes them. The start report names the folder once, with the action to delete it (lead decision 004-Q1).
- Many jobs are journaled over weeks. The journal has a size limit.
- A checkpoint exists for inputs that differ from the new run's. The run ignores it.
- A staging folder's name matches the pattern but belongs to a process that the service can't identify. It stays, and the start report names it with a safe action.

## Requirements *(mandatory)*

### Functional Requirements

**The journal and live state**

- **FR-001**: The job service MUST keep each live job's state in memory while the server runs, and MUST end every job when the session ends (ADR-0004, ADR-0023 §7, edit-loop Q2).
- **FR-002**: The service MUST NOT write a per-job JSON record file. The journal replaces `.benchhand/runs/<jobId>.json` (ADR-0023 §7, bead bhn-5qa).
- **FR-003**: The service MUST journal every job in the `jobs` table of the state database: its start, its finish or failure, its arguments, their digest and its idempotency key (ADR-0023 §5, owner decision 2026-11-27).
- **FR-004**: A job's journal entry MUST exist before `start` returns, so that a server killed right after `start` still leaves the entry (ADR-0023 §7).
- **FR-005**: The journal MUST hold the job's owner identity (process id, start identity and host), so that a later start can judge whether the owner is gone (ADR-0004, built identity rules).
- **FR-006**: A job's log MUST stay a file under `.benchhand/logs/`, and the journal MUST hold only its path (ADR-0023 §6 and §7).
- **FR-007**: The journal MUST NOT be needed to run a job. When the state database is missing, torn or read-only, or can't be opened, the service MUST still start, run, ask about, cancel and end jobs from memory, and MUST report that the journal is unavailable (Constitution VI, ADR-0023 §5). Three cases differ:
  - A durable failure (a folder that can't be created, a read-only or torn file, a schema mismatch) turns the journal off for the session.
  - A transient failure (the writer busy or locked past its wait, one failed write) MUST keep the journal on and queue the write of a job that already exists, such as its outcome, for the next call. A lock counts as contention (critique C5). A start that meets it, keyed or not, has no job yet, so nothing is queued for it: it spawns nothing, registers nothing and answers `jobs.journal_busy` with the same call as its next action, because a job whose row the journal never took would lose its record at a restart (bhn-ewpkx).
  - An admission refusal (`jobs.too_many_running`, FR-055) refuses one start and leaves the journal's state as it was.
- **FR-008**: When a journal write fails at a job's end, the service MUST keep the job's outcome in memory and MUST report that real outcome to callers. It MUST write the outcome again on the next call (built behaviour, `test_a_failed_final_write_is_retried_with_the_same_outcome`).
- **FR-009**: The journal MUST NOT grow without bound. Finished entries MUST be pruned by an age limit, default 30 days (registry entry `jobs.journal_retention_days`; ceiling 480) (assumption A-4).
- **FR-010**: This spec MUST own the shape and the lifecycle rules of the `jobs` table. Spec 003 owns the database file, its location override, its write-ahead mode, its schema versioning and its keep-and-move-aside rule for a corrupt file (spec 003 FR-040, FR-041). The `jobs` table is kept, because losing it loses job handles, retry inputs and idempotency claims: a schema change never drops it, a changed `jobs` table leaves the file in place, and a reset that moves aside a file holding jobs reports them once as `jobs.journal_reset`, with the kept copy's name, and one whose jobs couldn't be checked, because the file's schema or its `jobs` table couldn't be read, reports that instead (spec 003 FR-041). Only storage resets the file; the service never deletes or recreates it. The service MUST use the database through what spec 003 provides (the owner's boundary for this spec).

**Interrupted jobs**

- **FR-011**: A job whose entry has a start and no finish or failure, and whose owner process is gone, MUST answer `interrupted` from `jobs.status`, once the service holds the job's fence (FR-014; ADR-0023 §7).
- **FR-012**: An `interrupted` answer MUST carry the exact re-run call as its next action: the tool, the kind and the arguments, and the idempotency key if the job had one (ADR-0023 §7, envelope `next_actions`).
- **FR-013**: A job whose owner still runs, including another live server on the same project, MUST NOT answer `interrupted` (built behaviour, `test_a_second_service_of_the_project_leaves_the_first_ones_jobs`).
- **FR-014**: The owner MUST be judged by process id and start identity together. A reused process id MUST count as a gone owner (built identity rules, `contracts/jobs/job.tsp`). That judgement is the fast path for what an answer shows, and it never authorises a transfer. Each job has a fence, always an `fcntl.flock` on `.benchhand/jobs/<jobId>.fence`, a folder this spec owns. It is separate from spec 003's project lock (spec 003 FR-069). The worker holds it (FR-050). The worker is benchhand's job runner, which stays outside the job's process group P and outlives it: it releases the fence only once `os.killpg(P, 0)` raises `ProcessLookupError`, so the lock is free only when P is empty (FR-050 step 4). **Named limit**: a descendant that deliberately leaves P (`setsid`) isn't tracked; job and provider code are trusted under the constitution's single-user model. When the runner itself is killed with SIGKILL, the fence frees while members of P may remain, and a replacement may overlap them; spec 003's conflicting-write handling then decides the outcome (lead decision LD3). A service MUST take the fence exclusive, without waiting, before it writes `interrupted`, moves the key's claim off the row or starts a replacement. The fence serves the job lifecycle and the idempotency claim only: the staging removal of FR-052 takes the project lock and not this fence. While the fence is held, the row keeps its status, whatever the owner's identity says, and a keyed start replays it as `pending`.
- **FR-015**: The service MUST NOT signal any process whose id it read from the journal. It MAY signal only a supervisor that it started and still holds (built rule, `identity.py`).
- **FR-016**: An entry written on another host MUST answer as unverifiable, not `interrupted`, and MUST stay as written (built behaviour). Taking its fence doesn't change that: a lock on a synced or shared folder proves nothing about a process on another host, so it never authorises a transfer.
- **FR-017**: An id that is in neither memory nor the journal MUST give an unknown-job answer. It MUST NOT give a crash (Constitution V).
- **FR-018**: `interrupted` MUST be a final status. Once an entry is judged `interrupted`, the journal MUST hold that status, so that every later answer agrees.

**Idempotency keys**

- **FR-019**: `jobs.start` MUST accept an optional idempotency key in a field named `idempotency_key`, which binds the job's inputs: its kind and its arguments (edit-loop gain 5 item 3, IR-211, bead bhn-55v; the name matches specs 003 and 011).
- **FR-020**: The service MUST compute a digest of those inputs and MUST store it with the key. The digest MUST be the sha256 of the kind and the arguments in RFC 8785 (JCS) canonical JSON, computed by the digest function of spec 011 (`benchhand_core.middleware.digest`). The journal's digest and the audit's arguments digest of the same call then agree (ADR-0023 §5; ADR-0020, "The JCS digest"; spec 011 FR-049 and plan M5). The evidence service's `fingerprints.digest` (once `canonical_sha`, merged by bhn-aebo) is sorted-key JSON, a different rule, and doesn't apply here.
- **FR-021**: A start with a key whose job runs or succeeded, and the same inputs digest, MUST return the existing job's handle and MUST NOT start a second process (ADR-0023 §7, IR-211 acceptance).
- **FR-022**: A start with a key that exists and a different inputs digest MUST return `refused` with a reason that names the key, and at least one `next_actions` entry (edit-loop gain 5 contract, `docs/contract/envelope.md`).
- **FR-023**: The journal MUST enforce that a key is unique, so that two concurrent starts with the same key start one job (ADR-0023 §5, UNIQUE constraint).
- **FR-024**: A start whose transaction fails before the commit MUST leave no journal entry and MUST leave the key's claim where it was before the start: unclaimed when no row held it, or on the old entry of a fresh run under FR-028. A program that fails to launch after the commit MUST leave its entry `failed` with `jobs.launch_failed`, written in its own transaction (FR-050). A later start with the key and the same inputs then starts a fresh run, as for any failed job. The ported `test_a_program_that_cannot_start_leaves_no_record` changes with this rule (critique C1; lead ruling on the analyze re-check, 2026-11-28).
- **FR-025**: A keyed start MUST be refused when the journal is unavailable, with a reason that says why. Its next action MUST keep the key and point at restoring the journal or at `jobs.status` of earlier work. A start without the key MAY be offered only as a separate, named choice, because it can run the work twice (security review S6). An unkeyed start MUST still run (assumption A-5), except a `model.build` of a version, whose admission every session's reader orders builds by (bhn-0yt90).
- **FR-026**: The job contract MUST define the accepted form of an idempotency key. A key outside that form MUST be refused with a named finding that says which rule it broke (Constitution V, RULE-08). Spec 011 runs the input check.
- **FR-027**: A key that has no entry in the journal, whether it was pruned or its database was deleted, MUST start a new job. This costs a duplicate run at most, never a wrong result (ADR-0023 §5).
- **FR-028**: A start with a key whose job ended `failed`, `cancelled` or `interrupted`, and the same inputs digest, MUST start a fresh run under that key, so that the `interrupted` re-run call, which carries the key, works (assumption A-3). The journal MUST keep a key's request apart from its active claim: the old entry keeps the key it was started with and answers its final status, and only the claim moves to the fresh run. Inside one start transaction the claim moves in this order: clear the old row's claim, insert the new row as `queued` with the claim, commit. The worker is spawned only after that commit is confirmed (FR-050). A transaction that fails before its commit rolls all of it back, so the claim stays with the old entry and the old entry's kept result stays retrievable (critique C1).

**Dropped calls and reconnection**

- **FR-029**: A job MUST keep running when its starting call is dropped or its client disconnects while the server runs (ADR-0018, edit-loop gain 5 item 2 and Q2).
- **FR-030**: A new connection MUST fetch that job's status and result by job id (edit-loop gain 5 measurement).
- **FR-031**: A job MUST NOT outlive the server. When the server ends, every job's process group MUST end (ADR-0004, edit-loop Q2, built behaviour).
- **FR-032**: After a restart, a job that finished before it MUST answer its recorded final status. The journal MUST hold the path and the sha256 of the job's finalised result, which the host writes (FR-051). The digest is written once, at finalisation (FR-057), and isn't compared again on read. The service MUST return that result while the file exists and reads as a regular file within the fixed result cap. When a succeeded job's result is missing or can't be read, the next action MUST re-run the original inputs under a fresh key if the job's kind is registered as repeatable, and otherwise MUST be the recovery action that the originating tool gave at start. The service MUST record that choice in the journal entry at start: `recoveryAction`, null for a repeatable kind and otherwise the tool's action. A fresh service after a restart then answers it without the start's in-memory `JobStart` (owner decision, clarify 2026-11-28; critique C3).

**Staging folders**

- **FR-033**: On start, the service MUST remove a staging folder that is not marked complete and whose job's owner is known to be gone. The folder is `.benchhand/staging/<jobId>/`, named by job id only, and its complete mark is `build.json`, as spec 003 states them once (spec 003 FR-022, FR-058; ledger 003-M5; ADR-0023 §7, IR-202, bead bhn-l9w). No `.partial-<PID>` name exists. It MUST NOT remove a folder that is marked complete, whether or not its job ended. Spec 003 removes completed staged builds after a seal. The service start MUST NOT run spec 003's garbage collection.
- **FR-034**: It MUST judge that a job is not running by process identity, never by a bare pid (ADR-0023 §7, edit-loop gain 5 item 1).
- **FR-035**: It MUST keep the staging folder of a job that runs, every folder marked complete, and any folder it can't judge. It MUST name each kept folder that it couldn't judge in its start report, with the reason and a safe operator action: delete the folder by hand once no server runs for the project (IR-202 acceptance, built `Recovery` behaviour; critique C9).
- **FR-036**: The removal MUST touch only staging folders and MUST leave every sealed version unchanged (IR-202 acceptance). It MUST NOT read or touch `.benchhand/flow/`, which belongs to spec 001 and lies outside `staging/` (spec 001 FR-061; spec 003 FR-022).
- **FR-037**: After the removal, the store's garbage collection MUST NOT be blocked by a leftover staging folder whose owner is known to be gone. A kept folder that couldn't be judged is spec 003's to skip (bead bhn-l9w acceptance; critique C9).
- **FR-038**: The version store MUST name its staging folders by job id, and MUST mark a folder complete when its build completes. Spec 003 states how a staging folder is named and how the complete mark is written. The job service MUST cite that statement in `docs/contract/jobs.md` and add how a folder's job is told, so that the version store (the `version-snapshots` spec), spec 003 and the service use one rule (owner decision, clarify and spec 003 alignment, 2026-11-28; edit-loop gain 5 item 1; ledger 003-M5).

**Checkpoints**

- **FR-039**: A long job MUST be able to record each finished unit (a pair, a sample or a case) as a checkpoint, and a re-run of the same inputs MUST skip the recorded units. This spec MUST specify and test the checkpoint interface against a stand-in store. The fact cache stores checkpoints in `facts` in Phase 4 (ADR-0023 §5 and §7, owner decision, clarify 2026-11-28).
- **FR-040**: A checkpoint MUST be valid only for the same inputs digest and the same producing code. A mismatch MUST mean the unit runs again (ADR-0023 §5, the `facts` key rule).
- **FR-041**: A checkpoint MUST be derivable. A missing or deleted checkpoint MUST cost time and MUST NOT change the result (Constitution VI).
- **FR-042**: A re-run MUST report how many units it resumed (Constitution V).

**Contract and surface**

- **FR-043**: `contracts/jobs/` MUST gain the `interrupted` status, the `idempotency_key` field and the inputs digest, and MUST lose anything that only the per-job files needed. Each step MUST carry a version bump and a migration note (Constitution II, ADR-0017, `docs/contract/versioning.md`). The additions land first, and the removal of `JobRecord` lands with the service that stops using it (task-level review T1).
- **FR-044**: The job handle MUST show a replayed job as the same job that ran, and MUST show the key and the digest (IR-211 acceptance).
- **FR-045**: The service MUST keep every built behaviour of the job lifecycle:
  - the process group and its anchor;
  - the TERM, grace and KILL cancel;
  - progress, the result path and the environment variables;
  - reaping and closing;
  - the identity rules.

  The existing tests MUST pass, ported to the journal where they read the per-job files (Constitution VIII, Current state).
- **FR-046**: The service operations behind `jobs.start`, `jobs.status`, `jobs.result` and `jobs.cancel` MUST return everything those tools need to answer: the handle, the refusal reason and the re-run call. This spec declares the four tool descriptors in `contracts/jobs/tools.tsp`. Spec 011 (`011-tool-contract-middleware`) owns the descriptor model, the validation, policy, audit, provenance, cache and telemetry steps around each call, and the finalisation of a job's result. Spec 24 registers the tools and wires the envelopes. This spec specifies what each job tool does, and nothing about how a call is checked or recorded (lead decision; critique C8).
- **FR-047**: `jobs.cancel` MUST exist as a tool. Its service operation MUST stop a running job (TERM to its group, the grace period, then KILL), MUST answer the job's handle with status `cancelled`, and MUST leave a job that already ended with its recorded status. It MUST be refused with a reason when another live server owns the job, and MUST give an unknown-job answer for an unknown id (owner decision, clarify 2026-11-28; built `cancel`).
- **FR-048**: `jobs.start` MUST refuse any job kind whose work is a seal, freeze or release. The job contract MUST list those kinds. A seal, freeze or release starts only through its own tool's call, which passes spec 011's stage check and may then run as a job, as spec 010 FR-047 does. The refusal MUST be a `refused` result with a finding whose code is `jobs.kind_requires_own_tool`, whose message names the kind and the tool to call, and at least one `next_actions` entry that names that tool. The refusal MUST happen before any journal entry or process exists. The stage check itself stays spec 011's (lead decision on spec 011's plan, M4, 2026-11-28; ADR-0018; spec 011 FR-023).
- **FR-049**: `jobs.result` MUST return a finished job's kept result exactly as spec 011's chain finalised it, with the provenance stamp, the audit entry and the output validation already applied, nested in a `JobResult` payload beside the job's handle (lead decision 004-Q4). The chain MUST NOT run again on the kept result, which is never changed, restamped or revalidated. The `jobs.result` call itself passes the chain like any call, with its own audit entry and stamp (spec 011 A4). A `succeeded`, `failed` or `cancelled` job has a kept result, a failed worker with no output included. The one exception is a finalised result over the fixed 8 MiB result cap: it isn't kept, the journal records its `resultSha256` with a null `resultPath`, and `jobs.result` answers `jobs.result_too_large` for it, before and after a restart (FR-055). A `queued`, `running` or `interrupted` job has none, and `jobs.result` refuses it with `jobs.not_finalised` (critique C4). The result file that the journal points to (FR-032) holds the kept result (lead decision on spec 011's plan, M6, 2026-11-28; spec 011 FR-023).
- **FR-050**: A start MUST spawn its worker only after its row is committed and confirmed (lead ruling on the analyze re-check, 2026-11-28; critique C2). In order:
  1. One `BEGIN IMMEDIATE` transaction: clear an old row's claim (FR-028), insert the new row as `queued` with the claim and no process, commit.
  2. Reread the row in a new read. A row with this job id, `queued` and this service as owner, confirms the commit.
  3. Take the job's fence (FR-014) exclusive without waiting, creating `.benchhand/jobs/<jobId>.fence` with default modes. A fence it can't take means another service judged the row; the start spawns nothing and answers `jobs.start_undetermined`.
  4. Spawn the worker, benchhand's job runner, with the fence's file descriptor inherited on purpose, opened without `O_CLOEXEC`. The runner holds the fence and stays outside the job's process group. It spawns the job's first process with `start_new_session=True` (or `process_group=0`), so that process leads a new group P, and the job's code doesn't inherit the fence descriptor. On Linux the runner sets `PR_SET_CHILD_SUBREAPER`, so orphaned descendants are reparented to it and reaped. On every exit path (the code exits, a cancel, the owner's end, an error in the runner), it sends `os.killpg(P, SIGTERM)`, then `os.killpg(P, SIGKILL)` after the grace period, reaps its own children with `waitpid`, and waits until `os.killpg(P, 0)` raises `ProcessLookupError`. Only then does it release the fence and exit (lead decision LD3). Then the service records `running` and the process identity in a transaction of its own. When that write fails, the job runs, and the write is queued for the next call as FR-008 does.

  A failure before step 2 confirms the row spawns nothing, so no worker can outlive a rolled-back claim:
  - A transaction that fails before its commit rolls back, and the start answers an error (FR-024).
  - A commit that raised, or a reread that failed, leaves the outcome undetermined. The start MUST answer an error with the finding `jobs.start_undetermined` and a next action that retries the same call, the key included. The service keeps the job id as an unconfirmed start.
  - The owning service resolves an unconfirmed start on a retry of the same call and at its next journal access. A confirmed `queued` row that it owns is spawned once, through steps 3 and 4. With no row, the start is dropped, and a retry starts fresh.
  - Another service that finds the `queued` or `running` row replays it as `pending` and spawns nothing until it holds the row's fence (FR-014). Holding the fence, with the owner gone, it makes the row `interrupted` (FR-011), and the key starts a fresh run.

  The fence file stays until its row is pruned, and is deleted with the row's other files. It is never deleted while its row is unfinished, so two services can't lock two files of one name.

  A spawn that fails after a confirmed commit MUST mark the row `failed` with the error code `jobs.launch_failed`, in its own transaction, and the start answers that finding (FR-024).
- **FR-051**: The finalised result MUST live at `.benchhand/logs/jobs/<jobId>.result.json`, a path the host
  fixes, written with `write_atomic`. The caller doesn't choose it. `jobs.result` MUST read it as a regular
  file inside that folder, up to the fixed result cap, and MUST NOT compare its sha256 with the journal's. A
  file that is missing, isn't a regular file or can't be read MUST give the recovery action of FR-032. A file
  over the cap MUST give `jobs.result_too_large` (FR-055). The journal's `resultSha256` is kept as written at
  finalisation, and FR-049's rule that a kept result is never finalised again holds (ADR-0026, decision 3).
- **FR-052**: The staging removal of FR-033 to FR-035 MUST run under the project lock (spec 003 FR-069), touch
  only the store's staging folders, and remove a folder with `shutil.rmtree`, which doesn't follow links. It
  removes only a folder whose job's owner it judged gone by process id and start identity (FR-014, FR-034),
  which alone authorises the removal, and checks again, under the lock, that the
  folder holds no `build.json`. A folder it can't judge stays, and the start report names it (FR-035). The
  build writer creates `.benchhand/staging/<jobId>/` once and writes `build.json` last, by atomic rename,
  under the same lock (spec 003 FR-022, FR-061). The complete mark says the build is ready; spec 003 still
  verifies its bytes before a seal (security review S2; ADR-0026).
- **FR-053**: Removed (ADR-0026; owner, item 66 via item 62). Job logs and result files carry what the
  provider wrote. The host doesn't scan for secrets or replace values in logs, progress, error text or results.
  The job log (`<jobId>.log`) records the worker's output text as written, up to the log bound of FR-055. Past
  the bound the log ends with one fixed line, `benchhand: log truncated at <N> bytes`, and nothing more. The
  output file and the finalised result file are user data: raw files with default modes, not written through
  spec 003's log writer.
  - Superseded by security cut (owner item 62). History: FR-053 recorded counts for the worker's output, such
    as lines and bytes, never its text. It replaced every resolved secret value in the log, the output and the
    result, and wrote the three files through spec 003's log writer (its FR-065) at mode 0600 in 0700 folders.
- **FR-054**: `jobs.start` MUST run only kinds that host code registered in `JobKinds`, never a command line (lead decision 004-Q3). A registration MUST name a generated argument contract, which the arguments pass before anything is journaled or spawned, and the executables the kind may run. A kind's command MUST run as an argument vector without a shell, in a working folder inside the project root, with an environment built from an allowlist plus `BENCHHAND_JOB_ID` and `BENCHHAND_JOB_RESULT`. A command naming an executable outside its registration MUST be refused with `jobs.executable_not_approved` (security review S4). A kind whose factory returns a `JobWork` MUST instead name the provider ids it may send requests to. A `JobWork` names its provider id, and one outside the registration MUST be refused with `jobs.provider_not_approved` before anything is journaled. Which providers the host may start at all stays spec 010's rule (its FR-001, FR-002); this service never starts a provider.
- **FR-055**: The service MUST bound the running jobs per service, the journal's kept rows beside the age
  limit, a log's size, and how long a start waits on and holds the database writer, as `JobSettings` fields
  with defaults. Each over-limit case MUST have the named outcome of the data model's finding table. A result
  file over the fixed 8 MiB cap MUST be refused before it is read, with the named outcome. A start's argument
  size is the chain's bound (011 FR-069). Three rules hold within a session:
  - The row and age limits apply at start and again after each final write, so a long session stays bounded.
  - A worker output over the fixed 8 MiB cap isn't read. A job that would have succeeded ends `failed`, with
    an error naming the limit, and every such job is finalised with no output. A finalised result over the
    cap isn't kept, and `jobs.result` names it durably (FR-049).
  - `writer_hold_ms` bounds the start transaction of FR-050 step 1, which holds no spawn. A transaction that
    hasn't committed within it rolls back, and any start, keyed or not, spawns nothing and answers `jobs.journal_busy`.

  The 8 MiB result cap is a constant (ADR-0026, cut 8). `jobs.writer_wait_ms` and
  `jobs.writer_hold_ms` stay settings, because they bound waits (ADR-0024; security review S5).
- **FR-056**: The service MUST run each job's work through a `JobWork` protocol, so that spec 010's provider-request work shares the one job lifecycle (lead decision 004-Q2). During a session, the work's `exited()` decides that it is done. Several jobs MAY share one resident provider's process identity, and that identity is judged only after a restart (ledger 010-M1).
- **FR-057**: Each start MUST carry a `ResultFinaliser` with one method, `finalise(finished: FinishedJob) -> bytes`. `FinishedJob` holds the job id, the tool, the validated call arguments, the final status (`succeeded`, `failed` or `cancelled`) and the worker's output or none. The service MUST call it once when it reaps a job, MUST NOT call it for an `interrupted` job, and MUST keep the returned bytes, which are RFC 8785 canonical JSON, as the kept result with their sha256 as `resultSha256` (spec 011 FR-062, A1 to A3).
- **FR-058**: A serialised `JobHandle` MUST have a largest size. Every string, timestamp and number in it MUST carry a bound in the contract: timestamps UTC with `Z` and at most three fractional digits, `logPath` and `resultPath` at most 512 characters with no control characters, `error` and `progress.message` at most 500 characters, and `exitCode` within -255 to 255, both ends included. A `JobWork` that isn't a POSIX process reports 0 for success and 1 for failure. This spec defines the budget, `JOB_HANDLE_MAX_BYTES` in `benchhand_core.jobs.limits`, at 11,264 bytes (11 KiB, spec 011's estimate). A contract test MUST build the largest valid handle and show its RFC 8785 size is at most that budget. Spec 011's cut imports the constant from here (spec 011 FR-063, A8). The size proof covers the handle only. `JobJournalEntry` shares the bounded scalars, but no budget covers it. The budget has no entry in spec 009's limit registry, because it is a wire budget that the contract's field bounds fix, not a retired work cap. Spec 011's cut reserves it inside spec 008's bound (ADR-0024, decision 6).
- **FR-059**: The kept result's bytes MUST survive a server restart, and repeated `jobs.result` lookups of one job MUST return them unchanged (spec 011 A5).

### Key Entities

- **Job**: A command that runs under a supervisor in a process group, with a kind, arguments, a status, progress and a result. It lives in memory and ends with the session.
- **Journal entry**: One row of the `jobs` table for a job. It holds the start, the finish or failure, the arguments, the inputs digest, the idempotency key, the owner identity and the log path. It is kept, not rebuilt: a schema change never drops the `jobs` table (spec 003 FR-040).
- **Idempotency key**: A caller-chosen string, sent in the `idempotency_key` field, that binds a start to its inputs. At most one journal entry holds a key.
- **Inputs digest**: The sha256 of a job's kind and arguments in RFC 8785 canonical JSON. It decides whether a repeated key is a replay or a conflict.
- **Interrupted job**: A job whose entry started and never finished, and whose owner is gone. Its status is final.
- **Re-run call**: The tool name and arguments that start an interrupted job again, taken from its entry.
- **Staging folder**: A folder named by job id, in which a build assembles a version before it is sealed. It is marked complete by `build.json`, as spec 003 states. The job service removes one that is not marked complete and whose job's owner is known to be gone. Spec 003 removes a completed one after a seal.
- **Finished job**: What the service passes to the result finaliser when it reaps a job: the job id, the tool, the validated call arguments, the final status and the worker's output or none.
- **Kept result**: The bytes the finaliser returned, in a host-owned file whose sha256 the journal holds.
- **Checkpoint**: A record that one unit of a long job finished, valid for one inputs digest and one code digest.
- **Owner identity**: A process id with its start identity, and the host. It tells whether the server that started a job still runs.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: After any number of jobs, the project's run folder holds zero per-job record files written by this service. Every job started while the journal was available has exactly one journal entry until its entry is pruned (critique C6).
- **SC-002**: Starting the same keyed job twice with the same inputs starts exactly one process, in 100% of runs, including 20 concurrent starts of one key.
- **SC-003**: A repeat of a key with changed inputs is refused with a reason that names the key and at least one next action in 100% of runs, and starts no process.
- **SC-004**: After the server process is killed outright, the first `status` question about each job that was running answers `interrupted` with a re-run call that, when made, starts a job with the same kind and arguments.
- **SC-005**: A job that a second live server still runs is never reported `interrupted`, in 100% of runs, and no process is signalled from a journal id.
- **SC-006**: After a build is killed mid-run, the next service start leaves zero staging folders that are not marked complete and whose job's owner is known to be gone. It keeps the staging folder of a running job, every folder marked complete and every folder it couldn't judge, and leaves every sealed version byte for byte unchanged (critique C9).
- **SC-007**: Deleting the state database while the server runs doesn't fail any unkeyed start within the admission limits of FR-055, or any status, result or cancel call. A start over an admission limit is refused with its limit's finding, as it would be with the journal on. A keyed start, and an unkeyed `model.build` of a version, is refused with `jobs.journal_unavailable` while the journal is unavailable. After the database is rebuilt, an earlier key starts a new job (critique C6).
- **SC-008**: A job that resumes from checkpoints runs only the units that are missing, and a resumed run's result matches a run from scratch for the same inputs.
- **SC-009**: A fresh service answers `job_status` for a job it didn't start from the journal, and the call reads only that job's row: it runs one statement on the jobs table, that row by its primary key, and the same statements over a small journal and a large one.
  *Amended 2026-12-20 (bhn-i4rs0).* The earlier text bounded the p95 of 1,000 `job_status` calls over a journal of 10,000 rows at 200 ms on the CI runner. No wall-clock duration is asserted: the work the call does is counted instead.
  History, superseded by bhn-mol-zg6.8: "A `status` call for a journaled job answers in under 200 ms with 10,000 entries in the journal."
- **SC-010**: Every test of the job service that passes on `main` before this change passes after it, or is replaced by a test of the same behaviour against the journal.
- **SC-011**: A `jobs.start` call for a seal, freeze or release kind is refused in 100% of runs, with the finding and the next action of FR-048, and starts no process and writes no journal entry. The kept result inside `jobs.result`'s payload has the same RFC 8785 sha256 as the bytes the finaliser returned, across a restart and repeated lookups (plan M12, FR-059).

## Assumptions

- **A-1**: This spec covers the job service, its journal and the behaviour of the `jobs.*` tools. It declares the four job tool descriptors (FR-046). It doesn't build the descriptor model and the middleware chain (spec 011), the envelope that carries `pending` and `refused`, the `facts` table, the version store or the state database file. Those belong to spec 011, the MCP server spec, the fact-cache spec, the `version-snapshots` spec and spec 003.
- **A-2**: Scoped run claims, the stray-run report (`jobs.strays`) and the leases table (`run-leases`) are out of scope. The catalogue leaves the first two to Phase 4, and the run guard is a separate capability. How a provider request becomes a job (`provider-job`) is spec 010's, built on this spec's `JobWork` protocol (FR-056).
- **A-3**: A key whose job ended without success (`failed`, `cancelled` or `interrupted`) starts a fresh run when it is sent again with the same inputs. Only a job that runs, or one that succeeded, replays. This keeps the re-run call useful. The owner confirmed it on 2026-11-28.
- **A-4**: Finished journal entries are pruned after 30 days. The age limit is a setting, and the number is an estimate.
- **A-5**: A keyed start refuses when the journal is unavailable, because replay is the point of a key. An unkeyed start works without the journal, except a `model.build` of a version (FR-025).
- **A-6**: A finished job's kept result stays in a host-owned file, and the journal holds its path and digest. After a restart the result is served while the file exists and can be read (FR-051). (ADR-0023 left this open; the owner decided it on 2026-11-28.)
- **A-7**: Job progress stays in memory. The journal doesn't record each progress report.
- **A-8**: The `interrupted` answer needs no signal to any process. The supervisor already ends a job's group when its owner ends, so an unfinished entry with a gone owner has no live process.
- **A-9**: The key is optional on `jobs.start`. Without one, nothing replays and the journal still records the job.
- **A-10**: The checkpoint interface is part of this spec, and the `facts` table that stores checkpoints arrives with the fact cache in Phase 4 (ADR-0023, Consequences). Until then, the interface is tested against a stand-in store. The owner confirmed this boundary on 2026-11-28.
- **A-11**: Nothing needs a migration from the old per-job files. Jobs end with the session, so no file from an earlier run describes a job that can still run.
- **A-12**: The platform stays POSIX only. A Windows host gets the same `Unsupported` answer as now.
- **A-13**: This spec lands in Phase 2 with the state database. The tool parameter for the key arrives in Phase 3 with the `jobs.*` tools (edit-loop gain 5, phase).
- **A-14**: This spec depends on spec 011 (`011-tool-contract-middleware`) for the descriptor model, the middleware chain and the result finaliser that meets FR-057. This spec declares the four descriptors itself (FR-046). It also depends on spec 003 for the state database file.
