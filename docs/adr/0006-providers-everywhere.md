# ADR-0006: Every integration is a provider

Status: accepted; amended 2026-12-22 by [ADR-0032](0032-git-store-and-project-format.md) (storage and process checks are core modules). Source: [the approved plan](../design-plan.md).

## Context

Kernels, FreeCAD, solvers, renderers, checks and storage were hard-wired into skills.

## Decision

Each sits behind a provider interface from 1.0. Kernels, process checks and policy get full docs and conformance kits first. The rest are experimental until stabilised.

## Consequences

Integrations can be swapped and added without touching the core.

## Amendment, 2026-12-22

Owner-decided, 2026-12-22 (design v8.3, O1 (a)); [ADR-0032](0032-git-store-and-project-format.md) records the design. Storage and process checks aren't providers:

- The version store is the project's git repo, read and written through libgit2 in the core.
- Process checks over measured data are core plugins with an in-package registry. They receive measurements from the kernel provider, so the core still imports no CAD kernel.
- Kernels, the CAD application, solvers and the renderer stay behind providers (constitution III, 2.0.0).
- The `store`, `renderer`, `solver` and `collision` provider kinds were never built. They are removed or reserved in `contracts/provider/protocol.tsp`, a minor bump on a 0.x contract ([ADR-0026](0026-threat-model.md) cut 13). That contract change lands in its own PR.

The earlier text, kept as history: "Each sits behind a provider interface from 1.0. Kernels, process checks and policy get full docs and conformance kits first. The rest are experimental until stabilised."
