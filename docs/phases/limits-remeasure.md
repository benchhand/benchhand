# Limits re-measured: what the built code gives against each spec's estimates

Status: run for bead `bhn-3muc.1` (spec 009, FR-071; ADR-0024; ADR-0026), on `main` at `0a213161` plus the tool in `tools/limit_measure`. It reports what the built code can measure now, and names what it can't. It is not a pass for the limits it doesn't measure.

## Verdict

- **No default changes.** No measurement shows a real workload hitting a bound. A default changes only on such a measurement.
- **This is a partial re-measure, and the bead stays open.** The ceiling runs (ADR-0024 decision 7: defaults and ceilings together) were not run, there is no spec 006 verdict, and the real-record run is deferred. T054 stays open. See "What was measured, built but not measured, and not available".
- **The record copy is the committed replay fixture.** It stands in for a real record. The host that ran this (w1) holds no copy of the test project, and `BENCHHAND_TEST_PROJECT` is unset. The numbers for "a real record" come from `tests/fixtures/replay/hw` (58 files). The owner reruns the one command below on a copy of the test project and replaces the "Record copy" table. Until then, the record-size rows only show headroom over a small record.
- **A value set in a file or by `--limit` is applied, for every entry but three (bead `bhn-04j49`).** Each entry's consumer reads the value in force for the call, resolved from the user's file, the project's file and `--limit`. A server that starts with no `--project` reads a project's settings when `project.open` or the root discovery binds it, and keeps them as that binding's one snapshot, so `chain.*`, `audit.*`, `envelope.*`, `record.*`, `assembly.max_depth`, `evidence.*`, `flow.*`, `jobs.*`, `kernel.*`, `providers.*`, `freecad.version_read_timeout_s`, `freecad.addon_fetch_timeout_s`, `server.max_request_bytes` and `server.shutdown_grace_s` take effect there as at a start on a project. `server.max_in_flight_calls` and `server.max_waiting_calls` are two that nothing enforces yet: calls run one at a time and none waits in a bounded queue (bead `bhn-l4na2`). `freecad.probe_timeout_s` is the third: it bounds the provider's module-import probe, which isn't built, so nothing reads it yet. Two keys nothing could read are retired, not applied: `flow.escalate_after_attempts` and `flow.max_view_packets`; they return with the code that reads them. `kernel.diff_time_budget_s` and `kernel.diff_reply_headroom_s` were retired the same way and are entries again, read by `model.diff` (M4.4, bead `bhn-hdcaj.4`).
- **Most of the specs' estimates are no longer settings.** ADR-0026 turned them into fixed constants or retired them. The table by spec below lists each under the spec that set it.

## Command

```
PYTHONPATH=tools/limit_measure uv run python -m limit_measure --record-copy <copy of a project with an hw/ folder>
```

The run reads the copy and writes nothing in it. It writes its journal measurement in a temp folder of its own. Each timed check is run 3 times and the smallest and largest are shown. The journal rows are 300 starts. Times are observed on a loaded host and are not bounds.

## Registry entries

Each entry's default and minimum come from its generated field, and its ceiling is 16 times the default (256 levels for a depth), except `providers.stderr_tail_bytes`, whose ceiling is the stderr ring's minimum, and `server.max_in_flight_calls`, whose ceiling spec 014 states as 64 (bead `bhn-mjk9u`). A test checks this table against the registry.

