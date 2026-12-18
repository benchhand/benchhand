<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Plan resilience review: FreeCAD runtime

**Verdict: Block the install and runner designs as written.** The SHA-256 checks and the separate job process group are worth keeping. The plan does not yet show that the actual archive formats obey the extraction budget, or that a job can finish without leaking a child or invalidating its own output.

## Scope

ADR-0026 is the boundary: bad inputs, crashes and ordinary concurrent edits. This review does not require a sandbox, special ownership or permissions, local tamper proofs, or a new supply-chain trust system. The implementation and real platform downloads were not run.

## Findings

### S1 (medium): A refreshed SHA-256 is not evidence of its source

**Where:** `spec.md`, FR-001, FR-015 and A-9; `plan.md`, F1; task T002.

The intended source is the checked-in, shipped version list, seeded from FreeCAD's published release checksums. T002 accepts `just pins-check`, but that checker hashes the bytes served at a URL; `pins-refresh` can rewrite the pin from those same bytes (`tools/pins/pins/cli.py:55-94`). Both can pass after a mistaken asset substitution or an unreviewed re-pin. Neither checks the upstream release's checksum for the named asset.

**Fix:** Require the pin update to record the upstream release and exact asset/checksum entry for each platform; compare the downloaded bytes to that separately published checksum when reviewing the bump. At runtime, use only the validated package data and check the bytes before mounting, executing or extracting anything. Missing or mismatched pins fail the step; setup must not fetch a replacement checksum from the network. Keep `pins-check` as a drift check.

### S2 (high): The extraction budget is specified for the wrong formats

**Where:** `spec.md`, FR-004 and FR-015 to FR-017; `research.md`, R5; `plan.md`, F3; task T006.

Managed inputs are DMGs and AppImages, but the normative extraction rules and cap tests are for tar/zip. The DMG path mounts and copies, and AppImage `--appimage-extract` writes its tree itself. A size check after extraction cannot enforce “stops at” the byte or entry cap; a DMG copy also needs a defined rule for an escaping link and a bounded cleanup path.

**Fix:** Specify and test containment, entry/byte accounting and elapsed limits in each actual path. For a DMG, use a read-only mount and a bounded copy, with bounded detach on all normal failure paths. For an AppImage, choose a path that enforces the budget as extraction proceeds, or revise the offered format or guarantee before shipping it. Keep the tar `data` filter for addon tarballs; do not count its tests as evidence for either managed format.

### S3 (high): Atomic publication is not defined for a same-version retry

**Where:** `spec.md`, User Story 3 and FR-016 to FR-018; `data-model.md`, Install record and Download step; task T007.

“One atomic rename” does not replace an existing non-empty version directory, and removing it first contradicts the requirement to keep a working install through interruption. “Write `install.json` last” also needs to say whether that happens before publication. A process killed outright cannot execute staging cleanup.

**Fix:** Stage on the destination filesystem, complete the tree and marker before publication, and use the ADR-0026 durability sequence. Define an existing working version as a successful no-op or a named refusal; never delete it to make the rename work. Have the next invocation clean abandoned staging without touching another active install. Test two installers targeting one version and interruption before and after publication.

### S4 (high): The watchdog contract omits the lifecycle details that make EOF reliable

**Where:** `spec.md`, FR-030, FR-047 and FR-051, A-12; `research.md`, R8; task T014.

Spec 010 FR-024 explicitly does not track descendants that leave its process group. The implementation wraps a `SupervisedProcess` and signals that group (`providers/process.py:210-219,244-271`). R8's separate job session is therefore the FreeCAD watchdog's responsibility, not a host fallback. If a job or helper inherits a copy of the pipe's write end, provider exit does not produce EOF. The plan also does not specify who reaps the guard or who owns cleanup if the guard fails after spawn.

