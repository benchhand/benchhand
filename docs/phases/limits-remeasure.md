# Limits re-measured: what the built code gives against each spec's estimates

Status: run for bead `bhn-3muc.1` (spec 009, FR-071; ADR-0024; ADR-0026), on `main` at `0a213161` plus the tool in `tools/limit_measure`. It reports what the built code can measure now, and names what it can't. It is not a pass for the limits it doesn't measure.

## Verdict

- **No default changes.** Every value measured sits far inside its bound, except one finding below (the YAML scan's cost near the 4 MiB cap). A default changes only on a measurement that shows a real workload hitting it, and none does.
- **The record copy is the committed replay fixture.** It stands in for a real record. The host that ran this (w1) holds no copy of the test project, and `BENCHHAND_TEST_PROJECT` is unset. The numbers for "a real record" come from `tests/fixtures/replay/hw` (58 files). The owner reruns the one command below on a copy of the test project and replaces the "Record copy" table. Until then, the record-size rows only show headroom over a small record.
- **The limits are registered, but a value set in a file isn't applied yet.** The registry holds 18 entries (table below). Each consumer still reads its entry's default, and the CLI edge refuses a command whose value isn't the default, with `settings.limit_not_applied` (`STUB(bhn-ut5o)`). So "tunable per project and through the CLI" holds for the registry and `config`, and not yet for the code that uses the limits. That bead is the producer this one needs for its first sentence.
- **Most of the specs' estimates are no longer settings.** ADR-0026 turned them into fixed constants or retired them. The table by spec below lists each under the spec that set it.

## Command

```
PYTHONPATH=tools/limit_measure uv run python -m limit_measure --record-copy <copy of a project with an hw/ folder>
```

The run reads the copy and writes nothing in it. It writes its journal measurement in a temp folder of its own. Each timed bound is the best of 3 runs, and the journal rows are 300 starts. The host ran at a load average of 11 to 28 on 64 cores, so the times are upper bounds.

## Registry entries

Each entry's default and minimum come from its generated field, and its ceiling is 16 times the default (256 levels for a depth). A test checks this table against the registry.

| Name | Owner | Default | Minimum | Ceiling | Unit |
|---|---|---|---|---|---|
| assembly.max_depth | 006 | 32 | 1 | 256 | levels |
| audit.retention_days | 011 | 30 | 1 | 480 | days |
| audit.rotate_bytes | 011 | 8,388,608 | 1 | 134,217,728 | bytes |
| chain.max_arguments_bytes | 011 | 1,048,576 | 1 | 16,777,216 | bytes |
| chain.max_arguments_depth | 011 | 64 | 1 | 256 | levels |
| flow.escalate_after_attempts | 001 | 3 | 1 | 48 | attempts |
| flow.excerpt_max_chars | 001 | 200 | 1 | 3,200 | chars |
| flow.max_issues | 001 | 100 | 1 | 1,600 | entries |
| flow.max_view_packets | 001 | 200 | 1 | 3,200 | entries |
| jobs.journal_max_rows | 004 | 20,000 | 1 | 320,000 | entries |
| jobs.journal_retention_days | 004 | 30 | 1 | 480 | days |
| jobs.log_max_bytes | 004 | 16,777,216 | 1 | 268,435,456 | bytes |
| jobs.max_running_jobs | 004 | 8 | 1 | 128 | entries |
| jobs.writer_hold_ms | 004 | 2,000 | 1 | 32,000 | milliseconds |
| jobs.writer_wait_ms | 004 | 5,000 | 1 | 80,000 | milliseconds |
| providers.hook_timeout_s | 010 | 300 | 1 | 4,800 | seconds |
| providers.long_hook_timeout_s | 010 | 3,600 | 1 | 57,600 | seconds |
| record.quote_max_chars | 007 | 120 | 1 | 1,920 | chars |

## Fixed constants

These are not settings (ADR-0026, ADR-0024 decision 6). A change is a code change.

| Constant | Owner | Value | Unit |
|---|---|---|---|
| record.MAX_TEXT_BYTES | 007 | 4,194,304 | bytes |
| record.MAX_YAML_DEPTH | 007 | 64 | levels |
| record.MAX_YAML_ALIASES | 007 | 1,000 | aliases |
| record.MAX_CSV_ROWS | 007 | 100,000 | rows |
| recheck.MAX_MANIFEST_ENTRIES | 013 | 20,000 | entries |
| recheck.MAX_FILE_BYTES | 013 | 67,108,864 | bytes |
| recheck.MAX_READ_BYTES | 013 | 1,073,741,824 | bytes |
| jobs.RESULT_MAX_BYTES | 004 | 8,388,608 | bytes |
| jobs.JOB_HANDLE_MAX_BYTES | 004 | 11,264 | bytes |
| storage.LOCK_WAIT_SECONDS | 003 | 10 | seconds |
| storage.busy_timeout_s | 003 | 5 | seconds |
| storage.quick_check_s | 003 | 10 | seconds |
| storage.quick_check_max_pages | 003 | 65,536 | pages |
| cel.COMPILE_TIMEOUT_SECONDS | 002 | 10 | seconds |
| cel.MAX_ARTIFACT_BYTES | 002 | 4,194,304 | bytes |
| cel.MAX_JSON_DEPTH | 002 | 64 | levels |
| cel.MAX_EXPRESSION_DEPTH | 002 | 32 | levels |
| cel.MAX_OUTPUT_BYTES | 002 | 1,048,576 | bytes |
| cel.MAX_ERROR_BYTES | 002 | 65,536 | bytes |
| cel.MAX_AUTHORED_TEXT_BYTES | 002 | 1,024 | bytes |
| env.PROBE_TIMEOUT_S | 009 | 5 | seconds |
| env.PROBE_MAX_OUTPUT_BYTES | 009 | 65,536 | bytes |
| env.DOWNLOAD_TIMEOUT_S | 009 | 1,800 | seconds |
| env.DOWNLOAD_MAX_BYTES | 009 | 2,147,483,648 | bytes |
| env.EXTRACT_MAX_BYTES | 009 | 8,589,934,592 | bytes |
| env.EXTRACT_MAX_ENTRIES | 009 | 200,000 | entries |

## Record copy

Measured on `tests/fixtures/replay` (a stand-in; see the verdict). Depth counts the top collection as level 1.

| What | Value | Bound |
|---|---|---|
| Files | 58 | 20,000 manifest entries (`recheck`) |
| Total bytes | 15,503 | 1 GiB read per snapshot |
| Largest file | 1,514 bytes | 4 MiB text read, 64 MiB per recheck file |
| YAML files, of which don't parse | 13, 0 | |
| Deepest YAML nesting | 5 levels | 64 |
| Most aliases in one file | 0 | 1,000 |
| Longest line | 116 characters | `flow.excerpt_max_chars` 200 |
| Most CSV lines | 0 | 100,000 rows |
| Most entries in one folder | 11 | |

## Bounds met at their limit

Each row builds the worst case that the bound allows and calls the production check.

| Check | Time |
|---|---|
| `file_bound`, a flow-shaped file of 4 MiB | 9.5 to 9.7 s |
| `file_bound`, a flow-shaped file of 1 MiB | 2.4 s |
| `file_bound`, 64 levels | 1.1 ms |
| `capped`, 10,000 issues cut to 100 | under 0.01 ms |
| `bounded_excerpt`, a line of 1,000,000 characters cut to 200 | under 0.01 ms |
| `parse_arguments`, 1,048,565 bytes (the bound is 1,048,576) | 7.7 to 8.0 ms |
| `parse_arguments`, 64 levels | 0.07 ms |

**Finding: the YAML scan costs about 2.3 microseconds per byte.** `file_bound` walks the YAML events in Python to find a deep nesting or an alias to a collection, before the parse. A file at the 4 MiB text-read cap spends 9.5 s there. The shipped flows are 12 to 15 KB (`flow.yaml` 12,567 bytes, `hybrid.yaml` 14,047, `hybrid-2.yaml` 15,157), so a real flow takes about 30 ms. The cap suits records, but for a flow, policy or contribution file it is far above any real file. The owner decides whether to give those a lower cap. It is not a setting today (security cut S23), and this bead changes no value.

## Job start, the journal writer's hold

300 starts, each `BEGIN IMMEDIATE`, an insert and the commit through `JobJournal.start`, on a new journal: median 23 to 33 ms, p95 47 to 75 ms, largest 284 to 800 ms across two runs on the loaded host. The default `jobs.writer_hold_ms` is 2,000 ms, so the typical start holds the writer for 1 to 2 percent of it, and the worst of 600 starts for 40 percent. The default stands. The measurement doesn't cover a journal at its 20,000-row default or concurrent services. The SC-009 run of `docs/phases/phase-2-jobs.md` covers reads over 10,000 rows.

## By spec

| Spec | Bead item | Result |
|---|---|---|
| 001 | 1 MiB, 64 levels, 100 issues, 10,000 entries, 200-character excerpts; 14-day settled retention | **Measured, no change.** The 1 MiB file bound is now the 4 MiB text-read cap and the 64-level bound is the fixed YAML depth (S23). `flow.max_issues` (100) and `flow.excerpt_max_chars` (200) are entries and cost nothing at their limit. The activation list has no entry bound, and `flow.settled_retention_days` is retired (S23), so neither has a value. Full `load_flow` on a real flow isn't timed: its CEL host adapter is a stub (`bhn-fl87`). |
| 002 | CEL compile and evaluation limits; `cel-evaluation-cost` | **Not measured.** The bounds are fixed constants (table above). Compile and evaluation need spec 002's host adapter (`bhn-fl87`), which isn't on `main`. `cel-evaluation-cost` stays deferred and has no entry. |
| 003 | Storage work limits, fence hold times | **Constants recorded, not measured.** Spec 003 declares no entry (S18). Its bounds are the constants above. No fence exists on `main` beyond the path helper `job_fence`, so there is no hold time to measure. |
| 004 | Job limits, 8 MiB output, `writer_hold_ms` | **`writer_hold_ms` measured, no change.** The 8 MiB result cap is a fixed constant (ADR-0026). `jobs.log_max_bytes` (16 MiB) and `jobs.max_running_jobs` (8) are entries. No run here fills one. |
| 005 | Record work limits behind `record.work_limit` | **Measured on the stand-in.** They are the fixed `WorkLimit` constants of `record/store.py` (table above). The scan shows the headroom on a small record. No key named `record.work_limit` exists. |
| 007 | 4 MiB, 10,000 rows, 64 levels, 1,000 aliases, 5,000 part folders, 10,000 files, 1 GiB; pending threshold (200 packets, 256 MiB) | **Partly measured.** The text, depth, alias and row bounds are fixed constants, scanned on the stand-in. The part-folder, matrix and BOM keys are retired with no constant. The file and byte bounds are spec 013's recheck constants (20,000 entries, 1 GiB). The pending threshold has no code on `main`. `record.quote_max_chars` (120) is the one entry. |
| 008 | Result bound, part budget, session limits, 14-day and 1,000-row retention | **Not measured.** Spec 008's `bound` is a stub (`bhn-ozek`), and no envelope-handle store exists on `main`. |
| 009 | Doctor and setup resource caps | **Recorded, not measured.** They are fixed constants (S24), and the download and extraction bounds belong to code that isn't built (spec 015). |
| 010 | Build, lock-wait and download limits, warm-up pool, 16-key and 64-request queues | **Not measured.** The provider runtime isn't built (`bhn-348m`). The two hook deadlines are entries (300 s and 3,600 s). Nothing reads them yet. |
| 011 | Chain reserve and the 20,000-byte bound against real tool results | **Partly measured.** The argument bounds are measured above. The reserve and the result bound need spec 008's `bound` (`bhn-ozek`). `chain_run` gave 16 to 19 ms per call on a real record copy (`docs/phases/phase-2-tool-chain.md`). |

## Deferred

- A run on a copy of the real test project, to replace the stand-in table. The owner runs the command above.
- Applying a file's or `--limit`'s value in each consumer: `bhn-ut5o`.
- The CEL host adapter, for 002 and the full flow load of 001: `bhn-fl87`.
- Spec 008's `bound`, for 008 and 011's reserve: `bhn-ozek`.
- The provider runtime, for 010: `bhn-348m`.
- A lower cap for flow, policy and contribution files: the owner's call, from the finding above.
