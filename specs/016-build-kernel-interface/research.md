<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Research: Build kernel interface

Each entry states the decision, the reason and the alternatives. "Untested" marks a claim that no spike has checked yet. The task that builds it checks it first.

## R1. Where the provider code lives, and how the kernels stay apart

- **Decision.** One distribution, `benchhand-kernel`, under `providers/kernel/`, as a uv workspace member. Its `pyproject.toml` names no kernel. Each of its two manifests, `kernel-cadquery` and `kernel-build123d`, names a hash-pinned lock that adds the kernel and its pins (spec 010 FR-030). The workspace environment holds no kernel, so the two OCP versions stay in separate resolutions.
- **Why.** The lead ruled on 2026-12-03, for spec 015, that `providers/*` become workspace members, laid out like the providers that spec 010 and this spec add. Most of the provider code is the same for both kernels: the pool, the header parser, the guard, the STEP header, the 3MF writer, the mesh checks and the hook wiring. Only the adapters differ.
- **Alternatives.** Two distributions, which copy the shared code or need a third package. A workspace member that depends on a kernel, which can't resolve, because CadQuery pins OCP 7.9 and build123d OCP 8.0.
- **Distribution.** The PyPI package `benchhand-kernel`, MPL-2.0, published at every release by list item 42's release workflow (owner decision D1, 2026-12-03; spec FR-063). Each manifest pins it with `==<version>`. The first publish of the name is an owner action.

## R2. The kernel hook contracts

- **Decision.** Each of the three hook params becomes a model that extends `HookParamsBase` with a closed `input`. Each result extends `HookResultBase` with a closed `output`. `kernel/inspect` carries an `operation` discriminator: `measure`, `section`, `mass_props`, `interference`, `inspect`, `step_query` or `diff`. Diff is one of the operations, as clarify Q3 decided (spec A-1).
- **Why.** Narrowing an open `input` is a minor change before the first release, and spec 010 did the same for `cli/run` (spec 010 plan, the `1.2.0` note). One hook per verb keeps the manifest's hook list as the plan has it (plan §6).
- **Alternatives.** A hook per inspect operation. That grows the hook list and every manifest for no gain in isolation.

## R3. Where the per-part build facts go

- **Decision.** A new record, `PartBuildRecord`, one per part, written into the staged build as `parts/<PN>.build.json`. It is an ordinary output, listed in `build.json`'s `outputs` with its sha256. It holds:
  - the kernel and its version, and the part key;
  - each output with its whole-file sha256, and for a STEP file its data-section sha256;
  - the metrics and the read-back results;
  - the values of the SDK's report hook.
- **Why.** Spec 003 owns `build.json` and the bundle manifest, and their fields are enough to seal and verify. Keeping the kernel facts in a file of this spec's own means no change to spec 003's contracts, and the seal carries the file like any output.
- **Alternatives.** New fields on `version_part` in `record/bundle-manifest.tsp`. That would make spec 003's seal contract carry kernel facts that it never reads.

## R4. The part key

- **Decision.** `benchhand_core.kernel.keys` computes the key on the host with `benchhand_core.record.evidence.fingerprints.digest`. The key covers the part number, the kernel, the sha256 of each file of the part folder except metadata, the environment key of the provider that builds the part (spec 010 FR-030), and every other request field that the part's output or acceptance reads: the product name, the model frame, the manufacturing state and tolerance, the expected solid count, and the font's sha256 when the part has text (FR-020; critique C3). Output paths, times and record metadata that no build reads are left out of it. A key hit still runs the budget and completeness checks, the `PARAMS` comparison and the header check (FR-017, FR-028, FR-072). A stored `PartBuildRecord` stands in for a build only when its key matches and every output it names is present and still hashes to its recorded sha256 (FR-020).
- **The provider's code (FR-059).** The key leaves out the code digest of spec 010 FR-029. That digest arrives only in a running provider's `initialize` reply, so the host would have to start the provider, and pay the kernel import, to decide that it needn't start it. 010 FR-029 also forbids treating an absent digest as a match. Instead:
  - **Wheel-pinned code.** Each kernel manifest names a lock, and the lock pins `benchhand-kernel` by name, version and wheel sha256, as it pins every other distribution. The environment key names that wheel hash (010 FR-030), so it covers the provider's code. The host gives the key from the manifest and the lock, once the interpreter, platform and locked wheels are selected, before it builds the environment or starts the provider. This follows the lead's ruling that kernel pins come from spec 010's environment key (spec A-12, plan X13).
  - **Code the environment key doesn't cover.** This covers a manifest with no lock, and a provider distribution installed from a directory, an editable install or a VCS source, which has no wheel sha256 in the resolved set. Such a part's key gets no runtime input that the host can trust. A stored result then stands in only when a digest that the host verified itself covers the code. On 2026-12-03 the only such digests are the wheel sha256 and the pinned-file sha256 that the environment builder checks (010 FR-030, FR-071), so in practice every part of such a provider is built again. The build reports this once, as `kernel.reuse_unkeyed` with the provider's name. An absent digest, or one that only the provider reports, is never a match.
