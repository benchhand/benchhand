<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Data model: Jobs

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This file describes the entities in prose. Their shapes have one source, the TypeSpec files that [plan.md, Contracts](plan.md#contracts-typespec-under-contracts) lists. Nothing here is a schema, and no shape may be copied from here into code (ADR-0017). Field names below are the planned TypeSpec names. The job contract keeps its camelCase fields; the tool input models use snake_case, as the envelope does and as FR-019 names `idempotency_key`.

## Wire and record entities, which have contracts

All of them are in `contracts/jobs/job.tsp`, namespace `Jobs.Job`, apart from the tool descriptors in `contracts/jobs/tools.tsp`.

### Job status

`JobStatus` gains `interrupted`: the job started and never finished, and its owner is gone. It is final, like `succeeded`, `failed` and `cancelled` (FR-011, FR-018).

```text
queued ─ running ─┬─ succeeded
                  ├─ failed
                  ├─ cancelled          (cancel, or the session ended)
                  └─ interrupted        (owner gone, judged after a restart)
```

`queued` is a committed row whose worker isn't spawned yet (research R3, FR-050). The owning service spawns it once it has confirmed the commit. A `queued` row whose owner is gone is judged `interrupted` once the judging service holds its fence (FR-014).

### Idempotency key

`IdempotencyKey`, a scalar string: `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$` (FR-026, research R5). Spec 003's `version.seal` input uses the same scalar for its `idempotency_key` field.

### Job journal entry

`JobJournalEntry` replaces `JobRecord`. One entry is the `entry` column of one row of the `jobs` table (research R2).

| Field | Meaning | Rule | FR |
| --- | --- | --- | --- |
| `jobId` | the job's id | `JobId` | FR-003 |
| `tool` | the tool whose call started the job, such as `jobs.start` or `version.seal` | the `ToolName` pattern of spec 011 | FR-012 |
| `kind` | what the job does | `JobKind` | FR-003 |
| `arguments` | the starting call's arguments, the key included | a JSON object | FR-003, FR-012 |
| `idempotencyKey` | the key, or null | `IdempotencyKey` or null | FR-019 |
| `inputsDigest` | sha256 of the arguments without the key, in RFC 8785 JSON | `Provider.Protocol.Sha256` | FR-020 |
| `status` | as above | `JobStatus` | FR-003 |
| `host` | the host the job ran on | non-empty | FR-005, FR-016 |
| `owner` | the server process that started the job | `ProcessIdentity` | FR-005 |
| `process` | the supervisor, null while queued | `ProcessIdentity` or null; judged, never signalled | FR-015 |
| `logPath` | the log file | absolute, at most 512 characters, no control characters; under `.benchhand/logs/jobs/` | FR-006, FR-058 |
| `resultPath` | the host-owned kept result file, once written | absolute, at most 512 characters, no control characters, or null; null with a `resultSha256` set means the finalised result was over the fixed 8 MiB cap and wasn't kept | FR-032, FR-049, FR-051, FR-055 |
| `resultSha256` | sha256 of the finalised result's bytes, which are RFC 8785 JSON; set for every finalised job, kept or not | `Provider.Protocol.Sha256` or null | FR-051, FR-057 |
| `recoveryAction` | what to call when the kept result is gone: null to re-run the original call under a fresh key (a repeatable kind), otherwise the originating tool's action, recorded at start | `ReRunCall` or null | FR-032 |
| `exitCode` | the exit status, negative for a signal | `ExitCode`, -255 to 255 | FR-003, FR-058 |
| `error` | why it failed, was cancelled or was interrupted | at most 500 characters, or null | FR-003, FR-058 |
| `createdAt`, `startedAt`, `finishedAt` | as today | `Timestamp`, `OptionalTimestamp`: UTC with `Z`, at most three fractional digits | FR-003, FR-058 |

Left out, because only the per-job files needed them (FR-043): `progress` (A-7), `argv` and `cwd` (a re-run starts from `tool` and `arguments`), and the default `.result` path under `runs/`.

### Re-run call

`ReRunCall`: `tool` (`Tool.Descriptor.ToolName`) and `arguments` (a JSON object). It is the entry's `recoveryAction`, and the service turns it into an envelope next action (FR-012, FR-032). The in-process code uses the generated model.

**Row rules**, enforced by `journal.py`:

| Rule | Fails when | FR |
| --- | --- | --- |
| Valid entry | the `entry` JSON doesn't validate against `JobJournalEntry`, on write or read | FR-003 |
| Columns agree | `job_id`, `status` or `finished_at` differs from the entry, or `claim_key` is set and differs from the entry's `idempotencyKey` | research R2 |
| One live claim | a second row would hold the same `claim_key` column (UNIQUE). The entry keeps its request key after its claim moves to a fresh run (critique C1) | FR-023, FR-028 |
| Final stays final | an update would move a final status to another | FR-018 |

A failed read rule makes the row unverifiable: it is reported and left as written (FR-016).

### Job handle

`JobHandle` keeps its fields and gains two (FR-044):

| Field | Meaning | Rule |
| --- | --- | --- |
| `idempotencyKey` | the key the job runs under, or null | `IdempotencyKey` or null |
| `inputsDigest` | as in the entry | `Provider.Protocol.Sha256` |

A replayed start returns the handle of the job that ran: the same `jobId`, with that job's `createdAt`. `status` may now be `interrupted`. `resultPath` is set once the job's kept result is written and while its file exists (FR-032, FR-049). Every field carries the bounds of the entry table, so a serialised handle has a largest size (FR-058). The budget is `JOB_HANDLE_MAX_BYTES`, 11,264 bytes of RFC 8785 JSON, defined in `benchhand_core.jobs.limits` with the 2.0.0 contract step. Spec 011's cut imports it. Only the handle has a budget; the entry shares its bounded scalars.

**Version steps** (task-level review T1, rule 6): 1.1.0 adds the new models and the handle's two fields as optional; 2.0.0 adds the bounds of FR-058; 3.0.0 removes `JobRecord` and makes the handle's two fields required, with the service cutover.

### Jobs that only their own tool starts

`OwnToolJobKind`, a union of `"version/seal"` and `"release/package"`. The tool to call is the kind with `/` read as `.` (FR-048, research R12).

### Job settings

`JobSettings`, each field with a default (FR-009, FR-055, A-4):

| Field | Default | Over the limit |
| --- | --- | --- |
| `journal_retention_days` | 30, at least 1 | pruned at start and after each final write |
| `journal_max_rows` | 20,000 finished rows | the oldest finished rows, and their files, are pruned at start and after each final write |
| `max_running_jobs` | 8 per service | `jobs.too_many_running` |
| `log_max_bytes` | 16 MiB | the log keeps the first `<N>` bytes of the worker's output, as written, then one line, `benchhand: log truncated at <N> bytes`. The supervisor stops writing at the bound while the job runs, and the job runs on. Nothing in it is masked |
| fixed 8 MiB result cap, not a setting (ADR-0024 amendment) | a worker output over it isn't read: a job that would have succeeded ends `failed`, and is finalised with no output. A finalised result over it isn't kept: `resultSha256` is set, `resultPath` is null, and `jobs.result` answers `jobs.result_too_large`, also after a restart |
| `writer_wait_ms` | 5,000 | `jobs.journal_busy` for every start, keyed or not, nothing spawned |
| `writer_hold_ms` | 2,000 for the start transaction, which holds no spawn | the transaction rolls back, `jobs.journal_busy` for every start, keyed or not, nothing spawned |

A start's argument size is the chain's bound (spec 011 FR-069); the service has no argument limit of its own, and `jobs.max_arguments_bytes` and `jobs.result_max_bytes` are retired keys (ADR-0024 amendment, ADR-0026). Spec 009 composes the remaining fields into `benchhand.toml` (plan M8). The defaults are unvalidated estimates, measured at the Phase 2 review gate (lead decision LD1 in [analyze.md](analyze.md)).

The job's files are user data. The log holds the worker's output text as written, within `log_max_bytes`. `<jobId>.output.json` and `<jobId>.result.json` are raw files with default modes that never go through spec 003's log writer, and a credential-shaped string in them is kept byte for byte (FR-053, research R9 and R10).

- Superseded by security cut (owner item 62). History: the log was to record counts of the worker's output until a whole-output redaction landed, and the three files went through spec 003's log writer, which replaces a field a credential row recognises with `[removed]`.

### Tool inputs and payloads

| Model | Fields | Used by |
| --- | --- | --- |
| `JobStartInput` | `kind`: `JobKind`; `arguments`: a JSON object; `idempotency_key`: optional `IdempotencyKey` | `jobs.start` |
| `JobIdInput` | `job_id`: `JobId` | the shape that the three anchors below spread |
| `JobStatusInput`, `JobResultInput`, `JobCancelInput` | the fields of `JobIdInput` | one input model per tool, so that each carries its own `x-tool` and `x-tool-payload` (task-level review T4, spec 011 research R2) |
| `JobResult` | `job`: `JobHandle`; `result`: the kept, finalised result as a JSON object; `timing`: `JobTiming` | the payload of `jobs.result` (research R11, owner question Q4). `timing` is the seconds between the handle's recorded times, creation to start and start to the reap that finished it, each absent when they read backwards, and, for a `model/build` job, each top-level stage it ran and the slowest stages from its payload's `stages` that pass `TimedStage`'s schema (bead bhn-b6npy); `cache_reused` is its reserved field for what a build's cache supplied |

`jobs.cancel` names `JobHandle` as its payload, and `jobs.status` names `JobStatusPayload`: the handle's fields and, while a build of this server runs, `provisional`, the findings of its ended stages (bead `bhn-8uino`). `jobs.start` names `Tool.Descriptor.NoPayload`: its handle travels in the envelope's `job` field, because its result is `pending`.

### Tool descriptors

Source: `contracts/jobs/tools.tsp`. Each is a TypeSpec `const` typed by `Tool.Descriptor.ToolDescriptor` and attached to its input model with `@extension("x-tool", …)` and `@extension("x-tool-payload", …)` (spec 011 research R2).

| Field | `jobs.start` | `jobs.status` | `jobs.result` | `jobs.cancel` |
| --- | --- | --- | --- | --- |
| `title` | Start a job | Job status | Job result | Cancel a job |
| `description` | Starts a registered job kind with its arguments and returns its handle. The same idempotency key with the same inputs returns the job that already ran. Seal and release kinds are refused. | Returns a job's handle by id, including a job that a restart interrupted, with its re-run call. With wait_s, on the MCP server, it waits up to that many seconds for the job to change, its status or its progress, or to end, and answers then: follow a running job with repeated calls of wait_s 50 rather than sleeping between calls. A call that gives a progressToken gets the job's progress changes as progress notifications instead, changes in quick succession coalesced into one of the latest, and answers once the job ended or wait_s passed. | Returns a finished job's kept result and its handle, with its timing: its recorded lifecycle times, each top-level stage a build ran and its slowest stages. Needs a job that succeeded, failed or was cancelled, and whose result file still exists. A build job's succeeded status says only that the build ran to its end: for a build, the verdict is its checks' (fail with any failing check), each failing check, up to the first 50, is an error finding, and one information finding counts the checks by status, the failures past the 50 included. | Stops a running job of this server: TERM to its group, the grace period, then KILL. A job that already ended keeps its status. |
| `access` | `write` | `read` | `read` | `write` |
| `stage_gate_class` | `none` | `none` | `none` | `none` |
| `execution_mode` | `job` | `sync` | `sync` | `sync` |
| `idempotency_key` | `idempotency_key` | absent | absent | absent |
| `phase` | 4, when the first registered kind ships (lead decision LD2) | 3 | 3 | 3 |
| `flag` | `jobs-start` | absent | absent | absent |
| `v8_layout` | true | true | true | true |
| input contract | `JobStartInput` | `JobStatusInput` | `JobResultInput` | `JobCancelInput` |
| payload contract | `NoPayload` | `JobStatusPayload` | `JobResult` | `JobHandle` |
| `read_only` | false | true | true | false |
| `destructive` | false | false | false | true |
| `idempotent` | false | true | true | true |
| `open_world` | false | false | false | false |

`jobs.start` carries the flag `jobs-start`, off by default until Phase 4 registers the first job kind (spec 014, FR-035; bead `bhn-1i5p`). The other three tools carry no flag.

Each of the four is `v8_layout`, so the server that binds a v8 project lists it (design-v8.7 §14 M3.7; bead `bhn-ni4ib.8`).

History: the `flag` row of the `jobs.start` column read `absent`. Superseded by spec 014 FR-035 (bhn-1i5p).

`jobs.start` isn't idempotent as a hint, because the key is optional: without one, a second call starts a second job. `jobs.cancel` is destructive, because it ends work, and idempotent, because a second call returns the same status (US4 scenario 4).

## In-process entities, which are not wire shapes

These are Python types in `benchhand_core.jobs`. They cross no process boundary and aren't written to disk, so ADR-0017 doesn't apply. Whatever of them reaches the wire goes through a contract above.

| Entity | Holds | Notes |
| --- | --- | --- |
| `JobSpec` | kind, argv, cwd, env, output path | as today (`service.py:53`) |
| `JobStart` | tool, call arguments, key, kind, `JobSpec` or `WorkSpec` (the launcher builds the `JobWork`), `ResultFinaliser`, and the recovery action for a lost result (`ReRunCall` or none) | what a tool body passes to `JobService.start`; none means "re-run under a fresh key" (FR-032). The service writes the action into the entry's `recoveryAction` at start, so a fresh service answers it (C3) |
| `StartOutcome` | `Started(handle)`, `Replayed(handle)` or `Refused(code, reason, next_action)` | FR-021, FR-022, FR-025, FR-048. `Replayed` carries the handle's status: spec 24 answers `pending` for `queued` or `running`, and `ok` with the handle and a `jobs.result` next action for `succeeded` (critique C4) |
| `JobWork` | identity, provider id or none, `exited()`, `terminate(grace)`, exit status | FR-054, FR-056, research R18. `exited()` decides "done" during a session. Several jobs may share one identity, judged only after a restart. `SupervisedProcess` implements it with no provider id. Work that isn't a POSIX process exits 0 or 1 (FR-058). A `WorkSpec`'s launcher builds the `JobWork` after the `queued` row is committed and read back (FR-050); a built `JobWork` is never passed in `JobStart` |
| `JobKinds` | kind to its generated argument model, its approved executables (for a `JobSpec`) or provider ids (for a `WorkSpec`), whether a re-run is safe, and a factory from validated arguments to `JobSpec` or `WorkSpec` | FR-054, research R13 |
| `FinishedJob` | job id, tool, validated call arguments, final status (`succeeded`, `failed` or `cancelled`), the worker's output unchanged, or none | FR-053 (removed: no redaction), FR-057; spec 011 FR-062 |
| `ResultFinaliser` | `finalise(finished: FinishedJob) -> bytes`, the RFC 8785 bytes of the finalised envelope | FR-057, research R10; spec 011's `CallState.job_finaliser()` builds one per start, and every `JobStart` carries it. Superseded by bhn-3rzy; History: the stub `KeepOutput` returned RFC 8785 JSON of an object holding the final status and the output (null when none), which isn't an envelope |
| `JobJournal` | the `jobs` table over spec 003's database, or unavailable with a reason | research R2, R3, R14 |
| `OwnerState` | `owned`, `orphaned`, `gone`, `unverifiable` | research R6; the fast path for what an answer shows. A transfer needs `JobFence` |
| `JobFence` | the job's lock, always `fcntl.flock` on `.benchhand/jobs/<jobId>.fence`, never spec 003's project lock; `take_exclusive_now()` | FR-014, FR-050; held by the job runner, the worker process, which stays outside the job's process group P, signals it with `os.killpg(P, sig)` and releases the fence only once `os.killpg(P, 0)` raises `ProcessLookupError` (lead decision LD3). Staging removal doesn't take it: it takes the project lock only, after its owner identity check (FR-052; the two-lock order is superseded by ADR-0026) |
| `StagingState` | `complete`, `running`, `stale`, `unverifiable` | research R8; FR-052 |
| `StartReport` | interrupted ids, unverifiable entries, staging folders removed and kept with reasons, the legacy run folder, the journal's availability, entries pruned | replaces `Recovery`; FR-007, FR-035 |
| `ReRunCall` | tool and arguments | the generated `Jobs.Job.ReRunCall`; becomes an envelope next action; FR-012, FR-032 |
| `CheckpointScope` | inputs digest, code digest | FR-040 |
| `CheckpointStore` | `get(scope, unit)`, `put(scope, unit, value)` | `MemoryCheckpointStore` until the fact cache; FR-039 |
| `Checkpoints` | `done(unit)`, `record(unit, value)`, `resumed` | FR-042 |

Known limitation (bhn-mol-zg6.8): `JobWork.terminate(grace)` documents a grace period, but `SupervisedProcess` fixes the TERM-to-KILL escalation at launch. A longer `grace` has no effect on the work. A shorter one can end it early: after `grace` plus five seconds, `terminate` kills the supervisor and the anchor kills the job group.

History: the `JobStart` row named `JobSpec` or `JobWork` as the work. Superseded by bhn-mol-zg6.8: a tool body passes a `JobSpec` or a `WorkSpec`, and the service builds the `JobWork` through the launcher after the `queued` row is committed (FR-050), or in memory for an unkeyed start while the journal is unavailable (FR-007). A busy journal refuses every start (bhn-ewpkx).

## Finding codes

Stable codes in `findings.py`, each under the finding contract's code pattern (`contracts/common/finding.tsp:18`):

| Code | When | Result |
| --- | --- | --- |
| `jobs.unknown_job` | the id is in neither memory nor the journal | `error` |
| `jobs.unknown_kind` | `jobs.start` names an unregistered kind | `error` |
| `jobs.executable_not_approved` | a kind's factory names an executable outside its registration | `refused`, nothing spawned (FR-054) |
| `jobs.provider_not_approved` | a kind's factory returns a `JobWork` whose provider id is outside its registration | `refused`, nothing journaled or run (FR-054) |
| `jobs.kind_requires_own_tool` | `jobs.start` names an `OwnToolJobKind` | `refused`, next action: the kind's tool |
| `jobs.key_conflict` | the key exists with another tool or digest | `refused`, the reason names the key; next action: `jobs.status` of the existing job |
| `jobs.journal_unavailable` | a keyed start while the journal is unavailable | `refused`; next action: the same start with the key once the journal is restored, or `jobs.status` of earlier work; the start without a key only as a separate, named choice (S6) |
| `jobs.journal_busy` | a start waited on or held the writer past its limit | `error` for every start, keyed or not, nothing spawned, and the journal stays on; next action: the same call, once the writer is free (FR-007, FR-050, FR-055) |
| `jobs.start_undetermined` | the commit raised, or the reread after it failed | `error`, nothing spawned; next action: the same call with the same key. A retry spawns a confirmed `queued` row once, or starts fresh when no row exists (FR-050) |
| `jobs.launch_failed` | the worker failed to launch after a confirmed commit | `error`; the row is `failed` with this code, written in its own transaction, and the key starts a fresh run (FR-024, FR-050) |
| `jobs.too_many_running` | `max_running_jobs` jobs already run | `refused`, no row; next action: `jobs.status` of a running job |
| `jobs.arguments_too_large` | superseded: not raised by the service. A call over the chain's argument bound (spec 011 FR-069) never reaches it | none |
| `jobs.owned_elsewhere` | `jobs.cancel` of a job that another live server owns | `refused`, next action: `jobs.status` |
| `jobs.unverifiable` | a job journaled on another host | `error` |
| `jobs.not_finalised` | `jobs.result` of a `queued`, `running` or `interrupted` job | `refused`, next action: `jobs.status`, or the re-run call for `interrupted` |
| `jobs.result_missing` | `jobs.result` of a finished job whose result file is gone | `refused`, next action from the entry's `recoveryAction`: null gives the original inputs under a fresh key, otherwise that action (C3); a fresh service answers it from the journal |
| `jobs.result_changed` | superseded, not raised: a read doesn't compare the result's sha256 with the journal's (FR-032, FR-051). The digest is written at finalisation only | none |
| `jobs.result_too_large` | the finalised result was over the fixed 8 MiB cap and wasn't kept (`resultSha256` set, `resultPath` null), or the file read is over it | `refused`, the content isn't served; the same answer after a restart (FR-055) |

A refusal's finding names a tool argument, not a project file. It needs spec 008's argument finding (plan M9).

## State of one keyed start

```text
jobs.start(kind, arguments, key)
  ├─ kind is an OwnToolJobKind ─────────────────────────── refused: kind_requires_own_tool
  ├─ kind not registered ───────────────────────────────── error: unknown_kind
  ├─ journal unavailable ───────────────────────────────── refused: journal_unavailable
  └─ BEGIN IMMEDIATE; read the row that holds the key's claim; judge it if unfinished
       ├─ no row ───────────────────────────────────────── insert queued with the claim, commit, then B to D ─ pending
       ├─ same tool and digest, queued/running ─────────── commit nothing ─ pending (replayed handle, nothing spawned)
       ├─ same tool and digest, succeeded ──────────────── commit nothing ─ ok (replayed handle, next action jobs.result)
       ├─ same tool and digest, failed/cancelled/interrupted
       │     1. clear the old row's claim (its entry keeps its request key)
       │     2. insert the new row queued with the claim
       │     3. commit, then B to D ─ pending
       └─ other tool or digest ─────────────────────────── refused: key_conflict
     B. reread the new row: queued, this job id, this service as owner ─ confirmed
     C. take the job's fence exclusive without waiting (not free: spawn nothing, start_undetermined)
     D. spawn with the fence's descriptor inherited; then record running and the process in a transaction of its own
     a transaction that fails before its commit rolls back 1 and 2: no new row, the claim back on the old row
     a commit that raised, or a failed reread: nothing spawned ─ error: start_undetermined, retry the same call;
       the retry spawns a confirmed queued row it owns once, or starts fresh when there is no row
     a spawn that fails after B: the row is written failed with launch_failed in its own transaction
```

The service answers `pending` and `ok` as typed outcomes (`Started`, `Replayed` with its status); spec 24 turns them into envelopes. The UNIQUE claim column is checked per statement, so step 1 comes before step 2. No worker exists until B confirms the row, so a commit that rolled back can't leave one running (FR-050). From D on, the worker holds the fence, so another service replays the row as `pending` and transfers nothing until the fence is free (FR-014).
