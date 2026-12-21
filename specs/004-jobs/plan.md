<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Implementation Plan: Jobs

**Branch**: `specs/004-jobs` | **Date**: 2026-11-28 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/004-jobs/spec.md`, owner's list item 19. Clarify signed off by the owner on 2026-11-28.

## Summary

The job service is built (`packages/benchhand-core/src/benchhand_core/jobs/`). This plan keeps its process groups, cancel and identity rules, and replaces its per-job JSON files with live state in memory and a journal in the `jobs` table of spec 003's state database. On that journal it adds idempotency keys, the `interrupted` answer, the start-time removal of stale staging folders, and a checkpoint interface. The four service operations behind `jobs.start`, `jobs.status`, `jobs.result` and `jobs.cancel` return what the tools need. Spec 011 owns the descriptors' model and the chain, and spec 24 hosts the tools in Phase 3.

The order:

1. The job contract change, version 2.0.0, with the idempotency key scalar that spec 003's `version.seal` input needs. This lands first.
2. The journal, and the service moved onto it.
3. Keys and the `interrupted` answer.
4. The staging rule and the removal.
5. The operations, with the seal-kind refusal and the finaliser seam that spec 011 plugs into.
6. The descriptors of the four tools.
7. Checkpoints against a stand-in store.

Everything here is Phase 2. It runs without the MCP server.

## Technical Context

**Language/Version**: Python 3.12 and later (`pyproject.toml:31`, ruff `target-version = "py312"`). TypeSpec 1.18.0 for the contracts (`contracts/package.json`).

**Primary Dependencies**:

- `benchhand-contracts`: the generated `Jobs.Job` models and `validate()`, as `store.py` uses them today.
- `sqlite3` from the standard library. Spec 003 owns the file and its opening (FR-010).
- `benchhand_core.middleware.digest` from spec 011, for the inputs digest (research R4). It brings `rfc8785`.
- Nothing new besides that.

**Storage**:

- the `jobs` table of `.benchhand/state.sqlite` (research R2);
- logs, job outputs and finalised results under `.benchhand/logs/jobs/` (research R9);
- staging folders under `.benchhand/staging/<jobId>/` (research R8).

No file under `.benchhand/runs/` is written.

**Testing**: pytest, with the kinds in `docs/testing.md`:

- unit tests in `packages/benchhand-core/tests/`, beside the three job test files that exist;
- one API test of the four operations in-process, `packages/benchhand-core/tests/api/test_job_operations.py`;
- contract tests in `tests/`.

Test files:

| File | Covers |
| --- | --- |
| `test_job_process.py` | unchanged: the process group and its anchor |
| `test_job_service.py` | ported: the lifecycle, reading the journal where it read files |
| `test_job_recovery.py` | ported: owner judgement and the start report |
| `test_job_journal.py` (new) | FR-001 to FR-010; SC-001, SC-007, SC-009 |
| `test_job_keys.py` (new) | FR-019 to FR-028; SC-002, SC-003 |
| `test_job_interrupted.py` (new) | FR-011 to FR-018; SC-004, SC-005 |
| `test_job_staging.py` (new) | FR-033 to FR-038; SC-006 |
| `test_job_checkpoints.py` (new) | FR-039 to FR-042; SC-008 |
| `api/test_job_operations.py` (new) | FR-029 to FR-032, FR-046 to FR-049; SC-010, SC-011 |
| `tests/test_contracts_gen_domain.py` | retargeted: its nullable-relation case reads `JobJournalEntry.process`, since `JobRecord` goes |

Prototype cases ported as behaviour, from `reference/skills/`:

- `cad-record/tests/test_store.py:205`: the first writer of a key wins, and a different second one is a conflict. Ported to the key conflict (SC-003).
- `cad-record/tests/test_store.py:216`: concurrent writers of one key leave exactly one record. Ported to 20 concurrent keyed starts (SC-002).
- `cad-record/tests/test_store.py:229`: a stale record gives way to the next claim. Ported to a fresh run under the key of a failed job (FR-028).
- `cad-flow/tests/test_process_lifecycle.py:308`: a record whose ids were reused is stale and never signalled. It is already ported in `test_job_recovery.py`, and it moves to the journal.
- `cad-flow/tests/test_process_lifecycle.py:293`: an orphaned group is never signalled. The same.
- `cad-model/tests/test_store.py:170`: a `.partial-` folder makes the store's garbage collection refuse. Ported inverted: after a service start, no stale staging folder is left to block it (FR-037).
- `cad-motion/tests/test_motion.py:1300`: a killed sweep resumes from its committed chunks and equals an uninterrupted run. Ported to the checkpoint interface over synthetic units (SC-008).

No prototype test of a journal or of `interrupted` exists: the prototype had neither. All test data is synthetic.

**Target Platform**: POSIX: macOS and Linux natively, and Linux in the container (A-12). Windows raises `Unsupported`, as now.

**Project Type**: a library module in the uv workspace, with a contract change and its generated outputs.

**Performance Goals**: a `status` call for a journaled job reads only that job's row by its key, however many entries the journal holds (SC-009, amended 2026-12-20: counted in statements, no time budget), tested in `api/test_job_operations.py`. A start adds one SQLite transaction (estimate: under 50 ms, untested).

**Constraints**:

- Ruff is enforced at zero (`pyproject.toml:43`): `C901` at most 10, and `PLR0912` (12), `PLR0915` (50) and `PLR0913` (5) at ruff's defaults. A start takes one `JobStart` value for that reason, and the key table of research R5 is a lookup, not a chain of branches.
- `just typecheck` must report no errors.
- Phase 2 has no server, so the operations return typed outcomes, and spec 24 turns them into envelopes in Phase 3 (FR-046).
- No middleware of this spec's own: no validation, stage check, audit, provenance, cache or telemetry.

**Scale/Scope**: tens of jobs per session and thousands of journal entries over the retention (estimate).

## Constitution Check (before design)

*GATE: must pass before Phase 0 research. Rechecked after Phase 1 design, below.*

| Principle | Result | Evidence |
| --- | --- | --- |
| I. MCP is the workflow | Pass | The server process is the runner and owns every job (ADR-0004, FR-001, FR-031). The `jobs.*` tools are MCP tools, and no CLI command runs a job. |
| II. Contracts have one source | Pass | The journal entry, the handle, the key, the settings and the tool inputs are TypeSpec in `contracts/jobs/`. The table's key columns are copied from the entry, not a second shape (research R2; see Complexity Tracking). The change carries a major bump and a migration note (FR-043). |
| III. Every integration is a provider | Pass | The service imports no provider and no kernel. A provider-backed job is spec 010's work, behind a protocol (research R18). |
| IV. Flow is data, gates guide | Pass | The service holds no stage rule. `jobs.start` refuses the kinds that only a stage-checked tool may start (FR-048), and spec 011's policy step checks that tool. |
| V. Results are honest | Pass | An unknown job, a conflict, an unusable journal and an unregistered kind are named findings, never a crash (FR-017, FR-022, FR-025). An owner that can't be judged answers unverifiable, never `interrupted` (FR-016). A re-run reports how many units it resumed (FR-042). |
| VI. Record is the truth | Pass | The journal and checkpoints are disposable (FR-007, FR-041). Deleting the database costs replay only (SC-007). Staging removal never touches `sealed/` (FR-036). |
| VII. STEP AP242 | Not applicable | No geometry or exchange format is involved. |
| VIII. Rewrite to the prototype's behaviour | Pass | No prototype code is ported. Seven oracle cases are ported as tests, and `reference/` stays read-only. |
| IX. Tests test real behaviour | Pass | The tests run real supervisors, real SQLite and a real killed server process. No test checks generated code or a mock against itself. Test data is synthetic. |
| X. Public by default | Pass | No test-project data. New files carry SPDX headers. Journal entries hold call arguments in the local state database, which the managed ignores keep out of git (spec 003). |
| Constraints | Pass | Python in the uv workspace, ruff limits, pyright, no flag (research R19), POSIX as before, and `just check` before merge. |

No principle fails.

## Project Structure

### Documentation (this feature)

```text
specs/004-jobs/
├── spec.md
├── plan.md          # this file
├── research.md      # Phase 0
├── data-model.md    # Phase 1
├── quickstart.md    # Phase 1
└── checklists/
```

There is no `contracts/` folder under the spec. Shapes have one source, `contracts/` at the repository root (ADR-0017). The section [Contracts](#contracts-typespec-under-contracts) lists what this plan changes there.

### Source code (repository root)

```text
contracts/jobs/
├── job.tsp                          # Jobs.Job: 2.0.0, below
└── tools.tsp                        # Jobs.Tools: the four descriptors, their input models and JobResult
contracts/main.tsp                   # imports tools.tsp

