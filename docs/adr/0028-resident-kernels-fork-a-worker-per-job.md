<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# ADR-0028: Kernel providers stay resident and fork a worker per job

Status: accepted 2026-12-13 for the decisions marked as the owner's or as already in a spec. The choices under [Proposed (owner to decide)](#proposed-owner-to-decide) are not accepted. Source: [the edit-loop performance note](../design/edit-loop-performance.md), gain 2, and the owner's answers to its Q1 and Q5 (2026-11-27). Bead `bhn-s57`. It amends [provider protocol](../contract/provider-protocol.md) sections 2, 7 and 8, and it builds on [ADR-0013](0013-provider-protocol.md) and [ADR-0026](0026-threat-model.md).

## Context

The prototype's CadQuery import costs 3.26 s on every build (V: the note's measurement, one run, with about ±10 % noise). The note estimates a saving of about 3 s per call (E). It measured neither build123d nor a resident build. Agentcad's warm daemon saves 2 to 3 s per command (V). The protocol already lets a provider stay resident, but the kernels weren't listed as resident, and §7's example said `resident = false`. This ADR changes that example to `resident = true`, annotated as the target that takes effect under decision 10.

Three facts bind the design:

- A fork that happens after OCP's TBB thread pool has started deadlocks. Agentcad forks a fresh worker before any boolean runs (U: from its `commands/run.py`, not re-run here). One job's state must also not reach the next job.
- `fork` is POSIX-only. The plan ships a Claude Desktop bundle for macOS and Windows, and [spec 010 FR-069](../../specs/010-provider-runtime/spec.md) runs Windows through the container.
- §2 says that a provider crash fails every pending request, and that the host may restart a resident provider at most once per session. A crash after that restart marks it unavailable, and its hooks then report UNKNOWN coverage (§2, spec 010 FR-027). A job that crashes in native code is routine for a CAD kernel, so a job can't run in the resident process: its crash would count as a provider crash.

## Decision

Decided by the owner (gain 2, Q1, Q5) or already in a spec:

1. **Kernel providers are resident.** A kernel provider declares `resident = true`, under the rollout condition of decision 10. It imports OCP and the kernel once, at start. It runs no job in that process.
2. **A warm job runs in a forked worker.** For each warm job the provider forks one worker from the resident process before any boolean runs. The worker runs that job and nothing else. A cold job doesn't fork: it runs in a freshly started process (decision 7). Workers stay in the provider's process group, as gain 2 says and spec 010 FR-024 and FR-028 require. When the job ends, the provider ends the worker and reaps it.
3. **The supervisor cleans up the group.** The supervisor that starts the provider puts it in a process group of its own, held by an anchor. The supervisor cleans up that group: TERM, then KILL, then reap. It signals only the children it still owns. The anchor is the fallback: when the supervisor itself dies, the anchor sends `SIGKILL` to its own process group. The host signals only the supervisor, never a recorded pid or the group itself (spec 010 FR-024, FR-025, research R3). The group may still hold workers after the provider's leader process has exited, so any restart waits until the supervisor has cleaned up the old group. Signalling a worker's pid doesn't kill that worker's descendants, and this ADR doesn't claim it does. Ending the descendants of one job while the provider is up is bhn-6t0's work, and the ADR sets no mechanism for it. A descendant that leaves the group isn't tracked (spec 010 FR-024).
4. **A worker crash is not a provider crash** (spec 010 FR-028). The restart rule counts crashes of the provider process only. A worker that exits without a result, or dies on a signal, doesn't count as a provider crash, and the host restarts nothing. The provider process stays up. Only the death of the resident provider process follows §2's rule: `provider-exited` for every pending request, then the host may restart the provider at most once, and after a second crash its hooks report UNKNOWN coverage. What the crashed worker's request then gets, its error code and whether anyone retries it, is [proposed](#proposed-owner-to-decide), not decided.
5. **Timeouts and cancels keep §8's rules** (spec 010 FR-019 to FR-023, FR-049):
   - A deadline that passes before the host sends the request fails the request with `provider-timeout`. The host doesn't send it, so no worker starts for it.
   - When a sent request passes its deadline or its caller cancels it, the host sends `$/cancelRequest` and waits the 5 s grace. Any reply that arrives during the grace, a result or an error, ends the request with that reply, whether or not the worker stopped (spec 010 FR-020). A cancelled provider-backed job still ends `cancelled` when its request gets a reply (spec 010 FR-049). §8's rule for when a provider may send `request-cancelled` stays the provider's duty.
   - Of these cases, only a sent request with no reply within the grace leads to a group kill: the host has the supervisor kill the provider's process group (decision 3). That request fails with `provider-timeout`, or its job ends `cancelled`. Every other request pending on that provider fails with `provider-exited`. This ADR doesn't change whether that kill counts as a provider crash.