- **Where the key comes from (spec A-14).** Spec 010 owns the environment key's rule (010 FR-030), and this spec keeps no copy of it. `benchhand_core.kernel.keys` asks spec 010's host for the key through a preflight accessor that the lead requested on `bhn-cy83` (plan review round 2, Q4). The accessor reuses the builder's split between `resolve()` and `build_resolved()` (`providers/environments/builder.py`), so no second resolver exists. It returns the key and the resolved distributions apart. The key serves reuse. The distributions give the result's pins, and the host checks the provenance stamp against them, never against the provider's reply (FR-072; critique C7). Until it lands, `keys.py` calls a stand-in marked `STUB(bhn-cy83)` that returns no key. With no key, the eligibility rule below gives no match, so every part and assembly is built again and the build reports `kernel.reuse_unkeyed`. **Swap**: K4b's swap task replaces the stand-in with the accessor, and the reuse tests of plan K4b switch from expecting a rebuild to expecting reuse.
- **One eligibility rule for both caches.** `keys.eligible(provider)` answers whether a stored result of that provider may stand in. It is true only when the host gave an environment key and that key names the provider's code by wheel sha256. The part cache and the assembly cache (R17) both call it, so an assembler whose code changed, or whose code the key doesn't cover, never hits a stored assembly.
- **Why.** The environment key already names every distribution with its version and wheel hash, so with the provider's own wheel in the lock it is the prototype's "runner sources and runtime" (`test_store.py`). The lead's ruling allows one digest helper only. The rule for uncovered code errs towards a rebuild: a wrong reuse is silent wrong geometry, and a rebuild costs only time.
- **Alternatives.** A key computed inside the provider. The host would then have to start a provider to learn that nothing changed, which costs the kernel import that SC-003 exists to avoid. Using the `initialize` digest when it is present, which has the same cost and relies on a value that nobody attests (010 FR-029, FR-046).

## R5. The STEP header and the data-section hash

- **Decision.** The provider writes AP242 through OCCT's STEP writer and sets the header through `APIHeaderSection_MakeHeader` before the write. The fixed values are: the `FILE_NAME` time stamp `1980-01-01T00:00:00`, the author and the organisation empty, the preprocessor and originating system `benchhand <version>`, and the file name as the part's output name. The data-section sha256 is the sha256 of the bytes from the line after `DATA;` to the first `ENDSEC;` after it.
- **Why.** ADR-0023 Decision 12 fixes the time stamp in kernel export, so a rebuild matches its seal byte for byte. 1980 is the date the 3MF writer already uses for its zip entries (`test_threemf.py`, "dated 1980"). The fact keys hash the data section only (edit-loop Q6), and the diff's fast path does too.
- **Untested.** That both OCP versions honour `SetTimeStamp` on every write path, and that the write is byte-stable across one and several workers. The K4a task's first test checks both.
- **Alternatives.** Rewriting the header text after the write. That is a second parser of STEP, which this spec avoids.

## R6. The 3MF writer

