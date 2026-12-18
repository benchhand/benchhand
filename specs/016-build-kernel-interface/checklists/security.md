<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Security and resilience requirements checklist

**Reviewed**: 2026-12-18 · [Spec](../spec.md) · [Plan](../plan.md) · [Security review](../security-review.md)

`[x]` means the requirement passes review; `[ ]` means it fails. Neither measures implementation progress. ADR-0026 sets the scope: honest mistakes, crashes, bugs and ordinary concurrent edits. "Before" gives the checklist step's mark where analyze changed it.

- [x] CHK012 Pass (FR-011, FR-066): Do two parts' ordinary side effects stay apart, with scratch kept out of the reply? Before: fail, because parallel parts shared `outDir` as their working directory (S1). Analyze: a scratch folder per part, removed before the reply, and a worker reset between parts.
- [x] CHK013 Pass (FR-067, FR-040): Is the work a server holds bounded by a fixed cap across requests and jobs? Before: fail, because the worker count was per request and the voxel fallback had no limit (S2). Analyze: the CPU count, at most 16 workers per server, and a 2^24-cell fallback inside the budget.
- [x] CHK014 Pass (FR-068): Is each child process ended, joined and its pipes closed on every exit path? Before: fail, because only the provider group kill was specified (S3). Analyze: a process group per worker, a parent-death pipe, and a bounded terminate, kill and join on each path.
- [x] CHK015 Pass (FR-069): Are output destinations checked before any write, and each artifact matched to exactly one expected output? Before: fail, because the host checked artifacts only after the reply (S4). Analyze: host-made destinations under a fresh root, collision checks, a role match and a fixed size cap before copying.
- [x] CHK016 Pass (FR-070, FR-058): Does a provider use exactly the bytes it verified? Before: fail, because a file was hashed and then read again by path (S5). Analyze: one bounded read, hashed, materialised in scratch where a path is needed, with named outcomes.
- [x] CHK017 Pass (FR-027, FR-048): Are font and thread-helper inputs refused when missing or invalid, before the kernel? Before: fail (S6). Analyze: `kernel.font_unusable`, the thread's units and ranges, `sdk.thread_calibration_missing` and `sdk.thread_input_invalid`.
- [x] CHK018 Pass (FR-061): Can only a running parent start its children, bound to its stage and provider? Before: fail, because spec 004's start path had no admission field (S7). Analyze: own-tool kinds and the coordinator's checks before journaling.
- [x] CHK019 Pass (FR-071): Is there one publication point, with a defined winner for a cancel and a defined outcome for a crash on either side of it? Before: fail (S8).
- [x] CHK020 Pass (FR-012, FR-013, FR-066): Are model and kernel diagnostics bounded and kept off the protocol stream? Before: fail, because the pipe had no drain or bound (S1).
- [x] CHK021 Pass (FR-056, FR-066, FR-069): Do the requirements stay inside ADR-0026, adding no sandbox, permission check or file-identity proof?