packages/benchhand-core/src/benchhand_core/jobs/
├── __init__.py                      # public names
├── service.py                       # JobService: memory plus journal; RecordStore gone
├── store.py                         # deleted
├── journal.py                       # JobJournal: the jobs table, availability, pruning
├── keys.py                          # inputs digest, replay and conflict table
├── recovery.py                      # OwnerState, interrupted, re-run call, StartReport
├── staging.py                       # the staging rule, staging_state(), start-time removal
├── finalise.py                      # ResultFinaliser protocol (the chain supplies each start's finaliser)
├── operations.py                    # start_job, job_status, job_result, cancel_job; JobKinds
├── checkpoints.py                   # CheckpointStore, Checkpoints, MemoryCheckpointStore
├── findings.py                      # the stable finding codes of data-model.md
├── limits.py                        # JOB_HANDLE_MAX_BYTES, the handle's budget (FR-058)
├── work.py                          # JobWork protocol (only if owner question Q2 is yes)
├── errors.py, identity.py, process.py, supervisor.py   # kept

packages/benchhand-core/tests/
├── test_job_process.py, test_job_service.py, test_job_recovery.py   # kept or ported
├── test_job_journal.py, test_job_keys.py, test_job_interrupted.py,
│   test_job_staging.py, test_job_checkpoints.py
├── job_support.py                   # gains a helper that runs a service in a child process to kill it
└── api/test_job_operations.py

