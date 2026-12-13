<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# ADR-0028: Kernel providers stay resident and fork a worker per job

Status: accepted 2026-12-13 for the decisions marked as the owner's or as already in a spec. The choices under [Proposed (owner to decide)](#proposed-owner-to-decide) are not accepted. Source: [the edit-loop performance note](../design/edit-loop-performance.md), gain 2, and the owner's answers to its Q1 and Q5 (2026-11-27). Bead `bhn-s57`. It amends [provider protocol](../contract/provider-protocol.md) sections 2, 7 and 8, and it builds on [ADR-0013](0013-provider-protocol.md) and [ADR-0026](0026-threat-model.md).

## Context

The prototype's CadQuery import costs 3.26 s on every build (V: the note's measurement, one run, with about ±10 % noise). The note estimates a saving of about 3 s per call (E). It measured neither build123d nor a resident build. Agentcad's warm daemon saves 2 to 3 s per command (V). The protocol already lets a provider stay resident, but the kernels aren't listed as resident, and §7's example says `resident = false`.

Three facts bind the design:

- A fork that happens after OCP's TBB thread pool has started deadlocks. Agentcad forks a fresh worker before any boolean runs (U: from its `commands/run.py`, not re-run here). One job's state must also not reach the next job.
- `fork` is POSIX-only. The plan ships a Claude Desktop bundle for macOS and Windows, and [spec 010 FR-069](../../specs/010-provider-runtime/spec.md) runs Windows through the container.
- §2 says that a provider crash fails every pending request, and that the host restarts a resident provider once per session. A second crash marks it unavailable (§2, spec 010 FR-027). A job that crashes in native code is routine for a CAD kernel, so a job can't run in the resident process: its crash would count against that restart.

## Decision

Decided by the owner (gain 2, Q1, Q5) or already in a spec:

1. **Kernel providers are resident.** A kernel provider declares `resident = true`. It imports OCP and the kernel once, at start. It runs no job in that process.
2. **A forked worker per job.** For each request the provider forks one worker from the resident process before any boolean runs. The worker runs that job and nothing else. Workers stay in the provider's process group, as gain 2 says and spec 010 FR-024 and FR-028 require. When the job ends, the provider ends the worker and reaps it.
3. **The host cleans up the group.** The host owns the provider's process group and cleans it up even when the provider's leader process has exited: it signals the group it still owns (spec 010 FR-024, TERM, then KILL, then reap) before it restarts the provider and before it releases the group. Signalling a worker's pid doesn't kill that worker's descendants, and this ADR doesn't claim it does. Ending the descendants of one job while the provider is up is bhn-6t0's work, and the ADR sets no mechanism for it. A descendant that leaves the group isn't tracked (spec 010 FR-024).
4. **A worker crash is not a provider crash.** The restart rule counts crashes of the provider process only (spec 010 FR-028). A worker that exits without a result, or dies on a signal, fails its own request with `internal-error` and nothing else. The provider stays up, the crash doesn't count against the host's one restart, and the host restarts nothing. Only the death of the resident provider process follows §2's rule (`provider-exited`, one restart, then UNKNOWN coverage).
5. **Timeouts and cancels have two cases** (§8, spec 010 FR-020 to FR-023):
   - The provider stops that one worker, and replies within the 5 s grace: the request ends with that reply (`request-cancelled`, a result or an error). This affects the one worker only. The provider stays up and other requests go on.
   - No reply arrives within the grace: the host kills the provider's process group and the request fails with `provider-timeout` or its cancel outcome. Every other request pending on that provider fails with `provider-exited`, and the provider's death follows §2's restart rule.