- **Decision.** A new writer in `benchhand_kernel.threemf`, on the standard library only: `zipfile` with fixed entry order, stored entries and the 1980 date; `xml.etree` with escaped names. It writes the 3MF core spec in millimetres, one object per build item, six-decimal floats with no negative zero, and a `basematerials` entry for a colour. It takes triangles, not shapes, so its tests need no kernel. The prototype's writer and tests are the oracle (CAD D-42).
- **Why.** The writer is small, its byte stability is easy to hold without a library, and lib3mf has no wheel on every platform.
- **Alternatives.** lib3mf as the writer. It is kept as a test reader only, in strict mode where a wheel exists.

## R7. The per-face GLB

- **Decision.** OCCT's glTF writer with face merging off, which writes one primitive per B-rep face. The edge layer is a second node, one `LINES` primitive per B-rep edge, added in a post-pass that rewrites the GLB's JSON chunk and appends to its binary chunk. The post-pass uses the standard library only.
- **Why.** CAD D-21 asks for one primitive per face plus an edge layer, which the viewer reads. OCCT has no edge output.
- **Untested.** That both OCP versions keep face order stable, so a rebuild gives the same bytes. K4a checks it.
- **Alternatives.** trimesh's exporter, which merges faces.

## R8. The worker pool

- **Decision.** A pool of fresh interpreters, started the same way on every platform: each worker is a new `python -I` process under a guard, never a fork of the provider. The pool holds at most the request's `workers` value, at most the number of parts and at most the CPU count. Each part runs its `model.py` in a fresh module namespace. A worker that ran a part before has been reset, and a reset that fails discards it (below). Results go back in request order. Workers don't share the provider's process group: each guard leads a group of its own, as the analyze ruling below sets (FR-068).
- **Analyze, 2026-12-18 (security review S1 to S3).** Superseding the cwd and kill rules of the first draft:
  - each part runs with its own scratch folder, `outDir/scratch/<pn>/`, as the working directory, and its deliverables go to `outDir/parts/<pn>/`. The provider removes the scratch folders before it replies (FR-066);
  - between parts a worker restores its working directory, the SDK's report state and fds 1 and 2. A reset that fails discards the worker. Its stdout and stderr go to a pipe that a provider thread drains at once, keeping 64 KiB per part and 4 KiB per line, and forwards to the job log under the part number. They never reach the protocol stream (FR-013, FR-066);
  - the host grants `workers` from one server-wide bound of the CPU count, at most 16, across every kernel request (FR-067);
  - each worker's guard leads its own process group and holds the read end of a pipe that only the provider writes, as spec 015's job runner does (015 R8). At discard, crash, deadline and cancel the provider terminates the worker's group, waits at most 2 s, kills and joins it, and closes its pipes. After a crash the part fails with `kernel.worker_died`, and its queued siblings run on a replacement worker. Provider death closes the pipe, the guard then kills its group, and spec 010's supervisor covers the provider's own group (FR-068; `bhn-arv0`).
- **Why.** A fresh interpreter behaves the same on macOS and Linux. A fork per job belongs to list item 30 (resident kernels, bead `bhn-s57`).
- **Alternatives.** `fork` on Linux only, which would make the two platforms differ before list item 30 decides it.

## R9. The write guard

*Superseded by [ADR-0026](../../docs/adr/0026-threat-model.md); see FR-056. The audit hook, the `kernel.write_refused` refusal and K3's test are not built. The worker's working directory is `outDir`, the provider writes only under `outDir` (FR-055) and the server alone writes staging. The text below stays as history.*

- **Decision.** A `sys.addaudithook` hook, installed in the worker before the model runs. It refuses `open` for writing, `os.rename`, `os.remove`, `shutil.rmtree`, `os.chdir` and `subprocess.Popen` outside the part's run folder. A refusal fails the part with `kernel.write_refused` and the path relative to the run folder. The lead accepted this guard on 2026-12-03 (plan, ruling D2). K3's test shows a write outside the run folder refused.
- **Why.** IR-189 asks for a refused write. An audit hook gives that on both platforms without a native sandbox.
- **Limit.** Spec FR-056 states it, and the `model.build` descriptor's `description` repeats it: "The write guard is a guard against accidents in agent-written model code, not a sandbox: native code can bypass it. Run untrusted models through the container."

