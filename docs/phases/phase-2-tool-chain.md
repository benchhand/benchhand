# Phase 2: the tool chain run on a copy of a real record

Status: run for the owner's review gate (bead `bhn-kjc7`, spec 011, `specs/011-tool-contract-middleware/quickstart.md` scenarios 11 to 14). Written 2026-12-09 against `main` at `02532f9b5`; the final run used code commit `5b302f849`. The run used a copy of the test project's `hw/` record. The original was only read. This page gives counts, digests, times and bead ids, and no file name, value or line from the record (constitution X).

## Verdict

- **The built chain works on a real record copy.** `chain_run` ran a synthetic read tool and a synthetic write tool through the real six-step chain from the installed packages. All 405 envelopes validate against the envelope and provenance contracts. All 405 audit lines validate against `tool/audit` and its generated model.
- **The audit holds names, codes and digests only.** Each entry's tool, status, finding codes and arguments digest match what the run knows of its call. A random marker sat in every call's arguments and appears in no audit line, and neither does a sample of the long lines of the file the read tool read.
- **The read tool leaves the record byte-identical.** So does the write tool. The tree digest of the copy's `hw/` is the same before the run, after the read calls and after the write calls.
- **Each call gives the result it should.** The malformed call is an `error` with the finding `chain.validation.argument_invalid`. Every other call is `ok` with no finding, and every read's stamp names the one input it read, by path and digest.
- **The chain missed the plan's overhead estimate, and `bhn-gs4g4` fixed the cause and revised the goal.** The median was about 16 to 19 milliseconds per call, against an estimate of under 5 milliseconds. The chain now copies the arguments and input once per call, and the goal is 10 milliseconds ([ruling](#overhead-per-call)).
- **`just check` exits 0.**

## Commands and exit codes

| # | Command | Exit |
|---|---|---|
| 1 | `cp -R <test project>/hw <temp folder>/record/hw` | 0 |
| 2 | `PYTHONPATH=tools/chain_run uv run python -m chain_run --record-copy <temp folder>/record --out <temp folder>/out` | 0 |
| 3 | `uv run pytest tests/test_chain_run.py` | 0 (8 passed) |
| 4 | `just check` (nohup, load average over 5 minutes under 60) | 0 |
| 5 | `uvx slopvac lint docs/phases/phase-2-tool-chain.md` | 0, 0 errors |

Commands 2 to 4 ran on code commit `5b302f849`, after merging `main`. Only this page changed after it.

The tool needs `PYTHONPATH=tools/chain_run`, as the other `tools/` packages need theirs. It isn't installed or packaged.

## What the run did

The copy held 8,294 files. Its tree sha256 was `875c84b3dabefbdad78b167cb8cdb9d32ed3685b57821e0eedc89ea68f46248e` before the run, after the read calls and after the write calls.

