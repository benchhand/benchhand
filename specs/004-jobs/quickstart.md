<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Quickstart: validating jobs

**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Date**: 2026-11-28

This guide says how to prove the feature works once its blocks land. It names commands and expected outcomes. The shapes are in [data-model.md](data-model.md), and the rules in [research.md](research.md).

## Prerequisites

- A POSIX host, macOS or Linux. Windows raises `Unsupported` (A-12).
- The workspace synced: `uv sync --all-packages`.
- For the review gate's run against a real record: a scratch copy of a project record in a temporary directory, never the original.

## 1. The contract (B1, B6)

```sh
task contracts-check
uv run pytest tests/test_contracts_gen.py tests/test_contracts_gen_domain.py tests/test_tool_contracts.py
```

Expected:

- `jobs/job.schema.json` has `x-version` `2.0.0`, with no `JobRecord` and with `interrupted` in `JobStatus`;
- the examples validate, including the `interrupted` handle;
- `jobs/tools` holds the four descriptors, and spec 011's descriptor check passes on them;
- the drift check is clean after regenerating.

## 2. The journal (B2)

```sh
uv run pytest packages/benchhand-core/tests/test_job_journal.py packages/benchhand-core/tests/test_job_service.py packages/benchhand-core/tests/test_job_process.py
```

Expected:

- after the run, the test project's `.benchhand/` has no `runs/` folder, and the `jobs` table has one row per job (SC-001);
- a job started after the database file was deleted still starts, answers and cancels from memory (SC-007);
- a fresh service answers `status` for a job it didn't start from the journal, and the call runs one statement on the jobs table, that job's row by its key, over a small and a large journal alike (SC-009, amended 2026-12-20: no time budget);
- every test that passed on `main` before the change passes, or is replaced by a test of the same behaviour (SC-010).

## 3. Keys and restarts (B3)

```sh
uv run pytest packages/benchhand-core/tests/test_job_keys.py packages/benchhand-core/tests/test_job_interrupted.py packages/benchhand-core/tests/test_job_recovery.py
```

Expected:

- 20 concurrent keyed starts with the same inputs start one process (SC-002);
- the same key with changed inputs is refused, with `jobs.key_conflict` and a next action, and starts nothing (SC-003);
- a service in a child process that is killed with SIGKILL leaves an entry that the next service answers as `interrupted`. Its re-run call starts a job with the same kind and arguments (SC-004);
- a job of a second live service is never `interrupted`, and no process is signalled from a journal id (SC-005).

## 4. Staging (B4)

```sh
uv run pytest packages/benchhand-core/tests/test_job_staging.py
```

Expected, after a staging build is killed and the service starts again (SC-006):

- the killed build's folder is gone;
- the folder of a running job stays;
- a folder with `build.json` stays, although its job ended;
- the removal runs under spec 003's project lock, and a lock wait that times out keeps the folder and names it in the start report with `storage.busy` (FR-052);
- a folder the service can't judge stays, and the start report names it;
- every file under `.benchhand/sealed/` has the same sha256 as before.

## 5. Operations and checkpoints (B5, B7)

```sh
uv run pytest packages/benchhand-core/tests/api/test_job_operations.py packages/benchhand-core/tests/test_job_checkpoints.py
```

Expected:

- `start_job` with `version/seal` or `release/package` gives `Refused` with `jobs.kind_requires_own_tool` and a next action naming `version.seal` or `release.package`. No journal row and no process exist afterwards (SC-011);
- a job that a dropped caller started is reported by id, and a second caller fetches its result (US4);
- `cancel_job` twice gives `cancelled` both times;
- `job_result` returns the kept result with the RFC 8785 digest that the finaliser wrote (SC-011, owner question Q4);
- a checkpointed run interrupted after six of ten units re-runs four, reports six resumed, and equals a run from scratch (SC-008).

## 6. The full check

```sh
task check
```

Expected: lint at the complexity limits, the type check, the tests, the contract checks and the prose check all pass.

## 7. The review gate run

For the phase document, run the built service against the scratch copy of a real record:

1. Start a short synthetic job and a long one through the service, from a Python shell in the workspace environment.
2. Kill the shell's process with SIGKILL while the long job runs.
3. Start a new service on the same copy and read its start report.
4. Ask for the long job's status.

Expected: the report names no removed record files and no unjudged entries. The long job answers `interrupted` with its re-run call, and the short job answers its final status. Record the commands and their output in the phase document, with no project data in it.