## R10. Quiet OCCT logs

- **Decision.** At worker start, remove OCCT's default message printers from the default messenger and add one that forwards each message as a `$/log` line with its gravity. As a backstop, file descriptors 1 and 2 are redirected to a pipe during each STEP transfer, and any line read from it is forwarded the same way.
- **Why.** IR-203 asks for no banner bytes and no ANSI escapes on stderr (SC-006). The backstop covers a printer that OCP's bindings can't replace.
- **Untested.** Whether a Python subclass of the OCCT printer works under both OCP versions. If it doesn't, the descriptor redirect does the whole job.

## R11. The limits

*Superseded in part by [ADR-0026](../../docs/adr/0026-threat-model.md) and the amendment of [ADR-0024](../../docs/adr/0024-settings-tunable-limits.md). The "project may raise" column is dropped, because precedence is plain. A key that became a fixed constant or was removed is retired and gives `settings.retired_key`. The table below stays as history.*

- **Decision.** `contracts/kernel/settings.tsp` defines `KernelSettings`. `benchhand_core.kernel.limits` registers its three entries. Until spec 009's `kernel` table lands, each default is a constant marked `STUB(bhn-ektj)`.

  | Name | Default | Minimum | Ceiling | Project may raise |
  | --- | --- | --- | --- | --- |
  | `kernel.build_workers` | 4 | 1 | 64 | no |
  | `kernel.diff_time_budget_s` | 30 | 1 | 480 | no |
  | `kernel.diff_reply_headroom_s` | 5 | 1 | 80 | no |

  The pool uses the smallest of the limit, the CPU count and the number of parts. A registry default can't depend on the machine, so the CPU cap is applied at use. All three defaults are estimates, and a project's file may lower either one (lead ruling, 2026-12-03). *Superseded by ADR-0026 (016 FR-051; 009 FR-074): precedence is plain within each ceiling, so a project's file may raise or lower any of the three, and the "Project may raise" column above is history.*
- **Why.** ADR-0024 decisions 2, 5 and 7. Each ceiling is 16 times its default: 64 workers, 480 s and 80 s. The diff budget in force is computed from the host's deadline (R13), so it isn't a registry entry (ADR-0024 decision 6); its two inputs are.

## R12. The flag

- **Decision.** The flag `kernel-tools`, off by default, in `packages/benchhand/src/benchhand/flags.yaml`. Its owner is spec 016, and its removal date is the Phase 4 review gate. While it is off, the registry still holds the descriptors, but spec 014 doesn't list the tools.
- **Why.** The constitution asks for a flag on new behaviour that isn't ready.

## R13. The diff

- **Decision.** The fast path runs on the host. A part whose two `PartBuildRecord`s give equal STEP data-section hashes is unchanged. The other parts go to the provider as one `diff` operation. It runs the exact partition, a common and two cuts, part by part under one budget for the whole request. A part the budget doesn't reach is compared by a voxel count at a stated pitch, labelled `approximate`, or is `unknown` when that also can't run. The voxel count runs only inside the budget in force, on at most 2^24 cells per part, and a part whose count doesn't fit is `unknown` with the reason `budget` (FR-067; security review S2). A failure is an error row, and the diff goes on. The result has no verdict.
- **Stopping a running Boolean (FR-040).** An OCCT Boolean can't be relied on to stop when asked, so the provider never runs one on the thread that keeps time. Each part's exact partition runs in a worker of the pool (R8), one part per worker at a time. The provider's request thread holds the deadline. When the budget runs out:
  1. the provider kills each worker that is still running an exact operation, with the worker's process kill, and lets the pool replace it;
  2. each part that was running gets the row `unknown`, with the reason `budget`. Its partial result is dropped, and no voxel count is started for it;
  3. each part that no worker reached follows the rule above;
  4. each row that a worker returned before the deadline is kept as it is. Rows are collected as each worker returns, so a kill can't lose them;
  5. the provider replies with every row, in part-number order.

