<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# ADR-0028: Kernel providers stay resident and fork a worker per job

Status: accepted 2026-12-13 for the decisions marked as the owner's or as already in a spec. The owner's retry rule of 2026-12-14 is part of the accepted decision (decision 5). The choices under [Proposed (owner to decide)](#proposed-owner-to-decide) are not accepted. Source: [the edit-loop performance note](../design/edit-loop-performance.md), gain 2, and the owner's answers to its Q1 and Q5 (2026-11-27). Bead `bhn-s57`. It amends [provider protocol](../contract/provider-protocol.md) sections 2, 7 and 8, and it builds on [ADR-0013](0013-provider-protocol.md) and [ADR-0026](0026-threat-model.md).

## Context

The prototype's CadQuery import costs 3.26 s on every build (V: the note's measurement, one run, with about ±10 % noise). The note estimates a saving of about 3 s per call (E). It measured neither build123d nor a resident build. Agentcad's warm daemon saves 2 to 3 s per command (V). The protocol already lets a provider stay resident, but the kernels weren't listed as resident, and §7's example said `resident = false`. This ADR changes that example to `resident = true`, annotated as the target that takes effect under decision 11.

Three facts bind the design:

- A fork that happens after OCP's TBB thread pool has started deadlocks. Agentcad forks a fresh worker before any boolean runs (U: from its `commands/run.py`, not re-run here). One job's state must also not reach the next job.
- `fork` is POSIX-only. The plan ships a Claude Desktop bundle for macOS and Windows, and [spec 010 FR-069](../../specs/010-provider-runtime/spec.md) runs Windows through the container.
- §2 says that a provider crash fails every pending request, and that the host may restart a resident provider at most once per session. A crash after that restart marks it unavailable, and its hooks then report UNKNOWN coverage (§2, spec 010 FR-027). A job that crashes in native code is routine for a CAD kernel, so a job can't run in the resident process: its crash would count as a provider crash.

### What main ships: the per-part pool

This ADR adds an outer **job worker**, one per request. Main already runs inner **part workers**, one pool per `kernel/build` request, and this ADR doesn't change them. They follow [spec 016](../../specs/016-build-kernel-interface/spec.md) FR-018 and FR-066 to FR-068 and research R8:

- **Fresh interpreters under guards.** Each part worker is a fresh `python -I` interpreter started under a guard, and the guard leads a process group of its own (`_Worker` in `providers/kernel/src/benchhand_kernel/pool.py`, `main` in `providers/kernel/src/benchhand_kernel/guard.py`). The guard holds the read end of a pipe that only the provider writes. When that pipe closes, or the worker exits, the guard kills its group (`_kill_group` in `providers/kernel/src/benchhand_kernel/guard.py`). So the death of the provider ends every part worker, and spec 010's supervisor ends the provider's own group.
- **Reuse after a reset.** A part worker takes the next part once it has restored its working directory and standard streams. A reset that fails discards it (`serve` in `providers/kernel/src/benchhand_kernel/worker.py`, `Pool._attempt` in `providers/kernel/src/benchhand_kernel/pool.py`).
- **Group kill on every exit path.** At a discard, a crash or a cancel the provider sends TERM to the worker's group, waits at most 2 s, sends KILL and reaps it (`_Worker.end` and `_signal_group` in `providers/kernel/src/benchhand_kernel/pool.py`).
- **A dead part worker fails its part only.** That part's result is `kernel.worker_died`. The part isn't retried, and the queued siblings run on a replacement worker (`Pool._slot`, `Pool._attempt` and `_died` in `providers/kernel/src/benchhand_kernel/pool.py`, `_result` in `providers/kernel/src/benchhand_kernel/build.py`).
- **How many.** A pool runs the smallest of the granted `workers` (4 when none is granted), the CPU count and the number of parts (`worker_count` in `providers/kernel/src/benchhand_kernel/pool.py`). Spec 016 FR-067 bounds part workers across the whole server: the CPU count, at most 16.
- **What still runs in the provider.** `kernel/inspect` runs in the provider process itself (`serve_inspect` in `providers/kernel/src/benchhand_kernel/inspection.py`). Both shipped manifests are nonresident and start `python -m benchhand_kernel` (the `command` key of `providers/kernel/manifests/kernel-build123d.toml` and `providers/kernel/manifests/kernel-cadquery.toml`). `HookResultBase` has no `warm` field (`HookResultBase` in `contracts/provider/protocol.tsp`). These are facts from before the rollout of decision 11, not limits on the design.

