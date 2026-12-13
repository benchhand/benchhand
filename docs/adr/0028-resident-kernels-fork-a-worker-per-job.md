<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# ADR-0028: Kernel providers stay resident and fork a worker per job

Status: accepted 2026-12-13. Source: [the edit-loop performance note](../design/edit-loop-performance.md), gain 2, and the owner's answer to its Q1 (2026-11-27). Bead `bhn-s57`. It amends [provider protocol](../contract/provider-protocol.md) sections 2, 7 and 8, and it builds on [ADR-0013](0013-provider-protocol.md) and [ADR-0026](0026-threat-model.md).

## Context

A kernel provider (CadQuery, build123d) pays 3.26 s of OCP import on every build (agentcad product test 2026-11-27, measured). Agentcad's warm daemon saves 2 to 3 s per command. The protocol already lets a provider stay resident, but the kernels aren't listed as resident, and §7's example says `resident = false`.

A resident kernel can't run every job in its own process. Three facts bind the design:

- A fork that happens after OCP's TBB thread pool has started deadlocks. Agentcad forks a fresh worker before any boolean runs (U: from its `commands/run.py`, not re-run here). One job's state, such as a failed boolean or a leaked shape, must also not reach the next job.
- `fork` is POSIX-only. The plan ships a Claude Desktop bundle for macOS and Windows.
- §2 says that a provider crash fails every pending request, and that the host restarts a resident provider once per session. A job that crashes in native code is routine for a CAD kernel. Under that rule one bad boolean would mark the kernel unavailable.

## Decision

1. **Kernel providers are resident.** A kernel provider declares `resident = true`. It imports OCP and the kernel once, at start, and never runs a job in that process.
2. **A forked worker per job.** For each request the provider forks one worker from the resident process before any boolean runs, and the worker runs the job and nothing else. The worker never runs a second job. Workers stay in the provider's process group, so the host's group kill (§2, step 7) reaches them, and no worker outlives the provider. When the job ends, the provider ends the worker and its descendants, and reaps it. A result, an error, a cancel and a deadline all end the worker.
3. **A worker crash is not a provider crash.** A worker that exits without a result, dies on a signal or is killed for a cancel or a deadline fails its own request, and only that request. The error is `internal-error` for a crash, and `request-cancelled` for a cancel, as §8 says. The provider stays up. A worker crash doesn't count against the host's one restart per session, and the host doesn't restart anything. The crash isn't retried: the request fails, and the caller decides. Only a crash of the resident provider process follows §2's rule (`provider-exited`, one restart, then UNKNOWN coverage).
4. **Every kernel result says whether it ran warm.** The result carries `warm: {warm: boolean, reason?: string}`, and `reason` is required when `warm` is false. A job whose warm path isn't available runs cold, and says so. It never falls back without a report. The reasons that kernels use are:
   - `no fork on the platform`, where the platform has no `fork`;
   - `fork failed: <error>`, when the fork fails on a platform that has it;
   - `forced cold run`, when the caller or a test asks for the cold path.

   The field itself is a contract change. It lands in `contracts/provider/protocol.tsp` as `HookResultBase.warm`, and in the envelope as a top-level field (Q5), through bead `bhn-6t0`. This ADR doesn't edit `contracts/`.
5. **Windows takes the cold path (owner decision Q1).** Where there is no `fork`, the resident kernel runs each job cold: the job runs in a freshly started process that imports OCP itself. The result says `warm: false` with the reason `no fork on the platform`. Spawn-based worker pools, which would keep a pool of started interpreters, stay a spike. They aren't part of this decision, and no provider builds one before an owner decision turns the spike into work.

   [Spec 010 FR-069](../../specs/010-provider-runtime/spec.md) now says a host that runs natively on Windows starts no provider, and that Windows runs through the container, where `fork` exists. The cold path therefore applies today only to a platform whose `fork` is missing or fails. The decision stays in force for the day a native Windows host runs providers. It needs no change then.
6. **`maxInFlight` counts workers.** A kernel provider's `maxInFlight` is the number of workers it will run at once. The host's rule is unchanged: at most that many requests pending, capped at 16. A provider chooses it by what its memory allows for that many forked workers, not by its thread count. A request past it isn't forked. In a correct host this never happens, so the provider fails it with `internal-error` and doesn't queue it (fail closed).
7. **Other providers are unchanged.** Providers of other kinds (FreeCAD, solvers, viewers, renderers) keep §2's rules. This decision covers the `kernel` kind only.

## Consequences

- A build, check, diff, inspect or render call saves about 3 s of import (E: the measurement in the note's gain 2, over 3 warm and 3 forced-cold runs each). The decoded shapes of the current and previous version can stay in the resident process (gain 1).
- Isolation per job holds: a worker's heap, its failed booleans and its leaked shapes end with it.
- A cold run is slower and reports why. A `warm: false` result is an honest result, never an error.
- The provider kills a worker by pid and its descendants, not by its own process group, so the worker stays in the provider's group and the host's kill reaches it. The note says the provider "kills the worker's process group"; this ADR changes that to the form above, because a worker in a group of its own would survive the host's group kill.
- Bead `bhn-6t0` builds the kernel provider, the contract change and these conformance cases:
  - a boolean runs in a forked worker and finishes within the hook deadline;
  - a forced cold run reports `warm: false` with a reason;
  - a platform without `fork` takes the cold path and reports `warm: false` with `no fork on the platform`;
  - a killed worker fails its request and leaves the provider up and unrestarted.
- A kernel provider may declare `resident = true` only once that bead lands ([spec 016 FR-052](../../specs/016-build-kernel-interface/spec.md)).

## Alternatives

- **Run each job in the resident process.** Cheapest, but a native crash would end the provider and mark it unavailable after one restart. One job's state would reach the next.
- **A pool of reusable workers.** Faster than a fork per job on a platform without `fork`, but a worker that survives a job carries its state. For Windows this is the spawn-based pool that Q1 leaves as a spike.
- **Fall back to cold without saying so.** Agentcad does this, and its macOS daemon fails on a socket path over 104 characters without any result saying it. Rejected: every result reports `warm`.