- **The budget in force (FR-040).** A user's or project's `benchhand.toml` may lower the deadline of `kernel/inspect` below the diff budget (010 FR-019), so the budget can't come from `kernel.diff_time_budget_s` alone. The host computes it as it sends the request:
  - `deadline_s` is the time left on the request's deadline at dispatch, which spec 010's host gives through a dispatch seam (010 FR-019). This spec doesn't compute it;
  - the budget is the smaller of `kernel.diff_time_budget_s` and `deadline_s` less `kernel.diff_reply_headroom_s`;
  - the request carries the budget in force as `input.budget_s`. The provider measures it from the moment it reads the request, so transport time comes out of the headroom;
  - when the budget is not above 0, the host doesn't send the request. Each part it would have sent is `unknown` with the reason `budget`.

  The result's `budget_s` is the budget in force. Each kernel manifest also sets its `timeouts` entry for `kernel/inspect` above the budget's ceiling of 480 s plus the headroom, so with no lowered deadline the configured budget governs. If the provider still dies or misses its deadline, the host keeps its fast-path rows and reports each part it sent as `unknown`, never as unchanged.
- **The dispatch seam (`STUB(bhn-cy83)`).** Spec 010's `Deadlines` holds configured durations only, not the time left at dispatch. The lead added a host dispatch seam that gives the remaining budget at dispatch to the cross-epic request on `bhn-cy83` (addendum, 2026-12-03). This spec keeps no copy of the timer rules. Until the seam lands, `benchhand_core.kernel.diff` calls a stand-in marked `STUB(bhn-cy83)` that gives no remaining budget. With no remaining budget the host sends no diff request: it returns the fast-path rows, and each part it would have sent is `unknown` with the reason `budget` (task review T4). Only tests pass a fake seam. **Swap**: K4b's `bhn-cy83` swap task, the same one as R4's, replaces the stand-in with the seam, and the lowered-deadline tests of plan K7 run after it. Plan X18 names the dependency.
- **Why.** The prototype's diff and the CAD-libraries study (D-1 B17a) give this order. IR-201 makes the status ok with no verdict. A process kill is the only stop that works for native code on both platforms, and the pool already replaces a worker that dies (`test_a_worker_that_dies_fails_only_the_parts_it_did_not_finish`).
- **Untested.** Whether OCCT's progress indicator, with a user break, stops a Boolean on both OCP versions. If it does, it may be tried before the kill. The kill stays the guarantee.
- **Alternatives.** A budget per part, which lets one large part starve the others less visibly. Running the Booleans on the request thread, which a long Boolean blocks past every deadline.

## R14. The tree message

- **Decision.** `benchhand_core.kernel.trees` builds, for each exported model, a product tree and a scene tree from spec 006's resolved group paths. Each node has its stable key, its label and its hidden flag, and each leaf names an occurrence, its part and its placement. The assembly request of R17 carries the trees, and the part requests carry none. The provider writes `product.step`, `scene.step` and their GLB files from them, and invents no grouping of its own.
- **Why.** Spec 006's research R11 leaves this message to this spec, and its plan's M6 asks for both trees from its resolver, so the rules exist once.

## R15. `sdk.describe`

- **Decision.** The SDK ships a signature listing as package data, generated from its public functions when the wheel is built. A drift test regenerates it and fails on a difference. `sdk.describe` reads the listing without importing a kernel. `benchhand` depends on `benchhand-sdk`, which has no dependency of its own.
- **Why.** The tool must answer without a provider. The SDK imports without a kernel (FR-043), so reading its data is safe for the core, and spec 010's import test still holds.
- **Alternatives.** A `describe` operation on the inspect hook, which starts a kernel to list signatures.

## R16. The build coordinator

