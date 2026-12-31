<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Job contract

Decisions: [ADR-0017](../adr/0017-contracts.md), [ADR-0023](../adr/0023-storage-layout.md), [ADR-0024](../adr/0024-settings-tunable-limits.md), [ADR-0026](../adr/0026-threat-model.md). Schema: [`job.schema.json`](../../packages/benchhand-contracts/src/benchhand_contracts/schemas/jobs/job.schema.json), generated from [`contracts/jobs/job.tsp`](../../contracts/jobs/job.tsp). The schema is the source of truth for the shapes of a job handle, a journal entry and the job settings, and for the lists of own-tool kinds and setting defaults. This page states the rules a schema can't hold. Its sources are [spec 004](../../specs/004-jobs/spec.md), its [data model](../../specs/004-jobs/data-model.md), its [research](../../specs/004-jobs/research.md) and the code in `benchhand_core.jobs`.

The page has two parts, and a reader must not mix them:

1. [What the code does](#part-1-what-the-code-does). Each statement cites the file and line it describes. Source paths below `jobs/`, `middleware/` or `storage/` are under `packages/benchhand-core/src/benchhand_core/`.
2. [The contract the specs require](#part-2-the-contract-the-specs-require). No code builds it yet. Each item names the bead that builds it. Until that bead lands, nothing in this part is true of the running code.

The last section, [the handle's budget](#the-handles-budget), describes a constant that exists and its size. The cut's use of it is Part 2's.

## Part 1: What the code does

`JobService` keeps each job of its session in memory and journals it through `JobJournal` (`jobs/service.py:215-243`). Every answer about a job of this session comes from memory. A job of another service is answered from its row.

### The service

- `JobService.start(start: JobStart)` takes the tool, the call's arguments with the key included, a `JobSpec` and a recovery action (`jobs/service.py:93-104,256-272`). It builds a `queued` `JobJournalEntry` (`jobs/service.py:280-310`):
  - the key is the arguments' `idempotency_key`;
  - `inputsDigest` is `arguments_digest(arguments, "idempotency_key")`;
  - `host` and `owner` are this host and this process;
  - `logPath` is `.benchhand/logs/jobs/<jobId>.log`;
  - `resultPath` and `resultSha256` are null.
- The start commits that entry in one `JobJournal.start()` transaction and reads it back with `confirm_queued` before the spawn. It takes no job fence. A journal that is off leaves an unkeyed, unordered job in memory only; a keyed start, or an unkeyed `model.build` of a version, spawns nothing then and raises `JournalUnavailableRefusal` (the key table below). A busy journal refuses every start, keyed or not: it raises `JournalBusy`, nothing is spawned or registered, and the start answers `jobs.journal_busy` with the same validated call as its next action. A job whose row the journal never took would lose its record at a restart, so none runs. The deferred write of a busy journal is for a job that already exists, such as its outcome, never for a refused start.
- A keyed start looks up the row that holds its key's claim inside that transaction and follows the key table below (`jobs/keys.py`). A claim row that fails a read rule raises `RecordError` and leaves no row.
- A commit that raised, or a reread that failed, raises `StartUndetermined`, code `jobs.start_undetermined`, whose `retry` is a `ReRunCall` of the same call with its key. Nothing is spawned, and the service keeps the start as unconfirmed (`jobs/service.py:153-164,381-400`; `jobs/journal.py:161-171`). Each later call, after it writes the queued writes, rereads the row of each unconfirmed start with `JobJournal.reread`, a direct read of the file (`jobs/service.py:469-505`; `jobs/journal.py:776-784`):
  - a `queued` row of that job, owned by this service, is spawned once;
  - no row, or any other row, drops the start;
  - a read that fails again keeps the start unconfirmed;
  - a journal that is off drops it.

  A retry of the same call (the same tool and the same canonical arguments digest, the key included) answers the spawned job's handle, whichever call spawned it, raises `StartUndetermined` again while the start is unconfirmed, and starts fresh once the start is dropped (`jobs/service.py:322-347`). `close` drops unconfirmed starts without spawning them, and a committed row of one stays `queued`.
- After the spawn, the start records `running` with the process identity (`jobs/service.py:323-349`). A spawn that fails records the row `failed` with the error `jobs.launch_failed: ...` and raises what `subprocess` raised. A refused path or kind leaves no row.
- The worker writes its result to `JobSpec.result_path`. The default is `.benchhand/logs/jobs/<jobId>.output.json`, which the start doesn't create. The log, the folder and the output keep the default modes. The service writes nothing under `.benchhand/runs/`.
- Construction opens and prunes the journal and returns a `StartReport` (`jobs/service.py:106-127,245-253`). The report holds the journal's off reason, the pruned job ids, the jobs database's findings, and a leftover `.benchhand/runs/` named with the action to delete it. The service never reads or deletes that folder, and it judges no row at start.
- Reaping records the final status, exit code and error text (`jobs/service.py:466-485,199-212`). The outcome is the job's state at once. A write the journal can't take waits in the journal's queue, or in the service when that queue is full. Each later call writes it first (`jobs/service.py:352-372`). Reaping also finalises the job, which reads the worker's output once (see The finaliser seam).
- Progress is held in memory only. A row has no progress (`jobs/service.py:441-463`). `list_jobs` lists this session's jobs (`jobs/service.py:395-399`).
- `cancel` of a job of another service judges its row's owner and supervisor and signals nothing. A row whose owner is `orphaned` or `gone` is written `interrupted` and answers that. A live owner raises `OwnedElsewhere`, code `jobs.owned_elsewhere` (`jobs/errors.py:45-53`; `jobs/service.py:984-995`).
- `result` and `read_result` serve the worker's own output file, not the kept result, only for a `succeeded` job of this session. `job_result` (below) serves the kept result. The fixed 8 MiB cap (`RESULT_MAX_BYTES`, `jobs/limits.py:42-44`) is checked when the result is read, and a file over it raises `JobResultTooLarge` (`jobs/service.py:401-439`). A worker output over the cap isn't read at the reap: a job that exited 0 ends `failed`, with an error that names the cap, and its finaliser gets no output (`jobs/service.py`, `_worker_output` and `_output_over_cap`). So `result` and `read_result` meet a file over the cap only when it grew after the reap.
- A failure is a Python exception: `UnknownJob`, `JobNotSucceeded`, `RecordError` for a row that fails a read rule, `JobResultTooLarge`, and the journal's `JournalError` subclasses (`jobs/errors.py:10-29`; `jobs/service.py:374-386`). `JobResultTooLarge` and `StartUndetermined` have a stable code, `jobs.result_too_large` (`jobs/errors.py:26-29`) and `jobs.start_undetermined` (`jobs/journal.py:161-171`). The four exceptions of the kind checks below (`jobs/errors.py:55-97`), and the key table's `KeyConflict`, `jobs.key_conflict`, and `JournalUnavailableRefusal`, `jobs.journal_unavailable` (`jobs/keys.py`), have one too. The operations below answer the other codes they reach.
- `JobKinds` holds the kinds that `jobs.start` runs (`jobs/kinds.py:53-124`; FR-048, FR-054). Host code registers each `JobKind`. A registration holds the arguments model, a generated `ContractModel`, and whether a re-run is safe (`repeatable`). It also holds a factory from the validated arguments to a `JobSpec` or a `WorkSpec`, and the executables or provider ids that the factory may name. A kind that isn't repeatable also holds its `recovery_action`, the originating tool's call, which `start_of` passes on so each of its rows records it (FR-032). A repeatable kind holds none, and its rows record null. Registering a kind of `OwnToolJobKind`, a name twice, a kind that isn't repeatable without a recovery action, or a repeatable one with one raises `ValueError`. Phase 2 registers no kind, and no tool is wired to it. `JobKinds.start_of` runs these checks in order and returns the `JobStart` that the service runs. Its arguments are the `jobs.start` call's: `kind`, `arguments` and the key. Each check raises before anything is journaled or spawned:
  1. A kind of `OwnToolJobKind` raises `KindRequiresOwnTool`, code `jobs.kind_requires_own_tool`. Its message names the kind and the tool, and its `next_action` is a `ReRunCall` of that tool with the kind's arguments.
  2. An unregistered kind raises `UnknownKind`, code `jobs.unknown_kind`.
  3. Arguments that fail validation against the kind's model raise pydantic's `ValidationError`.
  4. A command whose first argument isn't one of the registration's executables raises `ExecutableNotApproved`, code `jobs.executable_not_approved`.
  5. A `WorkSpec` whose `provider_id` isn't one of its providers raises `ProviderNotApproved`, code `jobs.provider_not_approved`. The check approves the declared `provider_id`. A factory that builds work for a provider other than the one it declares is a host bug, and this check doesn't catch it.
  6. A working folder that resolves outside the project root, a factory result of another kind, or an empty command raises `ValueError`.

  A kind's command runs as an argument vector without a shell. Its environment holds the service's variables and then the factory's `env`, both limited to the names in `INHERITED_ENVIRONMENT` and the registration's `env_names`, then `BENCHHAND_JOB_ID` and `BENCHHAND_JOB_RESULT` (`CommandLauncher.env_allowlist`, `jobs/process.py:157-180`). `env_names` defaults to empty and extends the allowlist for that kind only.
- A `JobStart` built without `JobKinds` is run as given. The service bounds a job's log while the job runs: the supervisor copies the worker's stdout and stderr through one pipe into the log, writes the first `log_max_bytes` bytes (`JobService(log_max_bytes=...)`, default 16 MiB, an int of at least 1 or `ValueError`), then one line `benchhand: log truncated at <N> bytes`, and reads and discards the rest so the job runs to completion (`jobs/supervisor.py`, `_copy_bounded`). Nothing is masked.

### The operations (`bhn-rgjg`)

`jobs/operations.py` holds the operations behind `jobs.start`, `jobs.status`, `jobs.cancel` and `jobs.result` (FR-046, FR-047, FR-049; critique C3, C4, C8). The service raises; each operation returns a typed outcome instead. Its finding has the finding table's code, severity `error`, and the called tool as its subject (`jobs/operations.py:264-266`). An exception that isn't a case of that table, such as a `JobStart` the host built wrong, still raises. Spec 24 turns the outcomes into envelopes.

- `start_job(service, start)` wraps `JobService.start_or_replay`, which returns the handle and whether an earlier call started that job (`jobs/service.py:515-552`). It answers `Started`, `Replayed` or `Refused` (`jobs/operations.py:139-145`). `Replayed.status` is the handle's: spec 24 answers `pending` for `queued` or `running`, and `ok` with a `jobs.result` next action for `succeeded`. The job of an earlier unconfirmed start of the same call is `Replayed` too, once a retry's reread confirms and spawns it.
- A launch that fails after the row was committed is classified where the service launches. `start_or_replay` raises `LaunchFailed`, code `jobs.launch_failed`, with the job's `failed` handle and what the launch raised: a launcher's `OSError`, or an identity probe's `Unsupported` during startup (`jobs/errors.py:55-67`). A retry whose earlier unconfirmed start's job failed to launch raises it too. `start_job` answers it as `Refused`, and `JobService.start` still raises the launch's own error, or answers the failed handle on such a retry.
- `start_kind_job(service, kinds, request)` is the `jobs.start` call: `JobKinds.start_of` on the `JobStartInput`, then `start_job` (`jobs/operations.py:148-165`). Arguments that the kind's model refuses are an `error` with `chain.validation.argument_invalid`. Its message names each failing field, never its value.
- `job_status(service, job_id)` answers `Answered` with the handle. An `interrupted` job also carries its `ReRunCall` (`jobs/operations.py:168-173,186-189`).
- `cancel_job(service, job_id)` answers `Answered` from `JobService.cancel`: `cancelled` for a job it stopped, and the recorded status for one that had already ended, so a second cancel answers the same. Another live server's job is `Refused` with `jobs.owned_elsewhere` and a `jobs.status` next action (`jobs/operations.py:176-183`).
- `job_result(service, job_id)` answers `Delivered` with the `JobResult` payload: the job's handle and its kept result (`jobs/operations.py:145-154,204-211`). `JobService.kept_result` reads `.benchhand/logs/jobs/<jobId>.result.json` for a `succeeded`, `failed` or `cancelled` job (`jobs/service.py:363-407,951-975`). The row tells it only whether the result was kept. The open doesn't follow a link and doesn't block, and the file must be a regular file within the fixed 8 MiB cap. Its sha256 isn't compared with the row's, and nothing is finalised again, so each lookup returns the bytes the file holds, after a restart too. The refusals (`jobs/errors.py:47-81`):
  - a `queued`, `running` or `interrupted` job gives `jobs.not_finalised`, with `jobs.status` of the job, or for an `interrupted` one the call that started it;
  - a finalised result over the cap, whose row has `resultSha256` and no `resultPath`, or a kept file over the cap gives `jobs.result_too_large`;
  - a kept result that is gone, a link, not a regular file, unreadable or not a JSON object, or that was never written, gives `jobs.result_missing`. Its next action is the row's `recoveryAction`. When that is null, the action is the original call with the idempotency key `rerun-<jobId>`, so each lookup names the same fresh run.
- Each lookup answers `Unknown` (`jobs.unknown_job`) for an id in neither memory nor the journal. While the journal is off, the message says the journal is unavailable (research R7; `JobService.journal_off_reason`). They answer `Unverifiable` (`jobs.unverifiable`) for another host's job or a row that fails a read rule (`jobs/operations.py:192-205`).
- `Refused.status` is the table's result. It is `refused` for the kind refusals, `jobs.key_conflict`, `jobs.journal_unavailable`, `jobs.log_folder_refused`, `jobs.owned_elsewhere` and the three `jobs.result` refusals, and `error` otherwise (`jobs/operations.py:55-66,208-226`). Its `next_actions` are the refusal's own, the own tool of `jobs.kind_requires_own_tool`, and the same call for `jobs.start_undetermined`. A journal write that failed and rolled back, with the journal still on, is `jobs.journal_busy`. Any other exception isn't a case of the table and raises, such as an `OSError` raised while `cancel_job` stops a running job's work.

### The journal row

The journal is the `jobs` table of `.benchhand/jobs.sqlite` (`jobs/database.py`, `JOBS_STATEMENTS`). One row has five columns:

- `job_id`, `status` and `finished_at` are projections of the entry that SQL indexes. `journal.py` takes them from the validated entry on every write (`jobs/journal.py:356-380`). An update locates the row by `job_id` and rewrites `status`, `finished_at` and `entry` only (`jobs/journal.py:450-459`).
- `entry` is the JSON of one `JobJournalEntry`, the row's one shape (ADR-0017).
- `claim_key` is UNIQUE and nullable. It holds the key that the row claims, and it isn't a projection of `idempotencyKey`.

### The admission order

`job_admissions`, beside `jobs` in the same file, holds one row per start: the job id and its `seq`, an `INTEGER PRIMARY KEY` that the start transaction gives the row it inserts (`jobs/journal.py`, `StartTransaction`). `seq` is the order the journal admitted its rows in, which neither a clock nor a job id gives: a clock steps back, and two ids of one millisecond have no order. The journal creates the table when its first connection finds none, so a file an earlier build wrote still opens. A row the handoff copied from spec 003's database, or that an earlier build wrote, has no `seq`, and counts as admitted before every row that has one. The `jobs` table's statements don't change, so `schema_mismatch` doesn't look at `job_admissions`. M3.8's build facts read the newest admitted `model.build` of a version by it (`JobJournal.newest_committed`, bead `bhn-ni4ib.9`).

The entry's `idempotencyKey` is the request key: the key the job was started with. The claim and the request key are kept apart (critique C1):

- the entry keeps its request key for good, so a finished job's id still answers with the key it ran under;
- the claim names the one row that a start with the key is judged against, and it can move to a fresh run (the claim move below).

### Row rules

`RowRule` (`jobs/journal.py:118-130`) names each rule. A write checks the write rules before it changes a row. A read of a row checks the read rules. A write that the journal queues (see below) is checked against the job's latest queued write when it is accepted, and against the stored row when it is written.

| Rule | Fails when | Checked on | Code |
| --- | --- | --- | --- |
| Valid entry (`valid_entry`) | the `entry` bytes aren't UTF-8 JSON that validates against `JobJournalEntry`, or nest deeper than the chain's argument depth plus the entry's own two levels | write, read | `jobs/journal.py:88-90,344-353,367-380,404-411` |
| Columns agree (`columns_agree`) | `job_id`, `status` or `finished_at` differs from the entry, or `claim_key` is set and differs from the entry's `idempotencyKey` | read; write, for the claim | `jobs/journal.py:404-419,450-456` |
| Request key fixed (`request_key_fixed`) | a write would change the `idempotencyKey` of an existing entry | write | `jobs/journal.py:442-447` |
| One live claim (`one_live_claim`) | a second row would hold the same `claim_key` | write | `jobs/journal.py:577-585` |
| Final stays final (`final_stays_final`) | an update would move a final status (`succeeded`, `failed`, `cancelled`, `interrupted`) to another | write | `jobs/journal.py:82,442-447` |

A start inserts only a `queued` entry (`not_queued`). A change to a row needs a row that passes the read rules (`no_row`, `row_unverifiable`), and an insert needs a job id that has no row yet (`duplicate_job`) (`jobs/journal.py:430-439,547-557,577-585`).

A row that fails a read rule is unverifiable. `JobJournal.read` returns an `UnverifiableEntry`, which names the rule and gives the job id only when it matches `JobId`, and leaves the row as written (`jobs/journal.py:177-182,404-419,657-667`; FR-016). Pruning keeps such a row and reports it too (`jobs/journal.py:467-481`).

### Claim lookup

`StartTransaction.claim_holder(key)` selects the row whose `claim_key` is `key`. It returns the row's entry, an `UnverifiableEntry` when the row fails a read rule, or `None` (`jobs/journal.py:559-567`). A caller has to handle all three. The service's keyed start follows the key table below. The journal decides nothing from it.

### The claim move

SQLite checks a UNIQUE column per statement, so the old claim must go before the new one arrives. `StartTransaction.insert_queued(entry, move_claim_from=...)` does both inside one `BEGIN IMMEDIATE` transaction, in this order (`jobs/journal.py:547-557,587-593`; spec 004 FR-028, FR-050):

1. Clear the old row's `claim_key`. Its entry keeps its request key. The journal refuses the clear (`claim_not_movable`) unless the old row holds that claim, ended `failed`, `cancelled` or `interrupted` (`_CLAIM_MOVES_FROM`, `jobs/journal.py:85`), and has the same tool and inputs digest as the new entry (`same_request`, `jobs/journal.py:509-511`).
2. Insert the new row as `queued`, with the claim, the key in its entry and no process.

A step that fails spoils the transaction: every later step raises the same error, and leaving the block rolls back all of it, even when the block caught the error (`jobs/journal.py:518-575`). So a refused insert never commits a claim that it cleared first.

`same_request` stays the journal's own guard under the key table (`jobs/journal.py`, `same_request`). It isn't the key table.

### The key table (`bhn-55v`)

`key_outcome` in `jobs/keys.py` looks research R5's table up for the row that holds the key's claim (`KEY_TABLE`). A claim holder of another tool or digest is refused with `jobs.key_conflict` before anything is written. Before the start transaction, the service judges a claim holder of the same request that has no finish, as it judges any row of another service (research R6). The owner probe runs outside the transaction, so it never holds the writer (FR-055). Inside the transaction the service reads the holder again. When the holder's owner was `orphaned` or `gone`, as every recovery path judges it (FR-011), and the row still has the same job, status and process, the service writes it `interrupted` in that transaction. A holder that changed takes the table as it now reads, and the next start judges it again. A holder whose owner is live or of another host stays as written and replays.

| Row that holds the claim | Same tool and same inputs digest | Any other tool or digest |
| --- | --- | --- |
| none | start; insert the new row with the claim | start; insert the new row with the claim |
| `queued` or `running` | replay: return that job's handle, start nothing | refuse with `jobs.key_conflict` |
| `succeeded` | replay: return that job's handle; start nothing | refuse with `jobs.key_conflict` |
| `failed`, `cancelled` or `interrupted` | start fresh: the claim moves from the old row to the new one (the claim move above) | refuse with `jobs.key_conflict` |

A lookup goes through the claim column, so an old row that gave up its claim, which still carries the key in its entry, is neither replayed nor in conflict. A key with no row, pruned or lost with a rebuilt database, starts a new job (FR-027).

- `KeyConflict`, code `jobs.key_conflict`, names the key and the job that holds its claim. Its `next_actions` holds one `EnvelopeNextAction`: `jobs.status` of that job. Nothing is journaled or spawned.
- `JournalUnavailableRefusal`, code `jobs.journal_unavailable`, refuses a keyed start while the journal is off (FR-025, security review S6), and an unkeyed `model.build` of a version, which every session's reader orders by its admission (bhn-0yt90). Its message names the jobs database path and the off reason. Its `next_actions` are, in order:
  1. the same start with the same key, whose reason names the off reason and the jobs database path, and says to fix that cause, open a new session, then retry with the same key (this session's journal stays off);
  2. only when this session holds a running job started with the key, `jobs.status` of the latest such job;
  3. the start without the key, as a separate choice whose reason says it can run the work twice.

  The first and last have `needs_user` true. An unkeyed `model.build` of a version has the first only, without a key in its reason. Any other unkeyed start still runs from memory (assumption A-5).

Spec 24 turns these answers into envelopes. The service returns the replayed handle and raises the two refusals.

### Commit and confirmation

`JobJournal.start()` flushes the queued writes, takes the writer, runs the block, and commits under `writer_hold_ms` (`jobs/journal.py:698-723,776-791`):

- A block that raises, or whose step failed, rolls back, and the claim is where it was.
- A hold that passed before the commit rolls back, and the journal raises `JournalBusy`.
- A `COMMIT` that the deadline interrupted, whose rollback is confirmed, raises `JournalBusy`. Any other `COMMIT` failure raises `StartUndetermined`: the row may or may not exist.
- The hold is cooperative once the commit's I/O starts: SQLite writes and syncs the WAL to its end, so a commit begun just before the deadline may end after it (`jobs/journal.py:497-502`). Spec 004 FR-055 words the hold as a rollback deadline, and the code can't keep that wording for such a commit.

`JobJournal.confirm_queued(job_id, owner)` reads the committed row back with `JobJournal.reread`, directly from the file, outside any transaction and never from the queue. The row must be `queued`, of `job_id`, with `owner` as its owner (`confirms_start`). Anything else, a failed read included, raises `StartUndetermined` (`jobs/journal.py:513-523,764-784`). `reread` itself returns the row, an `UnverifiableEntry` or `None`, and raises the journal's error when the read fails. Nothing in the journal spawns: the caller spawns only after a confirmation.

### Reads, queued writes and pruning

- `JobJournal.read(job_id)` returns `None` for an id that doesn't match `JobId`, before it flushes anything. For any other id it flushes the queue. A job with a queued write then answers that latest queued entry, with no SQL read. Otherwise it reads the row (`jobs/journal.py:657-667`).
- `JobJournal.write(entry)` writes `running` with its process, or a final status. Contention or a failed write queues the write, in order, for the next call. The queue holds `queue_max` writes, a constructor argument whose default is 256 (`JOURNAL_QUEUE_MAX`). With that many queued, a write first tries to flush the queue. It raises `JournalBusy`, and every queued write stays, only when it still has to be queued and the queue is still full. An identical repeat of the job's latest queued write is accepted even then, and adds nothing (`jobs/journal.py:101-103,600-612,669-696,804-816`).
- `JobJournal.flush()` writes the queued writes, first in first out, and returns False when contention stopped it (`jobs/journal.py:648-656`). The service calls it at the start of each call.
- A queued write that a row rule refuses when it is written is reported in `refused_writes` (`jobs/journal.py:185-190,804-816`).
- `JobJournal.open()` and `JobJournal.prune()` delete the final rows whose `finishedAt` is older than `journal_retention_days`. Then, while more than `journal_max_rows` final rows are left, they delete the oldest final rows by `finishedAt` as a time. The cap counts final rows only, so a queued or running row takes no place under it and is never pruned. Rows that finished in the same second go in the order they turned final: a write that makes a row final moves it to the end of the rowid order, and the prune keeps the row that finished last. A prune that passes neither limit stops after one count, before it takes the writer or sorts a row. The prune reads each candidate's entry only when it deletes or reports that row. They return the deleted job ids. A final row that fails a read rule is kept and reported (`jobs/journal.py:463-530,724-730,851-861`). The prune also keeps the attempts' order the service names (`JobService`, `ORDERED_ATTEMPTS`: a `model/build` by its `version`): it never deletes the newest admitted row of one version while an older row of that version stays, so the table may stay over `journal_max_rows` by those rows until the older ones go. A deleted row's `job_admissions` row goes with it.
- The service prunes at its start, after it writes the abandoned rows `interrupted`. Each final write it commits or queues makes a prune due:
  - a reaped job's final row, or a launch failure's;
  - a row that a status ask or a cancel writes `interrupted`;
  - an old claim holder that a start writes `interrupted`.

  The service prunes after that write, outside any start transaction, and at the start of each later call while the prune is due (`jobs/service.py`, `_open`, `_write`, `_claim`, `_finish`, `_spawn`, `_asked`, `_cancel_unowned`, `start_or_replay`, `_catch_up` and `_prune_after_final`). A journal that is busy or off prunes nothing then, and the prune stays due until one runs.
- The service deletes each pruned row's files by job id under `.benchhand/logs/jobs/`: `<jobId>.log`, `<jobId>.output.json` and `<jobId>.result.json`, each with a plain unlink. A link there is skipped. A failed delete leaves its file, and the prune goes on. A result path that the caller chose isn't touched (`jobs/service.py`, `_delete_job_files`).

### The jobs database

`JobsDatabase` is the protocol through which the journal opens its connection (`jobs/journal.py`). `JobsDatabaseFile` implements it (`jobs/database.py`) over `.benchhand/jobs.sqlite`, a file that holds the `jobs` table alone (design-v8.7 §13 `jobs/`, INV-8). Each `connect` gives the journal a connection of its own:

- `.benchhand` must be a folder, not a link. `jobs.sqlite` and its `-wal`, `-shm` and `-journal` sidecars must each be absent or a regular file there. A link is `unsafe_file`, and another kind of entry, such as a FIFO, is `cannot_open`, before SQLite opens anything.
- The file opens in WAL mode with `synchronous=FULL`. A `quick_check` past its deadline is `JournalBusy`, and the file stays.
- A file without a `jobs` table gets one. A `jobs` table with other statements is never dropped: the journal is off with `schema_mismatch`, and the file stays as it is.
- A read-only file or folder is `read_only`. Any other failure to open is `cannot_open`.
- Every opener checks the names and opens the file under the open gate, a `flock` on `.benchhand/` held shared, and a reset holds it exclusively from its second diagnosis until the fresh file is open, so no opener checks or opens a name while a reset moves it. It is the gate spec 003's state database takes on the same folder. Journal writes never take it. A gate held past the open's wait is `JournalBusy`.
- A file SQLite reports corrupt or not a database, sidecars left without their database, or a `quick_check` that fails again on a fresh connection under the project lock and whose file then reads back whole are moved aside to `jobs.sqlite.corrupt-<UTC stamp>`, each sidecar under its own suffix, and a fresh file starts. SQLite reports some read failures as `quick_check` rows, so a file that doesn't read back is kept, and the journal is off with `cannot_open`. The move runs only under the project lock that the service's `project_lock` takes and the open gate. It holds the file in SQLite's exclusive locking mode while it moves it, which another connection, a reader or an idle one included, refuses: such a file stays and the journal is busy. Every destination is checked before the first rename, so a name already taken moves nothing, and the journal is off with `cannot_open`. Then the reset's intent, `.benchhand/jobs.reset`, which names the kept copy, is written and synced. It is removed only once the reset has reported the copy and opened a fresh file, so an opener that finds it, after a kill at any point past the first rename, finishes the renames, reports the copy's jobs, and only then removes it. An intent whose copy was never made is removed; one that can't be read reports `jobs.journal_reset` against `.benchhand/jobs.reset`. A lock held past its bound is `JournalBusy`; with no `project_lock`, the journal is off with `torn` and the file stays.
- The first open of `jobs.sqlite` takes over the jobs and claims of spec 003's `.benchhand/state.sqlite`, where the journal was before M3.7, committed to the file or still in its WAL (`jobs/handoff.py`). It copies the `jobs` table's rows in the `BEGIN IMMEDIATE` transaction that settles the table, a row whose id or claim the file holds already passed over, and marks the file with `PRAGMA user_version = 2` in that transaction. A kill before the commit leaves neither, so the next open copies again, and a marked file never reads `state.sqlite` again. Once the transaction commits, the marker `.benchhand/jobs.handoff` records the identity of the `state.sqlite` handed off (device, inode, size and modification time, one line, written whole and synced). A reset moves `jobs.sqlite` aside and leaves the marker, so the fresh file takes over nothing while the marker names the same `state.sqlite` by device and inode: a claim the journal pruned since stays retired. A marked file with no matching marker gets one at its next open. A marker that can't be read hands off nothing and reports `jobs.journal_reset` against `.benchhand/jobs.handoff`. The state database is opened read-only and closed without a checkpoint, so its file and its WAL keep every byte; no other table moves. One with no `jobs` table, or one defined otherwise, hands off nothing. One whose damage stops the read hands off what was read and reports `jobs.journal_reset` against `.benchhand/state.sqlite`, which keeps the rest.

A move-aside reports `jobs.journal_reset`, which names the kept copy, and so does the next open that finishes a move a kill cut short, once the copy it makes whole, read with its WAL, holds jobs or can't be read, and `JobsDatabaseFile` keeps it until taken. `JobService.take_findings()` returns the findings recorded since the last take and clears them. The start takes once into `StartReport.findings`, so the report stays a snapshot of the start. When a lock blocks the start and a later reconnect resets the file, its finding waits for the next `take_findings()`.

The open writes, settling the table under `BEGIN IMMEDIATE`, before it returns a connection. A service that hasn't opened the journal yet therefore gets `JournalBusy` from `status` or any other read while another writer holds the file past `writer_wait_ms`, though a WAL read alone would succeed. No journal write takes the project lock: SQLite's write lock serialises them (INV-11).

### The inputs digest function

`arguments_digest(arguments, idempotency_key_field)` in `middleware/digest.py:37-42` is the sha256 of the arguments in RFC 8785 (JCS) canonical JSON, less one top-level field. It leaves out only a top-level field of that name, and a nested field of the same name stays in. The audit and provenance middleware call it (`middleware/audit.py:258`; `middleware/provenance.py:138`), and so does the job service's start (`jobs/service.py:280-310`).

### Storage the code supplies

- `jobs/paths.py` gives the job service's own paths: `.benchhand/jobs.sqlite`, `.benchhand/logs/jobs/` and `.benchhand/tmp/`. `jobs/` imports neither `storage.layout` nor `storage.state`, which an import contract in `pyproject.toml` holds.
- The project lock is the store lock of `storage/lock.py`, `hold_store_lock(common_dir, project_id)`, which the caller passes to `JobService` as `project_lock`.

### Fixed values

Two values are fixed and aren't settings: the result cap, 8 MiB (`jobs/limits.py:42-44`), enforced at the reap and on result reads as above, and the handle's budget (`jobs/limits.py:46-48`; the last section). `JobService.start` takes a `JobStart` and checks no argument size (`jobs/service.py:256-272`).

## Part 2: The contract the specs require

Nothing below is true of the running code. Each item names the bead that builds it and the requirement it comes from.

| Item | Requirement | Bead |
| --- | --- | --- |
| The job fence and the job runner of FR-050 steps 3 and 4 | FR-014, FR-050 | descoped by the owner security cut (§5); `bhn-f2f5` for interrupted judging |
| Owner judgement and the `interrupted` answer | FR-011 to FR-018 | `bhn-f2f5` |
| Inputs digest in the journal entry (written by the service cutover; the key table compares it) | FR-020, FR-049 | `bhn-5qa`, `bhn-55v` |
| Staging judgement and removal | FR-033 to FR-038, FR-052 | built by `bhn-mol-zg6.1` in `jobs/staging.py` |
| Garbage collection that a leftover staging folder doesn't block | spec 003 FR-022 | spec 003 T019 (it doesn't call `staging_state` and doesn't wait for `bhn-mol-zg6.1`) |
| Finaliser protocol | FR-057 | `bhn-dpom` |
| Finalise at reap, the kept result file | FR-049, FR-051 | `bhn-mol-zg6.3` |
| Result reads of the kept file | FR-051, FR-055 | `bhn-mol-zg6.4` |
| `CallState.job_finaliser()`, spec 011's finaliser | spec 011 FR-062 | `bhn-zjg6` |
| Each start carries the finaliser of its call; `KeepOutput` is gone | spec 011 FR-062 | `bhn-3rzy` |
| The old row's kept result stays retrievable after a failed start | FR-024, FR-051 | `bhn-mol-zg6.4` |
| A start's argument size is the chain's bound; the job-specific bound is retired | spec 011 FR-069 | `bhn-bfou` |
| The cut reserves `JOB_HANDLE_MAX_BYTES` | spec 011 FR-063 | `bhn-ozek` |
| Findings, per code | the findings table below | the beads named there |
| Settings behaviour: running jobs, log, retained rows | FR-049, FR-055 | `bhn-bfou`, `bhn-mol-zg6.6` |

### The key table with the job fence (`bhn-55v`)

Superseded by the owner security cut (§5), bhn-55v: Part 1's key table is built, and it takes no job fence. A claim holder with no finish is judged by its owner's processes, as every row of another service is. The `jobs.result` next action of a succeeded replay belongs to the envelope (spec 24).

History:

A keyed start looks up the row that holds the key's claim (`claim_holder`, above). It judges that row first when it has no finish (research R6). An unfinished row counts as `interrupted` for this table only once the judging service holds the row's job fence, `.benchhand/jobs/<jobId>.fence`, exclusive and taken without waiting (spec 004 FR-014). With the fence held elsewhere, the row counts as `queued` or `running` and replays, so the claim never moves off a row whose worker may live.

A fence is necessary and not sufficient:

- a live owner is never interrupted, on the same host or another live server of the project (FR-013);
- a row written on another host can't be transferred, even when the service holds its fence: it stays unverifiable (FR-016);
- a claim lookup that returns an `UnverifiableEntry` isn't a valid row and isn't an empty claim. The start refuses and names the rule;
- only the owning service resolves its own unconfirmed start (below), and another service replays the row as `pending` until it holds the fence (FR-050).

| Row that holds the claim | Same tool and same inputs digest | Any other tool or digest |
| --- | --- | --- |
| none | start; insert the new row with the claim | start; insert the new row with the claim |
| `queued` or `running` | replay: return that job's handle, start nothing | refuse with `jobs.key_conflict` |
| `succeeded` | replay: return that job's handle, with a `jobs.result` next action; start nothing | refuse with `jobs.key_conflict` |
| `failed`, `cancelled` or `interrupted` | start fresh: the claim moves from the old row to the new one | refuse with `jobs.key_conflict` |

This table amends research R5. R5 looked a key up in the entries. A lookup goes through the claim column, because an old row that gave up its claim still carries the key in its entry. A start skips that row: it neither replays it nor conflicts with it. The `jobs.key_conflict` reason names the key, and its next action is `jobs.status` of the claiming job.

`same_request` in the journal (Part 1) stays a guard under this table, and the move itself is the one Part 1 describes.

### The inputs digest in the journal entry (`bhn-5qa`, `bhn-55v`)

`inputsDigest` is the sha256 of the starting call's arguments in RFC 8785 canonical JSON, with the idempotency key field left out (spec 004 FR-020; research R4; lead decision 004-Q5). For `jobs.start` the digested object holds the kind and the arguments, which is the call without `idempotency_key`. The service cutover (`bhn-5qa`) gets it from `arguments_digest(arguments, idempotency_key_field)` (Part 1) and writes it in the entry. The key table (`bhn-55v`) compares it. The key has to stay out of the digest, or a retry under a new key would never match its first run.

The tool is compared on its own, beside the digest. Two tools that share arguments and a key never replay each other's job.

A journal digest and the audit's arguments digest of the same call agree, because both come from that one function (spec 011 FR-049). `fingerprints.digest` of the evidence service sorts keys in plain JSON, which is another rule, and doesn't apply. A value outside the I-JSON domain of RFC 8785 raises `rfc8785.CanonicalizationError`. The validation step of the chain refuses such a value before the digest sees it.

### The launch sequence (`bhn-10c0`)

The start runs steps 1 and 2, the claim lookup and move, `jobs.start_undetermined` and `jobs.launch_failed` as Part 1 describes. What Part 1 doesn't do is the job fence and the job runner below.

Superseded by the owner security cut (§5), bhn-10c0: the start takes no job fence, and the worker stays the supervisor of `jobs/process.py`, which stops the job's group with TERM, then KILL after the grace period. Interrupted judging is `bhn-f2f5`'s.

History: the service was to run all of these steps, in this order (FR-050):

1. One start transaction: claim lookup, the claim move when the key table says so, and the insert of the `queued` row. Commit.
2. Confirm the commit by a reread. It must show this job id, `queued`, and this service as the owner.
3. Only then take the job's fence, exclusive and without waiting, creating `.benchhand/jobs/<jobId>.fence`.
4. Spawn the worker with the fence inherited, then record `running` and the process in a transaction of its own.

The failure rules:

- A transaction that fails before its commit rolls back both writes, and the start answers an error. The claim is back on the old row, and the old row's kept result stays retrievable (FR-024).
- The commit outcomes exclude each other (`jobs/journal.py:776-791`):
  - a `COMMIT` that the `writer_hold_ms` deadline interrupted, whose rollback is confirmed, answers `jobs.journal_busy` and spawns nothing (FR-055);
  - any other commit that raised, and a reread that failed, answers `jobs.start_undetermined` and spawns nothing. The service keeps the job id as an unconfirmed start. The owning service resolves it on a retry of the same call, or at its next journal access. It spawns a confirmed `queued` row that it owns, once, through steps 3 and 4. With no row, it drops the start, and a retry starts fresh.
- A fence that the start can't take means another service judged the row. The start spawns nothing and answers `jobs.start_undetermined` (FR-050).
- A spawn that fails after a confirmed commit marks the row `failed` with the code `jobs.launch_failed`, in its own transaction, and the start answers that finding (FR-024, FR-050). The current service deletes the record instead.

### Stale job directories (M3.7)

A build's job directory is `.benchhand/tmp/job-<ulid>/`, which `project/job.py` creates and publishes `owner.json` into (`store/job-owner`: pid, start identity, host), both under the project lock (design-v8.7 §§5 Build, 9 Ownership). `jobs/staging.py` judges each direct child of `.benchhand/tmp/` in this order:

1. A name that isn't `job-<ulid>`: kept, reported as `staging.not_a_job_dir`.
2. No `owner.json`: removed, once the project lock is held, since its creator died between the two steps.
3. An `owner.json` that isn't a regular file, isn't JSON or breaks its contract: kept, reported as `staging.owner_unreadable`.
4. An owner of another host, or with no start identity: kept, reported as `staging.owner_unverifiable`.
5. An owner that still runs, by pid and start identity: kept.
6. Otherwise the owner is gone: removed.

The service's start removes the stale ones. It takes the project lock only when a folder is stale or has no `owner.json`, through the `project_lock` it was given, with the lock's 10 s bound, judges each folder again under it and removes it with `shutil.rmtree`, which follows no link. Every judgement and removal is made relative to a descriptor of `tmp`, opened from the project folder with no link followed and pinned again under the lock. A `tmp` swapped for a link to another worktree after a check therefore leads nowhere else. A folder is removed by its name in that descriptor, and only while the name is still the folder judged. An `owner.json` that nests deeper than four levels is unreadable before it is decoded. A lock held past the bound keeps every candidate and reports it as `storage.busy`. With no `project_lock`, a stale folder stays and is reported as `staging.lock_unavailable`. An error from `shutil.rmtree` is `staging.remove_failed`, never raised. A `tmp` or a candidate that is a link is skipped. Each kept folder is in `StartReport.unjudged_staging` with its reason and the action to delete it by hand once no server runs for the project.

Open step 4 runs the same removal under the lock it holds (`project/open.py`), so a folder the service left to a held lock goes at the next open (INV-11). It runs after the open has checked its site again, `benchhand.toml` still naming the project it locked and the location check giving the answer it gave; a folder that holds another project by then keeps its job directories, and the open that would publish its location is refused with `project.changed`.

`job_ended(journal, job_id)` still answers spec 003's seal, which asks whether the job of a staging folder without `build.json` has ended (spec 003 FR-022, FR-068), until M5.7 deletes that seal.

### A build's attach and its job's status (M4.3)

A `model.build` of every part attaches its build when it ends (`kernel/attach.py`, design-v8.7 §5 Attach). The job's status follows the attach (`tools/model_build.py`):

- `attached` or `kept`: the job succeeds, and the payload's `attach` names `builds/<V>`.
- `failed`, a build recorded under `build-failed/<V>/<ulid>`: the job fails. Its failure report keeps the payload with that `attach` and the findings that say why, such as `output.missing`, followed by `chain.job.not_succeeded`. A failed job's key starts a fresh run, so the same call under the same key builds again.
- A refused attach, such as `build.wrong_version` or `build.large_occupied`: the job fails with that error, and the payload carries no `attach`.
- No attach, because the job was stopped after its commit gate and before the attach, as a server's close stops a running job: the job fails with `build.attach_stopped`, and the next open starts it again under the same key.

A build of every part whose `outputs_present` isn't `pass` is therefore never a succeeded job. Nothing credits it: neither `jobs.result` nor a same-key replay, nor M3.8's build facts, which read only a succeeded build. A flow condition over `build` that M3.8 read as `fail` for such a build now reads `unknown`, with `flow.condition_unmet`. A build of some parts is never attached and keeps its own status.

The build that Open starts for a queued version is keyed `open-attach:<commit>`, where `<commit>` is the commit the version's tag names (`benchhand/server/jobs_port.py`, `BUILD_KEY_PREFIX`). The key has a fixed length, so every valid version name fits the key's bound. A tag moved to another commit gets a new key, so the open never replays the old commit's build. Before M4.3 the key was `open-build:<version>`, and a build under it succeeded with no attach. A new key means an open never replays such a job for a version that is still queued, since that version has no `builds/<V>`. It starts a build that attaches instead. The old rows keep their key and are pruned as any final row is.


### The finaliser seam (`bhn-dpom`, `bhn-mol-zg6.3`, `bhn-zjg6`, `bhn-3rzy`)

`FinishedJob` and `ResultFinaliser` are in `jobs/finalise.py:26-46`, and `CallState.job_finaliser()` is in `middleware/step.py:364`. `JobStart.finaliser` has no default (`jobs/service.py:162-172`): a tool body passes `call.job_finaliser()`, and `start_of` and `start_kind_job` take it as a parameter (`jobs/kinds.py:92`, `jobs/operations.py`). Reaping calls it (`jobs/service.py:1098`), then drops it, so a finaliser holds no result after the file is written. A `JobStart` whose spec names a `result_path` is refused with ValueError unless its kind is an `OwnToolJobKind` (`jobs/service.py:396`). Before the spawn, the service deletes a file already at the worker's output path, so a reused path doesn't pass an earlier job's output to the finaliser. A log or kept result path the job contract refuses fails the start before the row is written.

Each start carries a `ResultFinaliser` with one method (spec 004 FR-057, research R10; spec 011 FR-062):

```python
finalise(finished: FinishedJob) -> bytes
```

`FinishedJob` holds the job id, the tool, the validated call arguments, the final status (`succeeded`, `failed` or `cancelled`) and the worker's output, or none. The returned bytes are the RFC 8785 canonical JSON of the finalised envelope, and their sha256 is `resultSha256`.

- The service calls it once, when it reaps a `succeeded`, `failed` or `cancelled` job. It skips an `interrupted` job.
- It writes the bytes to `.benchhand/logs/jobs/<jobId>.result.json` by atomic rename, with the default file mode, then writes the journal's finish with `resultPath` and `resultSha256` in the same row (FR-051).
- A finaliser or a write that raises leaves the job its final status with null `resultPath` and `resultSha256`. The row's `error` names only the exception's type, after the job's own error if there is one. The service doesn't retry a result write that failed: the job keeps its status, and its result fields stay null.
- A later read serves the kept file for any of the three final outcomes. It reads the file as a regular file inside that folder and doesn't compare its sha256 with the journal's. The journal keeps the digest as written at finalisation (`bhn-mol-zg6.4`).
- A file that is missing, isn't a regular file or can't be read gives `jobs.result_missing` and the recovery action of FR-032.
- A worker output over the fixed 8 MiB cap isn't read, so a job that would have succeeded ends `failed` and is finalised with no output. A finalised result over it isn't kept. `resultSha256` is set, `resultPath` is null, and `jobs.result` answers `jobs.result_too_large`, also after a restart (`bhn-mol-zg6.6`).
- Spec 011's `CallState.job_finaliser()` builds the finaliser for each start (`bhn-zjg6` builds it). Superseded by `bhn-3rzy`: every start carries it, and the Phase 2 stand-in `KeepOutput` is deleted. The kept result is the RFC 8785 bytes of the job's finalised envelope, under the starting tool's descriptor, with its provenance stamp and one completion audit entry that carries the job id. Phase 3 registration passes `call.job_finaliser()` in each `JobStart` (`bhn-3ca0.1`).
  - History: the Phase 2 stand-in, `KeepOutput`, returned RFC 8785 JSON of an object that holds the final status and the output, null when there is none. That object was no envelope.

### Finding codes

Each code is stable and has the finding contract's code pattern. Result is the envelope status. The code raises `jobs.start_undetermined`, the `jobs.launch_failed` error text and the four codes of `JobKinds` (Part 1). It raises none of the others. The last column names the bead that builds it.

| Code | When | Result | Bead |
| --- | --- | --- | --- |
| `jobs.unknown_job` | the id is in neither memory nor the journal | `error` | built by `bhn-rgjg` (Part 1, The operations) |
| `jobs.unknown_kind` | `jobs.start` names an unregistered kind | `error` | `bhn-hnix` |
| `jobs.executable_not_approved` | a kind's factory names an executable outside its registration | `refused`, nothing spawned | `bhn-hnix` |
| `jobs.provider_not_approved` | a kind's factory returns work whose provider id is outside its registration | `refused`, nothing journaled or run | `bhn-hnix` |
| `jobs.kind_requires_own_tool` | `jobs.start` names a kind of `OwnToolJobKind` in [`job.tsp`](../../contracts/jobs/job.tsp) | `refused`; next action: the kind's own tool | `bhn-hnix` |
| `jobs.key_conflict` | the key's claim is held by another tool or digest | `refused`; the reason names the key; next action: `jobs.status` of the claiming job | `bhn-55v` |
| `jobs.journal_unavailable` | a keyed start, or an unkeyed `model.build` of a version, while the journal is unavailable | `refused`; next action: the same start in a new session once the cause is fixed, or `jobs.status` of this session's running job of the key | `bhn-55v` |
| `jobs.journal_busy` | a start waited on the writer past `writer_wait_ms`, or its transaction hadn't committed within `writer_hold_ms` and its rollback is confirmed | `error` for every start, keyed or not, nothing spawned or registered, the journal stays on (FR-007); next action: the same validated call. A rollback that isn't confirmed is `jobs.start_undetermined`, not this | `bhn-bfou` |
| `jobs.shutting_down` | a job operation of an MCP server that was still queued at its first end signal, so it never ran (spec 014 R11) | `refused`; next action: the same call, once the server runs again | `bhn-3ca0.speckit.implement.8` |
| `jobs.start_undetermined` | the commit raised for a reason other than the interrupted commit above, the reread after it failed, the rollback of an interrupted commit isn't confirmed, or the job's fence can't be taken after a confirmed commit | `error`, nothing spawned; next action: the same call with the same key | `bhn-10c0` |
| `jobs.launch_failed` | the worker failed to launch after a confirmed commit | `error`; the row is `failed` with this code, written in its own transaction | `bhn-10c0` |
| `jobs.too_many_running` | `max_running_jobs` jobs already run | `refused`, no row; next action: `jobs.status` of a running job | built by `bhn-bfou` (`jobs/service.py`, `_check_capacity`) |
| `jobs.log_folder_refused` | a folder on the way to `.benchhand/logs/jobs` below the project is a link or not a folder when the job starts | `refused`, no row; nothing is written there. The check is made once, when a job starts, and holds nothing: a swap after it isn't defended against (ADR-0026) | `bhn-iwpkv` (`jobs/log_folder.py`) |
| `jobs.owned_elsewhere` | `jobs.cancel` of a job that another live server owns | `refused`; next action: `jobs.status` | built by `bhn-rgjg` (Part 1, The operations) |
| `jobs.unverifiable` | a job journaled on another host, or whose owner can't be verified | `error` | built by `bhn-rgjg` and `bhn-f2f5` (Part 1, The operations) |
| `jobs.not_finalised` | `jobs.result` of a `queued`, `running` or `interrupted` job | `refused`; next action: `jobs.status`, or the re-run call for `interrupted` | `bhn-mol-zg6.4` |
| `jobs.result_missing` | `jobs.result` of a finished job whose result file is gone, isn't a regular file or can't be read | `refused`; next action: the entry's `recoveryAction`, or the original call under a fresh key when it is null | `bhn-mol-zg6.4` |
| `jobs.result_too_large` | the finalised result was over the fixed 8 MiB cap, or the file read is over it | `refused`, the content isn't served | `bhn-mol-zg6.4`, `bhn-mol-zg6.6` |

Two codes are retired and no code raises them: `jobs.arguments_too_large` (a start's argument size is the chain's bound, spec 011 FR-069) and `jobs.result_changed` (a read doesn't compare the result's sha256 with the journal's).

### Settings behaviour

`JobSettings` in [`job.tsp`](../../contracts/jobs/job.tsp) holds each field with its default and minimum. This page repeats neither. What the schema can't state is what happens over a limit. The service enforces `log_max_bytes` as a live bound on the log, `max_running_jobs` at each start, the two writer limits in the journal, and `journal_retention_days` and `journal_max_rows` at start and after each final write (Part 1):

| Field | Over the limit | Bead |
| --- | --- | --- |
| `journal_retention_days` | finished rows older than this are pruned, with their files, at start and after each final write (Part 1) | `bhn-mol-zg6.6` |
| `journal_max_rows` | the oldest finished rows, and their files, are pruned at start and after each final write (Part 1) | `bhn-mol-zg6.6` |
| `max_running_jobs` | `jobs.too_many_running`, before any row, for a start that would create a job. A refusal leaves the journal's availability as it was, but journal catch-up may run before it. The count is of this service's jobs that haven't ended, from memory, so it holds with the journal off. A keyed retry of the call that started a running job answers that job's handle, even at the limit, and creates nothing. `JobService(max_running_jobs=...)` takes it, as `log_max_bytes` is taken | built by `bhn-bfou` |
| `log_max_bytes` | the log keeps the first `<N>` bytes of the worker's output, as written, then the line `benchhand: log truncated at <N> bytes`. The log never grows past that while the job runs, and the job isn't stopped (`jobs/supervisor.py`, `_copy_bounded`) | `bhn-mol-zg6.9` |
| `writer_wait_ms` | `jobs.journal_busy` for every start, keyed or not, nothing spawned or registered; next action: the same validated call | `bhn-bfou` |
| `writer_hold_ms` | the start transaction rolls back and every start, keyed or not, spawns nothing and answers `jobs.journal_busy`, but only when the interrupted commit is confirmed rolled back. Any other raised commit is `jobs.start_undetermined` (`jobs/journal.py:784-790`). A commit already in its I/O isn't interrupted (Part 1) | `bhn-bfou`, `bhn-10c0` |

Unfinished rows are never pruned. The retired keys `jobs.max_arguments_bytes` and `jobs.result_max_bytes` have no field.

## The handle's budget

`JOB_HANDLE_MAX_BYTES` in `benchhand_core.jobs.limits` is the reserved budget of one `JobHandle` in RFC 8785 JSON: 11,264 bytes (11 KiB, spec 004 FR-058). Spec 011's cut is to import it and reserve that many bytes inside spec 008's result bound (spec 011 FR-063; Part 2). `middleware/bounding.py:14-18` is an identity stub today. It is a wire budget, not a tunable limit, and it has no entry in spec 009's limit registry (spec 004 research R21).

The largest handle is a different number. It is the most bytes that a handle the contract accepts takes, which the field bounds fix. Under `jobs/job.schema.json` 2.0.0 it is 10,729 bytes, 535 under the reserved budget. RFC 8785 can write every handle the contract accepts. Its strings are I-JSON, a rule of the validation boundary ([versioning](versioning.md#generated-outputs)), and its integers are bounded well inside the range a double holds exactly. `tests/test_contracts_job_handle_bounds.py` builds it from the published schema and prints its size. Each optional field is present and each nullable field takes its longer branch. Each string has its maximum length in the character that RFC 8785 writes longest among those its pattern accepts:

| Field | Largest value | Bytes |
| --- | --- | --- |
| `progress` | `fraction` 0.0000012345678901234567, the longest number in 0 to 1, and `message` 500 C0 controls, each written `\u00XX` | 3,050 |
| `error` | 500 C0 controls | 3,002 |
| `resultPath`, `logPath` | a `/` and 511 characters outside the BMP, 4 bytes each | 2,047 each |
| `idempotencyKey` | 128 characters | 130 |
| `jobId`, `kind`, `inputsDigest` | 64 characters | 66 each |
| `createdAt`, `startedAt`, `finishedAt` | `9999-12-31T23:59:60.999Z` | 26 each |
| `status` | `interrupted` | 13 |
| `exitCode` | -255 | 4 |

The quoted keys, colons, commas and braces add the other 160 bytes. Each new field or wider bound must keep the largest handle inside the reserved budget. When a change would push it over, narrow a bound in the contract instead. A larger reserved budget is the lead's call, because spec 011's fallback budget includes it.

The reserved budget covers the handle only. `JobJournalEntry` shares the bounded scalars (`UtcTimestamp`, `JobFilePath`, `JobText` and the exit status), but no budget covers it.
