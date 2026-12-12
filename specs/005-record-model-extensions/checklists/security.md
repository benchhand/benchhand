<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek
SPDX-License-Identifier: MPL-2.0
-->

# Security checklist: Record model extensions

_Dated record of an earlier review. [ADR-0026](../../../docs/adr/0026-threat-model.md) and the S2 spec cut supersede any no-follow resolution, separate writer lock or URL-userinfo warning named below (FreeCAD pins are unaffected), and the spec, research and data model govern. The text stays as history._

**Purpose**: Review safety and integrity requirements at file, tool and provider boundaries.
**Created**: 2026-11-28
**Feature**: [Spec 005](../spec.md)

The reviewer marks `[x]` for pass and `[ ]` for fail. A pass judges the requirement text only.

## Integrity and recovery

- [x] CHK001: Pass; re-marked at analyze, still pass. Does the contract require an explicit version for a hash, make the hash optional, and define the outcome when two hashes differ? (FR-027 to FR-029)
- [x] CHK002: Pass at analyze (was fail). Do the requirements distinguish an unavailable manifest from failed integrity verification and prevent present but unverified hashes from satisfying an approval? FR-079 gives three reader states and a distinct integrity finding, and only a verified match counts as approval evidence; FR-030 keeps absent as unverified. Freeze, release and the gate packet honour it through specs 16 and 36 (plan M18), whose four acceptance cases, the legacy no-hash decision included, plan M18 names and analyze.md hands to the lead. (FR-028 to FR-030, FR-079; [S1](../security-review.md#s1--unverified-manifest-hashes-have-no-enforced-approval-effect))
- [x] CHK003: Pass; re-marked at analyze, still pass. Are duplicate decision IDs and a failed multi-file write specified as no-change cases? (FR-005, FR-006)
- [x] CHK004: Pass at analyze (was fail). Does the atomicity promise state what readers see during a write or after interruption, and how a competing write is treated? FR-081 gives the writer lock, the refusal of a second writer, id allocation under the lock, the journal and its recovery, and what a reader reports. Fix pass 2: a multi-file read sees one committed state or reports `record.read_inconsistent` (FR-081, SC-017; `bhn-t442`). (FR-005 to FR-007, FR-081; SC-017; [S2](../security-review.md#s2--profile-rollback-does-not-cover-interruption-or-races))

## Trust boundaries and resource limits

- [x] CHK005: Pass; re-marked at analyze, still pass. Are the addon revision and manifest lock digest specified as immutable identifiers rather than moving names? (FR-031, FR-032)
- [x] CHK006: Pass at analyze (was fail). Do the requirements say how file containment holds for symlinks and when each pin is checked before use? FR-080 contains the store's and the artifact reader's file access, during use too, through one handle per file, and refuses non-regular files. The pins are checked at install, in Phase 4, with one owner per check in plan M19: spec 010 the lock and packages, spec 28 the addon commit. (FR-007, FR-014, FR-015, FR-031, FR-032, FR-080; [S3](../security-review.md#s3--project-file-access-has-no-explicit-containment-rule), [S4](../security-review.md#s4--the-freecad-install-handoff-does-not-define-what-may-run))
- [x] CHK007: Pass at analyze (was fail). Do the requirements say which submitted values and third-party references may appear in profile findings or other downstream outputs? FR-082 limits findings and refusals to locations, codes and safe labels, refuses userinfo in new URL fields, flags it in existing ones, and persists nothing of a refused input. Fix pass 2: the profile input holds no free text, so a submitted credential is refused at its pointer (FR-082; `bhn-vpfa`). (FR-002, FR-009, FR-011, FR-018, FR-031, FR-047, FR-082; [S5](../security-review.md#s5--reference-and-answer-disclosure-is-not-bounded))
- [x] CHK008: Pass at analyze (was fail). Are local parsing and reference-check budgets stated for hostile or oversized records, not just malformed arguments? FR-083 bounds bytes, depth, aliases, references and part files, with one named refusal; data-model.md gives the values. Fix pass 2: the finding count follows from those bounds, and `bhn-a6pc` tests it at the limits. (FR-007, FR-040, FR-047, FR-083; [S6](../security-review.md#s6--local-record-parsing-and-reference-work-have-no-budget))

## Notes

Analyze (2026-11-28) re-marked every item: 8 of 8 pass, up from 3 (analyze.md).