tests/test_contracts_gen_domain.py   # retargeted from JobRecord to JobJournalEntry
docs/contract/jobs.md                # the journal, the key rules, the staging rule (new)
docs/contract/versioning.md          # the jobs/job 2.0.0 entry
docs/architecture/capabilities.yaml  # jobs.* entries, jobs.cancel planned, the staging wording
docs/architecture/data-flow.md       # the cancel tool is no longer open
```

**Structure decision**: everything stays in `benchhand_core.jobs`. No new package (research R1).

## Contracts (TypeSpec under `contracts/`)

The fields are in [data-model.md](data-model.md). This section lists the models and their files.

**Changed**: `contracts/jobs/job.tsp`, namespace `Jobs.Job`, from `1.0.0` in three steps, so that each merges on its own (amended at analyze, task-level review T1, rule 6; spec 011 A8):

- **1.1.0**, the first deliverable (`bhn-vtvb`): the additive rows below, with the handle's two new fields optional.
- **2.0.0** (`bhn-mol-zg6.2`): the bounds of FR-058, and the handle's budget `JOB_HANDLE_MAX_BYTES` in `benchhand_core.jobs.limits`, which spec 011's cut imports. A narrower timestamp refuses instances 1.0.0 accepts, so it is a major step. The service already writes whole-second UTC timestamps (`service.py:92`), so no producer changes.
- **4.0.0**, with the service cutover (`bhn-5qa`): `JobRecord` removed, the root union narrowed, and the handle's two fields required. Superseded by bhn-5qa: 3.0.0 went to the removal of two `JobSettings` fields (ADR-0026, cut 8), so the cutover is 4.0.0, as `docs/contract/versioning.md` records. The table and the migration notes below follow it.
  History: "**3.0.0**, with the service cutover (`bhn-5qa`): `JobRecord` removed, the root union narrowed, and the handle's two fields required." The table rows for `JobRecord`, `Job` and `JobHandle` and the migration notes named 3.0.0 as well.

| Model | Change | Kind of change |
| --- | --- | --- |
| `JobStatus` | gains `interrupted` | additive (1.1.0) |
| `IdempotencyKey` | new scalar, `^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$` | additive (1.1.0) |
| `OwnToolJobKind` | new union, `"version/seal"` and `"release/package"` | additive (1.1.0) |
| `JobSettings` | new model with the fields and defaults of data-model.md | additive (1.1.0) |
| `JobJournalEntry` | new model: `jobId`, `tool` (`Tool.Descriptor.ToolName`), `kind`, `arguments`, `idempotencyKey`, `inputsDigest` (`Provider.Protocol.Sha256`), `status`, `host`, `owner`, `process`, `logPath`, `resultPath`, `resultSha256`, `recoveryAction`, `exitCode`, `error`, `createdAt`, `startedAt`, `finishedAt` | additive (1.1.0) |
| `ReRunCall` | new model: `tool` and `arguments`, the entry's `recoveryAction` (FR-032) | additive (1.1.0) |
| `Timestamp`, `OptionalTimestamp`, `ExitCode`, path, error and message strings | bounded (FR-058) | breaking (2.0.0) |
| `JobRecord` | removed | breaking (4.0.0) |
| `Job` (the root union) | becomes `JobJournalEntry \| JobHandle` | breaking (4.0.0) |
| `JobHandle` | gains `idempotencyKey` (key or null) and `inputsDigest`, optional in 1.1.0 and required in 4.0.0 | breaking: an old handle lacks them |
| examples | rewritten for the entry and the handle; one `interrupted` handle added | none |

**Migration notes**, for `docs/contract/versioning.md`, one per step. 4.0.0 replaces the run record with the journal entry (ADR-0023 §7, bead `bhn-5qa`). Nothing reads a `JobRecord` after this change. The per-job files under `.benchhand/runs/` aren't migrated: jobs end with the session, so none of them describes a job that can still run (A-11). The start report names a leftover folder so that the user can delete it (research R17, owner question Q1). A handle gains its key and inputs digest. A consumer that switches on `status` must handle `interrupted`. No release tag reachable from `HEAD` holds the schema, so the breaking-change check skips. The major bump records the removal anyway.

**Ripples**, regenerated rather than edited: the pydantic models, `ui/shared/contracts/jobs/job.ts` and its validator, the reference docs under `docs/contract/generated/`, and the envelope's `job` field, which references `JobHandle`. The envelope itself stays `0.1.0`, provisional.

**New**: `contracts/jobs/tools.tsp`, namespace `Jobs.Tools`, provisional at `0.1.0` like spec 011's tool contracts:

- `JobStartInput`, `JobIdInput`, one input anchor per id tool (`JobStatusInput`, `JobResultInput`, `JobCancelInput`, task-level review T4) and `JobResult`;
- the four descriptor consts of data-model.md, typed by `Tool.Descriptor.ToolDescriptor`, each attached to its input model with `x-tool` and `x-tool-payload`.

It moves to `1.0.0` when spec 24 registers the tools in Phase 3.

**Changed, in contracts other specs own**: none. `Finding` needs spec 008's argument finding for this spec's refusals, which spec 008 already takes on for spec 011 (plan M9).

**Generated** (never written): the models of both files, the TypeScript types, the reference docs, and each tool's bundled input and output schema and registry entry, through spec 011's tools target.

## Build order and phases

Each block is one feature bead at the tasks step. A block that needs another spec's contract blocks on that spec's contract feature only, with a stub swap bead.

| Block | Phase | Waits on | Stub until then, and its swap point |
| --- | --- | --- | --- |
| **B1. Job contract 2.0.0** (early deliverable) | 2 | spec 011 B1, for `ToolName` | none. Spec 011 B1 is that spec's first deliverable, and it waits on nothing. |
| **B2. The journal, and the service on it** | 2 | B1; spec 003's state database; spec 011's `digest.py` (B1, `bhn-9rut`, related), because the first row the service writes holds the inputs digest | Superseded by bhn-egh9t: none. The swap is done: `JobJournal` takes `JobsStateDatabase` (`jobs/journal.py`), which opens spec 003's state database with the `jobs` table and passes its findings (`state.reset`, `jobs.journal_reset`) on to `StartReport.findings`. History: `LocalStateDatabase` opened `.benchhand/state.sqlite` in WAL with only the `jobs` table and no schema versioning. **Swap**: `JobJournal` takes spec 003's database object; the stand-in is deleted, and `test_job_journal.py` reruns. |
| **B3. Keys and the `interrupted` answer** | 2 | B2, which brings the digest | none: the digest has one home. |
| **B4. Staging rule and removal** | 2 | B3, for the owner judgement; the rule text in B1's `docs/contract/jobs.md`, which cites spec 003's statement (related, not blocking; ledger 003-M5) | none. **Consumers**: the version store creates the folders and `build.json`, and spec 003's garbage collection calls `staging_state()`. |
| **B5. Operations, finaliser seam and seal-kind refusal** (the refusal and the `ResultFinaliser` protocol are early deliverables) | 2 | B3; spec 011 B3's `CallState.job_finaliser()` (`bhn-zjg6`, Phase 2) for the swap | Superseded by bhn-3rzy: none. The swap is done: `JobStart.finaliser` has no default, `start_job` takes the chain's finaliser in process, and the API tests start their jobs through a real chain. Phase 3 registration is spec 24's. History: `KeepOutput` kept the job's status and output as a stub result. **Swap** (Phase 2, `bhn-3rzy`): `start_job` takes the chain's finaliser in process, and the API tests rerun with it. |
| **B6. The four tool descriptors** | 2 | B1, B5; spec 011 B1 | none. Spec 24 registers them in Phase 3. |
| **B7. Checkpoints** | 2 | B3, for the digest | `MemoryCheckpointStore`. **Swap**: the fact cache's `facts` store in Phase 4. The tests rerun against it. |
| **B8. The `JobWork` seam** (early deliverable for spec 010; lead decision 004-Q2) | 2 | B2 | none. Spec 010 builds the provider-request work against it in Phase 4. |

What each block holds:

- **B1**:
  - the `job.tsp` changes of the table above, with examples and the migration note;
  - the regenerated outputs, and the retargeted domain-model test;
  - `docs/contract/jobs.md`, with the key rules and the staging rule as text, so that spec 003 and the version store can cite them before B4 lands.
- **B2**:
  - `journal.py`: the table, the copy of key columns, the row rules, the start transaction, availability, the final-write retry and pruning;
  - `service.py` moved from `RecordStore` to memory and the journal; `store.py` deleted;
  - logs and outputs under `.benchhand/logs/jobs/`;
  - `StartReport` in place of `Recovery`, with the legacy run folder (Q1);
  - the existing tests ported (FR-045, SC-010);
  - `test_job_journal.py`.
- **B3**:
  - `keys.py`: the digest call and the table of research R5;
  - `recovery.py`: `OwnerState`, interrupted at start and on ask, the re-run call, the unknown-job answer;
  - `test_job_keys.py` and `test_job_interrupted.py`, including a killed server process.
- **B4**:
  - `staging.py`: the name, the mark, `staging_state()`, the removal and its report;
  - `test_job_staging.py`.
- **B5**:
  - `finalise.py` and its call when a job is reaped;
  - `operations.py`: the four operations and their typed outcomes, `JobKinds` (Q3), the `OwnToolJobKind` refusal before any entry or process, and the `jobs.result` payload (Q4);
  - `findings.py`;
  - `api/test_job_operations.py`, with a dropped caller and a second caller fetching the result (US4).
- **B6**:
  - `contracts/jobs/tools.tsp`;
  - the catalogue's `jobs.*` entries in the descriptor vocabulary, with `jobs.cancel` moved from `proposed` to `planned` and its open question `cancel-tool` closed (clarify 2026-11-28);
  - the `job-journal` capability text changed from `.partial-<PID>` to the staging rule;
  - `docs/architecture/data-flow.md:351` updated.
- **B7**: `checkpoints.py` and `test_job_checkpoints.py`.
- **B8**: `work.py`, with `SupervisedProcess` behind it, and the service using only the protocol.

**Early deliverables that other specs block on**:

- B1's `IdempotencyKey`, for spec 003's `version.seal` input;
- B1's `interrupted` status and `OwnToolJobKind`, for spec 011 B4 and spec 008;
- B1's staging rule text and B4's `staging_state()`, for spec 003 and the version store;
- B5's seal-kind refusal, for spec 011 B4 (its M4);
- B5's `ResultFinaliser` protocol, for spec 011's job finalisation (its research R11);
- B8's `JobWork`, for spec 010 FR-047, if Q2 is yes.

**Later phases, done by other specs over this one**:

- **Phase 3, spec 24** registers `jobs.status`, `jobs.result` and `jobs.cancel`, and `jobs.start` in Phase 4 with the first registered kind (lead decision LD2). It turns each typed outcome into an envelope with spec 008's builder, and adds the MCP-level tests of a dropped call and a reconnect (US4). Its tool bodies take `call.job_finaliser()` from spec 011's chain and pass it in each `JobStart`. The key reaches agents then (A-13).
- **Phase 4, the fact cache** stores checkpoints in `facts`.
- **Phase 4, spec 010** builds the provider-request job work and registers its kind (if Q2 is yes).
- **Phase 4**: the first job kinds, such as sweeps and solver runs, register with `JobKinds` and use checkpoints.

## Spec 011 conformance

The checklist at `418f1f26`, item by item:

| # | Item | Result |
| --- | --- | --- |
| 1 | Each tool is a descriptor | Met. The four descriptors are in data-model.md, with every field, as consts in `contracts/jobs/tools.tsp` (B6). |
| 2 | Stage-gate classes | Met. All four are `none`. `jobs.start` is `none` by spec 011 FR-017. The seal and release work it could carry is refused (FR-048). |
| 3 | Read tools change nothing; no admin MCP tool | Met. `jobs.status` and `jobs.result` read the journal and the result file. A status call may write `interrupted` to the journal. That is machine data, not the record, the sealed output or the flow state, as spec 011's edge case on caches allows. No job tool is `admin`. |
| 4 | The result is the envelope; contracts in TypeSpec; shared shapes reused | Met. Payload contracts are `JobHandle`, `JobResult` and `NoPayload`. `Sha256` comes from `Provider.Protocol`, `ToolName` from `Tool.Descriptor`, and findings from spec 008's `Finding`. No hand-written schema. |
| 5 | Descriptions say what, not when | Met. See the descriptions in data-model.md. |
| 6 | No validation, stage check, audit, provenance, cache or telemetry of its own; no own result bounding | Met. The key's form is a contract pattern that spec 011's validation step checks (FR-026). The replay and conflict rules are tool-specific rules, which the checklist allows. Nothing here cuts a result. |
| 7 | Stage rules from spec 001 through the policy step | Met. The service holds no stage logic. |
| 8 | Report every input file and provider | Met. `jobs.result` reports the result file it reads. `jobs.status` and `jobs.cancel` read only the journal, which is machine state and not a file input. A job's own work reports its inputs when it is finalised. |
| 9 | A job tool's work passes the chain with its own descriptor; keys follow spec 004 | Met. A tool body starts its job after the chain's inbound steps passed with its descriptor. `jobs.start` refuses own-tool kinds. Spec 004 is this spec. |
| 10 | A refusal is an envelope, never a raised error | Met. The operations return typed `Refused` and `error` outcomes, never exceptions, for every case in data-model.md. Spec 24 wraps them. The finding needs spec 008's argument finding (M9). |
| 11 | No audit entry as an input | Met. Nothing here reads the audit. |
| 12 | Catalogue entries in the descriptor vocabulary; no `gate: unspecified` | Met by B6. Today `jobs.start` is `gate: unspecified` (`docs/architecture/capabilities.yaml:3803`), and B6 makes it `none`. |

No middleware is added.

## Cross-spec interfaces and mismatches

The current text of each spec was read on 2026-11-28 from its branch tip:

- 001 at `33048e74`;
- 002 at `5d2cfe0e`;
- 003 at `c9ebeaf1`;
- 005 at `52f683d2`;
- 006 at `8e1081c7`;
- 007 at `83056673`;
- 008 at `a1da84f1`;
- 009 at `99c500f2`;
- 010 at `260609ab`;
- 011 at `418f1f26`.

**Consistent**:

- Spec 001: no interface with jobs besides the stage check through spec 011. Its descriptor table (line 353) uses `none` keys.
- Spec 002: none. It shares spec 011's digest function.
- Spec 003:
  - FR-010 and FR-043 split the database file from the `jobs` table as this spec does;
  - FR-022 and FR-058 spare completed staged builds, matching FR-033;
  - FR-050's `version.seal` names `idempotency_key` with this spec's rules;
  - its run leases are removed (ADR-0026, FR-046 to FR-048); the project lock (FR-069) stays separate from this spec's job fence (FR-014).
- Specs 005, 006 and 007: none. Spec 007 says so (its line 314).
- Spec 008: FR-006's follow-up calls `jobs.status` and `jobs.result`, FR-040's session lifetime and the dependency list (line 356) match.
- Spec 010: FR-025 cites FR-015 here. FR-049's cancel is TERM, grace and KILL, as FR-047 here.
- Spec 011:
  - FR-012 leaves replay and conflict rules here;
  - FR-017 gives `jobs.start` class `none`;
  - FR-023 and its M4, M5 and M6 are taken up by FR-020, FR-048 and FR-049 here.

**Mismatches**:

| # | Spec | What doesn't fit | Effect | Proposed fix, and who makes it |
| --- | --- | --- | --- | --- |
| M1 | 010 | Its FR-047 says "Spec 004 gains that job kind", a job whose work is a provider request and not a command. This spec's A-2 puts `provider-job` out of scope, and FR-045 knows only commands. | Spec 010's long provider calls have no job to run in. | **Spec 004** adds an FR for a job work protocol, and spec 010 builds the provider work against it (research R18, B8). Owner question Q2. |
| M2 | 011 | Its FR-049 digests every argument, the key included. This spec's FR-020 leaves the key out, and claims that the two digests agree. They differ whenever a key is sent. | The audit's and the journal's digests of one keyed call differ, and two retries with different keys get different stamps, against spec 011 FR-050. | **Spec 011** leaves the descriptor's `idempotency_key` field out of `arguments_sha256`. If it doesn't, **spec 004** drops the "agree" sentence from FR-020. Owner question Q5. |
| M3 | 011 | Its research R11 says the chain runs the outbound steps on a job's final envelope when the job ends. Its plan names no entry point that the job service calls, and doesn't say who builds the envelope from the job's output. | The `ResultFinaliser` seam has no implementation to swap in. | **Spec 011** names a finaliser in B2 or B3 that meets this spec's `ResultFinaliser` protocol, built with spec 008's builder. Until then, `KeepOutput`. |
| M4 | 011 | `digest.py` sits inside its B3, which waits on spec 008 (its M1). Specs 002 and 004 need the digest earlier. | B3 here waits on an unrelated blocker. | **Spec 011** moves `digest.py` into its own task, waiting on nothing. Not blocking: B3 here may carry that task instead. |
| M5 | 003 | Its FR-003 lists the places for machine data. `.benchhand/runs/` goes, and the list has no place for job results. | The result files of FR-032 have no sanctioned home. | **Spec 003** names `logs/jobs/` for job logs, outputs and results (research R9). |
| M6 | 003 | Its FR-003 says "a staging area outside `sealed/`", and FR-022 says a completed build is "marked complete". Neither names the folder or the mark. FR-038 here asks this spec to state them. | The version store, spec 003's garbage collection and this service could use three rules. | **Spec 003** names `.benchhand/staging/<jobId>/` and the `.complete` mark, cites `docs/contract/jobs.md`, and has its garbage collection call `staging_state()` (research R8). |
| M7 | 003 | Its FR-043 builds the database with the `jobs` table, and owns schema versioning, but says nothing of how a table's owner gives its definition, or how a caller learns that the database is unavailable. | B2 can't swap its stand-in without that interface. | **Spec 003**'s plan names the database object: open it, or learn why it is unavailable; the table definitions it creates, the jobs table's from `journal.py`; and the one schema version that covers them. |
| M8 | 009 | Its FR-062 composes spec 011's and spec 010's settings, not this spec's journal retention (FR-009). | The retention can't be set in a file. | **Spec 009** adds `JobSettings` to the tables it composes. The default of 30 days holds until then. Not blocking. |
| M9 | 008 | `Finding.path` is required and names a project file (`contracts/common/finding.tsp:27`). This spec's refusals are about a tool argument. | The findings of FR-022, FR-025 and FR-048 can't validate. | **Spec 008**'s argument finding, which it already takes on for spec 011's M1. Spec 24's wiring waits on it in Phase 3; the typed outcomes here don't. |
| M10 | 003, and the version store | Spec 003's FR-022 names every staging folder by a job id, so every build must be a job, including one that answers within its call. | A sync build would have no job id to name its folder. | **The version store's spec** (not written) runs every build through the job service, so that it is journaled even when it finishes inside the call. |
| M11 | 004 itself | The edge case on leftover per-job files says that those whose processes are gone are removed. Removing `JobRecord` means they can't be judged. | The edge case can't hold with the recommended Q1 answer. | **Spec 004**, at analyze, replaces the edge case with research R17's start report, or keeps `JobRecord` for a phase. Owner question Q1. |
| M12 | 004 itself | SC-011 says `jobs.result` returns the result "byte for byte". With the recommended Q4 answer, the kept result is nested in `jobs.result`'s own envelope. | The criterion can't be tested as worded. | **Spec 004**, at analyze, says the kept result's RFC 8785 digest is unchanged. Owner question Q4. |

## Constitution Check (after design)

| Principle | Result | What the design added |
| --- | --- | --- |
| I | Pass | The operations sit under the four MCP tools. Nothing runs a job outside the server process. |
| II | Pass | `JobJournalEntry` is the only shape of a journal row. The DDL holds four key columns copied from it in one function, and a read refuses a row that disagrees (research R2). The descriptors are consts that the compiler checks. Version 2.0.0 with its migration note. |
| III | Pass | `JobWork` keeps provider work outside this spec. |
| IV | Pass | `OwnToolJobKind` keeps seal and release starts on their own, stage-checked tools. |
| V | Pass | Every refusal and error is a typed outcome with a stable code. `unverifiable` is never reported as `interrupted`. The checkpoint count is reported. |
| VI | Pass | The database and the checkpoint store hold nothing that can't be rebuilt by a re-run. The staging removal skips anything it can't judge. |
| VII | Not applicable | |
| VIII | Pass | Seven oracle cases, ported as behaviour. |
| IX | Pass | A real killed server process tests `interrupted`. The stand-in checkpoint store is a real store with the same interface, not a mock. |
| X | Pass | Synthetic data only, SPDX headers on every new file. |
| Constraints | Pass | One `JobStart` argument keeps `PLR0913`, and lookup tables keep `C901`. No flag. |

## Questions for the owner

The lead settled all five on 2026-11-28, each on its recommendation (ledger, 004-Q1 to 004-Q5). The options stay below as the record.

1. **Q1, the old run files (M11).**
   - (a) Remove `JobRecord`; the service doesn't read `.benchhand/runs/` and names it in the start report. One major bump.
   - (b) Keep `JobRecord`, marked deprecated, for one phase. The service judges and removes the old files as the edge case says. Remove the model in Phase 3, with a second major bump.

   **Recommended: (a).** Nothing is released, and jobs end with the session, so no old file describes a live job.
2. **Q2, a job whose work isn't a command (M1).**
   - (a) This spec adds a `JobWork` protocol, and spec 010 builds the provider-request work against it.
   - (b) Keep A-2; spec 010 builds its own long-call mechanism outside the job service.

   **Recommended: (a).** Spec 010 FR-047 already depends on it. Two job lifecycles would mean two cancel paths, two identity rules and two restart answers.
3. **Q3, what `jobs.start` can run.**
   - (a) Only kinds registered in `JobKinds` by the spec that owns them. An unknown kind is an error.
   - (b) `jobs.start` takes a command line.

   **Recommended: (a).** With (b), `jobs.start` runs any command the agent writes, and the seal-kind refusal can be sidestepped by naming another kind.
4. **Q4, what `jobs.result` returns (M12).**
   - (a) The payload `JobResult` holds the handle and the kept result. `jobs.result` gets its own stamp and audit entry, and the kept result is unchanged inside it.
   - (b) The kept envelope is `jobs.result`'s own envelope. Spec 011's chain skips its provenance and validation steps for it.

   **Recommended: (a).** It needs no exception in spec 011's fixed chain.
5. **Q5, the key in the arguments digest (M2).**
   - (a) Spec 011 leaves the descriptor's key field out of `arguments_sha256`.
   - (b) The two digests stay different, and FR-020 here drops the sentence that they agree.

   **Recommended: (a).** A key identifies the call, and the digest identifies the inputs. Leaving the key out also keeps spec 011's stamps deterministic across retries (its FR-050).

## Decisions at analyze

The analyze pass (2026-11-28, [analyze.md](analyze.md)) applied the plan-level and task-level reviews, the ledger's 004 section and spec 011's A1 to A5 and A8:

- **Contract steps**: 1.1.0, 2.0.0 and 3.0.0, as in Contracts above (T1, A8).
- **Finaliser seam**: `finalise(finished: FinishedJob) -> bytes`, RFC 8785 bytes, `resultSha256` their sha256 (FR-057; spec 011 FR-062). The protocol task (`bhn-dpom`) is split from its reap-time consumer (T5).
- **M11 and M12** are settled by 004-Q1 and 004-Q4: the edge case on old run files now names the folder in the start report, and SC-011 compares RFC 8785 digests.
- **M3 and M4** are settled: spec 011 names `CallState.job_finaliser()` and moved `digest.py` into its B1.
- **Limits**: the `JobSettings` defaults and finding codes of data-model.md (S5, T12).
- **`jobs.result`** serves `succeeded`, `failed` and `cancelled` jobs, and refuses others with `jobs.not_finalised` (C4).
- **Second fix pass** (the analyze check, [analyze-check.md](analyze-check.md)): this spec owns `JOB_HANDLE_MAX_BYTES` (A8). The recovery action is journaled (C3). The claim moves in a fixed transaction order (C1, C2). The staging removal claims a folder by rename (S2). The worker output is redacted and deleted at reap (S3). _Both are superseded by ADR-0026: the removal runs under spec 003's project lock with `shutil.rmtree` (FR-052), and the host doesn't redact (FR-053 is removed)._ A `JobWork` names its approved provider (S4). The limits hold within a session (S5).

## Extension hooks

`.specify/extensions.yml` registers six `after_plan` hooks, all optional: `speckit.agent-context.update`, `speckit.critique.run`, `speckit.refine.status`, `speckit.security-review.plan`, `speckit.bugfix.verify` and `speckit.cleanup.run`. None was run. Critique and the security review are later steps of this spec's molecule.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
| --- | --- | --- |
| The `jobs` table's DDL names four columns that also appear in `JobJournalEntry` | SQL needs real columns for the primary key, the UNIQUE key constraint (FR-023) and the prune index (FR-009). The columns are copied from the validated entry in one function, and a read refuses a row that disagrees, so the entry stays the one source (research R2). | A JSON-only row can't carry the UNIQUE constraint. A column per field would copy the whole shape into SQL. |
| A start commits its `queued` row and confirms it before it spawns | It gives one process per key across servers (SC-002), and no worker for a start whose commit rolled back (FR-050, research R3; lead ruling on the analyze re-check). | Spawning inside the transaction leaves a worker running when an ambiguous commit had rolled back and freed the key's claim. |
