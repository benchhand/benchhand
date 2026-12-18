<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->
# API contract requirements checklist

**Reviewed**: 2026-12-18 · [Spec](../spec.md) · [Plan](../plan.md) · [Data model](../data-model.md)

`[x]` means the requirement passes review; `[ ]` means it fails. Neither measures implementation progress. The checklist step marked each item against the spec at `e33cd8857`, and analyze re-marked it. "Before" gives the first mark where it differed.

- [x] CHK001 Pass (FR-015, FR-060, FR-064): Is each tool a complete spec 011 descriptor: access, stage-gate class, input and payload contracts, execution mode and its idempotency key field? Before: fail, because `model.build` promised a keyed re-run (research R16) but `BuildInput` declared no key (critique C1). Analyze: `BuildInput` declares spec 004's optional `idempotency_key` and the descriptor names it.
- [x] CHK002 Pass (FR-015, FR-034): Are building, export and inspection tools stage-gate class `none`, with no stage rule of their own?
- [x] CHK003 Pass (FR-034, FR-037): Do the read tools change nothing in the record, the sealed output or the flow state?
- [x] CHK004 Pass (FR-003, FR-064): Is every outcome an envelope whose first finding is the first actionable one, a failed build included? Before: fail, because spec 011's finaliser discards a failed job's output, so the model error and the slot refusal never reached the caller (critique C1). Analyze: FR-064 defines the failed build's `error` envelope and its per-part rows; it needs spec 011's change (needs-011 item 1).
- [x] CHK005 Pass (FR-001, FR-042, FR-060): Is every message and result shape a TypeSpec contract under `contracts/`, with shared shapes reused and no hand-written copy?
- [x] CHK006 Pass (FR-053): Do the tools leave validation, policy, audit, provenance and caching to spec 011's chain?
- [x] CHK007 Pass (FR-065, FR-035): Does each provider operation get typed inputs it can act on without resolving anything itself? Before: fail, because export and inspect named a version label and the STEP query had no selectors (critique C5). Analyze: the host resolves the version and sends `PartGeometry` entries, a diff sends each part's two geometries, and the STEP query names its selectors.
- [x] CHK008 Pass (FR-041): Can the diff result express every promised outcome, with defined completeness? Before: fail, because a timed-out row had no legal state and `complete` ignored error rows (critique C6). Analyze: a table of legal state, method and field combinations; `complete` is false for approximate, unknown and error rows; every part has a row.
- [x] CHK009 Pass (FR-064, FR-061): Does each job tool's idempotency follow spec 004, with a fresh run after `failed`, `cancelled` or `interrupted`? Before: fail, for the reason under CHK001.
- [x] CHK010 Pass (FR-060, FR-061): Are the internal child descriptors kept off every surface, for listing and for dispatch? Before: fail, because spec 011's surface filter lets `cli` reach every registered descriptor (task review T6; security review S7). Analyze: they live in a registry that only the coordinator's chain loads, and a surface call that names one gets `chain.dispatch.unknown_tool`.
- [x] CHK011 Pass (FR-005, FR-072): Does every result report the pins it ran with from a source the host verified? Before: fail, because the result named only the kernel and version, and the header's pins and the lock's could disagree (critique C7). Analyze: the pins come from the selected environment's resolved inputs, and the stamp is checked against them.
