<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# Build kernel requirements checklist

**Reviewed**: 2026-12-18 · [Spec](../spec.md) · [Plan](../plan.md) · [Critique](../critique.md)

`[x]` means the requirement passes review; `[ ]` means it fails. Neither measures implementation progress. "Before" gives the checklist step's mark where analyze changed it.

- [x] CHK022 Pass (FR-019, SC-002): Is reproducibility defined on outputs that two independent jobs can match? Before: fail, because `build.json` carries a job id and time, so its digest can't match (C2). Analyze: STEP and GLB bytes, part records and the input and output maps.
- [x] CHK023 Pass (FR-020, FR-059): Does the reuse key change with every input that a part's output or acceptance reads? Before: fail, because expected solids, tolerance, product name and font were left out (C3).
- [x] CHK024 Pass (FR-024, FR-025): Does each read-back state have a defined part, staging and credit outcome? Before: fail (C4). Analyze: `disagree` fails, `unknown` stages with a finding and is never credited.
- [x] CHK025 Pass (FR-008, FR-072): Is it defined who reads the header, and which wins when the header and the lock disagree? Before: fail (C7).
- [x] CHK026 Pass (FR-073): Is the STEP handoff to FreeCAD checked by the consumer that needs it? Before: fail (C8). Analyze: a mixed-kernel AP242 fixture here, its FreeCAD read-back in spec 015's compatibility suite.
- [x] CHK027 Pass (FR-040, research R13): Are the reduced-budget and no-dispatch diff cases distinct and testable? Before: fail, because the 4-second case could not dispatch with 5-second headroom (C6; task review T4).
- [x] CHK028 Pass (FR-062): Is the number of job slots a build holds stated?
- [x] CHK029 Pass (FR-006, FR-063): Do the two kernels never share a process, while shipping as one package?
- [x] CHK030 Pass (FR-065): Is it defined where `model.export` writes, and what a staged or sealed version means for it? Before: fail (C5). Analyze: `.benchhand/exports/<version>/`, pending owner question 1.