| Name | Owner | Default | Minimum | Ceiling | Unit |
|---|---|---|---|---|---|
| assembly.max_depth | 006 | 32 | 1 | 256 | levels |
| audit.retention_days | 011 | 30 | 1 | 480 | days |
| audit.rotate_bytes | 011 | 8,388,608 | 1 | 134,217,728 | bytes |
| chain.max_arguments_bytes | 011 | 1,048,576 | 1 | 16,777,216 | bytes |
| chain.max_arguments_depth | 011 | 64 | 1 | 256 | levels |
| envelope.handle_max_rows | 008 | 1,000 | 1 | 16,000 | entries |
| envelope.handle_retention_days | 008 | 14 | 1 | 224 | days |
| envelope.result_bound_bytes | 008 | 20,000 | 16,384 | 320,000 | bytes |
| envelope.store_max_result_bytes | 008 | 16,777,216 | 1 | 268,435,456 | bytes |
| envelope.store_max_session_bytes | 008 | 67,108,864 | 1 | 1,073,741,824 | bytes |
| envelope.store_max_session_results | 008 | 256 | 1 | 4,096 | entries |
| evidence.job_threshold_bytes | 007 | 268,435,456 | 1 | 4,294,967,296 | bytes |
| evidence.job_threshold_packets | 007 | 200 | 1 | 3,200 | entries |
| flow.excerpt_max_chars | 001 | 200 | 1 | 3,200 | chars |
| flow.max_issues | 001 | 100 | 1 | 1,600 | entries |
| freecad.addon_fetch_timeout_s | 015 | 600 | 1 | 9,600 | seconds |
| freecad.probe_timeout_s | 015 | 120 | 1 | 1,920 | seconds |
| freecad.version_read_timeout_s | 015 | 15 | 1 | 240 | seconds |
| jobs.journal_max_rows | 004 | 20,000 | 1 | 320,000 | entries |
| jobs.journal_retention_days | 004 | 30 | 1 | 480 | days |
| jobs.log_max_bytes | 004 | 16,777,216 | 1 | 268,435,456 | bytes |
| jobs.max_running_jobs | 004 | 8 | 1 | 128 | entries |
| jobs.writer_hold_ms | 004 | 2,000 | 1 | 32,000 | milliseconds |
| jobs.writer_wait_ms | 004 | 5,000 | 1 | 80,000 | milliseconds |
| kernel.build_workers | 016 | 4 | 1 | 64 | entries |
| kernel.diff_reply_headroom_s | 016 | 5 | 1 | 80 | seconds |
| kernel.diff_time_budget_s | 016 | 30 | 1 | 480 | seconds |
| kernel.source_max_bytes | 016 | 268,435,456 | 1 | 4,294,967,296 | bytes |
| kernel.source_max_files | 016 | 4,096 | 1 | 10,000 | entries |
| providers.build_lock_wait_s | 010 | 900 | 1 | 14,400 | seconds |
| providers.build_queue_keys | 010 | 16 | 1 | 256 | entries |
| providers.build_timeout_s | 010 | 900 | 1 | 14,400 | seconds |
| providers.download_max_bytes | 010 | 2,147,483,648 | 1 | 34,359,738,368 | bytes |
| providers.download_timeout_s | 010 | 600 | 1 | 9,600 | seconds |
| providers.hook_timeout_s | 010 | 300 | 1 | 4,800 | seconds |
| providers.initialize_timeout_s | 010 | 60 | 1 | 960 | seconds |
| providers.long_hook_timeout_s | 010 | 3,600 | 1 | 57,600 | seconds |
| providers.request_queue_length | 010 | 64 | 1 | 1,024 | entries |
| providers.shutdown_timeout_s | 010 | 5 | 1 | 80 | seconds |
| providers.stderr_ring_bytes | 010 | 65,536 | 65,536 | 1,048,576 | bytes |
| providers.stderr_tail_bytes | 010 | 4,096 | 1 | 65,536 | bytes |
| providers.warm_pool_size | 010 | 4 | 1 | 64 | entries |
| record.quote_max_chars | 007 | 120 | 1 | 1,920 | chars |
| record.yaml_max_bytes | 007 | 1,048,576 | 1,024 | 4,194,304 | bytes |
| server.max_in_flight_calls | 014 | 8 | 1 | 64 | entries |
| server.max_request_bytes | 014 | 2,097,152 | 1,048,576 | 33,554,432 | bytes |
| server.max_waiting_calls | 014 | 64 | 0 | 1,024 | entries |
| server.roots_discovery_timeout_s | 014 | 2 | 1 | 32 | seconds |
| server.shutdown_grace_s | 014 | 10 | 1 | 160 | seconds |

## Consistency gaps of the re-measure (bead `bhn-04j49`)

The re-measure's section 4 named these. Each is settled here, with what was done.