6. **Every kernel result says whether it ran warm** (gain 2). The result carries `warm: {warm: boolean, reason?: string}`, and `reason` is required when `warm` is false. A job whose warm path isn't available runs cold and says so. It never falls back without a report. The note's examples of a reason are no fork on the platform, a zygote crash and a forced cold run. Per Q5, the envelope carries `warm` at its top level on **every** tool result, including a result whose work ran in no provider (bead B4's contract change settles what such a result reports). The fields land in `contracts/provider/protocol.tsp` as `HookResultBase.warm` and in the envelope, through bead `bhn-6t0`. This ADR doesn't edit `contracts/`.
7. **Windows (owner decision Q1).** Where a resident kernel has no `fork`, it runs each job cold, in a freshly started process that imports OCP itself, and reports `warm: false`. Spawn-based worker pools stay a spike, and no provider builds one before an owner decision turns the spike into work. This cold path applies to native Windows only once native support exists. [Spec 010 FR-069](../../specs/010-provider-runtime/spec.md) today forbids a native Windows host to start any provider: every hook reports UNKNOWN coverage with a finding whose fix names the container. In a Windows container `fork` exists, so jobs use the normal fork path, and take the cold path only when it is needed or forced.
8. **`maxInFlight` counts workers** (gain 2, §8). It is the number of workers a kernel provider runs at once, and a worker is either a forked worker or a freshly started cold worker. The host's rule is unchanged: at most that many requests pending, capped at 16.
9. **Other providers are unchanged.** FreeCAD, solvers, viewers and renderers keep §2's rules. This decision covers the `kernel` kind only.
10. **Effective with bhn-6t0.** Kernel residency and `warm` reporting take effect when bead `bhn-6t0` lands. Until then the text here and in the protocol describes the target, and no kernel provider declares `resident = true` ([spec 016 FR-052](../../specs/016-build-kernel-interface/spec.md); the `warm` field joins the schema as a minor change, protocol §9).

## Proposed (owner to decide)

The note and the specs don't settle these choices. Neither the ADR nor the protocol fixes them, and bhn-6t0 must not treat them as decided:

- **No retry.** Whether the provider or the host retries a job after its worker crashed. Proposed: no retry, the request fails and the caller decides.
- **A request past `maxInFlight`.** Proposed: the provider fails it with `internal-error` and doesn't queue it. A correct host never sends one.
- **A forced-cold switch facing the caller.** The note names a forced cold run as a reason and as a conformance case. Whether a caller can ask for it, and how, is open. Proposed: a test hook only.
- **The list of reasons.** The note gives examples only. Proposed: `no fork on the platform`, `fork failed: <error>` and `forced cold run`. The list isn't exhaustive.
- **Sizing `maxInFlight`.** Proposed: by what memory allows for that many workers, not by thread count.
- **The comparison.** Proposed: one call's wall time, warm and forced cold, on the same inputs, over 3 runs per mode. This is a plan for bhn-6t0 to run, not evidence.

## Consequences

- A build, check, diff, inspect or render call is estimated to save about 3 s of import (E, from one CadQuery measurement). The decoded shapes of the current and previous version can stay in the resident process (gain 1).
- Isolation per job holds: a worker's heap, its failed booleans and its leaked shapes end with it.
- A cold run is slower and reports why. A `warm: false` result is an honest result, never an error.
- The note says the provider "kills the worker's process group". This ADR drops that wording: a worker in a group of its own would survive the host's group kill. Workers stay in the provider's group, and the host cleans it up (decision 3).
- Bead `bhn-6t0` builds the kernel provider, the contract change and the per-job descendant cleanup. Its conformance cases include a boolean in a forked worker that finishes within the hook deadline, a cold run that reports `warm: false` with a reason, and a killed worker that fails its request and leaves the provider up and unrestarted. Behavioural conformance belongs to that bead, not to this ADR's test.

## Alternatives

- **Run each job in the resident process.** Cheapest, but a native crash would end the provider, and a second one would mark it unavailable. One job's state would reach the next.
- **A pool of reusable workers.** Faster than a fork per job on a platform without `fork`, but a worker that survives a job carries its state. This is the spawn-based pool that Q1 leaves as a spike.
- **Fall back to cold without saying so.** Agentcad does this, and its macOS daemon fails on a socket path over 104 characters without any result saying it. Rejected: every result reports `warm`.
