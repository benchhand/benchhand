<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Data checklist: Decisions and approvals

**Purpose**: Review the requirements for the decision writer: numbering, the index, refused writes, the transaction
and lock boundary, and updates with renames and link rewrites. The review tests resilience against crashes, bad
input and ordinary concurrent writes.

**Created**: 2026-12-10

**Feature**: [Specification](../spec.md) and [plan](../plan.md)

`[x]` means the item passes and cites the FR that covers it. An unchecked item fails, with its gap in one line for
analyze to fix. Neither mark says whether the feature works.

## Completeness and clarity

- [x] CHK001 - Is the shape of a written decision file stated? [Completeness: FR-005] **Pass (FR-005):** The file is
  `hw/decisions/DR-###-<slug>.md` in the version 3 shape. Its front matter holds `id` matching the file name, `title`,
  `date` and `kind`, and the writer reuses the store's file name, front matter and id checks.
- [x] CHK002 - Does the numbering rule cover the first decision, gaps, unreadable files, a taken number and the
  upper bound? [Edge cases: FR-006; Edge Cases; US1 scenarios 1 and 2] **Pass (FR-006, Edge Cases):** The next number
  follows the highest file name, and the first is DR-001. An unreadable file still counts. A taken number and any
  number above 999 are refused. A duplicate number blocks writes until someone fixes it.
- [x] CHK003 - Are the index's source, order and overwrite rule stated? [Completeness: FR-008; A-3] **Pass (FR-008,
  A-3):** The writer rebuilds the index in number order from the decisions on every write and overwrites a hand edit.
  The index is skipped when the reader loads decisions. The ported oracle at `:411` fixes the listing.
- [x] CHK004 - Is the update call defined for a retitle, a status change, a supersede and a slug that doesn't
  change? [Completeness: FR-013, FR-014; Edge Cases] **Pass (FR-013, FR-014):** A retitle renames the file and
  rewrites links. A retitle that keeps its slug rewrites only the title. `superseded` writes `superseded_by` naming
  other decisions that exist. A rewrite keeps its number and deletes nothing.
- [x] CHK005 - Is it clear whether a link inside a code block is rewritten? [Clarity: A-6; Edge Cases; research R7]
  **Pass after analyze 2026-12-10 (Edge Cases, research R7).** Gap was: Edge Cases rewrites a link in a code block "where the record's link syntax is used". Research R7 leaves
  code spans and fenced blocks alone.
- [x] CHK006 - Do the trace's write and refusal rules permit an update of a migrated decision that already holds the
  trace? [Clarity: FR-053] **Pass after analyze 2026-12-10 (FR-053).** Gap was: FR-053's "the writer refuses it on any other write" would also refuse a retitle of
  such a decision. The ruling on task `bhn-tac25` refuses only a trace that the save adds, and no FR states it.

## Resilience: refusals, crashes and concurrent writes

- [x] CHK007 - Is the outcome of a refused new decision measurable? [Measurability: FR-007; SC-002] **Pass (FR-007,
  SC-002):** `hw/decisions/` stays byte-identical, and the finding names the refused field or rule.
- [x] CHK008 - Does a requirement cover the documents that a refused or interrupted retitle rewrites outside
  `hw/decisions/`? [Coverage: FR-007, FR-013; plan D1] **Pass after analyze 2026-12-10 (FR-071).** Gap was: FR-007 and SC-002 measure only `hw/decisions/`. Plan
  D1 puts the link rewrites in the same transaction, but no FR says the rewritten documents stay unchanged.
- [x] CHK009 - Is one transaction defined for each write, so a crash keeps each decision with its index and each
  rename with its links? [Exception flow: FR-005, FR-008; plan D1] **Pass (FR-005, D1):** Each caller publishes
  the decision, the index, the rename and the link rewrites through one record transaction under the project lock.
  Recovery belongs to that transaction. The index is derived, so the next write repairs a stale one.
- [x] CHK010 - Are concurrent writers specified, with a measurable outcome? [Coverage: FR-005] **Pass (FR-005):** The
  boundary of spec 001 and the `RecordTransaction` of spec 005 both take `.benchhand/lock`, with no nested lock. A
  contention test runs both paths and shows no duplicate and no skipped id.
- [x] CHK011 - Is the outcome defined when someone edits a decision by hand before an update, or the edit doesn't
  read? [Edge cases: FR-045; Edge Cases; plan D1] **Pass (FR-045, Edge Cases, D1):** Hand edits are allowed, and
  validate reports one the contract refuses. The writer won't update a decision until it reads. The boundary's hash
  re-check inside the lock span catches a change made after the read.
- [x] CHK012 - Is a repeated provisional step free of side effects? [Edge cases: FR-023; SC-004] **Pass (FR-023,
  SC-004):** A repeat for the same gate and version writes nothing and returns the existing decision.

## Consistency

- [x] CHK013 - Do the spec, plan and research name the same lock and publisher after ADR-0026? [Consistency: FR-005;
  plan Storage, D1; research R1] **Pass (FR-005, D1, R1):** All three name the project lock on `.benchhand/lock`. The
  renderer takes no lock, and only the boundary or `RecordTransaction` publishes. The flow lock appears only as
  superseded history.
- [x] CHK014 - Does research R2's numbering agree with FR-006 after ADR-0026? [Consistency: FR-006; research R2]
  **Pass after analyze 2026-12-10 (research R2).** Gap was: R2 still numbers from "the parent's number plus one, or before the first commit". ADR-0026 dropped that
  commit publish, so FR-006's file-name rule is the only one left.
- [x] CHK015 - Are the writer's reads bounded, the link rewrite's reads included? [Non-functional: plan Constraints]
  **Pass (plan, ADR-0024):** The writer and the link rewrite read only the documents the store reads, under the
  store's limits.
- [x] CHK016 - Does the spec stay inside resilience scope, with no signing and no barrier against hand edits?
  [Scope: FR-045; ADR-0026] **Pass (FR-045):** The engine signs nothing and doesn't stop a direct edit. Validate
  reports a refused edit. FR-053's trace refusal guards against a mistaken write, so no FR needs flagging under the
  2026-12-06 security cut.

## Acceptance criteria and traceability

- [x] CHK017 - Are the writer's success criteria measurable? [Measurability: SC-001, SC-002, SC-007] **Pass:** They
  count files that bypass the writer, ported oracle cases and links that still point at the old name.
- [x] CHK018 - Does every US1 acceptance scenario have its own number, so a test can cite it? [Traceability: US1]
  **Pass after analyze 2026-12-10 (US1 scenarios 1 to 9).** Gap was: Two US1 scenarios are numbered 5: the user-named VOID and the two edges through one gate.

## Notes

Analyze reads the open items: CHK005, CHK006, CHK008, CHK014 and CHK018. Analyze fixed each of them on 2026-12-10 (`analyze.md`).
