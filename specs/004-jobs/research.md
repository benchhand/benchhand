<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Research: Jobs

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

Each entry states the decision, why, and what else was weighed. Facts carry a pointer. An entry marked "untested" has not been run here. An entry marked "owner question" waits on a decision listed in [plan.md](plan.md#questions-for-the-owner); the plan proceeds on the recommended answer.

## R1. Where the code goes

- **Decision**: package `benchhand-core`, module `benchhand_core.jobs`, which already holds the job service (`packages/benchhand-core/src/benchhand_core/jobs/service.py`). The per-job file store, `store.py`, is deleted. New modules:
  - `journal.py`: the `jobs` table;
  - `keys.py`: the inputs digest and the replay and conflict rules;
  - `recovery.py`: the owner judgement, the `interrupted` answer and the start report;
  - `staging.py`: the staging folder rule and the start-time removal;
  - `finalise.py`: the `ResultFinaliser` protocol and its stub;
  - `operations.py`: the four service operations behind `jobs.start`, `jobs.status`, `jobs.result` and `jobs.cancel`;
  - `checkpoints.py`: the checkpoint interface and its stand-in store;
  - `findings.py`: the stable finding codes of this spec.
- **Rationale**: the design plan puts the job service in core (`docs/design-plan.md:64`). Spec 011's chain sits in the same package (`benchhand_core.middleware`, spec 011 research R1), so a tool body and the finaliser need no new dependency between packages.
- **Alternatives**: a new package for the journal. It was rejected because the journal has one user, the job service.

## R2. The shape of the `jobs` table

- **Decision**: a row holds a few key columns and the entry itself:
  - `job_id` (primary key), `claim_key` (UNIQUE, nullable: the active claim of a key, critique C1), `status` and `finished_at`. These are the columns that SQL must index or constrain;
  - `entry`, the JSON of one `JobJournalEntry` from `contracts/jobs/job.tsp`. Every write validates the entry against the contract, and every read validates it again, as `store.py` does for a run record today (`store.py:77-90`).

  `job_id`, `status` and `finished_at` are copied from the entry on every write, in one function. `claim_key` is not a copy: it takes the entry's `idempotencyKey` when the row takes the key's claim, and is cleared when the claim moves to a fresh run (R5). A read refuses a row whose copied columns disagree with its entry, or whose `claim_key` is set and differs from its `idempotencyKey`. A refused row counts as an unverifiable entry and is reported.
- **Rationale**: ADR-0017 allows one source of a record shape. A column per field would make the DDL a second copy of `JobJournalEntry`. A single JSON column couldn't carry the UNIQUE constraint that ADR-0023 §5 requires.
- **Alternatives**:
  - a column per field, rejected for the duplicate shape;
  - SQLite generated columns over `json_extract`. They would remove the copy step, but a UNIQUE index on a generated column needs SQLite 3.31 or later. That's a fact from memory, untested here, and the pinned Python's SQLite version on every target wasn't checked. The plain copy works on any SQLite that has WAL.

## R3. Writing the entry before `start` returns

- **Decision** (amended by the lead's ruling on the analyze re-check, 2026-11-28): a start commits before it spawns (FR-050). One `BEGIN IMMEDIATE` transaction inserts the entry as `queued` with the key's claim and commits. A new read confirms the row. Only then is the supervisor spawned, and `running` with the process identity is recorded in a transaction of its own. A transaction that fails before its commit leaves no entry and the claim where it was. A spawn that fails after the confirmed commit writes the row `failed` with `jobs.launch_failed` (FR-024). A commit that raised, or a reread that failed, spawns nothing and answers `jobs.start_undetermined`; a retry spawns a confirmed `queued` row once, or starts fresh. The connection has a busy timeout, so a second server waits for the first one's start to commit (estimate: under 50 ms per start, untested).
- **Rationale**:
  - FR-004 needs the entry before `start` returns.
  - FR-023 and SC-002 need one process per key under concurrent starts. The second start blocks on the write lock, then finds the committed row and replays it.
  - No worker exists before its row is confirmed, so a commit that turned out rolled back can't leave a worker running while its claim is free for another service.
  - A server killed after the commit and before the spawn leaves a `queued` row with no process, a gone owner and a free fence. A later judgement takes the fence and makes it `interrupted` (R6), and nothing needs signalling.
  - A server killed after the spawn and before the `running` write leaves a worker that still holds the job's fence. No other service judges the row or starts a replacement until the worker has exited (FR-014).
  - The fence (FR-014): before the spawn, the owning service takes the job's fence, `.benchhand/jobs/<jobId>.fence`, exclusive without waiting, and passes that descriptor to the worker without `O_CLOEXEC`. A fence it can't take means another service judged the row, and the start spawns nothing. It is never spec 003's project lock: a worker holding that for the whole build would block its own staged-result admissions, which take it (spec 003 FR-061, FR-069).
  - The holder (lead decision LD3): the worker is benchhand's job runner, and it stays outside the job's process group. It holds the fence and spawns the job's first process with `start_new_session=True` (or `process_group=0`), so that process leads a new group P and the runner isn't in it. The job's code doesn't inherit the fence descriptor (`close_fds`). On Linux the runner sets `PR_SET_CHILD_SUBREAPER`, so orphaned descendants are reparented to it and reaped. On every exit path it sends `os.killpg(P, SIGTERM)`, then `os.killpg(P, SIGKILL)` after the grace period, reaps its own children with `waitpid`, and waits until `os.killpg(P, 0)` raises `ProcessLookupError`. Only then does it release the fence. The signals never reach the runner, so it outlives its group, and a free fence means P is empty.
  - **Named limit**: a descendant that deliberately leaves P (`setsid`) isn't tracked. Job and provider code are trusted under the constitution's single-user model. When the runner itself is killed with SIGKILL, the fence frees while members of P may remain; a replacement may then overlap them, and spec 003's conflicting-write handling decides the outcome.
- **Alternatives**: spawn inside the transaction, then commit (the first design). It left no row for a start that died, but an ambiguous commit that had rolled back released the claim while the spawned worker might still run, so a retry from a second service could run the work twice.

## R4. The inputs digest

- **Decision**: the inputs digest is the sha256 of the starting call's arguments in RFC 8785 canonical JSON, with the idempotency key field left out. For `jobs.start` that is the object `{kind, arguments}`. The digest function is spec 011's `benchhand_core.middleware.digest` (spec 011 research R5). A replay needs the same tool and the same digest.
- **Rationale**: FR-020 names the JCS rule and spec 011's function. The key must be left out, or a retry with a new key would never match. The tool must match too, or two tools with equal arguments and one key would replay each other's job.
- **Mismatch**: spec 011's arguments digest (its FR-049) covers every argument, the key included, so it differs from the journal's digest whenever a key is sent. FR-020's claim that the two agree holds only if spec 011 leaves the descriptor's key field out. See plan M2 and owner question Q5.
- **Alternatives**: `json.dumps(sort_keys=True)`. FR-020 rules it out, and spec 011 research R5 explains why.

## R5. The key rules

- **Decision**: when a keyed start arrives, the service reads the row with that key, judges it first if it has no finish (R6), then follows this table. An unfinished row counts as `interrupted` here only once this service holds its job fence (`.benchhand/jobs/<jobId>.fence`); with the fence held elsewhere it counts as `queued` or `running` and replays, so the claim never moves off a row whose worker may live (FR-014):

  | Row with the key | Same tool and digest | Otherwise |
  | --- | --- | --- |
  | none | start; insert with the key | start; insert with the key |
  | `queued`, `running` or `succeeded` | replay: return that job's handle; start nothing | refuse with `jobs.key_conflict` |
  | `failed`, `cancelled` or `interrupted` | start fresh; move the claim column from the old row to the new one, which also holds the key in its entry | refuse with `jobs.key_conflict` |

  The old row keeps its entry and its request key, so its id still answers its final status with the key it ran under. Only the `claim_key` column moves (critique C1). In the start transaction the old row's claim is cleared first and the new row inserted with it second, because SQLite checks the UNIQUE column per statement; then the commit follows, and the spawn only after the reread confirms the row (R3). A transaction that fails before its commit rolls back both writes, so the claim is back on the old row and its kept result is untouched (FR-024, FR-028). A commit whose outcome the service can't learn spawns nothing and answers `jobs.start_undetermined` (FR-050). The key's accepted form is the scalar `IdempotencyKey`: `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`.
- **Rationale**: FR-021, FR-022, FR-027 and FR-028. The UNIQUE column holds one live key, and clearing it on the old row keeps a fresh run legal under the constraint. The pattern allows UUIDs, ULIDs and the `tool:hash` keys that agents tend to build. It keeps keys out of paths and logs safely, and it is short enough for an index.
- **Alternatives**: delete the old row on a fresh run. It was rejected because the old job's id would then answer unknown.

## R6. Judging an owner, and the `interrupted` answer

- **Decision**: keep the built states of `service.py:351-364`, read from the entry's `owner`, `process` and `host`:
  - `owned`: the owner process runs with its recorded identity;
  - `orphaned`: the owner is gone and the supervisor still runs, briefly, while it ends the group;
  - `gone`: neither runs;
  - `unverifiable`: another host, or an identity that can't be read.

  An unfinished entry that is `orphaned` or `gone` becomes `interrupted`, with `finishedAt` set, in the journal (FR-011, FR-018), but only once the judging service holds the job's fence, `.benchhand/jobs/<jobId>.fence`, exclusive, taken without waiting (FR-014). The worker inherits the fence's descriptor at spawn (R3), so the lock stays held while the supervisor or any process of the worker group lives, and the OS frees it when the last one exits. A held fence keeps the row's status, and a keyed start replays it as `pending`, whatever the owner's identity says. The identity states stay the fast path for what `jobs.status` shows; only the fence authorises writing `interrupted`, moving a claim or starting a replacement. The fence doesn't authorise a staging removal: that follows FR-052 (the project lock, the owner's process identity judged gone, and a recheck that `build.json` is missing). An entry from another host stays unverifiable even when its fence can be taken (FR-016). The service judges every unfinished entry of its host when it starts, and judges an entry again when asked about it. The re-run call is a next action of the starting tool with the recorded arguments, the key included (FR-012).
- **Behaviour change**: `cancel` of an unfinished entry whose owner is gone writes `cancelled` today (`service.py`, `_cancel_unowned`). It now judges the entry and answers `interrupted`, because the job already ended with its owner (FR-047, a job that already ended keeps its status). The ported test changes with it.
- **Rationale**: the owner rule is FR-011. Treating `orphaned` as interrupted matches A-8: the supervisor is already ending the group, and nothing here signals it (FR-015). The supervisor identity stays in the entry only for that judgement, never as a signal target.
- **Alternatives**: judge lazily only. It was rejected because the start report should name interrupted jobs, and staging removal (R8) needs the same judgement.

## R7. An unknown job

- **Decision**: an id in neither memory nor the journal gives an `error` result with the finding `jobs.unknown_job`. When the journal is unavailable, the finding's message says so, because the id may have been journaled.
- **Rationale**: FR-017 and constitution V. Today `UnknownJob` is a raised error (`store.py:31-35`); the operation layer turns it into a finding.

## R8. The staging folder rule

- **Decision**: this spec cites spec 003's single statement of the rule (amended at analyze, ledger 003-M5; it replaces this section's first `.complete` file):
  - **Name**: `.benchhand/staging/<jobId>/`, one folder per job, where `<jobId>` matches `JobId`. The version store creates it and the job is the one that writes it. No `.partial-<PID>` name exists.
  - **Complete mark**: `build.json`, which the version store writes last by atomic rename (spec 003 FR-022, FR-058).
  - **Judgement**, at service start, in this order:
    1. marked complete: keep it (spec 003 removes it after a seal);
    2. a job of this service, in memory: keep it;
    3. a journal entry whose owner is `gone`: remove it;
    4. `owned` or `orphaned`: keep it;
    5. no entry, journal unavailable, `unverifiable`, or a name that isn't a `JobId`: keep it, and name it in the start report.
  - **Removal**: only direct children of `.benchhand/staging/`, under the project lock; each candidate's missing `build.json` is checked again under the lock just before `shutil.rmtree` (FR-052). The project-root handle opened without following links and the device and inode recheck of earlier drafts are superseded by ADR-0026. `.benchhand/sealed/` is never touched (FR-036). The service start doesn't run spec 003's garbage collection.
  - **Coordination with the writer** (FR-052, shared with spec 003's staging writer; spec 003 FR-061, FR-062, FR-069): the writer works only inside a running job and writes `build.json` last by rename, under spec 003's project lock. The service takes the project lock, and no job fence. An owner identity judged gone (FR-014, FR-034) alone authorises the removal. Under the lock it rechecks that `build.json` is still missing, then removes the folder with `shutil.rmtree`. A lock wait that times out keeps the folder and names it in the start report with `storage.busy`. The job fence stays with the job lifecycle and the idempotency claim. The earlier two-lock order, the `.removing-<jobId>` rename and `storage.fence_unsupported` are superseded by ADR-0026. `.benchhand/flow/` is spec 001's and outside `staging/`, so the removal never reads it (spec 003 FR-070).
  - `staging_state(job_id)` is exported, so spec 003's garbage collection judges a folder by the same rule (FR-038).
- **Rationale**: the owner named the folder by job id (clarify 2026-11-28) and spared completed builds (spec 003 FR-022, FR-058). A mark written last by rename can't be half present. Judging by the journal's owner identity, never a bare pid, is FR-034.
- **Alternatives**:
  - the manifest's presence as the mark. It was rejected because staged check results also land in staging (spec 003 FR-055), and a reader can't tell a finished manifest from one a build is still filling;
  - an owner file in each staging folder. It would make the judgement independent of the journal, but it adds a second per-job record, the kind FR-002 removes.
- **Cost**: after the database is deleted, a stale staging folder has no entry and stays until someone deletes it, named in each start report. That costs disk, never a sealed version.

## R9. Where logs and results live

- **Decision**: a caller may not choose the output path for a kind started through `jobs.start` (FR-051). `.benchhand/logs/jobs/<jobId>.log` holds the log, `<jobId>.output.json` what the job writes to `BENCHHAND_JOB_RESULT`, and `<jobId>.result.json` the host-owned kept result (R10). The journal holds the log path, the result path and the result's sha256.
- **The worker output's lifecycle** (FR-051, FR-055): the host creates `<jobId>.output.json` empty, with default modes, before the spawn. At reap it reads the file once as a regular file, unless it is over the fixed 8 MiB cap (FR-055). It parses the file as JSON and passes the value to the finaliser unchanged, then deletes the output file: the host replaces no secret values (FR-053 is removed, ADR-0026). _The redaction step, the `[redacted]` replacement and the mode 0600 of security review S3 are superseded._ An output that isn't JSON reaches the finaliser as none. The next start deletes the output file of an `interrupted` job. The output file is never served or journaled. The job log holds the worker's output text as written, up to the fixed log bound (FR-055); past it the log ends with one fixed truncation line and nothing more. The output file and the kept result are user data: raw files with default modes, never written through spec 003's log writer, and a credential-shaped string in them is kept byte for byte.
  - Superseded by security cut (owner item 62). History: the log, the output and the kept result were written through spec 003's log writer with default modes (spec 003 FR-065), and the log was to record counts of the worker's output, such as lines and bytes, until a whole-output redaction landed (`bhn-mol-zg6.9`, `bhn-mol-zg6.10`).
- **Rationale**: FR-006 puts logs under `.benchhand/logs/`. `.benchhand/runs/` goes, and spec 003 FR-003 lists no other place for machine data. Results are disposable: a missing result file names the re-run call (FR-032).
- **Mismatch**: spec 003 FR-003 lists `logs/` but no place for job results. See plan M5.
- **Current layout**: Superseded by bhn-5qa. The service writes the log to `.benchhand/logs/jobs/<jobId>.log` and, by default, the worker output to `<jobId>.output.json` in the same folder, with default modes. It journals each job in the `jobs` table and writes nothing under `.benchhand/runs/`. A caller-chosen result path stays until FR-051, and `<jobId>.result.json` comes with the finaliser (R10).
  - History: the code in `jobs/store.py` still keeps the run record, the log and the default result under `.benchhand/runs/`, as `<jobId>.json`, `<jobId>.log` and `<jobId>.result`. That layout predates this decision and is legacy. The move to `.benchhand/logs/jobs/` with `.output.json` and `.result.json` is deferred: `bhn-mol-zg6.9` and `bhn-mol-zg6.10` move no file, and the paths in their criteria describe the planned layout.

## R10. Finalising a job's result

- **Decision**: each start passes a `ResultFinaliser`, a protocol with one method, `finalise(finished: FinishedJob) -> bytes` (spec 011 FR-062). `FinishedJob` holds the job id, the tool, the validated call arguments, the final status and the worker's output or none. The returned bytes are RFC 8785 canonical JSON of the finalised envelope. The service calls it once, when it reaps a `succeeded`, `failed` or `cancelled` job, writes the bytes to `<jobId>.result.json` by atomic rename, records their sha256 as `resultSha256`, then writes the journal's finish. An `interrupted` job is never finalised. Spec 011's `CallState.job_finaliser()` (its B3, `bhn-zjg6`, Phase 2) supplies the finaliser, which runs the outbound steps with the starting tool's descriptor (spec 011 FR-023, research R11). Superseded by bhn-3rzy: the swap is done, `KeepOutput` is deleted and `JobStart.finaliser` has no default, so `start_job` takes the chain's finaliser in process. In Phase 3 spec 24's tool bodies take it from each call's `CallState` and pass it in `JobStart`.
  - History: the Phase 2 stub, `KeepOutput`, returned the RFC 8785 JSON of an object that holds the final status and the output unchanged, null when there is none. It wasn't an envelope, and nothing outside the tests read it.
- **What the file is**: `<jobId>.result.json` and `<jobId>.output.json` are user data: raw files with default modes, never written through spec 003's log writer. The host replaces nothing in them, so a credential-shaped string in a result is kept byte for byte.
  - Superseded by security cut (owner item 62). History: R9 sent both files through spec 003's log writer (its FR-065), and FR-053 replaced every resolved secret value in the output. A whole-field renderer would have blanked a JSON document written as one field (`bhn-mol-zg6.10`).
- **Rationale**: FR-049 keeps the chain's work out of this spec. The protocol is the whole seam, so spec 011 needs nothing else from the service.
- **Mismatch**: settled. Spec 011 names the entry point (its FR-062, `bhn-zjg6`), which waits on this spec's protocol task.

## R11. What `jobs.result` returns (owner question Q4)

- **Decision, recommended**: the payload of `jobs.result` is `JobResult`, which holds the job's handle and the finalised result as it was kept. `jobs.result`'s own envelope gets its own audit entry and stamp from the chain, and the kept result inside the payload is unchanged. "Byte for byte" in SC-011 then means the kept result's RFC 8785 digest equals the digest of what the finaliser wrote.
- **Rationale**: spec 011 FR-021 makes audit and provenance act on every result, `jobs.result` included. FR-049 here forbids restamping the kept result. Nesting satisfies both.
- **Alternatives**: return the kept envelope as `jobs.result`'s own envelope, and have the chain skip the provenance and validation steps for it. That needs an exception in spec 011's fixed chain.

## R12. Refusing seal, freeze and release kinds

- **Decision**: `contracts/jobs/job.tsp` gains the union `OwnToolJobKind`, `"version/seal"` and `"release/package"`. The tool to call is the kind with `/` read as `.`: `version.seal` and `release.package`. The `jobs.start` operation checks the kind before anything is journaled or spawned, and refuses with the finding `jobs.kind_requires_own_tool` and a next action naming that tool (FR-048). No freeze kind exists, because no catalogue tool has class `freeze` (spec 011 FR-017).
- **Rationale**: FR-048 needs the list in the contract. A naming rule needs no extension keyword, so the generated models carry the whole list.
- **Alternatives**: an `x-own-tool` extension mapping each kind to its tool. It works, but nothing reads extensions at runtime today, and the mapping is the naming rule.

## R13. Which kinds `jobs.start` runs (owner question Q3)

- **Decision, recommended**: `jobs.start` runs only a registered kind. The service holds a `JobKinds` registry. Each entry maps a kind to a function that turns the kind's arguments into a `JobSpec`: the command, the folder and the environment. A spec that owns a kind registers it with its code, so the provider-backed kind of spec 010 and the Phase 4 sweeps arrive with their specs. An unregistered kind gives `error` with `jobs.unknown_kind`, before anything is journaled. Phase 2 registers no kind. Tests register synthetic ones.
- **Rationale**: the spec's `jobs.start` takes a kind and arguments (FR-019) and re-runs from them (FR-012), so something must map them to a command. Accepting a command line from the agent would make `jobs.start` a shell.
- **Alternatives**: `jobs.start` takes `argv`. It was rejected, because the re-run call would then carry a raw command, and the seal-kind refusal would be decorative.

## R14. When the journal is unavailable

- **Decision**: `JobJournal` opens the database through spec 003. A durable failure (a missing folder that can't be created, a read-only or torn file, a schema mismatch) switches it to unavailable for the rest of the session and records why. A transient failure (`SQLITE_BUSY` or a lock past `writer_wait_ms`, one failed write) keeps it available and queues the write for the next call (critique C5). A lock is contention, never unavailability. A start that meets contention spawns nothing and answers `jobs.journal_busy`, keyed or not (bhn-ewpkx). Unavailable means:
  - an unkeyed start runs from memory (FR-007);
  - a keyed start is refused with `jobs.journal_unavailable` (FR-025);
  - `status`, `result` and `cancel` answer from memory;
  - the start report says so.

  A failed final write keeps the outcome in memory and writes it again on the next call, as `_pending` does today (`service.py:282-291`, FR-008).
- **Rationale**: constitution VI and spec 003 FR-040. Spec 003 FR-041 starts a fresh database when the file is unreadable. So "unavailable" mostly means read-only, or a folder that can't be created.

## R15. Pruning

- **Decision**: at start, and again after each final write, the service deletes rows whose `finished_at` is older than the retention, 30 days by default, and the oldest finished rows past `journal_max_rows`, with their files. A long session stays bounded this way (FR-055). The setting is `JobSettings.journal_retention_days` in `contracts/jobs/job.tsp`. Spec 009 composes it into `benchhand.toml`; until then the default holds. Unfinished rows are never pruned.
- **Rationale**: FR-009 and A-4. The setting follows spec 011's `AuditSettings` pattern (spec 011 plan, M9).

## R16. Checkpoints

- **Decision**: an in-process interface in `checkpoints.py`:
  - `CheckpointStore`, a protocol with `get(scope, unit)` and `put(scope, unit, value)`;
  - `CheckpointScope`, the inputs digest and the producing code's digest;
  - `Checkpoints`, which a long job's driver holds: `done(unit)`, `record(unit, value)` and `resumed`, the count it reports.

  A value is the unit's result as JSON, so a resumed run assembles the same result as a run from scratch (SC-008). The stand-in store is `MemoryCheckpointStore`. The fact cache's `facts` store replaces it in Phase 4.
- **Rationale**: FR-039 to FR-042 and A-10. The scope rule is FR-040.
- **Open**: a command job runs in its own process and can't call an in-process store. Phase 2 needs no channel, because the first users arrive in Phase 4. The kind that needs one (a sweep driven from the host, or a file the job writes) decides it then. This is a risk, not a decision.

## R17. The legacy run folder (owner question Q1)

- **Decision, recommended**: the service doesn't read `.benchhand/runs/`. When the folder exists, the start report names it once, with the action to delete it. `JobRecord` leaves the contract.
- **Rationale**: nothing is released (no release tag reachable from `HEAD`; `git merge-base --is-ancestor v0.1.1 HEAD` fails). Jobs end with the session, so no file there describes a job that can still run (A-11). Judging the old files would need `JobRecord`, which FR-043 removes.
- **Mismatch with the spec**: the edge case "Those whose processes are gone are removed" assumes the files are judged. The alternative below keeps it.
- **Alternatives**: keep `JobRecord` in the contract, marked deprecated, for one phase, and judge and remove the old files as today; remove it in Phase 3 with a second major bump.

## R18. Job work that isn't a command (owner question Q2)

- **Decision, recommended**: the service runs a `JobWork`, a protocol with what it needs from `SupervisedProcess` today: an identity, `exited()`, `terminate(grace)` and an exit status, plus a provider id or none, which the kind's registration approves (FR-054). `SupervisedProcess` is the one implementation this spec builds. Spec 010 builds the provider-request work of its FR-047 to FR-049 against the protocol.
- **Rationale**: spec 010 FR-047 says "Spec 004 gains that job kind". This spec's A-2 puts it out of scope. A protocol costs one module and keeps the provider host out of this spec.
- **Alternatives**: leave the kind out, as A-2 says. Spec 010's long provider calls then have no job to run in.

## R19. No feature flag

- **Decision**: no flag. The journal replaces the file store outright, and the `jobs.*` tools register in Phase 3 with spec 24's server.
- **Rationale**: the constitution asks for a flag on behaviour that ships unready. Two stores behind a flag would be two code paths with one set of tests.

## R20. Platform

- **Decision**: POSIX only, unchanged (A-12). `require_posix()` stays at construction (`identity.py:32`). SQLite WAL on a container bind mount wasn't measured (spec 003, Assumptions).

## R21. Tunable limits (ADR-0024)

_Partly superseded by the [ADR-0024 amendment of 2026-12-06](../../docs/adr/0024-settings-tunable-limits.md) and [ADR-0026](../../docs/adr/0026-threat-model.md). Plain precedence replaces the "project may raise" rule, so a project's file may raise a limit up to its ceiling and that column is history. `jobs.max_arguments_bytes` and `jobs.result_max_bytes` are retired (the chain's argument bound applies, and the result cap is a fixed 8 MiB constant). The other rows stand._

- **Decision** (owner, 2026-11-29, Plannotator Inbox `msg_01M8KDKC7846J17BX5HXGJJ69C`): each limit below is a
  named entry in spec 009's limit registry (009 FR-071), a field of the `jobs` table (`JobSettings`) in
  `benchhand.toml`. Its default is unchanged. Its ceiling follows ADR-0024's starting rule, 16 times the default
  and 256 for a nesting depth, unless the table gives another value and its reason. A project's file may lower
  each one, and may raise only the ones the table marks (009 FR-074).

  | Name | Default | Ceiling | Project may raise | Source |
  | --- | --- | --- | --- | --- |
  | `jobs.journal_retention_days` | 30, minimum 1 | 480 | yes | FR-009, A-4, R15 |
  | `jobs.journal_max_rows` | 20,000 | 320,000 | yes | FR-055 |
  | `jobs.max_running_jobs` | 8 | 128 | no | data model, Job settings |
  | `jobs.max_arguments_bytes` | retired: no entry. The chain's argument bound applies (spec 011 FR-069; ADR-0024 amendment) | | | data model, Job settings |
  | `jobs.log_max_bytes` | 16 MiB | 256 MiB | no | FR-055 |
  | `jobs.result_max_bytes` | retired: a fixed 8 MiB constant, not a setting (ADR-0024 amendment) | | | FR-032, FR-055 |
  | `jobs.writer_wait_ms` | 5,000 | 80,000 | no | data model, Job settings |
  | `jobs.writer_hold_ms` | 2,000 | 32,000 | no | data model, Job settings |

- **Not tunable**: `JOB_HANDLE_MAX_BYTES`, about 11 KiB, which this spec owns (FR-058). It is the largest
  RFC 8785 form of a `JobHandle` that the contract's field bounds allow, so it is a wire budget, not a tunable.
  Spec 011's fallback reserves it inside spec 008's result bound (011 research R17). A larger value can't be
  reached, a smaller one would refuse valid handles, and changing it means changing the contract. The field
  bounds of FR-058 are contract bounds too, so they have no entry.
- **Before the registry**: a task that builds a limit before spec 009's registry (bead `bhn-5gsb`) keeps its
  default as a constant marked `# STUB(bhn-5gsb)`, and spec 009's swap (bead `bhn-ektj`) moves it. Bead
  `bhn-3muc.1` measures the values.