## Decision

Decided by the owner (gain 2, Q1, Q5, the retry ruling of 2026-12-14) or already in a spec:

1. **Kernel providers are resident.** A kernel provider declares `resident = true`, under the rollout condition of decision 11. It imports OCP and the kernel once, at start. It runs no job in that process.
2. **A warm job runs in a forked job worker.** For each warm job the provider forks one job worker from the resident process before any boolean runs. The job worker runs that job and nothing else. A cold job doesn't fork: it runs in a freshly started process (decision 8). Job workers stay in the provider's process group, as gain 2 says and spec 010 FR-024 and FR-028 require. When the job ends, the provider ends the job worker and reaps it. Part workers keep the groups and guards of spec 016 FR-068 (Context).
3. **The supervisor cleans up the provider's group.** The supervisor that starts the provider puts it in a process group of its own, held by an anchor. The host signals only the supervisor, never a recorded pid or the group itself (spec 010 FR-024, FR-025, research R3). The supervisor signals only the children it still owns. The anchor is the fallback: when the supervisor itself dies, the anchor sends `SIGKILL` to its own process group. The supervisor ends the group in one of two ways:
   - **When the server exits**, the supervisor sends TERM, waits a grace period, sends KILL and reaps (spec 010 FR-024; `terminate` in `packages/benchhand-core/src/benchhand_core/providers/process.py`).
   - **When the host kills the provider**, the supervisor sends KILL at once, with no TERM and no grace, and reaps. The host does this after a framing error, when the provider is still up 2 s after `exit`, and when a request's cancel grace runs out (`_shutdown`, `_cancel_in_flight` and `_read_loop` in `packages/benchhand-core/src/benchhand_core/providers/connection.py`, `kill` in `packages/benchhand-core/src/benchhand_core/providers/process.py`).

   The group may still hold job workers after the provider's leader process has exited, so any restart waits until the supervisor has cleaned up the old group. Part workers sit in groups of their own, so a group kill doesn't reach them directly. Their guards kill them once the pipe's write end closes, which happens when the process that runs the pool dies (Context). Signalling a job worker's pid doesn't kill its other descendants, and this ADR doesn't claim it does. Ending those while the provider is up is bhn-6t0's work, and the ADR sets no mechanism for it. A descendant that leaves the group isn't tracked (spec 010 FR-024).
4. **A job-worker crash is not a provider crash** (spec 010 FR-028). A job-worker crash is a job worker that exits, or dies on a signal, without sending its reply. The restart rule counts crashes of the provider process only, so the host restarts nothing and the provider stays up. These outcomes are not job-worker crashes, because the request gets a bounded reply:
   - **A part whose value is too large.** A part worker turns a returned value over 512 KiB into that part's error, so its reply fits the 1 MiB worker frame (`MAX_VALUE_BYTES` and `_serialisable` in `providers/kernel/src/benchhand_kernel/worker.py`, `MAX_FRAME` in `providers/kernel/src/benchhand_kernel/frames.py`).
   - **A reply over the negotiated limit.** The SDK replaces the whole reply with `message-too-large` for the same request id (`_encode_reply` in `packages/benchhand-provider/src/benchhand_provider/provider.py`).
   - **A dead part worker.** Its part fails with `kernel.worker_died`, and the request still gets its reply (Context).

   Only the death of the resident provider process follows §2's rule: every pending request fails, and the host may restart the provider at most once. After a second crash its hooks report UNKNOWN coverage. Pending requests usually fail with `provider-exited`. An exit that cuts a frame short fails them with `provider-protocol-violation` instead, and still counts as a crash (`_write_locked` and `_end` in `packages/benchhand-core/src/benchhand_core/providers/connection.py`). No pending request is replayed, cold or warm.
