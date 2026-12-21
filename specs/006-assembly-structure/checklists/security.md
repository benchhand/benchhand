<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Security requirements checklist: Assembly structure and steps

**Purpose**: Review requirements at the record, CAD provider, viewer and release boundaries.
**Created**: 2026-11-28
**Scope**: [Specification](../spec.md) and [plan](../plan.md)

`[x]` means the requirement's wording passes. `[ ]` means it fails. Neither marks implementation progress. The
reviewer's first marks are in git history. The analyze step re-marked every item on 2026-11-28 (process rule,
cross-spec ledger), each with the FR that now covers it.

## Integrity and trust

- [x] CHK001 - Does the spec explicitly forbid releasing the scene and limit the product export to shipping roles? [Completeness, FR-035, FR-048] **Pass:** FR-035, FR-048 and FR-050.
- [x] CHK002 - Does the release refusal cover unexpected or missing contents and bind acceptance to the exact sealed bytes being published? [Gap, FR-034, FR-035, FR-049, FR-050; S1] **Pass:** FR-050 now refuses a missing, substituted (checked against spec 003's sealed manifest hash) or incomplete product file, and any scene-only content, hidden or visible. It reads the file's occurrences back and reconciles their `PN@occurrence` identities exactly with the sealed record's shipping occurrences, so an extra or duplicate occurrence is refused too (analyze check S1). Spec 36 owns the test (plan, "Phase 4 owner trace"; `bhn-inqx` gives the extra and duplicate cases).
- [x] CHK003 - Does the spec require a finding for unknown or cyclic subassembly links? [Exception coverage, FR-011] **Pass:** FR-011.
- [x] CHK004 - Are resource limits and a refusal defined for otherwise valid but oversized assembly graphs? [Gap, FR-011, FR-018, FR-023, FR-052; S2] **Pass:** FR-055 sets the limits and `assembly.too_large`, counted before any expansion, with no partial result. The `kernel.build` helper runs the structural check before it calls `dispatch`; the tool wiring (`model.build` and `model.export` are stubs) and `MAX_STEP_STATE` before dispatch are outstanding, and spec 29 tests them with `bhn-inqx`'s oversized fixture and a spy provider (analyze check S2).
- [x] CHK005 - Do the engineering checks leave instructions unread? [Trust boundary, FR-027] **Pass:** FR-027.
- [x] CHK006 - Do downstream requirements keep authored text inert across documents, views and findings, and exclude sensitive text from shared logs? [Gap, FR-027, FR-040, FR-043; S3] **Pass:** FR-056.

## Paths and dependencies

- [x] CHK007 - Is the containment boundary for legacy record paths explicit, including symlinks and no writes to sealed originals? [Gap, FR-031 to FR-033; S4] **Pass:** FR-033 keeps the sealed read a transformation of text and assigns out-of-root and symlink refusal to spec 003's path control. SC-006 keeps the original and the sealed bytes unchanged. The review gate's containment check on the copy fails closed and is first shown to refuse an escaping and a dangling link on a synthetic folder (quickstart section 6; `bhn-956u`; analyze check S4).
- [x] CHK008 - Do the port requirements pin every post-pin oracle to immutable source and limit imports to reviewed case data? [Traceability, FR-009, FR-014, FR-023, FR-025, FR-049; S5] **Pass:** FR-057 names the merge revisions and limits imports to reviewed, local case data, with a case-to-test inventory.

## Notes

The reviewer owns the first marks. The analyze re-mark follows the process rule; implementation doesn't change
the markers.
