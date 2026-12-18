# Plan resilience review: Build kernel interface

**Verdict: BLOCK implementation at the worker, artifact and child-job boundaries.** Preserve ADR-0026's scope: contain ordinary mistakes, bound I/O and execution, handle crashes, and clean up children. Do not restore the Python audit hook, require special permissions, or try to sandbox deliberately hostile model code.

Reviewed spec 016 and the provider runtime at `origin/main` (`6ff769d77`), including spec 004's job service, spec 011's dispatch/finalisation boundary, and spec 015's FreeCAD runner design. This was a read-only review; no runtime tests were run.

## Design gaps and missing controls

### S1 (high): A fresh module namespace does not isolate ordinary model side effects

**Location:** `spec.md`, FR-011 to FR-013, FR-018 and FR-056; `research.md`, R8 to R10.

Parallel parts share the request's working directory. Two ordinary models writing the same relative scratch filename can overwrite each other; scratch files left there can also make a valid reply fail spec 010's unlisted-artifact check (`providers/artifacts.py:141–175`, under `packages/benchhand-core/src/benchhand_core/`). Reusing a worker with only a fresh module namespace does not say what happens to changed cwd, report state or output descriptors. R10's pipe also needs a drain and a bound: stopping reads at a log limit can block the next native write and hang the part.

**Fix:** Give each part its own disposable scratch directory under the request root; keep verified deliverables separate from scratch and remove scratch before handing off the reply. Define which worker state is reset or when the worker is discarded. Keep worker stdout/stderr away from the protocol stream; drain concurrently, bound retained bytes and line lengths, and forward tagged diagnostics through the existing runtime and job log. Test concurrent same-name scratch writes, a subsequent part after changed worker state, and large output without a blocked worker. Document that this is not a sandbox.

### S2 (high): Per-request worker counts do not bound the work held by the service

**Location:** `spec.md`, FR-018, FR-040, FR-051 and FR-062; `research.md`, R8, R11, R13 and R16.

The CPU cap is applied per provider request, while both providers can build concurrently and multiple jobs can run in one service. Job slots count requests, not spawned OCCT workers. The proposed exact-work timer also leaves voxel fallback during reply headroom without a work limit. A routine batch of complex parts can thus exhaust memory or consume the reply deadline even when each request respects its individual setting.

**Fix:** State a fixed aggregate worker bound and a bounded launch/queue policy, preserving fail-fast job admission. Treat the requested worker count as a scheduling preference inside that bound. Give fallback fixed size and time ceilings; when those do not fit, emit `unknown` and retain finished rows. Exercise overlapping mixed-kernel builds, an oversized fallback and a tight reply deadline. Apply ADR-0026 decisions 3 and 6.8 to hard work caps; keep wait settings distinct from those caps.

### S3 (high): Killing a worker is specified, but joining it and preserving sibling work are not

**Location:** `research.md`, R8 and R13; `plan.md`, K3 and the slow-Boolean test; `spec.md`, worker-death and cancel edge cases.

The provider group kill covers descendants that remain in the group when the host stops the provider (010 FR-024). It does not specify the normal request cleanup path: R13 kills individual busy workers, assumes the pool can replace them, and does not say how to reap them, close their IPC, or keep unrelated work after a broken worker channel. A spawned model helper may also outlive its direct worker until the provider group is cleaned up. The two lifecycle requirements are different: stop one operation while keeping its sibling rows, and stop the whole request/provider without leaving children.

**Fix:** Define worker ownership, bounded terminate/kill/join and IPC close for each exit path: success, worker crash, individual deadline, request cancellation, provider death and server shutdown. Reuse spec 010's supervisor for the provider group. If a design needs separate worker groups to stop their descendants independently, reuse spec 015 R8's parent-death cleanup pattern; do not assume the provider's group signal reaches separate groups. Test a worker that dies with queued siblings, a timed-out native operation after other rows arrive, and request cancellation with a lingering helper.

### S4 (high): Host verification happens too late to prevent a wrong STEP or GLB write

**Location:** `data-model.md:31,51,75`, build-stage destination and result fields; `spec.md`, FR-022, FR-023, FR-055 and FR-058.

The contract describes absolute destinations “under `outDir`,” but no step checks containment and uniqueness before the native writer opens them. The host checks artifacts after the reply (`providers/calls.py:104–126`), which cannot undo an overwrite. Two outputs can also resolve to one file, or a valid listed file can be assigned the wrong part or role. Main already has the relevant pattern for `cad-app/unfold`: destination preflight and a pass check against verified artifact names and roles (`providers/unfold.py:51–143`).