- **Decision.** `benchhand_core.kernel.coordinator` runs every build (FR-057). It sends one build request to each kernel provider that the parts need, then one assembly request (R17), then writes the staged build. A provider with nothing to build gets no request.
  - **Always a job (FR-016).** Every build is one spec 004 job of the kind `model/build`, the parent. The `model.build` body passes the chain's inbound steps with the `model.build` descriptor (011 FR-023), then starts the parent through spec 004's `JobStart` with the finaliser from `CallState.job_finaliser()` (011 FR-062). The parent's `JobWork` is the coordinator, which isn't a POSIX process and so reports 0 for success and 1 for failure (004 FR-056, FR-058). Before the start, the body chooses wait or `pending` from its own estimate of the work, as 011 FR-011 requires: the parts left to build after the key check and whether an assembly request is needed, with no kernel call. Under 30 s it starts the parent and waits for its reap, and the call returns the parent's finalised result, the same bytes that `jobs.result` serves, with no second finalisation. Otherwise it starts the parent and returns the pending handle at once. Both choices run the one parent-job path. Either way the payload's `job_id` is the parent's, and the staging folder is `.benchhand/staging/<parent job id>/` (003 FR-022).
  - **Children.** Each request is a child job of its own: a spec 010 provider-backed job, `ProviderRequestWork`, one request on one connection (010 FR-047). The coordinator starts it through spec 011's chain with the child's private descriptor and generated input contract, then through spec 004's service (R18). The coordinator keeps its children's job ids. Spec 004 needs no parent field, because the link is the coordinator's own state.
  - **No other path.** No code path writes staging outside a parent job, so staging, its removal and its recovery each follow one rule: spec 004 removes a folder with no `build.json` once its job's owner is gone, through the anchored removal of 004 FR-052 (004 FR-033 to FR-035).
- **Admission (FR-061; 004 FR-048, FR-054). Analyze, 2026-12-18: own-tool kinds replace the out-of-band admission context (security review S7).** On `main`, `JobKinds.start_of()` is the `jobs.start` path and its factory receives only the arguments, and `JobService.start()` takes a `JobStart` with no admission field (`jobs/kinds.py`, `jobs/service.py`). Spec 004 already has the route this needs: an `OwnToolJobKind`, which `jobs.start` refuses with `jobs.kind_requires_own_tool` and only its own tool starts, as `version/seal` is. K1 adds three members to that union in `contracts/jobs/job.tsp`, an additive minor:

  | Kind | Argument contract | Provider ids | Started by |
  | --- | --- | --- | --- |
  | `model/build` | `Model.Build.BuildInput` | none: its work sends no request itself | the `model.build` body |
  | `kernel/build_parts` | the parts child input (R18) | `kernel-cadquery`, `kernel-build123d` | its running parent's coordinator |
  | `kernel/build_assemble` | the assemble child input (R18) | `kernel-cadquery`, `kernel-build123d` | its running parent's coordinator |

  Each kind's tool is the kind with `/` read as `.`, so the child kinds name their private descriptors. The coordinator builds each child's `JobStart` itself. Before the start it checks that the parent is running and owned by this server, that the stage matches the kind, and that the provider is one of the two kernel providers, and refuses a mismatch with `kernel.build_job_mismatch` before anything is journaled. It applies spec 004's provider rule to the child's work, which refuses another provider with `jobs.provider_not_approved` (004 FR-054). `BuildInput` holds no admission field, and the journal holds only the call's own arguments. The earlier design, an in-memory single-use admission context passed beside the start, would have needed a new job-service parameter; it is superseded.
