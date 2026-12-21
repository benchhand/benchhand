<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Phase 3: version.parts and version.seal through the chain on a record copy

Status: run for the owner's review gate (bead `bhn-mol-9jv.5`, spec 003 Phase 3, task-review T5). Written 2026-12-21 against `main` at `a74191578`, which holds the `version.seal` and `version.parts` tool bodies (PR #840). The run used a copy of the public lamp-arm fixture. The fixture's source folder was only read. This page gives commands, exit codes, statuses, finding codes and counts, and no value or line from the record (constitution X). `just check` isn't run on the shared host; the pull request's CI runs it. The phase stops here for the owner's approval.

## Verdict

- **The smoke command runs and exits 0 with `--through-chain`. All 13 steps give the expected outcome.** `version.parts` and `version.seal` go through spec 011's shipped registry, wiring and chain, in-process, with no MCP transport: three calls of `version.parts`, three of `version.seal`, and the seal job's kept result. The run checks every wire envelope against the tool's bundled output schema. All 7 envelopes validate: 0 violations.
- **The seal answers in the call and as a job.** With no key and no job service, the seal answers `ok` in the call and seals `v1`. With an `idempotency_key` and a real job service, it answers `pending`, and the job of kind `version/seal` ends with an `ok` result that seals `v2`. The audit log holds one pending entry and one completion entry for the job, so the chain finalised the result once (spec 011 FR-062).
- **`version.parts` leaves the record folder byte-identical.** The digest of `design/` and `.benchhand/sealed/` is the same before and after each read, for `v1` and `v2`. Each lists 11 parts.
- **The stage check is still a stub, so no shipped path seals.** Spec 001's stage check isn't built (`STUB(bhn-ibwg)`). The chain's default stage check refuses every seal with `chain.policy.stage_unknown`. The run shows that refusal first, with nothing sealed. Then it runs both seals under `AllowStageCheck`, a labelled stand-in that allows every stage, as `ShippedFlowStandIn` does in the tool tests. The run says so on each step it applies to. The seal's own stage rules are not shown by this run. See [Findings](#findings), item 1.
- **The staged build is not a kernel's.** Phase 3 has no kernel provider. The staged-build writer writes one text output and one generated binary for each part folder of the record, and lists each as that part's output. The two staged check results are made up by the run, and are not required-check packets. See [Findings](#findings), item 2.
- **The source folder is byte-identical after the run.** Its digest is `43691f4e7207cbce` before and after, and the record copy's digest is the same value both times.

## Commands and exit codes

`$D` is a folder from `mktemp -d` under the lane's scratch folder. `TMPDIR` is a scratch folder too, so the tool's own work folder lies there and not in `/tmp`.

| # | Command | Exit |
|---|---|---|
| 1 | `cp -R reference/examples/lamp-arm "$D/record"` | 0 |
| 2 | digest of the source folder and of `$D/record`: `find . -type f -print0 \| sort -z \| xargs -0 sha256sum \| sha256sum`, before and after command 3 | 0; `43691f4e7207cbce` for each, before and after |
| 3 | `PYTHONPATH=tools/storage_run uv run python -m storage_run --record-copy "$D/record" --through-chain` | 0: `all 13 steps gave the expected outcome` |
| 4 | the same command without `PYTHONPATH` | 1: `No module named storage_run` |
| 5 | the same command without `--through-chain` | 1: stops at `setup` with `record.missing`, as the record sits under `hw/` |
| 6 | `uv run pytest tests/test_storage_run_chain.py tests/test_storage_run.py -n 4` | 0 (34 passed) |
| 7 | `uvx slopvac@2.18.1 lint` on this page and on `phase-2-record-validation.md` | 0, 0 errors |
| 8 | `mise x -- just hooks`, `just eval-inventory --check` | 0 each |

The brief's smoke command names no `PYTHONPATH`. The tool isn't installed or packaged, so it needs `PYTHONPATH=tools/storage_run`, as `chain_run` does (command 4). The brief's folder layout puts the fixture's `hw/` under `$D/record`. With `--through-chain`, a project folder that holds `hw/` and no `product.yaml` is read as that prototype record, and is converted (`resolve_record` in `cli.py`). Without the flag the tool keeps its Phase 2 behaviour, which reads `--record-copy` as the record itself (command 5).

## The tool

`--through-chain` runs the standard `copy` or `convert`, `repository` and `setup` steps, then these steps instead of the rest of the Phase 2 run. Each call builds the chain with `build_chain` over the shipped wiring, and runs as a call of the MCP surface.

| Step | What it does | Expected |
|---|---|---|
| `parts-unsealed` | `version.parts` on a project with no sealed version | `error`, `version.not_sealed`, valid, no change on disk |
| `build`, `result-1`, `result-2` | the staged-build writer writes a build with one binary for each part folder, and two staged check results | as in Phase 2 |
| `seal-shipped` | `version.seal` with the shipped stage check | `refused`, `chain.policy.stage_unknown`, valid, nothing sealed |
| `seal-call` | `version.seal` with no key and no job service, under `AllowStageCheck` | `ok`, no job, `v1`, build digest of the staged build, 2 carried |
| `parts-v1` | `version.parts` for `v1` | `ok`, `v1`, record and sealed folders byte-identical |
| `build-2` | a second staged build, job id `storage-run-2` | a build digest |
| `seal-job` | `version.seal` with an `idempotency_key` and a real `JobService`, under `AllowStageCheck`; waits for the job and reads its kept result | `pending`, job kind `version/seal`, then an `ok` result that validates, `v2`, one completion entry in the audit log |
| `parts-v2` | `version.parts` for `v2` | as `parts-v1` |

`tests/test_storage_run_chain.py` runs the flag on a small synthetic record. It asserts each call's tool, status and finding codes, that every envelope validates, that the seal in the call has no job and the job's result has its own, that the parts calls leave the folders as they were, that a refusing stage check stops the run at `seal-call`, and that the CLI prints each call and exits 0. It also checks `resolve_record`.

## Envelopes

The rows are the calls of command 3, in order. Each envelope validated against the bundled output schema of its tool (`tools/<tool>.output.schema.json`).

| Step | Tool | Status | Verdict | Finding codes | Notes |
|---|---|---|---|---|---|
| `parts-unsealed` | `version.parts` | `error` | none | `version.not_sealed` | no payload |
| `seal-shipped` | `version.seal` | `refused` | none | `chain.policy.stage_unknown` | next action `flow.guide`; nothing sealed |
| `seal-call` | `version.seal` | `ok` | none | none | `v1`; 2 carried, 0 not carried; 1 staged build removed |
| `parts-v1` | `version.parts` | `ok` | none | none | `v1`; 11 parts |
| `seal-job` start | `version.seal` | `pending` | none | none | a job handle of kind `version/seal`, keyed |
| `seal-job` result | `version.seal` | `ok` | none | none | `v2`; 0 carried, as the second build staged no result |
| `parts-v2` | `version.parts` | `ok` | none | none | `v2`; 11 parts |

The audit log under `.benchhand/logs/audit/` holds 7 entries for these calls: one for each of the 6 calls, and a second for the seal job, with the job id of its pending entry. The call timings were 0.007 s for the refused seal, 0.26 s for the seal in the call, 0.03 s for the job start and 0.03 to 0.05 s for each parts call. The job took 0.43 s from start to kept result. The seal estimate is far under spec 003's 30 s threshold, so only the key put the second seal into a job.

Both versions list the same 11 parts and 53 files. `v1` carries the two staged results and `v2` carries none.

## Findings

1. **P2. No shipped path seals a version through the chain.** `StageCheckUnavailable` is the chain's default stage check (`middleware/policy.py:65`, `STUB(bhn-ibwg)`), and it refuses every tool of class `seal`. `benchhand debug call version.seal '{}'` on the sealed copy exits 1 with the `chain.policy.stage_unknown` refusal, so the debug surface offers the tool and the policy step stops it. Spec 003 FR-053 gives the stage rules to spec 001 through the chain's policy step, so this is the expected state until `bhn-ibwg` lands. The gate's seals use the labelled stand-in, and that shows how the body, the job and the finaliser behave. It shows nothing about the stage rules.
2. **P3. The staged results are not evidence packets.** The run's two staged check results are made up (`result.json` holds a subject and a status). `v1` carries them, and `evidence.assess` of `v1` reports `packet.invalid` for each, with `evidence.digest_unavailable`. The evidence tools are right to refuse them. `v2`, which carries none, assesses without a finding. The spec 007 gate section ([G1 rerun 2026-12-21](phase-2-record-validation.md#g1-rerun-2026-12-21)) gives the outcomes. A later phase of the run could stage real required-check packets.
3. **P3. Stale stub markers.** `STUB(bhn-3ca0.1)` still marks four `_not_built` job tools in `tools/wiring.py` and the job port of `cli/edge.py:228`, but the bead is closed. `tools/wiring.py:77` names `STUB(bhn-90es)` for the placeholder marker, and that bead is closed too, with `version.parts` built. Neither marker is a defect in the version tools. The owner may want the markers moved to open beads, or removed.
4. **P3. `version.not_sealed` is an `error`, not a `refused` envelope.** Spec 003 FR-052 allows both: `refused` with a reason and a next action, or `error` with named findings. The tool gives `refused` for a label collision and `error` for a missing version, so a caller must read both statuses. Spec 011's mapping isn't changed by this.
5. **P3. The parts of a lamp-arm seal come from the run, not a kernel.** The 11 parts and their outputs are the staged-build writer's: one placeholder binary for each part folder of the record. The sealed bytes say nothing about a real build.
6. **P3. The setup rewrites `design/product.yaml`.** After the `setup` step, `git status` in the project shows that file as modified (283 changed lines, 210 added and 73 removed), before any tool call. That is the Phase 2 setup recording its storage choices, not the version tools. Every call after it leaves `design/` byte-identical.
7. **P3. The tests of the flag take about 1.5 to 2 s each for the whole run, as the Phase 2 tests of the tool do.** Under the owner's test budget of 2026-12-21 that is over the line for a PR run. They share one run through a module-scoped fixture, and the CLI test and the refusing stage-check test each start another.

The real test project's record is not on this host (it lives on the owner's machine), so only the lamp-arm fixture was run. That is the run the brief's smoke command names.

## Open stub beads

The beads below are open and touch the version tools or this run. Each was read with `bd show`.

| Bead | Where | What it means for the gate |
|---|---|---|
| `bhn-ibwg` | `middleware/policy.py:65` | Spec 001's stage check replaces `StageCheckUnavailable`. Until then no shipped call seals (finding 1). |
| `bhn-mol-rk7c.2` | `cli/debug.py:23` | `debug call` can't wait for a job's final result, so a seal job would print `pending` there. |
| `bhn-t5xe` | `storage/collection.py:243` | Borrowed-part roots for garbage collection come from part sourcing. It blocks the Phase 4 gate, `bhn-mol-9jv.6`. |
| `bhn-ktmb` | `tools/wiring.py`, `model.*` | The build kernel interface. Until it lands no kernel builds a version, so the staged-build writer stands in. |

The closed beads with markers left in the code are in finding 3. `git grep 'STUB(bhn-'` over `packages`, `tools` and `tests` gives 124 lines across 55 beads, most of them other specs'.

## Checklist

- [x] The smoke command ran on a lamp-arm copy with `--through-chain` and exited 0.
- [x] The `version.parts` and `version.seal` envelopes validate against their bundled output schemas.
- [x] The seal's job result is finalised once: one pending and one completion entry.
- [x] The read tool leaves the record folder byte-identical.
- [x] The source folder is byte-identical after the run.
- [ ] A seal passes the shipped stage check: shown only under a stand-in, because `bhn-ibwg` is open (finding 1).
- [ ] `just check` exits 0: the pull request's CI decides, as the shared host doesn't run it.
- [x] This page holds no record content and no `/Users/` path.
