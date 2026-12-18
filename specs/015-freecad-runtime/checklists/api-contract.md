<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# API and contract requirements checklist

**Reviewed**: 2026-12-18 · [Spec](../spec.md) · [Plan](../plan.md)

Written at the analyze step and first marked against the spec at `7a5302464`, then re-marked after the analyze fixes. `[x]` means the requirement passes review; `[ ]` means it fails. Neither measures implementation progress.

- [x] CHK001 Pass (FR-001, FR-037, FR-048): Is every shape that crosses a process or file boundary a contract under `contracts/`, with generated bindings? Passed at `7a5302464`.
- [x] CHK002 Pass (FR-054): Does the version list define every status an entry holds in its life, including before it qualifies? Analyze: failed, because the list had no status for a version under qualification (C2). `candidate` is never offered, and the lookup treats it as unlisted.
- [x] CHK003 Pass (FR-056): Does the shipped manifest declare only the hooks the provider implements, so that spec 010's negotiation accepts it? Analyze: failed, because a `cad-app` provider with no `cad-app` hook can't negotiate (C1). The shipped provider declares the kind `cli` only until the first CAD hook lands.
- [x] CHK004 Pass (FR-057): Does the locator seam carry every lookup fact that the probe reports? Analyze: failed, because the seam carried a path and, after `bhn-dfpt`, a status, but no place or version (C4).
- [x] CHK005 Pass (FR-062): Does the job's deadline come from a signal the provider actually receives? Analyze: failed, because `JobSpec.deadline` had no source in the protocol (C9). The host's `$/cancelRequest` stops the job.
- [x] CHK006 Pass (FR-033, FR-050, FR-058): Does the runtime report have one shape, a named route to the stamp and a producer for each step? Analyze: failed, because the planned wire stub would have been dropped and the code producers were unnamed (C5, T3). `bhn-mol-psm3.12` is the producer.
- [x] CHK007 Pass (FR-068): Are the job's transport files placed where spec 010's artifact verification accepts them? Analyze: failed, because files left in `outDir` are unlisted artifacts (S6).
- [x] CHK008 Pass (FR-040, FR-070): Are the registry entries waits only, with work caps as fixed constants? Analyze: failed, because the addon byte cap was a registry entry (S8).
- [x] CHK009 Pass (FR-037, FR-057): Are the envelope and the exit status of `benchhand freecad probe` defined for each selection outcome? Analyze: failed, because "non-zero" didn't separate a failed assessment from an infrastructure failure, and the unlisted case had no way in (C4, T7).
- [x] CHK010 Pass (FR-060): Is it defined where the manifest lives and how it is packaged, so that discovery finds it from installed wheels? Analyze: failed, because the manifest in `providers/freecad` isn't read by spec 010's built-in discovery (C7).
- [x] CHK011 Pass (plan, Contracts): Is every contract change new or additive, with no breaking change before its consumer moves? Passed at `7a5302464`.
- [x] CHK012 Pass (FR-019, FR-036): Does the spec own no MCP tool, and is the probe a `read` provider subcommand as spec 011's conformance checklist item 3 says? Passed at `7a5302464`.