- **Ownership (FR-061).** The server that starts the parent owns the parent and every child, by spec 004's process identity (004 FR-034). Its coordinator alone writes the build's staging folder. A second server on the same project sees the jobs running, and never answers `interrupted` for them or removes their folder (004 FR-035, US2 scenario 3).
- **Recovery and retry (FR-061).** After a restart, the journal answers `interrupted` for the parent and each child. The staging folder has no `build.json`, so the next service start removes it (004 FR-033, FR-052). Each start's recovery action, written at start (004 FR-032), is the parent's `model.build` call with its original arguments, so the agent never re-runs a child by itself. A re-run under the same idempotency key after `interrupted`, `failed` or `cancelled` starts a fresh parent (004 FR-021, FR-028). The children carry no idempotency key of their own, because each belongs to one parent run. A fresh run rebuilds every part that no sealed record stands in for, because an interrupted build stored nothing.
- **Progress.** Each child's progress comes from its request's `$/progress` (010 FR-048). The parent reports the parts finished over the parts requested, summed across every child, as one fraction that never decreases. The assembly request counts as one more unit.
- **Cancel.** Cancelling the parent through spec 004's cancel path cancels every child that is still active, through the same path. The parent then ends `cancelled` and writes nothing.
- **Failure.** When a child fails, the parent cancels the children still active and ends `failed`. Its `error` envelope's payload lists each part as `built`, `reused`, `failed`, `cancelled` or `not_run`, with the first actionable finding first (FR-064; critique C1). Nothing is staged. A part that passed in a failed build is not stored, so the next build builds it again. On `main`, spec 011's finaliser discards a failed job's output (011 FR-062, `middleware/finaliser.py`), so FR-064 needs spec 011 to keep a failed job's typed output; until then the failed-build envelope test waits (needs-011).
- **Staging.** The coordinator writes the staged build only after every child has finished and succeeded. It writes the verified copies of each built part's outputs and its `PartBuildRecord`, the stored outputs of each reused part, and the assembly's outputs, with `build.json` last (FR-014, spec 003 FR-022). A server that dies during the write leaves no `build.json`, so spec 003 treats the folder as incomplete. The write of `build.json`, under the project lock, is the one publication point: the coordinator checks for an accepted cancel just before it, and after it the build is complete whatever the journal says (FR-071; security review S8). The host makes every destination under a fresh request root before dispatch, refuses one outside it or shared by two outputs, matches each expected part and role to exactly one verified artifact, and refuses a reply whose advertised sizes pass 1 GiB per file or 4 GiB per request before copying (FR-069; security review S4).
- **The job limit (FR-062).** Spec 004 bounds the running jobs per service, `jobs.max_running_jobs`, default 8 (004 FR-055). The parts children run at the same time, and the assembly child starts after they end, so a build holds at most one slot for the parent plus one for each kernel with parts to build:

  | Build | Slots at once |
  | --- | --- |
  | every part and the assembly reused | 1, the parent alone |
  | one kernel | 2 |
  | both kernels | 3 |

  When spec 004's start refuses a child with `jobs.too_many_running`, the parent cancels its other children, fails at once with that refusal, and writes nothing. Failing at once means a parent can't wait on a slot that it holds itself. A two-kernel build therefore needs `jobs.max_running_jobs` of at least 3 with no other job running. `docs/contract/kernel.md` states this minimum, and the refusal's next action is `jobs.status` of a running job, as spec 004 gives it.
- **Why.** Spec 010 FR-047 makes a provider-backed job exactly one request on one connection, and the lead ruled on 2026-12-03 that spec 010 stays unchanged. A record that mixes kernels needs two providers, so one build is several such jobs under one handle.
- **Alternatives.** One job that sends two requests, which breaks 010 FR-047. Two handles returned to the agent, which pushes the aggregation, the cancel and the all-or-nothing staging onto every caller.

## R17. The assembly request

- **Decision.** The product and scene files come from a second request on the `kernel/build` hook, an assembly request, which runs after every part is built or reused (FR-058). The hook's `input` becomes a union with a `stage` discriminator: `parts` builds parts, and `assemble` writes the trees. The request carries:
  - each exported model's product tree and scene tree (R14);
  - for every part that a leaf names, its verified geometry: the STEP and GLB paths with their sha256. For a built part these are the host's verified copies (010 FR-015). For a reused part they are the stored outputs that its `PartBuildRecord` names, after the reuse check has hashed them (FR-020).