**Fix:** Generate destinations on the host and resolve them under a fresh request output root before dispatch and before writing. Reject out-of-root paths and destination collisions. At handoff, match each expected part/model and role to exactly one host-verified artifact and stage only that copy. Check aggregate artifact size before copying into memory: the existing copy is bounded by the advertised length, and the protocol currently gives `Artifact.bytes` no upper limit (`contracts/provider/protocol.tsp:192–202`). Test a redirected destination, duplicate STEP/GLB destinations, swapped roles, and oversized output. No inode-proofing is needed.

### S5 (medium): A checked file can differ from the one the kernel consumes

**Location:** `research.md`, R17; `data-model.md:33–40,97`; `spec.md`, FR-027, FR-035 and FR-058.

R17 hashes an input path before reading it with OCCT. A regular editor save between hashing and import can make a reused STEP or GLB differ from the bytes named by the request. The font carries a hash but has no equivalent consumption rule, and the external STEP query inherits containment from spec 011 FR-065 but no kernel-specific size bound.

**Fix:** Reuse spec 011's allowed-root and regular-file checks. Consume a bounded copy of the bytes that were verified; for libraries that require a path, materialize those bytes in job-private scratch. Apply the same rule to stored geometry, external STEP and the pinned font. Define named outcomes for missing, unreadable, oversized or mismatched inputs. Test replacement after verification, a non-regular input and a mismatched font in a manufacturing-state hook.

### S6 (medium): Font and thread helper inputs are not specified enough to refuse bad values

**Location:** `spec.md`, FR-027, FR-048 and FR-050; `data-model.md:24`; `tasks.graph.json`, T006, T007 and T015.

The font path alone does not specify the outcome for an unreadable or incompatible font, or how a text-bearing standalone example supplies the same font without a runner. The thread task checks a minimum angle and that the guard runs; it does not require per-printer radial allowance, validate numeric units and finite values, or test a guard that actually refuses wrong geometry.

**Fix:** Define the font source for hosted and standalone text models and a named refusal for an unusable font, with no system fallback. Define thread inputs and units for the process profile, printer calibration and expected volume/tolerance. Refuse missing or invalid values before entering the kernel. Test a valid calibrated thread, missing calibration, an invalid numeric input, and wrong solid count or volume change despite otherwise valid settings.

### S7 (high): Private descriptors do not establish child-job admission or artifact ownership

**Location:** `spec.md`, FR-060 and FR-061; `research.md`, R16 and R18; `data-model.md:172–183`; `tasks.graph.json`, T003 and T021.

T003 correctly notes that spec 011's current surface filter lets CLI see every descriptor in its registry (`middleware/dispatch.py:52–71`). Separately, main's `JobKinds.start_of()` is the `jobs.start` path; its factory receives only arguments, while `JobService.start()` takes a `JobStart` with no admission field (`jobs/kinds.py:72–133`, `jobs/service.py:162–173,661–726`). Registering a kind does not make internal starts pass that same validation or provider check. Finally, `ProviderRequestWork` has verified copies in memory, not in the JSON it writes (`providers/jobs.py:65–106`). Referencing the provider's nested output and adding a verified artifact list leaves two sets of paths unless the handoff explicitly normalizes them.

**Fix:** Settle the spec 004/011 seam before generating: keep private descriptors out of every surface's dispatch map, and reuse an own-tool admission route or explicitly extend the job service for the one-shot context required by FR-061. Bind it to the live parent, stage, provider and request; reject mismatches before journaling. Treat public `jobs.result` as diagnostics, not as authority to open a path: give it logical artifact references and keep verified copies in host-owned storage for the coordinator. Test direct dispatch on every surface, a wrong-parent or wrong-stage request, an unapproved provider, a consumed admission context and a child result whose provider path differs from its verified artifact.

### S8 (high): Cancel and crash can straddle the build's completion marker

**Location:** `spec.md`, FR-057 and FR-061; `research.md:153–158`, R16; `data-model.md:164–170`, State transitions.

The plan assumes an interrupted parent leaves no `build.json`. If the server dies after the atomic manifest write but before the job's final journal update, spec 004 will keep the complete-marked folder (004 FR-033, FR-035 and FR-052) even if the job answers `interrupted`. Cancellation arriving during that same window also needs one defined winner. The existing mid-build test does not exercise publication.

**Fix:** Define the publication point and both sides of it using spec 003's writer and project lock. An accepted cancel before publication must leave no complete build; after publication, do not claim cancellation prevented it. Agree with spec 004 how to report and rerun a job interrupted after a complete marker, without deleting a valid staged build merely because its journal did not finish. Test cancel during writing, process death immediately before and after publication, and a disk error in the staging write.

Counts: high 6, medium 2, low 0.