| Gap | What was done |
|---|---|
| `record.edit`'s `text` bound (4 MiB) passed the schema and was refused by the chain (1 MiB) | The character bounds were lowered to fit the byte budgets: the schema's bound is 150,000 characters (`record/edit` 0.2.0), and `record.write_decision`'s `body`, which had the same gap, is 150,000 too (`record/write-decision` 0.4.0). The bound holds for a call sent as UTF-8 JSON that escapes only what JSON requires, where a character takes at most 6 bytes (a control character's `\u` escape): the widest schema-valid call of each tool, every string and list at its longest, fits the default chain bound, and so the request bound. `tests/test_argument_bounds.py` validates those calls against the schemas and puts them through the chain's parser; `packages/benchhand/tests/api/test_argument_bounds_stdio.py` sends them over stdio and writes the longest text and body of 4-byte characters. A caller that escapes non-ASCII characters as `\u` pairs can still be refused by the chain, which names its bound. The chain's own bound is unchanged. |
| The server resolved no project limits when it bound a project | A binding after start publishes one snapshot (`benchhand.cli.binding`, spec 014 FR-040, FR-056): the loaded configuration, the limits with `--limit` on top, and the loader's findings and file reads. `project.open` reads the candidate's settings before its first write and refuses one that can't be applied with the loader's or the resolver's finding, nothing written and the session unbound; the root discovery doesn't bind such a root. The chain takes each call's bounds from the snapshot and puts it in force (`benchhand_core.config.in_force`), so `env.doctor` reports the bound file's findings and each stamp names its bytes; the job service, the provider host, the transport's request bound and the shutdown grace read the same snapshot. An edit after the bind changes none of them. A warning such as `settings.retired_key` binds. The request bound never rises above its start value, and a project value that leaves it under the argument bound plus 64 KiB is ignored with a `settings.limit_out_of_range` warning (FR-038, FR-040). |
| 29 entries nothing read | See the table below. |
| `providers.download_timeout_s` (600 s) against `env.DOWNLOAD_TIMEOUT_S` (1,800 s) | They bound different steps: the first, each download of a provider environment's pinned files; the second, `setup`'s FreeCAD download. No value changed. Both say so now. |
| `providers.stderr_ring_bytes`: minimum equal to default | Intended: the ring's minimum is the tail's ceiling (research R9), so a tail always fits. A test holds it. Both sizes are wired: the provider host passes its resolved ring and tail to each provider process it starts, and the environment builder takes the tail. |
| `server.max_in_flight_calls`, `server.max_waiting_calls` not enforced | Bead `bhn-l4na2`. Left as entries. |