- **Checking.** The provider reads each file once, as a copy of at most 1 GiB, hashes those bytes and uses only them; where OCCT needs a path, it writes them into the request's scratch first. A difference fails the request with `kernel.geometry_mismatch` (FR-070; security review S5). The same rule covers the pinned font and an external STEP. It reads every part as STEP through OCCT, so a tree may hold parts that either kernel built and parts reused from storage.
- **Which provider assembles.** A fixed function of the set of kernels the record uses, so the same inputs give the same bytes: the only kernel when there is one, and `kernel-build123d` when there are both (build123d is the default kernel, FR-010).
- **Reuse.** The assembly has a key of its own, a digest of the tree message, every leaf's STEP and GLB sha256, and the environment key of the provider that assembles (R4). A stored assembly stands in only when `keys.eligible` holds for the assembling provider (R4), its key matches, and its outputs still hash right. Then the request isn't sent, and a build with nothing changed sends no request at all (SC-003). An assembler whose code the environment key doesn't cover never hits a stored assembly, even when every leaf's geometry is unchanged, and the build reports `kernel.reuse_unkeyed` for it.
- **Why.** A provider that builds one batch holds only that batch's shapes. It can't place a part that the other kernel built, or one that came from storage, unless the request hands it that part's geometry.
- **Untested.** That the assembling provider reads STEP files written under the other OCP version without loss, and writes the placed product file byte-stably across runs. The K4a task's first assembly test checks both, on a CadQuery part and a build123d part. That test also writes the mixed-kernel AP242 fixture of FR-073, with its expected hierarchy, names and placements, for spec 015's compatibility suite to read back in FreeCAD (critique C8).
- **Alternatives.** A fourth hook, `kernel/assemble`, which spec A-1 rules out. Sending the trees with the part requests, which works only when one provider builds every part and nothing is reused.

## R18. The child contracts and internal descriptors

- **Decision.** A new contract file, `contracts/kernel/build-jobs.tsp`, namespace `Kernel.BuildJobs`, at 0.1.0 provisional (FR-060). It holds:
  - the parts child input: the parent job id, the provider id, and the `parts` stage params of `Provider.Protocol.KernelBuildParams` by reference;
  - the assemble child input: the same first two fields, and the `assemble` stage params by reference;
  - the child result: a projection of the provider's `KernelBuildResult` output with no artifact path in it. It keeps the stage, the kernel, each part's diagnostics (`KernelPartDiagnostics` by reference) and each model's name. It drops a part's `record` and a model's `files`. A failed part's `error.file` stays, because it names the source location of the failure, not an artifact. Each verified artifact is named by part, role, sha256 and size, never by a path. The host keeps the verified copies for the coordinator, so `jobs.result` on a child is diagnostics only (FR-060; security review S7);
  - two private descriptors, `kernel.build_parts` and `kernel.build_assemble`, whose payload is the child result, with the fields of every spec 011 descriptor (011 FR-002), execution mode `job`, stage-gate class `none` and the flag `kernel-tools`.

  No shape of the protocol contract is copied: each child input names it. The generated pydantic models are the only Python form (ADR-0017).
- **Internal.** The internal descriptors are declared in TypeSpec, so the shape has one source (011 FR-003). They are generated into a registry of their own, which only the build coordinator's chain loads, so spec 011's descriptor contract needs no internal marker. No surface lists them: `view(surface)` leaves them out, and a call from a surface that names one gets `chain.dispatch.unknown_tool` (011 FR-064). The coordinator runs each child's start through the chain with its descriptor. They name the child kinds' tool and contracts in `JobStart` and `FinishedJob`.
- **Finalising.** Each child runs through spec 011's chain with its private descriptor (011 FR-023). Its `JobStart` carries the chain's finaliser for that descriptor (011 FR-062), which builds a chain-finalised envelope whose payload is the child result. So `jobs.result` on a child's id returns a compliant envelope (004 FR-049). An output that isn't the child result gives `chain.job.output_invalid`, a failed child, which fails the parent (R16). The coordinator reads each child's payload from that envelope. Specs 004 and 011 stay unchanged. Only the parent's finaliser, built by the chain for the `model.build` call (011 FR-062), builds the public `model.build` envelope from the parent's output, and runs the outbound steps, audit and provenance once. A provider job's providers come from spec 010's host (011 FR-062), and the parent reports every provider its children used, so the provenance stamp covers them.
- **Why.** A child's result is one provider's reply, not the whole build, so spec 011 FR-062 would refuse it as a `model.build` output with `chain.job.output_invalid`. A generated contract per child keeps the coordinator's input typed and lets spec 004 validate each child's arguments before it journals them (004 FR-054).
- **Review.** The contract task for this file gets its own independent review on GPT-6.2-sol before it merges.
- **Alternatives.** Running each child through the chain as a `model.build` call, which FR-062 refuses. A finaliser outside the chain, whose bytes `jobs.result` couldn't serve as an envelope (004 FR-049). A public tool per child, which would let the agent start half a build.
