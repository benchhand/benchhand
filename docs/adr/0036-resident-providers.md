# ADR-0036: A single-threaded zygote forks every kernel job worker and part worker

Status: proposed. Source: bead `bhn-6t0`, its design note and measurements (2027-01-02), and the lead's decisions on its open questions of 2027-01-02. It amends [ADR-0028](0028-resident-kernels-fork-a-worker-per-job.md) decisions 2 and 6, and settles three of its Proposed choices. It builds on [ADR-0026](0026-threat-model.md) and spec 010 FR-024, FR-028 and FR-069. The contract fields it needs are in `provider/protocol` 2.41.0 (bead `bhn-u2v0i`); the runtime lands in later slices.

## Context

- ADR-0028 makes kernel providers resident and forks a job worker per request before any boolean runs. It doesn't say which process forks, or how part workers start.
- The provider process runs the SDK's reader, writer and per-call threads. A fork from it copies the locks those threads hold.
- Measured on aarch64 Linux with OCP 8.0.1.1 (the design note's measurements):
  - A child forked after the parent ran one parallel mesh hung in 3 of 3 runs, for both kernels.
  - An import alone starts 64 to 127 OpenBLAS threads. With `OPENBLAS_NUM_THREADS=1` the process has one thread.
  - A fork and a small job from an imported parent take 0.05 s. A fresh part worker takes 2.3 to 2.5 s, and a provider's cold start to its first reply takes 1.5 s.
- Main starts each part worker as a fresh `python -I` interpreter (`pool.py`, `guard.py`). If a job worker kept doing that, a build would still pay about 2 s for each wave of part workers.
- macOS is a native platform (spec 010 FR-069). Its system libraries aren't fork-safe after they start threads, and CPython defaults to `spawn` there.

## Decision

1. **The zygote is the only fork source.** A resident kernel provider starts one zygote, a child that imports the kernel with `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1`. The zygote runs no OCCT algorithm, reads no shape, starts no thread and runs no job code. It forks on request only. The provider itself never forks.
2. **The zygote checks itself.** It requires one thread at start and before each fork. At start it also runs a fork probe: a child that runs a boolean and a parallel mesh must reply within 10 s. A zygote that fails either check is spent, and every later job runs cold with a reason that says why.
3. **The zygote forks both job workers and part workers.** A job worker asks the zygote for each part-worker guard and passes its death-pipe read end. Spec 016's guards, groups and reuse after a reset stay. When the zygote is spent, a part worker starts as it does today, and the result reports `warm: false` with `cold part worker`.
4. **Ending a job (amends ADR-0028 decision 2, in its mechanism only).** Job workers stay in the provider's process group. At the end of a job the provider sends SIGKILL to the job worker and reaps it, and its part workers end through their guards' death pipe.
5. **A zygote crash is neither a provider crash nor a job-worker crash.** The provider restarts the zygote at most once per provider process. After that, jobs run cold with `zygote crashed`. No request is replayed.
6. **The provider answers a cancel itself (amends ADR-0028 decision 6).** On `$/cancelRequest`, or at the deadline the hook params carry in `deadlineSeconds`, the provider kills that request's job worker and replies within the host's grace. The host's group kill stays as a backstop, unchanged.
7. **macOS takes the cold path.** A macOS run of the leak and taint cases must pass before any job forks there. Until then, every job on macOS runs cold with a reason. `OBJC_DISABLE_INITIALIZE_FORK_SAFETY` is never set. Native Windows keeps ADR-0028 decision 8.
8. **An idle zygote shuts down.** The provider stays up, and it starts the zygote again at the next job. That job reports the restart as a cold start.
9. **Settled from ADR-0028's Proposed list:**
   - A job worker runs a multi-part build with part workers that the zygote forks (decision 3), not with fresh interpreters.
   - A hook declares idempotent with a manifest flag, `HookDecl.idempotent`, that defaults to false. The host's effective deadline goes in the hook params as `deadlineSeconds`, to a provider that lists the feature `deadline`. Both are in schema 2.41.0, as is `HookResultBase.warm`. Each fails closed: a result without `warm` reads as cold, and a hook that the manifest or the `initialize` reply leaves out is not idempotent.
   - The reasons list grows, and stays open: `fork probe failed: <detail>`, `zygote crashed`, `zygote unusable: <n> threads`, `cold part worker`, `forced cold run`, `retry after a worker crash`.
   - A zygote-crash reason covers only the requests that run cold after the provider found the zygote spent. It never covers requests that were pending when the provider died.

## Consequences

- About 1.5 s saved per kernel tool call, and about 6 to 7 s per build once the providers are up (estimates from the note's numbers). A forced cold run measures the gap, and slice 6's measured gap is the acceptance line.
- Each kernel holds its zygote's memory while the zygote is up: 336 to 443 MiB measured. Part workers share those pages, so four of them use less memory than today's.
- The zygote is one more process per provider, with a socket protocol of its own. Its tests (leaks, thread count, the taint guard) are part of the provider's suite.
- BLAS runs single-threaded in every kernel job. No kernel hook is known to need a parallel BLAS. A hook that does can set its thread count after the fork.
- Until a provider sends `warm`, the host reads every reply of a running provider as cold, and the envelope names that provider with the reason `it sent no warm report`.

## Alternatives

- **Fork from the provider process.** The least code, but the SDK's threads make the fork unsafe, and a job's import-time side effects would reach the fork source.
- **A job worker forks its own part workers.** The pool starts threads and may run a boolean before it needs a replacement, so a later fork could hang.
- **A spawn-based pool (the `multiprocessing` forkserver).** That is a zygote with `multiprocessing`'s protocol. It fixes the fork source, but spec 016's guards, groups and death pipes would still be custom code beside `multiprocessing`'s own child bookkeeping. A small zygote of our own is about the same work, with one bookkeeper.
- **Keep fresh part workers (ADR-0028's proposal).** It keeps main's pool, but the build keeps about 4 s of imports on its critical path.
