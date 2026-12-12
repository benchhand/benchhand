# Phase 2: the job service killed and restarted on a copy of a real record

Status: run for the owner's review gate (bead `bhn-f2xh`, spec 004, `specs/004-jobs/quickstart.md` section 7). Written 2026-12-09 against `main` at `452ac0d09`; the run used code commit `dfbd555fe`. The run used a copy of the test project, which holds the `hw/` record. The original was only read. This page gives counts, digests, exit codes and bead ids, and no file name, value or line from the record (constitution X).

## Verdict

- **The built service recovers on a real record copy.** `jobs_smoke` started a short job and a long one through `start_job` and the real chain's finaliser, from a process of its own. It killed that process with SIGKILL while the long job ran. A new `JobService` on the same copy then judged the unfinished row `interrupted`.
- **The short job answers its final status.** It is `succeeded` with exit code 0, and `job_result` serves its kept result, an envelope with status `ok`.
- **The long job answers `interrupted` with its re-run call.** The call is `synthetic.jobs_start` with the arguments that started the job. `job_result` of it is refused with `jobs.not_finalised`, as the contract says for a job that has no result.
- **The start report names nothing it shouldn't.** It lists the long job as the one interrupted. Nothing is pruned, unverifiable or unjudged. There is no legacy run folder and no finding. The journal is available.
- **The record stays byte-identical.** The tree digest of the copy, leaving out `.benchhand/`, is the same before the run and after it.
- **SC-009 holds with room.** The p95 of 1,000 `job_status` calls over 10,000 journal rows is under 1.5 ms in every recorded run, against a limit of 200 ms.
- **`just check` exits 0.**

## Commands and exit codes

| # | Command | Exit |
|---|---|---|
| 1 | `mktemp -d`, then `cp -R <test project>/<each entry except .cad-work> <temp folder>/benchhand-test-project/` | 0 for each entry |
| 2 | `PYTHONPATH=tools/jobs_smoke uv run python -m jobs_smoke <temp folder>/benchhand-test-project` | 0 |
| 3 | `uv run pytest tests/test_jobs_smoke.py` | 0 (13 passed) |
| 4 | `uv run pytest packages/benchhand-core/tests/api/test_job_operations.py -k sc_009 -s` (three runs) | 0 |
| 5 | `just check` (nohup, load average over 5 minutes under 60) | 0 |
| 6 | `uvx slopvac lint docs/phases/phase-2-jobs.md --format json` | 0, 0 errors |

Command 4 ran on code commit `dfbd555fe`. Commands 2, 3 and 5 ran again after the review, after the review made the tree digest a manifest of each entry's path, type and own sha256, bounded the wait for the owner's whole report line and made unjudged staging a failure. That rerun gives the output below.

Command 2 is the smoke command. The task text names `scripts/jobs_smoke.py`. The repository has no `scripts/` folder, so the tool follows the layout of `tools/chain_run`: `tools/jobs_smoke/jobs_smoke/`, run as a module with `PYTHONPATH=tools/jobs_smoke`. It isn't installed or packaged.

## What the run did

The copy held 9,124 files outside `.benchhand/` and 2.2 GB. Its tree sha256 was the same before the run and after it:

```text
d6765e3dcd873feb9bcfdd0f1fc9560a05c40f6ca544f9ca981c61fb9fc441e4
```

- **The copy.** The test project holds 5.9 GB, of which 4.3 GB is `.cad-work/`, a CAD scratch folder that isn't the record. The copy leaves that folder out and keeps the rest: `hw/` (1.6 GB), `.git`, `.claude`, `.opencode` and the top-level files. This is a deviation from a plain `cp -R` of the project, made to spare disk space.
- **The tree digest** is the sha256 of a sorted manifest with one line per entry: its relative path, its type (file or link), and the file's own sha256 or the link's target text. Links aren't followed. A changed type, a moved byte or a removed file each change it, and the entry count is compared too. It leaves out the top-level `.benchhand/`, the one folder the service writes in. A folder it can't read stops the run. A copy that already holds `.benchhand/state.sqlite` is refused, so an earlier run's jobs don't mix with this one's.
- **The job service process** (`owner.py`, run by path) builds a `Chain` with one synthetic tool, `synthetic.jobs_start`, whose execution mode is `sync_or_job`. Its body calls `start_job` with a `JobStart` that carries `call.job_finaliser()`, the real `ChainResultFinaliser`. That is how `tests/api/chain_jobs.py` starts jobs. Phase 3 registers the real `jobs.status`, `jobs.result` and `jobs.cancel`, and Phase 4 registers `jobs.start`, so a stand-in tool takes the call until then.
- **The two jobs.** The short job is a Python command that writes `{"swept": 3}` to the file in `BENCHHAND_JOB_RESULT` and exits. The long job sleeps for 600 seconds. The process starts the short job, waits until `job_status` answers `succeeded`, starts the long job, waits until it answers `running`, prints both ids as one JSON line, and waits to be killed. It waits at most 60 seconds for each status.
- **The kill.** The run reads the ids, then kills the process with SIGKILL and reaps it. The return code is -9.
- **The new service.** `JobService` on the same copy gives the start report. The run asks it for `job_status` and `job_result` of both jobs, closes it, and takes the digest again.
- **Only the public API.** The tool uses `JobService`, `start_job`, `job_status` and `job_result`, and the chain's `CallState.job_finaliser()`.

