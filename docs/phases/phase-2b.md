# Phase 2b: tool chain, result envelope and jobs, release candidate 3

Status: Awaiting the owner's acceptance of the spec 004 gate. Written 2026-12-09 against `main` at `b3c1d5ad` (the spec 004 gate run, #310). The spec 011 gate is accepted; the spec 004 gate (`bhn-f2xh`) is open for the owner's review.

Verdict: the tool chain of spec 011, the result envelope of spec 008 and the Phase 2 jobs of spec 004 are on `main`, and `rc3` proves the part of them that the installed wheels expose. The registered `jobs.*` tools, the flow stage check and the seal service are not built. Both gate runs used a copy of `benchhand-test-project`. Their results are in the two gate documents under [Owner verification](#owner-verification).

## What was built

All of it is merged on `main` at `b3c1d5ad`. Much of the chain, the envelope contract and the first job service landed before `rc/v0.3.0-rc.2` (`b97bd49a`), but rc.2's acceptance covered only the record core. rc.3 is the first candidate whose gate covers these specs. Each item names the commit's bead and pull request where the commit has them; the earliest commits have neither.

**Spec 011, tool contract and middleware**

Before rc.2:

- The descriptor checks, canonical JSON and sha256 digests, and the chain core with failure isolation, the runtime registry and dispatch (011 B2).
- The containment of reported files (011 B3), plain root containment after security cut S14 (#241).
- The policy slot and the `StageCheck` protocol (011 B4), and the cache and telemetry slots as typed pass-throughs.
- The validation step, which checks the arguments in and the envelope out, and the output allowlists (011 B3).
- The provenance step, which stamps every result (`bhn-r4e5`).
- The audit step, which writes one JSON line per call (FR-068).
- The command-line edge, built once in `main()`, and `BENCHHAND_STATE_DIR` resolved into `CallContext.state_dir`.
- `tool/provenance` 0.1.0 and the generated `registry.json`.

Since rc.2:

- The plain daily audit, with rotation and retention (security cut S15, #251). `tool/audit` and `tool/provenance` are at 0.2.0.
- The chain derives order and guidance again from the final findings (`bhn-f1ap`, #283).
- The chain's `ResultFinaliser` for finished jobs (`bhn-zjg6`, #288). Each job start carries its call's finaliser, and `KeepOutput` is removed (`bhn-3rzy`, #309).
- Findings are ordered through spec 008's builder, and guidance is refreshed on the command line only (`bhn-lplr`, #303).
- The admin refusal names the provider admin command, carried by `ToolDescriptor.cli_command` (`bhn-mol-rk7c.11`, #273).
- The final-chain acceptance test through the real steps (`bhn-56to`, #301).
- The spec 011 review-gate run, `chain_run`, on a copy of a real record (`bhn-kjc7`, #305).

**Spec 008, the result envelope**

- Before rc.2: `envelope/envelope` 0.2.0 and `common/finding` 1.1.0, `order_findings`, `first_actionable_finding` and `weakest` (008 B2), and the finding helpers for argument errors and column positions (`bhn-nbb5`).
- The result envelope builder in core (`bhn-9l9`, #183). `envelope/envelope` is at 0.4.0.
- Measurement findings name their part, value with unit and limit (`bhn-yft`, #275), and carry the measured value and the limit (`bhn-h84y`, #278).
- Read errors name their line, and part findings name the parts, file and line (`bhn-hzwe`, `bhn-9mh`, #280).
- `common/finding` 1.3.0 allows a line and a column beside `host_path` (`bhn-bpvi`, #276).
- The 008 and 011 low review findings (`bhn-rfso.1`, #296).

**Spec 004, jobs (Phase 2)**

- Before rc.2: the job service with run records, the supervisor that holds a job's process group, `jobs/job` 2.0.0, which bounds every handle field (004 B1), and `JobJournal` over a stand-in state database.
- Contracts: `jobs/tools` 0.1.0 with the four `jobs.*` descriptors (`bhn-1i5p`, #261). `jobs/job` is at 4.0.0.
- The job journal in the state database (`bhn-5qa`, #279), opened through spec 003's state database (`bhn-3hdo`, #290), with the jobs table registered by the journal (`bhn-fz5a`, #292).
- The `ResultFinaliser` protocol and `FinishedJob` (`bhn-dpom`, #285). A job is finalised at reap and its result kept with a digest (`bhn-mol-zg6.3`, #293).
- Checkpoints over a stand-in store (`bhn-kzf4`, #286).
- A start is committed and confirmed before the spawn, with the journal fallback and pruning (`bhn-10c0`, #287).
- The `JobWork` protocol (`bhn-16jl`, #289) and a pipes mode for `SupervisedProcess` (`bhn-vkwi`, #295).
- Interrupted jobs are judged at the start and when asked, with the re-run call (`bhn-f2f5`, #294).
- The `JobKinds` registry and the own-tool kind refusal (`bhn-hnix`, #297).
- `staging_state()` and the removal of stale staging folders at the start (`bhn-mol-zg6.1`, #298).
- Idempotency keys: key conflicts, the journal-off refusal and claim-holder judging (`bhn-55v`, #299).
- `StartReport` carries the state database's reset findings (`bhn-egh9t`, #300).
- `start_job`, `job_status` and `cancel_job` as typed outcomes (`bhn-rgjg`, #304), and `job_result`, which serves the kept result by its fixed path (`bhn-mol-zg6.4`, #307).
- Limits:
  - a job log capped at its bound with one truncation line (`bhn-mol-zg6.9`, `bhn-mol-zg6.10`, #274);
  - `jobs.too_many_running` past `max_running_jobs` (`bhn-bfou`, #306);
  - a failed job when its output is over the result cap, and pruning after each final write (`bhn-mol-zg6.6`, #308).
- Docs: the journal, key, digest and staging rules in `docs/contract/jobs.md` (`bhn-sehm`, #260), and the `jobs.*` catalogue entries (`bhn-hinx`, #264).
- The spec 004 review-gate run, `jobs_smoke`, on a copy of a real record (`bhn-f2xh`, #310).

**Other work in the same range**

- Guide content: the tools notes and the open-project guide (#268), the analysis to release guides (#272), and the layout, parts, detail and bom guides (#277).
- The guide service: a stage's steps, tools and gates (#281), unit narrowing (#282) and the payload schema test (#284). Its contracts are `flow/guide` 0.1.0 (#265, #267) and `flow/gate-state` 0.1.0 (#266).
- Contract tooling: the drift gate fails a change without the right version bump (#262). A removed evaluating keyword under `unevaluated*` is reported as breaking (#259). A cyclic Python value is refused with the i-json rule (#271).
- `assess()` refuses a source name that isn't strict UTF-8 instead of crashing (#269).
- Release tooling: the edit of the release notes keeps the tag (#247). The owner inserted rc.4 for the record core work carried over from rc.2, so the candidates now run to rc.9 (#291).

**Security cut, landed since rc.2**

[ADR-0026](../adr/0026-threat-model.md) sets the threat model. These slices merged after `b97bd49a`:

| Slice | Pull request | What it did |
|---|---|---|
| S16 | #243 | Evidence read once, an anchor on frozen records only, and bounded git observation |
| S8 | #245 | The main line read through git, git optional, and `max_git_file_bytes` retired |
| S22 | #248 | The assembly occurrence, subassembly, step and retained-id limits retired |
| S21 | #249 | The setup plan digest over the resolved root path |
| S11 | #250 | Record journal `/2` with after-states, a rename commit point and conflict-safe recovery |
| S15 | #251 | A plain daily audit with rotation and retention |
| S20 | #252 | Provider trust removed: a pinned manifest loads as its path |
| S25 | #253 | CEL limits as fixed constants, with `cel/settings` 0.3.0 |
| S24 | #255 | Doctor and setup limits as fixed constants, with `config/benchhand` 0.12.0 |
| S19 | #256 | Findings quote capped scalars only, and `record.url_credentials` removed |
| S12 | #257 | The legacy flow-state settler, not wired in |
| S13 | #263 | The flow write as one record transaction, with the legacy settler wired in |
| S23 | #270 | Flow limits as fixed constants, with `config/benchhand` 0.13.0 |

S18 (`bhn-5wqf.18`, delete `storage/paths.py` and `storage/limits.py`) and S26 (`bhn-5wqf.26`, delete the legacy settler) are open, so rc.3 ships the cut as far as #270.

Superseded by security cut S26 (bead bhn-5wqf.26): the legacy settler rows S12 and S13 above describe is deleted from `main`. Only the `rc/v0.3.0-rc.3` tag carries it; S12 and S13 landed after rc.2, so rc.2 has no settler. A record with legacy `.benchhand/flow/commits/` state, or one whose settle was interrupted, must complete a successful flow write or read under rc.3 before you upgrade past it ([upgrade notes](../release/upgrade-notes.md)).

## What was left out and why

- **The registered `jobs.*` tools.** Phase 3 registers `jobs.status`, `jobs.result` and `jobs.cancel`, and Phase 4 registers `jobs.start`. Both gate runs and `rc3` use a synthetic tool that stands in for `jobs.start`.
- **A tool call from the command line or MCP.** No shipped command makes a tool call. The wheels expose the chain and the jobs only as Python calls.
- **The flow stage check.** The policy step keeps the refusing `StageCheckUnavailable` default (`bhn-ibwg`), so a seal, freeze or release tool can't run.
- **The rest of the security cut.** S18 and S26 are open.
- **The seal and object store.** Still open, as in rc.2.

## Open items

Open stubs of spec 011, from [the tool chain gate](phase-2-tool-chain.md#open-stubs-of-spec-011):

- `bhn-ibwg`: spec 001's flow stage check.
- `bhn-ozek`: spec 008's `bound()` at the cut call site.
- `bhn-3ncn`: the audit's retention and rotation settings from spec 009.
- `bhn-funs`: the provenance step's provider host and provider report.
- `bhn-6t0`: `warm` from a host report on the failure path.
- `bhn-mol-fvtx.5`: the MCP edge resolves `BENCHHAND_STATE_DIR`.
- `bhn-gs4g4`: done. The chain copies the arguments and input once per call, and the plan's overhead goal is revised to 10 milliseconds ([ruling](phase-2-tool-chain.md#overhead-per-call)).

Open stubs and beads of spec 004, from [the jobs gate](phase-2-jobs.md#open-stubs-and-open-beads-of-spec-004):

- `bhn-07n7`: the fact cache's `facts` store replaces `MemoryCheckpointStore` in Phase 4.
- `bhn-mol-zg6.7`: the Phase 4 review gate.

Accepted gaps, from [the jobs gate](phase-2-jobs.md#accepted-gaps-recorded-on-the-beads). Each is a double fault or needs deliberate interference:

- A transient write error on the kept result after the finaliser returns discards the bytes (`bhn-mol-zg6.8`).
- A failed first sync of the parent folder of `logs/jobs` is skipped on a later start (`bhn-mol-zg6.8`).
- An externally suspended anchor makes the start wait unbounded (`bhn-mol-zg6.8`).
- Two double faults around a refused journal write at launch (`bhn-rgjg`).

Other open beads that rc.3's cut bead depends on:

- `bhn-f2xh`: the spec 004 gate, open for the owner's review.
- `bhn-rfso.1`: the 008 low review findings. #296 fixed them, and the bead is still open.

## How it was verified

The `rc3` acceptance (`tests/test_acceptance_rc3.py`, run by `pytest -m rc3`) installs every workspace wheel into a fresh venv. It runs its scripts there on a copy of the reference lamp-arm `hw/` record. Each script asserts that the installed `benchhand_core` is not the checkout's.

1. **A tool call through the chain.** A synthetic read tool, bound in a `Chain` of the six real steps, reads `hw/product.yaml` through the call's report. The envelope passes the `envelope` contract, with status `ok` and no finding, and its stamp passes `tool/provenance` and names that file by path and sha256. The call writes exactly one audit line under `.benchhand/logs/audit/`. It passes `tool/audit`, has the call's id, tool, status and stamp, and doesn't repeat an argument value.
2. **A job that survives a SIGKILL of its service.** A job service process starts a short job and a long one through a synthetic `sync_or_job` tool. The tool's body passes the call's own finaliser to `start_job`. Once the short job succeeded and the long one runs, the test kills that process with SIGKILL, and the return code is -9. A new `JobService` in a new process reports the journal available and the long job, and only it, as interrupted. `job_status` answers `interrupted` with the re-run call: the tool and the arguments that started the job. `job_result` refuses it with `jobs.not_finalised`.
3. **A short job's kept result is served.** The same new service answers the short job `succeeded` with exit code 0, and `job_result` serves its kept result. That is an envelope that passes the `envelope` contract, with status `ok` and the job's payload.

The test uses these public names of the wheels:

- `Chain`, `BoundTool`, `CallContext`, `Surface` and `ToolSchemas` from `benchhand_core.middleware`.
- `ResultParts` and `build` from `benchhand_core.envelope`.
- `JobService`, `JobStart`, `JobSpec`, `Started`, `Answered`, `Delivered`, `start_job`, `job_status` and `job_result` from `benchhand_core.jobs`.
- `schema_at`, `Envelope`, `ProvenanceStamp` and `AuditEntry` from `benchhand_contracts`.
- The generated descriptor, registry, envelope and job models under `benchhand_contracts.models`.

It also reads `AUDIT_PATH` from `benchhand_core.middleware.audit` to find the audit folder. The package doesn't re-export that name.

The test doesn't cover the registered `jobs.*` tools, which don't exist yet, cancelling a job, replaying a key or hitting a limit. The tests in `just check` cover those.

Results (2026-12-09, on the branch that holds this file):

- `uv run --locked pytest -m rc3 -p no:cacheprovider tests/test_acceptance_rc3.py`: 3 passed.
- `just check`: recorded in the pull request.

Not verified here: the rc.3 wheels from the release workflow. No rc.3 tag exists, so `BENCHHAND_RC_DIST` was unset and the test built the wheels from the checkout.

### Owner verification

The owner's review gates for rc.3 are the two runs on a copy of `benchhand-test-project`:

- [The tool chain run on a copy of a real record](phase-2-tool-chain.md) (spec 011, `bhn-kjc7`): accepted.
- [The job service killed and restarted on a copy of a real record](phase-2-jobs.md) (spec 004, `bhn-f2xh`): awaiting the owner's acceptance.

Each document lists its commands, exit codes and results. Both runs used the checkout's workspace packages through `uv run`, not the rc.3 wheels. The sign-off of rc.3 then follows [Sign off a candidate](../release/candidates.md#sign-off-a-candidate), with `rc/v0.3.0-rc.3` and `0.3.0rc3` in place of rc.1's names, and it records each command and its output here.