5. **Retry (owner ruling, 2026-12-14).** After a job-worker crash: "retry once, in a fresh cold process, only when all of these hold: the hook declares idempotent, at least half the deadline remains, and the crash didn't already happen on a cold run."
   - The rule covers job-worker crashes only. A resident provider crash isn't a job-worker crash, and its pending requests are never replayed (decision 4). A dead part worker isn't retried either: its part fails with `kernel.worker_died` (spec 016 FR-068).
   - The retry is a cold run, so its result reports `warm: false` with a reason (decision 7).
   - Neither condition can be checked on main yet. A hook declaration holds only its kind and id (`HookDecl` in `contracts/provider/protocol.tsp`), and the hook params carry no deadline (`HookParamsBase` in `contracts/provider/protocol.tsp`). Bead `bhn-6t0` adds both as contract changes. Until a hook declares idempotent, no job is retried.
   - The terminal error code of a crashed job that isn't retried, or whose retry crashes too, is a separate question and is [proposed](#proposed-owner-to-decide), not decided.
6. **Timeouts and cancels keep §8's rules** (spec 010 FR-019 to FR-023, FR-049):
   - A deadline that passes before the host sends the request fails the request with `provider-timeout`. The host doesn't send it, so no job worker starts for it.
   - When a sent request passes its deadline or its caller cancels it, the host sends `$/cancelRequest` and waits the 5 s grace. Any reply that arrives during the grace, a result or an error, ends the request with that reply, whether or not the job worker stopped (spec 010 FR-020). A cancelled provider-backed job still ends `cancelled` when its request gets a reply (spec 010 FR-049). §8's rule for when a provider may send `request-cancelled` stays the provider's duty.
   - Of these cases, only a sent request with no reply within the grace leads to a group kill: the host has the supervisor send KILL to the provider's process group at once (decision 3). That request fails with `provider-timeout`, or its job ends `cancelled`. Every other request pending on that provider fails with `provider-exited`. This ADR doesn't change whether that kill counts as a provider crash.
7. **Every kernel hook result says whether its job ran warm** (gain 2). This is a new hook-level field: the result carries `warm: {warm: boolean, reason?: string}`, and `reason` is required when `warm` is false. A job whose warm path isn't available runs cold and says so. It never falls back without a report. The note's examples of a reason are no fork on the platform, a zygote crash and a forced cold run. Its no-fork conformance case expects the reason `no fork on the platform`, so that reason is fixed. Examples don't make a closed list. A zygote crash doesn't let the provider or the host replay the requests that were pending when the resident process died (decision 4). Per Q5, every tool result carries `warm` at its top level, including a result whose work ran in no provider. The envelope already has that field and `warm_reason` (`contracts/envelope/envelope.tsp`), and they are not the hook-level field. Whether the envelope changes to report the hook-level field is bead B4's contract change. Bead `bhn-6t0` adds the hook-level field to `contracts/provider/protocol.tsp` as `HookResultBase.warm`. This ADR doesn't edit `contracts/`.
8. **Windows (owner decision Q1).** Where a resident kernel has no `fork`, it runs each job cold, in a freshly started process that imports OCP itself, and reports `warm: false` with the reason `no fork on the platform`. Per-job spawn-based job-worker pools stay a spike, and no provider builds one before an owner decision turns the spike into work. Spec 016's per-part pool (FR-018, FR-066 to FR-068, research R8) isn't touched. This cold path applies to native Windows only once native support exists. [Spec 010 FR-069](../../specs/010-provider-runtime/spec.md) today forbids a native Windows host to start any provider: every hook reports UNKNOWN coverage with a finding whose fix names the container. In a Windows container `fork` exists, so jobs use the normal fork path, and take the cold path only when it is needed or forced.
9. **`maxInFlight` stays the request limit.** It counts the requests the host keeps pending on the provider (§8, spec 010 FR-010). A value above 16 is a protocol violation, not a value the host caps (spec 010 FR-010, `Limits` in `contracts/provider/protocol.tsp`). Main's kernel provider advertises 1 (`max_in_flight` in `make_provider`, `providers/kernel/src/benchhand_kernel/provider.py`), and that one request runs a whole pool of part workers. Only the outer job workers of this ADR map one-to-one to requests, so a provider runs at most `maxInFlight` job workers. Part workers have their own bound: the server-wide one of spec 016 FR-067 (spec 016 FR-067), with the per-request count of the Context. `maxInFlight` doesn't count them.
10. **Other providers are unchanged.** FreeCAD, solvers, viewers and renderers keep §2's rules. This decision covers the `kernel` kind only.
11. **Rollout: residency waits for all of list item 30.** Bead `bhn-6t0` implements kernel residency, the job worker, the retry rule, the hook-level `warm` field and their contract changes. Its landing alone isn't enough for residency. No kernel provider declares `resident = true` until list item 30 (the fast edit loop, epic `bhn-znpm`) has landed as a whole, the condition of [spec 016 FR-052](../../specs/016-build-kernel-interface/spec.md) (spec 016 FR-052). Until then the text here and in the protocol describes the target. The hook-level `warm` field joins the schema as a minor change (protocol §9). Any envelope change is bead B4's (decision 7).