## Output of the run

The run printed this. The job ids are random, and no line names a file of the record.

```text
record copy: 9124 files outside .benchhand/
tree sha256 before: d6765e3dcd873feb9bcfdd0f1fc9560a05c40f6ca544f9ca981c61fb9fc441e4
tree sha256 after:  d6765e3dcd873feb9bcfdd0f1fc9560a05c40f6ca544f9ca981c61fb9fc441e4
the job service process: ended with return code -9 (SIGKILL is -9)
start report: journal available True; interrupted ['33db35ad4ddf']; unverifiable []; pruned []; unjudged staging 0; legacy run folder False; findings []
short job 1ad9d91869e7: status succeeded, exit code 0; its kept result is an envelope with status ok
long job 33db35ad4ddf: status interrupted, exit code None; re-run call synthetic.jobs_start with arguments {"arguments": {}, "kind": "smoke/long"}
long job's result: jobs.not_finalised
```

After the run, `.benchhand/` in the copy held `state.sqlite`, `logs/audit/` with one day's audit file, and `logs/jobs/` with the log of each job and the output and kept result of the short job. `ps` found no process of the long job left, so the supervisor ended its group when its owner died (`supervisor.py`). The run doesn't assert that.

## Checks and results

| Check | Result |
|---|---|
| The tree digest of the copy, leaving out `.benchhand/`, before and after the run | equal |
| The job service process ended by SIGKILL | return code -9 |
| The start report: journal available, and the interrupted ids are the long job's, and only its | pass |
| The short job: `succeeded`, exit code 0, kept result with envelope status `ok` | pass |
| The long job: `interrupted`, exit code none, re-run call with the tool and arguments that started it | pass |
| The run prints no record file name or line | `tests/test_jobs_smoke.py` checks the output of a run on a project with known names and lines |

The run exits 1 and prints a `PROBLEM:` line for each check that fails. The tests cover a clean run, a second run on the same copy (refused), a project that changes during the run (exit 1), the digest leaving out `.benchhand/`, and the output holding no record name.

## SC-009: the status latency

The limit is a p95 under 200 ms for 1,000 `job_status` calls over a journal of 10,000 rows, setup excluded, on a fresh service so that every answer comes from the journal (`test_sc_009_the_p95_of_1000_status_calls_over_10000_journal_rows_is_under_200_ms`).

| Source | p95 (milliseconds) |
|---|---|
| `bhn-rgjg` close reason (#304), three runs | 0.46, 1.41, 0.56 |
| This branch, three runs, load average 15 to 16 | 0.46, 0.40, 0.42 |

The recorded runs predate the cutover of the job store to the journal (`bhn-5qa`), so the second row measures the current code once more.

## Open stubs and open beads of spec 004

`git grep -n 'STUB(bhn-' -- packages/benchhand-core/src/benchhand_core/jobs` finds one bead, open:

| Bead | What the stub leaves | Where |
|---|---|---|
| `bhn-07n7` | The fact cache's `facts` store replaces `MemoryCheckpointStore` in Phase 4, and `test_job_checkpoints.py` reruns against it. The code ships in 0.3.0; the swap lands with spec 30. | `checkpoints.py` |

The two other Phase 2 swaps are closed: `bhn-3hdo` (the state database) and `bhn-3rzy` (the result finaliser). Spec 004 keeps one more bead open by design: `bhn-mol-zg6.7`, the Phase 4 review gate, which waits on this gate and on `bhn-07n7`.

## Accepted gaps recorded on the beads

Each was ruled by the lead under the security cut (ADR-0026): a double fault, or a case that needs deliberate interference.

- **`bhn-mol-zg6.8`, from #293 r1.** A transient write error on the kept result after the finaliser returns discards the bytes with no retry, and the row's result fields stay null. `docs/contract/jobs.md` documents it.
- **`bhn-mol-zg6.8`, from #293 r2.** If the first sync of the parent folder after creating `logs/jobs` fails, a later start skips the sync. After a power cut, a committed digest could name a file whose directory entry wasn't durable.
- **`bhn-mol-zg6.8`, from #295 r3.** An externally suspended anchor makes the start wait unbounded. It needs deliberate interference.
- **`bhn-rgjg`, from the #304 delta review.** Two double faults. First, the journal refuses the running row of a row it just confirmed and `terminate()` raises, so the work is untracked after the launch failure. Second, a late-confirmed retry whose running and failed writes are both refused reports `LaunchFailed` from the in-memory status. Both are follow-up only if seen in practice.
- **`bhn-mol-zg6.6`, closed.** With `journal_max_rows=1` and a clock that moved backward, a job judged `interrupted` could be pruned in the same operation. #308 r3 delta 2 closed it: `jobs.status` and `jobs.cancel` now build the handle and the re-run call from one judged entry.

This list comes from the beads that the gate names and their notes. Other spec 004 beads were not searched.

## Not covered

- The jobs are synthetic and the starting tool is a stand-in. The run doesn't call the registered `jobs.*` tools, which come in Phase 3 and 4.
- The run doesn't cancel a job, replay a key, or hit a limit. The tests in `just check` cover them.
- The run doesn't read the record. It says nothing about the record's contents, only that the service leaves it as it was.
- The copy leaves out the 4.3 GB `.cad-work/` folder.
- One run on one copy. The start report had no staging folder to judge.