- **The chain:** `benchhand_core.middleware.Chain` with the six real steps, the default slots (the refusing stage check, no cache, no telemetry) and the real input and output schemas of the `jobs` contracts. Both synthetic tools have stage-gate class `none`, so the policy step passes them.
- **The read tool** opens the first regular file directly under `hw/` through `open_input`, so the provenance step hashes it. The **write tool** returns a result and touches nothing.
- **Calls:** one valid read, one malformed read (an `arguments` value that isn't an object, which gives an `error` envelope with a named finding), one write, and 201 read and 201 write calls with arguments of 9,975 bytes. That is 405 calls, 405 envelopes and 405 audit lines.
- **Where the output went:** envelopes and a copy of the audit lines went to a temp folder. The chain wrote its own audit under `.benchhand/logs/audit/` in the record copy, outside `hw/`.
- **A copy that already holds an audit is refused.** A second run on the same copy would mix lines from two runs.
- **An `--out` folder inside the record copy, or one that already holds files, is refused.** The output must not change the tree the run hashes.
- **The tree digest** hashes every file, and every link to a file or a folder by its target text, without following it. A folder it can't read stops the run.

## Checks and results

| Check | Result |
|---|---|
| Every envelope validates against `envelope` and its stamp against `tool/provenance` and its generated model | 405 of 405 pass |
| Every audit line validates against `tool/audit` and its generated model | 405 of 405 pass |
| One audit line per call, with the call's own stamp | pass |
| No argument value in the audit: a random marker sent in every call's arguments | not found in any line |
| Each entry's tool, status, finding codes and arguments digest equal its call's | 405 of 405 pass |
| No record content in the audit, a sample: the first 200 long lines of the file the read tool read, as they stand and as JSON escapes them | none found |
| Each call's status and finding codes, and each read's stamped input by path and digest | 405 of 405 as expected |
| The record's tree digest, after the read calls and after the write calls | equal to the digest before |
| The malformed call | `error` with `chain.validation.argument_invalid`, and its own audit line |

Audit lines hold digests, codes, the tool name, the status and the duration. The stamp of a read call also names its input by a relative path and a digest. That is the contract, and this page doesn't repeat the path.

## Overhead per call

The overhead of a call is its time less the tool body's time. It includes the audit append. Each tool ran 200 timed calls with 9,975-byte arguments, after one untimed call that creates the audit folder. Runs 1 to 3 ran with other lanes on the host, at a load average of 20 to 30; run 4 ran at about 12 to 24.

| Run | Read median (milliseconds) | Read p95 | Write median | Write p95 |
|---|---|---|---|---|
| 1 | 19.29 | 28.96 | 18.66 | 24.13 |
| 2 (on a copy that held an earlier audit, so its envelope checks didn't count) | 16.93 | 19.37 | 19.23 | 25.44 |
| 3 | 19.43 | 25.64 | 19.00 | 25.48 |
| 4 (the final code, the run that exits 0) | 16.27 | 17.36 | 15.86 | 16.77 |

Budgets checked:

- **Under 5 milliseconds per call for arguments under 10 KB, input hashing excluded** (plan, Performance Goals): **not met**. The write tool reports no input, so its figures are the goal's basis. The read tool adds the hashing of one small file and measures the same. The plan calls this goal an estimate, and the acceptance test and `chain_run` report it and don't fail on it.
- **Follow-up `bhn-gs4g4` (the chain's per-step copy):** profiling in `bhn-56to` put about 59% of the 16 milliseconds in the deep copy the chain took before each step, 16 copies per call. The chain now deep copies the validated arguments and input once per call (`_Held` in `chain.py`). A failing step's in-place change to them is undone from that copy, and a step that replaces them gets a new copy of that field. FR-067's rule that no step changes them after validation is enforced, not trusted (review r1 of #728): after each inbound step that passed, the chain compares the live arguments and input with the copy by `==`, and a change made in place undoes the step's changes and ends the call with the error `chain.arguments_changed`, naming the step, before the body runs. After the body and after each outbound or commit step, a change is undone, so the stamp, the audit and the cache credit the validated value, never the body's or a step's own edit. The descriptor, envelope, report and added findings are still copied per step; they are small.

| Run of the former `test_the_chains_overhead_per_call_is_reported`, which timed the calls; `chain_run` alone does now (9,986-byte arguments, 200 calls, load average about 28) | Median (milliseconds) | p95 |
|---|---|---|
| Before, 3 runs | 32.07 to 32.11 | 32.51 to 32.73 |
| After, 3 runs | 14.65 to 14.69 | 15.01 to 15.14 |
| The parent commit `f5871517`, rerun on the host of the next row, 3 runs | 14.56 to 14.63 | 14.76 to 14.90 |
| After the `==` checks (fix of review r1), 3 runs, median of the medians 15.34 | 15.19 to 15.36 | 15.42 to 15.66 |

The `==` checks cost about 0.8 milliseconds a call on this host: about 0.25 for the inbound checks and the one after the body, and about 0.5 for the checks after each outbound and commit step. At 15.34 milliseconds the chain is over the revised 10 millisecond estimate on this host too; the figure is reported and the goal is not moved. The host was about twice as slow as the one of `bhn-56to` (its before figure is 32 against 16), so the same change is worth about 7 milliseconds there. The goal of 5 milliseconds is **not met**.

- **Ruling (recorded by `bhn-gs4g4`, to be confirmed by the owner): the goal is revised from under 5 to under 10 milliseconds per call** for arguments under 10 KB, input hashing excluded. It stays an estimate that the test and `chain_run` report and never fail on. The remainder is mostly outside the chain's copies: three RFC 8785 serialisations of the arguments in pure Python (the model build in validation, and the arguments digest in audit and in provenance, about 4 of the 14.7 milliseconds), the cache step's deep copy of the call for its lookup, and the audit write. Cutting those needs another library or a changed cache contract, which this bead leaves out.
- **Arguments over 1 MiB or 64 levels** (FR-069) and the audit rotation at 8 MiB or the UTC day (FR-071): checked by the tests in `just check` (quickstart scenarios 12 and 13). `chain_run` doesn't exercise them.

## The audit is best effort

The audit is local history written by the chain, and it is best effort (FR-068). It is not tamper-evident. Nothing signs, chains or protects its lines, so anyone who can write the folder can edit or remove them. A failed or partial append adds the finding `chain.audit.not_written` to the call and doesn't stop the call. The audit decides nothing: no step reads it to allow or refuse a call. ADR-0026 sets that threat model.

## Open stubs of spec 011

`git grep -n 'STUB(' packages/benchhand-core/src/benchhand_core/middleware` finds six beads, all open:

| Bead | What the stub leaves | Where |
|---|---|---|
| `bhn-ibwg` | Spec 001's flow stage check replaces the refusing `StageCheckUnavailable` default, so a seal, freeze or release tool can run. | `policy.py` |
| `bhn-ozek` | Spec 008's `bound()` replaces the cut call site's stand-in. | `bounding.py` |
| `bhn-3ncn` | The audit's retention and rotation settings come from spec 009's table in `benchhand.toml`. They are fixed defaults now. | `chain.py` |
| `bhn-funs` | Spec 010's residency work gives the provenance step its provider host and per-call provider report. The Phase 2 provider list is empty. | `chain.py`, `provenance.py` |
| `bhn-6t0` | The failure path takes `warm` from a host report once a tool body runs a provider. | `failures.py` |
| `bhn-mol-fvtx.5` | The MCP edge resolves `BENCHHAND_STATE_DIR` into `CallContext.state_dir`. Until then a no-project MCP call writes under the platform user state folder. | `logs_zone.py`, `step.py` |

## Not covered

- The run uses synthetic tools and the default slots. A real tool, a cache, telemetry and the flow stage check come with their own beads.
- A job started through the chain (a sync-or-job tool) isn't in this run. `test_chain_acceptance.py` covers it.
- The run reads one small file of the record. It doesn't read the record through its loader, so it says nothing about the record's contents.