## Proposed (owner to decide)

The note, the specs and the owner's rulings don't settle these choices. Neither the ADR nor the protocol fixes them, and bhn-6t0 must not treat them as decided:

- **The terminal error code of a crashed job.** It applies when the retry rule allows no retry, or the retry crashes too. Proposed: `internal-error`, and the caller decides what to do next.
- **Who runs the retry.** Proposed: the provider, since only it starts a process for a job. The host sees one request and one reply.
- **How a hook declares idempotent, and how the provider learns the deadline.** Proposed: a manifest hook flag that defaults to false, and the host's effective deadline in the hook params.
- **A request past `maxInFlight`.** A correct host never sends one (spec 010 FR-010). Main's SDK starts each valid call on a thread of its own without counting (`_start_call` in `packages/benchhand-provider/src/benchhand_provider/provider.py`). Proposed: no new check. A provider-side refusal with `internal-error` would be new SDK behaviour and needs its own decision.
- **How a job worker runs a multi-part build.** Proposed: it runs spec 016's pool as main does, with part workers under guards in groups of their own.
- **A forced-cold switch facing the caller.** The note names a forced cold run as a reason and as a conformance case. Whether a caller can ask for it, and how, is open. Proposed: a test hook only.
- **The other reasons.** Beyond `no fork on the platform`, the note gives examples only. Proposed: `fork failed: <error>`, `forced cold run` and `retry after a worker crash`. The list stays open.
- **What a zygote-crash reason covers.** Proposed: a request that arrives after the provider found its fork source unusable and that it then runs cold, never a request that was pending when the resident process died.
- **Sizing `maxInFlight`.** Proposed: by the memory that many job workers need, each with its part workers inside spec 016 FR-067's bound, not by thread count.

## Consequences

- A build, check, diff, inspect or render call is estimated to save about 3 s of import (E, from one CadQuery measurement). The decoded shapes of the current and previous version can stay in the resident process (gain 1).
- Isolation per job holds: a job worker's heap, its failed booleans and its leaked shapes end with it.
- A cold run is slower and reports why. A `warm: false` result is an honest result, never an error.
- The note says the provider "kills the worker's process group". This ADR keeps job workers in the provider's group, so the supervisor's group kill reaches them (decision 3). Part workers keep their own groups and guards, as spec 016 FR-068 and main have them.
- Bead `bhn-6t0` builds the job worker, the retry rule, the contract changes and the per-job descendant cleanup. Its runtime conformance cases include:
  - a boolean in a forked job worker that finishes within the hook deadline;
  - a forced cold run, and a platform without `fork`, that each report `warm: false` with their reason;
  - a killed job worker that leaves the provider up and unrestarted;
  - the retry rule: one cold retry when every condition holds, and no retry when any one fails (a hook not declared idempotent, less than half the deadline left, a crash on a cold run);
  - a resident provider crash whose pending requests fail without a replay.
- The note's comparison is one call's wall time, warm and forced cold, on the same inputs, over 3 runs per mode. It is a plan for bhn-6t0 to run, not evidence.

## Alternatives

- **Run each job in the resident process.** Cheapest, but a native crash would end the provider, and a second one would mark it unavailable. One job's state would reach the next.
- **A pool of reusable job workers.** Faster than a fork per job on a platform without `fork`, but a job worker that survives a job carries that job's state. This is the per-job spawn-based pool that Q1 leaves as a spike. Spec 016's part workers are reused after a reset within one request, and that stays (Context).
- **Fall back to cold without saying so.** Agentcad does this, and its macOS daemon fails on a socket path over 104 characters without any result saying it. Rejected: every result reports `warm`.
