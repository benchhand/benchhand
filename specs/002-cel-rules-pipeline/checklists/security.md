<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Security checklist: CEL rules pipeline

- **Purpose**: Check the requirements at the file, executable and data boundaries.
- **Created**: 2026-11-28
- **Feature**: [Specification](../spec.md)

These marks record the reviewer's assessment of the requirements, not implementation. Checked means pass; unchecked means fail.

## Files and trust

- [x] CHK001 Must both engines reject a descriptor mismatch before constructing an environment? [Ordering, FR-015, FR-023, FR-038]
- [x] CHK002 Must both engines reject unsupported extensions and options instead of silently changing the profile? [Failure coverage, FR-016, FR-023]
- [x] CHK003 Does the policy profile forbid imports and other excluded constructs before the policy compiler runs? [Coverage, FR-017]
- [x] CHK004 Do the requirements distinguish a bundle's self-consistency from proof that a trusted compiler produced it from the selected list? [Trust boundary, FR-012, FR-024, FR-025; S1] Pass at analyze: FR-045: trust by origin, the per-user MAC for a project bundle, and the list, scope, kind and output-type binding. *Superseded by ADR-0026; see FR-045: there is no per-user MAC and no trust by origin. A bundle is current when its source and descriptor-set digests match, and stale otherwise.*
- [x] CHK005 Are source, manifest, descriptor and output paths confined to authorized roots before the host or tool opens them? [Gap, FR-013, FR-015, FR-023, FR-039 to FR-041; S2] Pass at analyze: FR-046: one root per origin; links, out-of-root paths and non-regular files are refused at open. *Superseded in part by ADR-0026; see FR-046: paths resolve inside the root their origin allows, and only regular files are read. A link that resolves inside the root isn't refused.*
- [x] CHK006 Are the binary's trusted origin and launch constraints specified in addition to pinning and version checks? [Gap, FR-015, FR-022, FR-041; S3] Pass at analyze: FR-047: the installed distribution's path or benchhand's own checkout, settled before `version`, with a fixed launch. Re-marked pass after the analyze check: FR-047 takes a development build only when `BENCHHAND_CELCHECK` or the user's `celcheck_path` (FR-052) selects it, and a checkout alone gives `infra.celcheck.missing`.

## Failure and data handling

- [x] CHK007 Is the compiler forbidden to repair a provider's bundle as part of a flow load? [Consistency, FR-024, FR-039]
- [x] CHK008 Is failure behavior defined for oversized artifacts, a stalled subprocess and synchronous evaluation where cost controls are deferred? [Gap, FR-022, FR-024, FR-028, FR-040; S4] Pass at analyze: FR-048: size, depth, time and output bounds; evaluation cost deferred with its exposure boundary stated. Re-marked pass after the analyze check: FR-048 refuses a compile whose output passes its bound with no MAC and no evaluation, cuts the error stream, and defers the cost budget under the open question `cel-evaluation-cost` to the spec that first admits a less-trusted rule or activation.
- [x] CHK009 Are there rules for keeping editor diagnostics actionable without publishing raw source, activation values or compiler stderr? [Gap, FR-026, FR-029, FR-040; S5] Pass at analyze: FR-049: codes and safe locations only; no raw error stream, activation values or source text; explanations bounded and escaped. After the analyze check, FR-049 sets one policy for authored text, explanations and design-parameter messages, which keeps secrets out.
- [x] CHK010 Is the compiler required to publish complete bundle output without overwriting a source or sealed artifact, even during concurrent updates? [Integrity, FR-020, FR-040, FR-041; S2] Pass at analyze: FR-046: whole-file publish by rename in the destination folder; no compile writes a source, sealed or released output. After the analyze check, FR-046 publishes relative to the confined open destination folder, so a folder swapped for a link is refused.

## Notes

Flow gates guide the workflow; they do not authorize a caller. The checklist concerns local file and process boundaries and the integrity of results.

Re-marked at analyze, 2026-11-28 (`analyze.md`): each item passes with the FR that covers it, or fails with
its deferral.