| Entry | Done |
|---|---|
| `flow.max_issues`, `flow.excerpt_max_chars` | Wired: the flow loader and the policy service read them in force; an excerpt is cut to the bound. |
| `flow.escalate_after_attempts`, `flow.max_view_packets` | Retired (`settings.retired_key`): no attempts are counted and no issue view exists. |
| `jobs.writer_hold_ms`, `writer_wait_ms`, `journal_max_rows`, `journal_retention_days` | Wired: the job service of the bound project builds its journal with them. |
| `assembly.max_depth`, `record.quote_max_chars` | Wired: put in force around each built body, as `record.yaml_max_bytes` is. |
| `envelope.store_max_result_bytes`, `store_max_session_bytes`, `store_max_session_results`, `handle_max_rows`, `handle_retention_days` | Wired: the result store and the handle rows read them in force. A session limit under one marker's size (256 bytes) keeps no marker either: the handle is expired, and the session never holds more than the limit. |
| `providers.hook_timeout_s`, `long_hook_timeout_s`, `initialize_timeout_s` | Already read from the files; the host now also takes the run's `--limit` values. |
| `providers.shutdown_timeout_s`, `request_queue_length` | Wired: the connection reads them from the host's deadline policy. |
| `providers.warm_pool_size`, `build_queue_keys` | Wired: the host makes the warm-up with them. |
| `freecad.version_read_timeout_s` | Wired: the lookup's version read and the install's check, which is the same `--version` read, take it in force. |
| `freecad.probe_timeout_s` | Not read: it bounds the provider's module-import probe, which isn't built (`benchhand freecad probe` reports `unknown`). It is wired when that probe is. |
| `kernel.build_workers`, `kernel.source_max_files`, `kernel.source_max_bytes` | Wired through the limits in force, which a build job keeps from the call that started it: `part_stages` takes the workers and the budget from them when it is given none. |
| `kernel.diff_time_budget_s`, `kernel.diff_reply_headroom_s` | Retired by this bead (`model.diff` wasn't built), and wired again by M4.4 (bead `bhn-hdcaj.4`): `model.diff` takes both from the limits in force for the call. |

## Fixed constants

These are not settings (ADR-0026, ADR-0024 decision 6). A change is a code change.

| Constant | Owner | Value | Unit |
|---|---|---|---|
| record.MAX_TEXT_BYTES | 007 | 4,194,304 | bytes |
| record.MAX_YAML_DEPTH | 007 | 64 | levels |
| record.MAX_YAML_ALIASES | 007 | 1,000 | aliases |
| record.MAX_CSV_ROWS | 007 | 100,000 | rows |
| assembly.MAX_OCCURRENCES | 006 | 5,000 | entries |
| assembly.MAX_SUBASSEMBLIES | 006 | 1,000 | entries |
| assembly.MAX_STEPS | 006 | 2,000 | entries |
| assembly.MAX_RETAINED_BY_IDS | 006 | 10,000 | entries |
| impact.IMPACT_MAX_ENTRIES | 013 | 1,000 | entries |
| recheck.MAX_CHANGED_INPUTS | 013 | 100 | paths |
| recheck.MAX_MANIFEST_ENTRIES | 013 | 20,000 | entries |
| recheck.MAX_FILE_BYTES | 013 | 67,108,864 | bytes |
| recheck.MAX_READ_BYTES | 013 | 1,073,741,824 | bytes |
| recheck.DEADLINE_S | 013 | 30 | seconds |
| envelope.QUOTE_MAX_CHARS | 008 | 200 | chars |
| jobs.RESULT_MAX_BYTES | 004 | 8,388,608 | bytes |
| jobs.JOB_HANDLE_MAX_BYTES | 004 | 11,264 | bytes |
| storage.LOCK_WAIT_SECONDS | 003 | 10 | seconds |
| storage.busy_timeout_s | 003 | 5 | seconds |
| storage.quick_check_s | 003 | 10 | seconds |
| storage.quick_check_max_pages | 003 | 65,536 | pages |
| storage.MARKER_MAX_BYTES | 003 | 4,097 | bytes |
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
| freecad.ADDON_FETCH_MAX_BYTES | 015 | 536,870,912 | bytes |

## Record copy

Measured on `tests/fixtures/replay` (a stand-in; see the verdict), read from `design/` and `hw/`. The YAML depth, the alias count and the CSV row count come from the production readers of `record/formats.py`: an alias counts once plus the aliases of the node it names, and adds that node's depth; a CSV file's rows are its records less the header, a blank line is no row, and a quoted cell may span lines. The YAML figures are **YAML composition (no duplicate-key check)**: the tool composes the nodes with production's bounded loader and does not run the duplicate-key check, so a file counted as composing may still be refused by production. An undefined alias or a text past a bound counts as refused. CSV files the reader refuses are reported separately and are never counted as zero rows. The scan applies no row cutoff; production refuses a CSV past 100,000 rows (`MAX_CSV_ROWS`). The top collection is level 1.

| What | Value | Bound |
|---|---|---|
| Files | 58 | |
| Total bytes | 15,503 | |
| Largest file | 1,514 bytes | 4 MiB text read |
| YAML composition (no duplicate-key check): files, of which refused | 13, 0 | |
| Deepest YAML nesting | 5 levels | 64 |
| Most aliases in one file | 0 | 1,000 |
| Longest line | 116 characters | `flow.excerpt_max_chars` 200 (a different bound: it cuts a quoted excerpt) |
| Most CSV data rows in one file | 0 | 100,000 rows (production's cutoff) |
| CSV files the reader refused | 0 | |
| Most entries in one folder | 11 | |
| Recheck's file set (`design/` in HEAD's tree) | none measured | 20,000 manifest entries, 64 MiB per file, 1 GiB per snapshot, 30 s of Git |

The recheck bounds apply to the files tracked under `design/` in a pinned Git tree (`recheck/stamp.py`, `recheck/git.py`), not to the whole project, so the stand-in's 58 files and 15,503 bytes are not set against them. The stand-in has no `design/` folder and is not a Git repository, so this run lists no recheck file set and makes **no recheck headroom claim**. On a project copy that is a Git repository, the tool lists `design/` through `RecheckGit.capture_committed` (HEAD's tree; the staged capture runs `git write-tree` and would write into the copy) and prints the file count, bytes, largest file and the time the Git listing took. A copy with only `design/` is accepted.

## Bounds met on synthetic input

Each row builds an input and calls the production check. The size is the input's exact size. Each time is the smallest and largest wall time of 3 runs, over two runs of the tool, on a host at a load average of 36 to 66 on 64 cores. These are observed times. They are not upper bounds, and the repeated input is not a proven worst case for its check.

| Check | Input | Observed |
|---|---|---|
| `file_bound`, a repeated flow-shaped sequence | 4,194,295 bytes (the cap is 4,194,304) | 9.6 to 11.3 s |
| `file_bound`, the same sequence | 1,048,565 bytes | 2.4 to 2.5 s |
| `file_bound`, nested sequences | 64 levels, 128 bytes | 1.1 to 1.2 ms |
| `capped` | 10,000 issues, cut to 100 | 0.00 to 0.02 ms |
| `bounded_excerpt` | a line of 1,000,000 characters, cut to 200 | 0.00 to 0.03 ms |
| `parse_arguments` | 1,048,565 bytes (the bound is 1,048,576) | 7.8 to 8.4 ms |
| `parse_arguments` | 64 levels, 380 bytes | 0.07 to 0.11 ms |