**Fix:** Make the provider the sole owner of a non-inherited writer; pass only the reader to the guard and close it on the FreeCAD launch. Give the guard a short, explicit launch and teardown contract: stop and reap under bounded TERM/grace/KILL rules, handle startup failure, and never wait for EOF on normal shutdown. Keep the host responsible for its own group. Extend the kill-before-`job_main` case to include a helper that keeps ordinary child pipes open, and test that stopping one job leaves a sibling running.

### S5 (high): The child launch has no complete environment and stdio policy

**Where:** `spec.md`, FR-007 and FR-035; `research.md`, R3, R6, R8 to R9; tasks T009 and T013.

Spec 010 constructs an exact provider environment and gives explicit host values precedence (`providers/process.py:37-61,208-218`). That does not set the policy for version/ABI probes, the guard, FreeCAD jobs or installers. R6 names some overrides but not the complete child handoff. R9 consumes a marker on stdout, while stray output on the provider's protocol stdout is fatal under spec 010 FR-003. T009 also requires regex-style redaction that ADR-0026 and spec 010 FR-073 explicitly removed.

**Fix:** Specify argv, stdin, environment, working directory and output handling per child class. For FreeCAD jobs and probes, use the selected executable and the intended runtime paths and headless settings, not a fresh copy of the server's environment or inherited Python/FreeCAD path overrides. Give FreeCAD separate bounded output pipes; parse the marker there and never forward it to protocol stdout. Reuse spec 010's sink caps; use typed fetch errors that do not include credentials the code handles, not a token scanner. Test with fixture variables and noisy stdout, including timeout and cancel.

### S6 (high): Private job files collide with host artifact verification

**Where:** `spec.md`, Edge Cases and FR-028 to FR-029; `data-model.md`, FreeCAD job; `research.md`, R8.

The spec and result are written under `outDir`. If they remain when the provider replies, spec 010's verifier refuses the unlisted files; it enumerates **inside** `outDir` and cannot detect writes elsewhere (`providers/calls.py:107-116`, `providers/artifacts.py:141-168`). Schema validation after reading also does not make the result read safe against an accidental FIFO or oversized result.

**Fix:** Keep job transport files in a call-private scratch location allowed by the host, or remove them before replying; `outDir` must contain only the announced artifacts. Check resolved path containment and bounded regular-file reads before parsing, including on the final reread. Correct the claim about detecting outside writes: validate paths the runtime consumes, not every write FreeCAD can make. Test a successful result with a real listed artifact through the host, plus non-regular and oversized results.

### S7 (medium): A shared ready environment contains writable FreeCAD state

**Where:** `spec.md`, FR-023 to FR-024; `data-model.md`, FreeCAD environment; `research.md`, R6; spec 010 FR-039.

Equal keys may share an environment. R6 sends FreeCAD's user data and temp writes into that same environment's `user/`, even though spec 010's shared or prebuilt ready environment must not change after build. Ordinary sibling jobs can then observe or overwrite one another's settings or temp files.

**Fix:** Keep the built `site/` and `Mod/` reusable, and make the writable user and temp locations private to each process or job, outside the published environment and the user's FreeCAD folders. Run concurrent jobs with the same key and assert that the ready tree and the user's folders do not change.

### S8 (medium): The addon byte limit is still a tunable work cap

**Where:** `spec.md`, FR-021 and FR-040; `data-model.md`, Limits; `research.md`, R7 and R12; tasks T003 and T009.

FR-040 lets project settings raise addon transfer bytes from 512 MiB to 8 GiB. ADR-0026 decisions 3 and 6.8 replace user-tunable work caps with fixed caps. An individual addon timeout also does not by itself cap the whole build if several fetches run in sequence.

**Fix:** Fix the addon byte cap in code and revise T003 and the config contract. Use the earlier of each fetch deadline and spec 010's enclosing build deadline, and honour cancellation. Test a stalled or oversized transfer and confirm the builder leaves no ready marker. Keep configurable waits only where the amended ADR allows them.

**Counts: high 5 · medium 3 · low 0.**