6. **Every kernel hook result says whether its job ran warm** (gain 2). This is a new hook-level field: the result carries `warm: {warm: boolean, reason?: string}`, and `reason` is required when `warm` is false. A job whose warm path isn't available runs cold and says so. It never falls back without a report. The note's examples of a reason are no fork on the platform, a zygote crash and a forced cold run. Its no-fork conformance case expects the reason `no fork on the platform`, so that reason is fixed. Examples don't make a closed list. A crash of the resident provider process fails the requests already pending on it with `provider-exited` (§2, decision 4). The zygote-crash example doesn't let the provider or the host replay those requests cold. Per Q5, every tool result carries `warm` at its top level, including a result whose work ran in no provider. The envelope already has that field and `warm_reason` (`contracts/envelope/envelope.tsp`), and they are not the hook-level field. Whether the envelope changes to report the hook-level field is bead B4's contract change. Bead `bhn-6t0` adds the hook-level field to `contracts/provider/protocol.tsp` as `HookResultBase.warm`. This ADR doesn't edit `contracts/`.
7. **Windows (owner decision Q1).** Where a resident kernel has no `fork`, it runs each job cold, in a freshly started process that imports OCP itself, and reports `warm: false` with the reason `no fork on the platform`. Per-job spawn-based worker pools stay a spike, and no provider builds one before an owner decision turns the spike into work. This doesn't touch spec 016's per-part spawn pool ([spec 016](../../specs/016-build-kernel-interface/spec.md) FR-018, research R8), which stays as written. This cold path applies to native Windows only once native support exists. [Spec 010 FR-069](../../specs/010-provider-runtime/spec.md) today forbids a native Windows host to start any provider: every hook reports UNKNOWN coverage with a finding whose fix names the container. In a Windows container `fork` exists, so jobs use the normal fork path, and take the cold path only when it is needed or forced.
8. **`maxInFlight` counts workers** (gain 2, §8). It is the number of workers a kernel provider runs at once, and a worker is either a forked worker or a freshly started cold worker. The host's rule is unchanged: at most that many requests pending, capped at 16.
9. **Other providers are unchanged.** FreeCAD, solvers, viewers and renderers keep §2's rules. This decision covers the `kernel` kind only.
10. **Rollout: residency waits for all of list item 30.** Bead `bhn-6t0` implements kernel residency, the worker per job, the hook-level `warm` field and its contract change. Its landing alone isn't enough for residency. No kernel provider declares `resident = true` until list item 30 (the fast edit loop, epic `bhn-znpm`) has landed as a whole, the condition of [spec 016 FR-052](../../specs/016-build-kernel-interface/spec.md) (spec 016 line 321). Until then the text here and in the protocol describes the target. The hook-level `warm` field joins the schema as a minor change (protocol §9). Any envelope change is bead B4's (decision 6).

## Proposed (owner to decide)

The note and the specs don't settle these choices. Neither the ADR nor the protocol fixes them, and bhn-6t0 must not treat them as decided:

- **A crashed worker's request.** Its terminal error code and whether the provider or the host retries it. Proposed: the request fails with `internal-error`, nothing retries it, and the caller decides.
- **A request past `maxInFlight`.** Proposed: the provider fails it with `internal-error` and doesn't queue it. A correct host never sends one.
- **A forced-cold switch facing the caller.** The note names a forced cold run as a reason and as a conformance case. Whether a caller can ask for it, and how, is open. Proposed: a test hook only.
- **The other reasons.** Beyond `no fork on the platform`, the note gives examples only. Proposed: `fork failed: <error>` and `forced cold run`. The list stays open.
- **What a zygote-crash reason covers.** Proposed: a request that arrives after the provider found its fork source unusable and that it then runs cold, never a request that was pending when the resident process died.
- **Sizing `maxInFlight`.** Proposed: by what memory allows for that many workers, not by thread count.

## Consequences

- A build, check, diff, inspect or render call is estimated to save about 3 s of import (E, from one CadQuery measurement). The decoded shapes of the current and previous version can stay in the resident process (gain 1).
- Isolation per job holds: a worker's heap, its failed booleans and its leaked shapes end with it.
- A cold run is slower and reports why. A `warm: false` result is an honest result, never an error.
- The note says the provider "kills the worker's process group". This ADR drops that wording: a worker in a group of its own would survive the supervisor's group kill. Workers stay in the provider's group, and the supervisor cleans it up (decision 3).
- Bead `bhn-6t0` builds the kernel provider, the contract change and the per-job descendant cleanup. Its conformance cases include a boolean in a forked worker that finishes within the hook deadline, a forced cold run that reports `warm: false` with a reason, a platform without `fork` that reports `warm: false` with the reason `no fork on the platform`, and a killed worker that leaves the provider up and unrestarted. Behavioural conformance belongs to that bead, not to this ADR's test.
- The note's comparison is one call's wall time, warm and forced cold, on the same inputs, over 3 runs per mode. It is a plan for bhn-6t0 to run, not evidence.

## Alternatives

- **Run each job in the resident process.** Cheapest, but a native crash would end the provider, and a second one would mark it unavailable. One job's state would reach the next.
- **A pool of reusable workers.** Faster than a fork per job on a platform without `fork`, but a worker that survives a job carries its state. This is the per-job spawn-based pool that Q1 leaves as a spike.
- **Fall back to cold without saying so.** Agentcad does this, and its macOS daemon fails on a socket path over 104 characters without any result saying it. Rejected: every result reports `warm`.