## Shipped flows

`file_bound` on each flow the package ships, read from `benchhand_core/flow/data`: 3 runs each, over two runs of the tool.

| File | Size | Observed |
|---|---|---|
| `flow.yaml` | 12,567 bytes | 7.8 to 8.2 ms |
| `hybrid.yaml` | 14,047 bytes | 10.5 to 10.8 ms |
| `hybrid-2.yaml` | 15,157 bytes | 11.0 to 11.1 ms |

This is the time of the bound check on those files, not of a full `load_flow`. The earlier draft extrapolated about 30 ms from the synthetic rate. The measured times are lower, so that extrapolation is withdrawn and nothing is concluded from the synthetic rate. The synthetic 4 MiB row shows only that this check took 9.6 to 11.3 s on that input. Whether flow, policy and contribution files should have a lower cap is the owner's call. It is not a setting today (security cut S23), and this bead changes no value.

## Job start: the instrumented `_Hold` interval

The measurement wraps the journal's own `_Hold` for the run (in `tools/limit_measure`; no production code changes). The journal makes a `_Hold` right after `BEGIN IMMEDIATE` and releases it right after the `COMMIT`, so a hold is timed from the first to the second. The figure is **the instrumented `_Hold` interval (handler install to removal, including the benchmark's entry preparation)**: the timer starts when `_Hold` installs its progress handler and stops after the handler is removed, not at the SQL `BEGIN IMMEDIATE` and `COMMIT` themselves. Opening the database and acquiring the writer are outside it. The tool builds each journal entry (reading and validating the fixture) before `start()`, so that work is outside the interval. What stays inside is the insert the benchmark runs in the block and the handler's own install and removal. Each run checks that the connection was inside the transaction when each hold began and outside it when each ended, and that a separate read of the journal finds every row committed.

300 starts on a new journal, two runs of the tool: 300 of 300 holds began inside the transaction and ended after the commit, and 300 of 300 rows were read back committed, in both. Observed intervals (entries prepared before `start()`; rerun on a host at load average 10 to 38): median 2.7 ms, p95 4.2 to 4.3 ms, largest 14.3 to 15.8 ms. The earlier figures (median 4.3 to 4.8 ms) had the entry preparation inside the interval and are replaced. The default `jobs.writer_hold_ms` is 2,000 ms, and every observed interval was far under it on this host with one writer. The page draws no further conclusion. It doesn't cover a journal at its 20,000-row default, concurrent services or a slower disk. The earlier draft's figures (median 23 to 33 ms) were start latency, with the database setup and the writer acquisition inside them, and are withdrawn.

## By spec

| Spec | Bead item | Result |
|---|---|---|
| 001 | 1 MiB, 64 levels, 100 issues, 10,000 entries, 200-character excerpts; 14-day settled retention | **Measured, no change.** The 1 MiB file bound is now the 4 MiB text-read cap and the 64-level bound is the fixed YAML depth (S23). `flow.max_issues` (100) and `flow.excerpt_max_chars` (200) are entries. Their checks took 0.00 to 0.03 ms on the synthetic inputs above. The activation list has no entry bound, and `flow.settled_retention_days` is retired (S23), so neither has a value. Full `load_flow` on a real flow isn't timed: its CEL host adapter is a stub (`bhn-fl87`). |
| 002 | CEL compile and evaluation limits; `cel-evaluation-cost` | **Not measured.** The bounds are fixed constants (table above). Compile and evaluation need spec 002's host adapter (`bhn-fl87`), which isn't on `main`. `cel-evaluation-cost` stays deferred and has no entry. |
| 003 | Storage work limits, fence hold times | **Constants recorded, not measured.** Spec 003 declares no entry (S18). Its bounds are the constants above. No fence exists on `main` beyond the path helper `job_fence`, so there is no hold time to measure. |
| 004 | Job limits, 8 MiB output, `writer_hold_ms` | **`writer_hold_ms` measured with one writer on a new journal, no change.** The 8 MiB result cap is a fixed constant (ADR-0026). `jobs.log_max_bytes` (16 MiB) and `jobs.max_running_jobs` (8) are entries. No run here fills one. |
| 005 | Record work limits behind `record.work_limit` | **Measured on the stand-in.** They are the fixed `WorkLimit` constants of `record/store.py` (table above). The scan only describes the small stand-in record. No key named `record.work_limit` exists. |
| 007 | 4 MiB, 10,000 rows, 64 levels, 1,000 aliases, 5,000 part folders, 10,000 files, 1 GiB; pending threshold (200 packets, 256 MiB) | **Partly measured.** The text, depth, alias and row bounds are fixed constants, scanned on the stand-in with production counting. The part-folder, matrix and BOM keys are retired with no constant. The file and byte bounds are spec 013's recheck constants (20,000 entries, 1 GiB), measured against `design/` in a Git tree, which the stand-in doesn't have. The pending threshold is the entries `evidence.job_threshold_packets` (200) and `evidence.job_threshold_bytes` (256 MiB), not measured: the stand-in's sealed versions are far under both. `record.quote_max_chars` (120) and `record.yaml_max_bytes` (1 MiB) are the other entries. |
| 008 | Result bound, part budget, session limits, 14-day and 1,000-row retention | **Not measured.** Spec 008's `bound` is a stub (`bhn-ozek`), and no envelope-handle store exists on `main`. |
| 009 | Doctor and setup resource caps | **Recorded, not measured.** They are fixed constants (S24), and the download and extraction bounds belong to code that isn't built (spec 015). |
| 010 | Build, lock-wait and download limits, warm-up pool, 16-key and 64-request queues | **Not measured.** The provider runtime isn't built (`bhn-348m`). Each of these and the host timers is an entry (bead `bhn-mol-psm3.7`, research R9), at R9's estimates. The stderr ring and tail are read at the values the host resolved. |
| 011 | Chain reserve and the 20,000-byte bound against real tool results | **Partly measured.** The argument depth bound and a size near the byte bound (11 bytes short) are measured above. The reserve and the result bound need spec 008's `bound` (`bhn-ozek`). `chain_run` gave 16 to 19 ms per call on a real record copy (`docs/phases/phase-2-tool-chain.md`). |

## What was measured, built but not measured, and not available

**Measured here**

- The flow loader's bound checks on synthetic input and on the three shipped flows.
- `parse_arguments` near the chain's byte bound (11 bytes short of 1,048,576) and at its depth bound.
- The instrumented `_Hold` interval, over 300 starts with one writer.
- The record scan of the stand-in, with production counting.

**Built, not measured** (the code is on `main`; this run did not exercise it)

- The 29 registry entries and their ceilings: no ceiling was measured, and no ceiling run exists for any entry, and no entry's default was run together with its ceiling (ADR-0024 decision 7). There is no spec 006 verdict.
- `jobs.journal_max_rows`, `jobs.log_max_bytes`, `jobs.max_running_jobs`, `jobs.writer_wait_ms`: no run fills one.
- Recheck stamp and verify and their bounds (20,000 entries, 64 MiB, 1 GiB, 30 s of Git, 100 changed inputs): needs a Git project with `design/`. The tool lists that set, and no copy was available.
- The assembly caps (5,000, 1,000, 2,000, 10,000) and the storage marker cap (4,097 bytes).
- The storage state checks (`busy_timeout_s`, `quick_check_s`, `quick_check_max_pages`) and the project lock wait.
- The doctor probe caps (`env/probe.py`: 5 s, 64 KiB).
- Real-record parsing against the YAML and CSV bounds: only the stand-in was scanned.

**Not available** (the code or input to measure doesn't exist yet)

- The impact payload cap (`IMPACT_MAX_ENTRIES`, 1,000): the payload isn't built.
- CEL compile and evaluation (`bhn-fl87`), full `load_flow`, spec 008's `bound` (`bhn-ozek`), the provider runtime (`bhn-348m`), setup download and extraction (spec 015), the pending threshold.
- A copy of the real test project (`BENCHHAND_TEST_PROJECT` is unset on w1).

## Deferred

- A run on a copy of the real test project, to replace the stand-in table. The owner runs the command above. T054 stays open for it and for the ceiling runs.
- Enforcing `server.max_in_flight_calls` and `server.max_waiting_calls`: `bhn-l4na2`.
- The CEL host adapter, for 002 and the full flow load of 001: `bhn-fl87`.
- Spec 008's `bound`, for 008 and 011's reserve: `bhn-ozek`.
- The provider runtime, for 010: `bhn-348m`.
- A lower cap for flow, policy and contribution files: the owner's call, from the finding above.
